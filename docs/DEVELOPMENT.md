# Development

VHS Studio targets Windows 10/11 x64 and Python 3.12+. The source checkout,
portable source launcher and frozen application use the same application code.

## Repository layout

```text
src/vhs_studio/
  app.py              GUI and command-line dispatch
  automation.py       direct JSON automation and discovery
  mcp_server.py       standard MCP tools
  paths.py            shared source/frozen resource and entry locations
  ui/                 windows, controls, artwork and guidance
  media/              encoding, previews, frame extraction and provenance
  ocr/                profiles, recognition, findings and visual reviews
  data/               preferences, archive layout and recording notes
  jobs/               registry, live observation and work policies
  runtime/            components, updates, dependency setup and notifications
tests/                unit tests and optional local integration checks
tools/                source-only builds, packaging and local checks
  bootstrap/          Windows C# launcher and asInvoker manifest
docs/                 automation guide and third-party notices
assets/               first-party icon and screenshots
```

The root `app.py` is a small compatibility entry point. `README.md`, `LICENSE`,
`AGENTS.md`, `SECURITY.md`, `pyproject.toml` and dependency locks remain at the
repository root. Runtime caches, footage, diagnostics and test renders are not
source files and must never be added to Git.

## Run from source

Use an environment with the app dependencies from the hash-locked
`bootstrap-requirements.txt`. No globally installed Python packages or
administrator access are required by the portable app. For a source checkout,
set the package search path once:

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
python app.py
python -m vhs_studio --describe
```

An editable installation also exposes the `vhs-studio` entry point. The package
version is derived from the single date-based `VERSION` value, using dots for
Python package metadata. No second version needs to be maintained.

## Interface languages

The UTF-8 files in `src/vhs_studio/locales/` contain the interface text. To add
a language, copy `en.properties` to a file named for the language code and
translate the values, including `language.name`. Keep the keys and named
placeholders such as `{count}`. The menu and build pick up the file
automatically. Use `\n` for line breaks and `\\` for a literal backslash.
Use `\u0020` for a space at the end of a value. Missing entries use English.

Optional local `builddeps/` and `vendor/` development dependencies are discovered
in one place, `vhs_studio.paths`; application modules use normal package imports.
`python -S` bypasses this convenience to check the standard-library-only test
coverage. Frozen applications resolve resources from their extracted bundle.

## Tests

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
$env:VHS_STUDIO_OFFLINE = '1'
python -m unittest discover -s tests -t .
```

GUI and MCP checks skip when their optional application dependencies are absent.
Media integration checks also need explicitly supplied local fixtures. Source CI
runs the automatic upscaling tests with NumPy and OpenCV alongside configuration,
database, scheduling, publication-plan, security, parsing and update checks.

Set `VHS_STUDIO_TEST_VIDEO` to an explicitly approved Desktop recording for real
preview checks. Tests use temporary excerpts, preserve the recording and clean
up generated media. The optional `python -m tools.make_fixture` creates synthetic
archive-test footage under `.checks/fixtures/`; no family footage belongs in the
repository. Local checks such as `python -m tools.check_feedback` and
`python -m tools.check_preferences` use isolated settings and temporary outputs.
The optional MCP handshake can be blocked by a strict socket audit because the
Windows async runtime creates a local wakeup socketpair.

## Build and package

```powershell
python -m tools.build_bootstrap
python -m tools.package_bootstrap
```

The source-only builder requires the Windows .NET Framework C# compiler and
embeds only the explicit `SOURCE_FILES` allowlist. It preserves package
subdirectories inside the payload. The launcher validates extraction paths and
creates their parent directories before writing files. It starts the root entry
point for GUI, workers, dependency setup, CLI and MCP.

The launcher keeps application code in a separate cache for each build. It
shares a private environment under `%LOCALAPPDATA%\VHS Studio\envs` across
builds with the same Python archive and requirements digests. It can also
reuse a matching environment in an older build's cache in place. Keep that
cache while it is in use. A changed Python archive or package lock gets a
separate environment so active workers can finish with their original packages.

With the source launcher, a registered restoration can keep using its original
versioned payload and job directory while the GUI updates. The new GUI observes
the same job ID. Leave those payloads and shared job data readable by both
versions until their workers finish. Incompatible shared schema migrations
require an idle update.

Constant-frame-rate restorations can keep verified video segments under
`.vhs-resume` in the output folder. Segment manifests are committed after the
encoded files are flushed. A replacement worker starts after the last verified
range. To stop gracefully, choose to keep progress from the Stop run dialog.
Open Jobs and choose Resume to pick up the restoration. If a stage cannot
verify the source timing, the app shows that the stage will restart from its
beginning. Use disposable clips and stop the worker process tree to test hard
interruptions without rebooting Windows.

The publication journal carries an ID for each attempt. Recovery checks the
matching completion receipt and the outputs before removing the journal. If
the operation was interrupted during publication or OCR, recovery can reverse
the file moves and reuse the verified render. File checks leave journals alone.
Keep the checkpoint recipe compatible across interface updates. Increment its
schema when a change would produce different frames with the same model,
dependencies and job settings.

Build output goes to `bootstrap-dist/`. Dependency setup and component downloads
are refused with `VHS_STUDIO_OFFLINE=1`; already prepared components still work.
The source-only assets are distinct from a fully offline bundle. Third-party
redistribution requirements remain described in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

See [AI-CONTROL.md](AI-CONTROL.md) for the provider-independent API/MCP contract.
