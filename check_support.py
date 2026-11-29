"""Opt-in local integration fixtures. Not included in the app payload."""
from contextlib import contextmanager
import os
from pathlib import Path
import site
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent
site.addsitedir(str(ROOT/'builddeps'))
sys.path[:0] = [str(ROOT), str(ROOT/'vendor')]
os.environ['VHS_STUDIO_OFFLINE'] = '1'
GUARD = '''import os,sys
os.environ['VHS_STUDIO_OFFLINE']='1'
def deny_network(event,args):
    if event in ('socket.connect','socket.connect_ex','socket.getaddrinfo','socket.gethostbyname','socket.gethostbyaddr','socket.sendto','socket.bind'):
        raise PermissionError('Network disabled for VHS Studio integration checks')
sys.addaudithook(deny_network)
'''
exec(compile(GUARD, '<VHS Studio integration network guard>', 'exec'))


@contextmanager
def workspace(name):
    text = os.environ.get('VHS_STUDIO_TEST_VIDEO')
    if not text:
        raise unittest.SkipTest('Set VHS_STUDIO_TEST_VIDEO to an explicitly approved Desktop video.')
    source = Path(text).expanduser().resolve()
    if not source.is_file() or not source.is_relative_to((Path.home()/'Desktop').resolve()):
        raise ValueError('VHS_STUDIO_TEST_VIDEO must name an existing video on your Desktop.')
    before = (source.stat().st_size, source.stat().st_mtime_ns)
    checks = ROOT/'.checks'
    checks.mkdir(exist_ok=True)
    saved = {key: os.environ.get(key) for key in ('VHS_STUDIO_STATE_DIR', 'PYTHONPATH', 'TEMP', 'TMP')}
    with tempfile.TemporaryDirectory(prefix=name+'-', dir=checks) as directory:
        base = Path(directory)
        guard = base/'no-net'
        guard.mkdir()
        (guard/'sitecustomize.py').write_text(GUARD, encoding='utf8')
        temporary = base/'temp'
        temporary.mkdir()
        os.environ.update(VHS_STUDIO_STATE_DIR=str(base/'state'),
                          PYTHONPATH=os.pathsep.join([str(guard), *sys.path]), TEMP=str(temporary), TMP=str(temporary))
        try:
            yield base, source
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            assert (source.stat().st_size, source.stat().st_mtime_ns) == before, 'Desktop source changed'


def excerpt(source, target, seconds=3):
    import engine
    info = engine.probe(source)
    order = info['video'].get('field_order', 'unknown')
    field = ['-field_order', order] if order in ('tt', 'bb', 'tb', 'bt', 'progressive') else []
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(engine.FFMPEG), '-n', '-nostdin', '-v', 'error', '-ss', '1', '-i', str(source),
                    '-t', str(min(seconds, max(.1, info['seconds']-1))), '-map', '0:v:0', '-map', '0:a?',
                    '-c:v', 'ffv1', '-level', '3', *field, '-c:a', 'pcm_s16le', str(target)],
                   check=True, timeout=45, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return target


def wait_job(serve, job_id, timeout=90):
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        state = serve(request=dict(tool='get_job_status', arguments=dict(job_id=job_id)))
        if not state['running']:
            return state
        time.sleep(.1)
    serve(request=dict(tool='cancel_job', arguments=dict(job_id=job_id)))
    raise AssertionError('Integration job timed out; cancellation requested.')


def dispose(window):
    for timer in window.tk.call('after', 'info'):
        window.tk.call('after', 'cancel', timer)
    window.destroy()


def run(check):
    try:
        check()
    except unittest.SkipTest as error:
        print('SKIP:', error)
