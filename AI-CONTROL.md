# VHS Studio: provider-independent local automation

This interface works with any agent capable of running a local program or
connecting to a standard MCP stdio server. It has no dependency on an AI vendor,
model, subscription or API key. A web chat without local tools cannot access
local files or start this application merely because it is running.

## Discover and inspect

`"C:\path\VHS Studio.exe" --describe` returns JSON containing the agent guide,
option schema, defaults and CPU topology. With a windowed executable, invoke
using inherited stdout pipes (e.g. Python subprocess capture_output); a console
window is not opened. GUI instances advertise local descriptors under
`%LOCALAPPDATA%\VHS Studio\instances\*.json`. Validate the PID and process
creation time; a crash can leave a stale descriptor. Descriptors are hints for
agents, not automatic registration into ChatGPT, Claude or another client.

## Direct JSON calls without MCP configuration

Run `"C:\path\VHS Studio.exe" --api request.json response.json`.
Request and response paths must differ. Wait for the command to exit and read
the UTF-8 response. Nonzero exit and `ok:false` indicate failure.

```json
{"tool":"scan_folder","arguments":{"source":"C:\\VHS","output":"C:\\Restored","options":{"deinterlace":true,"method":"QTGMC","upscale":false,"ocr":true,"ocr_rate":1,"cpu_mode":"background","limit":2}}}
```

All operations and arguments are described by `--describe`. Begin with
`{"tool":"get_options","arguments":{}}`. Then scan, poll `get_job_status`,
review the plan, and invoke `start_processing` only for authorized work.
Use its NEW job id for status, log, cancellation and OCR calls. Processing
continues after the initiating API command exits. No work is cancelled when
an MCP client disconnects. Inspect completion events and per-video results;
an idle process or a finished scan does not mean a render succeeded.

## Standard MCP

Launch the same executable with `--mcp`. It uses newline-delimited JSON-RPC over
stdin/stdout via the official Python MCP SDK. No HTTP endpoint or open network
port is involved. Configure the executable as the command and `["--mcp"]` as
arguments in your client's local stdio-server configuration. JSON formats and
configuration locations depend on the client; a GUI's example is not a universal
configuration file. Clients that support only remote HTTP MCP cannot directly
launch this local stdio server.

Tools: `get_options`, `scan_folder`, `start_processing`, `get_job_status`,
`read_job_logs`, `cancel_job`, `pause_job`, `resume_job`, `list_jobs`, `read_ocr`, `submit_ocr_review`. Tool descriptions and the
options JSON Schema are provided at runtime. Jobs persist under
`%LOCALAPPDATA%\VHS Studio\jobs`. GUI, API/MCP and login startup jobs share
status, logs and cooperative controls with the GUI's Local jobs view.
Output/archive locks prevent overlapping publication to the same destination.

`pause_job(job_id)` finishes the current video before stopping. Wait until
`running=false` and `completion.event="paused"`, then call `resume_job(job_id)`.
The response contains a NEW job ID for the remaining files; completed videos
are not repeated. Missing or changed sources require a new scan. Pause does not
save an encoder position inside a video. `cancel_job` discards the active
temporary output and preserves completed files; verified publication already
in progress finishes safely.

## Resource modes and data safety

`output_profile` is `restoration` (existing HEVC/10-bit/AAC output) or
`compatible` (H.264/8-bit/AAC). Neither promises support on every player.
Generated videos have a `.vhs.json` provenance sidecar. Existing-file and archive
backup checks also apply to these sidecars.

`ocr_profile: null` selects four corners, leaving the middle of the image out.
New explicit profiles use `version: 2` and `mode: "corners"`, `"bands"` or
`"custom"`. Corners accept `corners: {"w": 0.4, "h": 0.28}` (each 1–50%; 50% in both dimensions covers the full image);
custom accepts a `region` rectangle of `x`, `y`, `w`, `h` fractions. The bands
mode reads the top and bottom strips. Select `format`
as `dmy`, `mdy` or `month_name` (English/German month names). `year_rule` defaults
to null: two-digit years are not interpreted. Explicit `century1900` or
`century2000` changes only two-digit years. No format or event date is guessed.
Every profile and sampling rate has its own resumable scan progress in
`ocr_profile_scans`; legacy version-1 scans retain their original bands/custom
geometry and IDs and never count as completed corner scans. Raw observations
remain unchanged and JSON exports include each scan's profile.

