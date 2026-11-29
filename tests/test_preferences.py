"""Completion receipts use temporary byte fixtures, never real media or startup entries."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from vhs_studio.data import preferences
from vhs_studio.media.preflight import planned_transfers


class CompletionReceipts(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='vhs-completion-test-')
        self.addCleanup(self.temporary.cleanup)
        self.base=Path(self.temporary.name)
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
        outputs=self.outputs(cfg)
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

    @unittest.skipUnless(os.name=='nt','Login lock uses Windows.')
    def test_startup_observer_reuses_start_guards_after_replacement(self):
        old=self.source/'startup - Deinterlaced.mp4';old.write_bytes(b'old BWDIF rendition')
        job=dict(self.job,path=str(old),relative=old.name,name=old.name,replace=True)
        cfg=dict(self.cfg,archive=True,output=str(self.source))
        sources={str(Path(job[field]).resolve()):preferences.file_identity(job[field])[1:] for field in ('input','path')}
        key=preferences.completion_key(cfg,job,source_identities=sources)
        jobs=self.state/'jobs';(jobs/'scan').mkdir(parents=True)
        preferences.write_json(self.state/'autostart.json',dict(enabled=True,config=cfg))
        def serve(request):
            tool=request['tool'];arguments=request['arguments']
            if tool=='scan_folder':return dict(id='scan')
            if tool=='start_processing':
                outputs=self.publish_fixture(cfg,job)
                preferences.record_success(cfg,job,outputs,key=key,source_identities=sources)
                return dict(id='processing')
            if arguments['job_id']=='scan':
                return dict(running=False,completion=dict(event='plan',jobs=[job],errors=[]))
            return dict(running=False,completion=dict(event='done',failed=0),
                        results=[dict(index=0,status='Fertig',detail=str(old))])
        with patch.dict('sys.modules', {'vhs_studio.mcp_server':SimpleNamespace(serve=serve,JOBS=jobs)}):
            preferences.run_startup()
        status=preferences.read_json(self.state/'autostart-status.json')
        self.assertEqual(status['state'],'finished')
        self.assertFalse(status['completion_errors'])
        self.assertIn(key,preferences.read_json(self.state/'autostart-completed.json'))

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

    @unittest.skipUnless(os.name=='nt','Login lock uses the Windows runtime.')
    def test_startup_handles_a_job_completed_by_another_worker_after_scan(self):
        outputs=self.outputs()
        jobs=self.state/'jobs';(jobs/'scan').mkdir(parents=True)
        preferences.write_json(self.state/'autostart.json',dict(enabled=True,config=self.cfg))
        def serve(request):
            tool=request['tool'];arguments=request['arguments']
            if tool=='scan_folder':return dict(id='scan')
            if tool=='start_processing':
                preferences.record_success(self.cfg,self.job,outputs)
                return dict(id='processing')
            if arguments['job_id']=='scan':
                return dict(running=False,completion=dict(event='plan',jobs=[self.job],errors=[]))
            return dict(running=False,completion=dict(event='done',failed=0),
                        results=[dict(index=0,status='Fertig',detail='Already completed and verified')])
        with patch.dict('sys.modules', {'vhs_studio.mcp_server':SimpleNamespace(serve=serve,JOBS=jobs)}):
            preferences.run_startup()
        status=preferences.read_json(self.state/'autostart-status.json')
        self.assertEqual(status['state'],'finished')
        self.assertFalse(status['completion_errors'])

    @unittest.skipUnless(os.name=='nt','Login lock uses the Windows runtime.')
    def test_startup_records_first_success_before_the_rest_of_batch_finishes(self):
        from vhs_studio.data.archive_layout import data_folder
        second=self.make_job('second')
        outputs=self.outputs()
        database=data_folder(self.output)/'VHS-Studio.sqlite3'
        database.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute('CREATE TABLE runs(input TEXT,output TEXT,details TEXT)')
            db.execute('INSERT INTO runs VALUES(?,?,?)',(self.job['path'],str(outputs[0]),
                json.dumps(dict(files=[dict(path=str(path)) for path in outputs]))))
        jobs=self.state/'jobs';scan=jobs/'scan';scan.mkdir(parents=True)
        preferences.write_json(self.state/'autostart.json',dict(enabled=True,config=dict(self.cfg,limit=0)))
        polls=[]
        def serve(request):
            tool=request['tool'];arguments=request['arguments']
            if tool=='scan_folder':return dict(id='scan')
            if tool=='start_processing':return dict(id='processing')
            if arguments['job_id']=='scan':
                return dict(running=False,completion=dict(event='plan',jobs=[self.job,second],errors=[]))
            if not polls:
                polls.append(1)
                return dict(running=True,results=[dict(index=0,status='Fertig',detail=str(outputs[0])),
                    dict(index=1,status='Fehler',detail='fixture failure')])
            self.assertTrue(preferences.is_complete(self.cfg,self.job))
            self.assertFalse(preferences.is_complete(self.cfg,second))
            raise RuntimeError('Session interrupted after first success')
        fake=SimpleNamespace(serve=serve,JOBS=jobs)
        with patch.dict('sys.modules', {'vhs_studio.mcp_server':fake}),patch.object(preferences.time,'sleep'):
            preferences.run_startup()
        self.assertTrue(preferences.is_complete(dict(self.cfg,cpu_mode='background',limit=2),self.job))
        self.assertFalse(preferences.is_complete(self.cfg,second))
        self.assertTrue(preferences.read_json(self.state/'autostart-completed.json'))
        self.assertEqual(preferences.read_json(self.state/'autostart-status.json')['state'],'error')


if __name__=='__main__':unittest.main()
