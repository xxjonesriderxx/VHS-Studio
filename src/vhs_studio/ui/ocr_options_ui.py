"""Explicit camera format/region settings with local frame and text previews."""
from pathlib import Path
import math
import queue
import threading
from tkinter import filedialog, messagebox, TclError

import customtkinter as ctk

from vhs_studio.i18n import translate
from vhs_studio.ocr.ocr_options import crop_rects, normalize, parsed_dates, profile_id
from vhs_studio.media import review_frames
from vhs_studio.ui.ui_lifecycle import cancel_widget_timers
from vhs_studio.ui.ui_controls import SettingsSlider


def open_options(parent, profile=None, language='de', on_apply=None, video=None):
    return OCROptions(parent, profile, language, on_apply, video)


class OCROptions(ctk.CTkToplevel):
    def __init__(self, parent, profile=None, language='de', on_apply=None, video=None):
        super().__init__(parent)
        self.language, self.on_apply, self.video = language, on_apply, str(video) if video else None
        self._poll_after, self._resize_after, self._preview_width = None, None, 0
        self.wrap_labels = []
        self.profile = normalize(profile)
        self._custom_edited, self._corners_edited = False, False
        self.frame, self.images, self.loading = None, {}, False
        self.ocr_loading = False
        self.results = queue.Queue()
        self.title(self.t('ocr_options.camera_date_display'))
        self.geometry('950x850')
        self.minsize(760, 620)
        self.transient(parent.winfo_toplevel())
        body = ctk.CTkScrollableFrame(self)
        self.body = body
        body.pack(fill='both', expand=True, padx=12, pady=12)
        body.grid_columnconfigure(1, weight=1)
        header = ctk.CTkLabel(body, text=self.t('ocr_options.choose_how_the_camera_date_is'),
                     wraplength=850, justify='left')
        header.grid(row=0, column=0, columnspan=3, sticky='w', pady=6)
        self.wrap_labels.append(header)
        self.formats = {self.t('ocr_options.day_month_year_24_12_1995'): 'dmy',
                        self.t('ocr_options.month_day_year_12_24_1995'): 'mdy',
                        self.t('ocr_options.named_month_dec_24_1995_24'): 'month_name'}
        self.years = {self.t('ocr_options.four_digit_years_only_1995'): None,
                      self.t('ocr_options.19001999_95_1995'): 'century1900',
                      self.t('ocr_options.20002099_05_2005'): 'century2000'}
        self.label(body, 1, 'ocr_options.date_format')
        self.format = ctk.CTkOptionMenu(body, values=list(self.formats), width=450, command=self.changed)
        self.format.set(next(label for label, value in self.formats.items() if value == self.profile['format']))
        self.format.grid(row=1, column=1, columnspan=2, sticky='ew', pady=4)
        self.label(body, 2, 'ocr_options.two_digit_years')
        self.year = ctk.CTkOptionMenu(body, values=list(self.years), width=450, command=self.changed)
        self.year.set(next(label for label, value in self.years.items() if value == self.profile['year_rule']))
        self.year.grid(row=2, column=1, columnspan=2, sticky='ew', pady=4)
        self.label(body, 3, 'ocr_options.does_the_stamp_show_95_instead', columnspan=3)
        self.modes = {self.t('ocr_options.four_corners_recommended'): 'corners',
                      self.t('ocr_options.top_and_bottom'): 'bands',
                      self.t('ocr_options.custom_area'): 'custom'}
        self.label(body, 4, 'ocr_options.where_is_the_date')
        self.region_mode = ctk.CTkOptionMenu(body, values=list(self.modes), width=450, command=self.changed)
        mode = self.profile.get('mode', 'custom' if self.profile['region'] is not None else 'bands')
        self.region_mode.set(next(label for label, value in self.modes.items() if value == mode))
        self.region_mode.grid(row=4, column=1, columnspan=2, sticky='ew', pady=4)
        self.area_explanation = ctk.CTkLabel(body, text='', justify='left', wraplength=850)
        self.area_explanation.grid(row=5, column=0, columnspan=3, sticky='w', pady=4)
        self.wrap_labels.append(self.area_explanation)
        controls = ctk.CTkFrame(body, fg_color='transparent')
        controls.grid(row=6, column=0, columnspan=3, sticky='ew')
        controls.grid_columnconfigure(0, weight=1)
        self.corner_controls = ctk.CTkFrame(controls, fg_color='transparent')
        self.corner_controls.grid(row=0, column=0, sticky='ew')
        self.corner_controls.grid_columnconfigure(1, weight=1)
        self.corner_sliders, self.corner_percents = {}, {}
        corner_size = self.profile.get('corners', dict(w=.4, h=.28))
        for row, (key, label_key) in enumerate([('w', 'ocr_options.width_of_each_corner'), ('h', 'ocr_options.height_of_each_corner')]):
            self.label(self.corner_controls, row, label_key)
            slider = SettingsSlider(self.corner_controls, from_=1, to=50, number_of_steps=49, command=self.corner_changed)
            slider.set(corner_size[key] * 100)
            slider.grid(row=row, column=1, sticky='ew', padx=8, pady=4)
            percent = ctk.CTkLabel(self.corner_controls, text='', width=60)
            percent.grid(row=row, column=2)
            self.corner_sliders[key], self.corner_percents[key] = slider, percent
        self.custom_controls = ctk.CTkFrame(controls, fg_color='transparent')
        self.custom_controls.grid(row=1, column=0, sticky='ew')
        self.custom_controls.grid_columnconfigure(1, weight=1)
        self.sliders, self.percent_labels = {}, {}
        region = self.profile['region'] or dict(x=0, y=.70, w=1, h=.30)
        for row, (key, label_key) in enumerate([('x', 'ocr_options.left'), ('y', 'ocr_options.top'),
                                            ('w', 'ocr_options.width'), ('h', 'ocr_options.height')]):
            self.label(self.custom_controls, row, label_key)
            slider = SettingsSlider(self.custom_controls, from_=0 if key in ('x', 'y') else 1, to=100,
                                   number_of_steps=100 if key in ('x', 'y') else 99,
                                   command=lambda value, name=key: self.slider_changed(name, value))
            slider.set(region[key] * 100)
            slider.grid(row=row, column=1, sticky='ew', padx=8, pady=4)
            percent = ctk.CTkLabel(self.custom_controls, text=f'{region[key]*100:.0f} %', width=60)
            percent.grid(row=row, column=2)
            self.sliders[key], self.percent_labels[key] = slider, percent
        ctk.CTkButton(body, text=self.t('ocr_options.load_local_frame'), command=self.load_frame).grid(row=9, column=0, sticky='w', pady=8)
        frame_position = ctk.CTkFrame(body, fg_color='transparent')
        frame_position.grid(row=9, column=1, columnspan=2, sticky='w')
        ctk.CTkLabel(frame_position, text=self.t('ocr_options.position_seconds')).pack(side='left', padx=(8, 10))
        self.second = ctk.CTkEntry(frame_position, width=95)
        self.second.insert(0, '1.0')
        self.second.pack(side='left')
        self.full_picture = ctk.CTkLabel(body, text=self.t('ocr_options.load_a_local_preview_when_needed'), width=680, height=210)
        self.full_picture.grid(row=10, column=0, columnspan=3, pady=4)
        self.crop_picture = ctk.CTkLabel(body, text='', height=100)
        self.crop_picture.grid(row=11, column=0, columnspan=3, pady=4)
        self.label(body, 12, 'ocr_options.try_the_date_format')
        self.test_text = ctk.CTkEntry(body, placeholder_text='24.12.1995 / DEC 24 95')
        self.test_text.grid(row=12, column=1, columnspan=2, sticky='ew', padx=8, pady=4)
        self.test_text.bind('<KeyRelease>', lambda _: self.changed())
        self.ocr_button = ctk.CTkButton(body, text=self.t('ocr_options.test_ocr_on_this_frame'),
                                       command=self.test_ocr, state='disabled')
        self.ocr_button.grid(row=13, column=0, columnspan=3, sticky='w', pady=6)
        self.parse_result = ctk.CTkLabel(body, text='', wraplength=850, justify='left')
        self.parse_result.grid(row=14, column=0, columnspan=3, sticky='w')
        self.status = ctk.CTkLabel(body, text='', wraplength=850, justify='left')
        self.status.grid(row=15, column=0, columnspan=3, sticky='w', pady=6)
        actions = ctk.CTkFrame(body, fg_color='transparent')
        actions.grid(row=16, column=0, columnspan=3, sticky='e', pady=8)
        ctk.CTkButton(actions, text=self.t('ocr_options.cancel'), command=self.destroy).pack(side='left', padx=8)
        self.apply_button = ctk.CTkButton(actions, text=self.t('ocr_options.apply_settings'), width=230, height=36, command=self.apply)
        self.apply_button.pack(side='left')
        self.changed()
        self.body.bind('<Configure>', self._body_resized, add='+')
        self._poll_after = self.after(120, self.poll)

    def t(self, key):
        return translate(self.language, key)

    def label(self, parent, row, key, **kwargs):
        label = ctk.CTkLabel(parent, text=self.t(key), justify='left', wraplength=850)
        label.grid(row=row, column=0, sticky='w', pady=4, **kwargs)
        self.wrap_labels.append(label)

    def current(self):
        mode = self.modes[self.region_mode.get()]
        region = {key: round(slider.get() / 100, 6) for key, slider in self.sliders.items()} if mode == 'custom' else None
        if mode == 'custom' and self.profile['region'] is not None and not self._custom_edited:
            region = self.profile['region']
        values = dict(region=region, format=self.formats[self.format.get()], year_rule=self.years[self.year.get()])
        if self.profile['version'] == 1 and mode != 'corners':
            return normalize(dict(values, version=1))
        values.update(version=2, mode=mode)
        if mode == 'corners':
            values['corners'] = (self.profile['corners'] if self.profile.get('mode') == 'corners' and not self._corners_edited else
                                 {key: round(slider.get() / 100, 6) for key, slider in self.corner_sliders.items()})
        return normalize(values)

    def corner_changed(self, *_):
        self._corners_edited = True
        self.changed()

    def slider_changed(self, key, value):
        self._custom_edited = True
        # Keep the rectangle within the frame while retaining the selected edge.
        if key in ('x', 'w'):
            first, size = 'x', 'w'
        else:
            first, size = 'y', 'h'
        if self.sliders[first].get() + self.sliders[size].get() > 100:
            if key == first:
                self.sliders[first].set(max(0, 100 - self.sliders[size].get()))
            else:
                self.sliders[size].set(max(1, 100 - self.sliders[first].get()))
        self.changed()

    def changed(self, *_):
        if not hasattr(self, 'status'):
            return
        mode = self.modes[self.region_mode.get()]
        enabled = mode == 'custom'
        if mode == 'corners':
            self.corner_controls.grid()
        else:
            self.corner_controls.grid_remove()
        if enabled:
            self.custom_controls.grid()
        else:
            self.custom_controls.grid_remove()
        for key, slider in self.sliders.items():
            slider.configure(state='normal' if enabled else 'disabled')
            self.percent_labels[key].configure(text=f'{slider.get():.0f} %')
        for key, slider in self.corner_sliders.items():
            self.corner_percents[key].configure(text=f'{slider.get():.0f} %')
        explanations = {
            'corners': self.t('ocr_options.sizes_apply_to_each_corner_at'),
            'bands': self.t('ocr_options.the_full_width_along_the_top'),
            'custom': self.t('ocr_options.read_one_area_you_choose_left')}
        self.area_explanation.configure(text=explanations[mode])
        try:
            profile = self.current()
            self.apply_button.configure(state='normal')
            text = self.test_text.get()
            dates = parsed_dates(text, profile)
            self.parse_result.configure(text=(self.t('ocr_options.the_date_is_read_as') + ', '.join(dates)) if dates else
                                        self.t('ocr_options.no_matching_date_check_the_format'))
            self.status.configure(text=self.t('ocr_options.a_changed_image_area_or_date'))
            self.render_preview(profile)
            self.ocr_button.configure(state='normal' if self.frame is not None and not self.loading and not self.ocr_loading else 'disabled')
        except ValueError as error:
            self.apply_button.configure(state='disabled')
            self.status.configure(text=str(error))

    def load_frame(self):
        # Keep a test reading bound to the displayed frame as well as the profile.
        if self.loading or self.ocr_loading:
            return
        video = self.video
        if not video or not Path(video).is_file():
            video = filedialog.askopenfilename(parent=self, title=self.t('ocr_options.choose_local_recording_for_preview'),
                                               filetypes=[('Video', '*.mkv *.mp4 *.avi *.mov *.mpg *.mpeg *.vob *.mts *.m2ts *.dv')])
        if not video:
            return
        try:
            second = float(self.second.get().replace(',', '.'))
            if second < 0 or not math.isfinite(second):
                raise ValueError(self.t('ocr_options.position_must_be_a_finite_number'))
        except ValueError as error:
            messagebox.showerror(self.t('ocr_options.frame_preview'), str(error), parent=self)
            return
        self.video, self.loading = str(video), True
        self.ocr_button.configure(state='disabled')
        self.status.configure(text=self.t('ocr_options.reading_a_local_frame'))
        def work():
            try:
                info = review_frames.inspect(video)
                if second >= info['duration']:
                    raise ValueError(self.t('ocr_options.position_is_outside_the_recording'))
                frame = review_frames.extract(video, second)
                self.results.put(('frame', frame, None, None))
            except Exception as error:
                self.results.put(('frame', None, str(error), None))
        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        self._poll_after = None
        try:
            while True:
                kind, payload, error, tested_profile = self.results.get_nowait()
                if kind == 'frame':
                    self.loading = False
                else:
                    self.ocr_loading = False
                if error:
                    self.status.configure(text=error)
                    self.ocr_button.configure(state='normal' if self.frame is not None else 'disabled')
                elif kind == 'frame':
                    self.frame = payload
                    self.changed()
                elif tested_profile != profile_id(self.current()):
                    self.changed()
                    self.status.configure(text=self.t('ocr_options.profile_changed_during_the_ocr_test'))
                else:
                    self.test_text.delete(0, 'end')
                    self.test_text.insert(0, ' | '.join(payload.splitlines()))
                    self.changed()
                    self.status.configure(text=self.t('ocr_options.windows_ocr_test_finished_raw_reading'))
        except queue.Empty:
            pass
        if self.winfo_exists():
            self._poll_after = self.after(120, self.poll)

    def destroy(self):
        for name in ('_poll_after', '_resize_after'):
            token = getattr(self, name, None)
            if token is not None:
                try:
                    self.after_cancel(token)
                except TclError:
                    pass
                setattr(self, name, None)
        cancel_widget_timers(self)
        super().destroy()

    def image_width(self):
        return max(100, min(820, self.body.winfo_width() - 8))

    def _body_resized(self, event):
        width = self.image_width()
        if width == self._preview_width:
            return
        self._preview_width = width
        if self._resize_after is not None:
            self.after_cancel(self._resize_after)
        self._resize_after = self.after(30, self._resize_preview)

    def _resize_preview(self):
        self._resize_after = None
        width = self.image_width()
        for label in self.wrap_labels + [self.status, self.parse_result, self.full_picture]:
            label.configure(wraplength=width)
        if self.frame is not None:
            self.render_preview(self.current())

    def render_preview(self, profile):
        if self.frame is None:
            return
        from PIL import Image, ImageDraw
        source = self.frame
        overview = source.copy()
        draw = ImageDraw.Draw(overview)
        rects = crop_rects(profile, source.width, source.height)
        crops = []
        for x, y, width, height in rects:
            draw.rectangle((x, y, x + width - 1, y + height - 1), outline='#69d8bd', width=5)
            crops.append(source.crop((x, y, x + width, y + height)))
        overview.thumbnail((self.image_width(), 280))
        self.images['full'] = ctk.CTkImage(overview, size=overview.size)
        self.full_picture.configure(text='', image=self.images['full'])
        if len(crops) == 4:
            # A readable contact sheet in the same corner order as the overlay;
            # the actual OCR input below stacks these exact four crops.
            tile_width, tile_height = crops[0].size
            combined = Image.new('RGB', (tile_width * 2, tile_height * 2))
            for index, image in enumerate(crops):
                combined.paste(image, ((index % 2) * tile_width, (index // 2) * tile_height))
        else:
            combined = Image.new('RGB', (max(image.width for image in crops), sum(image.height for image in crops)))
            offset = 0
            for image in crops:
                combined.paste(image, (0, offset))
                offset += image.height
        factor = min(self.image_width() / combined.width, (280 if len(crops) == 4 else 180) / combined.height)
        self.images['crop'] = ctk.CTkImage(combined, size=(max(1, round(combined.width * factor)), max(1, round(combined.height * factor))))
        self.crop_picture.configure(image=self.images['crop'], text='')

    def test_ocr(self):
        if self.frame is None or self.ocr_loading or self.loading:
            return
        profile = self.current()
        tested_profile = profile_id(profile)
        from PIL import Image
        crops = [self.frame.crop((x, y, x + width, y + height))
                 for x, y, width, height in crop_rects(profile, self.frame.width, self.frame.height)]
        image = Image.new('L', (max(crop.width for crop in crops), sum(crop.height for crop in crops)))
        offset = 0
        for crop in crops:
            image.paste(crop.convert('L'), (0, offset))
            offset += crop.height
        self.ocr_loading = True
        self.ocr_button.configure(state='disabled')
        self.status.configure(text=self.t('ocr_options.windows_ocr_is_reading_the_selected'))
        def work():
            try:
                text = recognize(image)
                self.results.put(('ocr', text, None, tested_profile))
            except Exception as error:
                self.results.put(('ocr', None, str(error), tested_profile))
        threading.Thread(target=work, daemon=True).start()

    def apply(self):
        try:
            profile = self.current()
            if self.on_apply:
                self.on_apply(profile)
            self.destroy()
        except ValueError as error:
            messagebox.showerror(self.t('ocr_options.ocr_profile'), str(error), parent=self)


def recognize(image):
    """One explicitly requested in-memory Windows OCR read, with no write-back."""
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter
    from winrt.windows.media.ocr import OcrEngine
    from vhs_studio.ocr.windows_ocr import wait_result
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError('Windows OCR is unavailable. Check the installed recognition languages.')
    image = image.convert('L')
    writer = DataWriter()
    writer.write_bytes(image.tobytes())
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.GRAY8, image.width, image.height)
    try:
        result = wait_result(engine.recognize_async(bitmap), timeout=20)
        return result.text
    finally:
        bitmap.close()
        writer.close()
