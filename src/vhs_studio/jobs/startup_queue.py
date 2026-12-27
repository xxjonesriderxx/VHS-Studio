"""One read-only search feeding the existing, single login processor."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
from queue import Empty, Queue
import stat
import subprocess
from threading import Event, Lock, Thread

from vhs_studio.data import preferences


def index_previous_outputs(db, cfg, profile, check, write_guard):
    """Import historical renditions and verified archival moves from completion receipts."""
    from vhs_studio.media.preflight import planned_transfers

    if db.execute('SELECT 1 FROM startup_history WHERE profile=? AND version=2', (profile,)).fetchone():
        return []
    expected = {}
    moves = {}
    transient_errors = []

    for file in (preferences.state_dir()/'jobs').glob('*/config.json'):
        check()
        try:
            saved = json.loads(file.read_text('utf8'))
        except (FileNotFoundError,ValueError):
            continue
        except OSError as error:
            transient_errors.append(str(error))
            continue
        if not isinstance(saved,dict) or saved.get('scan_only'):
            continue
        saved.setdefault('upscale_model', 'OpenProteus')  # History before model selection.
        jobs,snapshots=saved.get('jobs'),saved.get('_source_identities')
        if not isinstance(jobs,list) or not isinstance(snapshots,dict) or not snapshots:
            continue
        try:
            same_profile = preferences.startup_profile_key(saved) == profile
            same_archive = cfg['archive'] and saved.get('archive') and Path(saved['source']) == Path(cfg['source'])
        except (ValueError,TypeError,KeyError):
            continue
        if not same_profile and not same_archive:
            continue
        for job in jobs:
            check()
            try:
                key = preferences.completion_key(saved,job,source_identities=snapshots)
                receipt = db.execute('SELECT outputs,finished FROM completed_jobs WHERE key=?', (key,)).fetchone()
                if not receipt:
                    continue
                identities = {item[0]:tuple(item[1:]) for item in json.loads(receipt[0])
                              if isinstance(item,list) and len(item)==3 and isinstance(item[0],str)
                              and all(type(value) is int for value in item[1:])}
                for transfer in planned_transfers(saved, job):
                    target = str(Path(transfer['target']).resolve())
                    if same_profile and transfer['kind']=='render' and target in identities:
                        if target not in expected or receipt[1] > expected[target][0]:
                            expected[target] = (receipt[1], identities[target])
                    old = transfer['source'] if transfer['kind']=='move' else transfer['target']
                    new = transfer['target'] if transfer['kind']=='move' else transfer['backup']
                    if same_archive and old and new:
                        old,new = str(Path(old).resolve()),str(Path(new).resolve())
                        snapshot = snapshots.get(old)
                        if snapshot and new in identities and tuple(snapshot)==identities[new]:
                            moves[(old,*snapshot)] = new
            except InterruptedError:
                raise
            except OSError as error:
                transient_errors.append(str(error))
            except (ValueError,TypeError,KeyError):
                continue  # Some older jobs have no complete input identity snapshot.

    with write_guard(), db:
        db.executemany('INSERT OR IGNORE INTO startup_output_moves VALUES(?,?,?,?)',
                       ((*identity,target) for identity,target in moves.items()))
        for old,(_,identity) in expected.items():
            path = old
            visited = {path}
            while move := db.execute('SELECT target FROM startup_output_moves WHERE source=? AND size=? AND mtime_ns=?',
                                     (path,*identity)).fetchone():
                if move[0] in visited:
                    break
                path = move[0]
                visited.add(path)
            if path != old:
                db.execute('DELETE FROM startup_outputs WHERE profile=? AND path=? AND size IS NULL',(profile,old))
            db.execute("""
                INSERT INTO startup_outputs(profile,path,size,mtime_ns) VALUES(?,?,?,?)
                ON CONFLICT(profile,path) DO UPDATE SET size=excluded.size,mtime_ns=excluded.mtime_ns
                WHERE startup_outputs.size IS NULL
            """, (profile,path,*identity))
        if not transient_errors:
            db.execute('INSERT OR REPLACE INTO startup_history(profile,version) VALUES(?,2)', (profile,))
    return transient_errors


class StartupQueue:
    def __init__(self, cfg, stopped, on_poll, *, on_found=None):
        self.cfg = cfg
        self.profile = preferences.startup_profile_key(cfg)
        self.stopped = stopped
        self.on_poll = on_poll
        self.on_found = on_found
        self.queue = Queue()
        self.stop = Event()
        self.discovery_done = Event()
        self.render_done = Event()
        self.writes = Lock()
        self.probe_process = None
        self.thread = Thread(target=self._search, name='VHS Studio file check', daemon=True)
        self.errors = []
        self.missing = []
        self.changed = []
        self.complete = False

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        # A network read may still be blocked. Fence off local transactions and stop any owned FFprobe.
        with self.writes:
            if self.probe_process is not None and self.probe_process.poll() is None:
                self.probe_process.kill()

    def __iter__(self):
        while not self.stopped():
            self.on_poll()
            try:
                yield self.queue.get(timeout=.25)
            except Empty:
                if self.discovery_done.is_set() and self.queue.empty():
                    return

    def finish(self):
        """Keep scanning after the render limit and check outputs after the last publication."""
        self.render_done.set()
        while not self.stopped() and self.thread.is_alive():
            self.on_poll()
            self.thread.join(.25)

    def _check(self):
        if self.stop.is_set() or self.stopped():
            raise InterruptedError

    @contextmanager
    def _write(self):
        with self.writes:
            self._check()
            yield

    def _launch_probe(self, *args, **kwargs):
        with self._write():
            self.probe_process = subprocess.Popen(*args,**kwargs)
            return self.probe_process

    def _search(self):
        try:
            with self._write():
                db = preferences._completion_database()
            with closing(db):
                self._discover(db)
                self.discovery_done.set()
                if self.complete:
                    while not self.render_done.wait(.2):
                        self._check()
                    self._check()
                    self.errors.extend(index_previous_outputs(db,self.cfg,self.profile,self._check,self._write))
                    self._audit_outputs(db)
        except InterruptedError:
            pass
        except Exception as error:
            self.errors.append(str(error))
            self.complete = False
        finally:
            self.discovery_done.set()

    def _discover(self, db):
        from vhs_studio.media import engine

        source = Path(self.cfg['source'])
        if source.resolve(strict=True) != source or not stat.S_ISDIR(source.stat().st_mode):
            raise NotADirectoryError(str(source))
        pending = [row[0] for row in db.execute(
            'SELECT path FROM startup_pending WHERE profile=? ORDER BY last_failure, rowid', (self.profile,))]
        checked = set()

        def inspect(path):
            self._check()
            disk_path = os.path.normcase(str(path))
            if disk_path in checked:
                return
            try:
                engine.check_startup_path(self.cfg,path)
            except FileNotFoundError:
                return
            except ValueError as error:
                self.errors.append(str(error))
                return
            checked.add(disk_path)
            identities = {}

            def checked_probe(video):
                self._check()
                if video != path:
                    engine.check_startup_path(self.cfg,video,original=True)
                before = preferences.file_identity(video)
                info = engine.probe(video,check=self._check,launch=self._launch_probe)
                self._check()
                if preferences.file_identity(video) != before:
                    raise ValueError(f'File changed during the check: {video}')
                identities[before[0]] = before[1:]
                return info

            try:
                job = engine.inspect_recording(self.cfg,source,path,checked_probe)
                open_job = job and not preferences.is_complete(self.cfg,job,write_guard=self._write)
            except InterruptedError:
                raise
            except Exception as error:
                self.errors.append(f'{path.name}: {error}')
                return
            if open_job:
                with self._write():
                    with db:
                        db.execute('INSERT OR IGNORE INTO startup_pending(profile,path) VALUES(?,?)',(self.profile,str(path)))
                    if self.on_found is not None:
                        self.on_found(job)
                    self.queue.put((job,identities))
            else:
                with self._write(), db:
                    db.execute('DELETE FROM startup_pending WHERE profile=? AND path=?',(self.profile,str(path)))

        resume_first = self.cfg.get('_resume_first')
        prioritized = ([resume_first] if resume_first else []) + pending
        for saved in prioritized:
            try:
                inspect(Path(saved))
            except InterruptedError:
                raise
            except OSError as error:
                self.errors.append(str(error))
        walk_errors = []
        for path in engine.recording_paths(self.cfg,check=self._check,onerror=walk_errors.append):
            try:
                inspect(path)
            except InterruptedError:
                raise
            except OSError as error:
                walk_errors.append(error)
        self.errors.extend(map(str,walk_errors))
        self._check()
        source.stat()
        if not walk_errors:
            with self._write(), db:
                db.executemany('DELETE FROM startup_pending WHERE profile=? AND path=?',
                               ((self.profile,path) for path in pending if os.path.normcase(path) not in checked))
            self.complete = True

    def _audit_outputs(self, db):
        source,output = Path(self.cfg['source']),Path(self.cfg['output'])
        missing,changed = [],[]
        for path,size,mtime in db.execute('SELECT path,size,mtime_ns FROM startup_outputs WHERE profile=? ORDER BY path',
                                          (self.profile,)):
            self._check()
            try:
                info = Path(path).stat()
            except FileNotFoundError:
                # A disconnected share can report a path as missing.
                source.stat()
                output.stat()
                missing.append(path)
                continue
            if not stat.S_ISREG(info.st_mode):
                missing.append(path)
            elif size is not None and (info.st_size,info.st_mtime_ns) != (size,mtime):
                changed.append(path)
        self.missing,self.changed = missing,changed
