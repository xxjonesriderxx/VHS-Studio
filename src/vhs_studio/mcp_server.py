"""MCP stdio server for the same local restoration engine."""
from vhs_studio.paths import entry_command
import ctypes
from ctypes import wintypes
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Literal
import uuid

from vhs_studio.app_version import VERSION
from vhs_studio.media.models import DEFAULT_MODEL, MODEL_CHOICES
from vhs_studio.i18n import available_languages
from vhs_studio.jobs import local_jobs
JOBS=local_jobs.root()

def reconnect_stdio():
    """Windowed PyInstaller executables still receive client pipe handles."""
    for stream in (sys.stdin,sys.stdout,sys.stderr):
        if isinstance(stream,io.TextIOWrapper):
            stream.reconfigure(encoding='utf8')
    if sys.stdin is not None and sys.stdout is not None:
        return
    import msvcrt
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.GetStdHandle.argtypes=[wintypes.DWORD]
    kernel.GetStdHandle.restype=wintypes.HANDLE
    for name,number,mode,flags in (("stdin",-10,"rb",os.O_RDONLY),("stdout",-11,"wb",os.O_WRONLY),("stderr",-12,"wb",os.O_WRONLY)):
        if getattr(sys,name) is not None:
            continue
        handle=kernel.GetStdHandle(wintypes.DWORD(number))
        if not handle or handle==ctypes.c_void_p(-1).value:
            if name=="stderr":
                setattr(sys,name,open(os.devnull,"w",encoding="utf8"))
                continue
            raise RuntimeError("MCP requires inherited stdin/stdout pipes.")
        fd=msvcrt.open_osfhandle(int(handle),flags|os.O_BINARY)
        stream=os.fdopen(fd,mode,buffering=0)
        setattr(sys,name,io.TextIOWrapper(stream,encoding="utf8",write_through=True))

def options_model():
    from pydantic import BaseModel,ConfigDict,Field

    class Options(BaseModel):
        model_config=ConfigDict(extra="forbid")
        deinterlace: bool=True
        method: Literal["QTGMC","BWDIF"]="QTGMC"
        output_profile: Literal["av1","restoration","compatible"]="restoration"
        replace: bool=False
        upscale: bool=False
        upscale_model: Literal[*MODEL_CHOICES]=DEFAULT_MODEL
        ocr: bool=False
        ocr_rate: Literal[0.25,0.5,1.0,2.0,4.0]=1.0
        ocr_profile: dict | None=Field(default=None,description="Null selects the four-corner default. New profiles use version=2 and mode=corners/bands/custom; corners has w/h fractions 0.01..0.5, custom has region x/y/w/h fractions. Format=dmy/mdy/month_name; year_rule=null/century1900/century2000. Explicit legacy version=1 profiles retain their old geometry. Two-digit years require an explicit rule.")
        recursive: bool=True
        limit: int=Field(default=0,ge=0,description="0 selects all pending recordings.")
        cpu_mode: Literal["gentle","balanced","full","background"]="background"
        cpu_cores: int | None=Field(default=None,ge=1,le=64,description="Legacy compatibility field. Priority policies no longer impose affinity limits.")
        archive: bool=False
        notifications: bool=True
        language: str='en'
    return Options


def scan_config(source, output, options, *, model=None):
    from vhs_studio.ocr.ocr_options import normalize

    settings=(model or options_model()).model_validate(options or {}).model_dump(exclude_none=True)
    settings['ocr_profile']=normalize(settings.get('ocr_profile'))
    src=Path(source).expanduser().resolve()
    dst=Path(output).expanduser().resolve()
    if not src.is_dir():
        raise ValueError("Source folder does not exist.")
    if settings["archive"]:
        if src!=dst:
            raise ValueError("Archive mode requires the same source and output folder. Processing initializes missing archive folders in English and preserves existing German folders.")
    elif src==dst:
        raise ValueError("Export destination must differ from source.")
    if not any(settings[x] for x in ("deinterlace","replace","upscale","ocr")):
        raise ValueError("Select at least one operation.")
    return dict(settings, source=str(src), output=str(dst))


