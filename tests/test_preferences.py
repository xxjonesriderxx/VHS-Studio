"""Completion receipts use temporary byte fixtures, never real media or startup entries."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from vhs_studio.data import preferences
from vhs_studio.media.preflight import planned_transfers


class CompletionReceipts(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='vhs-completion-test-')
        self.addCleanup(self.temporary.cleanup)
        self.base=Path(self.temporary.name).resolve()
        self.state=self.base/'state'
        self.environment=patch.dict(os.environ,VHS_STUDIO_STATE_DIR=str(self.state))
        self.environment.start();self.addCleanup(self.environment.stop)
        self.source=self.base/'source';self.source.mkdir()
        self.output=self.base/'output';self.output.mkdir()
        self.cfg=dict(source=str(self.source),output=str(self.output),deinterlace=True,
            method='QTGMC',replace=False,upscale=False,ocr=False,ocr_rate=1,
            recursive=True,cpu_mode='gentle',gentle=True,limit=2,archive=False,
            notifications=False,language='de',output_profile='restoration')
        self.job=self.make_job('fixture')

    def test_model_affects_receipts_only_when_upscaling(self):
        for key in (lambda cfg: preferences.completion_key(cfg,self.job), preferences.startup_profile_key):
            cfg=dict(self.cfg,upscale=True)
            self.assertEqual(key(self.cfg), key(dict(self.cfg,upscale_model='OpenProteus')))
            self.assertEqual(key(cfg), key(dict(cfg,upscale_model='Real-ESRGAN')))
            self.assertNotEqual(key(cfg), key(dict(cfg,upscale_model='OpenProteus')))

    def test_german_windows_display_languages_and_english_fallback(self):
        for language_id,expected in ((0x0407,'de'),(0x0c07,'de'),(0x0807,'de'),
                                     (0x1407,'de'),(0x1007,'de'),(0x0409,'en'),(0x040c,'en'),(0,'en')):
            windows=SimpleNamespace(kernel32=SimpleNamespace(GetUserDefaultUILanguage=lambda:language_id))
            with patch.object(preferences.ctypes,'windll',windows,create=True):
                self.assertEqual(preferences.system_language(),expected)

    def make_job(self,name):
        path=self.source/(name+' - Original.mkv')
        path.write_bytes(b'not video; source identity fixture')
        return dict(path=str(path),input=str(path),relative=path.name,name=path.name,
                    seconds=1,replace=False,action='Deinterlacing')

    def outputs(self,cfg=None,job=None):
        cfg=cfg or self.cfg;job=job or self.job
        paths=[]
        for row in planned_transfers(cfg,job):
            if row['kind']=='render':
                path=Path(row['target']);path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'not video; verified output identity fixture')
                paths.append(path)
        return paths

    def ocr_evidence(self,cfg,target):
        from vhs_studio.data.archive_layout import data_folder
        from vhs_studio.ocr.ocr_options import profile_id
        database=data_folder(cfg['output'])/'VHS-Studio.sqlite3'
        database.parent.mkdir(parents=True,exist_ok=True)
        identity=preferences.file_identity(target)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS ocr_videos(id INTEGER PRIMARY KEY,path TEXT,size INTEGER,mtime_ns INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS ocr_profile_scans(video INTEGER,fps REAL,profile_id TEXT,done INTEGER,PRIMARY KEY(video,fps,profile_id))')
            db.execute('INSERT OR REPLACE INTO ocr_videos VALUES(1,?,?,?)',identity)
            db.execute('INSERT OR REPLACE INTO ocr_profile_scans VALUES(1,?,?,1)',(cfg.get('ocr_rate',1),profile_id(cfg.get('ocr_profile'))))
        return database

    def archived_fixture(self, name, *, replace=False, upscale=False):
        job=self.make_job(name)
        cfg=dict(self.cfg,archive=True,output=str(self.source),replace=replace,upscale=upscale)
        if replace:
            path=self.source/(name+' - Deinterlaced.mp4')
            path.write_bytes(b'old BWDIF rendition')
            job=dict(job,path=str(path),relative=path.name,name=path.name,replace=True)
        sources={str(Path(job[field]).resolve()):preferences.file_identity(job[field])[1:] for field in ('input','path')}
        key=preferences.completion_key(cfg,job,source_identities=sources)
        return cfg,job,sources,key,self.publish_fixture(cfg,job)

    def publish_fixture(self,cfg,job):
        outputs=[]
        for row in planned_transfers(cfg,job):
            target=Path(row['target']);target.parent.mkdir(parents=True,exist_ok=True)
            if row['kind']=='move':
                Path(row['source']).rename(target)
            else:
                if row.get('backup'):
                    backup=Path(row['backup']);backup.parent.mkdir(parents=True,exist_ok=True)
                    target.rename(backup)
                target.write_bytes(('verified '+target.name).encode())
            outputs.append(target)
        return outputs

    @staticmethod
    def old_key(cfg,job):
        payload=[cfg,preferences.file_identity(job['input']),preferences.file_identity(job['path'])]
        return hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()

    def legacy(self,cfg=None,with_history=False,limit=None):
        cfg=dict(cfg or self.cfg)
        if limit is not None:cfg['limit']=limit
        outputs=self.outputs({'upscale_model':'OpenProteus', **cfg})
        preferences.write_json(self.state/'autostart-completed.json',{
            self.old_key(cfg,self.job):dict(outputs=[preferences.file_identity(path) for path in outputs])})
        if with_history:
            folder=self.state/'jobs'/('a'*32);folder.mkdir(parents=True,exist_ok=True)
            saved=dict(cfg,limit=0,cpu_cores=None,ocr_profile=None,jobs=[self.job],scan_only=False,
                       startup=True,origin='autostart',_source_identities={
                           str(Path(self.job['input']).resolve()):preferences.file_identity(self.job['input'])[1:]})
            saved.pop('gentle',None)
            preferences.write_json(folder/'config.json',saved)
            (folder/'events.jsonl').write_text(json.dumps(dict(event='result',index=0,status='Fertig',detail=str(outputs[0])))+'\n',encoding='utf8')
            return outputs,folder
        return outputs,None

    def test_runtime_and_ui_preferences_do_not_change_completion(self):
        key=preferences.completion_key(self.cfg,self.job)
        self.assertTrue(key.startswith('v2:'))
        changed=dict(self.cfg,cpu_mode='background',cpu_cores=1,gentle=False,limit=0,
            language='en',notifications=True,recursive=False,policy='automatic',guidance_enabled=False)
        self.assertEqual(key,preferences.job_key(changed,self.job))
        for output in self.outputs():self.assertTrue(output.is_file())

    def test_irrelevant_rendering_controls_do_not_reschedule_ocr_only_source(self):
        path=self.source/'fixture - OpenProteus.mp4';path.write_bytes(b'processed source fixture')
        job=dict(self.job,path=str(path),input=str(path),relative=path.name)
        cfg=dict(self.cfg,ocr=True)
        self.assertEqual(preferences.completion_key(cfg,job),preferences.completion_key(
            dict(cfg,deinterlace=False,method='BWDIF',upscale=True,output_profile='compatible'),job))

    def test_processing_source_and_destination_changes_need_new_receipts(self):
        key=preferences.completion_key(self.cfg,self.job)
        for changes in ({'method':'BWDIF'},{'upscale':True},{'ocr':True},
                        {'output_profile':'compatible'},{'output_profile':'av1'},{'archive':True},
                        {'output':str(self.base/'elsewhere')}):
            self.assertNotEqual(key,preferences.completion_key(dict(self.cfg,**changes),self.job),changes)
        ocr=dict(self.cfg,ocr=True)
        self.assertNotEqual(preferences.completion_key(ocr,self.job),
                            preferences.completion_key(dict(ocr,ocr_rate=2),self.job))
        self.assertNotEqual(preferences.completion_key(ocr,self.job),preferences.completion_key(dict(ocr,
            ocr_profile=dict(version=2,mode='corners',corners=dict(w=.5,h=.5))),self.job))
        Path(self.job['input']).write_bytes(b'a different source')
        self.assertNotEqual(key,preferences.completion_key(self.cfg,self.job))

    def test_success_requires_all_renditions_and_current_identities(self):
        outputs=self.outputs()
        with self.assertRaisesRegex(ValueError,'verified outputs|missing'):
            preferences.record_success(self.cfg,self.job,outputs[:-1])
        preferences.record_success(self.cfg,self.job,outputs)
        self.assertTrue(preferences.is_complete(dict(self.cfg,cpu_mode='full'),self.job))
        outputs[-1].unlink()
        self.assertFalse(preferences.is_complete(self.cfg,self.job))
        outputs=self.outputs();preferences.record_success(self.cfg,self.job,outputs)
        outputs[0].write_bytes(b'changed output')
        self.assertFalse(preferences.is_complete(self.cfg,self.job))
        outputs=self.outputs();preferences.record_success(self.cfg,self.job,outputs)
        Path(self.job['input']).write_bytes(b'changed source')
        self.assertFalse(preferences.is_complete(self.cfg,self.job))

    def test_moving_old_sidecars_does_not_invalidate_verified_video_receipts(self):
        outputs=self.outputs()
        key=preferences.record_success(self.cfg,self.job,outputs)
        sidecar=outputs[0].with_name(outputs[0].name+'.vhs.json')
        sidecar.write_text('{"old":"provenance"}',encoding='utf8')
        old=[preferences.file_identity(path) for path in [*outputs,sidecar]]
        with closing(preferences._completion_database()) as db,db:
            db.execute('UPDATE completed_jobs SET outputs=? WHERE key=?',(json.dumps(old),key))
        moved=self.base/'administration'/'old-pass.json';moved.parent.mkdir()
        sidecar.rename(moved)
        self.assertTrue(preferences.is_complete(self.cfg,self.job))
        self.assertEqual(preferences._stored_outputs(key),[preferences.file_identity(path) for path in outputs])
        preferences.record_success(self.cfg,self.job,[*outputs,sidecar],key=key)
        self.assertTrue(preferences.is_complete(self.cfg,self.job))
        self.assertTrue(moved.is_file())
        outputs[0].write_bytes(b'changed video remains invalid')
        self.assertFalse(preferences.is_complete(self.cfg,self.job))

    def test_precomputed_key_refuses_changed_source_and_supports_archive_move(self):
        key=preferences.completion_key(self.cfg,self.job)
        outputs=self.outputs()
        Path(self.job['input']).write_bytes(b'changed since processing began')
        with self.assertRaisesRegex(ValueError,'Source changed'):
            preferences.record_success(self.cfg,self.job,outputs,key=key)
        archive=dict(self.cfg,archive=True,output=str(self.source))
        outputs=self.outputs(archive)
        key=preferences.completion_key(archive,self.job)
        sources={str(Path(self.job['input']).resolve()):preferences.file_identity(self.job['input'])[1:]}
        moved=next(Path(row['target']) for row in planned_transfers(archive,self.job) if row['kind']=='move')
        moved.parent.mkdir(parents=True,exist_ok=True)
        Path(self.job['input']).rename(moved)
        with self.assertRaises(FileNotFoundError):
            preferences.record_success(self.cfg,self.job,outputs,key=key)
        with self.assertRaises(FileNotFoundError):
            preferences.record_success(archive,self.job,outputs,key=key)
        preferences.record_success(archive,self.job,outputs,key=key,source_identities=sources)
        with closing(sqlite3.connect(self.state/'completed-jobs.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT key FROM completed_jobs').fetchone()[0],key)
        self.assertFalse(preferences.is_complete(archive,self.job))

    def test_archive_moves_and_qtgmc_replacements_validate_start_guards(self):
        for replace,upscale in ((False,False),(True,False),(True,True)):
            with self.subTest(replace=replace,upscale=upscale):
                cfg,job,sources,key,outputs=self.archived_fixture(f'case-{replace}-{upscale}',replace=replace,upscale=upscale)
                required=next(row['target'] for row in planned_transfers(cfg,job) if row['kind']=='render')
                with self.assertRaisesRegex(ValueError,'missing'):
                    preferences.record_success(cfg,job,[path for path in outputs if str(path)!=required],key=key,source_identities=sources)
                preferences.record_success(cfg,job,outputs,key=key,source_identities=sources)
                receipt=preferences._stored_outputs(key)
                self.assertTrue(preferences._current_outputs(receipt))
                if replace and not upscale:
                    self.assertNotEqual(preferences.completion_key(cfg,job),key)
                    self.assertTrue(preferences.is_complete(cfg,job))
                    Path(job['path']).write_bytes(b'changed completed render')
                    self.assertFalse(preferences.is_complete(cfg,job))

    def test_archive_receipts_refuse_changed_original_backup_and_recreated_source(self):
        for changed in ('original','backup','recreated'):
            with self.subTest(changed=changed):
                cfg,job,sources,key,outputs=self.archived_fixture(changed,replace=True,upscale=changed=='recreated')
                if changed=='original':
                    Path(job['input']).write_bytes(b'externally changed original')
                elif changed=='backup':
                    backup=next(Path(row['backup']) for row in planned_transfers(cfg,job) if row.get('backup'))
                    backup.write_bytes(b'externally changed old rendition')
                else:
                    Path(job['path']).write_bytes(b'another file at the moved pathname')
                with self.assertRaisesRegex(ValueError,'Source changed'):
                    preferences.record_success(cfg,job,outputs,key=key,source_identities=sources)
                self.assertIsNone(preferences._stored_outputs(key))

    def test_invalid_source_snapshots_and_keys_cannot_authorize_changed_sources(self):
        sources={str(Path(self.job['input']).resolve()):preferences.file_identity(self.job['input'])[1:]}
        key=preferences.completion_key(self.cfg,self.job)
        for snapshot in ([],{},dict.fromkeys(sources,[True,1]),dict.fromkeys(sources,[-1,1]),dict.fromkeys(sources,[1])):
            with self.assertRaisesRegex(ValueError,'snapshot'):
                preferences.completion_key(self.cfg,self.job,source_identities=snapshot)
        outputs=self.outputs()
        Path(self.job['input']).write_bytes(b'changed externally')
        with self.assertRaisesRegex(ValueError,'Source changed'):
            preferences.record_success(self.cfg,self.job,outputs,key=key,source_identities=sources)

    @unittest.skipUnless(os.name=='nt','Worker locking uses Windows.')
    def test_worker_passes_start_guards_and_skips_completed_replacement(self):
        from vhs_studio.media import engine
        old=self.source/'worker - Deinterlaced.mp4';old.write_bytes(b'old BWDIF rendition')
        job=dict(self.job,path=str(old),relative=old.name,name=old.name,replace=True)
        cfg=dict(self.cfg,archive=True,output=str(self.source),jobs=[job],scan_only=False)
        folder=self.base/'worker';folder.mkdir()
        config=folder/'config.json';events=folder/'events.jsonl'
        preferences.write_json(config,cfg)
        def process(cfg,job,logdir,db):
            outputs=self.publish_fixture(cfg,job)
            target=str(old)
            db.execute('INSERT INTO runs VALUES(?,?,?,?,?)',('fixture',job['path'],target,'now',
                json.dumps(dict(files=[dict(path=str(path)) for path in outputs]))))
            db.commit()
            return target
        policy=SimpleNamespace(refresh=lambda:None,status=dict(mode='full',warnings=[]))
        psutil=SimpleNamespace(Process=lambda *args:SimpleNamespace(create_time=lambda:1))
        with patch.dict('sys.modules',psutil=psutil),patch.object(engine.runtime,'prepare'),patch('vhs_studio.jobs.work_policy.WorkPolicy',return_value=policy), \
             patch.object(engine,'POLICY',None),patch.object(engine,'process_job',side_effect=process) as process_job:
            engine.worker(str(config),str(events))
            self.assertTrue(preferences.is_complete(cfg,job))
            engine.worker(str(config),str(events))
            self.assertEqual(process_job.call_count,1)
        records=[json.loads(line) for line in events.read_text('utf8').splitlines()]
        self.assertTrue(all(row['status']=='Fertig' for row in records if row['event']=='result'))
        self.assertTrue(all(row['failed']==0 for row in records if row['event']=='done'))

    def test_concurrent_workers_do_not_lose_other_successes(self):
        fixtures=[(self.make_job(str(index))) for index in range(12)]
        outputs=[self.outputs(job=job) for job in fixtures]
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(lambda pair:preferences.record_success(self.cfg,*pair),zip(fixtures,outputs)))
        self.assertTrue(all(preferences.is_complete(self.cfg,job) for job in fixtures))
        with closing(sqlite3.connect(self.state/'completed-jobs.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM completed_jobs').fetchone()[0],12)

    def test_ocr_receipt_requires_current_data_but_not_an_unchanging_database(self):
        cfg=dict(self.cfg,deinterlace=False,ocr=True)
        outputs=[self.job['input']]
        with self.assertRaisesRegex(ValueError,'OCR scan'):
            preferences.record_success(cfg,self.job,outputs)
        database=self.ocr_evidence(cfg,self.job['input'])
        preferences.record_success(cfg,self.job,outputs)
        self.assertTrue(preferences.is_complete(cfg,self.job))
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("INSERT INTO ocr_videos VALUES(2,'another fixture',12,34)")
        self.assertTrue(preferences.is_complete(cfg,self.job))
        with closing(sqlite3.connect(database)) as db, db:
            db.execute('DELETE FROM ocr_profile_scans')
        self.assertFalse(preferences.is_complete(cfg,self.job))
        self.ocr_evidence(cfg,self.job['input'])
        self.assertTrue(preferences.is_complete(cfg,self.job))
        database.unlink()
        self.assertFalse(preferences.is_complete(cfg,self.job))

    def test_ocr_evidence_matches_exact_profile_rate_and_final_render(self):
        cfg=dict(self.cfg,ocr=True,upscale=True)
        outputs=self.outputs(cfg)
        self.ocr_evidence(cfg,outputs[0])
        with self.assertRaisesRegex(ValueError,'OCR scan'):
            preferences.record_success(cfg,self.job,outputs)
        self.ocr_evidence(cfg,outputs[-1])
        preferences.record_success(cfg,self.job,outputs)
        self.assertTrue(preferences.is_complete(cfg,self.job))
        for changes in ({'ocr_rate':2},{'ocr_profile':dict(version=2,mode='corners',corners=dict(w=.5,h=.5))}):
            with self.assertRaisesRegex(ValueError,'OCR scan'):
                preferences.record_success(dict(cfg,**changes),self.job,outputs)

    def test_matching_legacy_receipt_is_migrated_and_empty_receipt_is_not(self):
        self.legacy()
        self.assertTrue(preferences.is_complete(self.cfg,self.job))
        self.assertTrue(preferences.is_complete(dict(self.cfg,cpu_mode='full',limit=0),self.job))
        other=self.make_job('empty')
        preferences.write_json(self.state/'autostart-completed.json',{
            self.old_key(self.cfg,other):dict(outputs=[])})
        self.assertFalse(preferences.is_complete(self.cfg,other))

    def test_legacy_upscale_receipts_are_openproteus_only(self):
        old=dict(self.cfg,upscale=True)
        self.legacy(old,with_history=True)
        changed=dict(old,cpu_mode='full')
        self.assertFalse(preferences.is_complete(old,self.job))
        self.assertFalse(preferences.is_complete(dict(changed,upscale_model='Real-ESRGAN'),self.job))
        self.assertTrue(preferences.is_complete(dict(changed,upscale_model='OpenProteus'),self.job))
        self.assertFalse(preferences.is_complete(old,self.job))

    def test_history_verifies_legacy_policy_migration(self):
        old=dict(self.cfg,cpu_mode='background',gentle=False)
        self.legacy(old,with_history=True)
        changed=dict(old,cpu_mode='full',limit=0,language='en',notifications=True)
        self.assertTrue(preferences.is_complete(changed,self.job))

    def test_legacy_history_requires_source_success_and_output_evidence(self):
        changed=dict(self.cfg,cpu_mode='full',limit=0)
        outputs,folder=self.legacy(with_history=True)
        saved=preferences.read_json(folder/'config.json')
        saved.pop('_source_identities')
        preferences.write_json(folder/'config.json',saved)
        self.assertFalse(preferences.is_complete(changed,self.job))
        outputs,folder=self.legacy(with_history=True)
        (folder/'events.jsonl').write_text(json.dumps(dict(event='result',index=0,status='Fehler',detail=str(outputs[0]))),encoding='utf8')
        self.assertFalse(preferences.is_complete(changed,self.job))
        outputs,folder=self.legacy(with_history=True)
        outputs[0].write_bytes(b'overwritten after the recorded success')
        self.assertFalse(preferences.is_complete(changed,self.job))
        self.legacy(with_history=True)
        Path(self.job['input']).write_bytes(b'changed since the historical source snapshot')
        self.assertFalse(preferences.is_complete(changed,self.job))

    def test_legacy_processing_change_and_unrecoverable_profile_stay_open(self):
        self.legacy(with_history=True)
        self.assertFalse(preferences.is_complete(dict(self.cfg,cpu_mode='full',output_profile='compatible'),self.job))
        self.legacy(with_history=True,limit=3)
        self.assertFalse(preferences.is_complete(dict(self.cfg,cpu_mode='full',limit=9),self.job))

    def startup(self, cfg=None, probe=None, render=None, use_db=None):
        from vhs_studio.media import engine
        cfg=cfg or self.cfg
        preferences.write_json(self.state/'autostart.json',dict(enabled=True,config=cfg))

        def media(path, **options):
            tags={'comment':'Deinterlacing: QTGMC'} if Path(path).read_bytes().startswith(b'verified ') else {}
            return dict(seconds=1,interlaced=True,format=dict(tags=tags))

        def process(settings,job,logdir,db):
            self.assertTrue(job['_source_identities'])
            if use_db:
                use_db(db)
            if render:
                render(job)
            return str(self.publish_fixture(settings,job)[0])

        with patch.object(engine.runtime,'prepare'), patch.object(engine,'probe',side_effect=probe or media), \
             patch.object(engine,'process_job',side_effect=process):
            preferences.run_startup()
        return preferences.read_json(self.state/'autostart-status.json')

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_manual_resume_of_autostart_prioritizes_interrupted_recording(self):
        from vhs_studio.jobs import local_jobs
        from vhs_studio.media import engine

        competing = self.make_job('aaaa-prior')
        cfg = dict(self.cfg,startup_queue=True,startup=True,limit=1,jobs=[])
        run = local_jobs.root()/('a'*32)
        preferences.write_json(run/'config.json',cfg)
        local_jobs.register(run/'config.json',run/'events.jsonl')
        (run/'events.jsonl').write_text(
            json.dumps(dict(event='job',index=0,recording=self.job))+'\n{"event":"suspended"}\n',encoding='utf8')
        profile = preferences.startup_profile_key(cfg)
        with closing(preferences._completion_database()) as db, db:
            db.executemany('INSERT INTO startup_pending(profile,path,last_failure) VALUES(?,?,?)',
                           [(profile,competing['path'],0),(profile,self.job['path'],1)])
        with patch.object(local_jobs,'process_running',return_value=False):
            resumed = local_jobs.resume_config(run.name)
        next_run = local_jobs.root()/('b'*32)
        preferences.write_json(next_run/'config.json',resumed)
        processed = []
        def render(settings,job,logdir,db):
            processed.append(job['path'])
            return str(self.publish_fixture(settings,job)[0])
        with patch.object(engine.runtime,'prepare'), patch.object(engine,'probe',return_value=dict(seconds=1,interlaced=True)), \
                patch.object(engine,'process_job',side_effect=render):
            engine.worker(next_run/'config.json',next_run/'events.jsonl')
        self.assertEqual(processed,[self.job['path']])

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_startup_processes_a_video_while_the_next_one_is_still_being_checked(self):
        from vhs_studio.jobs import job_observer, local_jobs
        from vhs_studio.media import engine

        second=self.make_job('next')
        checking_second, rendering_first=Event(),Event()
        second_queued=Event()
        emit=engine.emit

        def observe(event, **fields):
            emit(event,**fields)
            if event=='queued' and fields['recording']['path']==second['path']:
                second_queued.set()

        def probe(path, **options):
            if str(path)==second['path']:
                checking_second.set()
                if not rendering_first.wait(8):
                    raise AssertionError('The first video did not start while the second was being checked')
            return dict(seconds=1,interlaced=True)

        def render(job):
            if job['path']==self.job['path']:
                if not checking_second.wait(8):
                    raise AssertionError('The search did not continue while rendering')
                rendering_first.set()
                self.assertTrue(second_queued.wait(8), 'The waiting video was not reported during rendering')
                job_id=preferences.read_json(self.state/'autostart-status.json')['job_id']
                rows=job_observer.view(local_jobs.status(job_id))['rows']
                self.assertEqual([(row[0],row[3]) for row in rows],
                                 [(self.job['name'],'Läuft'),(second['name'],'Bereit')])
            else:
                self.assertTrue(preferences.is_complete(self.cfg,self.job))

        paths=[Path(item['path']) for item in (self.job,second)]
        with patch.object(engine,'recording_paths',return_value=iter(paths)),patch.object(engine,'emit',side_effect=observe):
            status=self.startup(probe=probe,render=render)
        self.assertEqual(status['state'],'finished',status)
        self.assertEqual(status['completion']['total'],2)
        self.assertEqual(status['completion']['failed'],0,status)
        self.assertTrue(preferences.is_complete(self.cfg,second))
        done=local_jobs.status(status['job_id'])
        self.assertFalse(done.get('queued'))
        self.assertEqual([row[3] for row in job_observer.view(done)['rows']],['Fertig','Fertig'])

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_startup_persists_backlog_and_verifies_it_first_on_the_next_login(self):
        from vhs_studio.jobs import job_observer, local_jobs

        late=self.make_job('late')
        config=dict(self.cfg,limit=1)
        first=self.startup(config)
        self.assertEqual(first['completion']['total'],1)
        self.assertEqual([row[3] for row in job_observer.view(local_jobs.status(first['job_id']))['rows']],
                         ['Fertig','Bereit'])
        pending,=[job for job in (self.job,late) if not preferences.is_complete(config,job)]
        early=self.make_job('aaaa-new')
        checked, rendered=[],[]

        def probe(path, **options):
            checked.append(str(path))
            return dict(seconds=1,interlaced=True)

        status=self.startup(config,probe=probe,render=lambda job:rendered.append(job['path']))
        self.assertEqual(status['state'],'finished',status)
        self.assertEqual(checked[0],pending['path'])
        self.assertIn(early['path'],checked)
        self.assertEqual(rendered,[pending['path']])
        self.assertFalse(preferences.is_complete(config,early))

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_startup_detects_deleted_archived_replacement_and_keeps_its_backup(self):
        cfg,job,sources,key,outputs=self.archived_fixture('archive',replace=True)
        cfg['deinterlace']=False
        key=preferences.completion_key(cfg,job,source_identities=sources)
        preferences.record_success(cfg,job,outputs,key=key,source_identities=sources)
        # Simulate a receipt and job record from before the startup output index existed.
        with closing(preferences._completion_database()) as db, db:
            db.execute('DELETE FROM startup_outputs')
            db.execute('INSERT INTO startup_history(profile) VALUES(?)',(preferences.startup_profile_key(cfg),))
        missing=dict(job,path=str(self.source/'unavailable - Deinterlaced.mp4'))
        preferences.write_json(self.state/'jobs'/'000-malformed'/'config.json',
                               dict(cfg,jobs=None,_source_identities=sources))
        preferences.write_json(self.state/'jobs'/'legacy'/'config.json',
                               dict(cfg,jobs=[missing,job],_source_identities=sources))
        Path(job['path']).unlink()
        status=self.startup(cfg,render=lambda job:self.fail('A missing archived replacement must not render blindly'))
        self.assertEqual(status['state'],'needs_attention',status)
        self.assertEqual(status['completion']['missing_outputs'],[job['path']])
        backup=next(Path(row['backup']) for row in planned_transfers(cfg,job) if row.get('backup'))
        self.assertEqual(backup.read_bytes(),b'old BWDIF rendition')
        self.assertTrue(Path(job['input']).exists())

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_startup_qtgmc_job_uses_the_matching_archive_original(self):
        from vhs_studio.data import archive_layout

        cfg=dict(self.cfg, archive=True, output=str(self.source), replace=True, deinterlace=False)
        originals=archive_layout.folder(self.source,'originals')
        originals.mkdir()
        original=originals/Path(self.job['path']).name
        Path(self.job['path']).rename(original)
        replacement=self.source/'fixture - Deinterlaced.mp4'
        replacement.write_bytes(b'old BWDIF rendition')
        jobs=[]
        status=self.startup(cfg,render=jobs.append)
        self.assertEqual(status['state'],'finished',status)
        self.assertEqual(status['completion']['failed'],0,status)
        self.assertEqual(len(jobs),1)
        self.assertTrue(jobs[0]['replace'])
        self.assertEqual(Path(jobs[0]['input']),original)
        self.assertEqual(self.startup(cfg)['state'],'nothing_pending')

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_startup_reports_incomplete_walk_without_dropping_saved_work(self):
        from vhs_studio.media import engine

        with closing(preferences._completion_database()) as db, db:
            db.execute('INSERT INTO startup_pending(profile,path) VALUES(?,?)',
                       (preferences.startup_profile_key(self.cfg),self.job['path']))
        # Simulate a partial NAS walk. The file is missing from this view only.
        Path(self.job['path']).unlink()

        def partial_walk(cfg, *, check, onerror):
            onerror(PermissionError('NAS subfolder unavailable'))
            return iter(())

        with patch.object(engine,'recording_paths',side_effect=partial_walk):
            status=self.startup()
        self.assertEqual(status['state'],'needs_attention',status)
        self.assertFalse(status['completion']['scan_complete'])
        with closing(preferences._completion_database()) as db:
            self.assertEqual(db.execute('SELECT path FROM startup_pending').fetchone()[0],self.job['path'])

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_startup_keeps_completed_video_when_the_next_recording_fails(self):
        jobs={job['path']:job for job in (self.job,self.make_job('second'))}
        attempts=[]

        def render(job):
            attempts.append(job['path'])
            if len(attempts)==2:
                self.assertTrue(preferences.is_complete(self.cfg,jobs[attempts[0]]))
                raise RuntimeError('Test render failed')

        status=self.startup(render=render)
        self.assertEqual(status['completion']['failed'],1,status)
        self.assertTrue(preferences.is_complete(self.cfg,jobs[attempts[0]]))
        self.assertFalse(preferences.is_complete(self.cfg,jobs[attempts[1]]))
        resumed=[]
        self.startup(render=lambda job:resumed.append(job['path']))
        self.assertEqual(resumed,attempts[1:])

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_limit_releases_writer_while_search_continues(self):
        self.check_writer_is_idle(limit=1)

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_writer_and_database_are_idle_while_waiting_for_more_work(self):
        self.check_writer_is_idle(limit=2)

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_pause_after_limit_is_not_a_scan_error(self):
        self.check_writer_is_idle(limit=1,signal='pause')

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_suspend_after_limit_is_not_a_resumable_run(self):
        self.check_writer_is_idle(limit=1,signal='suspend')

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_autostart_keeps_candidate_when_another_writer_acquires_the_lock(self):
        self.check_writer_is_idle(limit=2,competing=True)

    def check_writer_is_idle(self, limit, signal=None, competing=False):
        import msvcrt
        from vhs_studio.data import archive_layout
        from vhs_studio.jobs import local_jobs
        from vhs_studio.media import engine

        second=self.make_job('next')
        blocked,release,rendered=Event(),Event(),Event()
        outcome=[]

        def probe(path, **options):
            if path==Path(second['path']):
                blocked.set()
                if not release.wait(8):
                    raise AssertionError('The background check was not released')
            return dict(seconds=1,interlaced=True)

        emit=engine.emit
        def observe(event, **fields):
            emit(event,**fields)
            if event=='result':
                rendered.set()

        def start():
            def use_db(db):
                db.execute('CREATE TABLE IF NOT EXISTS test_writes(id INTEGER)')
                db.execute('INSERT INTO test_writes VALUES(1)')
            outcome.append(self.startup(dict(self.cfg,limit=limit),probe=probe,use_db=use_db))

        paths=[Path(item['path']) for item in (self.job,second)]
        thread=Thread(target=start)
        with patch.object(engine,'recording_paths',return_value=iter(paths)),patch.object(engine,'emit',side_effect=observe):
            thread.start()
            try:
                self.assertTrue(blocked.wait(5) and rendered.wait(5))
                lock=archive_layout.data_folder(self.output)/'.lauf.lock'
                import time
                deadline=time.monotonic()+2
                with lock.open('r+b') as handle:
                    while True:
                        try:
                            msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
                        except OSError:
                            if time.monotonic() >= deadline:
                                self.fail('Writer lock is still held by the background scan')
                            time.sleep(.02)
                        else:
                            with closing(sqlite3.connect(lock.parent/'VHS-Studio.sqlite3',timeout=.25)) as db:
                                db.execute('BEGIN IMMEDIATE')
                            if competing:
                                release.set()
                                thread.join(5)
                                self.assertFalse(thread.is_alive(),'An occupied writer lock blocked background discovery')
                            msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
                            break
                if signal:
                    job_id=preferences.read_json(self.state/'autostart-status.json')['job_id']
                    local_jobs.signal(job_id,signal)
                    thread.join(3)
                    self.assertFalse(thread.is_alive(),'Pause waited for background discovery')
            finally:
                release.set()
                thread.join(10)
        self.assertEqual(outcome[0]['completion']['total'],1 if competing else limit)
        self.assertEqual(outcome[0]['state'],'needs_attention' if competing else 'finished',outcome)
        self.assertEqual(outcome[0]['completion']['scan_complete'],not signal)
        if signal:
            self.assertTrue(outcome[0]['completion']['scan_interrupted'])
        if competing:
            self.assertEqual(self.startup()['completion']['total'],1)
            self.assertTrue(preferences.is_complete(self.cfg,second))

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_pause_finishes_with_blocked_probe_and_discards_late_result(self):
        from vhs_studio.jobs import local_jobs
        from vhs_studio.jobs.startup_queue import StartupQueue

        blocked,release,exited=Event(),Event(),Event()
        outcome=[]

        def probe(path, **options):
            blocked.set()
            release.wait(10)
            return dict(seconds=1,interlaced=True)

        search=StartupQueue._search
        def mark_exit(queue):
            try:
                search(queue)
            finally:
                exited.set()

        thread=Thread(target=lambda:outcome.append(self.startup(probe=probe)))
        with patch.object(StartupQueue,'_search',mark_exit):
            thread.start()
            try:
                self.assertTrue(blocked.wait(5))
                local_jobs.signal(preferences.read_json(self.state/'autostart-status.json')['job_id'],'pause')
                thread.join(3)
                self.assertFalse(thread.is_alive(),'Pause waited for the blocked scanner')
                self.assertEqual(outcome[0]['state'],'paused')
            finally:
                release.set()
                thread.join(10)
                self.assertTrue(exited.wait(5))
        with closing(preferences._completion_database()) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM startup_pending').fetchone()[0],0)

    @unittest.skipUnless(os.name=='nt','Worker process flags use Windows.')
    def test_scanner_cancellation_terminates_its_probe_process(self):
        from vhs_studio.jobs.startup_queue import StartupQueue
        from vhs_studio.media import engine

        launched=Event()
        errors=[]
        launch=StartupQueue._launch_probe
        def capture(queue,*args,**kwargs):
            process=launch(queue,*args,**kwargs)
            launched.set()
            return process

        def search(queue):
            try:
                engine.command([sys.executable,'-c','import time; time.sleep(20)'],
                               check=queue._check,launch=queue._launch_probe,timeout=25)
            except InterruptedError:
                pass
            except Exception as error:
                if not queue.stop.is_set():
                    errors.append(error)

        with patch.object(StartupQueue,'_launch_probe',capture),patch.object(StartupQueue,'_search',search):
            with StartupQueue(self.cfg,lambda:False,lambda:None) as queue:
                self.assertTrue(launched.wait(5))
            self.assertNotEqual(queue.probe_process.wait(timeout=3),0)
            queue.thread.join(3)
            self.assertFalse(queue.thread.is_alive())
        self.assertEqual(errors,[])

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_saved_path_redirect_is_rejected_before_probe(self):
        path=Path(self.job['path'])
        outside=self.base/'outside.mkv'
        outside.write_bytes(b'outside the configured source')
        profile=preferences.startup_profile_key(self.cfg)
        with closing(preferences._completion_database()) as db, db:
            db.execute('INSERT INTO startup_pending(profile,path) VALUES(?,?)',(profile,str(path)))
        resolve=Path.resolve
        def redirected(candidate, *args, **kwargs):
            return outside if candidate==path else resolve(candidate,*args,**kwargs)

        probed=[]
        with patch.object(Path,'resolve',redirected):
            status=self.startup(probe=lambda path, **options:probed.append(path))
        self.assertEqual(probed,[])
        self.assertEqual(status['state'],'needs_attention')

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_archive_audit_reports_changed_output_at_same_path(self):
        cfg,job,sources,_,outputs=self.archived_fixture('changed',replace=True)
        cfg['deinterlace']=False
        preferences.record_success(cfg,job,outputs,source_identities=sources)
        Path(job['path']).write_bytes(b'verified but different video')
        status=self.startup(cfg)
        self.assertEqual(status['state'],'needs_attention',status)
        self.assertEqual(status['completion']['changed_outputs'],[job['path']])
        self.assertEqual(status['completion']['missing_outputs'],[])

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_archive_audit_follows_rendition_moved_by_later_openproteus(self):
        cfg=dict(self.cfg,archive=True,output=str(self.source))
        self.assertEqual(self.startup(cfg)['state'],'finished')
        rendition=self.source/'fixture - Deinterlaced.mp4'
        self.assertTrue(rendition.exists())
        upscale=dict(cfg,deinterlace=False,upscale=True)
        self.assertEqual(self.startup(upscale,probe=lambda path, **options:dict(seconds=1,interlaced=False))['state'],'finished')
        moved=self.source/'_Deinterlaced'/rendition.name
        self.assertTrue(moved.exists())
        self.assertEqual(self.startup(cfg)['state'],'nothing_pending')
        moved.unlink()
        self.assertEqual(self.startup(cfg)['completion']['missing_outputs'],[str(moved)])

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_unattempted_work_goes_before_persistent_failure(self):
        self.make_job('next')
        cfg=dict(self.cfg,limit=1)
        attempted=[]
        def render(job):
            attempted.append(job['path'])
            if len(attempted)==1:
                raise RuntimeError('Test persistent failure')

        self.assertEqual(self.startup(cfg,render=render)['completion']['failed'],1)
        self.assertEqual(self.startup(cfg,render=render)['completion']['failed'],0)
        self.assertNotEqual(attempted[0],attempted[1])


if __name__=='__main__':unittest.main()
