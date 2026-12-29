"""Checkpoint integrity and interrupted archive publication, with disposable files."""
from fractions import Fraction
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from vhs_studio.data import archive_layout, preferences
from vhs_studio.jobs import local_jobs
from vhs_studio.media import checkpoints, engine


class RestorationCheckpoints(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name).resolve()
        state = patch.dict(os.environ,VHS_STUDIO_STATE_DIR=str(self.output/'state'))
        state.start()
        self.addCleanup(state.stop)

    def test_only_the_valid_contiguous_segment_prefix_is_reused(self):
        target = self.output/'render.mp4'
        args = dict(ffmpeg=None, ffprobe=None, command=None, check=lambda:None,
                    report=lambda *args:None, shutdown=None)
        def reopen():
            return checkpoints.Segments(target,Fraction(25),100,(720,576),'yuv420p',[],**args)
        stage = reopen()
        for number,end in enumerate((25,50,75)):
            part = stage.part(number)
            part.write_bytes(bytes([number]))
            stage.entries.append(dict(end=end, sha256=checkpoints.file_hash(part)))
        stage.commit()
        stage.part(1).write_bytes(b'truncated')
        recovered = reopen()
        self.assertEqual(recovered.saved,25)
        self.assertEqual(len(reopen().entries),1)

    def test_publication_recovery_restores_original_and_keeps_render_for_retry(self):
        folder = checkpoints.workspace(self.output,'v2:'+'a'*64)
        folder.mkdir(parents=True)
        rendered, final = folder/'staged.mp4', self.output/'final.mp4'
        original, archived = self.output/'original.mkv', self.output/'archived.mkv'
        rendered.write_bytes(b'checked rendered video')
        original.write_bytes(b'untouched original')
        journal = folder/'publication.json'
        checkpoints.record_publication(journal,[(rendered,final,None),(original,archived,None)],
            [(final,checkpoints.file_hash(rendered)),(archived,checkpoints.file_hash(original))], [])
        rendered.rename(final)
        original.rename(archived)
        checkpoints.recover_publications(self.output)
        self.assertEqual(rendered.read_bytes(),b'checked rendered video')
        self.assertEqual(original.read_bytes(),b'untouched original')
        self.assertFalse(final.exists() or archived.exists() or journal.exists())

    def test_old_local_receipt_cannot_discard_pending_publication(self):
        key = 'v2:'+'a'*64
        folder = checkpoints.workspace(self.output,key)
        folder.mkdir(parents=True)
        staged, final = folder/'staged.mp4', self.output/'final.mp4'
        staged.write_bytes(b'checked rendered video')
        journal = folder/'publication.json'
        checkpoints.record_publication(journal,[(staged,final,None)],
                                       [(final,checkpoints.file_hash(staged))],[])
        staged.rename(final)
        with closing(preferences._completion_database()) as db, db:
            db.execute('INSERT INTO completed_jobs VALUES(?,?,?)',
                       (key,json.dumps([preferences.file_identity(final)]),0))
            db.execute('INSERT INTO publication_receipts VALUES(?,?)',(key,'old attempt'))
        for _ in range(2):
            checkpoints.recover_publications(self.output)
        self.assertFalse(final.exists() or journal.exists())
        self.assertEqual(staged.read_bytes(),b'checked rendered video')

    def test_shared_commit_recovers_on_a_client_with_no_local_receipt(self):
        source_folder=self.output/'source'
        source_folder.mkdir()
        original=source_folder/'tape.mkv'
        original.write_bytes(b'original')
        job=dict(path=str(original),input=str(original),relative=original.name,replace=False)
        cfg=dict(source=str(source_folder),output=str(self.output),deinterlace=True,archive=False,ocr=False)
        sources=engine.source_identities(job)
        key=preferences.completion_key(cfg,job,source_identities=sources)
        folder=checkpoints.workspace(self.output,key)
        folder.mkdir(parents=True)
        staged, final=folder/'checked.mp4',self.output/'tape - Deinterlaced.mp4'
        staged.write_bytes(b'verified')
        journal=folder/'publication.json'
        checkpoints.record_publication(journal,[(staged,final,None)],[(final,checkpoints.file_hash(staged))],[])
        staged.rename(final)
        transaction=json.loads(journal.read_text('utf8'))
        checkpoints.commit_publication(journal,transaction,cfg,job,sources)
        with patch.dict(os.environ,VHS_STUDIO_STATE_DIR=str(self.output/'second-client')):
            self.assertFalse(preferences.has_receipt(key))
            for _ in range(2):
                checkpoints.recover_publications(self.output)
            self.assertTrue(preferences.has_receipt(key,verify=True,publication_id=transaction['id']))
        self.assertEqual(final.read_bytes(),b'verified')
        self.assertEqual(original.read_bytes(),b'original')
        self.assertFalse(journal.exists())

    def test_legacy_installed_publication_without_local_proof_is_preserved(self):
        key='v2:'+'d'*64
        folder=checkpoints.workspace(self.output,key)
        folder.mkdir(parents=True)
        staged, final=folder/'staged.mp4',self.output/'final.mp4'
        staged.write_bytes(b'done')
        journal=folder/'publication.json'
        checkpoints.record_publication(journal,[(staged,final,None)],[(final,checkpoints.file_hash(staged))],[])
        old=json.loads(journal.read_text('utf8'))
        del old['id'], old['phase']
        preferences.write_json(journal,old)
        staged.rename(final)
        with self.assertRaisesRegex(ValueError,'Legacy publication'):
            checkpoints.recover_publications(self.output)
        self.assertTrue(journal.is_file())
        self.assertEqual(final.read_bytes(),b'done')
        with closing(preferences._completion_database()) as db, db:
            db.execute('INSERT INTO completed_jobs VALUES(?,?,?)',
                       (key,json.dumps([preferences.file_identity(final)]),0))
        checkpoints.recover_publications(self.output)
        self.assertFalse(journal.exists())
        self.assertEqual(final.read_bytes(),b'done')

    def test_pending_family_relocation_does_not_move_an_unrelated_saved_card(self):
        from vhs_studio.data import library_store
        source, archived=self.output/'source.mkv',self.output/'archived.mkv'
        source.write_bytes(b'original')
        archived.write_bytes(b'original')
        os.utime(archived,ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns))
        library=library_store.database_for(self.output)
        original_id=library_store.identity(source)
        old_archive_id=library_store.identity(archived)
        library_store.save(library,archived,title='Earlier archive card')
        archived.unlink()
        folder=checkpoints.workspace(self.output,'v2:'+'e'*64)
        folder.mkdir(parents=True)
        journal=folder/'publication.json'
        checkpoints.record_publication(journal,[(source,archived,None)],[(archived,checkpoints.file_hash(source))],
                                       [(original_id,archived)])
        checkpoints.recover_publications(self.output)
        self.assertEqual(library_store.load(library,source)['title'],'')
        with closing(sqlite3.connect(library)) as db:
            self.assertEqual(db.execute('SELECT title FROM tape_cards WHERE key=?',(old_archive_id['key'],)).fetchone(),
                             ('Earlier archive card',))

    @unittest.skipUnless(os.name=='nt','Worker locking uses Windows.')
    def test_item_recovers_a_publication_started_after_worker_preflight(self):
        source_dir=self.output/'source'
        source_dir.mkdir()
        source=source_dir/'tape.mkv'
        source.write_bytes(b'original')
        job=dict(path=str(source),input=str(source),relative=source.name,name=source.name,
                 seconds=1,replace=False,action='Deinterlacing')
        cfg=dict(source=str(source_dir),output=str(self.output),deinterlace=True,ocr=False,
                 method='BWDIF',output_profile='compatible',archive=False,upscale=False,
                 replace=False,notifications=False,jobs=[job],limit=1)
        key=preferences.completion_key(cfg,job)
        folder=checkpoints.workspace(self.output,key)
        staged, final=folder/'checked.mp4',self.output/'tape - Deinterlaced.mp4'
        journal=folder/'publication.json'
        def ended_after_preflight(settings):
            folder.mkdir(parents=True)
            staged.write_bytes(b'verified')
            checkpoints.record_publication(journal,[(staged,final,None)],[(final,checkpoints.file_hash(staged))],[])
            staged.rename(final)
        def process(settings, verified_job, logdir, db):
            self.assertFalse(final.exists() or journal.exists())
            self.assertEqual(staged.read_bytes(),b'verified')
            staged.rename(final)
            return str(final)
        config, events=self.output/'config.json',self.output/'events.jsonl'
        preferences.write_json(config,cfg)
        with patch.object(engine.runtime,'prepare'), patch.object(engine,'process_job',side_effect=process), \
                patch.object(engine,'recover_checkpoint_publications',side_effect=ended_after_preflight):
            engine.worker(config,events)
        completion=json.loads(events.read_text('utf8').splitlines()[-1])
        self.assertEqual((completion['event'],completion['failed']),('done',0))
        self.assertEqual(final.read_bytes(),b'verified')

    def test_replacement_recovers_each_boundary_and_checks_conflicts_before_moves(self):
        for number in range(4):
            with self.subTest(boundary=number):
                output = self.output/str(number)
                key = 'v2:'+'b'*64
                folder = checkpoints.workspace(output,key)
                folder.mkdir(parents=True)
                prepared, final, backup = folder/'staged.mp4', output/'current.mp4', output/'previous.mp4'
                source, archived = output/'source.mkv', output/'archived.mkv'
                prepared.write_bytes(b'render')
                final.write_bytes(b'previous')
                source.write_bytes(b'original')
                journal = folder/'publication.json'
                checkpoints.record_publication(journal,[(prepared,final,backup),(source,archived,None)],
                    [(final,checkpoints.file_hash(prepared)),(archived,checkpoints.file_hash(source))], [])
                for original,target in [(final,backup),(prepared,final),(source,archived)][:number]:
                    original.rename(target)
                if number == 3:
                    final.write_bytes(b'user replaced this')
                    with self.assertRaisesRegex(ValueError,'Cannot verify'):
                        checkpoints.recover_publications(output)
                    self.assertTrue(archived.is_file())
                    self.assertFalse(source.exists())
                    self.assertTrue(journal.is_file())
                    final.write_bytes(b'render')
                for _ in range(2):
                    checkpoints.recover_publications(output)
                self.assertEqual(prepared.read_bytes(),b'render')
                self.assertEqual(final.read_bytes(),b'previous')
                self.assertEqual(source.read_bytes(),b'original')
                self.assertFalse(backup.exists() or archived.exists() or journal.exists())

    @unittest.skipUnless(os.name=='nt','Worker locking uses Windows.')
    def test_scan_leaves_pending_video_publication_alone(self):
        folder = checkpoints.workspace(self.output,'v2:'+'c'*64)
        folder.mkdir(parents=True)
        staged, final = folder/'staged.mp4', self.output/'final.mp4'
        staged.write_bytes(b'rendered video still staged')
        journal = folder/'publication.json'
        checkpoints.record_publication(journal,[(staged,final,None)],[(final,checkpoints.file_hash(staged))],[])
        staged.rename(final)
        cfg = self.output/'config.json'
        preferences.write_json(cfg,dict(source=str(self.output),output=str(self.output),scan_only=True))
        with patch.object(engine.runtime,'prepare'), patch.object(engine,'discover',return_value=([],[])):
            engine.worker(cfg, self.output/'events.jsonl')
        self.assertTrue(journal.is_file() and final.is_file())
        self.assertFalse(staged.exists())

    @unittest.skipUnless(os.name=='nt','Worker locking uses Windows.')
    def test_suspend_during_ocr_reuses_verified_render_and_keeps_original(self):
        from vhs_studio.ocr.ocr_profiles import advance, state
        source = self.output/'test - Original.mkv'
        source.write_bytes(b'untouched video source')
        job = dict(path=str(source),input=str(source),relative=source.name,name=source.name,
                   seconds=1,replace=False,action='Deinterlacing')
        cfg = dict(source=str(self.output),output=str(self.output),deinterlace=True,ocr=True,
                   method='BWDIF',output_profile='compatible',archive=True,upscale=False,
                   replace=False,notifications=False,jobs=[job],limit=1)
        root = local_jobs.root()
        original_job = root/('a'*32)
        restarted_job = root/('b'*32)
        preferences.write_json(original_job/'config.json',cfg)
        renders = []
        def encode(argv, *args):
            target = argv[-1]
            renders.append(target)
            target.write_bytes(b'completed render')

        def suspend_during_ocr(path, info, db):
            self.assertTrue(path.is_file())
            self.assertFalse(source.exists())
            db.execute('INSERT INTO ocr_videos(path,size,mtime_ns,next_second,done) VALUES(?,?,?,0,0)',
                       preferences.file_identity(path))
            (original_job/'suspend').touch()
            engine.check_cancel()

        def finish_ocr(path, info, db):
            video = db.execute('INSERT INTO ocr_videos(path,size,mtime_ns,next_second,done) VALUES(?,?,?,1,1)',
                               preferences.file_identity(path)).lastrowid
            state(db,video,engine.OCR_RATE,engine.OCR_PROFILE)
            advance(db,video,engine.OCR_RATE,engine.OCR_PROFILE,1,done=True)
            db.commit()

        info = dict(video=dict(width=720,height=576),format={},interlaced=False,seconds=1,streams=[])
        with patch.object(engine.runtime,'prepare'), patch.object(engine,'probe',return_value=info), \
                patch.object(checkpoints,'timing',return_value=None), patch.object(engine,'run_encoder',side_effect=encode), \
                patch.object(engine,'validate'):
            with patch.object(engine,'ocr_scan',side_effect=suspend_during_ocr):
                engine.worker(original_job/'config.json',original_job/'events.jsonl')
            self.assertEqual(local_jobs.status(original_job.name)['completion']['event'],'suspended')
            self.assertEqual(source.read_bytes(),b'untouched video source')
            with patch.object(local_jobs,'process_running',return_value=False):
                resumed = local_jobs.resume_config(original_job.name)
            preferences.write_json(restarted_job/'config.json',resumed)
            with patch.object(engine,'ocr_scan',side_effect=finish_ocr):
                engine.worker(restarted_job/'config.json',restarted_job/'events.jsonl')
            self.assertEqual(local_jobs.status(restarted_job.name)['completion']['failed'],0)
        self.assertEqual(len(renders),1)
        archived = archive_layout.folder(self.output,'originals')/source.name
        self.assertEqual(archived.read_bytes(),b'untouched video source')
        self.assertFalse(source.exists())

    def test_frame_clock_uses_packet_grid_and_preserves_a_small_audio_lead(self):
        video = dict(r_frame_rate='25/1',avg_frame_rate='75000000/3000001',time_base='1/1000000',
                     start_time='0.005313')
        info = dict(video=video,format=dict(start_time='0.000000'))
        pts = [5313,45313,85313]
        def command(args, **kwargs):
            self.assertIn('packet=pts',args)
            return SimpleNamespace(stdout=json.dumps(dict(packets=[dict(pts=value) for value in pts])))
        self.assertEqual(checkpoints.timing('source',info,command,'probe',check=lambda:None,
                                            decode_fallback=True),(Fraction(25),3))
        self.assertEqual(checkpoints.video_delay(info),['-itsoffset','0.005313'])
        pts[1] += 5000
        self.assertIsNone(checkpoints.timing('source',info,command,'probe',check=lambda:None))

    def test_decoded_frames_can_prove_timing_when_packet_pts_repeat(self):
        video = dict(r_frame_rate='25/1',avg_frame_rate='25/1',time_base='1/1000',start_time='0')
        info = dict(video=video,format=dict(start_time='0'))
        packets = [dict(pts=value) for value in (0,0,0,120,40,80)]
        frame_times = [0,40,80,120]
        reads = []
        def command(args, **kwargs):
            if '-show_packets' in args:
                reads.append('packets')
                return SimpleNamespace(stdout=json.dumps(dict(packets=packets)),stderr=b'')
            self.assertIn('frame=pts',args)
            reads.append('frames')
            frames = [dict(pts=value) if value is not None else {} for value in frame_times]
            return SimpleNamespace(stdout=json.dumps(dict(frames=frames)),stderr=b'')
        self.assertIsNone(checkpoints.timing('source',info,command,'probe',check=lambda:None))
        self.assertEqual(reads,['packets'])
        reads.clear()
        self.assertEqual(checkpoints.timing('source',info,command,'probe',check=lambda:None,
                                            decode_fallback=True),(Fraction(25),4))
        self.assertEqual(reads,['packets','frames'])
        for invalid in ([0,None,80,120],[0,0,80,120],[0,41,80,120],[0,80,40,120]):
            with self.subTest(frame_times=invalid):
                frame_times = invalid
                self.assertIsNone(checkpoints.timing('source',info,command,'probe',check=lambda:None,
                                                     decode_fallback=True))
