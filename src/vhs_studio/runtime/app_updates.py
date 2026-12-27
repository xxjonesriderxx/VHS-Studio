"""Stable GitHub release updates with verified replacement and a user-level restart."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPSHandler
import ssl
from vhs_studio.app_version import VERSION, REPOSITORY
from vhs_studio.runtime.runtime_components import CheckedRedirect, allowed_url, digest

HOSTS={'api.github.com','github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'}


def running_executable():
    if os.environ.get('VHS_STUDIO_BOOTSTRAP')=='1':
        value=os.environ.get('VHS_STUDIO_EXE')
        if not value or Path(value).suffix.lower()!='.exe' or Path(value).name.lower() in ('python.exe','pythonw.exe'):
            raise ValueError('Missing bootstrap application executable; refusing to update Python.')
        return Path(value).resolve()
    return Path(sys.executable).resolve()

def version_key(value):
    import re
    from datetime import date
    match=re.fullmatch(r'(\d{4}-\d{2}-\d{2})(?:-(\d+))?',value)
    if not match:
        raise ValueError('Release version must be YYYY-MM-DD with an optional numeric build suffix')
    day=date.fromisoformat(match[1])
    return (day.year,day.month,day.day,int(match[2] or 0))

def opener():
    return build_opener(HTTPSHandler(context=ssl.create_default_context()),CheckedRedirect(HOSTS))

def latest():
    if os.environ.get('VHS_STUDIO_OFFLINE') == '1':
        return None
    url=f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
    try:
        with opener().open(Request(url,headers={'User-Agent':'VHS-Studio','Accept':'application/vnd.github+json'}),timeout=10) as response:
            data=json.load(response)
    except HTTPError as error:
        if error.code==404:
            return None
        raise
    if data.get('draft') or data.get('prerelease') or version_key(data['tag_name'])<=version_key(VERSION):
        return None
    number=data['tag_name']
    asset=next((a for a in data['assets'] if a['name']==f'VHS-Studio-{number}.exe'),None)
    if not asset or not str(asset.get('digest','')).startswith('sha256:'):
        raise ValueError('Release has no verifiable standalone EXE; update was not installed')
    checksum=asset['digest'].split(':',1)[1]
    if len(checksum)!=64 or any(c not in '0123456789abcdef' for c in checksum):
        raise ValueError('Invalid release asset checksum')
    allowed_url(asset['browser_download_url'],HOSTS)
    return dict(version=number,url=asset['browser_download_url'],sha256=checksum,size=asset['size'])

def stage(info, progress=None):
    if os.environ.get('VHS_STUDIO_OFFLINE') == '1':
        raise RuntimeError('Offline mode: application updates are disabled.')
    root=Path(os.environ.get('LOCALAPPDATA',Path.home()))/'VHS Studio'/'updates'/info['version']
    root.mkdir(parents=True,exist_ok=True)
    target=root/f"VHS-Studio-{info['version']}.exe"
    if target.exists() and digest(target)==info['sha256']:
        return target
    if not 0<info['size']<1024*1024*1024:
        raise ValueError('Invalid update size')
    import shutil,uuid
    if shutil.disk_usage(root).free<info['size']*2+32*1024*1024:
        raise RuntimeError('Not enough free disk space for application update')
    tmp=root/(uuid.uuid4().hex+'.part')
    try:
        with opener().open(Request(info['url'],headers={'User-Agent':'VHS-Studio'}),timeout=45) as source,tmp.open('wb') as sink:
            count=0
            for block in iter(lambda:source.read(1024*1024),b''):
                count+=len(block)
                if count>info['size']:
                    raise ValueError('Update exceeds declared size')
                sink.write(block)
                if progress:
                    progress(count,info['size'])
        if count!=info['size'] or digest(tmp)!=info['sha256']:
            raise ValueError('Update integrity check failed')
        target_tmp=tmp
        target_tmp.replace(target)
        return target
    finally:
        tmp.unlink(missing_ok=True)

def needs_elevation(target=None):
    target = target or running_executable()
    # One exclusive create avoids tempfile's TMP_MAX retries when Windows denies
    # writes but os.access(dir, W_OK) still reports True for unelevated admins.
    probe = target.parent / f'.vhs-write-probe-{os.getpid()}-{os.urandom(8).hex()}.tmp'
    try:
        descriptor = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except PermissionError:
        return True
    try:
        os.close(descriptor)
    finally:
        try:
            probe.unlink()
        except OSError:
            pass
    return False


def launch_helper(staged, info, restart_args=None, *, elevate=False, language='en', can_apply=None):
    import tempfile
    target = running_executable()
    data = dict(target=str(target), old_sha256=digest(target), new_sha256=info['sha256'],
                restart_args=restart_args or [])
    attempt = Path(tempfile.mkdtemp(prefix='apply-', dir=staged.parent))
    decision = attempt / 'decision.txt'
    if elevate:
        if digest(staged) != data['new_sha256']:
            raise ValueError('Replacement integrity check failed')
        owners = [os.getpid(), *_launcher_ancestors(target)]
        helper_pid = _launch_elevated(staged, target, data, owners, decision)
        if helper_pid is None:
            attempt.rmdir()
            return 'cancelled'
        data.update(elevated_pid=helper_pid, language=language)
    try:
        if can_apply is not None and not can_apply():
            return 'blocked'
        request = attempt / 'request.json'
        request.write_text(json.dumps(data), encoding='utf8')
        subprocess.Popen([str(staged), '--apply-update', str(request)], creationflags=subprocess.CREATE_NO_WINDOW,
                         env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1'))
        if elevate:
            if can_apply is not None and not can_apply():
                return 'blocked'
            _write_text(decision, 'apply')
        return 'started'
    finally:
        if elevate and not decision.exists():
            _write_text(decision, 'abort')


def _write_text(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(value, encoding='utf8')
    temporary.replace(path)


def _write_status(path, **data):
    _write_text(path, json.dumps(data))


def _elevated_command(source, target, data, owners, decision):
    # Share only fixed arguments with system PowerShell. The elevated process
    # never loads project code, reads the request file or launches VHS Studio.
    strings = dict(source=str(source), target=str(target), decision=str(decision),
                   oldHash=data['old_sha256'], newHash=data['new_sha256'])
    lines = []
    for name, value in strings.items():
        encoded = base64.b64encode(value.encode('utf-8')).decode('ascii')
        lines.append(f"${name} = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}'))")
    lines.append('$owners = @(' + ','.join(str(int(pid)) for pid in owners) + ')')
    script = '\n'.join(lines) + r"""
