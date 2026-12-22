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
`read_job_logs`, `cancel_job`, `set_work_policy`, `pause_job`, `resume_job`,
`list_jobs`, `read_ocr`, `submit_ocr_review`, `get_processing_plan`,
`start_preview`, `cleanup_preview`, `inspect_video`, `read_video_frame`,
`test_ocr_profile`, `get_recording_notes`, `save_recording_notes`,
`add_recording_marker`, `remove_recording_marker`, `export_recording_markers`,
`get_settings`, `update_settings`, `configure_autostart`.
`get_options` includes every registered tool's description and input JSON Schema,
as well as the processing options schema. The same registry and argument
validation serve MCP and direct `--api` calls. Jobs persist under
`%LOCALAPPDATA%\VHS Studio\jobs`. GUI, API/MCP and login startup jobs share
status, logs and cooperative controls with the GUI's Local jobs view.
Output/archive locks prevent overlapping publication to the same destination.

## Short comparisons and visual evidence

`get_processing_plan(scan_id, language)` provides the readable plan for a
completed scan. `start_preview(scan_id, file_index=0, start=0, duration=10)` uses
one zero-based scan item and the same selected filters as the GUI comparison.
The sample is bounded to 1–20 seconds and creates a **new preview job**, not a
restoration output. Poll status/logs normally; a successful completion includes
`path`, the silent side-by-side MP4. Source footage and OCR remain untouched.
Preview work continues if the client disconnects. `cancel_job` requests a stop;
after `running=false`, call `cleanup_preview(job_id)` to remove its temporary
source excerpt, renders and comparison. Its small job/config/log records remain.
Never use an already cleaned preview's old completion path as a valid output.

`inspect_video(video)` returns duration and FPS using existing media tools.
`read_video_frame(video, second)` extracts one source frame with display aspect
ratio, bounded to 1200×800. MCP returns a native image content block and short
metadata, keeping base64 out of normal text context. Direct `--api` calls return
`mime_type=image/png`, dimensions and `data_base64`, without writing an image
file. Decode this only within the local review workflow.
`test_ocr_profile(video, second, profile)` reads the selected
regions of that one frame with Windows OCR and returns raw text and parsed date
candidates. Its `verified=false` and `saved=false` are intentional: it does not
change OCR evidence, profiles, scan progress or reviews. These inspection tools
use already available components; they do not trigger downloads.

## Manual notes and named markers

`get_recording_notes(output, video)` reads notes for the exact file identity from
the chosen output's library database. `save_recording_notes` writes the complete
`title`, `date_hint`, `place` and `notes` fields with `expected_revision` from the
last read (0 for a new entry). Stale concurrent writes fail. A `date_hint` is a
family recollection, not an approved OCR correction or a change to the video.

`add_recording_marker(output, video, second, title)` checks the video's actual
duration; `remove_recording_marker(output, video, marker_id)` removes a marker
belonging to that exact file. `export_recording_markers(output, video, target)`
creates a separate UTF-8 `.txt` time list. Existing files require the explicit
`overwrite=true` option. This list is for human reference, not playable chapters,
embedded metadata or a player script. Nothing is cut or burned into the video.

`pause_job(job_id)` finishes the current video before stopping. Wait until
`running=false` and `completion.event="paused"`, then call `resume_job(job_id)`.
The response contains a NEW job ID for the remaining files; completed videos
are not repeated. Missing or changed sources require a new scan. Pause does not
save an encoder position inside a video. `cancel_job` discards the active
temporary output and preserves completed files; verified publication already
in progress finishes safely.

## Resource modes and data safety

`output_profile` is `av1` (AV1/10-bit/AAC), `restoration` (the default,
HEVC/H.265/10-bit/AAC), or `compatible` (H.264/8-bit/AAC).
AV1 uses the software libaom encoder and can take longer to process.
10-bit output preserves processing precision; it does not add captured VHS
detail or convert SDR footage to HDR. Playback support depends on the player.
Generated MP4s embed compact provenance JSON in the `vhs_studio` metadata tag.
`app_repository` links to the VHS Studio project and `app_version` identifies
the version that generated the file. `processing.deinterlacing` records the
known QTGMC or BWDIF method. VHS Studio can also read that method from legacy
`comment` tags. Upscaled exports carry the known method alongside
`processing.upscale_model`. Final output SHA-256
hashes and completion records live in the administration database; an output's
full-file hash cannot be embedded in that same file without changing the hash.
No `.vhs.json` companion file is generated or required. Older companion files
may be moved into administration without reopening completed work.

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

Work policies are `background` (Idle CPU priority and Low I/O priority) and
`full` (Normal priority). Both can use spare CPU time on all eligible cores.
Legacy `gentle` and `balanced` values map to `background`. `cpu_cores` is a
compatibility field and no longer imposes an affinity limit.

Use `set_work_policy(job_id, mode)` to change a live job without rescanning.
For upscaling, Windows also receives an Idle or Normal GPU priority for the
worker process. Job status reports whether Windows accepted it as `gpu_applied`.
The effect on games depends on the GPU driver and workload.

Successful, verified files are recorded immediately in the local completion
database. Scheduling, language, notification and batch-limit changes do not
change output identity. Missing or modified outputs become eligible again.
Legacy completion records are imported only when source and output evidence
can be verified. `limit=0` means all pending files in this scan, not a folder
watcher. Login startup retains its separate saved profile.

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
Im Modus „Nebenbei“ fordert der Upscaling-Prozess bei Windows eine niedrige
GPU-Priorität an. Die Wirkung auf Spiele hängt vom Treiber und der Auslastung ab.

## Saved settings and optional login startup

The GUI saves its last configuration to `%LOCALAPPDATA%\VHS Studio\settings.json`.
The separate opt-in startup profile is `autostart.json` in the same folder.
Changing GUI settings does not change an enabled startup profile until Apply
profile is clicked. The UI creates only a shortcut in the CURRENT USER's Startup
folder; no elevation, machine-wide task or Windows service is used. The shortcut
launches `--autostart` after user sign-in, not before sign-in or at power-on.
Never install or activate this profile merely to test an integration.

`get_settings()` reads those saved preferences, the Windows-derived default
language, the separate startup profile, `autostart_active` (profile enabled and
current-user shortcut present), and the last startup status.
`update_settings(options, source, output, language_choice, guidance_enabled)`
merges only supplied fields. `options` uses the normal processing schema;
`language_choice` is `system`, `de` or `en`. These are preferences for the next
GUI launch, not remote manipulation of a running window or job. The startup
profile remains separate. `configure_autostart(enabled=true, scan_id=...)`
explicitly saves a completed scan's configuration as the current user's login
profile and creates the per-user Startup shortcut. `enabled=false` disables it.
This requires user authorization, never elevation, and starts no work immediately.
GUI-only window position, help overlays and theme rendering are not MCP tools.

The headless runner scans and processes one saved batch per login, stores API
jobs normally, and writes `autostart-status.json`. Its completion ledger skips
successful startup jobs when source/configuration and output file identities
still match. Failed jobs are eligible on the next login. Keep the executable at
its configured location. If network paths are unavailable, the error is logged;
there is no endless retry loop. Disabling startup prevents future launches,
but does not cancel an already running processing job. GUI preferences and the
startup profile remain on the current user's machine when the EXE is copied.

VHS Studio stores OCR SQLite/JSON/CSV files and processing logs in
`_Administration\VHS-Studio` inside the chosen destination. These results stay
on the local machine.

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
