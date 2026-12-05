"""Per-user preferences and opt-in login startup. Never requires elevation."""
from vhs_studio.i18n import resolve_language, translate
from vhs_studio.paths import resource_root
import hashlib
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import sqlite3
from vhs_studio.data.archive_layout import sqlite_read_uri
from contextlib import ExitStack, closing


def system_language():
    """Use the user's Windows display language, rather than regional formatting."""
    import locale
    try:
        language = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    except (AttributeError,OSError):
        language = locale.getlocale()[0]
    return resolve_language(language)

def state_dir():
    return Path(os.environ.get('VHS_STUDIO_STATE_DIR') or Path(os.environ.get('LOCALAPPDATA', Path.home()))/'VHS Studio')

def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text('utf8'))
    except (OSError, ValueError):
        return {} if default is None else default

def write_json(path, value):
    import uuid
    path=Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)

def load():
    return read_json(state_dir()/'settings.json')

def save(settings):
    write_json(state_dir()/'settings.json', settings)

def startup_link():
    import win32com.client
    shell=win32com.client.Dispatch('WScript.Shell')
    return Path(shell.SpecialFolders('Startup'))/'VHS Studio - Background.lnk'

def startup_active():
    return bool(read_json(state_dir()/'autostart.json').get('enabled')) and startup_link().exists()

def configure_startup(config=None, enabled=True, link_path=None):
    profile=state_dir()/'autostart.json'
    link=Path(link_path) if link_path is not None else startup_link()
    if not enabled:
        write_json(profile, dict(enabled=False))
        link.unlink(missing_ok=True)
        return
    if not config:
        raise ValueError('No restoration configuration')
    config={k:v for k,v in config.items() if k not in ('jobs','scan_only')}
    write_json(profile, dict(enabled=True, config=config))
    import win32com.client
    shell=win32com.client.Dispatch('WScript.Shell')
    shortcut=shell.CreateShortcut(str(link))
    args=[]
    if os.environ.get('VHS_STUDIO_BOOTSTRAP')=='1':
        shortcut.TargetPath=os.environ['VHS_STUDIO_EXE']
    elif not getattr(sys,'frozen',False):
        shortcut.TargetPath=str(Path(sys.executable).with_name('pythonw.exe'))
        args.append(str((resource_root()/'app.py')))
    else:
        shortcut.TargetPath=sys.executable
    shortcut.Arguments=subprocess.list2cmdline(args+['--autostart'])
    shortcut.WorkingDirectory=str(Path(sys.executable).parent)
    shortcut.WindowStyle=7
    shortcut.Description='VHS Studio: saved restoration profile, after user sign-in'
    shortcut.Save()

def file_identity(path):
    p=Path(path)
    stat=p.stat()
    return [str(p.resolve()), stat.st_size, stat.st_mtime_ns]

def _processing_identity(cfg, job):
    """Only choices that affect this recording's output belong in its identity."""
    stem=Path(job['path']).stem
    deinterlace=bool(job.get('replace',False)) or bool(cfg.get('deinterlace',True) and not re.search(r' - (Deinterlaced|OpenProteus)',stem))
    upscale=bool(cfg.get('upscale',False) and 'OpenProteus' not in stem)
    result=dict(source=str(Path(cfg['source']).resolve()), output=str(Path(cfg['output']).resolve()),
        relative=str(Path(job.get('relative', Path(job['path']).name))),
        archive=bool(cfg.get('archive',False)), deinterlace=deinterlace,
        replace=bool(job.get('replace',False)), upscale=upscale, ocr=bool(cfg.get('ocr',False)))
    if deinterlace or upscale:
        result['output_profile']=cfg.get('output_profile','restoration')
    if result['deinterlace'] or result['replace']:
        result['method']='QTGMC' if result['replace'] else cfg.get('method','QTGMC')
    if result['ocr']:
        from vhs_studio.ocr.ocr_options import normalize
        result.update(ocr_rate=float(cfg.get('ocr_rate',1)),ocr_profile=normalize(cfg.get('ocr_profile')))
    return result


def completion_key(cfg, job, *, source_identities=None):
    if source_identities is not None and not isinstance(source_identities,dict):
        raise ValueError('Invalid source identity snapshot.')
    identities=[]
    for field in ('input','path'):
        path=str(Path(job[field]).resolve())
        if source_identities is None:
            identities.append(file_identity(path))
        else:
            state=source_identities.get(path)
            if not isinstance(state,list) or len(state)!=2 or any(type(value) is not int or value<0 for value in state):
                raise ValueError('Invalid source identity snapshot.')
            identities.append([path,*state])
    payload=[_processing_identity(cfg,job),*identities]
    return 'v2:'+hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()


