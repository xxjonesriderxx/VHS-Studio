"""Offline tests for cooperative job control and portable provenance."""
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

from vhs_studio.jobs import local_jobs
from vhs_studio.data import preferences
from vhs_studio.media.archive_pass import document
from vhs_studio.media.engine import encode_options


class FakeProcess:
    def __init__(self, pid=None): pass
    def create_time(self): return 10
    def is_running(self): return True


class LocalJobs(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="vhs-jobs-test-")
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name).resolve()
        self.environment=patch.dict(os.environ,VHS_STUDIO_STATE_DIR=str(self.base/"state"))
        self.environment.start();self.addCleanup(self.environment.stop)
        self.psutil=types.SimpleNamespace(Process=FakeProcess,NoSuchProcess=ProcessLookupError,AccessDenied=PermissionError)
        self.modules=patch.dict("sys.modules",psutil=self.psutil)
        self.modules.start();self.addCleanup(self.modules.stop)

    def register(self):
        workspace=self.base/"temporary-gui";workspace.mkdir()
        source=self.base/"source.mkv";source.write_text("identity fixture, not video")
        cfg=dict(source=str(self.base),output=str(self.base/"out"),scan_only=False,upscale=True,
                 jobs=[dict(path=str(source),input=str(source)),dict(path=str(source),input=str(source))])
        config=workspace/"config.json";config.write_text(json.dumps(cfg),encoding="utf8")
        record,mirror=local_jobs.register(config,workspace/"events.jsonl")
        self.addCleanup(mirror.close)
        return record,mirror,source,workspace

    def test_gui_mirror_survives_workspace_and_resume_keeps_only_remaining(self):
        record,mirror,source,workspace=self.register()
        mirror.write(json.dumps(dict(event="paused",next_index=1,remaining=1))+"\n");mirror.flush()
        with patch.object(FakeProcess,"is_running",return_value=False):
            cfg=local_jobs.resume_config(record["id"])
        self.assertEqual(cfg['upscale_model'],'OpenProteus')
        self.assertEqual(len(cfg["jobs"]),1)
        self.assertFalse(cfg["startup"])
        self.assertTrue((local_jobs.location(record["id"])/"events.jsonl").is_file())
        source.write_text("changed after pause")
        with patch.object(FakeProcess,"is_running",return_value=False):
            with self.assertRaisesRegex(ValueError,"changed"):
                local_jobs.resume_config(record["id"])

    def test_signal_targets_live_worker_and_refuses_reused_pid(self):
        record,mirror,source,workspace=self.register()
        local_jobs.signal(record["id"],"pause")
        self.assertTrue((workspace/"pause").is_file())
        with patch.object(FakeProcess,"create_time",return_value=20):
            with self.assertRaisesRegex(ValueError,"stopped"):
                local_jobs.signal(record["id"],"stop")
        self.assertFalse((workspace/"stop").exists())
        with self.assertRaises(ValueError):local_jobs.location("../escape")

    def test_profiles_and_archive_pass_are_explicit_and_portable(self):
        restoration=encode_options()
        compatible=encode_options(profile="compatible")
        av1=encode_options('fixture',profile='av1')
        self.assertIn("libx265",restoration);self.assertIn("yuv420p10le",restoration)
        self.assertIn("libx264",compatible);self.assertIn("yuv420p",compatible)
        self.assertNotIn("hvc1",compatible)
        self.assertIn("+faststart",compatible)
        self.assertIn('libaom-av1',av1);self.assertIn('yuv420p10le',av1)
        self.assertNotIn('hvc1',av1)
        self.assertIn('+faststart',av1);self.assertIn('comment=fixture',av1)
        with self.assertRaises(ValueError):encode_options(profile="unknown")
        info=dict(seconds=2,video=dict(width=720,height=576))
        config=dict(method="BWDIF",deinterlace=True,output_profile="compatible",source="private-source",output="private-output")
        data=document(Path("parent")/"source.mkv","a"*64,"restored.mp4",info,config,"Deinterlaced")
        text=json.dumps(data)
        self.assertNotIn("private-source",text);self.assertNotIn("private-output",text)
        self.assertEqual(data['app_repository'],'https://github.com/xxjonesriderxx/VHS-Studio')
        self.assertEqual(data["source"]["filename"],"source.mkv")
        self.assertEqual(data["processing"]["output_profile"],"compatible")
        self.assertEqual(data['schema'],2)
        self.assertNotIn('sha256',data['output'])
        args=encode_options('Deinterlacing: QTGMC',profile='compatible',metadata=data)
        self.assertIn('+faststart+use_metadata_tags',args)
        self.assertIn('comment=',args)
        self.assertNotIn('comment=Deinterlacing: QTGMC',args)
        embedded=next(value for value in args if value.startswith('vhs_studio='))
        self.assertEqual(json.loads(embedded.split('=',1)[1]),data)

    def test_provenance_is_authoritative_and_legacy_comments_are_read_only_fallback(self):
        from vhs_studio.media.engine import deinterlacing_method
        def info(method,comment=None):
            tags={'VHS_STUDIO':json.dumps(dict(processing=dict(deinterlacing=method)))}
            if comment is not None:tags['COMMENT']=comment
            return dict(format=dict(tags=tags))
        self.assertEqual(deinterlacing_method(info('qtgmc')),'QTGMC')
        self.assertEqual(deinterlacing_method(info('BWDIF','Deinterlacing: QTGMC')),'BWDIF')
        self.assertEqual(deinterlacing_method(dict(format=dict(tags={'COMMENT':'deinterlacing: qtgmc'}))),'QTGMC')
        self.assertEqual(deinterlacing_method(dict(format=dict(tags={'vhs_studio':'broken JSON','comment':'BWDIF'}))),'BWDIF')
        self.assertIsNone(deinterlacing_method(info(None,'Family memories')))
        data=dict(processing=dict(deinterlacing='QTGMC'))
        for legacy in ('Deinterlacing: QTGMC (QTempGaussMC defaults)','deinterlacing: bwdif (send_field)'):
            args=encode_options(legacy,metadata=data)
            self.assertIn('comment=',args)
            self.assertNotIn('comment='+legacy,args)
        self.assertIn('comment=Family memories',encode_options('Family memories',metadata=data))
        self.assertIn('comment=Deinterlacing: QTGMC',encode_options('Deinterlacing: QTGMC'))

    def test_discover_uses_embedded_method_without_requiring_old_comment(self):
        from vhs_studio.media import engine
        original=self.base/'_OriginalCuts'/'Tape - Original.mkv'
        original.parent.mkdir();original.write_bytes(b'original identity')
        restored=self.base/'Tape - Deinterlaced.mp4';restored.write_bytes(b'processed identity')
        cfg=dict(source=str(self.base),output=str(self.base),archive=True,replace=True,
                 deinterlace=False,upscale=False,ocr=False,recursive=True,limit=0)
        for method,comment,count in (('QTGMC',None,0),('BWDIF','Deinterlacing: QTGMC',1)):
            tags=dict(vhs_studio=json.dumps(dict(processing=dict(deinterlacing=method))))
            if comment is not None:tags['comment']=comment
            def probe(path):
                return dict(seconds=1,interlaced=Path(path)==original,format=dict(tags=tags))
            with patch.object(engine,'probe',side_effect=probe),patch.object(engine,'check_cancel'), \
                 patch.object(engine,'emit'),patch('vhs_studio.data.preferences.is_complete',return_value=False):
                jobs,errors=engine.discover(cfg)
            self.assertEqual(errors,[])
            self.assertEqual(len(jobs),count)
            if jobs:self.assertTrue(jobs[0]['replace'])

    def test_renamed_upscales_are_only_eligible_for_ocr(self):
        from vhs_studio.media import engine, preflight, preview
        cfg=dict(source=str(self.base),output=str(self.base/'out'),archive=True,replace=True,
                 deinterlace=True,upscale=True,ocr=False)
        for name,metadata,expected in [
            ('Urlaub.mp4',dict(processing=dict(upscale=True,upscale_model='Real-ESRGAN')),'Real-ESRGAN'),
            ('Archiv.mp4',dict(processing=dict(upscale=True)),'OpenProteus'),
            ('Neu.mp4',dict(output=dict(stage='OpenProteus')),'OpenProteus'),
            ('Tape - OpenProteus (1).mp4',{},None),
            ('Tape - Real-ESRGAN - Kopie.mp4',{},None),
        ]:
            with self.subTest(name=name):
                path=self.base/name
                def probe(_):
                    return dict(seconds=1,interlaced=False,format=dict(tags={'VHS_STUDIO':json.dumps(metadata)}))
                self.assertIsNone(engine.inspect_recording(cfg,self.base,path,probe))
                job=engine.inspect_recording(dict(cfg,ocr=True),self.base,path,probe)
                self.assertEqual(job['action'],'Datums-OCR')
                self.assertEqual(job['existing_upscale'],expected)
                self.assertFalse(preferences._processing_identity(cfg,job)['upscale'])
                self.assertEqual(preflight.planned_transfers(cfg,job),[])
                with self.assertRaises(ValueError):
                    preview.preview_options(cfg,job)

    def test_upscale_validation_rejects_missing_or_wrong_model(self):
        from vhs_studio.media import engine
        for fields in ({},dict(upscale=True,upscale_model='OpenProteus',upscale_factor=2,
                              upscale_model_id='2x_OpenProteus_Compact_i2_70K')):
            info=dict(format=dict(tags=dict(vhs_studio=json.dumps(dict(processing=fields)))))
            with patch.object(engine,'probe',return_value=info),self.assertRaisesRegex(ValueError,'metadata'):
                engine.validate({},'output.mp4',2,expected_model='Real-ESRGAN')

    def test_upscale_preserves_input_deinterlacing_lineage_without_sidecars(self):
        from vhs_studio.media import engine
        import sqlite3
        source=self.base/'Tape - Deinterlaced.mp4';source.write_bytes(b'processed source identity')
        output=self.base/'output';output.mkdir()
        logdir=output/'_Administration'/'VHS-Studio';logdir.mkdir(parents=True)
        cfg=dict(source=str(self.base),output=str(output),archive=False,replace=False,
                 deinterlace=False,method='BWDIF',upscale=True,upscale_model='OpenProteus',ocr=False,output_profile='compatible')
        job=dict(path=str(source),input=str(source),relative=source.name,replace=False,action='OpenProteus')
        info=dict(seconds=1,interlaced=False,video=dict(width=720,height=576),
                  format=dict(tags=dict(vhs_studio=json.dumps(dict(processing=dict(deinterlacing='QTGMC'))))))
        captured=[]
        def upscale(source,target,info,profile=None,metadata=None,*,upscale_model):
            self.assertEqual(upscale_model,'OpenProteus')
            captured.append(metadata);target.write_bytes(b'encoded fixture containing provenance')
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE runs(id,input,output,finished,details)')
            with patch.object(engine,'probe',return_value=info),patch.object(engine,'upscale',side_effect=upscale), \
                 patch.object(engine,'validate'),patch.object(engine,'check_cancel'),patch.object(engine,'emit'):
                target=Path(engine.process_job(cfg,job,logdir,db))
            details=json.loads(db.execute('SELECT details FROM runs').fetchone()[0])
        self.assertEqual(captured[0]['processing']['deinterlacing'],'QTGMC')
        self.assertTrue(captured[0]['processing']['upscale'])
        self.assertEqual(captured[0]['processing']['upscale_model'],'OpenProteus')
        self.assertEqual(target.name,'Tape - OpenProteus.mp4')
        self.assertEqual(details['files'][0]['sha256'],engine.sha(target))
        self.assertEqual(list(output.rglob('*.vhs.json')),[])

    def test_priority_change_preserves_config_and_is_retained_on_resume(self):
        record,mirror,source,workspace=self.register()
        config=preferences.read_json(workspace/'config.json')
        local_jobs.set_policy(record['id'],mode='full')
        self.assertEqual(preferences.read_json(workspace/'config.json'),config)
        self.assertEqual(preferences.read_json(workspace/'policy.json'),dict(mode='full'))
        mirror.write(json.dumps(dict(event='policy',mode='full',cpu_applied=True,io_applied=True,warnings=[]))+'\n')
        mirror.write(json.dumps(dict(event='paused',next_index=1,remaining=1))+'\n');mirror.flush()
        with patch.object(FakeProcess,'is_running',return_value=False):
            self.assertEqual(local_jobs.resume_config(record['id'])['cpu_mode'],'full')
        self.assertEqual(local_jobs.status(record['id'])['policy']['mode'],'full')


if __name__=="__main__":unittest.main()
