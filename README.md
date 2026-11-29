# VHS Studio

**Restore digitised VHS family recordings with a simple Windows interface.**

Correct interlacing, enhance details and find on-screen dates to make old family
recordings easier to watch and organise. The app speaks **English and German**.

![VHS Studio on Windows: restoration workflow, recording queue and cassette progress indicator](assets/screenshots/vhs-studio.png)

*The interface with example recordings and generic folders. No personal footage
or private computer paths are shown.*

> I'm a software engineer, but my free time is limited. I'm building VHS Studio
> with AI coding agents — essentially vibe-coding — to turn a personal restoration
> workflow into a tool others can use.
>
> This is an early release. Test on copies of your footage and inspect the results.
> Contributions, careful reviews and reproducible bug reports are welcome.

## Download

Get the latest files from [Releases](https://github.com/xxjonesriderxx/VHS-Studio/releases/latest):

| Download | Choose this when… |
| --- | --- |
| **Portable ZIP** | You want the launcher with its documentation. Extract the folder and run the EXE. Internet is needed on first use. |
| **Standalone EXE** | You prefer one file. Python and required components download directly from their original providers on first use. |

This release distributes the project's own launcher and app sources. It obtains
a pinned Python runtime from Astral's Python Build Standalone project, original
Python wheels from PyPI, and video components from their upstream providers.
Downloads are checked against pinned SHA-256 hashes and stay in your user folder.
No administrator rights or system-wide installation are required. Components
already downloaded can be reused offline. A prefilled, fully offline bundle is
not included in this release. The app checks for updates at startup and waits for
running tasks before applying them.

## What you can do

- **Correct interlacing:** QTGMC for quality, or BWDIF for faster processing.
- **Try a short excerpt:** compare the original and selected restoration in a
  synchronized, moving side-by-side preview before processing a whole tape.
  Previews are silent, temporary and deleted when their window closes.
- **Enhance details:** local OpenProteus 2× upscaling on a suitable Vulkan GPU.
- **Read date stamps:** adjustable OCR sampling to find different recording days
  inside one digitised tape. The default reads just the four corners; adjust
  corner sizes, select the top/bottom bands or choose your own region. Choose the camera's date format;
  two-digit years require an explicit century rule. Changed profiles scan
  separately and preserve previous observations.
- **Check dates yourself:** inspect neighboring frames and a magnified stamp,
  then confirm, correct, reject or mark a reading uncertain with a rationale.
  Time groups and filters make long lists easier to review.
- **Review with AI:** copy a local review prompt; an agent can inspect frames and
  write back dates, boundaries, uncertainty and its provider/model attribution.
- **Keep family context:** save a recording's title, approximate date, place and
  memories separately from camera readings. Add manual time markers and export
  a plain-text jump list; this does not change the video.
- **Choose the output:** AV1/10-bit for efficient compression, HEVC/H.265/10-bit
  (the default), or H.264/8-bit for broader playback compatibility, all with AAC.
  AV1 can take longer to encode. 10-bit preserves processing precision, not extra
  captured VHS detail or HDR. Actual device support
  still varies. A small `.vhs.json` archive pass records source/output checksums
  and processing choices beside each generated video.
- **Run in the background:** two Windows priority policies, optional login startup and Windows
  notifications for start, completion and errors. The local jobs window includes
  GUI, API and login runs. Pause after the current video and resume the remaining
  files as a new job; completed files are kept.
- **See the plan:** inspect intended outputs, archive moves, existing-file
  conflicts and required components before starting.
- **Automate locally:** 26 tools through standard MCP or the same JSON command
  interface, covering processing, previews, live status, date reviews, notes,
  time markers and saved settings. See [AI-CONTROL.md](AI-CONTROL.md).

**OCR is a clue, not a verified date.** Camera clocks can be wrong too. Raw
readings are preserved separately from AI reviews. The app does not automatically
cut videos or send footage to an AI provider.

## Getting started

1. Choose your recordings and an output folder.
2. Enable the restoration steps you want.
3. Check the files, inspect the processing plan and try a short preview.
4. Start restoration and review the resulting video. The start controls stay
   accessible while the main content scrolls on smaller screens.

Export preserves source files. Optional family-archive mode moves previous
versions into archive folders after verification. New archives use English folder
names; existing German archive folders are recognised and reused. Missing
structures can be created directly from the interface.

Settings are remembered locally. Login startup is off until you enable it and
uses a separate saved profile. Windows may suppress notifications under Do Not
Disturb. Choose **In the background** for low CPU/disk priority or **Finish
quickly** for normal priority. Both may use spare CPU time on all eligible cores.
The work policy can change while a job runs. It does not cap GPU load or guarantee
uninterrupted gaming. Verified successes are recorded after each recording;
language, notification and work-policy changes do not make them pending again.

OCR data, reviews and logs live under the destination's
`_Administration/VHS-Studio` folder, or its existing German `_Verwaltung`
equivalent. SQLite is the source of truth; JSON and CSV exports are included.
The Date findings table refreshes automatically. Double-click a row for evidence
and review history.

**Recording notes** holds your own title, approximate date, place and memories
for a selected video. These are separate from recognised camera dates. Manual
time markers remember moments without cutting the footage. First-use hints
explain the optional features; turn them off or replay the introduction under
**How it works → Introduction and guidance**.

Manual reviews preserve the raw OCR text and its full review history. Frame
navigation shows requested positions in seconds; it does not certify an exact
frame boundary. Family cards live in the separate `VHS-Library.sqlite3` beside
the OCR database. Cards and markers identify one exact source file by path,
size and modification time. During the app's verified archive moves, existing
cards and markers follow the same physical file to its archive location.
They are not inherited by newly rendered versions or arbitrary external moves.
Conflicting metadata is preserved and reported in the run log. Text jump lists
apply to that exact video timeline.

The jobs window can create a small support summary after showing its exact
contents. It contains outcome counts, program version and run origin; it excludes
footage, images, filenames, personal paths, family notes and raw error messages.
Nothing is uploaded automatically.

## Requirements

Windows 10/11 x64 is the current target. QTGMC requires supported CPU features;
OpenProteus needs a compatible Vulkan graphics driver. Date OCR uses Windows OCR
and an available recognition language. Other systems are not yet validated.

## Development

Build the launcher on Windows with Python 3.12+ and the Windows .NET Framework
C# compiler. The build embeds only the project's own source files and metadata:

```powershell
python build_bootstrap.py
```

The build creates the launcher in `bootstrap-dist/`. Dependency versions,
original download sources and checksums are pinned in the manifests. Binaries,
weights, local settings, databases, logs and family footage are excluded from Git.
Please keep personal files and paths out of public issue reports.

Run the source and security checks before building:

```powershell
python -m unittest test_repository test_security test_i18n test_preferences test_work_policy test_local_jobs test_local_jobs_refresh test_preflight test_preview test_product_review test_ocr_options test_ocr_profiles test_windows_ocr
python test_updates.py
```

With the app's dependencies already available, `python -m unittest
test_product_ui` checks the compact layout, language switching and UI integration.
Set `VHS_STUDIO_TEST_VIDEO` to an explicitly approved local test video to enable
the optional real-media preview checks. They use temporary excerpts, preserve
the source and clean up their media after running. No personal footage belongs
in the repository or a public test fixture.

The optional `check_review.py`, `check_feedback.py` and `check_preferences.py`
integration scripts require that test video to be on the Desktop. They create
short temporary excerpts, isolated settings and a private test login shortcut;
they never install a real login-startup entry. The MCP tool registration and
JSON interface are checked locally. The separate `--mcp-handshake` check may be
skipped by a strict socket guard because Windows' async runtime uses a socketpair
internally, even though the MCP transport itself is stdio.

For strictly local testing, set `VHS_STUDIO_OFFLINE=1`. The launcher, dependency
setup, component preparation and updater refuse downloads in this mode; already
prepared components remain usable. No administrator access is needed.

## License and credits

Original app code: **MIT** — see [LICENSE](LICENSE). Third-party tools, libraries
and model weights retain their own licenses; their redistribution and source-code
requirements still apply. See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

**OpenProteus by SiroSky uses CC BY-NC 4.0, including a noncommercial restriction.**
It does not share the application's MIT license. The NCNN conversion comes from
REAL Video Enhancer's model releases; no endorsement is implied.

Thanks to [FFmpeg](https://ffmpeg.org/),
[VapourSynth](https://github.com/vapoursynth/vapoursynth),
[vs-jetpack](https://github.com/Jaded-Encoding-Thaumaturgy/vs-jetpack),
[CustomTkinter](https://github.com/TomSchimansky/CustomTkinter),
[OpenProteus](https://github.com/Sirosky/Upscale-Hub/releases/tag/OpenProteus) and
[upscale-ncnn-py](https://pypi.org/project/upscale-ncnn-py/).

Provided without warranty. Restoration cannot recover detail that was never
captured, and AI enhancement can introduce errors.
