"""Shared local job records for GUI, API and opt-in login startup.

Only cooperative file signals are used: no network listener and no killing an
unrelated PID. Event history survives closing the GUI's temporary workspace.
"""
from collections import OrderedDict
import copy
import json
from pathlib import Path
import re
import sys
import threading
import time
import uuid

from vhs_studio.data import preferences


def root():
    return preferences.state_dir() / "jobs"


def location(job_id):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise ValueError("Invalid job ID.")
    folder = root() / job_id
    if not (folder / "job.json").is_file():
        raise ValueError("Unknown job ID.")
    return folder


def events(folder):
    try:
        lines = (folder / "events.jsonl").read_text("utf8").splitlines()
    except FileNotFoundError:
        return []
    result = []
    for line in lines:
        try:
            result.append(json.loads(line))
        except json.JSONDecodeError:
            pass  # The writer may still be flushing its final line.
    return result


def register(config_path, event_path):
    """Worker-side registration also covers legacy GUI launches."""
    import os
    import psutil
    config_path, event_path = Path(config_path), Path(event_path)
    cfg = json.loads(config_path.read_text("utf8"))
    if config_path.parent.parent.resolve() == root().resolve():
        folder = config_path.parent
    else:
        folder = root() / uuid.uuid4().hex
        folder.mkdir(parents=True, exist_ok=True)
    if not cfg.get("scan_only") and '_source_identities' not in cfg:
        cfg["_source_identities"] = {str(Path(job[key]).resolve()):
            preferences.file_identity(job[key])[1:] for job in cfg.get("jobs", [])
            for key in ("path", "input") if Path(job[key]).is_file()}
    preferences.write_json(folder / "config.json", cfg, durable=not cfg.get('scan_only'))
    record = dict(id=folder.name, kind="scan" if cfg.get("scan_only") else "processing",
                  pid=os.getpid(), process_time=psutil.Process().create_time(), created=time.time(),
                  source=cfg["source"], output=cfg["output"],
                  origin="autostart" if cfg.get("startup") else cfg.get("origin", "gui"),
                  control_folder=str(config_path.parent.resolve()), frame_resume=not cfg.get('scan_only'),
                  segment_suspend=not cfg.get('scan_only'))
    # Only the versioned bootstrap payload and a persistent control folder survive an update.
    record['live_update'] = (record['kind'] == 'processing' and config_path.parent.resolve() == folder.resolve()
                             and os.environ.get('VHS_STUDIO_BOOTSTRAP') == '1' and not getattr(sys, 'frozen', False))
    preferences.write_json(folder / "job.json", record, durable=record['frame_resume'])
    # The GUI receives its private stream; observers receive a persistent copy.
    mirror = None
    if event_path.resolve() != (folder / "events.jsonl").resolve():
        mirror = (folder / "events.jsonl").open("a", encoding="utf8", buffering=1)
    return record, mirror


# Keep compact summaries, never the full progress history, in a bounded cache.
_SUMMARY_CACHE_LIMIT = 64
_SUMMARY_CACHE_ITEM_BYTES = 128 * 1024
_summary_cache = OrderedDict()
_summary_lock = threading.Lock()


def _file_signature(path):
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _event_summary(folder):
    path = folder / "events.jsonl"
    empty = dict(completion=None, last=None, results=[], progress=None,policy=None,current=None)
    key = str(path.resolve())
    try:
        signature = _file_signature(path)
    except FileNotFoundError:
        with _summary_lock:
            _summary_cache.pop(key, None)
        return empty
    with _summary_lock:
        cached = _summary_cache.get(key)
        if cached and cached[0] == signature:
            _summary_cache.move_to_end(key)
            return copy.deepcopy(cached[1])
        _summary_cache.pop(key, None)
    summary = empty
    queued = {}
    # Stream large logs instead of retaining thousands of obsolete progress rows.
    try:
        with path.open(encoding="utf8") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event,dict):continue
                kind = event.get("event")
                summary["last"] = event
                if kind in ("done", "fatal", "cancelled", "paused", "suspended", "plan"):
                    summary["completion"] = event
                if kind == "result":
                    position=next((i for i,row in enumerate(summary['results'])
                                   if row.get('index')==event.get('index')),None)
                    if position is None:summary['results'].append(event)
                    else:summary['results'][position]=event
                if kind == "progress":
                    summary["progress"] = event
                    if 'saved' in event:
                        summary.pop('checkpoint_unavailable',None)
                if kind == 'warning' and event.get('checkpoint_unavailable'):
                    summary['checkpoint_unavailable']=True
                if kind == 'job':
                    summary['current']=event
                    summary['progress']=None
                    summary.pop('checkpoint_unavailable',None)
                    if 'recording' in event:
                        recording=event['recording']
                        summary.setdefault('recordings',[]).append(recording)
                        queued.pop(recording.get('path'),None)
                if kind == 'queued':
                    recording=event.get('recording')
                    if isinstance(recording,dict) and isinstance(recording.get('path'),str):
                        queued[recording['path']]=recording
                if kind == 'queue_removed' and isinstance(event.get('path'),str):
                    queued.pop(event['path'],None)
                if kind == 'policy':
                    summary['policy']=event
        unchanged = signature == _file_signature(path)
    except FileNotFoundError:
        return empty
    if queued:
        summary['queued']=list(queued.values())
    if unchanged and len(json.dumps(summary).encode("utf8")) <= _SUMMARY_CACHE_ITEM_BYTES:
        with _summary_lock:
            _summary_cache[key] = (signature, copy.deepcopy(summary))
            _summary_cache.move_to_end(key)
            while len(_summary_cache) > _SUMMARY_CACHE_LIMIT:
                _summary_cache.popitem(last=False)
    return summary