def create_server():
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ImageContent,TextContent
    import psutil
    from vhs_studio.ocr.review import review_prompt

    Options = options_model()
    mcp=FastMCP("VHS Studio",instructions="Restore digitised VHS recordings locally. Scan first, inspect the plan, then start_processing. Archive mode moves prior versions into archive folders. Export mode preserves inputs. OCR dates are clues and require visual verification. No cloud upload.")

    def location(job_id):
        if not re.fullmatch(r"[a-f0-9]{32}",job_id):
            raise ValueError("Invalid job ID.")
        path=JOBS/job_id
        if not (path/"job.json").exists():
            raise ValueError("Unknown job ID.")
        return path

    def events(folder):
        path=folder/"events.jsonl"
        if not path.exists():
            return []
        result=[]
        for line in path.read_text("utf8").splitlines():
            try:
                result.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return result

    def launch(cfg,kind):
        cfg.setdefault("origin", "api")
        job_id=uuid.uuid4().hex
        folder=JOBS/job_id
        folder.mkdir(parents=True)
        if kind=='preview':cfg['output']=str(folder.resolve())
        config=folder/"config.json"
        config.write_text(json.dumps(cfg,ensure_ascii=False),encoding="utf8")
        event_file=folder/"events.jsonl"
        args=entry_command()
        if kind == 'preview':
            args += ['--preview-worker',str(config)]
        else:
            args += ["--worker",str(config),str(event_file)]
        env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT="1")
        with (folder/"diagnostic.log").open("wb") as handle:
            proc=subprocess.Popen(args,stdout=handle,stderr=handle,creationflags=subprocess.CREATE_NO_WINDOW,env=env)
        record=dict(id=job_id,kind=kind,pid=proc.pid,process_time=psutil.Process(proc.pid).create_time(),created=time.time(),source=cfg["source"],output=cfg["output"],origin="autostart" if cfg.get("startup") else cfg["origin"],control_folder=str(folder.resolve()))
        from vhs_studio.data.preferences import write_json
        staged=folder/'launch.json'
        target=folder/'job.json'
        write_json(staged,record,durable=kind=='processing')
        try:
            # A worker may have finished its own registration before Popen returned.
            if os.name=='nt':
                staged.rename(target)
            else:
                os.link(staged,target)
        except FileExistsError:
            record=json.loads(target.read_text('utf8'))
        finally:
            staged.unlink(missing_ok=True)
        return record

    @mcp.tool()
    def get_options() -> dict:
        """Return all restoration options, defaults, hardware limits and output formats."""
        from vhs_studio.runtime import runtime_components
        return dict(version=VERSION,components=runtime_components.status(),options_schema=Options.model_json_schema(),cpu=dict(physical=psutil.cpu_count(logical=False),logical=psutil.cpu_count()),
                    tools=[dict(name=tool.name,description=tool.description,input_schema=tool.parameters)
                           for tool in mcp._tool_manager.list_tools()],
                    export_formats=["SQLite","JSON","CSV"],mcp_transport="stdio",notes=["Missing components are obtained directly from their original upstream providers.","2x upscaling requires a Vulkan-capable GPU. OpenProteus has a noncommercial model license.","Background mode lowers CPU and disk priority. When upscaling, it also requests low GPU priority from Windows."])

    def completed_scan(scan_id):
        folder=location(scan_id)
        record=json.loads((folder/'job.json').read_text('utf8'))
        if record['kind']!='scan':
            raise ValueError('A completed scan job ID is required.')
        plan=next((e for e in reversed(events(folder)) if e.get('event')=='plan'),None)
        if not plan:
            raise ValueError('The scan has not finished.')
        cfg=json.loads((folder/'config.json').read_text('utf8'))
        if cfg.get('upscale'):
            cfg.setdefault('upscale_model', 'OpenProteus')  # Plans from before model selection.
        return cfg,plan

    def video_path(video):
        from vhs_studio.media.engine import EXTENSIONS
        path=Path(video).expanduser().resolve()
        if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
            raise ValueError('Choose an existing supported video file.')
        return path

    def library_database(output, video):
        from vhs_studio.data import library_store
        source=video_path(video)
        database=library_store.database_for(output)
        if database.resolve()==source:
            raise ValueError('Notes must be separate from the video.')
        return database,source

    def frame_at(video, second):
        import math
        from vhs_studio.media import review_frames
        source=video_path(video)
        info=review_frames.inspect(source)
        if not math.isfinite(second) or not 0<=second<info['duration']:
            raise ValueError('Frame position must be inside the video, in seconds.')
        return source,info,review_frames.extract(source,second)

    @mcp.tool()
    def get_processing_plan(scan_id: str,language: str='en') -> dict:
        """Read the completed scan's human-readable output plan, moves and disk estimate. Does not process footage."""
        from vhs_studio.media.preflight import report
        cfg,plan=completed_scan(scan_id)
        return dict(report=report(cfg,plan.get('jobs',[]),language),jobs=plan.get('jobs',[]),errors=plan.get('errors',[]))

    @mcp.tool()
    def start_preview(scan_id: str,file_index: int=0,start: float=0,duration: float=10) -> dict:
        """Render a temporary 1–20 second side-by-side comparison from one completed scan item (zero-based index). Uses the selected production filters; never publishes or edits sources/OCR. Poll get_job_status/read_job_logs; completion.path is the silent comparison. Call cleanup_preview when finished, including after cancellation. The preview survives client disconnects."""
        from vhs_studio.media.preview import preview_options, sample_window
        cfg,plan=completed_scan(scan_id)
        jobs=plan.get('jobs',[])
        if not 0<=file_index<len(jobs):
            raise ValueError('Choose a file_index from the scan plan.')
        job=jobs[file_index]
        source=video_path(job['input'])
        start,duration=sample_window(job['seconds'],start,duration)
        return launch(dict(source=str(source),output='',config=preview_options(cfg,job),start=start,duration=duration),'preview')

    @mcp.tool()
    def cleanup_preview(job_id: str) -> dict:
        """Delete only this API preview's private temporary media after its worker stops. Keeps its status/config/log records. Cancel a running preview first and poll until running=false."""
        state=local_jobs.status(job_id)
        if state['kind']!='preview' or state['running']:
            raise ValueError('Only a stopped preview can be cleaned up.')
        folder=location(job_id)
        for name in ('source.mkv','deinterlaced.mp4','upscaled.mp4','comparison.mp4','result.json'):
            (folder/name).unlink(missing_ok=True)
        return dict(job_id=job_id,cleaned=True)

    @mcp.tool()
    def inspect_video(video: str) -> dict:
        """Read duration and frame-rate/timebase hint using existing local FFprobe. Does not download components."""
        from vhs_studio.media import review_frames
        return review_frames.inspect(video_path(video))

    @mcp.tool(structured_output=False)
    def read_video_frame(video: str,second: float) -> list:
        """Extract one source frame for visual OCR review, at most 1200×800, with display aspect ratio. MCP returns a native image and concise duration/FPS metadata; direct --api returns PNG data_base64 instead. No file is saved or media modified; no component download."""
        import base64
        source,info,image=frame_at(video,second)
        buffer=io.BytesIO();image.save(buffer,format='PNG')
        metadata=dict(video=str(source),second=second,**info,mime_type='image/png',width=image.width,height=image.height)
        return [TextContent(type='text',text=json.dumps(metadata)),
                ImageContent(type='image',mimeType='image/png',data=base64.b64encode(buffer.getvalue()).decode('ascii'))]

    @mcp.tool()
    def test_ocr_profile(video: str,second: float,profile: dict | None=None) -> dict:
        """Read the chosen regions of one frame with local Windows OCR. Returns raw text and parsed candidate dates, not verified dates. Never saves OCR evidence or changes scan progress. Requires existing media tools and Windows OCR."""
        from PIL import Image
        from vhs_studio.ocr.ocr_options import normalize, crop_rects, parsed_dates, profile_id
        from vhs_studio.ui.ocr_options_ui import recognize
        selected=normalize(profile)
        source,info,frame=frame_at(video,second)
        rects=crop_rects(selected,frame.width,frame.height)
        image=Image.new('L',(max(r[2] for r in rects),sum(r[3] for r in rects)))
        offset=0
        for x,y,width,height in rects:
            image.paste(frame.crop((x,y,x+width,y+height)).convert('L'),(0,offset));offset+=height
        text=recognize(image)
        return dict(video=str(source),second=second,**info,profile=selected,profile_id=profile_id(selected),
                    raw_text=text,candidate_dates=list(parsed_dates(text,selected)),verified=False,saved=False)

    @mcp.tool()
    def get_recording_notes(output: str,video: str) -> dict:
        """Read manual recording notes and named time markers for this exact file from the destination's library. Separate from video metadata and raw OCR; a changed file has a distinct identity."""
        from vhs_studio.data import library_store
        database,source=library_database(output,video)
        return library_store.load(database,source)

    @mcp.tool()
    def save_recording_notes(output: str,video: str,expected_revision: int,title: str='',date_hint: str='',place: str='',notes: str='') -> dict:
        """Save the complete manual note fields to the destination library, leaving video and OCR untouched. First read get_recording_notes and pass its revision (0 if new) to reject concurrent edits. date_hint is a human estimate, never an OCR correction."""
        from vhs_studio.data import library_store
        database,source=library_database(output,video)
        return library_store.save(database,source,expected_revision,title,date_hint,place,notes)

    @mcp.tool()
    def add_recording_marker(output: str,video: str,second: float,title: str) -> dict:
        """Add an explicitly requested named time marker inside this video's actual duration. Saves separate library data, no cut, embedded chapter or OCR edit."""
        from vhs_studio.data import library_store
        from vhs_studio.media import review_frames
        database,source=library_database(output,video)
        duration=review_frames.inspect(source)['duration']
        marker_id=library_store.add_marker(database,source,second,title,duration)
        return dict(marker_id=marker_id,recording=library_store.load(database,source))

    @mcp.tool()
    def remove_recording_marker(output: str,video: str,marker_id: int) -> dict:
        """Remove one manual marker belonging to this exact video. Does not edit footage or OCR."""
        from vhs_studio.data import library_store
        database,source=library_database(output,video)
        library_store.remove_marker(database,source,marker_id)
        return library_store.load(database,source)

    @mcp.tool()
    def export_recording_markers(output: str,video: str,target: str,overwrite: bool=False) -> dict:
        """Write a standalone UTF-8 .txt time list for human reference beside the chosen target. This is not playable chapters, a player script or a video edit. Existing targets require overwrite=true."""
        from vhs_studio.data import library_store
        database,source=library_database(output,video)
        target=Path(target).expanduser().resolve()
        if target.exists() and not overwrite:
            raise ValueError('The target already exists; choose another path or explicitly allow overwrite.')
        return dict(path=library_store.export_markers(database,source,target))

    @mcp.tool()
    def get_settings() -> dict:
        """Read current-user saved GUI settings and the separate opt-in login startup profile/status. Preferences are local; a running GUI is not reconfigured live. No installation or startup changes."""
        from vhs_studio.data import preferences
        return dict(settings=preferences.load(),system_language=preferences.system_language(),
                    autostart=preferences.read_json(preferences.state_dir()/'autostart.json'),
                    autostart_active=preferences.startup_active(),
                    autostart_status=preferences.read_json(preferences.state_dir()/'autostart-status.json'))

    @mcp.tool()
    def update_settings(options: dict | None=None,source: str | None=None,output: str | None=None,
                        language_choice: str | None=None,
                        guidance_enabled: bool | None=None) -> dict:
        """Merge saved GUI preferences for the next GUI launch. options uses get_options' processing schema; only supplied values change. language_choice=system follows Windows display language. Does not mutate an active GUI/job or the separate startup profile; never starts processing."""
        from vhs_studio.data import preferences
        from vhs_studio.ocr.ocr_options import normalize
        from vhs_studio.jobs.work_policy import normalize_mode
        changes=Options.model_validate(options or {}).model_dump(exclude_unset=True)
        saved=preferences.load()
        for key,value in changes.items():
            if key=='ocr_profile':value=normalize(value)
            if key=='cpu_mode':value=normalize_mode(value)
            if key=='ocr_rate':key,value='rate',[.25,.5,1.,2.,4.].index(value)
            elif key=='deinterlace':key='deint'
            elif key=='limit' and value:saved['max_files']=str(value)
            saved[key]=str(value) if key=='limit' else value
        for key,value in (('source',source),('output',output)):
            if value is not None:saved[key]=str(Path(value).expanduser().resolve()) if value else ''
        if language_choice is None and 'language' in changes:language_choice=changes['language']
        if language_choice is not None:
            if language_choice not in ('system', *available_languages()):
                raise ValueError('Unknown interface language.')
            saved['language_choice']=language_choice
            saved['language']=preferences.system_language() if language_choice=='system' else language_choice
        if guidance_enabled is not None:saved['guidance_enabled']=guidance_enabled
        preferences.save(saved)
        return get_settings()

    @mcp.tool()
    def configure_autostart(enabled: bool,scan_id: str | None=None) -> dict:
        """Explicitly enable/replace the CURRENT USER's saved login startup profile from a completed scan, or disable it. Writes a per-user Startup shortcut, no admin rights. Only call with user authorization; it runs on future login, not now. Disabling does not cancel current jobs."""
        from vhs_studio.data import preferences
        if enabled:
            if not scan_id:raise ValueError('Enabling startup requires a completed scan_id.')
            cfg,_=completed_scan(scan_id)
            preferences.configure_startup(cfg,enabled=True)
        else:
            preferences.configure_startup(enabled=False)
        return get_settings()

    @mcp.tool()
    def scan_folder(source: str,output: str,options: dict | None=None) -> dict:
        """Start a read-only asynchronous source scan. Poll get_job_status for its plan."""
        return launch(dict(scan_config(source, output, options, model=Options), scan_only=True), "scan")

    @mcp.tool()
    def start_processing(scan_id: str,origin: Literal['manual','autostart']='manual') -> dict:
        """Process a completed scan plan using its selected settings. This writes verified outputs and logs."""
        cfg,plan=completed_scan(scan_id)
        if not plan.get('jobs'):
            raise ValueError("The scan has no matching videos.")
        cfg.update(scan_only=False,jobs=plan["jobs"],startup=origin=='autostart')
        return launch(cfg,"processing")

    @mcp.tool()
    def get_job_status(job_id: str) -> dict:
        """Read live status, progress, per-video results and the scan plan, without UI automation."""
        return local_jobs.status(job_id)

    @mcp.tool()
    def read_job_logs(job_id: str,cursor: int=0,limit: int=100) -> dict:
        """Read live events incrementally. Pass next_cursor on the next call."""
        folder=location(job_id)
        data=events(folder)
        cursor=max(0,cursor)
        limit=max(1,min(500,limit))
        return dict(events=data[cursor:cursor+limit],next_cursor=min(len(data),cursor+limit))

    @mcp.tool()
    def cancel_job(job_id: str) -> dict:
        """Request cooperative cancellation. In-flight verified file publication finishes safely."""
        local_jobs.signal(job_id,"stop")
        return dict(job_id=job_id,cancellation_requested=True)

    @mcp.tool()
    def set_work_policy(job_id: str, mode: Literal['background','full']) -> dict:
        """Change CPU/disk priority of a live worker without rescanning or changing outputs. background=Idle/Low, full=Normal. Neither limits GPU load."""
        return local_jobs.set_policy(job_id,mode=mode)

    @mcp.tool()
    def pause_job(job_id: str) -> dict:
        """Finish the current video, then pause before the next file. Use resume_job after running=false and completion.event=paused."""
        if local_jobs.status(job_id)['kind']!='processing':
            raise ValueError('Only a processing batch can pause between videos; cancel a scan or preview instead.')
        return local_jobs.signal(job_id,"pause")

    @mcp.tool()
    def resume_job(job_id: str) -> dict:
        """Resume a paused or interrupted batch as a new processing job. Verified video segments and completed recordings are reused."""
        return launch(local_jobs.resume_config(job_id),"processing")

    @mcp.tool()
    def list_jobs(limit: int=20) -> list[dict]:
        """List recent local scan, processing and temporary preview jobs."""
        return local_jobs.list_recent(limit)

    @mcp.tool()
    def submit_ocr_review(database: str, video_id: int, second: float, camera_date: str,
                          expected_review_id: int, decision: Literal['verified','corrected','uncertain','rejected'],
                          provider: str, evidence: str, model: str | None=None, confirmed_date: str | None=None,
                          boundary_second: float | None=None, uncertainty_second: float | None=None) -> dict:
        """Append a visual review, preserving raw OCR. Read video id, exact OCR timestamp/date and latest review.id from export first (0 if none). expected_review_id detects concurrent edits. Provider/model are self-reported; use null for unknown model. confirmed_date is ISO YYYY-MM-DD. boundary_second is a proposed scene boundary on THIS video timeline, not OCR sample time; requires uncertainty_second. evidence must explain actual frames examined, frame rate/timebase, uncertainty and rationale. No video cutting. JSON/CSV exports regenerate after saving; history remains in SQLite."""
        from vhs_studio.ocr.review_store import submit
        return submit(database, video_id, second, camera_date, expected_review_id, decision,
                      provider, evidence, model, confirmed_date, boundary_second, uncertainty_second)

    @mcp.tool()
    def read_ocr(job_id: str,language: str="en") -> dict:
        """Return OCR export paths and a frame-by-frame verification prompt for a processing job."""
        folder=location(job_id)
        cfg=json.loads((folder/"config.json").read_text("utf8"))
        from vhs_studio.data.archive_layout import data_folder
        target=data_folder(cfg['output'])
        export=target/"OCR-Fundstellen.json"
        if not export.exists():
            raise ValueError("OCR export is not available yet.")
        return dict(json=str(export),csv=str(target/"OCR-Fundstellen.csv"),sqlite=str(target/"VHS-Studio.sqlite3"),
                    verification_prompt=review_prompt(target,language))

    return mcp


def serve(request=None):
    if request is None:
        reconnect_stdio()
    server=create_server()
    if request is None:
        server.run(transport='stdio')
        return
    if not isinstance(request,dict) or set(request)-{'tool','arguments'}:
        raise ValueError('Request must contain only tool and arguments.')
    tool=server._tool_manager.get_tool(request.get('tool'))
    if tool is None:
        raise ValueError('Unknown tool; call get_options and read --describe.')
    arguments=request.get('arguments',{})
    if not isinstance(arguments,dict) or set(arguments)-set(tool.parameters.get('properties',{})):
        raise ValueError('Unknown or invalid tool arguments.')
    validated=tool.fn_metadata.arg_model.model_validate(arguments).model_dump()
    result=tool.fn(**validated)
    if tool.name=='read_video_frame':
        from mcp.types import ImageContent,TextContent
        if len(result)!=2 or not isinstance(result[0],TextContent) or not isinstance(result[1],ImageContent):
            raise RuntimeError('Invalid frame response.')
        return dict(json.loads(result[0].text),data_base64=result[1].data)
    return result
