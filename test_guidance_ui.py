"""First-use help is local, optional, bilingual and preserves processing choices."""
import unittest
import time
from io import BytesIO
from unittest.mock import patch

import app
from ui_guidance import Guidance
from test_product_ui import dispose


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class GuidanceUi(unittest.TestCase):
    def test_ocr_fifty_percent_settings_and_apply_label_fit(self):
        from ocr_options_ui import open_options
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('automation.register_instance'), \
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

    def test_main_and_dialog_use_cassette_icon(self):
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.update()
            try:
                self.assertTrue(ui.app_icon_path.is_file())
                from PIL import Image
                from icon import ico_bytes
                expected=Image.open(BytesIO(ico_bytes((256,)))).convert('RGBA')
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
             patch.object(app.preferences,'save'),patch('automation.register_instance'), \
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
             patch.object(app.preferences,'save'),patch('automation.register_instance'), \
             patch.object(app.Studio,'start_update_check'),patch.object(app.Studio,'focus_force'):
            ui=app.Studio();ui.update()
            try:
                self.assertEqual(ui.method.cget('fg_color'),'transparent')
                for value in ('BWDIF','QTGMC'):
                    button=ui.method.buttons[value]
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
                for checkbox in (ui.replace,ui.recursive,ui.notifications):
                    self.assertGreaterEqual(checkbox.cget('border_width'),2)
                    self.assertEqual(checkbox.cget('border_color'),app.MUTED)
                self.assertTrue(any(t.widget is ui.output_profile and 'H.265' in t.text for t in ui.tooltips))
            finally:dispose(ui)

    def test_scroll_over_scan_slider_preserves_rate_and_prepared_queue(self):
        with patch.object(app.preferences,'load',return_value={'guidance_enabled':False}), \
             patch.object(app.preferences,'save'),patch('automation.register_instance'), \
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
