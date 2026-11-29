"""Profile-aware OCR resume must never mistake another region for completed work."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import unittest

from vhs_studio.ocr.ocr_options import normalize, profile_id, legacy_profile
from vhs_studio.ocr.ocr_profiles import state, advance, scan_exports, frame_filter


class ProfileProgress(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE ocr_scans(video INTEGER,fps REAL,next_sample INTEGER,done INTEGER,PRIMARY KEY(video,fps))')
        self.db.execute('INSERT INTO ocr_scans VALUES(1,1,60,1)')

    def test_legacy_default_is_reused_but_region_and_format_are_independent(self):
        legacy=legacy_profile()
        self.assertEqual(state(self.db,1,1,legacy),(60,1))
        self.assertEqual(state(self.db,1,1,None),(0,0))
        profile=normalize({'format':'mdy','region':dict(x=.5,y=.6,w=.5,h=.4)})
        self.assertEqual(state(self.db,1,1,profile),(0,0))
        advance(self.db,1,1,profile,20)
        self.assertEqual(state(self.db,1,1,profile),(20,0))
        self.assertEqual(state(self.db,1,1,legacy),(60,1))
        self.assertEqual(state(self.db,1,2,profile),(0,0))
        other=dict(profile,year_rule='century1900')
        self.assertEqual(state(self.db,1,1,other),(0,0))
        exported=scan_exports(self.db,1)
        self.assertEqual(len(exported),5)
        self.assertEqual(next(s for s in exported if s['profile_id']==profile_id(legacy))['done'],True)
        self.assertEqual(next(s for s in exported if s['profile_id']==profile_id(None))['done'],False)

    def test_default_updates_legacy_readers_and_filter_dimensions(self):
        legacy=legacy_profile()
        state(self.db,1,2,legacy);advance(self.db,1,2,legacy,17,done=True)
        self.assertEqual(self.db.execute('SELECT next_sample,done FROM ocr_scans WHERE video=1 AND fps=2').fetchone(),(17,1))
        filters,width,height=frame_filter(legacy,1)
        self.assertEqual((width,height),(900,412));self.assertIn('vstack',filters)
        profile=normalize({'region':dict(x=.5,y=.5,w=.5,h=.5)})
        filters,width,height=frame_filter(profile,.5)
        self.assertEqual((width,height),(450,338));self.assertIn('crop=450:338:450:338',filters)

    def test_corner_progress_does_not_overwrite_or_reuse_legacy_history(self):
        state(self.db,1,1,None)
        advance(self.db,1,1,None,12,done=True)
        self.assertEqual(state(self.db,1,1,None),(12,1))
        self.assertEqual(state(self.db,1,1,legacy_profile()),(60,1))
        self.assertEqual(self.db.execute('SELECT next_sample,done FROM ocr_scans').fetchone(),(60,1))
        resized=normalize(dict(mode='corners',corners=dict(w=.3,h=.2)))
        self.assertEqual(state(self.db,1,1,resized),(0,0))
        filters,width,height=frame_filter(None,1)
        self.assertEqual((width,height),(360,756))
        self.assertIn('split=4',filters)
        self.assertIn('crop=360:189:540:487',filters)

    def test_existing_version_one_profile_rows_keep_published_ids(self):
        from vhs_studio.ocr.ocr_profiles import ensure
        old=legacy_profile();old_id=profile_id(old)
        ensure(self.db)
        self.db.execute('UPDATE ocr_profile_scans SET next_sample=75 WHERE profile_id=?',(old_id,))
        self.assertEqual(state(self.db,1,1,old),(75,1))
        self.assertEqual(state(self.db,1,1,None),(0,0))

@unittest.skipUnless(os.environ.get('VHS_STUDIO_TEST_VIDEO'), 'Set VHS_STUDIO_TEST_VIDEO to an explicitly chosen local test recording.')
class ActualFrameFilters(unittest.TestCase):
    def test_real_ffmpeg_emits_exact_crop_dimensions(self):
        # No footage is distributed with this test. Only read the user-selected
        # recording; discard all decoded grayscale frames in memory.
        from vhs_studio.media.review_frames import tool
        video=Path(os.environ['VHS_STUDIO_TEST_VIDEO']).resolve()
        self.assertTrue(video.is_file())
        profiles=[None,legacy_profile(),dict(mode='corners',corners=dict(w=.35,h=.25)),
                  dict(version=2,mode='bands'),dict(region=dict(x=.5,y=.5,w=.5,h=.5))]
        for profile in profiles:
            filters,width,height=frame_filter(profile,1)
            result=subprocess.run([str(tool('ffmpeg')),'-nostdin','-v','error','-ss','1','-i',str(video),
                                   '-filter_complex',filters,'-frames:v','1','-an','-pix_fmt','gray','-f','rawvideo','-'],
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,0,result.stderr.decode('utf8',errors='replace'))
            self.assertEqual(len(result.stdout),width*height)


if __name__=='__main__':unittest.main()