$ErrorActionPreference = 'Stop'
$folder = [IO.Path]::GetDirectoryName($target)
$temporary = [IO.Path]::Combine($folder, 'VHSStudio-' + [Guid]::NewGuid().ToString('N') + '.update')
$backup = $target + '.previous'
$deadline = [DateTime]::UtcNow.AddSeconds(120)
function File-Hash([string] $path) {
    $stream = [IO.File]::OpenRead($path)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
    finally { $sha.Dispose(); $stream.Dispose() }
}
try {
    $committed = $false
    while ([DateTime]::UtcNow -lt $deadline) {
        if ([IO.File]::Exists($decision)) {
            $instruction = [IO.File]::ReadAllText($decision)
            if ($instruction -eq 'abort') { exit 2 }
            if ($instruction -eq 'apply') { $committed = $true; break }
        }
        [Threading.Thread]::Sleep(100)
    }
    if (-not $committed) { exit 2 }
    foreach ($owner in $owners) {
        try { $process = [Diagnostics.Process]::GetProcessById($owner) }
        catch [ArgumentException] { continue }
        try {
            $remaining = [int][Math]::Max(0, ($deadline - [DateTime]::UtcNow).TotalMilliseconds)
            if (-not $process.WaitForExit($remaining)) { exit 2 }
        } finally { $process.Dispose() }
    }
    if ((File-Hash $target) -ne $oldHash) { exit 3 }
    [IO.File]::Copy($source, $temporary)
    if ((File-Hash $temporary) -ne $newHash) { exit 4 }
    if ((File-Hash $target) -ne $oldHash) { exit 3 }
    [IO.File]::Replace($temporary, $target, $backup)
    exit 0
} catch {
    if (-not [IO.File]::Exists($target) -and [IO.File]::Exists($backup)) {
        if ((File-Hash $backup) -eq $oldHash) {
            [IO.File]::Move($backup, $target)
        }
    }
    exit 1
} finally {
    if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
}
"""
    return base64.b64encode(script.encode('utf-16-le')).decode('ascii')


def _launch_elevated(source, target, data, owners, decision):
    import win32api
    import win32con
    import win32process
    import winerror
    from win32com.shell import shell, shellcon

    powershell = Path(win32api.GetSystemDirectory()) / 'WindowsPowerShell/v1.0/powershell.exe'
    params = '-NoProfile -NonInteractive -EncodedCommand ' + _elevated_command(source, target, data, owners, decision)
    try:
        handle = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS | shellcon.SEE_MASK_FLAG_DDEWAIT,
                                      lpVerb='runas', lpFile=str(powershell), lpParameters=params,
                                      lpDirectory=str(powershell.parent), nShow=win32con.SW_HIDE)['hProcess']
    except win32api.error as error:
        if error.winerror == winerror.ERROR_CANCELLED:
            return None
        raise
    try:
        return win32process.GetProcessId(handle)
    finally:
        handle.Close()


def _wait_for_elevated(pid):
    # The source launcher runs --apply-update with base Python before it sets
    # up dependencies for the new version. Enumeration works across UAC users.
    import ctypes
    from ctypes import wintypes

    processes = ctypes.WinDLL('psapi', use_last_error=True).EnumProcesses
    processes.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    processes.restype = wintypes.BOOL
    pids = (wintypes.DWORD * 1024)()
    used = wintypes.DWORD()
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if not processes(pids, ctypes.sizeof(pids), ctypes.byref(used)):
            raise ctypes.WinError(ctypes.get_last_error())
        if used.value == ctypes.sizeof(pids):
            pids = (wintypes.DWORD * (len(pids) * 2))()
            continue
        if pid not in pids[:used.value // ctypes.sizeof(wintypes.DWORD)]:
            return
        time.sleep(.25)
    raise TimeoutError('The elevated update helper did not exit')


def _show_elevated_failure(language):
    import ctypes
    from ctypes import wintypes
    from vhs_studio.i18n import translate

    message_box = ctypes.WinDLL('user32').MessageBoxW
    message_box.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    message_box(None, translate(language, 'ui.admin_update_failed'),
                translate(language, 'ui.update_title'), 0x10)


def _finish_elevated(target, data, attempt):
    result = attempt / 'update-result.json'
    language = data.get('language', 'en')
    helper_exited = False
    try:
        _wait_for_elevated(data['elevated_pid'])
        helper_exited = True
        if (attempt / 'decision.txt').read_text('ascii') != 'apply':
            return
        if digest(target) != data['new_sha256']:
            raise RuntimeError('The verified replacement was not installed')
        _restart(target, data['restart_args'])
        _write_status(result, ok=True, version=VERSION)
    except (OSError, RuntimeError) as error:
        _write_status(result, ok=False, error=str(error))
        _show_elevated_failure(language)
        if helper_exited and target.is_file() and digest(target) == data['old_sha256']:
            _restart(target, [*data['restart_args'], '--skip-update'])


def _restart(target, args):
    subprocess.Popen([str(target), *args], creationflags=subprocess.CREATE_NO_WINDOW,
                     env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1'))


def apply(request_path):
    """Runs in the downloaded EXE while the old app exits. Never terminates jobs."""
    import shutil
    import uuid

    request=Path(request_path).resolve()
    data=json.loads(request.read_text('utf8'))
    source=running_executable();target=Path(data['target']).resolve()
    if target.name.lower() in ('python.exe','pythonw.exe'):
        raise ValueError('Refusing to replace a Python interpreter as an application update.')
    if target.suffix.lower()!='.exe' or source==target or digest(source)!=data['new_sha256']:
        raise ValueError('Invalid application update request')
    if 'elevated_pid' in data:
        _finish_elevated(target, data, request.parent)
        return
    if not target.exists() or digest(target)!=data['old_sha256']:
        raise ValueError('Application changed while update was being staged')
    backup=target.with_name(target.name+'.previous')
    log=request.parent/'update-result.json'
    suffix = '.'+uuid.uuid4().hex+'.update'
    tmp = target.with_name(target.name+suffix)
    saved = backup.with_name(backup.name+suffix)
    restart_args = data.get('restart_args', [])
    replaced = False
    try:
        shutil.copyfile(source,tmp)
        if digest(tmp)!=data['new_sha256']:
            raise ValueError('Replacement integrity check failed')
        shutil.copyfile(target,saved)
        if digest(saved)!=data['old_sha256']:
            raise RuntimeError('Application changed while the backup was being made')
        saved.replace(backup)
        # Replace in one operation after Windows releases the old launcher.
        for attempt in range(120):
            if digest(target)!=data['old_sha256']:
                raise RuntimeError('Application changed before update installation')
            try:
                tmp.replace(target)
                replaced = True
                break
            except PermissionError:
                if attempt == 119:
                    raise
                time.sleep(1)
        _restart(target, restart_args)
    except (OSError,ValueError,RuntimeError) as error:
        try:
            if replaced:
                if digest(target)==data['new_sha256'] and digest(backup)==data['old_sha256']:
                    backup.replace(target)
            if target.is_file() and digest(target)==data['old_sha256']:
                _restart(target, [*restart_args, '--skip-update', '--update-failed'])
        finally:
            _write_status(log, ok=False, error=str(error))
        return
    finally:
        tmp.unlink(missing_ok=True)
        saved.unlink(missing_ok=True)
    _write_status(log, ok=True, version=VERSION)

def _launcher_ancestors(target):
    import psutil

    # A Windows virtual environment can put a Python redirector between
    # the app process and the native launcher that owns its executable.
    owners = []
    for process in psutil.Process().parents():
        try:
            if Path(process.exe()).resolve() == target:
                owners.append(process.pid)
        except (psutil.Error, OSError):
            continue
    return owners


def other_instances():
    import psutil
    target=running_executable()
    own={os.getpid(), *_launcher_ancestors(target)}
    for proc in psutil.process_iter(['pid','exe']):
        try:
            if proc.info['pid'] not in own and proc.info['exe'] and Path(proc.info['exe']).resolve()==target:
                return True
        except (psutil.Error,OSError):
            pass
    return False
