"""Opt-in local review roundtrip, history/conflicts and live ReviewWorkspace."""
from contextlib import closing
import csv
import json
import sqlite3
from unittest.mock import patch
from tools.check_support import workspace, excerpt, dispose, run


def check():
    with workspace('review-check') as (base, approved):
        from vhs_studio.ocr.review_store import submit, export
        from vhs_studio.ocr.findings import finding_key
        from vhs_studio.mcp_server import serve
        folder = base/'_Administration/VHS-Studio'
        folder.mkdir(parents=True)
        video = excerpt(approved, base/'sample.mkv')
        stat = video.stat()
        database = folder/'VHS-Studio.sqlite3'
        with closing(sqlite3.connect(database)) as db, db:
            db.executescript('''CREATE TABLE ocr_videos(id INTEGER PRIMARY KEY,path TEXT,size INTEGER,mtime_ns INTEGER,next_second INTEGER,done INTEGER);
              CREATE TABLE ocr_stamps(video INTEGER,second REAL,date TEXT,raw TEXT,PRIMARY KEY(video,second,date));
              CREATE TABLE ocr_scans(video INTEGER,fps REAL,next_sample INTEGER,done INTEGER);''')
            db.execute('INSERT INTO ocr_videos VALUES (1,?,?,?,3,1)', (str(video), stat.st_size, stat.st_mtime_ns))
            db.execute("INSERT INTO ocr_stamps VALUES (1,1.0,'2004-09-14','14.09.2004')")
            db.commit()
            export(db, folder)
        args = dict(database=str(database), video_id=1, second=1, camera_date='2004-09-14', expected_review_id=0,
                    decision='verified', confirmed_date='2004-09-14', boundary_second=.4, uncertainty_second=.04,
                    provider='Test harness', model=None, evidence='Explicit test observation; not a real family-date assessment.')
        first = submit(**args)
        assert first['saved'] and first['exports_updated']
        try:
            submit(**args)
            raise AssertionError('Expected revision conflict')
        except ValueError as error:
            assert 'conflict' in str(error)
        from vhs_studio.app import Studio
        with patch.object(Studio, 'focus_force'):
            ui = Studio()
            try:
                ui.update()
                ui.output.delete(0, 'end')
                ui.output.insert(0, str(base))
                ui.tabs.set(ui.t('Datumsfunde'))
                ui.load_stamps(False)
                view = ui.review_workspace
                key = finding_key(dict(video_id=1, second=1.0, date='2004-09-14'))
                parent = view.tree.parent(key)
                view.tree.item(parent, open=True)
                view.tree.selection_set(key)
                assert view.tree.set(key, 'review') == 'Bestätigt'
                args.update(expected_review_id=first['review_id'], decision='corrected', confirmed_date='2005-09-14')
                second = serve(request=dict(tool='submit_ocr_review', arguments=args))
                assert second['saved']
                ui.autosave()
                assert view.tree.set(key, 'review') == 'Korrigiert'
                assert view.tree.set(key, 'confirmed') == '2005-09-14'
                assert view.tree.selection() == (key,) and view.tree.item(parent, 'open')
                ui.switch_language()
                ui.load_stamps(False)
                assert view.tree.set(key, 'review') == 'Corrected' and view.tree.selection() == (key,)
                with closing(sqlite3.connect(database)) as db:
                    assert db.execute('SELECT COUNT(*) FROM ocr_reviews').fetchone()[0] == 2
                    assert db.execute('SELECT date,raw FROM ocr_stamps').fetchone() == ('2004-09-14', '14.09.2004')
                data = json.loads((folder/'OCR-Fundstellen.json').read_text('utf8'))
                assert data['videos'][0]['hits'][0]['review']['confirmed_date'] == '2005-09-14'
                assert len(data['videos'][0]['review_history']) == 2
                with (folder/'OCR-Fundstellen.csv').open(encoding='utf-8-sig', newline='') as stream:
                    assert next(csv.DictReader(stream, delimiter=';'))['confirmed_date'] == '2005-09-14'
                from vhs_studio.ocr.review import review_prompt
                for language in ('de', 'en'):
                    prompt = review_prompt(folder, language)
                    assert 'submit_ocr_review' in prompt and 'expected_review_id' in prompt and str(database) in prompt
                args.update(expected_review_id=second['review_id'], boundary_second=999)
                try:
                    submit(**args)
                    raise AssertionError('Expected out-of-range failure')
                except ValueError as error:
                    assert 'outside' in str(error)
                with video.open('ab') as stream:
                    stream.write(b'changed private test fixture')
                args.update(boundary_second=None)
                try:
                    submit(**args)
                    raise AssertionError('Expected changed-video failure')
                except ValueError as error:
                    assert 'changed' in str(error)
            finally:
                dispose(ui)
        print('PASS: append-only history, API write-back/conflict, JSON/CSV, grouped live GUI/selection, bilingual prompt, stale/out-of-range rejection')


if __name__ == '__main__':
    run(check)
