"""Actual restoration progress using the unchanged Animation A VHS artwork."""
import math
import time
import tkinter as tk

import customtkinter as ctk
from vhs_studio.ui.cassette_art import BG, ACCENT, TEXT, draw_cassette, draw_band, activity_phase


class CanvasLayer:
    """Replay the original create_* calls by updating their existing item IDs."""
    def __init__(self, canvas):
        self.canvas, self.items, self.index = canvas, [], 0

    def begin(self):
        self.index = 0

    def finish(self):
        for _, item in self.items[self.index:]:
            self.canvas.itemconfigure(item, state='hidden')

    def __getattr__(self, name):
        if name not in ('create_polygon', 'create_rectangle', 'create_text', 'create_line', 'create_oval'):
            raise AttributeError(name)
        def draw(*coordinates, **options):
            if self.index == len(self.items):
                item = getattr(self.canvas, name)(*coordinates, **options)
                self.items.append((name, item))
            else:
                kind, item = self.items[self.index]
                if kind != name:
                    raise RuntimeError('The cassette drawing changed its item order.')
                self.canvas.coords(item, *coordinates)
                self.canvas.itemconfigure(item, state='normal', **options)
            self.index += 1
            return item
        return draw


class TapeProgress(ctk.CTkFrame):
    def __init__(self, parent, height=88, progress_color=ACCENT, fg_color=BG,
                 mode='determinate', **kwargs):
        if mode not in ('determinate', 'indeterminate'):
            raise ValueError('Unknown progress mode.')
        self._mode, self._value = mode, 0.0
        self._progress_color = progress_color
        self._running, self._timer = False, None
        self._elapsed = 0.0
        super().__init__(parent, height=height, fg_color=fg_color, **kwargs)
        self.pack_propagate(False)
        self._tape = tk.Canvas(self, height=height, highlightthickness=0)
        self._tape.pack(fill='both', expand=True)
        self._band_layer, self._cassette_layer = CanvasLayer(self._tape), CanvasLayer(self._tape)
        # Reserve both filled-band items even at zero, then hide them on replay.
        draw_band(self._band_layer, 48, 224, 44, 1)
        draw_cassette(self._cassette_layer, 48, 44, 0)
        self._body = self._cassette_layer.items[0][1]
        self._percent = self._tape.create_text(0, 0, anchor='e', fill=TEXT, font=('Consolas', 11))
        self._apply_background()
        self._tape.bind('<Configure>', lambda event: self._render())
        self._render()

    def _apply_background(self):
        background = self._fg_color if self._fg_color != 'transparent' else self._bg_color
        self._tape.configure(bg=self._apply_appearance_mode(background))

    def _render(self):
        width, height = max(180, self._tape.winfo_width()), max(64, self._tape.winfo_height())
        left, right, y = 48, max(49, width-112), height/2
        unknown = self._mode == 'indeterminate'
        progress, opacity, _ = activity_phase(self._elapsed) if unknown else (self._value, 1.0, False)
        self._band_layer.begin()
        tip = draw_band(self._band_layer, left, right, y, progress, opacity)
        self._band_layer.finish()
        self._cassette_layer.begin()
        angle = progress*math.tau*4 if unknown else self._elapsed*math.tau*.4
        draw_cassette(self._cassette_layer, tip, y, angle, opacity)
        self._cassette_layer.finish()
        self._tape.coords(self._percent, width-8, y)
        self._tape.itemconfigure(self._percent, text='…' if unknown else f'{self._value:.0%}')

    def set(self, value):
        value = float(value)
        if not math.isfinite(value):
            raise ValueError('Progress must be finite.')
        self._value = max(0.0, min(1.0, value))
        if self._value == 1:
            self.stop()
        self._render()

    def get(self):
        return self._value

    def configure(self, **kwargs):
        mode = kwargs.pop('mode', self._mode)
        if mode not in ('determinate', 'indeterminate'):
            raise ValueError('Unknown progress mode.')
        if mode != self._mode:
            self._elapsed = 0.0
        self._mode = mode
        if 'progress_color' in kwargs:
            self._progress_color = kwargs.pop('progress_color')
        super().configure(**kwargs)
        if hasattr(self, '_tape'):
            if self._mode == 'determinate' and self._value == 1:
                self.stop()
            self._apply_background()
            self._render()

    def cget(self, attribute):
        if attribute == 'mode':
            return self._mode
        if attribute == 'progress_color':
            return self._progress_color
        return super().cget(attribute)

    def start(self):
        if self._running or (self._mode == 'determinate' and self._value == 1):
            return
        self._running = True
        self._last_tick = time.monotonic()
        self._tick()

    def _tick(self):
        self._timer = None
        if not self._running:
            return
        now = time.monotonic()
        self._elapsed += min(.1, max(0, now-self._last_tick))
        self._last_tick = now
        self._render()
        self._timer = self.after(16, self._tick)

    def stop(self):
        self._running = False
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer = None

    def destroy(self):
        self.stop()
        super().destroy()
