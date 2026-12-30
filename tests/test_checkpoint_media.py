"""Small synthetic media checks when the app-local Windows FFmpeg pack is installed."""
from fractions import Fraction
import gc
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from vhs_studio.data import preferences
from vhs_studio.media import checkpoints, engine
from vhs_studio.runtime import runtime_components as runtime


@unittest.skipUnless(os.name=='nt' and engine.FFMPEG.is_file(),'Install the local Windows media pack.')
class CheckpointMedia(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        environment = patch.dict(os.environ,VHS_STUDIO_STATE_DIR=str(self.root/'state'),VHS_STUDIO_OFFLINE='1')
        environment.start()
        self.addCleanup(environment.stop)

    def ffmpeg(self, *args):
        result = subprocess.run([str(engine.FFMPEG),'-nostdin','-v','error',*map(str,args)],
                                capture_output=True,timeout=90)
        self.assertEqual(result.returncode,0,result.stderr.decode('utf8','replace'))
        return result.stdout

    def restore(self, source, output, *, method='BWDIF', archive=False):
        output.mkdir(exist_ok=True)
        cfg = dict(source=str(source.parent),output=str(output),notifications=False,archive=archive,deinterlace=True,
                   replace=False,upscale=False,ocr=False,method=method,output_profile='compatible',limit=None)
        job = dict(path=str(source),input=str(source),name=source.name,relative=source.name,
                   seconds=1,replace=False,action='Deinterlacing')
        preferences.write_json(output/'config.json',dict(cfg,jobs=[job]))
        events = output/'events.jsonl'
        with patch.object(checkpoints,'MAX_SEGMENT_VIDEO_SECONDS',1):
            engine.worker(output/'config.json',events)
        rows = [json.loads(line) for line in events.read_text('utf8').splitlines()]
        results = [row for row in rows if row['event']=='result']
        self.assertEqual(len(results),1,rows)
        self.assertEqual(results[0]['status'],'Fertig',results)
        self.assertTrue(any(row.get('saved')==.5 for row in rows),rows)
        return Path(results[0]['detail'])

    def test_rotated_mp4_retains_display_geometry_and_pixels(self):
        original, source = self.root/'input.mp4', self.root/'rotated.mp4'
        self.ffmpeg('-f','lavfi','-i','testsrc2=s=192x128:r=25:d=2','-c:v','libx264',original)
        self.ffmpeg('-display_rotation:v:0',90,'-i',original,'-c','copy',source)
        target = self.restore(source,self.root/'restored')
        self.assertEqual(engine.video_rotation(engine.probe(target)['video']),90)
        before, after = [self.ffmpeg('-i',file,'-frames:v',1,'-f','rawvideo','-pix_fmt','gray','-')
                         for file in (source,target)]
        self.assertEqual(len(before),192*128)
        self.assertEqual(len(before),len(after))
        mean_error = sum(abs(a-b) for a,b in zip(before,after))/len(before)
        self.assertLess(mean_error,4)

    def test_open_gop_matroska_has_regular_decoded_timestamps(self):
        original, source = self.root/'input.mkv', self.root/'cut.mkv'
        self.ffmpeg('-f','lavfi','-i','testsrc2=s=192x128:r=50:d=2',
                    '-vf','tinterlace=mode=interleave_top,setfield=tff','-c:v','mpeg2video',
                    '-flags:v','+ilme+ildct','-bf','2','-g','12',original)
        # Cutting at an open GOP retains two leading B packets with the keyframe's PTS.
        self.ffmpeg('-ss','0.84','-i',original,'-c','copy',source)
        info = engine.probe(source)
        self.assertIsNone(checkpoints.timing(source,info,engine.command,engine.FFPROBE,check=lambda:None))
        self.assertEqual(checkpoints.timing(source,info,engine.command,engine.FFPROBE,check=lambda:None,
                                            decode_fallback=True),(Fraction(25),38))

    def test_join_segments_in_output_folder_with_hash(self):
        source = self.root/'input.mp4'
        self.ffmpeg('-f','lavfi','-i','testsrc2=s=192x128:r=25:d=2','-c:v','libx264',source)
        target = self.restore(source,self.root/"restored #1 O'Connor ä")
        self.assertEqual(checkpoints.timing(target,engine.probe(target),engine.command,engine.FFPROBE,
                                            check=lambda:None),(Fraction(25),50))

    @unittest.skipUnless(find_spec('vsdeinterlace') and runtime.component_root('qtgmc').is_dir(),
                         'Install the local QTGMC pack and Python dependencies.')
    def test_qtgmc_archive_releases_source_before_move(self):
        source = self.root/'interlaced.mkv'
        self.ffmpeg('-f','lavfi','-i','testsrc2=s=192x128:r=50:d=2',
                    '-vf','tinterlace=mode=interleave_top,setfield=tff','-c:v','mpeg2video',
                    '-flags:v','+ilme+ildct',source)
        original_hash = engine.sha(source)
        if gc.isenabled():
            self.addCleanup(gc.enable)
        gc.disable()
        target = self.restore(source,self.root,method='QTGMC',archive=True)
        self.assertTrue(target.is_file())
        self.assertFalse(source.exists())
        self.assertEqual(engine.sha(self.root/'_OriginalCuts'/source.name),original_hash)

    @unittest.skipUnless(find_spec('vsdeinterlace') and runtime.component_root('qtgmc').is_dir(),
                         'Install the local QTGMC pack and Python dependencies.')
    def test_qtgmc_checkpoints_with_irregular_source_timestamps(self):
        source = self.root/'interlaced.mkv'
        self.addCleanup(gc.collect)
        self.ffmpeg('-f','lavfi','-i','testsrc2=s=192x128:r=50:d=2',
                    '-f','lavfi','-i','sine=r=48000:d=2',
                    '-vf',r'tinterlace=mode=interleave_top,setfield=tff,setpts=PTS+gte(N\,49)',
                    '-fps_mode','passthrough','-c:v','mpeg2video','-flags:v','+ilme+ildct',source)
        info = engine.probe(source)
        self.assertIsNone(checkpoints.timing(source,info,engine.command,engine.FFPROBE,
                                            check=lambda:None))
        target = self.restore(source,self.root/'restored',method='QTGMC')
        restored = engine.probe(target)
        self.assertEqual(checkpoints.timing(target,restored,engine.command,engine.FFPROBE,
                                            check=lambda:None),(Fraction(50),100))
        self.assertTrue(any(stream['codec_type']=='audio' for stream in restored['streams']))

    def test_pal_dvd_and_transport_stream_keep_the_audio_lead(self):
        for suffix, mux in [('vob','dvd'),('ts','mpegts')]:
            with self.subTest(suffix=suffix):
                source = self.root/f'pal.{suffix}'
                self.ffmpeg('-f','lavfi','-i','testsrc2=s=720x576:r=50:d=2',
                            '-f','lavfi','-i','sine=r=48000:d=2','-vf','tinterlace=mode=interleave_top,setfield=tff',
                            '-target','pal-dvd','-flags:v','+ilme+ildct','-f',mux,source)
                target = self.restore(source,self.root/suffix)
                original_info, restored_info = map(engine.probe,(source,target))
                self.assertEqual(checkpoints.timing(target,restored_info,engine.command,engine.FFPROBE,
                                                    check=lambda:None),(Fraction(50),100))
                def delay(info):
                    audio = next(stream for stream in info['streams'] if stream['codec_type']=='audio')
                    return Fraction(info['video']['start_time'])-Fraction(audio['start_time'])
                self.assertGreater(delay(original_info),Fraction(1,1000))
                self.assertLess(abs(delay(original_info)-delay(restored_info)),Fraction(2,48000))
