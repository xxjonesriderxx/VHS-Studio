"""Build the source-only Windows launcher using the system .NET Framework compiler."""
from vhs_studio.paths import resource_root
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from vhs_studio.app_version import VERSION

ROOT = resource_root()
SOURCE_FILES = (
    'app.py',
    'src/vhs_studio/__init__.py',
    'src/vhs_studio/__main__.py',
    'src/vhs_studio/app.py',
    'src/vhs_studio/app_version.py',
    'src/vhs_studio/automation.py',
    'src/vhs_studio/data/__init__.py',
    'src/vhs_studio/data/archive_layout.py',
    'src/vhs_studio/data/library_store.py',
    'src/vhs_studio/data/preferences.py',
    'src/vhs_studio/i18n.py',
    'src/vhs_studio/jobs/__init__.py',
    'src/vhs_studio/jobs/job_observer.py',
    'src/vhs_studio/jobs/local_jobs.py',
    'src/vhs_studio/jobs/startup_queue.py',
    'src/vhs_studio/jobs/work_policy.py',
    'src/vhs_studio/mcp_server.py',
    'src/vhs_studio/media/__init__.py',
    'src/vhs_studio/media/archive_pass.py',
    'src/vhs_studio/media/auto_upscale.py',
    'src/vhs_studio/media/checkpoints.py',
    'src/vhs_studio/media/engine.py',
    'src/vhs_studio/media/inference_backend.py',
    'src/vhs_studio/media/models.py',
    'src/vhs_studio/media/preflight.py',
    'src/vhs_studio/media/preview.py',
    'src/vhs_studio/media/qtgmc_limit.py',
    'src/vhs_studio/media/review_frames.py',
    'src/vhs_studio/ocr/__init__.py',
    'src/vhs_studio/ocr/findings.py',
    'src/vhs_studio/ocr/ocr_options.py',
    'src/vhs_studio/ocr/ocr_profiles.py',
    'src/vhs_studio/ocr/review.py',
    'src/vhs_studio/ocr/review_store.py',
    'src/vhs_studio/ocr/windows_ocr.py',
    'src/vhs_studio/paths.py',
    'src/vhs_studio/runtime/__init__.py',
    'src/vhs_studio/runtime/app_updates.py',
    'src/vhs_studio/runtime/bootstrap_setup.py',
    'src/vhs_studio/runtime/notifications.py',
    'src/vhs_studio/runtime/runtime_components.py',
    'src/vhs_studio/ui/__init__.py',
    'src/vhs_studio/ui/app_identity.py',
    'src/vhs_studio/ui/cassette_art.py',
    'src/vhs_studio/ui/icon.py',
    'src/vhs_studio/ui/local_jobs_ui.py',
    'src/vhs_studio/ui/ocr_options_ui.py',
    'src/vhs_studio/ui/preview_ui.py',
    'src/vhs_studio/ui/review_ui.py',
    'src/vhs_studio/ui/startup_tray.py',
    'src/vhs_studio/ui/tape_progress.py',
    'src/vhs_studio/ui/ui_controls.py',
    'src/vhs_studio/ui/ui_guidance.py',
    'src/vhs_studio/ui/ui_icons.py',
    'src/vhs_studio/ui/ui_lifecycle.py',
    'src/vhs_studio/ui/ui_theme.py',
    'assets/app.ico',
    'bootstrap-lock.json',
    'bootstrap-requirements.txt',
    'runtime-manifest.json',
    'LICENSE',
    'README.md',
    'docs/AI-CONTROL.md',
    'docs/DEVELOPMENT.md',
    'docs/THIRD-PARTY-NOTICES.md',
) + tuple(path.relative_to(ROOT).as_posix()
          for path in sorted((ROOT / 'src/vhs_studio/locales').glob('*.properties')))


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build(output):
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    lock_path = ROOT / "bootstrap-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8-sig"))
    if lock["version"] != VERSION or lock["requirements_sha256"] != sha256(ROOT / "bootstrap-requirements.txt"):
        raise ValueError("Release version or requirements digest does not match bootstrap-lock.json")
    year, month, day, *build_number = VERSION.split("-")
    file_version = ".".join(str(int(n)) for n in (year, month, day, *(build_number or ["0"])))
    with tempfile.TemporaryDirectory(prefix="vhs-launcher-") as temp:
        stage = Path(temp)
        payload = stage / "payload.zip"
        with zipfile.ZipFile(payload, "w") as archive:
            for name in SOURCE_FILES:
                info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, (ROOT / name).read_bytes())
        metadata = stage / "BuildInfo.cs"
        metadata.write_text(
            'using System.Reflection;\n'
            '[assembly: AssemblyTitle("VHS Studio")]\n'
            '[assembly: AssemblyProduct("VHS Studio")]\n'
            f'[assembly: AssemblyFileVersion("{file_version}")]\n'
            f'[assembly: AssemblyVersion("{file_version}")]\n'
            'internal static class BuildInfo {\n'
            f'    internal const string PayloadHash = "{sha256(payload)}";\n'
            '}\n', encoding="utf-8",
        )
        built = stage / "VHS Studio.exe"
        shutil.copyfile(ROOT / 'assets/app.ico', stage / 'app.ico')
        args = [str(compiler), "/nologo", "/target:winexe", "/platform:x64",
                "/optimize+", "/debug-", "/utf8output", "/out:" + str(built),
                "/win32icon:" + str(stage / 'app.ico'),
                "/win32manifest:" + str(ROOT / "tools/bootstrap/asInvoker.manifest"),
                "/resource:" + str(payload) + ",payload.zip",
                "/resource:" + str(lock_path) + ",bootstrap-lock.json"]
        for name in ("System", "System.Core", "System.Drawing", "System.Windows.Forms",
                     "System.Web.Extensions", "System.IO.Compression"):
            args.append("/reference:" + name + ".dll")
        args.extend((str(ROOT / "tools/bootstrap/Launcher.cs"), str(metadata)))
        subprocess.run(args, check=True, cwd=ROOT)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".tmp", delete=False) as tmp:
            staged = Path(tmp.name)
        try:
            shutil.copyfile(built, staged)
            os.replace(staged, output)
        finally:
            staged.unlink(missing_ok=True)
    print(f"{output.name}  {output.stat().st_size} bytes  sha256={sha256(output)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        default=ROOT / "bootstrap-dist" / f"VHS-Studio-{VERSION}.exe")
    build(parser.parse_args().output.resolve())