def job_key(cfg, job):
    return completion_key(cfg,job)


def _completion_database():
    root=state_dir();root.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(root/'completed-jobs.sqlite3',timeout=10)
    try:
        db.execute('CREATE TABLE IF NOT EXISTS completed_jobs(key TEXT PRIMARY KEY, outputs TEXT NOT NULL, finished REAL NOT NULL)')
    except BaseException:
        db.close()
        raise
    return db


def _without_legacy_sidecars(identities):
    if not isinstance(identities,list):return identities
    return [item for item in identities if not (isinstance(item,list) and len(item)==3
        and isinstance(item[0],str) and item[0].lower().endswith('.vhs.json'))]


def _current_outputs(identities):
    identities=_without_legacy_sidecars(identities)
    if not isinstance(identities,list) or not identities:
        return False
    try:
        return all(isinstance(item,list) and len(item)==3 and file_identity(item[0])==item for item in identities)
    except (OSError,ValueError,TypeError):
        return False


def _ocr_complete(cfg, job, identities):
    if not cfg.get('ocr'):
        return True
    from vhs_studio.data.archive_layout import data_folder
    from vhs_studio.media.preflight import planned_transfers
    from vhs_studio.ocr.ocr_options import normalize, profile_id, legacy_profile
    database=data_folder(cfg['output'])/'VHS-Studio.sqlite3'
    if not database.is_file():
        return False
    renders=[row['target'] for row in planned_transfers(cfg,job) if row['kind']=='render']
    target=str(Path(renders[-1] if renders else job['input']).resolve())
    identity=next((item for item in identities if item[0]==target),None)
    if identity is None:
        return False
    profile=normalize(cfg.get('ocr_profile'))
    rate=float(cfg.get('ocr_rate',1))
    try:
        with closing(sqlite3.connect(sqlite_read_uri(database.resolve())+'?mode=ro',uri=True,timeout=10)) as db:
            video=db.execute('SELECT id FROM ocr_videos WHERE path=? AND size=? AND mtime_ns=?',identity).fetchone()
            if not video:
                return False
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr_profile_scans'").fetchone():
                return bool(db.execute('SELECT 1 FROM ocr_profile_scans WHERE video=? AND fps=? AND profile_id=? AND done=1',
                    (video[0],rate,profile_id(profile))).fetchone())
            if profile==legacy_profile():
                return bool(db.execute('SELECT 1 FROM ocr_scans WHERE video=? AND fps=? AND done=1',
                    (video[0],rate)).fetchone())
    except sqlite3.Error:
        return False
    return False


def record_success(cfg, job, outputs, *, key=None, source_identities=None):
    """Validate original identities at their planned post-publication locations."""
    from vhs_studio.media.preflight import planned_transfers
    transfers=planned_transfers(cfg,job)
    guarded_outputs=[]
    if source_identities is not None:
        initial=completion_key(cfg,job,source_identities=source_identities)
        if key is not None and initial!=key:
            raise ValueError('Source snapshot does not match the completion key.')
        key=initial
        for field in ('input','path'):
            source=str(Path(job[field]).resolve())
            relocated=next((row['target'] for row in transfers
                if row['kind']=='move' and str(Path(row['source']).resolve())==source),None)
            if relocated is None:
                relocated=next((row['backup'] for row in transfers
                    if row['kind']=='render' and row.get('backup') and str(Path(row['target']).resolve())==source),None)
            checked=relocated or source
            if file_identity(checked)[1:]!=source_identities[source]:
                raise ValueError('Source changed before completion was recorded.')
            if relocated and Path(source).exists() and not any(row['kind']=='render'
                    and str(Path(row['target']).resolve())==source for row in transfers):
                raise ValueError('Source changed before completion was recorded.')
            if relocated:guarded_outputs.append(checked)
        try:current=completion_key(cfg,job)
        except FileNotFoundError:current=None
    else:
        current=completion_key(cfg,job)
    if key is None:
        key=current
    if not isinstance(key,str) or not key.startswith('v2:') or len(key)!=67:
        raise ValueError('Invalid completion key.')
    try:
        int(key[3:],16)
    except ValueError:
        raise ValueError('Invalid completion key.') from None
    if source_identities is None and current!=key:
        raise ValueError('Source changed before completion was recorded.')
    identities=[file_identity(path) for path in sorted({str(Path(path).resolve()) for path in [*outputs,*guarded_outputs]
        if not str(path).lower().endswith('.vhs.json')})]
    if not identities:
        raise ValueError('A successful job must have verified outputs.')
    expected={str(Path(row['target']).resolve()) for row in transfers
              if row['kind']=='render'}
    if not expected.issubset({identity[0] for identity in identities}):
        raise ValueError('Completion is missing a required rendition.')
    if not _ocr_complete(cfg,job,identities):
        raise ValueError('Completion is missing the matching finished OCR scan.')
    with closing(_completion_database()) as db, db:
        # A replacement has a new identity at its old pathname; retain both lookups.
        for receipt_key in {key,current} - {None}:
            db.execute('INSERT OR REPLACE INTO completed_jobs VALUES(?,?,?)',
                       (receipt_key,json.dumps(identities),time.time()))
    return key


