"""Safety/timing checks for short previews; optional local-media smoke via env."""
from fractions import Fraction
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from vhs_studio.media import preview


class PreviewTests(unittest.TestCase):
    def test_native_display_dimensions_and_bounded_viewport_fit(self):
        pal=dict(video=dict(width=720,height=576,sample_aspect_ratio='16:15'))
        self.assertEqual(preview.comparison_dimensions(pal),(768,576))
        upscaled=dict(video=dict(width=1536,height=1152,sample_aspect_ratio='1:1'))
        self.assertEqual(preview.comparison_dimensions(pal,upscaled),(1536,1152))
        huge=dict(video=dict(width=7680,height=4320,sample_aspect_ratio='1:1'))
        width,height=preview.comparison_dimensions(huge)
        self.assertLessEqual(width,1920);self.assertLessEqual(height,1440)
        self.assertEqual(preview.fit_frame_size(1536,576,768,400),(768,288))
        self.assertEqual(preview.fit_frame_size(1536,576,2400,1200),(2400,900))
        self.assertEqual(preview.fit_frame_size(1536,576,2400,300),(800,300))
        for args in ((0,576,500,300),(1536,576,float('inf'),300)):
            with self.assertRaises(ValueError):preview.fit_frame_size(*args)

    def test_processed_sources_skip_the_same_stages_as_full_processing(self):
        config = dict(deinterlace=True, upscale=True, replace=True)
        cfg = preview.preview_options(config, dict(path='Tape - Deinterlaced.mp4', replace=False))
        self.assertFalse(cfg['deinterlace'])
        self.assertTrue(cfg['upscale'])
        self.assertFalse(cfg['replace'])
        replacement = preview.preview_options(config, dict(path='Tape - Deinterlaced.mp4', replace=True))
        self.assertTrue(replacement['deinterlace'])
        for model in ('OpenProteus', 'Real-ESRGAN'):
            with self.assertRaises(ValueError):
                preview.preview_options(config, dict(path=f'Tape - {model}.mp4', replace=False))

    def test_window_is_bounded_and_rejects_invalid_times(self):
        self.assertEqual(preview.sample_window(12, 7, 20), (7, 5))
        for args in ((10, -1, 10), (10, 10, 10), (10, 0, 21), (0, 0, 10),
                     (10, float('nan'), 10), (float('inf'), 0, 10)):
            with self.assertRaises(ValueError):
                preview.sample_window(*args)

    def test_comparison_uses_one_clock_and_square_pixels(self):
        filters = preview.comparison_filter('60000/1001')
        self.assertEqual(filters.count('fps=60000/1001'), 2)
        self.assertEqual(filters.count('setpts=PTS-STARTPTS'), 2)
        self.assertEqual(filters.count('trunc(iw*sar/2)*2'), 2)
        self.assertIn('hstack=inputs=2:shortest=1', filters)
        with self.assertRaises(ValueError):
            preview.comparison_filter('0')

    def test_render_uses_production_filters_but_never_publishes_or_runs_ocr(self):
        from vhs_studio.media import engine
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root/'source.mkv'
            source.write_bytes(b'unchanged input')
            work = root/'preview'
            work.mkdir()
            original = dict(seconds=60, interlaced=True, video=dict(width=720,height=576,sample_aspect_ratio='16:15',field_order='bb', avg_frame_rate='25/1'), streams=[], format={})
            excerpt = dict(seconds=10, interlaced=True, video=dict(width=720,height=576,sample_aspect_ratio='16:15',field_order='bb', avg_frame_rate='25/1'), streams=[], format={})
            result = dict(seconds=10, interlaced=False, video=dict(width=720,height=576,sample_aspect_ratio='16:15',field_order='progressive', avg_frame_rate='50/1'), streams=[], format={})
            final = dict(result,video=dict(width=1536,height=576,sample_aspect_ratio='1:1',avg_frame_rate='50/1'))
            writes = []
            def encode(args, seconds, label):
                target = Path(args[-1])
                self.assertTrue(target.is_relative_to(work))
                target.write_bytes(b'temporary')
                writes.append(args)
            forbidden = AssertionError('Preview attempted archive/OCR work')
            with patch.multiple(engine, STOP_FILE=None, FFMPEG='ffmpeg', FFPROBE='ffprobe', POLICY=None), \
                 patch('vhs_studio.runtime.runtime_components.prepare') as prepare, patch('vhs_studio.runtime.runtime_components.asset', return_value=Path('ffmpeg')), \
                 patch.object(engine, 'probe', side_effect=[original, excerpt, result, final]), \
                 patch.object(engine, 'run_encoder', side_effect=encode), patch.object(engine, 'validate'), \
                 patch.object(engine, 'process_job', side_effect=forbidden), patch.object(engine, 'publish', side_effect=forbidden), \
                 patch.object(engine, 'ocr_scan', side_effect=forbidden), \
                 patch('vhs_studio.jobs.work_policy.WorkPolicy') as work_policy:
                work_policy.return_value.status={}
                output = preview.render(dict(source=str(source), start=4, duration=10,
                    config=dict(deinterlace=True, upscale=False, ocr=True, archive=True, method='BWDIF', cpu_mode='full', output_profile='compatible')), work)
            self.assertEqual(source.read_bytes(), b'unchanged input')
            self.assertEqual(output['fps'], '50')
            self.assertEqual(output['start'], 4)
            self.assertEqual((output['width'],output['height']),(1536,576))
            self.assertFalse(prepare.call_args.args[0]['ocr'])
            self.assertFalse(prepare.call_args.args[0]['archive'])
            self.assertEqual(work_policy.call_args.args,(prepare.call_args.args[0],work))
            work_policy.return_value.refresh.assert_called()
            self.assertIn('bwdif=mode=send_field:parity=bff:deint=all', writes[1])
            self.assertIn('libx264', writes[1])
            self.assertFalse(list(work.glob('*.sqlite*')))

    def test_cancel_before_render_does_not_prepare_components(self):
        from vhs_studio.media import engine
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)/'preview'
            work.mkdir()
            (work/'stop').touch()
            with patch.object(engine, 'STOP_FILE', None), patch('vhs_studio.runtime.runtime_components.prepare') as prepare:
                with self.assertRaises(InterruptedError):
                    preview.render(dict(source=str(Path(directory)/'source.mkv'), start=0, duration=10,
                        config=dict(deinterlace=True)), work)
            prepare.assert_not_called()


