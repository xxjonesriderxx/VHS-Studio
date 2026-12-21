"""First-use help is local, optional, bilingual and preserves processing choices."""
import unittest
import time
import tempfile
from pathlib import Path
from types import SimpleNamespace
from io import BytesIO
from unittest.mock import patch

try:
    from vhs_studio import app
except ModuleNotFoundError as error:
    if error.name in ('customtkinter','PIL','psutil'):
        raise unittest.SkipTest('Install the app dependencies to check the GUI.') from error
    raise
from vhs_studio.ui.ui_guidance import Guidance
from tests.test_product_ui import dispose


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class GuidanceUi(unittest.TestCase):
    def setUp(self):
        language=patch.object(app.preferences,'system_language',return_value='de')
        language.start();self.addCleanup(language.stop)

    def test_formats_are_ordered_with_explicit_hevc_default_and_saved_av1(self):
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.update()
            try:
                self.assertEqual(ui.output_profile.cget('values'),[ui.t(v) for v in app.OUTPUT_PROFILES.values()])
                self.assertEqual(ui.settings_snapshot()['output_profile'],'restoration')
                ui.output_profile.set(ui.t(app.OUTPUT_PROFILES['av1']))
                saved=ui.settings_snapshot()
                self.assertEqual(saved['output_profile'],'av1')
                ui.switch_language();ui.update()
                self.assertEqual(ui.settings_snapshot()['output_profile'],'av1')
                ui.restore_settings(saved)
                self.assertEqual(ui.settings_snapshot()['output_profile'],'av1')
            finally:dispose(ui)

    def test_mouse_focus_and_ocr_open_preserve_sidebar_scroll(self):
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.geometry('980x620');ui.update()
            try:
                canvas=ui.body._parent_canvas
                ui.source._entry.focus_force();ui.update()
                canvas.yview_moveto(.6);ui.update()
                expected=canvas.yview()
                ui.ocr_hint._label.event_generate('<ButtonPress-1>')
                ui.ocr_hint._label.event_generate('<ButtonRelease-1>')
                # Windows may return focus to the previously focused, now hidden entry.
                ui.source._entry.event_generate('<FocusIn>');ui.update()
                self.assertEqual(canvas.yview(),expected)
                ui.ocr_options_button.invoke();ui.update()
                self.assertEqual(canvas.yview(),expected)
                dialog=next(w for w in ui.winfo_children() if isinstance(w,app.ctk.CTkToplevel))
                dialog.destroy();ui.source._entry.event_generate('<FocusIn>');ui.update()
                self.assertEqual(canvas.yview(),expected)
            finally:dispose(ui)

    def test_tab_navigation_still_reveals_offscreen_fields(self):
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.geometry('980x620');ui.update()
            try:
                canvas=ui.body._parent_canvas
                ui.source._entry.focus_force();ui.update()
                for sequence in ('<KeyPress-Tab>','<Shift-KeyPress-Tab>'):
                    canvas.yview_moveto(.6);ui.update()
                    ui.focus_get().event_generate(sequence);ui.update()
                    focused=ui.focus_get()
                    self.assertLess(canvas.yview()[0],.6)
                    self.assertGreaterEqual(focused.winfo_rooty(),canvas.winfo_rooty())
                    self.assertLessEqual(focused.winfo_rooty()+focused.winfo_height(),
                                         canvas.winfo_rooty()+canvas.winfo_height())
                style=app.ttk.Style()
                for state,color in (('active',app.EDGE),('pressed',app.SELECTED)):
                    self.assertEqual(style.lookup('VHS.Treeview.Heading','background',(state,)),color)
                    self.assertEqual(style.lookup('VHS.Treeview.Heading','foreground',(state,)),app.TEXT)
            finally:dispose(ui)

    def test_dialog_return_preserves_current_scroll_and_jobs_use_dark_table(self):
        from vhs_studio.ui.local_jobs_ui import open_jobs
        from vhs_studio.ui.ocr_options_ui import open_options
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.geometry('980x620');ui.update()
            try:
                ui.body._parent_canvas.yview_moveto(.6);ui.update()
                expected=ui.body._parent_canvas.yview()[0]
                dialog=open_options(ui,{},'de',lambda profile:None);ui.update()
                ui.update_idletasks()
                self.assertAlmostEqual(ui.body._parent_canvas.yview()[0],expected,places=2)
                self.assertAlmostEqual(dialog.winfo_rootx()+dialog.winfo_width()/2,
                                       ui.winfo_rootx()+ui.winfo_width()/2,delta=12)
                # A modeless dialog must still allow intentional keyboard navigation.
                ui.ensure_focus_visible(SimpleNamespace(widget=ui.source));ui.update()
                self.assertLess(ui.body._parent_canvas.yview()[0],expected)
                ui.body._parent_canvas.yview_moveto(.7);ui.update()
                expected=ui.body._parent_canvas.yview()[0]
                dialog.destroy()
                ui.source._entry.event_generate('<FocusIn>')
                deadline=time.monotonic()+.15
                while time.monotonic()<deadline:ui.update();time.sleep(.01)
                self.assertAlmostEqual(ui.body._parent_canvas.yview()[0],expected,places=2)
                jobs=open_jobs(ui,'de');ui.update()
                tree=next(w for w in descendants(jobs) if isinstance(w,app.ttk.Treeview))
                self.assertEqual(tree.cget('style'),'VHS.Treeview')
                self.assertEqual(app.ttk.Style().lookup(tree.cget('style'),'background'),app.BG)
                jobs.destroy()
            finally:dispose(ui)

    def test_system_language_and_explicit_override_are_selected_in_settings(self):
        with patch.object(app.preferences,'load',return_value={'language_choice':'system','language':'de','guidance_enabled':False}), \
             patch.object(app.preferences,'system_language',return_value='en'), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.update()
            try:
                self.assertEqual(ui.language,'en')
                self.assertEqual(ui.language_choice,'system')
                self.assertFalse(hasattr(ui,'language_button'))
                ui.plan=[dict(input='fixture.mkv')]
                ui.show_settings();ui.update()
                dialog=[w for w in ui.winfo_children() if isinstance(w,app.ctk.CTkToplevel)][0]
                menu=next(w for w in descendants(dialog) if isinstance(w,app.ctk.CTkOptionMenu))
                self.assertEqual(menu.get(),'Windows display language')
                self.assertTrue(menu._text_label.cget('image'))
                self.assertIn('Español', menu.cget('values'))
                self.assertIn('简体中文', menu.cget('values'))
                for index in range(len(menu.cget('values'))):
                    self.assertTrue(menu._dropdown_menu.entrycget(index,'image'))
                menu.cget('command')('Deutsch');ui.update()
                self.assertEqual(ui.language,'de')
                self.assertEqual(ui.settings_snapshot()['language_choice'],'de')
                self.assertEqual(ui.plan,[dict(input='fixture.mkv')])
                self.assertFalse(dialog.winfo_exists())
                dialog=[w for w in ui.winfo_children() if isinstance(w,app.ctk.CTkToplevel)][0]
                menu=next(w for w in descendants(dialog) if isinstance(w,app.ctk.CTkOptionMenu))
                self.assertEqual(menu.get(),'Deutsch')
                for name, code, decimal in (('Español', 'es', '0,5'), ('简体中文', 'zh', '0.5')):
                    ui.rate.set(1)
                    menu.cget('command')(name);ui.update()
                    self.assertEqual(ui.language, code)
                    self.assertEqual(ui.settings_snapshot()['language_choice'], code)
                    self.assertEqual(ui.plan,[dict(input='fixture.mkv')])
                    self.assertIn(decimal, ui.rate_label.cget('text'))
                    dialog=next(w for w in ui.winfo_children() if isinstance(w,app.ctk.CTkToplevel))
                    menu=next(w for w in descendants(dialog) if isinstance(w,app.ctk.CTkOptionMenu))
                    self.assertEqual(menu.get(), name)
                    self.assertTrue(menu._text_label.cget('image'))
                menu.cget('command')(ui.t('ui.windows_display_language'));ui.update()
                self.assertEqual(ui.language,'en')
                self.assertEqual(ui.settings_snapshot()['language_choice'],'system')
                self.assertEqual(ui.plan,[dict(input='fixture.mkv')])
            finally:dispose(ui)

    def test_manual_update_queues_until_the_current_job_finishes(self):
        from vhs_studio.runtime import app_updates

        with patch.object(app.preferences, 'load', return_value={'language_choice':'en', 'guidance_enabled':False}), \
             patch.object(app.preferences, 'save'), patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio, 'focus_force'), patch.object(app.Studio, 'updates_supported', return_value=True), \
             patch.dict(app.os.environ, {'VHS_STUDIO_OFFLINE':'0'}), \
             patch.object(app_updates, 'latest', return_value={'version':'2027-01-01'}), \
             patch.object(app_updates, 'stage', return_value=Path('update.exe')), \
             patch.object(app_updates, 'other_instances', return_value=False), \
             patch.object(app_updates, 'needs_elevation', return_value=True), \
             patch.object(app.messagebox, 'askyesno', return_value=True) as confirm, \
             patch.object(app_updates, 'launch_helper', return_value='cancelled') as launch:
            ui = app.Studio()
            try:
                ui.show_settings()
                ui.update()
                self.assertEqual(ui.settings_update_button.cget('text'), 'Check for updates')
                with patch.object(ui, 'jobs_block_update', return_value=True):
                    ui.settings_update_button.invoke()
                    deadline = time.monotonic() + 3
                    while ui.update_result[0] != 'ready' and time.monotonic() < deadline:
                        ui.update()
                        time.sleep(.01)
                    ui.update()
                    self.assertEqual(ui.update_result, ('ready', Path('update.exe')))
                    self.assertEqual(ui.settings_update_button.cget('text'), 'Check for updates')
                    self.assertEqual(ui.settings_update_button.cget('state'), 'disabled')
                    confirm.assert_called_once()
                    launch.assert_not_called()
                ui.observed_records = []
                ui.schedule_update_poll(0)
                ui.update()
                self.assertEqual(confirm.call_count, 2)
                self.assertIn('2027-01-01', confirm.call_args.args[1])
                launch.assert_called_once()
                self.assertTrue(launch.call_args.kwargs['elevate'])
                self.assertTrue(ui.winfo_exists())
                self.assertEqual(ui.settings_update_label.cget('text'), 'Update deferred')
            finally:
                dispose(ui)

    def test_ocr_fifty_percent_settings_and_apply_label_fit(self):
        from vhs_studio.ui.ocr_options_ui import open_options
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();saved=[]
            try:
                dialog=open_options(ui,on_apply=saved.append)
                dialog.geometry('760x620');ui.update()
                for slider in dialog.corner_sliders.values():
                    self.assertEqual(slider.cget('to'),50)
                    slider.set(50)
                    slider._canvas.event_generate('<MouseWheel>',delta=-120)
                    self.assertEqual(slider.get(),50)
                dialog.corner_changed();ui.update()
                text_width=dialog.apply_button.cget('font').measure(dialog.apply_button.cget('text'))
                self.assertGreater(dialog.apply_button.cget('width'),text_width+24)
                dialog.apply()
                self.assertEqual(saved[0]['corners'],dict(w=.5,h=.5))
            finally:dispose(ui)

    def test_update_hands_off_registered_bootstrap_job(self):
        from vhs_studio.runtime import app_updates

        job_id = 'a'*32
        record = dict(id=job_id, running=True, live_update=True)
        with (patch.object(app.preferences, 'load', return_value={'guidance_enabled':False}),
              patch.object(app.preferences, 'save'), patch('vhs_studio.automation.register_instance'),
              patch.object(app.Studio, 'focus_force'),
              patch.dict(app.os.environ, {'VHS_STUDIO_BOOTSTRAP':'1'}),
              patch('vhs_studio.jobs.local_jobs.list_recent', return_value=[record]),
              patch.object(app_updates, 'other_instances', return_value=False),
              patch.object(app_updates, 'needs_elevation', return_value=False),
              patch.object(app_updates, 'launch_helper', return_value='started') as launch):
            ui = app.Studio()
            try:
                ui.proc = object()
                self.assertTrue(ui.jobs_block_update(refresh_jobs=True))
                ui.active_job_id = job_id
                ui.observed_records = [record]
                self.assertFalse(ui.jobs_block_update(refresh_jobs=True))
                ui.scanning = True
                self.assertTrue(ui.jobs_block_update(refresh_jobs=True))
                ui.scanning = False
                ui.update_info = dict(version='2027-01-01')
                ui.update_result = ('ready', Path('staged.exe'))
                with patch.object(ui, 'destroy') as destroy:
                    ui.poll_update()
                self.assertEqual(launch.call_args.kwargs['restart_args'], ['--observe-job', job_id])
                self.assertTrue(launch.call_args.kwargs['can_apply']())
                destroy.assert_called_once()
                self.assertIsNotNone(ui.proc)
            finally:
                ui.proc = None
                dispose(ui)

    def test_main_and_dialog_use_cassette_icon(self):
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.update()
            try:
                self.assertTrue(ui.app_icon_path.is_file())
                from PIL import Image
                from vhs_studio.ui.icon import ico_bytes
                expected=Image.open(BytesIO(ico_bytes())).convert('RGBA')
                self.assertEqual(ui.cassette_icon.cget('dark_image').tobytes(),expected.tobytes())
                self.assertEqual(ui.empty_cassette.cget('dark_image').tobytes(),expected.tobytes())
                self.assertTrue(ui._iconbitmap_method_called)
                ui.help();ui.update()
                dialog=[w for w in ui.winfo_children() if isinstance(w,app.ctk.CTkToplevel)][0]
                self.assertEqual(dialog._vhs_icon_path,str(ui.app_icon_path))
                self.assertTrue(dialog._iconbitmap_method_called)
                import ctypes
                name=ctypes.c_wchar_p()
                result=ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(name))
                self.assertEqual(result,0)
                self.assertEqual(name.value,'VHSStudio.Portable')
                ctypes.windll.ole32.CoTaskMemFree(name)
            finally:dispose(ui)

    def test_first_use_switch_language_dismiss_disable_and_replay(self):
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.geometry('980x620');ui.update()
            try:
                self.assertFalse(ui.guidance.show('notes'))
                ui.guidance.enabled=True
                self.assertTrue(ui.guidance.show('notes'))
                ui.update()
                old=ui.guidance.active
                self.assertTrue(old.winfo_ismapped())
                self.assertLessEqual(old.winfo_width(),ui.winfo_width())
                ui.switch_language();ui.update()
                card=ui.guidance.active
                self.assertIsNot(card,old)
                labels=[w.cget('text') for w in descendants(card) if isinstance(w,app.ctk.CTkLabel)]
                self.assertIn('A reference for later viewing',labels)
                [w for w in descendants(card) if isinstance(w,app.ctk.CTkButton)][0].invoke()
                self.assertIn('notes',ui.guidance.seen)
                self.assertFalse(ui.guidance.show('notes'))
                ui.help();ui.update()
                dialog=[w for w in ui.winfo_children() if isinstance(w,app.ctk.CTkToplevel)][0]
                checkbox=[w for w in descendants(dialog) if isinstance(w,app.ctk.CTkCheckBox)][0]
                checkbox.toggle()
                self.assertFalse(ui.guidance.enabled)
                saved=ui.settings_snapshot()
                self.assertFalse(Guidance(ui,saved).enabled)
                replay=[w for w in descendants(dialog) if isinstance(w,app.ctk.CTkButton) and w.cget('text')=='Show introduction again'][0]
                replay.invoke()
                self.assertTrue(ui.guidance.enabled)
                self.assertFalse(ui.guidance.seen)
            finally:dispose(ui)

    def test_choices_are_distinct_and_checkbox_outlines_visible(self):
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.deiconify();ui.attributes('-topmost',True);ui.update()
            try:
                self.assertEqual(ui.method.cget('fg_color'),'transparent')
                for value in ('BWDIF','QTGMC'):
                    button=ui.method.buttons[value]
                    ui.ensure_focus_visible(SimpleNamespace(widget=button));ui.update()
                    for fraction in (.15,.5,.85):
                        x=button.winfo_rootx()+round(button.winfo_width()*fraction)
                        y=button.winfo_rooty()+button.winfo_height()//2
                        target=ui.winfo_containing(x,y)
                        target.event_generate('<Enter>')
                        target.event_generate('<ButtonPress-1>',x=x-target.winfo_rootx(),y=y-target.winfo_rooty())
                        target.event_generate('<ButtonRelease-1>',x=x-target.winfo_rootx(),y=y-target.winfo_rooty())
                        ui.update()
                        self.assertEqual(ui.method.get(),value)
                button=ui.method.buttons['BWDIF']
                button._canvas.focus_force();ui.update()
                self.assertEqual(button.cget('border_color'),app.TEXT)
                button._canvas.event_generate('<Return>');ui.update()
                self.assertEqual(ui.method.get(),'BWDIF')
                ui.method.configure(state='disabled')
                ui.method.choose('QTGMC')
                self.assertEqual(ui.method.get(),'BWDIF')
                for checkbox in (ui.replace,ui.recursive):
                    self.assertGreaterEqual(checkbox.cget('border_width'),2)
                    self.assertEqual(checkbox.cget('border_color'),app.MUTED)
                self.assertTrue(any(t.widget is ui.output_profile and 'H.265' in t.text for t in ui.tooltips))
            finally:dispose(ui)

    def test_settings_keep_app_preferences_separate_and_modes_migrate(self):
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False,'cpu':2,'limit':'0'}), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.update()
            try:
                self.assertEqual(ui.work_mode(),'full')
                self.assertEqual(ui.settings_snapshot()['limit'],'0')
                self.assertEqual(len(ui.cpu.cget('values')),2)
                ui.plan=[dict(input='fixture.mkv')]
                ui.cpu.set(ui.t('Nebenbei'));ui.policy_changed()
                self.assertEqual(ui.plan,[dict(input='fixture.mkv')])
                self.assertEqual(ui.settings_snapshot()['cpu_mode'],'background')
                self.assertNotIn('cpu',ui.settings_snapshot())
                ui.show_settings();ui.update()
                dialog=[w for w in ui.winfo_children() if isinstance(w,app.ctk.CTkToplevel)][0]
                dialog.geometry('620x540');ui.update()
                controls=[w for w in descendants(dialog) if isinstance(w,app.ctk.CTkCheckBox)]
                self.assertEqual(len(controls),2)
                old=ui.notifications.get();controls[0].toggle()
                self.assertNotEqual(ui.notifications.get(),old)
                for control in controls:
                    self.assertGreaterEqual(control.cget('border_width'),2)
                dialog.destroy()
                self.assertEqual(ui.plan,[dict(input='fixture.mkv')])
                ui.scope.set(ui.t('Anzahl begrenzen'));ui.scope_changed()
                ui.update()
                self.assertTrue(ui.limit.winfo_ismapped())
                with tempfile.TemporaryDirectory() as folder:
                    ui.source.insert(0,folder)
                    ui.output.insert(0,str(Path(folder)/'output'))
                    ui.limit.delete(0,'end');ui.limit.insert(0,'0')
                    with self.assertRaisesRegex(ValueError,'Mindestens'):
                        ui.config()
                ui.switch_language();ui.update()
                self.assertEqual(ui.scope.get(),'Limit the number')
                self.assertEqual(ui.work_mode(),'background')
            finally:dispose(ui)

    def test_scroll_over_scan_slider_preserves_rate_and_prepared_queue(self):
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('vhs_studio.automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.update()
            try:
                canvas=ui.body._parent_canvas
                for enabled in (True,False):
                    ui.ocr.select() if enabled else ui.ocr.deselect()
                    ui.sync_controls()
                    ui.plan=[{'input':'test.mkv'}]
                    canvas.yview_moveto(.25);ui.update()
                    before=canvas.yview()[0]
                    rate=ui.rate.get()
                    with patch.object(ui.body,'scroll_view',wraps=ui.body.scroll_view) as scroll:
                        for _ in range(12):
                            ui.rate._canvas.event_generate('<MouseWheel>',delta=-120)
                        self.assertIsNotNone(ui.body._wheel_after)
                        time.sleep(.025);ui.update()
                        self.assertEqual(scroll.call_count,1)
                    self.assertGreater(canvas.yview()[0],before)
                    self.assertEqual(ui.rate.get(),rate)
                    self.assertEqual(ui.plan,[{'input':'test.mkv'}])
                    self.assertIsNone(ui.body._wheel_after)
            finally:dispose(ui)


if __name__=='__main__':unittest.main()
