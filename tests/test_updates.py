"""Date-version and updater integrity/rollback checks using dummy files only."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from vhs_studio.runtime import app_updates as updates
from datetime import date,timedelta
from vhs_studio.app_version import VERSION

class UpdateTests(unittest.TestCase):
    def test_instance_check_distinguishes_own_launcher_from_another(self):
        target = Path('VHS Studio.exe').resolve()
        redirector = SimpleNamespace(pid=101, exe=lambda: str(Path('python.exe').resolve()))
        launcher = SimpleNamespace(pid=102, exe=lambda: str(target),
                                   info={'pid': 102, 'exe': str(target)})
        second = SimpleNamespace(info={'pid': 103, 'exe': str(target)})
        current = SimpleNamespace(parents=lambda: [redirector, launcher])
        psutil = SimpleNamespace(Process=lambda: current, Error=OSError, process_iter=lambda _: [launcher])
        with (patch.dict(sys.modules, {'psutil': psutil}),
              patch.object(updates, 'running_executable', return_value=target)):
            self.assertEqual(updates._launcher_ancestors(target), [launcher.pid])
            self.assertFalse(updates.other_instances())
            psutil.process_iter = lambda _: [launcher, second]
            self.assertTrue(updates.other_instances())

    def test_write_probe_requests_elevation_only_for_permission_failure(self):
        target = Path('VHS Studio.exe')
        with patch.object(updates.os, 'open', side_effect=PermissionError):
            self.assertTrue(updates.needs_elevation(target))
        with patch.object(updates.os, 'open', side_effect=FileNotFoundError):
            with self.assertRaises(FileNotFoundError):
                updates.needs_elevation(target)

    def test_write_probe_does_not_retry_denied_directory(self):
        # Unelevated administrators get os.access(dir, W_OK) == True on Windows,
        # which kept tempfile.TemporaryFile retrying until TMP_MAX.
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'VHS Studio.exe'
            with patch.object(updates.os, 'access', return_value=True), \
                    patch.object(updates.os, 'open', side_effect=PermissionError) as attempt, \
                    patch('tempfile.TMP_MAX', 5):
                self.assertTrue(updates.needs_elevation(target))
                attempt.assert_called_once()
            self.assertFalse(updates.needs_elevation(target))
            self.assertEqual(list(Path(folder).iterdir()), [])

    @unittest.skipUnless(sys.platform == 'win32', 'Requires the Windows update helper')
    def test_cancelled_uac_leaves_the_original_open(self):
        try:
            from win32com.shell import shell
            import win32api
            import winerror
        except ImportError:
            self.skipTest('Requires pywin32 to simulate the Windows consent dialog')

        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'VHS Studio.exe'
            staged = Path(folder) / 'new.exe'
            target.write_bytes(b'old')
            staged.write_bytes(b'new')
            with (patch.object(updates, 'running_executable', return_value=target),
                  patch.object(shell, 'ShellExecuteEx', side_effect=win32api.error(
                      winerror.ERROR_CANCELLED, 'ShellExecuteEx', 'Cancelled')) as elevation,
                  patch.object(updates.subprocess, 'Popen') as launch):
                self.assertEqual(updates.launch_helper(staged, {'sha256': updates.digest(staged)}, elevate=True),
                                 'cancelled')
                self.assertEqual(elevation.call_args.kwargs['lpVerb'], 'runas')
                self.assertTrue(elevation.call_args.kwargs['lpFile'].endswith('powershell.exe'))
                launch.assert_not_called()
            self.assertEqual(target.read_bytes(), b'old')
            self.assertEqual(sorted(p.name for p in Path(folder).iterdir()), ['VHS Studio.exe', 'new.exe'])

    @unittest.skipUnless(sys.platform == 'win32', 'Requires Windows PowerShell')
    def test_windows_replacement_verifies_copy_before_replacing(self):
        powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "VHS Studio's ü.exe"
            staged = Path(folder) / 'new.exe'
            backup = target.with_name(target.name + '.previous')
            target.write_bytes(b'old')
            backup.write_bytes(b'previous backup')
            staged.write_bytes(b'new')
            data = {'old_sha256': updates.digest(target), 'new_sha256': '0' * 64}
            decision = Path(folder) / 'decision.txt'

            def replace():
                command = updates._elevated_command(staged, target, data, [], decision)
                return subprocess.run([str(powershell), '-NoProfile', '-NonInteractive',
                                       '-EncodedCommand', command], capture_output=True, timeout=30)

            decision.write_text('abort', 'ascii')
            self.assertEqual(replace().returncode, 2)
            self.assertEqual(target.read_bytes(), b'old')
            decision.write_text('apply', 'ascii')
            failed = replace()
            self.assertEqual(failed.returncode, 4, failed.stderr)
            self.assertEqual(target.read_bytes(), b'old')
            self.assertEqual(backup.read_bytes(), b'previous backup')
            data['new_sha256'] = updates.digest(staged)
            success = replace()
            self.assertEqual(success.returncode, 0, success.stderr)
            self.assertEqual(target.read_bytes(), b'new')
            self.assertEqual(backup.read_bytes(), b'old')
            self.assertFalse(list(Path(folder).glob('*.update')))

    @unittest.skipUnless(sys.platform == 'win32', 'Requires Windows restart handling')
    def test_elevated_replacement_restarts_from_the_ordinary_helper(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'VHS Studio.exe'
            staged = Path(folder) / 'new.exe'
            target.write_bytes(b'old')
            staged.write_bytes(b'new')
            restart_target = target.resolve()
            request = Path(folder) / 'request.json'
            data = dict(target=str(target), old_sha256=updates.digest(target), new_sha256=updates.digest(staged),
                        elevated_pid=99999, restart_args=[])
            request.write_text(json.dumps(data), 'utf8')
            (Path(folder) / 'decision.txt').write_text('apply', 'ascii')
            with (patch.object(updates, 'running_executable', return_value=staged),
                  patch.object(updates, '_wait_for_elevated') as wait, patch.object(updates, '_restart') as restart,
                  patch.object(updates, '_show_elevated_failure')):
                updates.apply(request)
                wait.assert_called_once_with(99999)
                restart.assert_called_once_with(restart_target, ['--skip-update'])
                restart.reset_mock()
                target.write_bytes(b'new')
                updates.apply(request)
                restart.assert_called_once_with(restart_target, [])

    @unittest.skipUnless(sys.platform == 'win32', 'Requires Windows update coordination')
    def test_elevation_stops_if_a_job_starts_after_consent(self):
        try:
            import psutil
        except ImportError:
            self.skipTest('Requires the app dependencies to simulate the protected launch')
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'VHS Studio.exe'
            staged = Path(folder) / 'new.exe'
            target.write_bytes(b'old')
            staged.write_bytes(b'new')
            with (patch.object(updates, 'running_executable', return_value=target),
                  patch.object(updates, '_launch_elevated', return_value=123) as elevation,
                  patch.object(updates.subprocess, 'Popen') as launch):
                outcome = updates.launch_helper(staged, {'sha256': updates.digest(staged)},
                                                elevate=True, can_apply=lambda: False)
                self.assertEqual(outcome, 'blocked')
                self.assertEqual(elevation.call_args.args[-1].read_text('ascii'), 'abort')
                launch.assert_not_called()
                self.assertEqual(target.read_bytes(), b'old')
                launch.side_effect = OSError('simulated restart helper failure')
                with self.assertRaises(OSError):
                    updates.launch_helper(staged, {'sha256': updates.digest(staged)}, elevate=True)
                self.assertEqual(elevation.call_args.args[-1].read_text('ascii'), 'abort')

    def test_date_versions_and_verified_update_rollback(self):
        future_version=(date.fromisoformat('-'.join(VERSION.split('-')[:3]))+timedelta(days=1)).isoformat()

        assert updates.version_key('2026-11-25')<updates.version_key('2026-11-25-2')<updates.version_key('2026-11-26')
        for bad in ('v1.0.0','2026-02-30','2026-11','2026-11-25-beta'):
            try:
                updates.version_key(bad)
                raise AssertionError('Invalid release accepted')
            except ValueError:
                pass

        blob=b'SYNTHETIC UPDATE, NOT EXECUTABLE'
        checksum=hashlib.sha256(blob).hexdigest()
        with patch.dict(os.environ,{'VHS_STUDIO_BOOTSTRAP':'1','VHS_STUDIO_EXE':str(Path('launcher.exe').resolve())}),patch.object(sys,'executable',str(Path('python.exe').resolve())):
            assert updates.running_executable().name=='launcher.exe'
            with patch.dict(os.environ,{'VHS_STUDIO_EXE':str(Path('python.exe').resolve())}):
                try:
                    updates.running_executable()
                    raise AssertionError('Bootstrap attempted to update Python')
                except ValueError:
                    pass
        release=dict(draft=False,prerelease=False,tag_name=future_version,assets=[dict(
            name=f'VHS-Studio-{future_version}.exe',size=len(blob),digest='sha256:'+checksum,
            browser_download_url=f'https://github.com/xxjonesriderxx/VHS-Studio/releases/download/{future_version}/VHS-Studio-{future_version}.exe')])
        class Response(io.BytesIO):
            pass
        class Opener:
            def open(self,request,**kwargs):
                return Response(json.dumps(release).encode() if 'api.github.com' in request.full_url else blob)
        with tempfile.TemporaryDirectory(prefix='VHS-update-check-') as folder:
            root=Path(folder)
            with patch.dict(os.environ,{'LOCALAPPDATA':str(root),'VHS_STUDIO_OFFLINE':'0'}),patch.object(updates,'opener',return_value=Opener()):
                info=updates.latest();assert info['version']==future_version
                staged=updates.stage(info);assert staged.read_bytes()==blob
                original=root/'original.exe';original.write_bytes(b'ORIGINAL DUMMY')
                request=root/'request.json'
                data=dict(target=str(original),old_sha256=updates.digest(original),new_sha256=checksum,restart_args=[])
                request.write_text(json.dumps(data))
                with patch.object(sys,'executable',str(staged)),patch.object(updates.subprocess,'Popen') as launch:
                    updates.apply(request)
                    launch.assert_called_once()
                assert original.read_bytes()==blob
                assert original.with_name('original.exe.previous').read_bytes()==b'ORIGINAL DUMMY'
                original.write_bytes(b'ORIGINAL DUMMY')
                data['restart_args'] = ['--observe-job', '1'*32]
                request.write_text(json.dumps(data))
                with patch.object(sys,'executable',str(staged)), patch.object(
                        updates.subprocess,'Popen',side_effect=[OSError('simulated launch failure'), None]) as launch:
                    updates.apply(request)
                    self.assertEqual(launch.call_args.args[0][1:],
                                     [*data['restart_args'], '--skip-update', '--update-failed'])
                assert original.read_bytes()==b'ORIGINAL DUMMY'
                self.assertFalse(json.loads((root/'update-result.json').read_text('utf8'))['ok'])
                self.assertFalse(list(root.glob('*.update')))
                release['assets'][0]['digest']='sha256:'+('0'*64)
                info=updates.latest()
                try:
                    updates.stage(info)
                    raise AssertionError('Checksum mismatch accepted')
                except ValueError:
                    pass
        with patch.dict(os.environ,{'VHS_STUDIO_OFFLINE':'1'}),patch.object(updates,'opener') as network:
            assert updates.latest() is None
            try:
                updates.stage({})
                raise AssertionError('Offline mode attempted an update')
            except RuntimeError:
                pass
            network.assert_not_called()


if __name__=='__main__':unittest.main()