class PlayerViewportTests(unittest.TestCase):
    def test_stopped_frame_resizes_in_both_dimensions_without_decoding_again(self):
        import site
        try:
            from PIL import Image
            import customtkinter as ctk
        except ImportError:
            self.skipTest('The optional preview UI dependencies are not installed.')
        from vhs_studio.ui.preview_ui import VideoPlayer
        window=ctk.CTk()
        window.geometry('760x620')
        player=VideoPlayer(window)
        player.pack(fill='both',expand=True)
        def settle():
            deadline=time.monotonic()+.5
            while time.monotonic()<deadline:
                window.update();time.sleep(.01)
        try:
            player.last_frame=Image.new('RGB',(1536,576))
            player.stop();settle()
            initial=player.display_size
            window.geometry('1800x1000');settle()
            large=player.display_size
            self.assertGreater(large[0],initial[0])
            self.assertGreater(large[0],1536, 'Player still caps display size at source pixel width')
            window.geometry('1800x400');settle()
            short=player.display_size
            self.assertLess(short[0],large[0])
            self.assertLessEqual(short[1]*player._get_widget_scaling(),player.label.winfo_height()+1)
            self.assertAlmostEqual(short[0]/short[1],1536/576,delta=.015)
            self.assertIsNone(player.process)
            self.assertIsNone(player.frames)
            self.assertFalse(player.playing)
        finally:
            window.destroy()