def _legacy_key(cfg, job):
    payload=[cfg,file_identity(job['input']),file_identity(job['path'])]
    return hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()


def _legacy_variants(saved, current):
    base={key:value for key,value in saved.items() if not key.startswith('_') and key not in ('jobs','scan_only','startup','origin')}
    for limit in {base.get('limit',2),current.get('limit',2),2}:
        candidate=dict(base,limit=limit)
        variants=[candidate,dict(candidate,gentle=candidate.get('cpu_mode','gentle')=='gentle')]
        for variant in variants:
            yield variant
            yield {key:value for key,value in variant.items() if not (key in ('cpu_cores','ocr_profile') and value is None)}


def _legacy_match(cfg, job, ledger):
    """Never infer completion from an output filename alone."""
    for candidate in (completion_key(cfg,job),_legacy_key(cfg,job)):
        old=ledger.get(candidate)
        if isinstance(old,dict) and _current_outputs(old.get('outputs')):
            return old['outputs']
    expected={str(Path(job[key]).resolve()):file_identity(job[key])[1:] for key in ('input','path')}
    for config_file in (state_dir()/'jobs').glob('*/config.json'):
        saved=read_json(config_file)
        if not isinstance(saved,dict) or saved.get('scan_only'):
            continue
        snapshots=saved.get('_source_identities',{})
        if not isinstance(snapshots,dict) or any(snapshots.get(path)!=identity for path,identity in expected.items()):
            continue
        try:
            matches=[(index,old_job) for index,old_job in enumerate(saved.get('jobs',[]))
                if all(str(Path(old_job[key]).resolve())==str(Path(job[key]).resolve()) for key in ('input','path'))
                and _processing_identity(saved,old_job)==_processing_identity(cfg,job)]
            if not matches:
                continue
            from vhs_studio.jobs.local_jobs import events
            successful={event.get('index'):event for event in events(config_file.parent)
                if event.get('event')=='result' and event.get('status')=='Fertig'}
            for index,old_job in matches:
                result=successful.get(index)
                if not result:
                    continue
                for variant in _legacy_variants(saved,cfg):
                    old=ledger.get(_legacy_key(variant,old_job))
                    if not isinstance(old,dict) or not _current_outputs(old.get('outputs')):
                        continue
                    main=str(Path(result.get('detail','')).resolve())
                    if main in {identity[0] for identity in old['outputs']}:
                        return old['outputs']
        except (OSError,ValueError,KeyError,TypeError):
            continue
    return None


def _stored_outputs(key):
    database=state_dir()/'completed-jobs.sqlite3'
    if database.is_file():
        with closing(sqlite3.connect(database,timeout=10)) as db:
            row=db.execute('SELECT outputs FROM completed_jobs WHERE key=?',(key,)).fetchone()
        if row:
            try:
                return _without_legacy_sidecars(json.loads(row[0]))
            except ValueError:
                return []
    return None


def is_complete(cfg, job):
    try:
        key=completion_key(cfg,job)
    except (OSError,ValueError):
        return False
    identities=_stored_outputs(key)
    if identities is not None:
        return _current_outputs(identities) and _ocr_complete(cfg,job,identities)
    ledger=read_json(state_dir()/'autostart-completed.json')
    if not isinstance(ledger,dict) or not ledger:
        return False
    identities=_legacy_match(cfg,job,ledger)
    if identities:
        try:
            record_success(cfg,job,[identity[0] for identity in identities],key=key)
            return True
        except (OSError,ValueError):
            return False
    return False

def _result_outputs(cfg, job, result):
    from vhs_studio.data.archive_layout import data_folder
    outputs={str(result['detail'])}
    database=data_folder(cfg['output'])/'VHS-Studio.sqlite3'
    if database.is_file():
        with closing(sqlite3.connect(database,timeout=10)) as db:
            row=db.execute('SELECT details FROM runs WHERE input=? AND output=? ORDER BY rowid DESC LIMIT 1',
                           (job['path'],result['detail'])).fetchone()
        if row:
            outputs.update(item['path'] for item in json.loads(row[0])['files'])
    return sorted(outputs)