CPU modes adapt to the detected machine. Gentle uses at most four physical
cores and Idle priority; balanced leaves one physical core where possible;
full uses available cores; background uses up to two cores (roughly a quarter
of detected cores), Idle priority, and pauses of three times the measured
inference call between GPU frames. This pacing is not a 25% GPU utilization
limit: calls may queue GPU work, peaks and VRAM usage remain, and gaming frame
times are not guaranteed. For GPU-heavy games, leave upscaling disabled.

Export preserves inputs. Archive mode moves verified previous versions into
archive folders. OCR never justifies automatic date correction or splitting:
use `read_ocr` and visually review original frames. The app has no cloud upload.

## Deutsch

Die Schnittstelle ist unabhängig von ChatGPT, Claude oder anderen Anbietern.
Eine KI braucht entweder lokalen Programmzugriff oder einen kompatiblen
MCP-Client. `--describe` erklärt Optionen und Ablauf direkt maschinenlesbar.
`--api Anfrage.json Antwort.json` benötigt keinen MCP-Konfigurationseintrag.
Eine laufende GUI wird als lokaler Hinweis vermerkt, aber nicht automatisch
bei KI-Clients angemeldet. GUI, API/MCP und Autostart teilen Laufstatus,
Protokolle und Steuerung. `pause_job` beendet das aktuelle Video zuerst;
`resume_job` startet offene Dateien als neuen Lauf, sobald der alte pausiert
und beendet ist. Bei geänderten Quellen ist eine neue Prüfung erforderlich.
Der Hintergrundmodus reduziert Konkurrenz, garantiert aber keine ruckelfreien
Spiele. Bei GPU-intensiven Spielen die KI-Vergrößerung ausgeschaltet lassen.

## Saved settings and optional login startup

The GUI saves its last configuration to `%LOCALAPPDATA%\VHS Studio\settings.json`.
The separate opt-in startup profile is `autostart.json` in the same folder.
Changing GUI settings does not change an enabled startup profile until Apply
profile is clicked. The UI creates only a shortcut in the CURRENT USER's Startup
folder; no elevation, machine-wide task or Windows service is used. The shortcut
launches `--autostart` after user sign-in, not before sign-in or at power-on.
Never install or activate this profile merely to test an integration.

The headless runner scans and processes one saved batch per login, stores API
jobs normally, and writes `autostart-status.json`. Its completion ledger skips
successful startup jobs when source/configuration and output file identities
still match. Failed jobs are eligible on the next login. Keep the executable at
its configured location. If network paths are unavailable, the error is logged;
there is no endless retry loop. Disabling startup prevents future launches,
but does not cancel an already running processing job. GUI preferences and the
startup profile remain on the current user's machine when the EXE is copied.

OCR SQLite/JSON/CSV and processing logs remain inside the chosen destination:
`_Administration\VHS-Studio` (or existing German `_Verwaltung\VHS-Studio`). Preferences do not move those results to an AI service.

## Visual review write-back

SQLite is authoritative. Raw `ocr_stamps` remain unchanged. Each visual review
is appended to `ocr_reviews`; `ocr_latest_reviews` exposes the latest review per
finding. `OCR-Fundstellen.json` version 2 contains video IDs, each hit's latest
`review`, and per-video `review_history`. CSV includes raw and reviewed columns.
Older databases migrate additively; OCR observations are not replaced.

Use `submit_ocr_review` via MCP or `--api` to save reviews. Its runtime tool schema
defines every field. Exact finding key: video_id, second, camera_date. Supply
expected_review_id (0 for unreviewed) to reject concurrent stale writes. Decisions
are verified/corrected/uncertain/rejected. Confirmed/corrected entries require an
ISO date; uncertain/rejected entries cannot claim one. A boundary requires a
nonnegative uncertainty in seconds and refers to the actual reviewed video
timeline. Video size/mtime must still match the OCR record. Evidence must name
the frames and rationale. Provider/model are self-reported; unknown model is
null. These records are review proposals, never automatic cutting instructions.

Successful submission regenerates JSON and CSV. Each file is atomically replaced;
the pair is not a single atomic unit. If CSV is open/locked, the response says
saved=true, exports_updated=false: SQLite remains authoritative and the review
is visible in the GUI. Copying a fresh review prompt regenerates exports again.
The open Date findings tab reads SQLite every two seconds even without a running
OCR worker, preserves selection and shows reviewed dates and status. Time groups
expand into individual observations; group headings cannot approve all members.
Double-click or Enter opens frame evidence, boundaries, attribution and revision
history. Human reviews use the same append-only store as API reviews. A plain
chat without local tools cannot write files: it must return the request data and
clearly state that nothing was saved. The GUI currently has no request importer.