@unittest.skipUnless(os.environ.get('VHS_STUDIO_TEST_VIDEO'), 'Set VHS_STUDIO_TEST_VIDEO to an explicitly approved local test video.')
class LocalMediaTests(unittest.TestCase):
    def test_actual_av1_ten_bit_clip_decodes_to_end(self):
        import subprocess
        from vhs_studio.media import engine
        source=Path(os.environ['VHS_STUDIO_TEST_VIDEO']).resolve()
        before=(source.stat().st_size,source.stat().st_mtime_ns)
        with tempfile.TemporaryDirectory(prefix='vhs-av1-check-') as directory:
            target=Path(directory)/'av1.mp4'
            from vhs_studio.media.archive_pass import document
            metadata=document(source.name,engine.sha(source),target.name,engine.probe(source),
                dict(method='BWDIF',deinterlace=True,upscale=False,output_profile='av1'),'Deinterlaced')
            subprocess.run([str(engine.FFMPEG),'-nostdin','-v','error','-ss','1','-i',str(source),
                '-t','1','-vf','bwdif=mode=send_field:parity=auto:deint=all',
                *engine.encode_options('Deinterlacing: BWDIF',profile='av1',metadata=metadata),str(target)],check=True,capture_output=True,timeout=90)
            info=engine.probe(target)
            self.assertEqual(info['video']['codec_name'],'av1')
            self.assertEqual(info['video']['pix_fmt'],'yuv420p10le')
            self.assertEqual(json.loads(info['format']['tags']['vhs_studio']),metadata)
            self.assertNotIn('comment',info['format']['tags'])
            self.assertEqual(engine.deinterlacing_method(info),'BWDIF')
            self.assertFalse(list(Path(directory).glob('*.vhs.json')))
            self.assertAlmostEqual(info['seconds'],1,delta=.12)
            subprocess.run([str(engine.FFMPEG),'-nostdin','-v','error','-xerror','-i',str(target),
                '-f','null','-'],check=True,capture_output=True,timeout=30)
        self.assertEqual(before,(source.stat().st_size,source.stat().st_mtime_ns))

    def test_actual_bwdif_preview_has_matching_timing_and_cleanup(self):
        source = Path(os.environ['VHS_STUDIO_TEST_VIDEO']).resolve()
        before = (source.stat().st_size, source.stat().st_mtime_ns)
        session = preview.PreviewSession(source, dict(deinterlace=True, upscale=False, ocr=True,
            archive=True, method='BWDIF', cpu_mode='gentle', output_profile='compatible'), start=1, duration=10)
        directory = session.directory
        try:
            deadline = time.monotonic()+180
            while session.poll() is None and time.monotonic()<deadline:
                time.sleep(.1)
            self.assertIsNotNone(session.process.poll(), 'Preview did not complete before deadline')
            result_file = directory/'result.json'
            self.assertTrue(result_file.exists(), (directory/'error.log').read_text('utf8', errors='replace'))
            result = json.loads(result_file.read_text('utf8'))
            self.assertLess(abs(result['seconds']-10), .12)
            from vhs_studio.media import engine
            lane_width,lane_height=preview.comparison_dimensions(engine.probe(source))
            self.assertEqual(result['width'], lane_width*2)
            self.assertEqual(result['height'], lane_height)
            self.assertGreaterEqual(float(Fraction(result['fps'])), 25)
            self.assertFalse(list(directory.rglob('*.sqlite*')))
            self.assertEqual(before, (source.stat().st_size, source.stat().st_mtime_ns))
            # Exercise the real in-app moving-video decoder, not just its MP4.
            import site
            from vhs_studio.ui.preview_ui import VideoPlayer
            import customtkinter as ctk
            window = ctk.CTk()
            window.withdraw()
            player = VideoPlayer(window)
            player.pack()
            try:
                player.play(result)
                deadline = time.monotonic()+5
                while player.frame_number < 8 and time.monotonic()<deadline:
                    window.update()
                    time.sleep(.01)
                self.assertGreaterEqual(player.frame_number, 8, 'No moving frames reached the preview widget')
                self.assertNotEqual(player.counter.cget('text'), '0:00')
                player.stop()
                self.assertIsNone(player.process)
            finally:
                player.stop()
                for timer in window.tk.call('after', 'info'):
                    window.tk.call('after', 'cancel', timer)
                window.destroy()
        finally:
            session.cleanup()
        self.assertFalse(directory.exists())

    def test_actual_cancel_leaves_source_and_no_workspace(self):
        source = Path(os.environ['VHS_STUDIO_TEST_VIDEO']).resolve()
        before = (source.stat().st_size, source.stat().st_mtime_ns)
        session = preview.PreviewSession(source, dict(deinterlace=True, upscale=False, method='BWDIF', cpu_mode='gentle'), duration=20)
        directory = session.directory
        try:
            session.cancel()
            deadline = time.monotonic()+15
            while session.poll() is None and time.monotonic()<deadline:
                time.sleep(.1)
            self.assertIsNotNone(session.process.poll())
            self.assertFalse((directory/'result.json').exists())
        finally:
            session.cleanup()
        self.assertFalse(directory.exists())
        self.assertEqual(before, (source.stat().st_size, source.stat().st_mtime_ns))


if __name__ == '__main__':
    unittest.main()
