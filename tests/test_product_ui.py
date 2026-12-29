"""Hidden main-window integration checks; never saves real preferences/jobs."""
import unittest
import gc
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
import tempfile
import threading
import time
try:
    from vhs_studio import app
except ModuleNotFoundError as error:
    if error.name in ('customtkinter','PIL','psutil'):
        raise unittest.SkipTest('Install the app dependencies to check the GUI.') from error
    raise


def dispose(window):
    # CustomTkinter installs process-wide recurring callbacks. Stop them before
    # another independent test root is created in the same interpreter.
    for timer in window.tk.call('after', 'info'):
        window.tk.call('after', 'cancel', timer)
    window.destroy()


class ProductUiTests(unittest.TestCase):
    def setUp(self):
        # Release previous Tk roots on their owner thread before testing workers.
        gc.collect()
        language=patch.object(app.preferences,'system_language',return_value='de')
        language.start();self.addCleanup(language.stop)

    def test_stop_and_close_offer_saving_or_discarding_the_work(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as directory:
            for response, signal in [(True,'suspend'),(False,'stop'),(None,None)]:
                with self.subTest(response=response):
                    folder=Path(directory)/str(response)
                    folder.mkdir()
                    studio=SimpleNamespace(proc=object(),publishing=False,observed_view=None,scanning=False,
                        _stop_requested=False,_close_after_worker=False,temp=folder,t=lambda key:key,
                        stop_button=Mock(),pause_button=Mock(),status=Mock(),write=Mock())
                    studio.stop_choice=lambda enabled:app.Studio.stop_choice(studio,enabled)
                    with patch.object(app.messagebox,'askyesnocancel',return_value=response):
                        app.Studio.stop(studio,closing=True)
                    self.assertEqual(list(folder.iterdir()),[folder/signal] if signal else [])
                    self.assertEqual(studio._close_after_worker,signal is not None)

    def test_copy_actions_use_the_active_destination_and_bilingual_workspace_notice(self):
        original = app.ctk.CTk.__init__
        def hidden(window, *args, **kwargs):
            original(window, *args, **kwargs)
            window.withdraw()
        with patch.object(app.ctk.CTk, '__init__', hidden), \
             patch.object(app.preferences, 'load', return_value={}), patch.object(app.preferences, 'save'), \
             patch('vhs_studio.automation.register_instance'), patch.object(app.Studio, 'start_update_check'), \
             patch.object(app.Studio, 'focus_force'), tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder/'OCR-Fundstellen.json').write_text('{"raw":"evidence"}', encoding='utf8')
            ui = app.Studio()
            try:
                ui.output.insert(0, 'different-current-gui-destination')
                ui.proc = object()
                ui.run_config = dict(output='active-snapshot-destination')
                with patch.object(ui, 'clipboard_clear') as clear, patch.object(ui, 'clipboard_append') as append, \
                     patch.object(app.archive_layout, 'data_folder', return_value=folder) as data_folder, \
                     patch.object(app, 'review_prompt', side_effect=lambda directory, language: 'review-'+language):
                    for language, data_notice, prompt_notice in [('de', 'Funddaten kopiert.', 'KI-Prüfauftrag kopiert.'),
                                                                ('en', 'Findings copied.', 'AI review prompt copied.')]:
                        ui.language = language
                        ui.copy_ocr(False)
                        append.assert_called_with('{"raw":"evidence"}')
                        self.assertEqual(ui.review_workspace.notice.cget('text'), data_notice)
                        ui.copy_ocr(True)
                        append.assert_called_with('review-'+language)
                        self.assertEqual(ui.review_workspace.notice.cget('text'), prompt_notice)
                    self.assertEqual(clear.call_count, 4)
                    self.assertTrue(all(call.args == ('active-snapshot-destination',) for call in data_folder.call_args_list))
            finally:
                ui.proc = None
                dispose(ui)

    def test_update_defers_for_dirty_card_and_nested_open_dialog(self):
        original = app.ctk.CTk.__init__
        def hidden(window, *args, **kwargs):
            original(window, *args, **kwargs)
            window.withdraw()
        with patch.object(app.ctk.CTk, '__init__', hidden), \
             patch.object(app.preferences, 'load', return_value={}), patch.object(app.preferences, 'save'), \
             patch('vhs_studio.automation.register_instance'), patch.object(app.Studio, 'start_update_check'), \
             patch.object(app.Studio, 'focus_force'), patch('vhs_studio.runtime.app_updates.other_instances', return_value=False), \
             patch('vhs_studio.runtime.app_updates.launch_helper') as launch:
            studio = app.Studio()
            try:
                studio.update_result = ('ready', 'unused-staged-file')
                with patch.object(studio.tape_card, 'dirty', return_value=True):
                    studio.poll_update()
                launch.assert_not_called()
                dialog = app.ctk.CTkToplevel(studio.review_workspace)
                dialog.withdraw()
                self.assertIn(dialog, studio.open_dialogs())
                with patch.object(studio.tape_card, 'dirty', return_value=False):
                    studio.poll_update()
                launch.assert_not_called()
                dialog.destroy()
            finally:
                dispose(studio)

    def test_review_save_is_async_and_reports_success_on_owner_thread(self):
        from vhs_studio.ui import review_ui
        root = app.ctk.CTk()
        root.withdraw()
        released = threading.Event()
        entered = threading.Event()
        calls = []
        owner = threading.get_ident()
        def submit(**request):
            calls.append((threading.get_ident(), request))
            entered.set()
            released.wait(3)
            return dict(saved=True, exports_updated=True, review_id=1)
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(review_ui.FindingReview, 'load_frames'), \
             patch.object(review_ui, 'submit', side_effect=submit):
            callbacks = []
            record = dict(database=str(Path(directory)/'missing.sqlite3'), path=str(Path(directory)/'video.mkv'),
                          video_id=1, second=1.0, date='1995-12-24', raw='24.12.1995', review_id=0)
            window = review_ui.FindingReview(root, record, 'en', lambda: callbacks.append(threading.get_ident()))
            try:
                window.info = dict(fps='25/1')
                window.inspected = {1.0}
                window.checked.select()
                window.evidence.insert('1.0', 'The camera stamp is partly unreadable.')
                started = time.monotonic()
                window.save()
                self.assertLess(time.monotonic()-started, .5)
                self.assertTrue(entered.wait(1))
                self.assertTrue(window.saving)
                self.assertEqual(window.save_button.cget('state'), 'disabled')
                window.close()
                self.assertTrue(window.winfo_exists())
                heartbeat = []
                root.after(1, lambda: heartbeat.append(True))
                root.update()
                time.sleep(.01)
                root.update()
                self.assertTrue(heartbeat, 'The UI event loop must remain responsive while DB save waits')
                released.set()
                deadline = time.monotonic()+3
                while window.winfo_exists() and time.monotonic()<deadline:
                    root.update()
                    time.sleep(.01)
                self.assertFalse(window.winfo_exists())
                self.assertEqual(callbacks, [owner])
                self.assertNotEqual(calls[0][0], owner)
                self.assertEqual(calls[0][1]['expected_review_id'], 0)
                self.assertEqual(calls[0][1]['camera_date'], record['date'])
            finally:
                released.set()
                dispose(root)

    def test_failed_async_review_preserves_the_form_and_reenables_controls(self):
        from vhs_studio.ui import review_ui
        root = app.ctk.CTk()
        root.withdraw()
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(review_ui.FindingReview, 'load_frames'), \
             patch.object(review_ui, 'submit', side_effect=ValueError('Review conflict: latest review id is 2.')), \
             patch.object(review_ui.messagebox, 'showerror') as report:
            record = dict(database=str(Path(directory)/'missing.sqlite3'), path=str(Path(directory)/'video.mkv'),
                          video_id=1, second=1.0, date='1995-12-24', raw='24.12.1995', review_id=1)
            window = review_ui.FindingReview(root, record, 'en', None)
            try:
                window.info = dict(fps='25/1')
                window.inspected = {1.0}
                window.decision.set('Corrected')
                window.sync_date()
                self.assertEqual(window.date.cget('state'), 'normal')
                window.checked.select()
                window.evidence.insert('1.0', 'Keep this unsaved rationale after a conflicting write.')
                window.save()
                self.assertEqual(window.date.cget('state'), 'disabled')
                deadline = time.monotonic()+3
                while window.saving and time.monotonic()<deadline:
                    root.update()
                    time.sleep(.01)
                self.assertFalse(window.saving)
                self.assertTrue(window.winfo_exists())
                self.assertEqual(window.save_button.cget('state'), 'normal')
                self.assertEqual(window.date.cget('state'), 'normal')
                self.assertIn('Keep this unsaved rationale', window.evidence.get('1.0', 'end'))
                self.assertIn('Review conflict', window.status.cget('text'))
                report.assert_called_once()
            finally:
                dispose(root)

    def test_model_selection_updates_plan_preview_and_saved_settings(self):
        from vhs_studio.ui.preview_ui import PreviewDialog
        with patch.object(app.preferences, 'load', return_value={}), patch.object(app.preferences, 'save'), \
             patch('vhs_studio.automation.register_instance'), patch.object(app.Studio, 'start_update_check'), \
             patch.object(app.Studio, 'focus_force'), tempfile.TemporaryDirectory() as directory:
            studio = app.Studio()
            try:
                studio.source.insert(0, directory)
                studio.output.insert(0, str(Path(directory)/'out'))
                menu = studio.upscale_model
                self.assertEqual(menu.get(), 'Auto')
                self.assertEqual(menu.cget('values'), ['Auto', 'OpenProteus', 'Real-ESRGAN'])
                self.assertIn('Immerkær', studio.upscale_tooltip.text)
                self.assertEqual(menu.cget('state'), 'disabled')
                studio.upscale.toggle()
                self.assertEqual(menu.cget('state'), 'normal')
                preview = SimpleNamespace(config_snapshot=studio.config())
                self.assertIn('Auto 2×', PreviewDialog.method_text(preview))
                studio.plan = [dict(name='test')]
                studio.geometry('980x620')
                studio.update()
                menu._canvas.focus_set()
                studio.update()
                canvas = studio.body._parent_canvas
                hint = studio.upscale_hint
                self.assertGreaterEqual(studio.upscale.winfo_rooty(), canvas.winfo_rooty())
                self.assertLessEqual(hint.winfo_rooty()+hint.winfo_height(), canvas.winfo_rooty()+canvas.winfo_height())
                menu._canvas.event_generate('<Down>')
                self.assertFalse(studio.plan)
                self.assertEqual(studio.config()['upscale_model'], 'OpenProteus')
                menu._clicked()
                try:
                    studio.update()
                    dropdown = menu.popup_options
                    dropdown.event_generate('<Motion>', x=12, y=dropdown.bbox(2)[1]+4)
                    studio.update()
                    self.assertIn('Real-ESRGAN', studio.upscale_hint.cget('text'))
                    self.assertIn('Mehrfaches', studio.upscale_tooltip.text)
                    self.assertEqual(menu.get(), 'OpenProteus')
                finally:
                    menu.close_popup()
                saved = studio.settings_snapshot()
                menu.set('Real-ESRGAN')
                studio.restore_settings(saved)
                studio.switch_language('en')
                self.assertEqual(menu.get(), 'OpenProteus')
                self.assertIn('OpenProteus 2×', PreviewDialog.method_text(preview, studio.config()))
                studio.restore_settings(dict(saved, upscale_model='unknown'))
                self.assertEqual(menu.get(), 'Auto')
            finally:
                dispose(studio)

    def test_small_visible_window_keeps_footer_and_horizontal_controls_reachable(self):
        with patch.object(app.preferences, 'load', return_value={}), \
             patch.object(app.preferences, 'save'), patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio, 'start_update_check'), patch.object(app.Studio, 'focus_force'):
            studio = app.Studio()
            try:
                studio.job_snapshots.close()
                studio.update()
                area = (app.ctypes.c_long * 4)()
                self.assertTrue(app.ctypes.windll.user32.SystemParametersInfoW(0x30, 0, area, 0))
                self.assertEqual(studio.winfo_width(), min(1200, area[2]-area[0]-32))
                self.assertEqual(studio.winfo_height(), min(880, area[3]-area[1]-32))
                self.assertGreaterEqual(studio.winfo_rooty(), area[1])
                self.assertLessEqual(studio.winfo_rooty()+studio.winfo_height(), area[3])
                studio.geometry('980x620+100+60')
                # A job bar must not collapse the notes page's scroll viewport.
                studio.job_bar.grid()
                studio.job_context.configure(text='Observed job\nDestination: local test')
                studio.deiconify()
                studio.update()
                self.assertEqual((studio.winfo_width(), studio.winfo_height()), (980, 620))
                left, top = studio.winfo_rootx(), studio.winfo_rooty()
                for name in ('source', 'output', 'deint', 'upscale', 'upscale_model', 'ocr', 'preview_button',
                             'plan_button', 'output_profile', 'ocr_options_button', 'settings_button'):
                    widget = getattr(studio, name)
                    self.assertGreaterEqual(widget.winfo_rootx(), left, name)
                    self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(), left+980, name)
                footer_y = studio.start_button.winfo_rooty()
                results_y = studio.tabs.winfo_rooty()
                for name in ('start_button', 'scan_button', 'pause_button', 'stop_button', 'status', 'detail'):
                    widget = getattr(studio, name)
                    self.assertGreaterEqual(widget.winfo_rooty(), top, name)
                    self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(), top+620, name)
                canvas = studio.body._parent_canvas
                self.assertLess(canvas.yview()[1], 1)
                canvas.yview_moveto(1)
                studio.update()
                self.assertEqual(studio.start_button.winfo_rooty(), footer_y)
                self.assertEqual(studio.tabs.winfo_rooty(), results_y)
                self.assertAlmostEqual(canvas.yview()[1], 1)
                # A keyboard focus jump into an offscreen entry reveals that entry.
                studio.ensure_focus_visible(SimpleNamespace(widget=studio.source))
                studio.update()
                self.assertGreaterEqual(studio.source.winfo_rooty(), canvas.winfo_rooty())
                self.assertLessEqual(studio.source.winfo_rooty()+studio.source.winfo_height(), canvas.winfo_rooty()+canvas.winfo_height())
                studio.source.focus_set()
                studio.update()
                self.assertIsNotNone(studio.focus_get())
                for language in ('de', 'en', 'es', 'zh'):
                    if studio.language != language:
                        studio.switch_language(language)
                    for tab in ('Dateien', 'Protokoll', 'Datumsfunde', 'Aufnahme-Notizen'):
                        studio.tabs.set(studio.t(tab))
                        studio.update()
                        active=studio.tabs.tab(studio.t(tab))
                        self.assertGreaterEqual(studio.tabs._segmented_button.winfo_rooty(),studio.tabs.winfo_rooty())
                        self.assertTrue(active.winfo_ismapped())
                        self.assertEqual(sum(frame.winfo_ismapped() for frame in studio.tabs._tab_dict.values()),1)
                        bounds=(active.winfo_rootx(),active.winfo_rooty(),active.winfo_width(),active.winfo_height())
                        if tab=='Dateien':
                            page_bounds=bounds
                        else:
                            self.assertEqual(bounds,page_bounds)
                        widgets = [studio.tabs]
                        if tab == 'Datumsfunde':
                            widgets += [studio.review_workspace.filter, studio.review_workspace.open_button]
                        elif tab == 'Aufnahme-Notizen':
                            widgets += [studio.tape_card.menu, studio.tape_card.marker_add, studio.tape_card.marker_title]
                        for widget in widgets:
                            if widget.winfo_ismapped():
                                self.assertGreaterEqual(widget.winfo_rootx(), left)
                                self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(), left+980, (language,tab,str(widget)))
                        self.assertLessEqual(studio.tabs.winfo_rooty()+studio.tabs.winfo_height(), footer_y)
            finally:
                dispose(studio)

    def test_compact_structure_language_profile_and_job_events(self):
        original = app.ctk.CTk.__init__
        def hidden(window, *args, **kwargs):
            original(window, *args, **kwargs)
            window.withdraw()
        with patch.object(app.ctk.CTk, '__init__', hidden), \
             patch.object(app.preferences, 'load', return_value={}), \
             patch.object(app.preferences, 'save') as saved, \
             patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio, 'start_update_check'), \
             patch.object(app.Studio, 'focus_force'):
            studio = app.Studio()
            try:
                studio.update_idletasks()
                self.assertEqual(studio.tk.call('wm', 'minsize', studio._w), (980, 620))
                self.assertEqual(studio.body.grid_info()['row'], 1)
                self.assertEqual(studio.start_button.master.master.grid_info()['row'], 2)
                self.assertEqual(studio.preview_button.cget('state'), 'disabled')
                self.assertEqual(studio.plan_button.cget('state'), 'disabled')
                studio.output_profile.set(studio.t('H.264 · 8 Bit'))
                studio.rate.set(1)
                studio.plan = [{'path': 'unchanged.mkv'}]
                studio.switch_language('en')
                self.assertEqual(studio.language, 'en')
                self.assertEqual(studio.rate_label.cget('text'), 'Scan frequency · 0.5 fps')
                self.assertEqual(studio.settings_snapshot()['output_profile'], 'compatible')
                studio.switch_language('de')
                self.assertEqual(studio.rate_label.cget('text'), 'Scan-Raster · 0,5 Bild/s')
                self.assertEqual(studio.plan, [{'path': 'unchanged.mkv'}])
                self.assertEqual(studio.settings_snapshot()['output_profile'], 'compatible')
                self.assertEqual(studio.tabs._name_list, ['Dateien', 'Protokoll', 'Datumsfunde', 'Aufnahme-Notizen'])
                studio.handle_event(dict(event='registered', job_id='isolated-test-job'))
                self.assertEqual(studio.active_job_id, 'isolated-test-job')
                studio.handle_event(dict(event='paused', next_index=1, remaining=2))
                self.assertTrue(studio.finished)
                self.assertIn('pausiert', studio.status.cget('text'))
                studio.proc = object()
                with patch('vhs_studio.jobs.local_jobs.signal', side_effect=ValueError('Job has already stopped.')):
                    studio.pause_after_video()
                self.assertIn('Pause nicht gesetzt', studio.status.cget('text'))
                studio.proc = None
                studio.handle_event(dict(event='warning', message='Metadata could not be moved; previous card is preserved.'))
                self.assertEqual(studio.tabs.get(), 'Protokoll')
                self.assertIn('Metadata could not be moved', studio.log.get('1.0', 'end'))
                studio.handle_event(dict(event='done', total=1, failed=0))
                self.assertIn('Hinweisen', studio.detail.cget('text'))
                self.assertEqual(saved.call_count, 2)
            finally:
                dispose(studio)


if __name__ == '__main__':
    unittest.main()
