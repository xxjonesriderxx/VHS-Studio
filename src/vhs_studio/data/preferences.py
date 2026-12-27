"""Per-user preferences and opt-in login startup. Never requires elevation."""
from vhs_studio.i18n import resolve_language, translate
from vhs_studio.paths import resource_root
import hashlib
import ctypes
import json
import os
from pathlib import Path
from vhs_studio.media.models import is_processed, is_upscaled, model_name
import subprocess
import sys
import time
import sqlite3
from vhs_studio.data.archive_layout import sqlite_read_uri
from contextlib import ExitStack, closing, nullcontext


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


def durable_move(source, target, *, replace=False):
    if os.name == 'nt':
        from ctypes import wintypes
        move = ctypes.WinDLL('kernel32',use_last_error=True).MoveFileExW
        move.argtypes = (wintypes.LPCWSTR,wintypes.LPCWSTR,wintypes.DWORD)
        move.restype = wintypes.BOOL
        write_through = 0x8  # MOVEFILE_WRITE_THROUGH
        replace_existing = 0x1 if replace else 0
        if not move(str(source),str(target),write_through | replace_existing):
            raise ctypes.WinError(ctypes.get_last_error())
    elif replace:
        source.replace(target)
    else:
        source.rename(target)


def write_json(path, value, *, durable=False):
    import uuid
    path=Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with tmp.open('w', encoding='utf8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
        if durable:
            durable_move(tmp,path,replace=True)
        else:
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
    if config.get('upscale'):
        config['upscale_model'] = model_name(config)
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
    deinterlace=bool(job.get('replace',False)) or bool(cfg.get('deinterlace',True) and not is_processed(stem, job))
    upscale=bool(cfg.get('upscale',False) and not is_upscaled(stem, job))
    result=dict(source=str(Path(cfg['source']).resolve()), output=str(Path(cfg['output']).resolve()),
        relative=str(Path(job.get('relative', Path(job['path']).name))),
        archive=bool(cfg.get('archive',False)), deinterlace=deinterlace,
        replace=bool(job.get('replace',False)), upscale=upscale, ocr=bool(cfg.get('ocr',False)))
    # Legacy receipts without a model always describe OpenProteus.
    if upscale and (model := model_name(cfg)) != 'OpenProteus':
        result['upscale_model'] = model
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


def startup_profile_key(cfg):
    from vhs_studio.ocr.ocr_options import normalize

    profile = {key: os.path.normcase(os.path.normpath(cfg[key])) for key in ('source', 'output')}
    profile.update(archive=bool(cfg.get('archive')), recursive=cfg.get('recursive', True),
                   deinterlace=cfg.get('deinterlace', True), replace=bool(cfg.get('replace')),
                   upscale=bool(cfg.get('upscale')), ocr=bool(cfg.get('ocr')))
    if profile['upscale'] and (model := model_name(cfg)) != 'OpenProteus':
        profile['upscale_model'] = model
    if profile['deinterlace']:
        profile['method'] = cfg.get('method', 'QTGMC')
    if profile['deinterlace'] or profile['replace'] or profile['upscale']:
        profile['output_profile'] = cfg.get('output_profile', 'restoration')
    if profile['ocr']:
        profile.update(ocr_rate=float(cfg.get('ocr_rate', 1)), ocr_profile=normalize(cfg.get('ocr_profile')))
    return hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()


def _completion_database():
    root=state_dir();root.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(root/'completed-jobs.sqlite3',timeout=10)
    try:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS completed_jobs(
                key TEXT PRIMARY KEY, outputs TEXT NOT NULL, finished REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS publication_receipts(
                key TEXT PRIMARY KEY, publication_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS startup_pending(
                profile TEXT NOT NULL, path TEXT NOT NULL, last_failure REAL NOT NULL DEFAULT 0,
                PRIMARY KEY(profile, path));
            CREATE TABLE IF NOT EXISTS startup_outputs(
                profile TEXT NOT NULL, path TEXT NOT NULL, size INTEGER, mtime_ns INTEGER,
                PRIMARY KEY(profile, path));
            CREATE TABLE IF NOT EXISTS startup_history(
                profile TEXT PRIMARY KEY, version INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS startup_output_moves(
                source TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, target TEXT NOT NULL,
                PRIMARY KEY(source, size, mtime_ns));
        """)
        for table, field, kind in (
            ('startup_pending', 'last_failure', 'REAL NOT NULL DEFAULT 0'),
            ('startup_outputs', 'size', 'INTEGER'),
            ('startup_outputs', 'mtime_ns', 'INTEGER'),
            ('startup_history', 'version', 'INTEGER NOT NULL DEFAULT 1'),
        ):
            if field not in {row[1] for row in db.execute(f'PRAGMA table_info({table})')}:
                db.execute(f'ALTER TABLE {table} ADD COLUMN {field} {kind}')
        db.commit()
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


def has_receipt(key, *, verify=False, publication_id=None, required_outputs=()):
    outputs = _stored_outputs(key, publication_id=publication_id)
    if not verify:
        return outputs is not None
    return _current_outputs(outputs) and {str(path) for path in required_outputs}.issubset({row[0] for row in outputs})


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


def record_success(cfg, job, outputs, *, key=None, source_identities=None, publication_id=None,
                   before_record=None, write_guard=nullcontext):
    """Validate original identities at their planned post-publication locations."""
    from vhs_studio.media.preflight import planned_transfers
    transfers=planned_transfers(cfg,job)
    guarded_outputs=[]
    moves=[]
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
            if relocated:
                guarded_outputs.append(checked)
                moves.append((source, *source_identities[source], str(Path(checked).resolve())))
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
    profile=startup_profile_key(cfg)
    with write_guard(), closing(_completion_database()) as db, db:
        if before_record is not None:
            before_record()
        # A replacement has a new identity at its old pathname; retain both lookups.
        for receipt_key in {key,current} - {None}:
            db.execute('INSERT OR REPLACE INTO completed_jobs(key,outputs,finished) VALUES(?,?,?)',
                       (receipt_key,json.dumps(identities),time.time()))
            if publication_id:
                db.execute('INSERT OR REPLACE INTO publication_receipts VALUES(?,?)',(receipt_key,publication_id))
            else:
                db.execute('DELETE FROM publication_receipts WHERE key=?',(receipt_key,))
        for source,size,mtime,target in set(moves):
            db.execute('INSERT OR REPLACE INTO startup_output_moves VALUES(?,?,?,?)',(source,size,mtime,target))
            db.execute('''
                INSERT INTO startup_outputs(profile,path,size,mtime_ns)
                SELECT profile,?, ?, ? FROM startup_outputs
                WHERE path=? AND (size IS NULL OR (size=? AND mtime_ns=?))
                ON CONFLICT(profile,path) DO UPDATE SET size=excluded.size,mtime_ns=excluded.mtime_ns
            ''', (target,size,mtime,source,size,mtime))
            db.execute('DELETE FROM startup_outputs WHERE path=? AND (size IS NULL OR (size=? AND mtime_ns=?))',
                       (source,size,mtime))
        db.executemany('''
            INSERT INTO startup_outputs(profile,path,size,mtime_ns) VALUES(?,?,?,?)
            ON CONFLICT(profile,path) DO UPDATE SET size=excluded.size,mtime_ns=excluded.mtime_ns
        ''', ((profile,*identity) for identity in identities if identity[0] in expected))
        db.execute('DELETE FROM startup_pending WHERE profile=? AND path=?',(profile,job['path']))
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
    current = _processing_identity(cfg,job)
    candidates = [completion_key(cfg,job)]
    if 'upscale_model' not in current:  # Pre-selection hashes can only cover OpenProteus or no upscale.
        candidates.append(_legacy_key({k:v for k,v in cfg.items() if k != 'upscale_model'},job))
    for candidate in candidates:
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
            historical = {'upscale_model':'OpenProteus', **saved}
            matches=[(index,old_job) for index,old_job in enumerate(saved.get('jobs',[]))
                if all(str(Path(old_job[key]).resolve())==str(Path(job[key]).resolve()) for key in ('input','path'))
                and _processing_identity(historical,old_job)==current]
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


def _stored_outputs(key, *, publication_id=None):
    database=state_dir()/'completed-jobs.sqlite3'
    if database.is_file():
        with closing(sqlite3.connect(database,timeout=10)) as db:
            if publication_id is None:
                row=db.execute('SELECT outputs FROM completed_jobs WHERE key=?',(key,)).fetchone()
            elif db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_receipts'").fetchone():
                row=db.execute('''SELECT outputs FROM completed_jobs JOIN publication_receipts USING(key)
                                  WHERE key=? AND publication_id=?''',(key,publication_id)).fetchone()
            else:
                row=None
        if row:
            try:
                return _without_legacy_sidecars(json.loads(row[0]))
            except ValueError:
                return []
    return None


def is_complete(cfg, job, *, write_guard=nullcontext):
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
            record_success(cfg,job,[identity[0] for identity in identities],key=key,write_guard=write_guard)
            return True
        except (OSError,ValueError):
            return False
    return False

def log_startup(**fields):
    write_json(state_dir()/'autostart-status.json', dict(updated=time.strftime('%Y-%m-%d %H:%M:%S'), **fields))


def run_startup(*, show_tray=False):
    """Run one streaming batch per login using the existing worker and tray."""
    import msvcrt
    import uuid

    root=state_dir()
    root.mkdir(parents=True, exist_ok=True)

    cfg={}
    job_id=previous=None
    with (root/'autostart.lock').open('a+b') as lock, ExitStack() as ui:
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
            from vhs_studio.mcp_server import scan_config
            from vhs_studio.jobs import local_jobs
            from vhs_studio.media.engine import worker

            previous = read_json(root/'autostart-status.json').get('job_id')
            interrupted = None
            previous_config = None
            if previous:
                try:
                    interrupted = local_jobs.status(previous)
                    previous_config = read_json(local_jobs.location(previous)/'config.json')
                except (OSError,ValueError,KeyError):
                    pass
            if (show_tray and interrupted and local_jobs.can_resume(interrupted) and previous_config
                    and all(os.path.normcase(cfg[key])==os.path.normcase(previous_config.get(key,''))
                            for key in ('source','output'))):
                network_paths = [Path(cfg[key]) for key in ('source','output') if Path(cfg[key]).drive.startswith('\\\\')]
                while any(not path.is_dir() for path in network_paths):
                    if read_json(root/'autostart.json') != profile:
                        return
                    log_startup(state='waiting_for_network', job_id=previous)
                    time.sleep(10)
                if network_paths and read_json(root/'autostart.json') != profile:
                    return

            options={key:value for key,value in cfg.items()
                     if key not in ('source','output','gentle','origin','startup','jobs','scan_only') and not key.startswith('_')}
            if options.get('upscale'):
                options.setdefault('upscale_model', 'OpenProteus')  # Saved before model selection.
            options.setdefault('limit', 2)
            cfg=scan_config(cfg['source'], cfg['output'], options)
            cfg.update(startup=True, startup_queue=True, scan_only=False, jobs=[])
            if (interrupted and local_jobs.can_resume(interrupted) and previous_config
                    and startup_profile_key(previous_config)==startup_profile_key(cfg)):
                cfg['_resume_first'] = ((interrupted.get('current') or {}).get('recording') or {}).get('path')
            job_id=uuid.uuid4().hex
            folder=root/'jobs'/job_id
            config=folder/'config.json'
            write_json(config, cfg)
            log_startup(state='scanning', job_id=job_id)
            worker(config, folder/'events.jsonl')
            status=local_jobs.status(job_id)
            completion=status['completion']
            state=completion['event']
            if state == 'done':
                if completion['failed'] or (not completion.get('scan_interrupted') and (
                    completion['missing_outputs'] or completion['changed_outputs'] or completion['scan_errors']
                    or not completion['scan_complete']
                )):
                    state='needs_attention'
                else:
                    state='finished' if completion['total'] else 'nothing_pending'
            log_startup(state=state, job_id=job_id, completion=completion, results=status['results'])
        except Exception as error:
            log_startup(state='error', job_id=job_id or previous, error=str(error))
            if cfg.get('notifications', True):
                from vhs_studio.runtime.notifications import send
                send(translate(cfg.get('language', 'en'), 'preferences.vhs_studio_auto_start_failed'), str(error))
