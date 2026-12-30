"""VHS Studio processing engine."""
import gc
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from fractions import Fraction
from importlib.metadata import PackageNotFoundError, version
from contextlib import ExitStack, closing, contextmanager, nullcontext
from itertools import chain
from threading import Lock
from vhs_studio.i18n import translate
from vhs_studio.runtime import runtime_components as runtime
from vhs_studio.data import archive_layout
from vhs_studio.data.preferences import durable_move
from vhs_studio.media import checkpoints
from vhs_studio.media.archive_pass import document, existing_upscale, read_document
from vhs_studio.media.models import DEFAULT_MODEL, MODELS, STAGE, is_processed, is_upscaled, model_name, upscale_stage

from vhs_studio.paths import resource_root
ROOT = resource_root()
FFMPEG = runtime.asset('media','bin/ffmpeg.exe')
FFPROBE = runtime.asset('media','bin/ffprobe.exe')
EXTENSIONS = {".mkv", ".mp4", ".avi", ".mov", ".mpg", ".mpeg", ".vob", ".mts", ".m2ts", ".dv"}
EXCLUDED = archive_layout.EXCLUDED | {"_Autostart-Transfer", "$RECYCLE.BIN", "System Volume Information"}
EXCLUDED_FOLDERS = {name.casefold() for name in EXCLUDED}
EVENTS = None
JOB_EVENTS = None
STOP_FILE = None
SUSPEND_FILE = None
SHUTDOWN = None
OCR_RATE = 1.0
OCR_PROFILE = None
POLICY = None
_POLICY_REPORTED = None
_EVENT_LOCK = Lock()


def refresh_policy():
    global _POLICY_REPORTED
    if POLICY:
        POLICY.refresh()
        if POLICY.status != _POLICY_REPORTED:
            _POLICY_REPORTED = POLICY.status
            emit('policy', **_POLICY_REPORTED)

def should_suspend():
    return bool((SHUTDOWN and SHUTDOWN.is_set()) or (SUSPEND_FILE and SUSPEND_FILE.exists()))


def check_cancel(*, suspend=True):
    if POLICY:
        refresh_policy()
    if STOP_FILE and STOP_FILE.exists():
        raise InterruptedError("Vom Benutzer abgebrochen.")
    if suspend and should_suspend():
        raise checkpoints.ShutdownRequested

def emit(event, **values):
    with _EVENT_LOCK:
        if EVENTS:
            line = json.dumps({"event": event, **values}, ensure_ascii=False) + "\n"
            EVENTS.write(line)
            EVENTS.flush()
            if JOB_EVENTS:
                JOB_EVENTS.write(line)
                JOB_EVENTS.flush()

def command(args, *, check=None, launch=subprocess.Popen, timeout=None, **kwargs):
    args = list(map(str, args))
    if check is None:
        result = subprocess.run(args, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=timeout, **kwargs)
    else:
        check()
        deadline = time.monotonic() + timeout
        with launch(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW, **kwargs) as process:
            try:
                while True:
                    check()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(args, timeout)
                    try:
                        stdout, stderr = process.communicate(timeout=min(.2, remaining))
                        result = subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf8", errors="replace")[-2500:] or "Prozess wurde beendet.")
    return result

