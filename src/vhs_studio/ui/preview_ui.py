"""Short moving side-by-side comparison, decoded locally with existing FFmpeg."""
from fractions import Fraction
import json
from pathlib import Path
import queue
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox
import customtkinter as ctk
from PIL import Image
from vhs_studio.media.preview import PreviewSession, preview_options, sample_window, fit_frame_size
from vhs_studio.ui.ui_lifecycle import cancel_widget_timers

from vhs_studio.ui.ui_theme import BG, PANEL, TEXT, MUTED, ACCENT


def read_frame(stream, size):
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size-len(data))
        if not chunk:
            if data:
                raise ValueError('Incomplete preview frame.')
            return None
        data.extend(chunk)
    return bytes(data)


class VideoPlayer(ctk.CTkFrame):
    """A real paced video decoder; no still-image animation or external player."""
    def __init__(self, parent, language='de'):
        super().__init__(parent, fg_color=BG)
        self.de = language == 'de'
        self.label = ctk.CTkLabel(self, text='')
        self.label.pack(fill='both', expand=True)
        self.counter = ctk.CTkLabel(self, text='0:00', text_color=MUTED)
        self.counter.pack(anchor='e')
        self.process = None
        self.frames = None
        self.generation = 0
        self.playing = False
        self.after_id = None
        self.resize_after_id = None
        self.last_frame = None
        self.display_size = None
        self.label.bind('<Configure>', self._viewport_changed, add='+')

    def play(self, result):
        self.stop()
        from vhs_studio.runtime import runtime_components as runtime
        ffmpeg = runtime.asset('media', 'bin/ffmpeg.exe')
        width, height = result['width'], result['height']
        self.process = subprocess.Popen([str(ffmpeg), '-nostdin', '-v', 'error', '-re', '-i', result['path'],
            '-map', '0:v:0', '-an', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        process = self.process
        self.frames = queue.Queue(maxsize=3)
        frames = self.frames
        self.playing = True
        self.generation += 1
        generation = self.generation
        self.result = result
        self.frame_number = 0

        def decode():
            try:
                while generation == self.generation:
                    data = read_frame(process.stdout, width*height*3)
                    if data is None:
                        break
                    while generation == self.generation:
                        try:
                            frames.put(data, timeout=.1)
                            break
                        except queue.Full:
                            pass
            except (OSError, ValueError):
                pass
            finally:
                process.stdout.close()
                if process.poll() is None:
                    process.kill()
                process.wait()
        self.thread = threading.Thread(target=decode, daemon=True)
        self.thread.start()
        self._tick()

    def _tick(self):
        self.after_id = None
        if not self.playing:
            return
        try:
            data = self.frames.get_nowait()
            result = self.result
            img = Image.frombytes('RGB', (result['width'], result['height']), data)
            self.last_frame = img
            self._display_frame()
            self.frame_number += 1
            second = self.frame_number/float(Fraction(result['fps']))
            self.counter.configure(text=f'{second:04.1f} / {result["seconds"]:.1f} s')
        except queue.Empty:
            if self.process.poll() is not None:
                self.playing = False
                return
        self.after_id = self.after(10, self._tick)

    def _display_frame(self):
        if self.last_frame is None:
            return
        scale = self._get_widget_scaling()
        width = max(1, int(self.label.winfo_width() / scale))
        height = max(1, int(self.label.winfo_height() / scale))
        self.display_size = fit_frame_size(*self.last_frame.size, width, height)
        self.image = ctk.CTkImage(light_image=self.last_frame, dark_image=self.last_frame, size=self.display_size)
        self.label.configure(image=self.image)

    def _viewport_changed(self, event):
        if self.resize_after_id is not None:
            self.after_cancel(self.resize_after_id)
        self.resize_after_id = self.after(30, self._redraw_viewport)

    def _redraw_viewport(self):
        self.resize_after_id = None
        self._display_frame()

    def stop(self):
        self.playing = False
        self.generation += 1
        if self.after_id:
            self.after_cancel(self.after_id)
            self.after_id = None
        if self.process:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(timeout=5)
            self.process = None

    def destroy(self):
        self.stop()
        if self.resize_after_id is not None:
            self.after_cancel(self.resize_after_id)
            self.resize_after_id = None
        cancel_widget_timers(self)
        super().destroy()


class PreviewDialog(ctk.CTkToplevel):
    def __init__(self, parent, jobs, config, language='de', selected=0):
        super().__init__(parent)
        self.de = language == 'de'
        self.session = None
        self.config_snapshot = dict(config)
        self.jobs = jobs
        self.result = None
        self.offset = 0
        self._closing = False
        self.configure(fg_color=BG)
        self.title(self.words('Kurz ausprobieren', 'Try a short excerpt'))
        self.geometry('960x720')
        self.minsize(720, 560)
        self.transient(parent)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        ctk.CTkLabel(self, text=self.words('Ein kurzer Vergleich vor dem langen Lauf', 'A short comparison before the full run'),
            font=('Inter', 20, 'bold'), text_color=TEXT).grid(row=0, column=0, sticky='w', padx=24, pady=(20, 8))
        options = ctk.CTkFrame(self, fg_color=PANEL)
        options.grid(row=1, column=0, sticky='ew', padx=24, pady=8)
        options.grid_columnconfigure(0, weight=1)
        self.names = [f'{index+1}. {job["name"]}' for index, job in enumerate(jobs)]
        self.video = ctk.CTkOptionMenu(options, values=self.names, command=self.changed)
        self.video.set(self.names[selected])
        self.video.grid(row=0, column=0, columnspan=4, sticky='ew', padx=14, pady=12)
        ctk.CTkLabel(options, text=self.words('Startposition (Sekunden)', 'Start position (seconds)')).grid(row=1, column=0, sticky='w', padx=14, pady=(0, 12))
        self.start = ctk.CTkEntry(options, width=95)
        self.start.insert(0, '0')
        self.start.grid(row=1, column=1, padx=8, pady=(0, 12))
        self.duration = ctk.CTkOptionMenu(options, values=['10 s', '20 s'], width=95)
        self.duration.set('10 s')
        self.duration.grid(row=1, column=2, padx=8, pady=(0, 12))
        self.render_button = ctk.CTkButton(options, text=self.words('Vergleich erstellen', 'Create comparison'),
            command=self.render, fg_color=ACCENT, text_color=BG)
        self.render_button.grid(row=1, column=3, padx=14, pady=(0, 12))
        labels = ctk.CTkFrame(self, fg_color='transparent')
        labels.grid(row=2, column=0, sticky='ew', padx=24, pady=(8, 0))
        for col in (0, 1):
            labels.grid_columnconfigure(col, weight=1)
        ctk.CTkLabel(labels, text=self.words('Original · ohne Halbbildfilter', 'Original · no deinterlacing'), text_color=MUTED).grid(row=0, column=0)
        self.method_label = ctk.CTkLabel(labels, text=self.method_text(), text_color=ACCENT)
        self.method_label.grid(row=0, column=1)
        self.player = VideoPlayer(self, language)
        self.player.grid(row=3, column=0, sticky='nsew', padx=24, pady=6)
        self.status = ctk.CTkLabel(self, text=self.words('Wähle einen bewegten Ausschnitt. Beide Seiten laufen synchron, ohne Ton.', 'Choose an excerpt with motion. Both sides play in sync, without audio.'),
            wraplength=830, text_color=MUTED, justify='left')
        self.status.grid(row=4, column=0, sticky='w', padx=24)
        self.progress = ctk.CTkProgressBar(self, progress_color=ACCENT)
        self.progress.set(0)
        self.progress.grid(row=5, column=0, sticky='ew', padx=24, pady=10)
        buttons = ctk.CTkFrame(self, fg_color='transparent')
        buttons.grid(row=6, column=0, sticky='ew', padx=24, pady=(0, 18))
        self.play_button = ctk.CTkButton(buttons, text=self.words('Erneut abspielen', 'Replay'), command=self.play, state='disabled')
        self.play_button.pack(side='left')
        self.pause_button = ctk.CTkButton(buttons, text=self.words('Wiedergabe stoppen', 'Stop playback'), command=self.player.stop, state='disabled')
        self.pause_button.pack(side='left', padx=8)
        self.cancel_button = ctk.CTkButton(buttons, text=self.words('Abbrechen', 'Cancel'), command=self.cancel, state='disabled')
        self.cancel_button.pack(side='right')
        self.notice = ctk.CTkLabel(self, text=self.words('Nur temporäre Clips. Keine Archivablage, keine OCR-Datenbank. Beim Schließen werden die Clips gelöscht.', 'Temporary clips only. No archive publication or OCR database. Clips are deleted when this window closes.'),
            wraplength=830, text_color=MUTED, font=('Inter', 11))
        self.notice.grid(row=7, column=0, sticky='w', padx=24, pady=(0, 14))

    def words(self, de, en):
        return de if self.de else en

    def method_text(self):
        cfg = self.config_snapshot
        method = 'QTGMC' if cfg.get('replace') else cfg.get('method', '') if cfg.get('deinterlace') else ''
        return ' + '.join(x for x in (method, 'OpenProteus 2×' if cfg.get('upscale') else '') if x)

    def changed(self, value):
        self.start.delete(0, 'end')
        self.start.insert(0, '0')

    def render(self):
        try:
            job = self.jobs[self.names.index(self.video.get())]
            start = float(self.start.get().replace(',', '.'))
            duration = int(self.duration.get().split()[0])
            sample_window(job['seconds'], start, duration)
            self.player.stop()
            if self.session:
                self.session.cleanup()
            cfg = preview_options(self.config_snapshot, job)
            self.session = PreviewSession(job['input'], cfg, start, duration)
            self.offset = 0
            self.result = None
            self.method_label.configure(text=' + '.join(x for x in (
                'QTGMC' if job.get('replace') else cfg.get('method', '') if cfg.get('deinterlace') else '',
                'OpenProteus 2×' if cfg.get('upscale') else '') if x))
            for widget in (self.video, self.start, self.duration, self.render_button, self.play_button, self.pause_button):
                widget.configure(state='disabled')
            self.cancel_button.configure(state='normal')
            self.progress.set(0)
            self.status.configure(text=self.words('Temporärer Vergleich wird erstellt …', 'Creating a temporary comparison …'))
            self.after(150, self.poll)
        except Exception as exc:
            messagebox.showerror(self.title(), str(exc), parent=self)

    def poll(self):
        session = self.session
        if not session or not self.winfo_exists():
            return
        events = session.directory/'events.jsonl'
        try:
            with events.open(encoding='utf8') as stream:
                stream.seek(self.offset)
                while True:
                    line = stream.readline()
                    if not line or not line.endswith('\n'):
                        break
                    self.offset = stream.tell()
                    event = json.loads(line)
                    if event['event'] == 'progress':
                        self.progress.set(event['progress'])
                        self.status.configure(text=event['label'])
                    elif event['event'] == 'fatal':
                        self.status.configure(text=event['message'])
        except (OSError, ValueError):
            pass
        if session.poll() is None:
            self.after(150, self.poll)
            return
        self.cancel_button.configure(state='disabled')
        for widget in (self.video, self.start, self.duration, self.render_button):
            widget.configure(state='normal')
        if self._closing:
            self.destroy()
            return
        result_path = session.directory/'result.json'
        if result_path.exists() and not session.cancelled_at:
            self.result = json.loads(result_path.read_text('utf8'))
            self.progress.set(1)
            self.status.configure(text=self.words('Links: unveränderte Bildinhalte. Rechts: gewählte Restaurierung. Synchroner visueller Vergleich, ohne Ton.', 'Left: original image content. Right: selected restoration. Synchronized visual comparison, without audio.'))
            self.play_button.configure(state='normal')
            self.pause_button.configure(state='normal')
            self.play()
        elif session.cancelled_at:
            self.status.configure(text=self.words('Vorschau abgebrochen. Die Quelle wurde nicht verändert.', 'Preview cancelled. The source was not modified.'))
            session.cleanup()
            self.session = None
        elif session.process.returncode:
            try:
                error = (session.directory/'error.log').read_text('utf8', errors='replace')[-1200:]
            except OSError:
                error = self.words('Vorschau konnte nicht erstellt werden.', 'Could not create the preview.')
            self.status.configure(text=error)

    def play(self):
        if self.result:
            try:
                self.player.play(self.result)
            except Exception as exc:
                messagebox.showerror(self.title(), str(exc), parent=self)

    def cancel(self):
        if self.session:
            self.session.cancel()
            self.status.configure(text=self.words('Vorschau wird beendet …', 'Stopping the preview …'))
            self.cancel_button.configure(state='disabled')

    def close(self):
        self.player.stop()
        if self.session and self.session.process.poll() is None:
            self._closing = True
            self.cancel()
            self.withdraw()
        else:
            self.destroy()

    def destroy(self):
        self.player.stop()
        if self.session:
            self.session.cleanup()
            self.session = None
        from vhs_studio.ui.ui_lifecycle import cancel_widget_timers
        cancel_widget_timers(self)
        super().destroy()
