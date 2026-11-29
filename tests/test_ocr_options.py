"""Camera formats are explicit; region IDs isolate OCR scan caches."""
import unittest

from vhs_studio.ocr.ocr_options import crop_rects, normalize, parsed_dates, profile_id, legacy_profile


class CameraProfileTests(unittest.TestCase):
    def test_default_reads_four_corners_and_explicit_legacy_stays_bands(self):
        self.assertEqual(normalize(), dict(version=2, mode='corners', corners=dict(w=.4,h=.28),region=None,format='dmy',year_rule=None))
        rects=crop_rects(None,900,676)
        self.assertEqual(rects, [(0,0,360,189),(540,0,360,189),(0,487,360,189),(540,487,360,189)])
        self.assertEqual(crop_rects(legacy_profile(), 900, 676), [(0, 0, 900, 206), (0, 470, 900, 206)])
        self.assertEqual(parsed_dates('24.12.1995'), ['1995-12-24'])
        self.assertEqual(parsed_dates('12/24/1995'), [])

    def test_formats_do_not_guess_ambiguous_order(self):
        self.assertEqual(parsed_dates('03/04/1995', {'format': 'dmy'}), ['1995-04-03'])
        self.assertEqual(parsed_dates('03/04/1995', {'format': 'mdy'}), ['1995-03-04'])
        self.assertEqual(parsed_dates('12/24/1995', {'format': 'mdy'}), ['1995-12-24'])
        self.assertEqual(parsed_dates('1995-12-24', {'format': 'dmy'}), [])
        self.assertEqual(parsed_dates('1995-12-24', {'format': 'mdy'}), [])

    def test_short_years_need_an_explicit_century(self):
        self.assertEqual(parsed_dates('24.12.95'), [])
        self.assertEqual(parsed_dates('24.12.95', {'year_rule': 'century1900'}), ['1995-12-24'])
        self.assertEqual(parsed_dates('24.12.05', {'year_rule': 'century2000'}), ['2005-12-24'])
        self.assertEqual(parsed_dates('24.12.95', {'year_rule': 'century2000'}), ['2095-12-24'])
        # Explicit four-digit dates do not change with the century rule.
        self.assertEqual(parsed_dates('24.12.1995', {'year_rule': 'century2000'}), ['1995-12-24'])
        self.assertEqual(parsed_dates('24.12.95 12:05:36', {'year_rule': 'century1900'}), ['1995-12-24'])

    def test_named_camera_months_in_english_and_german(self):
        profile = dict(format='month_name', year_rule='century1900')
        for raw in ('DEC 24 95', 'DEC24 95', '24. Dez. 1995', '24 December 1995', 'December 24th, 1995'):
            self.assertEqual(parsed_dates(raw, profile), ['1995-12-24'], raw)
        self.assertEqual(parsed_dates('4. März 2001 / MAR 4 2001', profile), ['2001-03-04'])
        self.assertEqual(parsed_dates('4 Maerz 2001', profile), ['2001-03-04'])
        self.assertEqual(parsed_dates('24 Dezember 95', {'format': 'month_name'}), [])
        self.assertEqual(parsed_dates('OCT 24 9S', profile), [])
        self.assertEqual(parsed_dates('24 décembre 1995', profile), [])

    def test_invalid_calendar_values_and_duplicates(self):
        self.assertEqual(parsed_dates('31.02.1995 29.02.1900 00.01.1995 01.00.1995 01.01.0000'), [])
        self.assertEqual(parsed_dates('29.02.2000 29.02.2000 01.01.2100'), ['2000-02-29', '2100-01-01'])
        self.assertEqual(parsed_dates('124.12.1995 24.12.19951'), [])
        self.assertEqual(parsed_dates('31 FEB 1995', {'format': 'month_name'}), [])

    def test_stable_id_and_normalization(self):
        self.assertEqual(profile_id(),profile_id(normalize()))
        self.assertEqual(profile_id(legacy_profile()),'ocr-v1-7a8fbbd33a01c34d3721bec0')
        self.assertNotEqual(profile_id(),profile_id(legacy_profile()))
        first = dict(region=dict(x=.1, y=.2, w=.3, h=.4), format='mdy')
        second = dict(format='mdy', region=dict(h=.4, w=.3, y=.2, x=.1))
        self.assertEqual(profile_id(first), profile_id(second))
        self.assertEqual(profile_id(first),'ocr-v1-c90a77af40346a2171aa1498')
        self.assertNotEqual(profile_id(first), profile_id(dict(first, format='dmy')))
        self.assertNotEqual(profile_id(first), profile_id(dict(first, year_rule='century1900')))
        self.assertNotEqual(profile_id(), profile_id({'region': dict(x=0, y=0, w=1, h=1)}))
        self.assertEqual(crop_rects(first, 1000, 500), [(100, 100, 300, 200)])

    def test_invalid_profile_and_regions_are_rejected(self):
        invalid = [[], {'format': 'auto'}, {'year_rule': 'guess'}, {'version': True}, {'version': 3},
                   {'region': 'top'}, {'region': {'x': 0}},
                   {'region': dict(x=-.0000001, y=0, w=.5, h=.5)},
                   {'region': dict(x=.9, y=0, w=.2, h=1)},
                   {'region': dict(x=0, y=0, w=0, h=1)},
                   {'region': dict(x=True, y=0, w=.5, h=.5)},
                   {'region': dict(x=0, y=0, w=float('nan'), h=.5)}]
        invalid += [{'mode':'corners','corners':dict(w=.51,h=.3)},
                    {'mode':'corners','corners':dict(w=True,h=.3)},
                    {'mode':'corners','region':dict(x=0,y=0,w=.4,h=.3)},
                    {'mode':'custom'}, {'mode':'unknown'}, {'version':1,'mode':'corners'}]
        for profile in invalid:
            with self.assertRaises(ValueError, msg=str(profile)):
                normalize(profile)

    def test_corner_size_changes_identity_and_always_excludes_center(self):
        profile=normalize(dict(mode='corners',corners=dict(w=.35,h=.25)))
        self.assertNotEqual(profile_id(profile),profile_id())
        self.assertEqual(profile_id(profile),profile_id(dict(profile,corners=dict(h=.25,w=.35))))
        for width,height in ((900,676),(720,576),(1920,1080)):
            for x,y,w,h in crop_rects(profile,width,height):
                self.assertFalse(x<=width//2<x+w)
                self.assertFalse(y<=height//2<y+h)
                self.assertTrue(0<=x<x+w<=width and 0<=y<y+h<=height)
        bands=normalize(dict(version=2,mode='bands'))
        self.assertEqual(crop_rects(bands,900,676),crop_rects(legacy_profile(),900,676))

    def test_fifty_percent_corners_cover_the_entire_processing_frame(self):
        profile=normalize(dict(mode='corners',corners=dict(w=.5,h=.5)))
        rects=crop_rects(profile,900,676)
        self.assertEqual(rects,[(0,0,450,338),(450,0,450,338),(0,338,450,338),(450,338,450,338)])
        self.assertEqual(sum(width*height for x,y,width,height in rects),900*676)


if __name__ == '__main__':
    unittest.main()