def probe(path, *, check=None, launch=subprocess.Popen):
    global FFMPEG, FFPROBE
    if check is None:
        runtime.ensure('media')
        FFMPEG=runtime.asset('media','bin/ffmpeg.exe')
        FFPROBE=runtime.asset('media','bin/ffprobe.exe')
    options = dict(check=check, launch=launch) if check is not None else {}
    data = json.loads(command([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", path], timeout=45, **options).stdout)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if not video:
        raise ValueError("Keine Videospur gefunden.")
    data["video"] = video
    data["seconds"] = float(data["format"].get("duration", video.get("duration", 0)))
    if data["seconds"] <= 0:
        raise ValueError("Videolänge konnte nicht ermittelt werden.")
    data["interlaced"] = video.get("field_order", "unknown") != "progressive"
    return data

def identity(path):
    s = path.stat()
    return s.st_size, s.st_mtime_ns

def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def deinterlacing_method(info):
    tags={str(key).casefold():value for key,value in info.get('format',{}).get('tags',{}).items()}
    method=read_document(info).get('processing',{}).get('deinterlacing')
    if isinstance(method,str) and method.upper() in ('QTGMC','BWDIF'):
        return method.upper()
    comment=str(tags.get('comment',''))
    for method in ('QTGMC','BWDIF'):
        if re.search(r'\b'+method+r'\b',comment,re.I):return method
    return None


def recording_paths(cfg, *, check, onerror=None):
    source = Path(cfg["source"]).resolve()
    output = Path(cfg["output"]).resolve()
    ordered = not cfg.get("startup_queue", False)
    for folder, directories, names in os.walk(source, onerror=onerror):
        check()
        directories[:] = [d for d in directories if d.casefold() not in EXCLUDED_FOLDERS and not d.casefold().startswith(".vhs-")]
        if ordered:
            directories.sort()
        else:
            directories[:] = [d for d in directories if not ((Path(folder)/d).is_symlink() or (Path(folder)/d).is_junction())]
        if output != source:
            directories[:] = [d for d in directories if not (Path(folder) / d).resolve().is_relative_to(output)]
        if not cfg["recursive"]:
            directories[:] = []
        for name in sorted(names) if ordered else names:
            path = Path(folder) / name
            if path.suffix.lower() in EXTENSIONS:
                check()
                yield path


def check_startup_path(cfg, path, *, original=False):
    """Reject redirected or excluded paths before scanning or editing an autostart input."""
    source = Path(cfg['source'])
    output = Path(cfg['output'])
    relative = path.relative_to(source)
    folders = relative.parts[:-1]
    if original:
        if not folders or folders[0].casefold() not in {name.casefold() for name in archive_layout.ALIASES['originals']}:
            raise ValueError(f'Archive original is outside the configured originals folders: {path}')
        folders = folders[1:]
    elif output != source and path.is_relative_to(output):
        raise ValueError(f'Recording is in the output folder: {path}')
    if (path.suffix.lower() not in EXTENSIONS
            or any(part.casefold() in EXCLUDED_FOLDERS or part.casefold().startswith('.vhs-') for part in folders)
            or (not cfg['recursive'] and folders)
            or path.resolve(strict=True) != path
            or not stat.S_ISREG(path.stat().st_mode)):
        raise ValueError(f'Recording is outside the eligible source paths: {path}')


def check_startup_output(cfg, path):
    if path.resolve() != path or not path.is_relative_to(Path(cfg['output'])):
        raise ValueError(f'Publication path leaves the configured output folder: {path}')


def inspect_recording(cfg, source, path, probe_video):
    """Apply the same per-video rules for manual scans and the login queue."""
    relative = path.relative_to(source)
    info = probe_video(path)
    existing = existing_upscale(info)
    upscaled = bool(existing) or is_upscaled(path.stem)
    processed = upscaled or is_processed(path.stem)
    actions, actual, replacement = [], path, False
    if not upscaled and cfg["replace"] and " - Deinterlaced" in path.stem and deinterlacing_method(info) != 'QTGMC':
        old = archive_layout.original(source, relative, STAGE.sub('',path.stem))
        if old and probe_video(old)["interlaced"]:
            actual, replacement = old, True
            actions.append("QTGMC-Austausch")
    if cfg["deinterlace"] and not processed:
        actions.append("Deinterlacing" if info["interlaced"] else "MP4 erstellen")
    if cfg["upscale"] and not upscaled:
        if info["interlaced"] and not actions:
            raise ValueError("Vor dem Upscaling Deinterlacing aktivieren.")
        actions.append(f"{model_name(cfg)} 2×")
    if cfg["ocr"]:
        actions.append("Datums-OCR")
    if actions:
        return dict(path=str(path), input=str(actual), relative=str(relative), name=path.name,
                    seconds=info["seconds"], action=" → ".join(actions), replace=replacement, existing_upscale=existing)


def discover(cfg):
    from vhs_studio.data import preferences
    source = Path(cfg["source"]).resolve()
    jobs, errors = [], []
    for path in recording_paths(cfg, check=check_cancel):
        try:
            job = inspect_recording(cfg, source, path, probe)
            if job and not preferences.is_complete(cfg,job):
                jobs.append(job)
                emit("scan", count=len(jobs), name=path.name)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
    jobs.sort(key=lambda j: (bool(j["replace"]), Path(j["path"]).stat().st_size if j["replace"] else j["name"]))
    return (jobs[:cfg["limit"]] if cfg["limit"] else jobs), errors

def video_encode_options(profile=None):
    profile = profile or "restoration"
    if profile not in ("av1", "restoration", "compatible"):
        raise ValueError("Unknown output profile.")
    if profile == "av1":
        args = ["-c:v", "libaom-av1", "-cpu-used", "6", "-crf", "24", "-b:v", "0",
                "-row-mt", "1", "-pix_fmt", "yuv420p10le"]
    elif profile == "compatible":
        args = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]
    else:
        args = ["-c:v", "libx265", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1"]
    return args


def mux_options(comment="", metadata=None, *, faststart=True):
    args = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    flags = ('+faststart' if faststart else '') + ('+use_metadata_tags' if metadata is not None else '')
    if flags:
        args += ['-movflags',flags]
    if metadata is not None:
        args += ['-metadata','vhs_studio='+json.dumps(metadata,ensure_ascii=False,separators=(',',':'))]
        if re.fullmatch(r'\s*(?:Deinterlacing\s*:\s*)?(?:QTGMC|BWDIF)(?:\s*\([^)]*\))?\s*',comment,re.I):
            comment=''
        return args+['-metadata','comment='+comment]
    return args + (["-metadata", "comment=" + comment] if comment else [])

def encode_options(comment="", profile=None, metadata=None):
    return video_encode_options(profile) + mux_options(comment, metadata)


def segmented_video(target, clock, size, pixel_format, filters, profile, label):
    return checkpoints.Segments(target, *clock, size, pixel_format,
        [*filters, *video_encode_options(profile)], ffmpeg=FFMPEG, ffprobe=FFPROBE, command=command,
        check=lambda: check_cancel(suspend=False),
        report=lambda progress, saved: emit('progress', progress=progress, saved=saved, label=label),
        shutdown=should_suspend)


def video_rotation(video):
    matrix = next((side_data for side_data in video.get('side_data_list', [])
                   if side_data.get('side_data_type') == 'Display Matrix'), None)
    if matrix is None:
        return 0
    rotation = matrix.get('rotation', 0) % 360
    # Raw frames stay in coded orientation. Only pure, right-angle rotations can be recreated here.
    coefficients = tuple(int(value) for row in matrix.get('displaymatrix','').splitlines() if ':' in row
                         for value in row.partition(':')[2].split())
    rotations = {0:(65536,0,0,65536), 90:(0,-65536,65536,0),
                 180:(-65536,0,0,-65536), 270:(0,65536,-65536,0)}
    if (len(coefficients) != 9 or rotation not in rotations
            or tuple(coefficients[i] for i in (0,1,3,4)) != rotations[rotation]
            or tuple(coefficients[i] for i in (2,5,6,7,8)) != (0,0,0,0,1073741824)):
        raise ValueError('This video uses a display transformation that cannot be preserved.')
    return rotation


def video_input_options(info):
    rotation = video_rotation(info['video'])
    return ['-noautorotate', '-display_rotation:v:0', rotation] if rotation else ['-noautorotate']


def sample_aspect(video):
    sar = video.get('sample_aspect_ratio','1:1')
    return Fraction(sar.replace(':','/')) if sar not in ('N/A','0:1') else Fraction(1)


def decoded_frames(source, filters, pixel_format, size):
    args = [str(FFMPEG), '-nostdin', '-v', 'error', '-xerror', '-noautorotate', '-drop_changed:v:0', '1',
            '-i', str(source), '-map', '0:v:0',
            '-vf', filters, '-fps_mode', 'passthrough', '-pix_fmt', pixel_format, '-f', 'rawvideo', 'pipe:1']
    with tempfile.TemporaryFile() as error, subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=error, creationflags=subprocess.CREATE_NO_WINDOW) as decoder:
        try:
            yield from checkpoints.read_frames(decoder.stdout, size)
            if decoder.wait():
                error.seek(0)
                raise RuntimeError(error.read().decode(errors='replace')[-2500:])
        finally:
            if decoder.poll() is None:
                decoder.kill()
                decoder.wait()


def checkpointed_conversion(source, target, info, clock, profile, comment, metadata):
    video = info['video']
    rate, count = clock
    multiplier = 2 if info['interlaced'] else 1
    fmt = video['pix_fmt']
    sample = command([FFMPEG, '-v', 'error', '-noautorotate', '-i', source, '-map', '0:v:0', '-pix_fmt', fmt,
                      '-frames:v', '1', '-f', 'rawvideo', '-'], check=check_cancel, timeout=60).stdout
    if not sample:
        raise ValueError('Unable to decode the source video format.')
    sar = video.get('sample_aspect_ratio', '1:1')
    sar = sar.replace(':', '/') if sar not in ('N/A','0:1') else '1/1'
    colors = []
    for prop, flag in (('color_space', '-colorspace'), ('color_primaries', '-color_primaries'),
                       ('color_transfer', '-color_trc'), ('color_range', '-color_range')):
        if video.get(prop) and video[prop] not in ('unknown', 'reserved', 'unspecified'):
            colors.extend((flag, video[prop]))
    segments = segmented_video(target, (rate*multiplier, count*multiplier), (video['width'],video['height']),
                               fmt, ['-vf',f'setsar={sar}',*colors], profile, 'VHS · MP4 erstellen')
    if segments.saved < segments.count:
        if info['interlaced']:
            first = max(0, segments.saved//2-1)
            filters = (f'trim=start_frame={first},bwdif=mode=send_field:parity=auto:deint=all,'
                       f'trim=start_frame={segments.saved-first*2}')
        else:
            filters = f'trim=start_frame={segments.saved}'
        with closing(decoded_frames(source,filters,fmt,len(sample))) as frames:
            segments.render(frames, probe)
    segments.assemble(target, source, info, video_input_options(info),
                      mux_options(comment, metadata, faststart=False), probe)


def run_encoder(args, seconds, label):
    with tempfile.TemporaryFile() as error:
        with subprocess.Popen([str(FFMPEG), "-n", "-nostdin", "-v", "warning", "-progress", "pipe:1", *map(str,args)],
                              stdout=subprocess.PIPE, stderr=error, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            try:
                for line in iter(proc.stdout.readline, b""):
                    check_cancel()
                    if line.startswith(b"out_time_us="):
                        try:
                            emit("progress", progress=min(1, int(line.split(b"=")[1]) / 1e6 / seconds), label=label)
                        except ValueError:
                            pass
                if proc.wait():
                    error.seek(0)
                    raise RuntimeError(error.read().decode(errors="replace")[-2500:])
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

def qtgmc(source, target, info, profile=None, metadata=None, *, checkpoint=False, language='en'):
    native=runtime.activate_qtgmc()
    import vapoursynth as vs
    core = vs.core
    plugins = native / "vapoursynth/plugins" if runtime.manifest() else ROOT / "vapoursynth/plugins"
    if plugins.exists():
        for dll in sorted(plugins.rglob("*.dll")):
            try:
                core.std.LoadPlugin(path=str(dll))
            except vs.Error:
                pass
    from vsdeinterlace import QTempGaussMC
    import psutil
    core.num_threads = len(psutil.Process().cpu_affinity())
    original = core.bs.VideoSource(source=str(source), cachemode=0)
    props = original.get_frame(0).props
    order = props.get("_FieldBased", 0)
    if order not in (1,2):
        order = 1 if info["video"].get("field_order") in ("bb","bt") else 2
    clip = QTempGaussMC().deinterlace(original.std.SetFrameProps(_FieldBased=order))
    sar = info["video"].get("sample_aspect_ratio", "1:1").replace(":", "/")
    if sar in ("0/1","N/A"):
        sar = "1/1"
    colors=[]
    for prop, option in (("_Matrix","-colorspace"),("_Primaries","-color_primaries"),("_Transfer","-color_trc")):
        if prop in props and int(props[prop]) != 2:
            colors.extend([option,str(int(props[prop]))])
    if "_Range" in props:
        colors.extend(["-color_range","tv" if props["_Range"]==vs.RANGE_LIMITED else "pc"])
    comment=next((str(value) for key,value in info.get('format',{}).get('tags',{}).items() if key.casefold()=='comment'),'') if metadata is not None else 'Deinterlacing: QTGMC (QTempGaussMC defaults)'
    # The Y4M render already uses VapourSynth's fixed output clock, independent of source PTS.
    if checkpoint and clip.format and 0 < clip.fps <= 120 and clip.num_frames > 0:
        fmt = clip.format
        chroma = {(1,1):'420', (1,0):'422', (0,0):'444'}.get((fmt.subsampling_w,fmt.subsampling_h))
        if chroma and fmt.color_family == vs.YUV and fmt.sample_type == vs.INTEGER:
            suffix = '' if fmt.bits_per_sample == 8 else f'{fmt.bits_per_sample}le'
            segments = segmented_video(target, (clip.fps,clip.num_frames), (clip.width,clip.height),
                                       f'yuv{chroma}p{suffix}', ['-vf',f'setsar={sar}',*colors],
                                       profile, 'QTGMC · Halbbilder rekonstruieren')
            if segments.saved < segments.count:
                frames = (b''.join(frame[plane].tobytes() for plane in range(fmt.num_planes))
                          for frame in clip[segments.saved:].frames(close=True))
                with closing(frames):
                    segments.render(frames, probe)
            segments.assemble(target, source, info, video_input_options(info),
                              mux_options(comment,metadata,faststart=False), probe)
            return
    if checkpoint:
        emit('warning', checkpoint_unavailable=True,
             message=translate(language,'run.resume_format_unsupported'))
    args = list(map(str, [FFMPEG, "-n", "-nostdin", "-v", "warning", *checkpoints.video_delay(info),
            *video_input_options(info), "-f", "yuv4mpegpipe", "-i", "pipe:0", "-i", source,
            "-map", "0:v", "-map", "1:a?", "-vf", f"setsar={sar}", *colors,
            *encode_options(comment, profile, metadata), target]))
    with tempfile.TemporaryFile() as error:
        with subprocess.Popen(args, stdin=subprocess.PIPE, stderr=error, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            try:
                def progress(n, total):
                    check_cancel()
                    if n % 50 == 0:
                        emit("progress", progress=n / total, label="QTGMC · Halbbilder rekonstruieren")
                clip.output(proc.stdin, y4m=True, progress_update=progress)
                proc.stdin.close()
                if proc.wait():
                    error.seek(0)
                    raise RuntimeError(error.read().decode(errors="replace")[-2500:])
            except BaseException:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                raise

def upscale_size(info):
    video = info['video']
    sar = sample_aspect(video)
    return round(video['width'] * sar / 2) * 2, video['height']


def load_upscale_model(upscale_model):
    from vhs_studio.media.inference_backend import load
    wrapped = load()
    model = runtime.asset(*MODELS[upscale_model])
    net = wrapped.UPSCALEWrapped(0, False, 2)
    net.set_parameters(128, 2)
    if net.load(str(model)+'.param', str(model)+'.bin'):
        raise RuntimeError(f"{upscale_model}: NCNN could not load the model.")
    return wrapped, net


def resolve_upscale(source, info, selection, language='en'):
    if selection != DEFAULT_MODEL:
        return selection
    emit('progress', progress=0, label=translate(language, 'auto_upscale.analysing'))
    began = time.monotonic()
    try:
        from vhs_studio.media.auto_upscale import choose
    except ImportError:
        from vhs_studio.media.models import FALLBACK_MODEL
        model, reason, wins, samples = FALLBACK_MODEL, 'unavailable', 0, 0
    else:
        model, reason, wins, samples = choose(source, info)
    emit('upscale_selection', model=model, reason=reason, wins=wins, samples=samples,
         elapsed_seconds=round(time.monotonic()-began, 2),
         message=translate(language, f'auto_upscale.{reason}', model=model, wins=wins, samples=samples))
    return model


def checkpoint_upscale_model(source, info, selection, language, saved, input_hash):
    if selection != DEFAULT_MODEL or saved is None:
        return resolve_upscale(source, info, selection, language)
    from vhs_studio.data.preferences import write_json
    previous = json.loads(saved.read_text('utf8')) if saved.is_file() else {}
    if (isinstance(previous, dict) and previous.get('input') == input_hash
            and isinstance(previous.get('model'), str) and previous['model'] in MODELS):
        model = previous['model']
        emit('upscale_selection', model=model, reason='resumed',
             message=translate(language, 'auto_upscale.resumed', model=model))
        return model
    model = resolve_upscale(source, info, selection, language)
    write_json(saved, dict(input=input_hash, model=model), durable=True)
    return model


def upscale(source, target, info, profile=None, *, metadata, upscale_model, clock=None):
    if existing_upscale(info):
        raise ValueError("Video already upscaled. Choose the original recording.")
    if not metadata or metadata['processing'].get('upscale_model') != upscale_model:
        raise ValueError("Upscale metadata must match the selected model.")
    wrapped, net = load_upscale_model(upscale_model)
    width, height = upscale_size(info)
    fps = Fraction(info['video']['avg_frame_rate'])
    size = width*height*3

    def upscale_frame(data, index):
        incoming = wrapped.UPSCALEImage(data,width,height,3)
        outgoing = wrapped.UPSCALEImage(bytes(size*4),width*2,height*2,3)
        if net.process(incoming,outgoing):
            raise RuntimeError(f"{upscale_model}: NCNN failed on frame {index + 1}.")
        return outgoing.get_data()

    if clock:
        segments = segmented_video(target, clock, (width*2,height*2), 'rgb24',
                                   ['-vf','setsar=1'], profile, f'{upscale_model} · Upscaling')
        if segments.saved < segments.count:
            filters = f'trim=start_frame={segments.saved},scale={width}:{height},setsar=1'
            with closing(decoded_frames(source,filters,'rgb24',size)) as inputs:
                segments.render((upscale_frame(data,index) for index,data in enumerate(inputs,segments.saved)), probe)
        comment = next((str(value) for key,value in info.get('format',{}).get('tags',{}).items()
                        if key.casefold()=='comment'),'')
        segments.assemble(target, source, info, video_input_options(info),
                          mux_options(comment,metadata,faststart=False), probe)
        return
    decoder_args = [str(FFMPEG), "-v", "error", "-noautorotate", "-i", str(source), "-map", "0:v", "-vf", f"scale={width}:{height},setsar=1",
                    "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    encoder_args = list(map(str, [FFMPEG, "-n", "-nostdin", "-v", "warning", *checkpoints.video_delay(info),
                    *video_input_options(info), "-f", "rawvideo", "-pixel_format", "rgb24",
                    "-video_size", f"{width*2}x{height*2}", "-framerate", str(fps), "-i", "pipe:0", "-i", str(source),
                    "-map", "0:v", "-map", "1:a?", "-vf", "setsar=1",
                    *encode_options(next((str(value) for key,value in info.get('format',{}).get('tags',{}).items() if key.casefold()=='comment'),''), profile, metadata), target]))
    with tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as decerr:
        with subprocess.Popen(decoder_args, stdout=subprocess.PIPE, stderr=decerr, creationflags=subprocess.CREATE_NO_WINDOW) as dec:
            with subprocess.Popen(encoder_args, stdin=subprocess.PIPE, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW) as enc:
                try:
                    count = 0
                    while True:
                        check_cancel()
                        data = dec.stdout.read(size)
                        if not data:
                            break
                        if len(data) != size:
                            raise ValueError("Unvollständiges Videobild.")
                        enc.stdin.write(upscale_frame(data,count))
                        count += 1
                        if count % 10 == 0:
                            emit("progress",progress=min(1,count/float(fps)/info["seconds"]),label=f"{upscale_model} · Upscaling")
                    enc.stdin.close()
                    if dec.wait() or enc.wait():
                        err.seek(0); decerr.seek(0)
                        raise RuntimeError((err.read()+decerr.read()).decode(errors="replace")[-2500:])
                finally:
                    for proc in (dec,enc):
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait()

def validate(info, target, factor=1, *, expected_model=None):
    out = probe(target)
    if expected_model:
        processing = read_document(out).get('processing', {})
        if (processing.get('upscale') is not True or processing.get('upscale_model') != expected_model
                or processing.get('upscale_model_id') != Path(MODELS[expected_model][1]).name
                or processing.get('upscale_factor') != 2):
            raise ValueError("Missing or incorrect upscale metadata. Output was not published.")
    if abs(out["seconds"]-info["seconds"]) > max(.6, info["seconds"]*.001):
        raise ValueError("Ausgabe und Quelle haben unterschiedliche Längen.")
    input_video, output_video = info['video'], out['video']
    if video_rotation(output_video) != video_rotation(input_video):
        raise ValueError('Output video has an unexpected orientation.')
    if factor == 1 and (output_video["width"],output_video["height"]) != (input_video["width"],input_video["height"]):
        raise ValueError("Unerwartete Bildgröße.")
    if factor == 2 and (output_video['width'] != round(input_video['width']*sample_aspect(input_video)/2)*4
                        or output_video["height"] != input_video["height"]*2):
        raise ValueError("Unerwartete Upscale-Bildgröße.")
    if any(s["codec_type"]=="audio" for s in info["streams"]) and not any(s["codec_type"]=="audio" for s in out["streams"]):
        raise ValueError("Die Tonspur fehlt.")
    for point in (0,max(0,out["seconds"]-1.5)):
        command([FFMPEG,"-v","error","-xerror","-ss",point,"-i",target,"-t",1.5,"-f","null","NUL"])
    return out

def publish(transfers, guards, logdir, *, check_paths=None, journal=None, hashes=None, relocations=()):
    if check_paths:
        check_paths()
    for path,state in guards:
        if identity(path) != state:
            raise RuntimeError(f"Quelle wurde während der Bearbeitung geändert: {path}")
    for prepared,target,backup in transfers:
        if backup and backup.exists():
            raise FileExistsError(f"Sicherung existiert: {backup}")
        if not backup and target.exists():
            raise FileExistsError(f"Ausgabe existiert: {target}")
    resumable = journal is not None
    if resumable:
        checkpoints.record_publication(journal, transfers, hashes, relocations)
    else:
        journal = logdir / ("Uebergabe-"+uuid.uuid4().hex+".json")
        journal.write_text(json.dumps([{"prepared":str(a),"target":str(b),"backup":str(c) if c else None}
                                       for a,b,c in transfers],ensure_ascii=False),encoding="utf8")
    moves, installed = [], []
    try:
        for prepared,target,backup in transfers:
            target.parent.mkdir(parents=True,exist_ok=True)
            if backup:
                backup.parent.mkdir(parents=True,exist_ok=True)
                durable_move(target,backup)
                moves.append((backup,target))
            durable_move(prepared,target)
            installed.append((target,prepared))
        if not resumable:
            journal.unlink()
    except BaseException:
        for target,prepared in reversed(installed):
            durable_move(target,prepared)
        for backup,target in reversed(moves):
            durable_move(backup,target)
        if resumable:
            journal.unlink()
        raise

def ocr_scan(path, info, db):
    from datetime import date
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("Windows-Texterkennung ist nicht verfügbar. Windows-Sprachpakete prüfen.")
    size,mtime = identity(path)
    db.execute("INSERT OR IGNORE INTO ocr_videos(path,size,mtime_ns,next_second,done) VALUES (?,?,?,0,0)",(str(path),size,mtime))
    video = db.execute("SELECT id FROM ocr_videos WHERE path=? AND size=? AND mtime_ns=?",(str(path),size,mtime)).fetchone()[0]
    rate = OCR_RATE
    db.execute("CREATE TABLE IF NOT EXISTS ocr_scans(video INTEGER,fps REAL,next_sample INTEGER DEFAULT 0,done INTEGER DEFAULT 0,PRIMARY KEY(video,fps))")
    from vhs_studio.ocr.ocr_options import normalize, parsed_dates
    from vhs_studio.ocr.ocr_profiles import state, advance, frame_filter
    profile=normalize(OCR_PROFILE)
    start,done = state(db,video,rate,profile)
    if done:
        return
    import math
    filters,width,height=frame_filter(profile,rate)
    frame_size = width*height
    total = math.ceil(info["seconds"]*rate)
    batch = max(1,int(10*rate))
    for sample in range(start,total,batch):
        check_cancel()
        count = min(batch,total-sample)
        second = sample/rate
        data = command([FFMPEG,"-v","error","-ss",second,"-i",path,"-filter_complex",
                        filters,
                        "-frames:v",count,"-an","-pix_fmt","gray","-f","rawvideo","-"],timeout=120).stdout
        if len(data)%frame_size:
            raise ValueError("Unvollständiges OCR-Bild.")
        for i in range(0,len(data),frame_size):
            writer = DataWriter()
            writer.write_bytes(data[i:i+frame_size])
            bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(),BitmapPixelFormat.GRAY8,width,height)
            try:
                from vhs_studio.ocr.windows_ocr import wait_result
                result = wait_result(engine.recognize_async(bitmap), check_cancel=check_cancel)
                for line in result.lines:
                    for text_date in parsed_dates(line.text,profile):
                        value = date.fromisoformat(text_date)
                        if value<=date.today():
                            timestamp = round((sample+i//frame_size)/rate,6)
                            db.execute("INSERT OR IGNORE INTO ocr_stamps VALUES (?,?,?,?)",(video,timestamp,value.isoformat(),line.text))
            finally:
                bitmap.close()
                writer.close()
        advance(db,video,rate,profile,sample+count)
        db.execute("UPDATE ocr_videos SET next_second=? WHERE id=?",((sample+count)/rate,video))
        db.commit()
        emit("progress",progress=min(1,(sample+count)/total),label="OCR · Datumsstempel lesen")
    advance(db,video,rate,profile,total,done=True)
    db.execute("UPDATE ocr_videos SET done=1 WHERE id=?",(video,))
    db.commit()


def export_ocr(db,logdir):
    from vhs_studio.ocr.review_store import export
    return export(db,logdir)


def process_job(cfg,job,logdir,db):
    output = Path(cfg["output"]).resolve()
    path,actual = Path(job["path"]),Path(job["input"])
    confirmed=job.get('_source_identities')
    if confirmed is not None:
        check_startup_output(cfg,output)
    guards = [(actual,identity(actual))]
    if actual!=path:
        guards.append((path,identity(path)))
    if confirmed is not None and any(confirmed.get(str(p.resolve())) != list(state) for p,state in guards):
        raise ValueError(f"{path.name}: {translate(cfg.get('language', 'en'), 'startup.changed_after_check')}")
    info = probe(actual)
    relative = Path(job["relative"])
    stem = STAGE.sub("",path.stem)
    profile = cfg.get("output_profile", "restoration")
    encode_options(profile=profile)  # Validate before rendering or moving anything.
    upscaled = existing_upscale(info) or is_upscaled(path.stem, job)
    if job["replace"] and (upscaled or existing_upscale(probe(path))):
        raise ValueError("Video already upscaled. Scan the folder again.")
    deint = job["replace"] or (cfg["deinterlace"] and not upscaled and not is_processed(path.stem))
    selection = model_name(cfg) if cfg['upscale'] and not upscaled else None
    final_stage = upscale_stage(selection)
    rotation = video_rotation(info['video']) if deint or selection else 0
    if upscaled and not cfg['ocr']:
        raise ValueError("Video already upscaled. Scan the folder again.")
    source_hash=sha(actual) if deint or selection else None
    checkpoint_key = cfg.get('_checkpoint_key') if deint or selection else None
    persistent = checkpoints.workspace(output,checkpoint_key) if checkpoint_key else None
    if persistent is not None:
        from vhs_studio.data.preferences import write_json
        persistent.mkdir(parents=True,exist_ok=True)
        packs = ['media']
        packages = []
        if deint and (job['replace'] or cfg['method']=='QTGMC'):
            packs.append('qtgmc')
            packages.append('vsjetpack')
        if selection:
            candidates = MODELS if selection == DEFAULT_MODEL else (selection,)
            packs.extend(MODELS[name][0] for name in candidates)
            packages.append('upscale-ncnn-py')
        installed = {}
        for package in packages:
            try:
                installed[package] = version(package)
            except PackageNotFoundError:
                installed[package] = None
        manifest = (runtime.manifest() or {}).get('packs', {})
        fingerprint = dict(schema=1, source=source_hash, packages=installed,
                           packs={name:manifest.get(name,{}).get('sha256') for name in packs})
        recipe = hashlib.sha256(json.dumps(fingerprint,sort_keys=True).encode()).hexdigest()
        owner = persistent/'recipe.json'
        if owner.exists() and json.loads(owner.read_text('utf8')) != recipe:
            raise ValueError('Saved restoration uses a different source or renderer. Existing segments were preserved.')
        if not owner.exists():
            write_json(owner,recipe,durable=True)
    def clock_for(video_source, video_info):
        if persistent is not None:
            clock = checkpoints.timing(video_source,video_info,command,FFPROBE,check=check_cancel)
            if clock is None:
                emit('warning', checkpoint_unavailable=True,
                     message=translate(cfg.get('language','en'),'run.resume_timing_unsupported'))
            return clock
        return None

    def verified_stage(target, stage_source, factor, render, *, input_hash, allow_legacy=True, expected_model=None):
        receipt = target.with_suffix('.verified.json')
        if persistent is not None:
            binding = target.with_suffix('.input.json')
            previous_input = json.loads(binding.read_text('utf8')) if binding.is_file() else None
            stale_parts = previous_input != input_hash and (previous_input is not None or not allow_legacy)
            if stale_parts:
                parts = target.with_suffix('.parts')
                if parts.resolve() != parts:
                    raise ValueError(f'Checkpoint stage points outside its assigned path: {parts}')
                if parts.is_dir():
                    shutil.rmtree(parts)
            if previous_input != input_hash:
                write_json(binding,input_hash,durable=True)
            if not stale_parts and receipt.is_file() and target.is_file():
                saved = json.loads(receipt.read_text('utf8'))
                digest = sha(target)
                if isinstance(saved,dict) and saved.get('input') == input_hash and saved.get('sha256') == digest:
                    return digest, bool(saved.get('legacy_unchanged'))
                if saved == digest and allow_legacy and not checkpoints.video_delay(stage_source):
                    write_json(receipt,dict(input=input_hash,sha256=digest,legacy_unchanged=True),durable=True)
                    return digest, True
            receipt.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
        render()
        if expected_model:
            validate(stage_source,target,factor,expected_model=expected_model)
        else:
            validate(stage_source,target)
        if persistent is not None:
            with target.open('r+b') as stream:
                os.fsync(stream.fileno())
            digest = sha(target)
            write_json(receipt,dict(input=input_hash,sha256=digest),durable=True)
            return digest, False
        return None, False

    def provenance(target,stage,*,resolved_model=None):
        method=('QTGMC' if job['replace'] else cfg['method']) if deint and info['interlaced'] else deinterlacing_method(info)
        selected=dict(cfg,deinterlace=bool(deint),replace=bool(job['replace']),method=method,upscale=stage==final_stage)
        name=path.name if cfg['archive'] and job['replace'] and stage=='Deinterlaced' and not selection else target.name
        return document(actual.name,source_hash,name,info,selected,stage,resolved_model=resolved_model)
    with nullcontext(persistent) if persistent is not None else tempfile.TemporaryDirectory(prefix=".vhs-",dir=output) as directory:
        tmp, current, rendered = Path(directory),actual,[]
        current_hash, allow_legacy = source_hash, True
        if persistent is not None and rotation:
            # Previous raw encoders could write wrongly oriented bytes with the same coded dimensions.
            tmp /= 'coded-orientation'
            tmp.mkdir(exist_ok=True)
        emit("workspace",path=str(tmp))
        if deint:
            method = "QTGMC" if job["replace"] else cfg["method"]
            use_qtgmc = info["interlaced"] and method=="QTGMC"
            target = tmp/(stem+" - Deinterlaced.mp4")
            def render_deinterlacing():
                metadata = provenance(target,'Deinterlaced')
                if use_qtgmc:
                    qtgmc(actual,target,info,profile,metadata=metadata,checkpoint=persistent is not None,
                          language=cfg.get('language','en'))
                    if cfg['archive']:
                        # Cycles in the filter graph can keep the source open until collection.
                        gc.collect()
                else:
                    clock = clock_for(actual,info)
                    comment=next((str(value) for key,value in info.get('format',{}).get('tags',{}).items() if key.casefold()=='comment'),'')
                    if clock:
                        checkpointed_conversion(actual,target,info,clock,profile,comment,metadata)
                    else:
                        filters = ["-vf","bwdif=mode=send_field:parity=auto:deint=all"] if info["interlaced"] else []
                        run_encoder(["-noautorotate","-i",actual,"-map","0:v:0","-map","0:a?",*filters,*encode_options(comment,profile,metadata),target],info["seconds"],"VHS · MP4 erstellen")
            current_hash, allow_legacy = verified_stage(target,info,1,render_deinterlacing,input_hash=current_hash)
            rendered.append(("Deinterlaced",target))
            current = target
        if selection:
            target = tmp/f"{stem} - {final_stage}.mp4"
            current_info = probe(current)
            saved = target.with_suffix('.model.json') if persistent is not None else None
            model = checkpoint_upscale_model(current, current_info, selection, cfg.get('language','en'), saved, current_hash)
            def render_upscaling():
                if selection == DEFAULT_MODEL:
                    runtime.ensure(MODELS[model][0], lambda *_: check_cancel())
                clock = clock_for(current,current_info)
                upscale(current,target,current_info,profile,metadata=provenance(target,final_stage,resolved_model=model),upscale_model=model,
                        **({'clock':clock} if clock else {}))
            binding = [current_hash, model] if selection == DEFAULT_MODEL else current_hash
            verified_stage(target,current_info,2,render_upscaling,input_hash=binding,
                           allow_legacy=allow_legacy and selection != DEFAULT_MODEL,expected_model=model)
            rendered.append((final_stage,target))
            current = target
        if rendered:
            check_cancel()
            transfers=[]
            for index,(stage,prepared) in enumerate(rendered):
                top = index==len(rendered)-1
                dest = output/relative.parent/prepared.name
                backup=None
                if cfg["archive"]:
                    if not top:
                        dest=archive_layout.folder(output,'deinterlaced')/relative.parent/prepared.name
                    if job["replace"] and stage=="Deinterlaced" and top:
                        dest,backup=path,archive_layout.folder(output,'deinterlaced')/'_BWDIF'/relative
                transfers.append((prepared,dest,backup))
            if cfg["archive"] and job["replace"] and len(rendered)>1:
                transfers.append((path,archive_layout.folder(output,'deinterlaced')/'_BWDIF'/relative,None))
            if cfg["archive"] and not job["replace"]:
                old_stage='deinterlaced' if 'Deinterlaced' in path.stem else 'originals'
                transfers.append((path,archive_layout.folder(output,old_stage)/relative,None))
            check_cancel()
            emit("progress",progress=1,label="Prüfsumme und Ablage")
            hashes=[(dest,source_hash if prepared==actual else sha(prepared)) for prepared,dest,_ in transfers]
            from vhs_studio.data import library_store
            library=library_store.database_for(cfg['output'])
            metadata_moves=[]
            if library.is_file():
                for prepared,dest,backup in transfers:
                    if backup and dest.suffix.lower() in EXTENSIONS:
                        metadata_moves.append((library_store.identity(dest),backup))
                    if not prepared.resolve().is_relative_to(tmp.resolve()) and prepared.suffix.lower() in EXTENSIONS:
                        metadata_moves.append((library_store.identity(prepared),dest))
            journal = dict(journal=persistent/'publication.json', hashes=hashes,
                           relocations=metadata_moves) if persistent is not None else {}
            if confirmed is None:
                publish(transfers,guards,logdir,**journal)
            else:
                def check_paths():
                    check_startup_path(cfg,path)
                    if job['replace']:
                        check_startup_path(cfg,actual,original=True)
                    for prepared,dest,backup in transfers:
                        for location in (prepared,dest,backup):
                            if location is not None:
                                check_startup_output(cfg,location)
                publish(transfers,guards,logdir,check_paths=check_paths,**journal)
            current=next(dest for prepared,dest,_ in transfers if prepared==current)
            for dest,checksum in hashes:
                if sha(dest)!=checksum:
                    raise RuntimeError(f"Prüfsumme stimmt nicht: {dest}")
            relocations=[]
            if persistent is None:
                try:
                    relocations=checkpoints.relocate_metadata(output,metadata_moves,publication_warning)
                except (OSError,sqlite3.Error) as error:
                    publication_warning(f'Video saved; family card relocation needs attention: {error}')
            db.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?)",(checkpoint_key or uuid.uuid4().hex,str(path),str(current),time.strftime("%Y-%m-%d %H:%M:%S"),
                       json.dumps({"actions":job["action"],"files":[{"path":str(p),"sha256":h} for p,h in hashes],"library_relocations":relocations},ensure_ascii=False)))
            db.commit()
        if cfg["ocr"]:
            ocr_scan(current,probe(current),db)
    return str(current)

class ProcessingBusy(RuntimeError):
    pass


@contextmanager
def processing_lock(lockpath):
    import msvcrt

    with lockpath.open("a+b") as lock:
        # Windows can lock the first byte even on an empty file.
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as error:
            raise ProcessingBusy("Der Ordner wird bereits bearbeitet. Nach Abschluss des laufenden Jobs erneut starten.") from error
        yield


def publication_warning(message):
    emit('warning',message=message)


def batch_lock_path(cfg, output):
    return Path(cfg['source'])/'.bearbeitung.lock' if cfg['archive'] else archive_layout.data_folder(output)/'.lauf.lock'


def recover_checkpoint_publications(cfg):
    output = Path(cfg['output']).resolve()
    if not any((output/'.vhs-resume').glob('*/publication.json')):
        return
    normal_lock = batch_lock_path(cfg,output)
    normal_lock.parent.mkdir(parents=True,exist_ok=True)
    with processing_lock(normal_lock), processing_lock(output/'.vhs-resume.lock'):
        checkpoints.recover_publications(output,warn=publication_warning)


def locked_items(items, lockpath, streaming, errors, *, checkpoint_lock=None):
    for item in items:
        # Wait for the next candidate outside the lock. The caller closes this generator on exit.
        try:
            with ExitStack() as held:
                if streaming:
                    held.enter_context(processing_lock(lockpath))
                if checkpoint_lock is not None:
                    held.enter_context(processing_lock(checkpoint_lock))
                yield item
        except ProcessingBusy as error:
            if not streaming:
                raise
            if str(error) not in errors:
                errors.append(str(error))


def process_batch(cfg, items, pause_file, notify, recheck_errors):
    from vhs_studio.data import preferences

    streaming=cfg.get("startup_queue", False)
    output=Path(cfg["output"]).resolve()
    if streaming:
        check_startup_output(cfg,output)
    output.mkdir(parents=True,exist_ok=True)
    if cfg['archive']:
        archive_layout.initialize(output)
    logdir=archive_layout.data_folder(output)
    if streaming:
        check_startup_output(cfg,logdir)
    logdir.mkdir(parents=True,exist_ok=True)
    lockpath=batch_lock_path(cfg,output)
    limit=cfg["limit"] if streaming else 0
    count=failed=0
    with ExitStack() as batch:
        if not streaming:
            batch.enter_context(processing_lock(lockpath))
        with processing_lock(lockpath) if streaming else nullcontext():
            db=batch.enter_context(closing(sqlite3.connect(logdir/"VHS-Studio.sqlite3")))
            db.executescript("""
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,input TEXT,output TEXT,finished TEXT,details TEXT);
            CREATE TABLE IF NOT EXISTS ocr_videos(id INTEGER PRIMARY KEY,path TEXT,size INTEGER,mtime_ns INTEGER,next_second INTEGER,done INTEGER,UNIQUE(path,size,mtime_ns));
            CREATE TABLE IF NOT EXISTS ocr_stamps(video INTEGER,second REAL,date TEXT,raw TEXT,PRIMARY KEY(video,second,date));
            CREATE TABLE IF NOT EXISTS ocr_scans(video INTEGER,fps REAL,next_sample INTEGER DEFAULT 0,done INTEGER DEFAULT 0,PRIMARY KEY(video,fps));
            """)
        checkpoint_lock = output/'.vhs-resume.lock' if cfg.get('_frame_resume') else None
        with closing(locked_items(items,lockpath,streaming,recheck_errors,checkpoint_lock=checkpoint_lock)) as ready:
            for job, confirmed in ready:
                if should_suspend():
                    raise checkpoints.ShutdownRequested
                if STOP_FILE.exists() or pause_file.exists():
                    break
                if checkpoint_lock is not None:
                    checkpoints.recover_publications(output,warn=publication_warning)
                if streaming:
                    try:
                        check_startup_path(cfg,Path(job['path']))
                        if job['replace']:
                            check_startup_path(cfg,Path(job['input']),original=True)
                        sources=source_identities(job)
                        if any(confirmed.get(path) != state for path,state in sources.items()):
                            raise ValueError(f"{job['name']}: {translate(cfg.get('language', 'en'), 'startup.changed_after_check')}")
                        if job['replace']:
                            source=Path(cfg['source'])
                            original=archive_layout.original(source, Path(job['relative']), STAGE.sub('',Path(job['path']).stem))
                            if original != Path(job['input']).resolve():
                                raise ValueError(f"{job['name']}: {translate(cfg.get('language', 'en'), 'startup.changed_after_check')}")
                        if preferences.is_complete(cfg,job):
                            emit("queue_removed", path=job["path"])
                            continue
                    except (OSError,ValueError) as error:
                        emit("queue_removed", path=job["path"])
                        recheck_errors.append(str(error))
                        continue
                    if count == 0:
                        notify('notification.vhs_studio_auto_start_began' if cfg.get('startup') else 'notification.vhs_studio_restoration_started',
                               translate(cfg.get('language','en'), 'notification.the_scheduled_video_batch_has_started'))
                    emit("job",index=count,total=count+1,name=job["name"],recording=job)
                else:
                    emit("job",index=count,total=len(cfg["jobs"]),name=job["name"])
                index=count
                count+=1
                key = None
                try:
                    if not streaming:
                        sources=source_identities(job)
                        snapshot=cfg.get('_source_identities')
                        if snapshot is not None and any(snapshot.get(path)!=value for path,value in sources.items()):
                            raise ValueError(f"{job['name']}: {translate(cfg.get('language', 'en'), 'startup.changed_after_check')}")
                        if preferences.is_complete(cfg,job):
                            emit("result",index=index,status="Fertig",detail="Bereits geprüft und abgeschlossen.")
                            continue
                    key=preferences.completion_key(cfg,job,source_identities=sources)
                    worker_cfg = dict(cfg,_checkpoint_key=key) if cfg.get('_frame_resume') else cfg
                    dest=process_job(worker_cfg,dict(job,_source_identities=sources) if streaming else job,logdir,db)
                    if streaming:
                        db.commit()
                    row=db.execute('SELECT details FROM runs WHERE input=? AND output=? ORDER BY rowid DESC LIMIT 1',(job['path'],dest)).fetchone()
                    outputs=[dest]
                    details = json.loads(row[0]) if row else None
                    if row:
                        outputs += [item['path'] for item in details.get('files',[])]
                    publication = checkpoints.workspace(output,key)/'publication.json' if cfg.get('_frame_resume') else None
                    transaction = json.loads(publication.read_text('utf8')) if publication and publication.is_file() else None
                    def commit_publication():
                        checkpoints.commit_publication(publication,transaction,cfg,job,sources)
                    preferences.record_success(cfg,job,outputs,key=key,source_identities=sources,
                                               publication_id=transaction['id'] if transaction else None,
                                               before_record=commit_publication if transaction else None)
                    emit("result",index=index,status="Fertig",detail=dest)
                    if cfg.get('_frame_resume'):
                        try:
                            if transaction and details is not None:
                                details['library_relocations'] = checkpoints.relocate_metadata(
                                    output,transaction['relocations'],publication_warning)
                                db.execute('UPDATE runs SET details=? WHERE id=?',(json.dumps(details,ensure_ascii=False),key))
                                db.commit()
                            checkpoints.discard(output,key)
                        except (OSError,sqlite3.Error) as cleanup_error:
                            emit('warning',message=str(cleanup_error))
                except checkpoints.ShutdownRequested:
                    if db.in_transaction:
                        db.rollback()
                    if key and cfg.get('_frame_resume'):
                        checkpoints.recover_publication(output,key,warn=publication_warning)
                    raise
                except InterruptedError:
                    if db.in_transaction:
                        db.rollback()
                    if key and cfg.get('_frame_resume') and STOP_FILE.exists():
                        checkpoints.recover_publication(output,key,warn=publication_warning)
                        checkpoints.discard(output,key)
                    emit("result",index=index,status="Abgebrochen",detail="Temporäre Ausgabe verworfen.")
                    break
                except Exception as exc:
                    failed+=1
                    if db.in_transaction:
                        db.rollback()
                    if key and cfg.get('_frame_resume'):
                        try:
                            checkpoints.recover_publication(output,key,warn=publication_warning)
                        except (OSError,ValueError,sqlite3.Error) as recovery_error:
                            emit('warning',message=str(recovery_error))
                    if streaming:
                        with closing(preferences._completion_database()) as pending_db, pending_db:
                            pending_db.execute('UPDATE startup_pending SET last_failure=? WHERE profile=? AND path=?',
                                               (time.time(),preferences.startup_profile_key(cfg),job['path']))
                    emit("result",index=index,status="Fehler",detail=str(exc))
                finally:
                    if streaming and db.in_transaction:
                        db.rollback()
                if limit and count >= limit:
                    break
        if cfg["ocr"] and (not streaming or count):
            try:
                with processing_lock(lockpath) if streaming else nullcontext():
                    export_ocr(db,logdir)
            except ProcessingBusy as error:
                recheck_errors.append(str(error))
    return count, failed, logdir


def source_identities(job):
    from vhs_studio.data import preferences

    identities = (preferences.file_identity(path) for path in {job['input'],job['path']})
    return {item[0]:item[1:] for item in identities}


def worker(config,event_file):
    global EVENTS, JOB_EVENTS, STOP_FILE, SUSPEND_FILE, SHUTDOWN, OCR_RATE, OCR_PROFILE, POLICY, _POLICY_REPORTED, FFMPEG, FFPROBE
    EVENTS=open(event_file,"a",encoding="utf8",buffering=1)
    JOB_EVENTS=None
    cfg=json.loads(Path(config).read_text("utf8"))
    cfg['_frame_resume'] = not cfg.get('scan_only')
    language = cfg.get('language', 'en')

    def notify(title_key, body):
        if not cfg.get('scan_only') and cfg.get('notifications',True):
            from vhs_studio.runtime.notifications import send
            send(translate(language, title_key), body)

    def dependency_progress(name,current,total):
        check_cancel()
        emit('progress',progress=current/max(total,1),label=f'Komponenten laden · {name} · {current/1e6:.1f}/{total/1e6:.1f} MB')

    STOP_FILE=stop_file=Path(config).parent/"stop"
    pause_file=stop_file.with_name("pause")
    SUSPEND_FILE=stop_file.with_name("suspend")
    OCR_RATE=float(cfg.get("ocr_rate",1.0))
    from vhs_studio.jobs.work_policy import WorkPolicy
    POLICY=WorkPolicy(cfg,Path(config).parent)
    _POLICY_REPORTED=None
    try:
        if OCR_RATE not in (.25,.5,1,2,4):
            raise ValueError("Ungültiges OCR-Raster.")
        from vhs_studio.ocr.ocr_options import normalize
        OCR_PROFILE=normalize(cfg.get('ocr_profile'))
        from vhs_studio.jobs.local_jobs import register
        record, JOB_EVENTS = register(config, event_file)
        emit("registered",job_id=record["id"])
        refresh_policy()
        streaming=cfg.get('startup_queue', False)
        runtime.prepare(dict(cfg,scan_only=True) if streaming else cfg,dependency_progress)
        FFMPEG=runtime.asset('media','bin/ffmpeg.exe')
        FFPROBE=runtime.asset('media','bin/ffprobe.exe')
        if cfg.get("scan_only"):
            jobs,errors=discover(cfg)
            emit("plan",jobs=jobs,errors=errors)
            return
        recover_checkpoint_publications(cfg)
        with ExitStack() as stack:
            SHUTDOWN = stack.enter_context(checkpoints.session_shutdown())
            scan=None
            recheck_errors=[]
            logdir=None
            count=failed=0
            if streaming:
                from vhs_studio.jobs.startup_queue import StartupQueue
                scan=stack.enter_context(StartupQueue(
                    cfg, lambda: stop_file.exists() or pause_file.exists() or should_suspend(), refresh_policy,
                    on_found=lambda job: emit("queued", recording=job)))
                items=iter(scan)
                first=next(items,None)
                if first is not None and not STOP_FILE.exists() and not pause_file.exists():
                    if cfg.get('startup'):
                        from vhs_studio.data.preferences import log_startup
                        log_startup(state='processing', job_id=record['id'])
                    runtime.prepare(cfg,dependency_progress)
                    count,failed,logdir=process_batch(cfg,chain((first,),items),pause_file,notify,recheck_errors)
                scan.finish()
            else:
                notify('notification.vhs_studio_auto_start_began' if cfg.get('startup') else 'notification.vhs_studio_restoration_started',
                       translate(language, 'notification.the_scheduled_video_batch_has_started'))
                items=((job,None) for job in cfg["jobs"])
                count,failed,logdir=process_batch(cfg,items,pause_file,notify,recheck_errors)
            limit_reached = streaming and cfg['limit'] and count >= cfg['limit']
            if should_suspend() and not STOP_FILE.exists() and not limit_reached:
                raise checkpoints.ShutdownRequested
        scan_report={}
        if scan and not scan.stopped():
            missing,changed=scan.missing,scan.changed
            errors=scan.errors+recheck_errors
            scan_report=dict(scan_complete=scan.complete,scan_errors=errors,missing_outputs=missing,changed_outputs=changed)
            for error in errors:
                emit("warning",message=error)
            for output in missing:
                emit("warning",message=translate(language,'startup.output_missing',path=output))
            for output in changed:
                emit("warning",message=translate(language,'startup.output_changed',path=output))
        elif scan:
            missing,changed,errors=[],[],[]
            scan_report=dict(scan_complete=False,scan_errors=[],missing_outputs=[],changed_outputs=[])
            if (pause_file.exists() or should_suspend()) and limit_reached:
                scan_report['scan_interrupted']=True
        if STOP_FILE.exists():
            emit("cancelled")
            notify('notification.vhs_studio_batch_cancelled', translate(language, 'notification.completed_outputs_have_been_kept'))
        elif pause_file.exists() and not (streaming and cfg['limit'] and count >= cfg['limit']):
            emit("paused",next_index=count,remaining=0 if streaming else len(cfg["jobs"])-count)
            notify('notification.vhs_studio_batch_paused', translate(language, 'notification.completed_video_saved_remaining_recordings_can'))
        else:
            total=count if streaming else len(cfg["jobs"])
            emit("done",total=total,failed=failed,output=cfg["output"],**scan_report)
            if scan and not scan_report.get('scan_interrupted') and (not scan_report['scan_complete'] or errors or missing or changed):
                notice=translate(language,'startup.check_incomplete')
                if missing:
                    notice=translate(language,'startup.output_missing',path=missing[0])
                elif changed:
                    notice=translate(language,'startup.output_changed',path=changed[0])
                notify('preferences.vhs_studio_auto_start_failed', notice)
            elif scan and not total:
                notify('preferences.vhs_studio_auto_start_complete',
                       translate(language,'preferences.no_pending_recordings_for_this_batch'))
            else:
                notify('notification.vhs_studio_batch_complete',
                       translate(language, 'notification.count_successful_failed_failed_the_scheduled', count=total-failed, failed=failed))
        if logdir is not None and not (scan and scan.stopped()):
            shutil.copyfile(event_file,logdir/("Lauf-"+time.strftime("%Y%m%d-%H%M%S")+".jsonl"))
    except checkpoints.ShutdownRequested:
        emit("suspended")
    except InterruptedError:
        emit("cancelled")
        notify('notification.vhs_studio_batch_cancelled', translate(language, 'notification.completed_outputs_have_been_kept'))
    except BaseException as exc:
        emit("fatal",message=str(exc))
        if not cfg.get('startup_queue'):
            notify('notification.vhs_studio_batch_failed', str(exc))
        raise
    finally:
        POLICY=None
        SHUTDOWN=None
        SUSPEND_FILE=None
        EVENTS.close()
        EVENTS=None
        if JOB_EVENTS:
            JOB_EVENTS.close()
            JOB_EVENTS=None
