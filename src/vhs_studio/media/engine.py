"""VHS Studio processing engine."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from fractions import Fraction
from contextlib import closing
from vhs_studio.runtime import runtime_components as runtime
from vhs_studio.data import archive_layout

from vhs_studio.paths import resource_root
ROOT = resource_root()
FFMPEG = runtime.asset('media','bin/ffmpeg.exe')
FFPROBE = runtime.asset('media','bin/ffprobe.exe')
EXTENSIONS = {".mkv", ".mp4", ".avi", ".mov", ".mpg", ".mpeg", ".vob", ".mts", ".m2ts", ".dv"}
EXCLUDED = archive_layout.EXCLUDED | {"_Autostart-Transfer", "$RECYCLE.BIN", "System Volume Information"}
STAGE = re.compile(r" - (Original|Deinterlaced(?: QTGMC| BWDIF)?|OpenProteus)$", re.I)
EVENTS = None
JOB_EVENTS = None
STOP_FILE = None
OCR_RATE = 1.0
OCR_PROFILE = None
POLICY = None
_POLICY_REPORTED = None


def refresh_policy():
    global _POLICY_REPORTED
    if POLICY:
        POLICY.refresh()
        status=POLICY.status
        key=(status.get('mode'),status.get('cpu_applied'),status.get('io_applied'),tuple(status.get('warnings',[])))
        if key!=_POLICY_REPORTED:
            _POLICY_REPORTED=key
            emit('policy',**status)

def check_cancel():
    if POLICY:
        refresh_policy()
    if STOP_FILE and STOP_FILE.exists():
        raise InterruptedError("Vom Benutzer abgebrochen.")

def emit(event, **values):
    if EVENTS:
        line = json.dumps({"event": event, **values}, ensure_ascii=False) + "\n"
        EVENTS.write(line)
        EVENTS.flush()
        if JOB_EVENTS:
            JOB_EVENTS.write(line)
            JOB_EVENTS.flush()

def command(args, **kwargs):
    result = subprocess.run(list(map(str, args)), capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, **kwargs)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf8", errors="replace")[-2500:] or "Prozess wurde beendet.")
    return result

def probe(path):
    global FFMPEG, FFPROBE
    runtime.ensure('media')
    FFMPEG=runtime.asset('media','bin/ffmpeg.exe')
    FFPROBE=runtime.asset('media','bin/ffprobe.exe')
    data = json.loads(command([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", path], timeout=45).stdout)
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
    try:
        data=json.loads(tags.get('vhs_studio',''))
        method=data.get('processing',{}).get('deinterlacing') if isinstance(data,dict) else None
        if isinstance(method,str) and method.upper() in ('QTGMC','BWDIF'):
            return method.upper()
    except (ValueError,TypeError,AttributeError):
        pass
    comment=str(tags.get('comment',''))
    for method in ('QTGMC','BWDIF'):
        if re.search(r'\b'+method+r'\b',comment,re.I):return method
    return None


def discover(cfg):
    source = Path(cfg["source"]).resolve()
    output = Path(cfg["output"]).resolve()
    jobs, errors = [], []
    for folder, directories, names in os.walk(source):
        check_cancel()
        directories[:] = sorted(d for d in directories if d not in EXCLUDED and not d.startswith(".vhs-"))
        if output != source:
            directories[:] = [d for d in directories if not (Path(folder) / d).resolve().is_relative_to(output)]
        if not cfg["recursive"]:
            directories[:] = []
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix.lower() not in EXTENSIONS:
                continue
            processed = bool(re.search(r" - (Deinterlaced|OpenProteus)", path.stem))
            try:
                info = probe(path)
                actions, actual, replacement = [], path, False
                if cfg["replace"] and " - Deinterlaced" in path.stem:
                    if deinterlacing_method(info)!='QTGMC':
                        old = archive_layout.original(source,path.relative_to(source),STAGE.sub('',path.stem))
                        if old and probe(old)["interlaced"]:
                            actual, replacement = old, True
                            actions.append("QTGMC-Austausch")
                if cfg["deinterlace"] and not processed:
                    actions.append("Deinterlacing" if info["interlaced"] else "MP4 erstellen")
                if cfg["upscale"] and "OpenProteus" not in path.stem:
                    if info["interlaced"] and not actions:
                        errors.append(f"{name}: Vor dem Upscaling Deinterlacing aktivieren.")
                        continue
                    actions.append("OpenProteus 2×")
                if cfg["ocr"]:
                    actions.append("Datums-OCR")
                if not actions:
                    continue
                job=dict(path=str(path), input=str(actual), relative=str(path.relative_to(source)), name=name,
                         seconds=info["seconds"], action=" → ".join(actions), replace=replacement)
                from vhs_studio.data import preferences
                if preferences.is_complete(cfg,job):
                    continue
                jobs.append(job)
                emit("scan", count=len(jobs), name=name)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
    jobs.sort(key=lambda j: (bool(j["replace"]), Path(j["path"]).stat().st_size if j["replace"] else j["name"]))
    return (jobs[:cfg["limit"]] if cfg["limit"] else jobs), errors

def encode_options(comment="", profile=None, metadata=None):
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
    args += [
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags",
            "+faststart+use_metadata_tags" if metadata is not None else "+faststart"]
    if metadata is not None:
        args += ['-metadata','vhs_studio='+json.dumps(metadata,ensure_ascii=False,separators=(',',':'))]
        if re.fullmatch(r'\s*(?:Deinterlacing\s*:\s*)?(?:QTGMC|BWDIF)(?:\s*\([^)]*\))?\s*',comment,re.I):
            comment=''
        return args+['-metadata','comment='+comment]
    return args + (["-metadata", "comment=" + comment] if comment else [])

def run_encoder(args, seconds, label):
    with tempfile.TemporaryFile() as error:
        with subprocess.Popen([str(FFMPEG), "-n", "-nostdin", "-v", "warning", "-progress", "pipe:1", *map(str,args)],
                              stdout=subprocess.PIPE, stderr=error, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            for line in iter(proc.stdout.readline, b""):
                if POLICY:
                    refresh_policy()
                if STOP_FILE and STOP_FILE.exists():
                    proc.kill()
                    proc.wait()
                    raise InterruptedError("Vom Benutzer abgebrochen.")
                if line.startswith(b"out_time_us="):
                    try:
                        emit("progress", progress=min(1, int(line.split(b"=")[1]) / 1e6 / seconds), label=label)
                    except ValueError:
                        pass
            if proc.wait():
                error.seek(0)
                raise RuntimeError(error.read().decode(errors="replace")[-2500:])

def qtgmc(source, target, info, profile=None, metadata=None):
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
    args = [str(FFMPEG), "-n", "-nostdin", "-v", "warning", "-f", "yuv4mpegpipe", "-i", "pipe:0", "-i", str(source),
            "-map", "0:v", "-map", "1:a?", "-vf", f"setsar={sar}", *colors, *encode_options(comment, profile, metadata), str(target)]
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

def upscale(source, target, info, profile=None, metadata=None):
    from vhs_studio.media.inference_backend import load
    wrapped=load()
    video = info["video"]
    sar = Fraction(video.get("sample_aspect_ratio", "1:1").replace(":", "/"))
    width, height = round(video["width"] * sar / 2) * 2, video["height"]
    fps = Fraction(video["avg_frame_rate"])
    model = runtime.asset('openproteus','model/2x_OpenProteus_Compact_i2_70K')
    net = wrapped.UPSCALEWrapped(0, False, 2)
    net.set_parameters(128, 2)
    net.load(str(model)+".param", str(model)+".bin")
    decoder_args = [str(FFMPEG), "-v", "error", "-i", str(source), "-map", "0:v", "-vf", f"scale={width}:{height},setsar=1",
                    "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    encoder_args = [str(FFMPEG), "-n", "-nostdin", "-v", "warning", "-f", "rawvideo", "-pixel_format", "rgb24",
                    "-video_size", f"{width*2}x{height*2}", "-framerate", str(fps), "-i", "pipe:0", "-i", str(source),
                    "-map", "0:v", "-map", "1:a?", "-vf", "setsar=1",
                    *encode_options(next((str(value) for key,value in info.get('format',{}).get('tags',{}).items() if key.casefold()=='comment'),''), profile, metadata), str(target)]
    with tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as decerr:
        with subprocess.Popen(decoder_args, stdout=subprocess.PIPE, stderr=decerr, creationflags=subprocess.CREATE_NO_WINDOW) as dec:
            with subprocess.Popen(encoder_args, stdin=subprocess.PIPE, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW) as enc:
                try:
                    size, count = width*height*3, 0
                    while True:
                        check_cancel()
                        data = dec.stdout.read(size)
                        if not data:
                            break
                        if len(data) != size:
                            raise ValueError("Unvollständiges Videobild.")
                        incoming = wrapped.UPSCALEImage(data,width,height,3)
                        outgoing = wrapped.UPSCALEImage(bytes(size*4),width*2,height*2,3)
                        net.process(incoming,outgoing)
                        enc.stdin.write(outgoing.get_data())
                        count += 1
                        if count % 10 == 0:
                            emit("progress",progress=min(1,count/float(fps)/info["seconds"]),label="OpenProteus · Details aufarbeiten")
                    enc.stdin.close()
                    if dec.wait() or enc.wait():
                        err.seek(0); decerr.seek(0)
                        raise RuntimeError((err.read()+decerr.read()).decode(errors="replace")[-2500:])
                finally:
                    for proc in (dec,enc):
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait()

def validate(info, target, factor=1):
    out = probe(target)
    if abs(out["seconds"]-info["seconds"]) > max(.6, info["seconds"]*.001):
        raise ValueError("Ausgabe und Quelle haben unterschiedliche Längen.")
    if factor == 1 and (out["video"]["width"],out["video"]["height"]) != (info["video"]["width"],info["video"]["height"]):
        raise ValueError("Unerwartete Bildgröße.")
    if factor == 2 and out["video"]["height"] != info["video"]["height"]*2:
        raise ValueError("Unerwartete Upscale-Bildgröße.")
    if any(s["codec_type"]=="audio" for s in info["streams"]) and not any(s["codec_type"]=="audio" for s in out["streams"]):
        raise ValueError("Die Tonspur fehlt.")
    for point in (0,max(0,out["seconds"]-1.5)):
        command([FFMPEG,"-v","error","-xerror","-ss",point,"-i",target,"-t",1.5,"-f","null","NUL"])
    return out

def publish(transfers, guards, logdir):
    for path,state in guards:
        if identity(path) != state:
            raise RuntimeError(f"Quelle wurde während der Bearbeitung geändert: {path}")
    for prepared,target,backup in transfers:
        if backup and backup.exists():
            raise FileExistsError(f"Sicherung existiert: {backup}")
        if not backup and target.exists():
            raise FileExistsError(f"Ausgabe existiert: {target}")
    journal = logdir / ("Uebergabe-"+uuid.uuid4().hex+".json")
    journal.write_text(json.dumps([{"prepared":str(a),"target":str(b),"backup":str(c) if c else None}
                                   for a,b,c in transfers],ensure_ascii=False),encoding="utf8")
    moves, installed = [], []
    try:
        for prepared,target,backup in transfers:
            target.parent.mkdir(parents=True,exist_ok=True)
            if backup:
                backup.parent.mkdir(parents=True,exist_ok=True)
                target.rename(backup)
                moves.append((backup,target))
            prepared.rename(target)
            installed.append((target,prepared))
        journal.unlink()
    except BaseException:
        for target,prepared in reversed(installed):
            target.rename(prepared)
        for backup,target in reversed(moves):
            backup.rename(target)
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
    info = probe(actual)
    guards = [(actual,identity(actual))]
    if actual!=path:
        guards.append((path,identity(path)))
    relative = Path(job["relative"])
    stem = STAGE.sub("",path.stem)
    profile = cfg.get("output_profile", "restoration")
    encode_options(profile=profile)  # Validate before rendering or moving anything.
    deint = job["replace"] or (cfg["deinterlace"] and not re.search(r" - (Deinterlaced|OpenProteus)",path.stem))
    source_hash=sha(actual) if deint or cfg['upscale'] and 'OpenProteus' not in path.stem else None
    from vhs_studio.media.archive_pass import document
    def provenance(target,stage):
        method=('QTGMC' if job['replace'] else cfg['method']) if deint and info['interlaced'] else deinterlacing_method(info)
        selected=dict(cfg,deinterlace=bool(deint),replace=bool(job['replace']),method=method,upscale=stage=='OpenProteus')
        name=path.name if cfg['archive'] and job['replace'] and stage=='Deinterlaced' and not (cfg['upscale'] and 'OpenProteus' not in path.stem) else target.name
        return document(actual.name,source_hash,name,info,selected,stage)
    with tempfile.TemporaryDirectory(prefix=".vhs-",dir=output) as directory:
        tmp, current, rendered = Path(directory),actual,[]
        emit("workspace",path=str(tmp))
        if deint:
            method = "QTGMC" if job["replace"] else cfg["method"]
            target = tmp/(stem+" - Deinterlaced.mp4")
            if info["interlaced"] and method=="QTGMC":
                qtgmc(actual,target,info,profile,metadata=provenance(target,'Deinterlaced'))
            else:
                filters = ["-vf","bwdif=mode=send_field:parity=auto:deint=all"] if info["interlaced"] else []
                comment=next((str(value) for key,value in info.get('format',{}).get('tags',{}).items() if key.casefold()=='comment'),'')
                run_encoder(["-i",actual,"-map","0:v","-map","0:a?",*filters,*encode_options(comment,profile,provenance(target,'Deinterlaced')),target],info["seconds"],"VHS · MP4 erstellen")
            validate(info,target)
            rendered.append(("Deinterlaced",target))
            current = target
        if cfg["upscale"] and "OpenProteus" not in path.stem:
            target = tmp/(stem+" - OpenProteus.mp4")
            current_info = probe(current)
            upscale(current,target,current_info,profile,metadata=provenance(target,'OpenProteus'))
            validate(current_info,target,2)
            rendered.append(("OpenProteus",target))
            current = target
        if rendered:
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
            publish(transfers,guards,logdir)
            current=next(dest for prepared,dest,_ in transfers if prepared==current)
            for dest,checksum in hashes:
                if sha(dest)!=checksum:
                    raise RuntimeError(f"Prüfsumme stimmt nicht: {dest}")
            relocations=[]
            for old_identity,new_path in metadata_moves:
                try:
                    relocations.append(library_store.relocate(library,old_identity,new_path))
                except (OSError,sqlite3.Error,ValueError) as error:
                    warning=f'Video saved; family card relocation needs attention: {error}'
                    relocations.append(dict(relocated=False,error=str(error),old_identity=old_identity,new_path=str(new_path)))
                    emit('warning',message=warning)
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?)",(uuid.uuid4().hex,str(path),str(current),time.strftime("%Y-%m-%d %H:%M:%S"),
                       json.dumps({"actions":job["action"],"files":[{"path":str(p),"sha256":h} for p,h in hashes],"library_relocations":relocations},ensure_ascii=False)))
            db.commit()
        if cfg["ocr"]:
            ocr_scan(current,probe(current),db)
    return str(current)

def worker(config,event_file):
    global EVENTS, JOB_EVENTS, STOP_FILE, OCR_RATE, OCR_PROFILE, POLICY, _POLICY_REPORTED, FFMPEG, FFPROBE
    import psutil
    EVENTS=open(event_file,"a",encoding="utf8",buffering=1)
    JOB_EVENTS=None
    cfg=json.loads(Path(config).read_text("utf8"))
    def notify(title_de,title_en,body_de,body_en):
        if not cfg.get('scan_only') and cfg.get('notifications',True):
            from vhs_studio.runtime.notifications import send
            de=cfg.get('language','en')=='de'
            send(title_de if de else title_en,body_de if de else body_en)
    STOP_FILE=Path(config).parent/"stop"
    OCR_RATE=float(cfg.get("ocr_rate",1.0))
    from vhs_studio.jobs.work_policy import WorkPolicy
    POLICY=WorkPolicy(cfg,Path(config).parent)
    _POLICY_REPORTED=None
    POLICY.refresh()
    if OCR_RATE not in (.25,.5,1,2,4):
        raise ValueError("Ungültiges OCR-Raster.")
    try:
        from vhs_studio.ocr.ocr_options import normalize
        OCR_PROFILE=normalize(cfg.get('ocr_profile'))
        from vhs_studio.jobs.local_jobs import register
        record, JOB_EVENTS = register(config, event_file)
        emit("registered",job_id=record["id"])
        refresh_policy()
        notify('VHS Studio · Autostart gestartet' if cfg.get('startup') else 'VHS Studio · Restaurierung gestartet',
               'VHS Studio · Auto-start began' if cfg.get('startup') else 'VHS Studio · Restoration started',
               'Der geplante Videolauf wurde gestartet.','The scheduled video batch has started.')
        def dependency_progress(name,current,total):
            check_cancel()
            emit('progress',progress=current/max(total,1),label=f'Komponenten laden · {name} · {current/1e6:.1f}/{total/1e6:.1f} MB')
        runtime.prepare(cfg,dependency_progress)
        FFMPEG=runtime.asset('media','bin/ffmpeg.exe')
        FFPROBE=runtime.asset('media','bin/ffprobe.exe')
        jobs,errors=discover(cfg) if cfg.get("scan_only") else (cfg["jobs"],[])
        if cfg.get("scan_only"):
            emit("plan",jobs=jobs,errors=errors)
            return
        output=Path(cfg["output"]).resolve()
        output.mkdir(parents=True,exist_ok=True)
        if cfg['archive']:
            archive_layout.initialize(output)
        logdir=archive_layout.data_folder(output)
        logdir.mkdir(parents=True,exist_ok=True)
        import msvcrt
        lockpath=Path(cfg["source"])/".bearbeitung.lock" if cfg["archive"] else logdir/".lauf.lock"
        with lockpath.open("a+b") as lock:
            lock.seek(0)
            if not lock.read(1):
                lock.write(bytes([0]));lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:
                raise RuntimeError("Der Ordner wird bereits bearbeitet. Nach Abschluss des laufenden Jobs erneut starten.")
            with closing(sqlite3.connect(logdir/"VHS-Studio.sqlite3")) as db:
                db.executescript("""
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,input TEXT,output TEXT,finished TEXT,details TEXT);
                CREATE TABLE IF NOT EXISTS ocr_videos(id INTEGER PRIMARY KEY,path TEXT,size INTEGER,mtime_ns INTEGER,next_second INTEGER,done INTEGER,UNIQUE(path,size,mtime_ns));
                CREATE TABLE IF NOT EXISTS ocr_stamps(video INTEGER,second REAL,date TEXT,raw TEXT,PRIMARY KEY(video,second,date));
                CREATE TABLE IF NOT EXISTS ocr_scans(video INTEGER,fps REAL,next_sample INTEGER DEFAULT 0,done INTEGER DEFAULT 0,PRIMARY KEY(video,fps));
                """)
                failed=0
                paused=False
                for index,job in enumerate(jobs):
                    if STOP_FILE.exists():
                        emit("cancelled")
                        break
                    if (Path(config).parent/"pause").exists():
                        emit("paused",next_index=index,remaining=len(jobs)-index)
                        paused=True
                        break
                    emit("job",index=index,total=len(jobs),name=job["name"])
                    try:
                        from vhs_studio.data import preferences
                        source_identities={str(Path(job[field]).resolve()):preferences.file_identity(job[field])[1:]
                                           for field in ('input','path')}
                        key=preferences.completion_key(cfg,job,source_identities=source_identities)
                        if preferences.is_complete(cfg,job):
                            emit("result",index=index,status="Fertig",detail="Bereits geprüft und abgeschlossen.")
                            continue
                        dest=process_job(cfg,job,logdir,db)
                        row=db.execute('SELECT details FROM runs WHERE input=? AND output=? ORDER BY rowid DESC LIMIT 1',(job['path'],dest)).fetchone()
                        outputs=[dest]
                        if row:
                            outputs += [item['path'] for item in json.loads(row[0]).get('files',[])]
                        preferences.record_success(cfg,job,outputs,key=key,source_identities=source_identities)
                        emit("result",index=index,status="Fertig",detail=dest)
                    except InterruptedError:
                        emit("result",index=index,status="Abgebrochen",detail="Temporäre Ausgabe verworfen.")
                        emit("cancelled")
                        break
                    except Exception as exc:
                        failed+=1
                        emit("result",index=index,status="Fehler",detail=str(exc))
                if cfg["ocr"]:
                    export_ocr(db,logdir)
                if paused:
                    notify('VHS Studio · Lauf pausiert','VHS Studio · Batch paused',
                        'Fertiges Video abgelegt. Ausstehende Videos können fortgesetzt werden.',
                        'Completed video saved. Remaining recordings can be resumed.')
                elif not STOP_FILE.exists():
                    emit("done",total=len(jobs),failed=failed,output=str(output))
                    notify('VHS Studio · Lauf abgeschlossen','VHS Studio · Batch complete',
                        f'{len(jobs)-failed} erfolgreich, {failed} Fehler. Der geplante Lauf ist beendet.',
                        f'{len(jobs)-failed} successful, {failed} failed. The scheduled batch has finished.')
                else:
                    notify('VHS Studio · Lauf abgebrochen','VHS Studio · Batch cancelled',
                        'Fertige Ergebnisse bleiben erhalten.','Completed outputs have been kept.')
                shutil.copyfile(event_file,logdir/("Lauf-"+time.strftime("%Y%m%d-%H%M%S")+".jsonl"))
    except BaseException as exc:
        emit("fatal",message=str(exc))
        notify('VHS Studio · Lauf fehlgeschlagen','VHS Studio · Batch failed',str(exc),str(exc))
        raise
    finally:
        POLICY=None
        EVENTS.close()
        EVENTS=None
        if JOB_EVENTS:
            JOB_EVENTS.close()
            JOB_EVENTS=None