def process_running(record):
    import psutil
    try:
        proc = psutil.Process(record["pid"])
        return abs(proc.create_time() - record["process_time"]) < .01 and proc.is_running()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


def status(job_id):
    folder = location(job_id)
    record = json.loads((folder / "job.json").read_text("utf8"))
    return dict(**record, running=process_running(record), **_event_summary(folder))


class JobSnapshotReader:
    """One background query at a time; the owner polls plain data on its UI thread."""
    def __init__(self, loader=None):
        self._loader = loader if loader is not None else lambda: list_recent(60)
        self._lock = threading.Lock()
        self._busy = False
        self._closed = False
        self._result = None

    def request(self, loader=None):
        with self._lock:
            if self._closed or self._busy or self._result is not None:
                return False
            self._busy = True
        threading.Thread(target=self._read, args=(loader or self._loader,), name="VHS-job-snapshot", daemon=True).start()
        return True

    def _read(self, loader):
        try:
            result = (loader(), None)
        except Exception as error:
            result = (None, str(error))
        with self._lock:
            if not self._closed:
                self._result = result
            self._busy = False

    def take(self):
        with self._lock:
            result, self._result = self._result, None
            return result

    def close(self):
        # Do not join a potentially slow disk read on the GUI thread.
        with self._lock:
            self._closed = True
            self._result = None


def list_recent(limit=20, *, include_running=False):
    if not root().exists():
        return []
    paths = sorted(root().glob("*/job.json"), key=lambda p:p.stat().st_mtime, reverse=True)
    results = []
    count=max(1,min(limit,100))
    for index,path in enumerate(paths):
        try:
            if index>=count:
                if not include_running:break
                if not process_running(json.loads(path.read_text('utf8'))):continue
            results.append(status(path.parent.name))
        except (OSError, ValueError, KeyError):
            continue
    return results


def signal(job_id, kind):
    if kind not in ("stop", "pause", "suspend"):
        raise ValueError("Unknown control signal.")
    state = status(job_id)
    if not state["running"] or state.get("completion"):
        raise ValueError("Job has already stopped.")
    if kind == 'suspend' and not state.get('segment_suspend'):
        raise ValueError('This worker cannot stop at a saved frame checkpoint.')
    folder = Path(state.get("control_folder", location(job_id)))
    # Read-only observers never need PID privileges. Actual controls only target
    # the private config directory recorded for this live worker.
    if not (folder / "config.json").is_file():
        raise ValueError("The active job workspace is unavailable.")
    (folder / kind).touch()
    return dict(job_id=job_id, requested=kind)


def set_policy(job_id, *, mode):
    from vhs_studio.jobs.work_policy import normalize_mode
    mode=normalize_mode(mode)
    state=status(job_id)
    if not state['running'] or state.get('completion'):
        raise ValueError('Job has already stopped.')
    folder=Path(state.get('control_folder',location(job_id)))
    if not (folder/'config.json').is_file():
        raise ValueError('The active job workspace is unavailable.')
    policy=preferences.read_json(folder/'policy.json')
    policy['mode']=mode
    preferences.write_json(folder/'policy.json',policy)
    return dict(job_id=job_id,mode=mode)


def can_resume(state):
    if state['running'] or state.get('kind') != 'processing':
        return False
    ending = (state.get('completion') or {}).get('event')
    return ending == 'paused' or (ending in (None, 'suspended') and state.get('frame_resume')
                                   and not (Path(state['control_folder'])/'stop').exists())


def resume_config(job_id):
    state = status(job_id)
    ending = state.get("completion") or {}
    if not can_resume(state):
        raise ValueError("The job must be paused or interrupted before it can be resumed.")
    cfg = json.loads((location(job_id) / "config.json").read_text("utf8"))
    if cfg.get('upscale'):
        cfg.setdefault('upscale_model', 'OpenProteus')  # Legacy paused jobs had no model field.
    from vhs_studio.jobs.work_policy import normalize_mode
    policy=preferences.read_json(Path(state.get('control_folder',location(job_id)))/'policy.json')
    if 'mode' in policy:
        cfg['cpu_mode']=normalize_mode(policy['mode'])
    if cfg.get("startup_queue"):
        count = ending.get('next_index', sum(row.get('status') in ('Fertig','Fehler') for row in state['results']))
        if cfg["limit"]:
            cfg["limit"]-=count
            if cfg["limit"] <= 0:
                raise ValueError("No remaining videos for this login.")
        resume_first = (state.get('current') or {}).get('recording', {}).get('path')
        return dict(cfg, jobs=[], scan_only=False, startup=False, origin="resume", _resume_first=resume_first)
    if ending.get('event') == 'paused':
        remaining = cfg["jobs"][ending["next_index"]:]
    else:
        complete = {row['index'] for row in state['results'] if row.get('status')=='Fertig'}
        remaining = [job for index,job in enumerate(cfg['jobs']) if index not in complete]
        from vhs_studio.media.engine import recover_checkpoint_publications
        recover_checkpoint_publications(cfg)
        identities = cfg.get('_source_identities')
        if identities:
            remaining = [job for job in remaining if not preferences.has_receipt(
                preferences.completion_key(cfg,job,source_identities=identities), verify=True)]
    if not remaining:
        raise ValueError("No remaining videos.")
    for job in remaining:
        for key in ("path", "input"):
            path=Path(job[key])
            if not path.is_file():
                raise ValueError("A remaining source is missing; scan again.")
            expected=cfg.get("_source_identities",{}).get(str(path.resolve()))
            if expected is None or preferences.file_identity(path)[1:] != expected:
                raise ValueError("A remaining source changed since this batch started; scan again.")
    cfg.update(jobs=remaining, scan_only=False, startup=False, origin="resume")
    return cfg
