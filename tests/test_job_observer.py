"""Isolated registry-to-GUI checks: no real workers, archive or media writes."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from unittest.mock import patch

try:
    from vhs_studio import app
except ModuleNotFoundError as error:
    if error.name in ('customtkinter','PIL','psutil'):
        raise unittest.SkipTest('Install the app dependencies to check the GUI.') from error
    raise
from vhs_studio.jobs import job_observer
from vhs_studio.jobs import local_jobs
import psutil
from tests.test_product_ui import dispose


class JobObserverTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='vhs-observer-')
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        environment=patch.dict(os.environ,VHS_STUDIO_OFFLINE='1',VHS_STUDIO_STATE_DIR=str(self.base/'state'))
        environment.start();self.addCleanup(environment.stop)
        for target,value in ((app.preferences,'save'),(app.Studio,'start_update_check'),(app.Studio,'focus_force')):
            mock=patch.object(target,value);mock.start();self.addCleanup(mock.stop)
        mock=patch('vhs_studio.automation.register_instance');mock.start();self.addCleanup(mock.stop)
        self.settings=dict(guidance_enabled=False,source=str(self.base/'draft-source'),
                           output=str(self.base/'draft-output'),language_choice='de')
        mock=patch.object(app.preferences,'load',return_value=self.settings)
        mock.start();self.addCleanup(mock.stop)
        self.video=self.base/'Tape.mkv';self.video.write_bytes(b'identity fixture only')

    def job(self,key='a',created=10):
        folder=local_jobs.root()/(key*32);folder.mkdir(parents=True)
        output=self.base/('output-'+key);output.mkdir()
        cfg=dict(source=str(self.base),output=str(output),jobs=[dict(input=str(self.video),
            path=str(self.video),name=self.video.name,seconds=60,action='QTGMC')],
            method='QTGMC',deinterlace=True,upscale=False,ocr=False)
        header=dict(id=folder.name,kind='processing',pid=os.getpid(),process_time=psutil.Process().create_time(),
                    created=created,source=cfg['source'],output=cfg['output'],origin='autostart',control_folder=str(folder))
        (folder/'job.json').write_text(json.dumps(header),encoding='utf8')
        (folder/'config.json').write_text(json.dumps(cfg),encoding='utf8')
        self.events(folder,dict(event='job',index=0,name=self.video.name,total=1),
                    dict(event='progress',progress=.25,label='QTGMC'))
        return folder,output

    def events(self,folder,*events):
        with (folder/'events.jsonl').open('a',encoding='utf8') as stream:
            for event in events:stream.write(json.dumps(event)+'\n')

    def wait(self,ui,condition):
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            ui.update()
            if condition():return
            time.sleep(.01)
        self.fail('GUI did not observe the isolated job registry update')

    def test_running_jobs_beyond_recent_limit_and_partial_log_are_supported(self):
        older,_=self.job('a',1);newer,_=self.job('b',2)
        self.events(newer,dict(event='done',total=1,failed=0))
        os.utime(older/'job.json',(1,1));os.utime(newer/'job.json',(2,2))
        records=local_jobs.list_recent(1,include_running=True)
        self.assertEqual({row['id'] for row in records},{older.name,newer.name})
        with (older/'events.jsonl').open('a',encoding='utf8') as stream:stream.write('{"event":"progr')
        data=next(row for row in job_observer.snapshot() if row['id']==older.name)
        self.assertEqual(job_observer.view(data)['progress'],.25)
        self.assertTrue(job_observer.view(data)['can_pause'])

    def test_opening_gui_and_live_updates_preserve_draft_and_use_job_findings(self):
        folder,output=self.job()
        database=app.archive_layout.data_folder(output)/'VHS-Studio.sqlite3'
        database.parent.mkdir(parents=True)
        stat=self.video.stat()
        with closing(sqlite3.connect(database)) as db,db:
            db.executescript('CREATE TABLE ocr_videos(id INTEGER PRIMARY KEY,path TEXT,size INTEGER,mtime_ns INTEGER);'
                'CREATE TABLE ocr_stamps(video INTEGER,second REAL,date TEXT,raw TEXT);')
            db.execute('INSERT INTO ocr_videos VALUES(1,?,?,?)',(str(self.video),stat.st_size,stat.st_mtime_ns))
            db.execute("INSERT INTO ocr_stamps VALUES(1,1,'2001-07-21','21.07.2001')")
        ui=app.Studio();ui.geometry('980x620')
        try:
            self.wait(ui,lambda:ui.observed_job_id==folder.name)
            self.assertEqual(ui.output.get(),self.settings['output'])
            self.assertEqual(ui.source.get(),self.settings['source'])
            self.assertEqual(ui.review_output(),str(output))
            self.assertEqual(ui.plan,[])
            self.assertEqual(ui.progress.get(),.25)
            self.assertEqual(ui.tree.set('0','status'),'Läuft')
            ui.tabs.set(ui.t('Datumsfunde'));ui.tab_changed()
            self.wait(ui,lambda:len(ui.review_workspace.rows)==1)
            self.assertIn(str(database),ui.review_workspace.data_source.cget('text'))
            self.events(folder,dict(event='progress',progress=.75,label='Encode'))
            self.wait(ui,lambda:ui.progress.get()==.75)
            with closing(sqlite3.connect(database)) as db,db:
                db.execute("INSERT INTO ocr_stamps VALUES(1,2,'2001-07-22','22.07.2001')")
            self.wait(ui,lambda:len(ui.review_workspace.rows)==2)
            self.events(folder,dict(event='result',index=0,status='Fertig',detail='ok'),dict(event='done',total=1,failed=0))
            self.wait(ui,lambda:ui.progress.get()==1)
            self.assertEqual(ui.tree.set('0','status'),'Fertig')
            ui.choose_job(ui.t('Eigener Auftrag'))
            self.assertIsNone(ui.observed_view)
            self.assertEqual(ui.review_output(),self.settings['output'])
            self.assertEqual(ui.tree.get_children(),())
        finally:dispose(ui)

    def test_new_external_job_is_detected_while_gui_open_and_on_reopen(self):
        ui=app.Studio()
        closed=False
        try:
            self.wait(ui,lambda:ui.next_job_refresh>0)
            folder,_=self.job()
            self.wait(ui,lambda:ui.observed_job_id==folder.name)
            second,_=self.job('b',20)
            self.wait(ui,lambda:len(ui.job_labels)==3)
            self.assertIn('(2)',ui.jobs_button.cget('text'))
            selected=next(label for label,key in ui.job_labels.items() if key==second.name)
            ui.choose_job(selected)
            self.assertEqual(ui.observed_job_id,second.name)
            with patch.object(local_jobs,'signal') as signal:
                ui.save_settings= lambda:None
                for timer in ui.tk.call('after','info'):ui.tk.call('after','cancel',timer)
                ui.close()
                closed=True
                signal.assert_not_called()
            self.assertFalse((folder/'stop').exists());self.assertFalse((second/'stop').exists())
        finally:
            if not closed:dispose(ui)
        ui=app.Studio()
        try:self.wait(ui,lambda:ui.observed_job_id==second.name)
        finally:dispose(ui)

    def test_update_reopens_the_requested_job_if_it_finished_during_restart(self):
        finished,_ = self.job()
        self.events(finished, dict(event='done', total=1, failed=0))
        self.job('b', 20)
        ui = app.Studio(observe_job=finished.name)
        try:
            self.wait(ui, lambda:ui.observed_view is not None)
            self.assertEqual(ui.observed_job_id, finished.name)
            self.assertEqual(ui.progress.get(), 1)
            self.assertEqual(ui.tree.set('0','status'), 'Fertig')
        finally:
            dispose(ui)

    def test_short_window_fits_the_tools_beside_the_title_when_there_is_room(self):
        ui = app.Studio()
        try:
            ui.job_snapshots.close()
            ui.queue_title.configure(text=ui.t('ui.background_job'))
            ui.job_bar.grid()
            ui.job_context.configure(text='Background job\nLocal destination')
            ui.tree.insert('', 'end', iid='0', values=('Tape.mkv', '0:01:00', 'QTGMC', 'Ready'))
            ui.tree.selection_set('0')
            for size, inline in [('1200x665', True), ('980x620', False), ('1200x880', False)]:
                ui.geometry(size)
                ui.update()
                title, button = ui.queue_title, ui.preview_button
                if inline:
                    self.assertGreater(button.winfo_rootx(), title.winfo_rootx() + title.winfo_width())
                else:
                    self.assertGreater(button.winfo_rooty(), title.winfo_rooty() + title.winfo_height())
                self.assertEqual(ui.tree.yview(), (0., 1.))
                self.assertEqual(ui.tree.selection(), ('0',))
        finally:
            dispose(ui)

    def test_file_thumbnails_follow_the_recording_when_rows_are_reused(self):
        from PIL import Image
        ui = app.Studio()
        ui.geometry('980x620')
        try:
            def plan(path):
                ui.tree.delete(*ui.tree.get_children())
                job = dict(input=path, name='Tape.mkv', seconds=60, action='QTGMC')
                ui.handle_event(dict(event='plan', jobs=[job], errors=[]))
                ui.sync_controls()
                ui.tree.selection_set('0')

            with patch('vhs_studio.media.review_frames.extract',
                       side_effect=[Image.new('RGB', (82, 62)), OSError('unreadable')]) as extract:
                plan('first/Tape.mkv')
                self.wait(ui, lambda: ui.tree.item('0', 'image'))
                extract.assert_called_once_with('first/Tape.mkv', 6, size=(108, 62))
                self.assertEqual(ui.tree.selection(), ('0',))
                plan('second/Tape.mkv')
                self.wait(ui, lambda: 'second/Tape.mkv' in ui.thumbnails)
                self.assertFalse(ui.tree.item('0', 'image'))
                self.assertEqual(ui.tree.set('0', 'name'), 'Tape.mkv')
                self.assertEqual(ui.tree.selection(), ('0',))
        finally:
            dispose(ui)

    def test_returning_to_own_job_keeps_selection_and_translates_saved_view(self):
        ui=app.Studio();ui.update()
        try:
            for index in range(20):ui.tree.insert('','end',iid='draft-'+str(index),
                values=(f'Own tape {index}.mkv','0:01:00','QTGMC','Bereit'))
            ui.tree.selection_set('draft-12');ui.tree.yview_moveto(.5)
            folder,_=self.job()
            self.wait(ui,lambda:ui.observed_job_id==folder.name)
            ui.switch_language('en')
            ui.choose_job('My job')
            self.assertEqual(ui.tree.selection(),('draft-12',))
            self.assertEqual(ui.tree.set('draft-12','status'),'Ready')
            self.assertEqual(ui.queue_title.cget('text'),'Your recordings')
            self.assertGreater(ui.tree.yview()[0],0)
        finally:dispose(ui)


if __name__=='__main__':unittest.main()
