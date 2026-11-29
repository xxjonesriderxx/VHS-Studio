"""No-media tests for raw evidence, temporal boundaries and manual library data."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from vhs_studio.ocr.findings import group_matches, read_findings, temporal_groups, visible_members
from vhs_studio.data import library_store
from vhs_studio.ocr.review_store import submit


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='VHS-product-review-')
        self.root = Path(self.tmp.name).resolve()
        self.video = self.root / 'identity-only.dat'
        self.video.write_bytes(b'synthetic identity; never decoded as video')
        stat = self.video.stat()
        self.database = self.root / 'VHS-Studio.sqlite3'
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executescript('''CREATE TABLE ocr_videos(id INTEGER PRIMARY KEY,path TEXT,size INTEGER,mtime_ns INTEGER);
                CREATE TABLE ocr_stamps(video INTEGER,second REAL,date TEXT,raw TEXT,PRIMARY KEY(video,second,date));
                CREATE TABLE ocr_scans(video INTEGER,fps REAL,done INTEGER);''')
            db.execute('INSERT INTO ocr_videos VALUES(1,?,?,?)', (str(self.video), stat.st_size, stat.st_mtime_ns))
            db.execute("INSERT INTO ocr_stamps VALUES(1,1,'2001-07-21','21.07.2001')")
            db.execute('INSERT INTO ocr_scans VALUES(1,1,1)')

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_only_reviews_raw_and_conflict(self):
        # Reader supports a database that has never received a review.
        first = read_findings(self.database)[0]
        self.assertIsNone(first['review_id'])
        arguments = dict(database=self.database, video_id=1, second=1, camera_date='2001-07-21',
                         expected_review_id=0, decision='verified', confirmed_date='2001-07-21',
                         provider='Human (local GUI)', model=None, evidence='Explicit synthetic review test.')
        saved = submit(**arguments)
        with self.assertRaisesRegex(ValueError, 'conflict'):
            submit(**arguments)
        arguments.update(expected_review_id=saved['review_id'], decision='corrected', confirmed_date='2001-07-22')
        second = submit(**arguments)
        self.assertTrue(second['saved'])
        row = read_findings(self.database)[0]
        self.assertEqual(row['confirmed_date'], '2001-07-22')
        self.assertEqual(row['date'], '2001-07-21')
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ocr_reviews').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT date,raw FROM ocr_stamps').fetchone(), ('2001-07-21', '21.07.2001'))
        data = json.loads((self.root / 'OCR-Fundstellen.json').read_text('utf8'))
        self.assertEqual(len(data['videos'][0]['review_history']), 2)
        self.video.write_bytes(b'changed')
        self.assertFalse(read_findings(self.database)[0]['source_current'])
        arguments.update(expected_review_id=second['review_id'])
        with self.assertRaisesRegex(ValueError, 'changed'):
            submit(**arguments)

    def test_uncertain_never_claims_date_and_no_invalid_boundary(self):
        args = dict(database=self.database, video_id=1, second=1, camera_date='2001-07-21',
                    expected_review_id=0, decision='uncertain', provider='Human', evidence='Unclear stamp')
        with self.assertRaisesRegex(ValueError, 'cannot claim'):
            submit(**args, confirmed_date='2001-07-21')
        with self.assertRaisesRegex(ValueError, 'requires uncertainty'):
            submit(**args, boundary_second=.5)
        submit(**args)
        self.assertIsNone(read_findings(self.database)[0]['confirmed_date'])

    def test_temporal_groups_keep_boundaries_and_raw_rows(self):
        def row(second, date='2001-07-21', video=1):
            return dict(video_id=video, path='same.dat', second=second, date=date, decision=None)
        source = [row(0), row(4), row(5, '2001-07-22'), row(6), row(20), row(21, video=2)]
        snapshot = json.dumps(source)
        groups = temporal_groups(source)
        self.assertEqual([group['count'] for group in groups], [2, 1, 1, 1, 1])
        self.assertEqual(json.dumps(source), snapshot)
        self.assertTrue(groups[1]['transition'])
        self.assertTrue(group_matches(groups[1], 'changes'))
        self.assertEqual(sum(group['count'] for group in groups), len(source))
        # Simultaneous disagreements must remain separate and be discoverable.
        conflict = temporal_groups([row(0), row(0, '2001-07-22')])
        self.assertEqual(len(conflict), 2)
        self.assertTrue(all(group_matches(group, 'conflicts') for group in conflict))
        mixed = [row(0), row(1), row(2, '2001-07-22'), row(3)]
        mixed[1]['decision'] = 'verified'
        filtered = temporal_groups(mixed)
        self.assertEqual(len(filtered), 3)
        self.assertEqual([r['second'] for r in visible_members(filtered[0], 'unreviewed')], [0])

    def test_manual_library_is_independent_and_revision_checked(self):
        database = self.root / 'VHS-Library.sqlite3'
        card = library_store.load(database, self.video)
        self.assertFalse(database.exists())
        card = library_store.save(database, self.video, 0, title='Sommer', date_hint='ca. Sommer 2001', notes='Familienvermutung')
        self.assertEqual(card['date_hint'], 'ca. Sommer 2001')
        with self.assertRaisesRegex(ValueError, 'changed'):
            library_store.save(database, self.video, 0, title='Stale window')
        marker_id = library_store.add_marker(database, self.video, 1.25, 'Geburtstag\nbei Oma', 10)
        for second in (-1, float('nan'), float('inf'), 10):
            with self.assertRaises(ValueError):
                library_store.add_marker(database, self.video, second, 'Invalid', 10)
        target = self.root / 'manual.txt'
        library_store.export_markers(database, self.video, target)
        self.assertIn('00:00:01.250  Geburtstag bei Oma', target.read_text('utf8'))
        with self.assertRaises(ValueError):
            library_store.export_markers(database, self.video, self.video)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute('SELECT date,raw FROM ocr_stamps').fetchone(), ('2001-07-21', '21.07.2001'))
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='tape_cards'").fetchone())
        library_store.remove_marker(database, self.video, marker_id)
        self.assertEqual(library_store.load(database, self.video)['markers'], [])
        old_key = card['key']
        self.video.write_bytes(b'a different video identity')
        fresh = library_store.load(database, self.video)
        self.assertNotEqual(fresh['key'], old_key)
        self.assertEqual(fresh['notes'], '')

    def test_shared_library_path_detects_legacy_notes_read_only_without_merging(self):
        from vhs_studio.data.archive_layout import data_folder
        output=self.root/'output'
        folder=data_folder(output)
        canonical=folder/'VHS-Library.sqlite3'
        legacy=folder/'VHS-Studio.sqlite3'
        self.assertEqual(library_store.database_for(output),canonical)
        self.assertFalse(folder.exists())
        folder.mkdir(parents=True)
        with closing(sqlite3.connect(legacy)) as db:
            db.execute('CREATE TABLE ocr_stamps(video,second,date,raw)')
        before=legacy.read_bytes()
        self.assertEqual(library_store.database_for(output),canonical)
        self.assertEqual(library_store.load(legacy,self.video)['revision'],0)
        self.assertEqual(legacy.read_bytes(),before)
        library_store.save(legacy,self.video,title='Earlier MCP note')
        library_store.add_marker(legacy,self.video,1,'Existing marker',10)
        before=legacy.read_bytes()
        self.assertEqual(library_store.database_for(output),legacy)
        self.assertEqual(library_store.load(library_store.database_for(output),self.video)['title'],'Earlier MCP note')
        self.assertEqual(legacy.read_bytes(),before)
        self.assertFalse(canonical.exists())
        library_store.save(canonical,self.video,title='Canonical GUI note')
        self.assertEqual(library_store.database_for(output),canonical)
        card=library_store.load(library_store.database_for(output),self.video)
        self.assertEqual(card['title'],'Canonical GUI note')
        self.assertEqual(card['markers'],[])
        self.assertEqual(legacy.read_bytes(),before)

    def test_verified_source_rename_keeps_card_and_markers(self):
        database = self.root / 'VHS-Library.sqlite3'
        library_store.save(database, self.video, title='Family note', notes='Preserve after archive move')
        library_store.add_marker(database, self.video, 1.5, 'Memory', 10)
        before = library_store.identity(self.video)
        moved = self.root / '_OriginalCuts' / self.video.name
        moved.parent.mkdir()
        self.video.rename(moved)
        result = library_store.relocate(database, before, moved)
        self.assertTrue(result['relocated'])
        self.assertEqual(result['markers'], 1)
        after = library_store.load(database, moved)
        self.assertEqual(after['notes'], 'Preserve after archive move')
        self.assertEqual(after['markers'][0]['second'], 1.5)
        self.assertEqual(after['revision'], 2)
        with closing(sqlite3.connect(database)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM tape_cards WHERE key=?', (before['key'],)).fetchone()[0], 0)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute('SELECT date,raw FROM ocr_stamps').fetchone(), ('2001-07-21', '21.07.2001'))

    def test_relocation_conflict_is_atomic_and_copies_are_rejected(self):
        database = self.root / 'VHS-Library.sqlite3'
        library_store.save(database, self.video, title='Original note')
        library_store.add_marker(database, self.video, 1, 'Original marker', 10)
        before = library_store.identity(self.video)
        moved = self.root / 'moved.dat'
        # A copy with identical size/mtime still is not a rename.
        import shutil
        shutil.copy2(self.video, moved)
        with self.assertRaisesRegex(ValueError, 'moved source'):
            library_store.relocate(database, before, moved)
        moved.unlink()
        self.video.rename(moved)
        library_store.save(database, moved, title='Independent destination note')
        library_store.add_marker(database, moved, 2, 'Independent marker', 10)
        with self.assertRaisesRegex(ValueError, 'own card or markers'):
            library_store.relocate(database, before, moved)
        with closing(sqlite3.connect(database)) as db:
            self.assertEqual(db.execute('SELECT title FROM tape_cards WHERE key=?', (before['key'],)).fetchone()[0], 'Original note')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM markers WHERE tape_key=?', (before['key'],)).fetchone()[0], 1)
        self.assertEqual(library_store.load(database, moved)['title'], 'Independent destination note')
        self.assertEqual(len(library_store.load(database, moved)['markers']), 1)
        # A destination with markers alone must also preserve both versions.
        with closing(sqlite3.connect(database)) as db, db:
            db.execute('DELETE FROM tape_cards WHERE key=?', (library_store.identity(moved)['key'],))
        with self.assertRaisesRegex(ValueError, 'own card or markers'):
            library_store.relocate(database, before, moved)

    def test_replaced_path_does_not_steal_archived_version_metadata(self):
        database = self.root / 'VHS-Library.sqlite3'
        library_store.save(database, self.video, title='Old BWDIF card')
        library_store.add_marker(database, self.video, 1, 'Old version marker', 10)
        before = library_store.identity(self.video)
        backup = self.root / 'old-version.dat'
        self.video.rename(backup)
        self.video.write_bytes(b'new rendered replacement at the previous source path')
        self.assertTrue(library_store.relocate(database, before, backup)['relocated'])
        self.assertEqual(library_store.load(database, backup)['title'], 'Old BWDIF card')
        self.assertEqual(len(library_store.load(database, backup)['markers']), 1)
        self.assertEqual(library_store.load(database, self.video)['title'], '')
        self.assertEqual(library_store.load(database, self.video)['markers'], [])


if __name__ == '__main__':
    unittest.main()