def run_startup(*, show_tray=False):
    """One batch per login. Completion ledger prevents repeats in export mode."""
    import msvcrt
    from vhs_studio.mcp_server import serve
    root=state_dir(); root.mkdir(parents=True, exist_ok=True)
    def call(tool, **arguments):
        return serve(request=dict(tool=tool,arguments=arguments))
    def wait(job,observe=None):
        while True:
            status=call('get_job_status',job_id=job['id'])
            if observe:
                observe(status)
            if not status['running']:
                return status
            time.sleep(.5)
    def log(**fields):
        write_json(root/'autostart-status.json', dict(updated=time.strftime('%Y-%m-%d %H:%M:%S'), **fields))
        if fields.get('state') in ('nothing_pending','error') and cfg.get('notifications',True):
            from vhs_studio.runtime.notifications import send
            if fields['state']=='nothing_pending':
                send(translate(cfg.get('language', 'en'), 'preferences.vhs_studio_auto_start_complete'),
                     translate(cfg.get('language', 'en'), 'preferences.no_pending_recordings_for_this_batch'))
            else:
                send(translate(cfg.get('language', 'en'), 'preferences.vhs_studio_auto_start_failed'),fields.get('error',''))
    cfg={}
    with (root/'autostart.lock').open('a+b') as lock, ExitStack() as ui:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b'0'); lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            return
        try:
            profile=read_json(root/'autostart.json')
            if not profile.get('enabled'):
                return
            cfg=profile['config']
            if show_tray and sys.platform == 'win32':
                try:
                    from vhs_studio.ui.startup_tray import startup_tray
                except ImportError:
                    pass
                else:
                    ui.enter_context(startup_tray(cfg.get('language', system_language())))
            options={k:v for k,v in cfg.items() if k not in ('source','output','gentle')}
            limit=options.get('limit',2)
            options['limit']=0
            log(state='scanning')
            scan=call('scan_folder',source=cfg['source'],output=cfg['output'],options=options)
            status=wait(scan)
            plan=status.get('completion') or {}
            if plan.get('event')!='plan':
                raise RuntimeError(str(plan))
            ledger=read_json(root/'autostart-completed.json')
            if not isinstance(ledger,dict):
                ledger={}
            pending=[]
            keys=[]
            source_snapshots=[]
            for job in plan['jobs']:
                if not is_complete(cfg,job):
                    sources={str(Path(job[field]).resolve()):file_identity(job[field])[1:] for field in ('input','path')}
                    pending.append(job);source_snapshots.append(sources)
                    keys.append(completion_key(cfg,job,source_identities=sources))
                    if limit and len(pending)>=limit:
                        break
            if not pending:
                log(state='nothing_pending',scan_id=scan['id'],errors=plan.get('errors',[]))
                return
            # Save the filtered plan in the scan's private job file. Existing
            # start_processing uses that plan; the engine still takes its lock.
            from vhs_studio.mcp_server import JOBS
            with (JOBS/scan['id']/'events.jsonl').open('a',encoding='utf8') as stream:
                stream.write(json.dumps(dict(event='plan',jobs=pending,errors=plan.get('errors',[])))+'\n')
            job=call('start_processing',scan_id=scan['id'],origin='autostart')
            log(state='processing',job_id=job['id'],count=len(pending))
            recorded=set()
            completion_errors={}
            def observe(status):
                for result in status.get('results',[]):
                    index=result.get('index')
                    if result.get('status')!='Fertig' or type(index) is not int or not 0<=index<len(pending) or index in recorded:
                        continue
                    try:
                        receipt=_stored_outputs(keys[index])
                        outputs=[item[0] for item in receipt] if _current_outputs(receipt) else _result_outputs(cfg,pending[index],result)
                        record_success(cfg,pending[index],outputs,key=keys[index],source_identities=source_snapshots[index])
                        ledger[keys[index]]=dict(outputs=[file_identity(path) for path in outputs])
                        # Compatibility mirror; only this startup-lock owner writes it.
                        write_json(root/'autostart-completed.json',ledger)
                        recorded.add(index)
                        completion_errors.pop(index,None)
                    except (OSError,ValueError,KeyError,sqlite3.Error) as error:
                        completion_errors[index]=str(error)
            status=wait(job,observe)
            log(state='finished',job_id=job['id'],completion=status.get('completion'),results=status['results'],
                completion_errors=completion_errors)
        except Exception as error:
            log(state='error',error=str(error))
