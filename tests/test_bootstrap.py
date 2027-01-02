"""Check the Windows launcher's environment selection without downloading packages."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import build_bootstrap
from vhs_studio.runtime import bootstrap_setup


@unittest.skipUnless(sys.platform == 'win32', 'Requires the Windows launcher')
class BootstrapTests(unittest.TestCase):
    def test_environment_reuse_across_payloads(self):
        lock = json.loads((build_bootstrap.ROOT / 'bootstrap-lock.json').read_text('utf8'))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'VHS Studio'
            exe = Path(folder) / 'launcher.exe'
            build_bootstrap.build(exe)
            runtime = root / 'runtime' / lock['python']['sha256'] / 'python'
            runtime.mkdir(parents=True)
            # Stand in for both interpreters. Report setup's destination or the launched executable.
            probe = Path(folder) / 'probe.cs'
            probe.write_text('''using System;
class Probe {
    static void Main() {
        System.IO.File.WriteAllText(Environment.GetEnvironmentVariable("PROBE_RESULT"),
            Environment.GetEnvironmentVariable("VHS_STUDIO_PACKAGE_DIR") ??
            System.Reflection.Assembly.GetExecutingAssembly().Location);
    }
}''', encoding='utf8')
            compiler = Path(os.environ['SystemRoot']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
            subprocess.run([compiler, '/nologo', '/out:' + str(runtime / 'python.exe'), probe], check=True)
            result = root / 'result.txt'
            env = dict(os.environ, LOCALAPPDATA=folder, VHS_STUDIO_OFFLINE='1', PROBE_RESULT=str(result))
            env.pop('VHS_STUDIO_PACKAGE_DIR', None)

            def launch(code):
                result.unlink(missing_ok=True)
                proc = subprocess.run([exe, '--describe'], env=env, capture_output=True, timeout=30)
                self.assertEqual(proc.returncode, code, proc.stderr)
                return Path(result.read_text('utf8'))

            old = root / 'cache' / ('2025-01-01-' + 'a' * 20) / 'app'
            marker = old / '.bootstrap-ready'
            venv = old / '.venv'
            (venv / 'Lib/site-packages').mkdir(parents=True)
            (venv / 'Scripts').mkdir()
            shutil.copyfile(runtime / 'python.exe', venv / 'Scripts/python.exe')
            cfg = venv / 'pyvenv.cfg'
            cfg.write_text(f'home = {runtime}\ninclude-system-site-packages = false\n', encoding='utf8')
            marker.write_text(lock['requirements_sha256'], encoding='ascii')
            self.assertEqual(launch(0), venv / 'Scripts/python.exe')
            marker.write_text('0' * 64, encoding='ascii')
            shared = launch(1)  # The probe never completes setup.
            self.assertEqual(shared.parent, root / 'envs')
            marker.write_text(lock['requirements_sha256'], encoding='ascii')
            cfg.write_text('home = other\ninclude-system-site-packages = false\n', encoding='utf8')
            self.assertEqual(launch(1), shared)
            cfg.write_text(f'home = {runtime}\ninclude-system-site-packages = false\n', encoding='utf8')
            shared.parent.mkdir()
            old.rename(shared)
            self.assertEqual(launch(0), shared / '.venv/Scripts/python.exe')

    def test_setup_marks_only_checked_shared_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            packages = Path(folder) / 'packages'
            marker = packages / '.bootstrap-ready'
            for name in ('bootstrap-lock.json', 'bootstrap-requirements.txt'):
                shutil.copyfile(build_bootstrap.ROOT / name, Path(folder) / name)
            with (patch('vhs_studio.paths.resource_root', return_value=Path(folder)),
                  patch.dict(os.environ, VHS_STUDIO_PACKAGE_DIR=str(packages), VHS_STUDIO_OFFLINE='0'),
                  patch.object(bootstrap_setup.venv.EnvBuilder, 'create', side_effect=lambda p: p.mkdir(parents=True, exist_ok=True)),
                  patch.object(bootstrap_setup.subprocess, 'run') as run):
                run.side_effect = [None, None, subprocess.CalledProcessError(1, 'imports')]
                with self.assertRaises(subprocess.CalledProcessError):
                    bootstrap_setup.main()
                self.assertFalse(marker.exists())
                run.side_effect = None
                bootstrap_setup.main()
                self.assertEqual(run.call_args.args[0][0], str(packages / '.venv/Scripts/python.exe'))
                self.assertEqual(marker.read_text('ascii').strip(),
                                 build_bootstrap.sha256(build_bootstrap.ROOT / 'bootstrap-requirements.txt'))
