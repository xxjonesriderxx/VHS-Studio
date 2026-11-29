"""Self-describing local automation entry point; no GUI or network required."""
import json
import os
from pathlib import Path
import sys

GUIDE = """VHS Studio local automation / Lokale KI-Steuerung
Use --describe to read this guide and --api REQUEST.json RESPONSE.json for calls.
Request: {"tool":"get_options","arguments":{}}. Read the response JSON;
ok=false means failure. Paths are local absolute paths. No cloud upload.
1. get_options: read option schema, every tool's input schema and detected hardware.
2. scan_folder(source, output, options): read-only asynchronous scan; returns id.
3. get_job_status(job_id): poll until running=false; inspect completion.jobs,
   errors and selected operations. A plan is not a completed video render.
4. start_processing(scan_id): writes outputs. Only invoke for user-authorized
   processing after reviewing the scan. Returns a NEW processing job id.
5. read_job_logs(job_id,cursor=0,limit=100): reuse next_cursor for live logs.
6. get_job_status: inspect per-video results, completion and failures, not only
   process exit. cancel_job(job_id) requests safe cooperative cancellation.
7. read_ocr(job_id,language='de'|'en'): JSON/CSV/SQLite paths and review prompt.
   OCR is a clue, not verified truth. Inspect original frames before proposing
   cuts. This app does not automatically split footage from OCR results.
list_jobs(limit=20) lists persistent GUI, API/MCP and login startup jobs.
pause_job(job_id) finishes the current video, then stops before the next one.
After running=false and completion.event=paused, resume_job(job_id) creates
a NEW job for the remaining videos. Changed or missing sources require a new
scan. Pause does not checkpoint an encoder inside a video.
submit_ocr_review(database,video_id,second,camera_date,expected_review_id,
decision,provider,evidence,model=None,confirmed_date=None,boundary_second=None,
uncertainty_second=None) appends a visual review and regenerates JSON/CSV.
Read exact finding keys and latest review.id from JSON; use 0 if unreviewed.
Never replace raw OCR with guesses. Model/provider are self-reported; unknown
model must be null. Boundaries refer to this video's timeline and require
uncertainty in seconds. Preserve history; conflicting revisions are rejected.
Export mode preserves sources; archive mode moves prior versions after
verification. Never enable archive mode without authorization. Existing locks
prevent concurrent writes to the same output/archive. The GUI's Local jobs
view and API/MCP share status, logs and cooperative pause/cancel controls.
Cancellation keeps completed outputs; an in-flight verified publication finishes.
Work policies: background uses Idle CPU and Low I/O priority; full uses Normal
priority. Both may use spare CPU time on all eligible cores. Legacy gentle and
balanced map to background; cpu_cores is retained only for compatibility.
set_work_policy(job_id,mode) changes a live job without rescanning. These are
CPU/disk priorities, not GPU priorities or a guarantee of unchanged gaming FPS.
get_processing_plan(scan_id,language) returns the completed scan's readable plan.
start_preview(scan_id,file_index=0,start=0,duration=10) renders a temporary
1–20 second comparison as a separate job. Poll status/logs; completion.path is
the silent side-by-side clip. cancel_job also stops a preview cooperatively.
After running=false, cleanup_preview(job_id) removes its generated media only.
inspect_video(video) reads duration/fps. read_video_frame(video,second) returns
one bounded native MCP image and short metadata; --api uses PNG data_base64.
No extracted frame file is written.
test_ocr_profile(video,second,profile=null) reads the selected frame regions
locally and returns raw text/candidate dates; nothing is verified or saved.
get_recording_notes(output,video) reads manual notes and named time markers.
save_recording_notes(output,video,expected_revision,title,date_hint,place,notes)
saves all note fields; pass the revision from the last read. Dates here are
human estimates, separate from OCR. add_recording_marker(output,video,second,
title), remove_recording_marker(output,video,marker_id) and
export_recording_markers(output,video,target,overwrite=false) manage explicit
manual markers. Export is a plain .txt reference list, not embedded chapters.
get_settings() reads saved GUI preferences and the separate startup profile.
update_settings(options,source,output,language_choice,guidance_enabled) merges
only supplied preferences for the next launch. options uses the processing
schema; language_choice is system/de/en. No live GUI/job/startup change occurs.
configure_autostart(enabled,scan_id=null) explicitly enables/replaces a saved
CURRENT USER login profile from a completed scan, or disables startup. Never
enable it merely to test. No admin rights, processing or downloads are needed.
Only existing registered tools can be dispatched; unknown arguments fail.
MCP: launch this executable with --mcp using an MCP client over stdio.
There is no network listener or automatic registration into AI clients.
Discovery hint: %LOCALAPPDATA%/VHS Studio/instances/*.json records GUI PIDs,
launch commands and this guide. Verify PID and process creation time before
using a record; crashed instances can leave stale descriptors.
"""

def describe():
    from mcp_server import serve
    from app_version import VERSION
    return dict(name='VHS Studio', version=VERSION, guide=GUIDE,
                capabilities=serve(request={'tool':'get_options','arguments':{}}))

def command_line():
    from mcp_server import reconnect_stdio, serve
    if '--describe' in sys.argv:
        reconnect_stdio()
        print(json.dumps(describe(), ensure_ascii=False, indent=2))
        return
    i = sys.argv.index('--api')
    if len(sys.argv) != i + 3:
        raise ValueError('Usage: --api REQUEST.json RESPONSE.json')
    request, response = map(Path, sys.argv[i+1:i+3])
    if request.resolve() == response.resolve():
        raise ValueError('Request and response must be different files.')
    try:
        result = dict(ok=True, result=serve(request=json.loads(request.read_text('utf-8-sig'))))
    except Exception as error:
        result = dict(ok=False, error=str(error), type=type(error).__name__)
    response.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
    if not result['ok']:
        raise SystemExit(1)

def register_instance():
    import psutil
    from preferences import state_dir
    folder = state_dir()/'instances'
    folder.mkdir(parents=True, exist_ok=True)
    command = [os.environ.get('VHS_STUDIO_EXE',sys.executable)] if os.environ.get('VHS_STUDIO_BOOTSTRAP')=='1' else [sys.executable]
    if not getattr(sys, 'frozen', False) and os.environ.get('VHS_STUDIO_BOOTSTRAP')!='1':
        command.append(str(Path(__file__).with_name('app.py')))
    record = folder/f'{os.getpid()}.json'
    record.write_text(json.dumps(dict(pid=os.getpid(), process_time=psutil.Process().create_time(),
        command=command, pythonpath=os.environ.get('PYTHONPATH', ''), guide=GUIDE), indent=2), encoding='utf8')
    import atexit
    atexit.register(lambda: record.unlink(missing_ok=True))
