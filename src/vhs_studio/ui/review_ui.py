"""Local, bilingual finding review and family cards; no cloud or group approvals."""
from contextlib import closing
from pathlib import Path
import queue
import sqlite3
from vhs_studio.data.archive_layout import sqlite_read_uri
import threading
from tkinter import filedialog, messagebox, ttk, TclError

import customtkinter as ctk
from vhs_studio.data import archive_layout
from vhs_studio.ocr.findings import finding_key, group_matches, read_findings, read_workspace, source_current, temporal_groups, visible_members
from vhs_studio.data import library_store
from vhs_studio.media import review_frames
from vhs_studio.ocr.review_store import submit
from vhs_studio.ui.ui_lifecycle import cancel_widget_timers


def tr(language, german, english):
    return german if language == 'de' else english


def clock(second):
    return library_store.timestamp(second)


class ReviewWorkspace(ctk.CTkFrame):
    def __init__(self, parent, language, output_getter, on_saved=None):
        super().__init__(parent, fg_color='transparent')
        self.language, self.output_getter, self.on_saved = language, output_getter, on_saved
        self.rows, self.records = [], {}
        from vhs_studio.jobs.local_jobs import JobSnapshotReader
        self.reader=JobSnapshotReader()
        self.reading=False
        self.read_timer=None
        self.requested_output=None
        self.workspace_state='no_output'
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        bar = ctk.CTkFrame(self, fg_color='transparent')
        bar.grid(row=0, column=0, sticky='ew', pady=(0, 6))
        self.grouped = ctk.CTkSwitch(bar, text='', command=self.render)
        self.grouped.select()
        self.grouped.grid(row=0, column=0, sticky='w', pady=(0, 8))
        self.filter = ctk.CTkOptionMenu(bar, width=210, command=lambda _: self.render())
        self.filter.grid(row=1, column=0, sticky='w')
        self.open_button = ctk.CTkButton(bar, text='', width=145, command=self.open_selected)
        self.open_button.grid(row=1, column=1, sticky='e', padx=(8, 0))
        self.data_source=ctk.CTkLabel(bar,text='',anchor='w',justify='left',wraplength=800,text_color='#b0aca4')
        self.data_source.grid(row=2,column=0,columnspan=2,sticky='ew',pady=(8,0))
        bar.grid_columnconfigure(0, weight=1)
        table = ctk.CTkFrame(self, fg_color='transparent')
        table.grid(row=1, column=0, sticky='nsew')
        table.grid_rowconfigure(0, weight=1)
        table.grid_columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(table, columns=('time', 'date', 'confirmed', 'review'),
                                show='tree headings', style='VHS.Treeview', selectmode='browse', height=8)
        self.tree.grid(row=0, column=0, sticky='nsew')
        vertical = ttk.Scrollbar(table, orient='vertical', command=self.tree.yview)
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal = ttk.Scrollbar(table, orient='horizontal', command=self.tree.xview)
        horizontal.grid(row=1, column=0, sticky='ew')
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.column('#0', width=230, minwidth=130)
        for key, width in [('time', 190), ('date', 110), ('confirmed', 110), ('review', 180)]:
            self.tree.column(key, width=width, minwidth=80)
        self.tree.bind('<Double-1>', self._double_click)
        self.tree.bind('<Return>', lambda _: self.open_selected())
        self.notice = ctk.CTkLabel(self, text='', anchor='w', justify='left', wraplength=840)
        self.notice.grid(row=2, column=0, sticky='ew', pady=(4, 0))
        self.bind('<Configure>', lambda event:self.resize_labels(), add='+')
        self.set_language(language)

    def t(self, de, en):
        return tr(self.language, de, en)

    def set_language(self, language):
        previous = getattr(self, 'filter_codes', {}).get(self.filter.get(), 'all')
        self.language = language
        labels = [self.t('Alle Funde', 'All findings'), self.t('Ungeprüft', 'Unreviewed'),
                  self.t('Unklar', 'Uncertain'), self.t('Datumswechsel', 'Date changes'),
                  self.t('Widerspruch / Korrektur', 'Conflict / correction')]
        self.filter_codes = dict(zip(labels, ('all', 'unreviewed', 'uncertain', 'changes', 'conflicts')))
        self.filter.configure(values=labels)
        self.filter.set(next(label for label, code in self.filter_codes.items() if code == previous))
        self.grouped.configure(text=self.t('Zeitlich gruppieren', 'Group by time'))
        self.open_button.configure(text=self.t('Einzelfund prüfen', 'Review finding'))
        for key, label in [('#0', self.t('Aufnahme / Treffer', 'Recording / hits')),
                           ('time', self.t('Position / Bereich', 'Position / range')),
                           ('date', self.t('OCR-Datum', 'Camera date')),
                           ('confirmed', self.t('Geprüftes Datum', 'Reviewed date')),
                           ('review', self.t('Prüfstatus', 'Review status'))]:
            self.tree.heading(key, text=label, anchor='w')
        self.render()

    def refresh(self):
        output = self.output_getter()
        if output!=self.requested_output:
            self.requested_output=output
            self.data_source.configure(text=self.t('Alle Funde dieser Ablage · unabhängig von der Dateiauswahl',
                'All findings in this destination · independent of file selection')+'\n'+str(output or ''))
            self.rows=[];self.workspace_state='loading';self.render()
        if self.reading:return
        self.reading=True
        self.loading_output=output
        self.reader.request(lambda output=output:read_workspace(output))
        self.read_timer=self.after(50,self.finish_refresh)

    def finish_refresh(self):
        self.read_timer=None
        result=self.reader.take()
        if result is None:
            self.read_timer=self.after(50,self.finish_refresh)
            return
        self.reading=False
        data,error=result
        if self.loading_output!=self.requested_output:
            self.refresh();return
        if error is not None:
            self.notice.configure(text=self.t('Funddaten momentan nicht lesbar: ', 'Cannot read findings now: ')+str(error))
            return
        if data['output']!=self.requested_output:
            self.refresh();return
        self.workspace_state=data['state']
        self.data_source.configure(text=self.t('Alle Funde dieser Ablage · unabhängig von der Dateiauswahl',
            'All findings in this destination · independent of file selection')+'\n'+(data['database'] or self.t('Noch keine Ablage gewählt','No destination selected')))
        if data['rows']!=self.rows or not self.rows:
            self.rows=data['rows'];self.render()

    def resize_labels(self):
        width=max(180,self.winfo_width()-24)
        self.notice.configure(wraplength=width);self.data_source.configure(wraplength=width)

    def destroy(self):
        self.reader.close()
        if self.read_timer is not None:
            self.after_cancel(self.read_timer);self.read_timer=None
        super().destroy()

    def status(self, record):
        if not record.get('source_current', True):
            return self.t('Quelle verändert / fehlt', 'Source changed / missing')
        return {'verified': self.t('Bestätigt', 'Verified'), 'corrected': self.t('Korrigiert', 'Corrected'),
                'uncertain': self.t('Unklar', 'Uncertain'), 'rejected': self.t('Fehlfund', 'Rejected')}.get(
                    record.get('decision'), self.t('Ungeprüft', 'Unreviewed'))

    def render(self):
        selection = self.tree.selection()
        expanded = {key for key in self.tree.get_children() if self.tree.item(key, 'open')}
        scroll = self.tree.yview()
        self.tree.delete(*self.tree.get_children())
        self.records = {}
        mode = self.filter_codes.get(self.filter.get(), 'all')
        groups = [group for group in temporal_groups(self.rows) if group_matches(group, mode)]
        visible = 0
        for group in groups:
            parent = ''
            if self.grouped.get():
                parent = group['key']
                state = self.t(f"{group['count']} Treffer · {group['unreviewed']} ungeprüft",
                               f"{group['count']} hits · {group['unreviewed']} unreviewed")
                self.tree.insert('', 'end', iid=parent, text=Path(group['path']).name,
                                 values=(clock(group['start']) + ' – ' + clock(group['end']), group['date'], '—', state),
                                 open=parent in expanded)
            for record in visible_members(group, mode):
                key = finding_key(record)
                self.records[key] = record
                self.tree.insert(parent, 'end', iid=key, text=Path(record['path']).name,
                                 values=(clock(record['second']), record['date'], record.get('confirmed_date') or '—', self.status(record)))
                visible += 1
        if selection and self.tree.exists(selection[0]):
            self.tree.selection_set(selection[0])
        if scroll:
            self.tree.yview_moveto(scroll[0])
        self.notice.configure(text=self.t(
            f'{visible} Einzelbefunde · {len(groups)} Zeitgruppen. Gruppe aufklappen, dann einen Fund prüfen. Gruppen bestätigen keine Daten.',
            f'{visible} individual findings · {len(groups)} time groups. Expand a group, then review a finding. Groups do not confirm dates.')
            if self.rows else {
                'no_output':self.t('Wähle eine Ablage oder einen Hintergrundauftrag.', 'Choose a destination or a background job.'),
                'loading':self.t('Funddaten werden gelesen …','Reading date findings …'),
                'missing':self.t('In dieser Ablage gibt es noch keine Funddatenbank. Prüfe die Ablage des Imports oder OCR-Laufs.',
                    'No findings database in this destination. Check the destination used by the import or OCR job.'),
                'legacy':self.t('Altes Archivformat erkannt. Die Daten müssen in das VHS-Studio-Format importiert werden.',
                    'Older archive format found. Import the data into the VHS Studio format first.'),
                'unsupported':self.t('Diese Datenbank enthält keine VHS-Studio-Datumsfunde.', 'This database contains no VHS Studio date findings.'),
                'ready':self.t('Die Funddatenbank dieser Ablage ist leer. Andere Ablagen werden nicht automatisch durchsucht.',
                    'This destination’s findings database is empty. Other destinations are not searched automatically.')
            }[self.workspace_state])
        if self.rows and not visible:
            self.notice.configure(text=self.t('Dieser Filter blendet alle Funde aus. Wähle »Alle Funde«.',
                'This filter hides all findings. Choose All findings.'))

    def _double_click(self, event):
        key = self.tree.identify_row(event.y)
        if key in self.records:
            self.tree.selection_set(key)
            self.open_selected()

    def open_selected(self):
        selected = self.tree.selection()
        if not selected:
            return
        if selected[0] not in self.records:
            self.tree.item(selected[0], open=True)
            self.notice.configure(text=self.t('Wähle einen Einzelfund in der geöffneten Gruppe.', 'Select an individual finding inside the expanded group.'))
            return
        def saved():
            self.refresh()
            if self.on_saved:
                self.on_saved()
        return open_finding(self, self.records[selected[0]], self.language, saved)


