"""Offline checks against the registered MCP tools and shared JSON dispatch."""
import base64
from io import BytesIO,TextIOWrapper
import json
import os
from pathlib import Path
import site
import importlib.util
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from vhs_studio import mcp_server
from vhs_studio.data import preferences


@unittest.skipUnless(importlib.util.find_spec('mcp'),'Install the app dependencies to check MCP tools.')
class MCPTools(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='vhs-mcp-test-')
        self.addCleanup(self.temporary.cleanup)
        self.base=Path(self.temporary.name)
        environment=patch.dict(os.environ,VHS_STUDIO_OFFLINE='1',VHS_STUDIO_STATE_DIR=str(self.base/'state'))
        environment.start();self.addCleanup(environment.stop)
        jobs=patch.object(mcp_server,'JOBS',preferences.state_dir()/'jobs')
        jobs.start();self.addCleanup(jobs.stop)
        startup=patch.object(preferences,'startup_link',return_value=self.base/'Startup'/'VHS Studio - Background.lnk')
        startup.start();self.addCleanup(startup.stop)
        self.server=mcp_server.create_server()
        server=patch.object(mcp_server,'create_server',return_value=self.server)
        server.start();self.addCleanup(server.stop)
        self.video=self.base/'recording.mkv';self.video.write_bytes(b'identity fixture, not a render')
        self.output=self.base/'output';self.output.mkdir()

    def call(self,name,**arguments):
        return mcp_server.serve(dict(tool=name,arguments=arguments))

    def scan(self):
        scan_id='a'*32
        folder=mcp_server.JOBS/scan_id;folder.mkdir(parents=True)
        cfg=dict(source=str(self.base),output=str(self.output),deinterlace=True,
                 method='BWDIF',output_profile='av1',upscale=False,ocr=False,archive=False)
        job=dict(path=str(self.video),input=str(self.video),seconds=30,replace=False,name=self.video.name)
        (folder/'job.json').write_text(json.dumps(dict(id=scan_id,kind='scan')),encoding='utf8')
        (folder/'config.json').write_text(json.dumps(cfg),encoding='utf8')
        (folder/'events.jsonl').write_text(json.dumps(dict(event='plan',jobs=[job],errors=[]))+'\n',encoding='utf8')
        return scan_id,cfg

    def test_registered_schema_and_json_dispatch_have_the_same_tools(self):
        options=self.call('get_options')
        registered={tool.name for tool in self.server._tool_manager.list_tools()}
        self.assertEqual(registered,{tool['name'] for tool in options['tools']})
        self.assertTrue({'start_preview','cleanup_preview','get_settings','update_settings','configure_autostart',
                         'save_recording_notes','add_recording_marker','read_video_frame','test_ocr_profile',
                         'submit_ocr_review','set_work_policy'}.issubset(registered))
        for tool in self.server._tool_manager.list_tools():
            self.assertEqual(tool.parameters['type'],'object')
            self.assertTrue(tool.description)
            json.dumps(tool.parameters)
        models=options['options_schema']['properties']['upscale_model']
        self.assertEqual(models['default'],'Auto')
        self.assertEqual(models['enum'], ['Auto', 'OpenProteus', 'Real-ESRGAN'])
        profiles=options['options_schema']['properties']['output_profile']
        self.assertEqual(profiles['default'],'restoration')
        self.assertEqual(profiles['enum'],['av1','restoration','compatible'])
        for request in ({'tool':'__dict__'}, {'tool':'get_settings','arguments':{'unknown':1}},
                        {'tool':'get_settings','arguments':[]}, {'tool':'get_settings','extra':1},
                        {'tool':'set_work_policy','arguments':{'job_id':'bad','mode':'maximum'}}):
            with self.assertRaises(ValueError):mcp_server.serve(request)

    def test_pause_is_only_for_processing_batches(self):
        with patch('vhs_studio.jobs.local_jobs.status',return_value={'kind':'vhs_studio.media.preview'}),patch('vhs_studio.jobs.local_jobs.signal') as signal:
            with self.assertRaises(ValueError):self.call('pause_job',job_id='a'*32)
            signal.assert_not_called()

    def test_worker_registered_before_launcher_returns_stays_resumable(self):
        from vhs_studio.jobs import local_jobs
        scan_id,_ = self.scan()
        def spawned(args, **kwargs):
            local_jobs.register(Path(args[-2]),Path(args[-1]))
            return SimpleNamespace(pid=os.getpid())
        with patch.object(mcp_server.subprocess,'Popen',side_effect=spawned):
            running = self.call('start_processing',scan_id=scan_id)
        with patch.object(local_jobs,'process_running',return_value=False):
            stopped = local_jobs.status(running['id'])
        self.assertTrue(local_jobs.can_resume(stopped))
        self.assertTrue(stopped['segment_suspend'])

    def test_existing_windows_text_streams_are_reconfigured_for_utf8_protocol(self):
        text='VHS – Übersicht'
        incoming=BytesIO(text.encode('utf8'));outgoing=BytesIO();errors=BytesIO()
        streams=[TextIOWrapper(buffer,encoding='cp1252') for buffer in (incoming,outgoing,errors)]
        for stream in streams:self.addCleanup(stream.close)
        with patch.object(sys,'stdin',streams[0]),patch.object(sys,'stdout',streams[1]),patch.object(sys,'stderr',streams[2]):
            mcp_server.reconnect_stdio()
            self.assertEqual(sys.stdin.read(),text)
            sys.stdout.write(text);sys.stdout.flush()
            sys.stderr.write(text);sys.stderr.flush()
        self.assertEqual(outgoing.getvalue(),text.encode('utf8'))
        self.assertEqual(errors.getvalue(),text.encode('utf8'))

    def test_notes_revisions_markers_and_export_preserve_video_and_ocr(self):
        from vhs_studio.data.archive_layout import data_folder
        output=str(self.output);video=str(self.video)
        before=self.video.read_bytes()
        folder=data_folder(self.output);folder.mkdir(parents=True)
        raw=folder/'OCR-Fundstellen.json';raw.write_text('{"raw":"unchanged"}',encoding='utf8')
        initial=self.call('get_recording_notes',output=output,video=video)
        self.assertEqual(initial['revision'],0)
        saved=self.call('save_recording_notes',output=output,video=video,expected_revision=0,
                        title='Christmas',date_hint='around 2009',place='Home',notes='Family recollection')
        self.assertEqual(saved['revision'],1)
        self.assertTrue((folder/'VHS-Library.sqlite3').is_file())
        self.assertFalse((folder/'VHS-Studio.sqlite3').exists())
        with self.assertRaises(ValueError):
            self.call('save_recording_notes',output=output,video=video,expected_revision=0,title='Stale')
        with patch('vhs_studio.media.review_frames.inspect',return_value=dict(duration=20,fps='25/1')):
            marker=self.call('add_recording_marker',output=output,video=video,second=3.5,title='Presents')
            with self.assertRaises(ValueError):
                self.call('add_recording_marker',output=output,video=video,second=20,title='Outside')
        target=self.base/'markers.txt'
        self.call('export_recording_markers',output=output,video=video,target=str(target))
        self.assertIn('00:00:03.500  Presents',target.read_text('utf8'))
        with self.assertRaises(ValueError):
            self.call('export_recording_markers',output=output,video=video,target=str(target))
        self.call('export_recording_markers',output=output,video=video,target=str(target),overwrite=True)
        removed=self.call('remove_recording_marker',output=output,video=video,marker_id=marker['marker_id'])
        self.assertEqual(removed['markers'],[])
        self.assertEqual(self.video.read_bytes(),before)
        self.assertEqual(raw.read_text('utf8'),'{"raw":"unchanged"}')
        with self.assertRaises(ValueError):
            self.call('get_recording_notes',output=output,video=str(target))

    def test_recording_notes_use_shared_legacy_fallback_without_copying(self):
        from vhs_studio.data import library_store
        from vhs_studio.data.archive_layout import data_folder
        folder=data_folder(self.output)
        legacy=folder/'VHS-Studio.sqlite3'
        canonical=folder/'VHS-Library.sqlite3'
        library_store.save(legacy,self.video,title='Earlier MCP note')
        before=legacy.read_bytes()
        card=self.call('get_recording_notes',output=str(self.output),video=str(self.video))
        self.assertEqual(card['title'],'Earlier MCP note')
        self.assertEqual(library_store.database_for(self.output),legacy)
        self.assertFalse(canonical.exists())
        self.assertEqual(legacy.read_bytes(),before)
        library_store.save(canonical,self.video,title='Canonical GUI note')
        card=self.call('get_recording_notes',output=str(self.output),video=str(self.video))
        self.assertEqual(card['title'],'Canonical GUI note')
        self.assertEqual(library_store.database_for(self.output),canonical)
        self.assertEqual(legacy.read_bytes(),before)

    def test_preferences_merge_without_changing_autostart_or_starting_jobs(self):
        startup=preferences.state_dir()/'autostart.json'
        preferences.write_json(startup,dict(enabled=True,config={'source':'keep-existing-profile'}))
        preferences.save(dict(title='preserved extension value',guidance_seen=['welcome']))
        result=self.call('update_settings',options=dict(output_profile='av1',deinterlace=False,
            ocr=True,ocr_rate=.5,limit=3,cpu_mode='full',notifications=False),
            language_choice='en',guidance_enabled=False,source=str(self.base),output=str(self.output))
        saved=result['settings']
        self.assertEqual(saved['title'],'preserved extension value')
        self.assertEqual(saved['guidance_seen'],['welcome'])
        self.assertEqual((saved['deint'],saved['rate'],saved['limit'],saved['max_files']),(False,1,'3','3'))
        self.assertEqual((saved['language_choice'],saved['language']),('en','en'))
        self.assertFalse(saved['notifications'])
        self.assertEqual(result['autostart']['config'],{'source':'keep-existing-profile'})
        self.assertFalse(result['autostart_active'])
        with patch.object(preferences,'system_language',return_value='de'):
            self.assertEqual(self.call('update_settings',language_choice='system')['settings']['language'],'de')
        for options in ({'unknown':True},{'output_profile':'invalid'},{'ocr_profile':{'version':2,'corners':{'w':.6,'h':.5}}}):
            with self.assertRaises(ValueError):self.call('update_settings',options=options)

    def test_autostart_requires_completed_scan_and_is_explicit(self):
        with patch.object(preferences,'configure_startup') as configure:
            with self.assertRaises(ValueError):self.call('configure_autostart',enabled=True)
            configure.assert_not_called()
            scan_id,cfg=self.scan()
            self.call('configure_autostart',enabled=True,scan_id=scan_id)
            configure.assert_called_once_with(cfg,enabled=True)
            self.call('configure_autostart',enabled=False)
            configure.assert_called_with(enabled=False)

    def test_old_scan_keeps_openproteus_for_preview_and_export(self):
        scan_id,cfg=self.scan()
        cfg['upscale']=True
        with patch.object(mcp_server.subprocess,'Popen',return_value=SimpleNamespace(pid=12345)), \
             patch('psutil.Process',return_value=SimpleNamespace(create_time=lambda:5)):
            for expected in ('OpenProteus','Real-ESRGAN'):
                if expected=='Real-ESRGAN':
                    cfg['upscale_model']=expected
                (mcp_server.JOBS/scan_id/'config.json').write_text(json.dumps(cfg),encoding='utf8')
                for tool in ('start_preview','start_processing'):
                    result=self.call(tool,scan_id=scan_id)
                    request=json.loads((mcp_server.JOBS/result['id']/'config.json').read_text('utf8'))
                    self.assertEqual(request.get('config',request)['upscale_model'],expected)

    def test_preview_uses_private_worker_and_cleanup_cannot_delete_sources(self):
        scan_id,cfg=self.scan()
        process=SimpleNamespace(pid=12345)
        with patch.object(mcp_server.subprocess,'Popen',return_value=process) as launch, \
             patch('psutil.Process',return_value=SimpleNamespace(create_time=lambda:5)):
            result=self.call('start_preview',scan_id=scan_id,start=2,duration=3)
        self.assertEqual(result['kind'],'preview')
        folder=mcp_server.JOBS/result['id']
        request=json.loads((folder/'config.json').read_text('utf8'))
        self.assertEqual(request['source'],str(self.video.resolve()))
        self.assertEqual(request['config']['output_profile'],'av1')
        self.assertIn('--preview-worker',launch.call_args.args[0])
        self.assertNotIn('--worker',launch.call_args.args[0])
        with self.assertRaises(ValueError):self.call('start_preview',scan_id=scan_id,file_index=-1)
        with self.assertRaises(ValueError):self.call('start_preview',scan_id=scan_id,duration=21)
        for name in ('source.mkv','deinterlaced.mp4','comparison.mp4'):(folder/name).write_bytes(b'temporary')
        with patch('vhs_studio.jobs.local_jobs.status',return_value=dict(kind='preview',running=True)):
            with self.assertRaises(ValueError):self.call('cleanup_preview',job_id=result['id'])
            with self.assertRaises(ValueError):self.call('pause_job',job_id=result['id'])
        with patch('vhs_studio.jobs.local_jobs.status',return_value=dict(kind='preview',running=False)):
            self.call('cleanup_preview',job_id=result['id'])
        self.assertTrue((folder/'config.json').is_file())
        self.assertFalse((folder/'source.mkv').exists())
        self.assertTrue(self.video.is_file())

    def test_single_frame_and_ocr_profile_test_are_bounded_and_do_not_save_evidence(self):
        from PIL import Image
        info=dict(duration=30,fps='25/1')
        with patch('vhs_studio.media.review_frames.inspect',return_value=info), \
             patch('vhs_studio.media.review_frames.extract',return_value=Image.new('RGB',(200,100))) as extract, \
             patch('vhs_studio.ui.ocr_options_ui.recognize',return_value='24.12.2009') as recognize:
            frame=self.call('read_video_frame',video=str(self.video),second=2)
            image=Image.open(BytesIO(base64.b64decode(frame['data_base64'])))
            self.assertEqual(image.size,(200,100))
            from mcp.types import ImageContent,TextContent
            native=self.server._tool_manager.get_tool('read_video_frame').fn(video=str(self.video),second=2)
            self.assertIsInstance(native[0],TextContent)
            self.assertIsInstance(native[1],ImageContent)
            self.assertLess(len(native[0].text),1000)
            self.assertNotIn('data_base64',native[0].text)
            self.assertEqual(native[1].mimeType,'image/png')
            self.assertEqual(json.loads(native[0].text)['width'],200)
            result=self.call('test_ocr_profile',video=str(self.video),second=2,
                             profile=dict(version=2,corners=dict(w=.5,h=.5)))
            self.assertEqual(recognize.call_args.args[0].size,(100,200))
            self.assertEqual(result['candidate_dates'],['2009-12-24'])
            self.assertFalse(result['saved']);self.assertFalse(result['verified'])
            for second in (-1,float('nan'),float('inf'),30):
                with self.assertRaises(ValueError):self.call('read_video_frame',video=str(self.video),second=second)
            self.assertEqual(extract.call_count,3)
        self.assertEqual(list(self.output.rglob('*.sqlite3')),[])


if __name__=='__main__':unittest.main()