def open_finding(parent, record, language='de', on_saved=None):
    return FindingReview(parent, dict(record), language, on_saved)


class FindingReview(ctk.CTkToplevel):
    def __init__(self, parent, record, language, on_saved):
        super().__init__(parent)
        self.record, self.language, self.on_saved = record, language, on_saved
        self._poll_after, self._resize_after, self._preview_width = None, None, 0
        self.title(self.t('Datumsfund visuell prüfen', 'Visually review a date finding'))
        self.geometry('980x870')
        self.minsize(760, 620)
        self.transient(parent.winfo_toplevel())
        self.frames, self.images, self.inspected = {}, {}, set()
        self.info, self.position, self.token, self.loading = None, record['second'], 0, False
        self.results = queue.Queue()
        self.save_results = queue.Queue()
        self.saving = False
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.body = ctk.CTkScrollableFrame(self)
        self.body.pack(fill='both', expand=True, padx=12, pady=12)
        self.body.grid_columnconfigure(0, weight=1)
        self.title_label = ctk.CTkLabel(self.body, text=Path(record['path']).name, font=('Inter', 17, 'bold'))
        self.title_label.grid(row=0, column=0, sticky='w')
        self.help_label = ctk.CTkLabel(self.body, text=self.t('OCR ist ein Hinweis. Ein Kameradatum bestätigt nicht das tatsächliche Aufnahmedatum.',
                                         'OCR is a clue. A camera date does not prove the actual recording date.'), wraplength=850)
        self.help_label.grid(row=1, column=0, sticky='w')
        self.status = ctk.CTkLabel(self.body, text=self.t('Bilder werden lokal gelesen …', 'Reading local frames …'), wraplength=850)
        self.status.grid(row=2, column=0, sticky='w', pady=4)
        self.picture = ctk.CTkLabel(self.body, text='', width=640, height=240)
        self.picture.grid(row=3, column=0)
        self.picture.bind('<Button-1>', self.magnify)
        self.stamp = ctk.CTkLabel(self.body, text='', height=90)
        self.stamp.grid(row=4, column=0, pady=4)
        self.neighbors = ctk.CTkFrame(self.body, fg_color='transparent')
        self.neighbors.grid(row=5, column=0, sticky='ew')
        self.thumbnails = []
        for index in range(3):
            self.neighbors.grid_columnconfigure(index, weight=1)
            label = ctk.CTkLabel(self.neighbors, text='', width=190, height=110)
            label.grid(row=0, column=index, padx=3)
            self.thumbnails.append(label)
        nav = ctk.CTkFrame(self.body, fg_color='transparent')
        self.navigation = nav
        nav.grid(row=6, column=0, pady=(4, 10))
        for text, delta in [('−1 s', -1), ('+1 s', 1)]:
            ctk.CTkButton(nav, text=text, width=90, command=lambda change=delta: self.load_frames(self.position + change)).pack(side='left', padx=6)
        ctk.CTkButton(nav, text=self.t('Zum Fund', 'Go to finding'), command=lambda: self.load_frames(record['second'])).pack(side='left', padx=6)
        form = ctk.CTkFrame(self.body, fg_color='transparent')
        form.grid(row=7, column=0, sticky='ew')
        form.grid_columnconfigure(1, weight=1)
        self.decisions = {self.t('Bestätigt', 'Verified'): 'verified', self.t('Korrigiert', 'Corrected'): 'corrected',
                          self.t('Unklar', 'Uncertain'): 'uncertain', self.t('Fehlfund', 'Rejected'): 'rejected'}
        ctk.CTkLabel(form, text=self.t('Bewertung', 'Decision')).grid(row=0, column=0, sticky='w', padx=(0, 12))
        self.decision = ctk.CTkOptionMenu(form, values=list(self.decisions), command=lambda _: self.sync_date())
        self.decision.set(next(label for label, code in self.decisions.items() if code == (record.get('decision') or 'uncertain')))
        self.decision.grid(row=0, column=1, sticky='w', pady=4)
        self.date = self.entry(form, 1, self.t('Geprüftes Kameradatum · JJJJ-MM-TT', 'Reviewed camera date · YYYY-MM-DD'), record.get('confirmed_date') or record['date'])
        self.boundary = self.entry(form, 2, self.t('Optionale Grenze · Sekunden', 'Optional boundary · seconds'), record.get('boundary_second'))
        self.uncertainty = self.entry(form, 3, self.t('Unsicherheit der Grenze · Sekunden', 'Boundary uncertainty · seconds'), record.get('uncertainty_second'))
        ctk.CTkLabel(form, text=self.t('Begründung', 'Rationale')).grid(row=4, column=0, sticky='nw')
        self.evidence = ctk.CTkTextbox(form, height=85, wrap='word')
        self.evidence.grid(row=4, column=1, sticky='ew', pady=4)
        self.checked = ctk.CTkCheckBox(self.body, text=self.t('Ich habe die angezeigten Bilder für diesen Einzelfund geprüft.', 'I inspected the displayed frames for this individual finding.'))
        self.checked.grid(row=8, column=0, sticky='w', pady=8)
        self.save_button = ctk.CTkButton(self.body, text=self.t('Neue Bewertung speichern', 'Save new review'), command=self.save, state='disabled')
        self.save_button.grid(row=9, column=0, sticky='e', pady=6)
        history = ctk.CTkTextbox(self.body, height=140, wrap='word')
        history.grid(row=10, column=0, sticky='ew', pady=8)
        history.insert('1.0', self.history())
        history.configure(state='disabled')
        self.sync_date()
        self.body.bind('<Configure>', self._body_resized, add='+')
        self.load_frames(self.position)
        self._poll_after = self.after(100, self.poll)

    def t(self, de, en):
        return tr(self.language, de, en)

    def entry(self, parent, row, label, value):
        ctk.CTkLabel(parent, text=label).grid(row=row, column=0, sticky='w', padx=(0, 12))
        widget = ctk.CTkEntry(parent)
        if value is not None:
            widget.insert(0, str(value))
        widget.grid(row=row, column=1, sticky='ew', pady=4)
        return widget

    def sync_date(self):
        code = self.decisions[self.decision.get()]
        self.date.configure(state='normal')
        if code == 'verified':
            self.date.delete(0, 'end')
            self.date.insert(0, self.record['date'])
        self.date.configure(state='normal' if code == 'corrected' else 'disabled')

    def history(self):
        heading = self.t('Unveränderte OCR-Lesung: ', 'Unchanged OCR reading: ') + self.record['raw'] + '\n'
        try:
            with closing(sqlite3.connect(sqlite_read_uri(Path(self.record['database']).resolve()) + '?mode=ro', uri=True)) as db:
                db.row_factory = sqlite3.Row
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='ocr_reviews'").fetchone():
                    return heading
                rows = db.execute('SELECT * FROM ocr_reviews WHERE video=? AND second=? AND camera_date=? ORDER BY id',
                                  (self.record['video_id'], self.record['second'], self.record['date'])).fetchall()
            return heading + '\n'.join(f"#{r['id']} · {r['created']} · {r['provider']} / {r['model'] or '—'}\n{r['decision']} · {r['confirmed_date'] or '—'}\n{r['evidence']}\n" for r in rows)
        except sqlite3.Error as error:
            return heading + str(error)

    def load_frames(self, second):
        # Avoid launching unbounded decoder processes when navigation is clicked rapidly.
        if self.loading or self.saving:
            return
        if not source_current(self.record):
            self.status.configure(text=self.t('Quelle verändert oder nicht vorhanden. Erneut OCR ausführen.', 'Source changed or missing. Run OCR again.'))
            self.save_button.configure(state='disabled')
            return
        self.token += 1
        token = self.token
        self.loading = True
        self.save_button.configure(state='disabled')
        self.status.configure(text=self.t('Bilder werden lokal gelesen …', 'Reading local frames …'))
        def work():
            try:
                info = review_frames.inspect(self.record['path'])
                position = max(0, min(second, max(0, info['duration'] - .05)))
                times = sorted({max(0, min(position + offset, max(0, info['duration'] - .05))) for offset in (-1, 0, 1)})
                frames = {point: review_frames.extract(self.record['path'], point) for point in times}
                if not source_current(self.record):
                    raise ValueError('Source changed during frame extraction.')
                self.results.put((token, info, position, frames, None))
            except Exception as error:
                self.results.put((token, None, None, None, str(error)))
        threading.Thread(target=work, daemon=True).start()

    def show_frame(self, point):
        if point not in self.frames:
            return
        image = self.frames[point]
        self.position = point
        self.inspected.add(point)
        display = image.copy()
        display.thumbnail((self.image_width(), 270))
        self.images['main'] = ctk.CTkImage(display, size=display.size)
        self.display_size = display.size
        self.picture.configure(image=self.images['main'], text='')
        self.show_crop(image.width * .75, image.height * .85)
        self.status.configure(text=self.t('Angeforderte Bildposition: ', 'Requested frame position: ') + clock(point) + ' · ' + str(self.info['fps']) + ' fps · '
                              + self.t('Zeitbasis: diese Videofassung. Bild anklicken, um den Stempel zu vergrößern.',
                                       'Time base: this video version. Click the frame to magnify the stamp.'))

    def show_crop(self, x, y):
        self.crop_point = (x, y)
        image = self.frames[self.position]
        width, height = max(1, image.width * .38), max(1, image.height * .24)
        left = max(0, min(x - width / 2, image.width - width))
        top = max(0, min(y - height / 2, image.height - height))
        crop = image.crop((round(left), round(top), round(left + width), round(top + height)))
        factor = min(self.image_width() / crop.width, 185 / crop.height)
        self.images['stamp'] = ctk.CTkImage(crop, size=(max(1, round(crop.width * factor)), max(1, round(crop.height * factor))))
        self.stamp.configure(image=self.images['stamp'])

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
        for label in (self.title_label, self.help_label, self.status):
            label.configure(wraplength=width)
        if self.position in self.frames:
            status = self.status.cget('text')
            crop_point = getattr(self, 'crop_point', None)
            self.show_frame(self.position)
            if crop_point:
                self.show_crop(*crop_point)
            for index, point in enumerate(self.frames):
                image = self.frames[point].copy()
                image.thumbnail((min(240, max(80, (width - 18) // 3)), 120))
                self.images[index] = ctk.CTkImage(image, size=image.size)
                self.thumbnails[index].configure(image=self.images[index])
            self.status.configure(text=status)

    def magnify(self, event):
        if not self.frames or not hasattr(self, 'display_size'):
            return
        width, height = self.display_size
        x = (event.x - (self.picture.winfo_width() - width) / 2) / width
        y = (event.y - (self.picture.winfo_height() - height) / 2) / height
        if 0 <= x <= 1 and 0 <= y <= 1:
            image = self.frames[self.position]
            self.show_crop(x * image.width, y * image.height)

    def poll(self):
        self._poll_after = None
        try:
            result, error = self.save_results.get_nowait()
            self.set_saving(False)
            if error:
                self.status.configure(text=self.t('Bewertung nicht gespeichert: ', 'Review not saved: ') + error)
                messagebox.showerror(self.t('Bewertung nicht gespeichert', 'Review not saved'), error, parent=self)
            else:
                # Database success must never be misreported as a failed save if
                # refreshing another widget happens to fail afterwards.
                if self.on_saved:
                    try:
                        self.on_saved()
                    except Exception as refresh_error:
                        messagebox.showinfo(self.t('Bewertung gespeichert', 'Review saved'),
                            self.t('Bewertung gespeichert. Die Ansicht konnte noch nicht aktualisiert werden: ',
                                   'Review saved. The view could not be refreshed yet: ') + str(refresh_error), parent=self)
                if not result['exports_updated']:
                    messagebox.showinfo(self.t('Bewertung gespeichert', 'Review saved'), self.t('SQLite gespeichert. JSON/CSV konnten noch nicht aktualisiert werden.', 'SQLite saved. JSON/CSV exports could not be refreshed yet.'), parent=self)
                self.destroy()
                return
        except queue.Empty:
            pass
        try:
            while True:
                token, info, position, frames, error = self.results.get_nowait()
                if token != self.token:
                    continue
                self.loading = False
                if error:
                    self.status.configure(text=error)
                    continue
                self.info, self.frames = info, frames
                for index, label in enumerate(self.thumbnails):
                    if index >= len(frames):
                        label.configure(image=None, text='')
                        label.unbind('<Button-1>')
                        continue
                    point = list(frames)[index]
                    image = frames[point].copy()
                    image.thumbnail((min(240, max(80, (self.image_width() - 18) // 3)), 120))
                    self.images[index] = ctk.CTkImage(image, size=image.size)
                    label.configure(image=self.images[index], text=clock(point), compound='top')
                    label.bind('<Button-1>', lambda event, time=point: self.show_frame(time))
                self.show_frame(position)
                self.save_button.configure(state='disabled' if self.saving else 'normal')
        except queue.Empty:
            pass
        if self.winfo_exists():
            self._poll_after = self.after(100, self.poll)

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

    def save(self):
        if self.saving:
            return
        try:
            if not self.info or not self.inspected or not self.checked.get():
                raise ValueError(self.t('Bitte Bilder ansehen und die Prüfung bestätigen.', 'Inspect the frames and confirm your review.'))
            rationale = self.evidence.get('1.0', 'end').strip()
            if not rationale:
                raise ValueError(self.t('Bitte eine Begründung eingeben.', 'Enter your rationale.'))
            code = self.decisions[self.decision.get()]
            optional = lambda widget: float(widget.get().replace(',', '.')) if widget.get().strip() else None
            evidence = self.t('Menschliche Sichtprüfung; angeforderte Bildpositionen (s): ', 'Human visual review; requested frame positions (s): ')
            evidence += ', '.join(f'{value:.3f}' for value in sorted(self.inspected))
            evidence += f"; fps={self.info['fps']}; " + self.t('Zeitbasis: diese Videofassung. ', 'Time base: this video version. ') + rationale
            request = dict(database=self.record['database'], video_id=self.record['video_id'], second=self.record['second'],
                           camera_date=self.record['date'], expected_review_id=self.record.get('review_id') or 0,
                           decision=code, provider='Human (local GUI)', evidence=evidence, model=None,
                           confirmed_date=self.date.get().strip() if code in ('verified', 'corrected') else None,
                           boundary_second=optional(self.boundary), uncertainty_second=optional(self.uncertainty))
        except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
            messagebox.showerror(self.t('Bewertung nicht gespeichert', 'Review not saved'), str(error), parent=self)
            return
        self.set_saving(True)
        results = self.save_results
        def work():
            try:
                results.put((submit(**request), None))
            except Exception as error:
                results.put((None, str(error)))
        # An explicit save finishes even if an enclosing window is destroyed.
        # Only plain request/result data crosses threads; Tk stays on the owner.
        threading.Thread(target=work, name='VHS-review-save', daemon=False).start()

    def set_saving(self, active):
        self.saving = active
        state = 'disabled' if active else 'normal'
        for widget in (self.decision, self.boundary, self.uncertainty, self.evidence, self.checked):
            widget.configure(state=state)
        for widget in self.navigation.winfo_children():
            widget.configure(state=state)
        self.save_button.configure(state='disabled' if active or self.loading or not self.info else 'normal')
        if active:
            self.date.configure(state='disabled')
            self.status.configure(text=self.t('Bewertung wird gespeichert. Bitte kurz warten …', 'Saving the review. Please wait …'))
        else:
            self.sync_date()

    def close(self):
        if self.saving:
            self.status.configure(text=self.t('Die Speicherung läuft. Das Fenster kann danach geschlossen werden.',
                                             'The save is in progress. You can close this window afterwards.'))
            return
        self.destroy()


class TapeCard(ctk.CTkFrame):
    """User-authored context and markers, never used as camera-date evidence."""
    def __init__(self, parent, language, output_getter, video_getter=None):
        super().__init__(parent, fg_color='transparent')
        self.language, self.output_getter, self.video_getter = language, output_getter, video_getter
        self._poll_after = None
        self.video, self.card, self.database, self.duration = None, None, None, None
        self.duration_results = queue.Queue()
        self.labels, self.buttons, self.fields = [], [], {}
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.body = ctk.CTkScrollableFrame(self)
        self.body.grid(row=0, column=0, sticky='nsew')
        self.body.grid_columnconfigure(1, weight=1)
        self.explanation=ctk.CTkLabel(self.body,text='',wraplength=780,justify='left',anchor='w')
        self.explanation.grid(row=0,column=0,columnspan=3,sticky='ew',pady=(0,8))
        self.body.bind('<Configure>',lambda event:self.explanation.configure(wraplength=max(240,self.body.winfo_width()-24)),add='+')
        self.menu = ctk.CTkOptionMenu(self.body, values=['—'], command=self.select_video, width=160)
        self.menu.grid(row=1, column=0, columnspan=2, sticky='ew', pady=4)
        self.button(self.body, 1, 2, 'Aufnahme wählen', 'Choose recording', self.browse)
        for index, (key, de, en) in enumerate([('title', 'Titel', 'Title'), ('date_hint', 'Datierung / Vermutung', 'Date / estimate'),
                                               ('place', 'Ort', 'Place')], 2):
            self.label(self.body, index, 0, de, en)
            field = ctk.CTkEntry(self.body)
            field.grid(row=index, column=1, columnspan=2, sticky='ew', padx=(8, 0), pady=4)
            self.fields[key] = field
        self.label(self.body, 5, 0, 'Familiennotizen', 'Family notes')
        self.fields['notes'] = ctk.CTkTextbox(self.body, height=100, wrap='word')
        self.fields['notes'].grid(row=5, column=1, columnspan=2, sticky='ew', padx=(8, 0), pady=4)
        self.label(self.body, 6, 0, 'Gilt für diese Videofassung.\nKein geprüftes Kameradatum.',
                   'Saved for this video version.\nNot a verified camera date.', columnspan=2)
        self.button(self.body, 6, 2, 'Notizen speichern', 'Save notes', self.save_card)
        markerbar = ctk.CTkFrame(self.body, fg_color='transparent')
        markerbar.grid(row=7, column=0, columnspan=3, sticky='ew', pady=(14, 4))
        self.label(markerbar, 0, 0, 'Manuelle Marke · Sekunden', 'Manual marker · seconds')
        self.marker_second = ctk.CTkEntry(markerbar, width=95, placeholder_text='0.0')
        self.marker_second.grid(row=0, column=1, padx=8)
        self.marker_title = ctk.CTkEntry(markerbar, width=160)
        self.marker_title.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        markerbar.grid_columnconfigure(0, weight=1)
        self.marker_add = self.button(markerbar, 1, 2, 'Hinzufügen', 'Add marker', self.add_marker)
        self.marker_add.configure(state='disabled')
        self.markers = ttk.Treeview(self.body, columns=('time', 'title'), show='headings', height=4, style='VHS.Treeview')
        self.markers.grid(row=8, column=0, columnspan=3, sticky='ew', pady=4)
        self.markers.column('time', width=160, stretch=False)
        self.markers.column('title', width=480)
        actions = ctk.CTkFrame(self.body, fg_color='transparent')
        actions.grid(row=9, column=0, columnspan=3, sticky='e')
        self.button(actions, 0, 0, 'Marke entfernen', 'Remove marker', self.remove_marker)
        self.button(actions, 0, 1, 'Zeitmarken als Text exportieren …', 'Export time markers as text …', self.export)
        self.notice = ctk.CTkLabel(self.body, text='', wraplength=850, justify='left', anchor='w')
        self.notice.grid(row=10, column=0, columnspan=3, sticky='ew', pady=6)
        self.body.bind('<Configure>', lambda event:self.notice.configure(wraplength=max(240,self.body.winfo_width()-24)), add='+')
        self.set_language(language)
        self.refresh()
        self._poll_after = self.after(150, self.poll_duration)

    def t(self, de, en):
        return tr(self.language, de, en)

    def label(self, parent, row, column, de, en, **kwargs):
        label = ctk.CTkLabel(parent, text=self.t(de, en), justify='left')
        label.grid(row=row, column=column, sticky='w', pady=4, **kwargs)
        self.labels.append((label, de, en))
        return label

    def button(self, parent, row, column, de, en, command):
        button = ctk.CTkButton(parent, text=self.t(de, en), command=command, width=135)
        button.grid(row=row, column=column, padx=(8, 0), pady=4)
        self.buttons.append((button, de, en))
        return button

    def set_language(self, language):
        self.language = language
        self.explanation.configure(text=self.t('Persönlicher Merkzettel zum späteren Nachlesen in VHS Studio. Speicherung: Begleitdatenbank im Zielordner, nicht im Video und nicht als OCR-/KI-Steuerung. Zeitmarken exportierst du als Textliste; im Player gehst du selbst zur notierten Stelle.', 'A personal reference to reopen later in VHS Studio. Saved in a companion database in your destination, not in the video or as OCR/AI instructions. Export time markers as a text list and seek to the listed position yourself in your player.'))
        for widget, de, en in self.labels + self.buttons:
            widget.configure(text=self.t(de, en))
        self.marker_title.configure(placeholder_text=self.t('Titel der Marke', 'Marker title'))
        self.markers.heading('time', text=self.t('Position', 'Position'))
        self.markers.heading('title', text=self.t('Manueller Titel', 'Manual title'))
        self.notice.configure(text=self.t('Eine Aufnahme wählen. Familiennotizen und Marken werden getrennt von OCR gespeichert.',
                                         'Choose a recording. Family notes and markers are stored separately from OCR.'))

    def refresh(self):
        choices = []
        if self.video_getter:
            choices += [str(path) for path in self.video_getter()]
        output = self.output_getter()
        if output:
            database = archive_layout.data_folder(Path(output).resolve()) / 'VHS-Studio.sqlite3'
            if database.is_file():
                try:
                    with closing(sqlite3.connect(sqlite_read_uri(database) + '?mode=ro', uri=True, timeout=.2)) as db:
                        choices += [row[0] for row in db.execute('SELECT DISTINCT path FROM ocr_videos ORDER BY path')]
                except sqlite3.Error:
                    pass
        if self.video:
            choices.append(self.video)
        choices = sorted(set(path for path in choices if Path(path).is_file()))
        self.menu.configure(values=choices or ['—'])
        if self.video:
            self.menu.set(self.video)
        elif choices:
            self.menu.set(choices[0])
            self.select_video(choices[0])

    def values(self):
        return {key: (field.get('1.0', 'end').strip() if key == 'notes' else field.get()) for key, field in self.fields.items()}

    def dirty(self):
        return bool(self.card and any(self.values()[key] != self.card[key] for key in self.fields))

    def browse(self):
        path = filedialog.askopenfilename(parent=self, title=self.t('Digitalisierte Aufnahme wählen', 'Choose digitised recording'),
                                          filetypes=[('Video', '*.mkv *.mp4 *.avi *.mov *.mpg *.mpeg *.vob *.mts *.m2ts *.dv')])
        if path:
            self.select_video(path)

    def select_video(self, video):
        if self.dirty() and not messagebox.askyesno(self.t('Ungespeicherte Aufnahme-Notizen', 'Unsaved recording notes'),
                                                   self.t('Nicht gespeicherte Notizen verwerfen und Aufnahme wechseln?', 'Discard unsaved notes and change the recording?'), parent=self):
            self.menu.set(self.video)
            return
        try:
            output = self.output_getter()
            if not output or not Path(output).is_dir():
                raise ValueError(self.t('Bitte zuerst einen vorhandenen Zielordner wählen.', 'Choose an existing destination folder first.'))
            database = library_store.database_for(output)
            card = library_store.load(database, video)
            self.video, self.card, self.database, self.duration = str(Path(video).resolve()), card, database, None
            self.menu.set(self.video)
            for key, field in self.fields.items():
                if key == 'notes':
                    field.delete('1.0', 'end')
                    field.insert('1.0', card[key])
                else:
                    field.delete(0, 'end')
                    field.insert(0, card[key])
            self.render_markers()
            self.marker_add.configure(state='disabled')
            self.notice.configure(text=self.t('Aufnahme-Notizen geladen. Videolänge wird lokal geprüft …', 'Recording notes loaded. Checking local video duration …'))
            selected = self.video
            key = card['key']
            def inspect():
                try:
                    info = review_frames.inspect(selected)
                    self.duration_results.put((selected, key, info['duration'], None))
                except Exception as error:
                    self.duration_results.put((selected, key, None, str(error)))
            threading.Thread(target=inspect, daemon=True).start()
        except (OSError, ValueError, sqlite3.Error) as error:
            self.menu.set(self.video or '—')
            self.error(error)

    def poll_duration(self):
        self._poll_after = None
        try:
            while True:
                video, key, duration, error = self.duration_results.get_nowait()
                if video != self.video or not self.card or key != self.card['key']:
                    continue
                self.duration = duration
                self.marker_add.configure(state='normal' if duration is not None else 'disabled')
                self.notice.configure(text=self.t('Videolänge: ', 'Video duration: ') + clock(duration) if duration is not None else
                                      self.t('Notizen sind nutzbar. Marken benötigen lesbare Videolänge: ', 'Notes are available. Markers need a readable video duration: ') + str(error))
        except queue.Empty:
            pass
        if self.winfo_exists():
            self._poll_after = self.after(150, self.poll_duration)

    def destroy(self):
        if self._poll_after is not None:
            try:
                self.after_cancel(self._poll_after)
            except TclError:
                pass
            self._poll_after = None
        cancel_widget_timers(self)
        super().destroy()

    def check_source(self):
        if not self.video or not self.card or library_store.identity(self.video)['key'] != self.card['key']:
            raise ValueError(self.t('Aufnahme fehlt oder wurde verändert. Erneut auswählen.', 'Recording missing or changed. Select it again.'))
        output = self.output_getter()
        current = library_store.database_for(output) if output else None
        if current != self.database:
            raise ValueError(self.t('Zielordner geändert. Aufnahme erneut wählen, bevor du speicherst.', 'Destination changed. Select the recording again before saving.'))

    def save_card(self):
        try:
            self.check_source()
            self.card = library_store.save(self.database, self.video, self.card['revision'], **self.values())
            self.notice.configure(text=self.t('Aufnahme-Notizen lokal gespeichert.', 'Recording notes saved locally.'))
        except (OSError, ValueError, sqlite3.Error) as error:
            self.error(error)

    def render_markers(self):
        self.markers.delete(*self.markers.get_children())
        if self.card:
            for marker in self.card['markers']:
                self.markers.insert('', 'end', iid=str(marker['id']), values=(clock(marker['second']), marker['title']))

    def reload_markers(self):
        # Refresh only markers; preserve unsaved text in this window.
        self.card['markers'] = library_store.load(self.database, self.video)['markers']
        self.render_markers()

    def add_marker(self):
        try:
            self.check_source()
            if self.duration is None:
                raise ValueError(self.t('Videolänge ist noch nicht bekannt.', 'Video duration is not known yet.'))
            second = float(self.marker_second.get().replace(',', '.'))
            library_store.add_marker(self.database, self.video, second, self.marker_title.get(), self.duration)
            self.reload_markers()
            self.marker_title.delete(0, 'end')
            self.notice.configure(text=self.t('Manuelle Marke gespeichert. Kein Video wurde verändert.', 'Manual marker saved. No video was changed.'))
        except (OSError, ValueError, sqlite3.Error) as error:
            self.error(error)

    def remove_marker(self):
        selected = self.markers.selection()
        if not selected:
            return
        try:
            self.check_source()
            if not messagebox.askyesno(self.t('Marke entfernen', 'Remove marker'), self.t('Diese manuelle Marke entfernen?', 'Remove this manual marker?'), parent=self):
                return
            library_store.remove_marker(self.database, self.video, int(selected[0]))
            self.reload_markers()
        except (OSError, ValueError, sqlite3.Error) as error:
            self.error(error)

    def export(self):
        try:
            self.check_source()
            if not self.card['markers']:
                raise ValueError(self.t('Zuerst manuelle Marken hinzufügen.', 'Add manual markers first.'))
            target = filedialog.asksaveasfilename(parent=self, title=self.t('Sprungliste speichern', 'Save jump list'),
                                                initialdir=str(Path(self.video).parent),
                                                initialfile=Path(self.video).stem + ' - Markers.txt',
                                                defaultextension='.txt', filetypes=[('Text', '*.txt')])
            if target:
                library_store.export_markers(self.database, self.video, target)
                self.notice.configure(text=self.t('Sprungliste exportiert: ', 'Jump list exported: ') + target)
        except (OSError, ValueError, sqlite3.Error) as error:
            self.error(error)

    def error(self, error):
        messagebox.showerror(self.t('Aufnahme-Notizen', 'Recording notes'), str(error), parent=self)
