import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from vhs_studio.paths import resource_root, entry_command
HERE = resource_root()
if getattr(sys, 'frozen', False):
    os.environ['PATH'] = str(HERE / 'vapoursynth') + os.pathsep + str(HERE) + os.pathsep + os.environ.get('PATH', '')
    for directory in (HERE, HERE / 'vapoursynth', HERE / 'upscale_ncnn_py'):
        if directory.exists():
            os.add_dll_directory(str(directory))
if '--apply-update' in sys.argv:
    from vhs_studio.runtime.app_updates import apply
    apply(sys.argv[sys.argv.index('--apply-update')+1])
    sys.exit(0)
if '--bootstrap-setup' in sys.argv:
    from vhs_studio.runtime.bootstrap_setup import main as prepare_dependencies
    prepare_dependencies()
    sys.exit(0)
if '--autostart' in sys.argv:
    from vhs_studio.data.preferences import run_startup
    run_startup()
    sys.exit(0)
if '--describe' in sys.argv or '--api' in sys.argv:
    from vhs_studio.automation import command_line
    command_line()
    sys.exit(0)
if '--mcp' in sys.argv:
    from vhs_studio.mcp_server import serve
    serve()
    sys.exit(0)
if '--worker' in sys.argv:
    from vhs_studio.media.engine import worker
    i = sys.argv.index('--worker')
    try:
        worker(sys.argv[i + 1], sys.argv[i + 2])
    except BaseException:
        sys.exit(1)
    sys.exit(0)
if '--preview-worker' in sys.argv:
    from vhs_studio.media.preview import worker_main
    worker_main(sys.argv[sys.argv.index('--preview-worker') + 1])
    sys.exit(0)
font = HERE / 'fonts/Inter.ttf'
if font.is_file():
    ctypes.windll.gdi32.AddFontResourceExW(str(font), 16, 0)
import customtkinter as ctk
from customtkinter.windows.widgets.core_rendering import DrawEngine
# Use the library's font-independent renderer. Selection outlines must remain
# visible when Windows cannot register the optional shapes font.
DrawEngine.preferred_drawing_method='polygon_shapes'
from vhs_studio.ui.ui_controls import MethodChoice, WorkspaceTabs, SettingsSidebar, SettingsSlider, LanguageMenu
from vhs_studio.ui.ui_guidance import Guidance
from vhs_studio.ui.ui_theme import BG, PANEL, EDGE, TEXT, MUTED, ACCENT, SELECTED, install
install()
from tkinter import filedialog, messagebox, ttk
import tkinter as tk
from vhs_studio.i18n import translate, TOOLTIPS, HELP_EN, HELP_DE, OCR_PURPOSE
from vhs_studio.ocr.review import review_prompt
from vhs_studio.ui.ui_icons import icon
from vhs_studio.ui.ui_lifecycle import protect_window
from vhs_studio.data import preferences
from vhs_studio.data import archive_layout
from vhs_studio.app_version import VERSION
from vhs_studio.jobs.work_policy import normalize_mode
from vhs_studio.jobs import job_observer
from vhs_studio.ui.tape_progress import TapeProgress
ctk.set_appearance_mode('dark')
OUTPUT_PROFILES = {'av1':'AV1 · 10 Bit', 'restoration':'HEVC / H.265 · 10 Bit', 'compatible':'H.264 · 8 Bit'}
class Tooltip:

    def __init__(self, widget, text):
        self.widget, self.text = (widget, text)
        self.pending = None
        self.window = None

        def bind_children(child):
            try:
                child.bind('<Enter>', self.enter, add='+')
                child.bind('<Leave>', self.leave, add='+')
                child.bind('<ButtonPress>', self.leave, add='+')
            except NotImplementedError:
                pass
            for nested in child.winfo_children():
                bind_children(nested)
        bind_children(widget)

    def enter(self, event=None):
        if self.pending:
            self.widget.after_cancel(self.pending)
        self.pending = self.widget.after(500, self.show)

    def leave(self, event=None):
        if self.pending:
            self.widget.after_cancel(self.pending)
            self.pending = None
        if self.window:
            self.window.destroy()
            self.window = None

    def show(self):
        self.pending = None
        if self.window or not self.widget.winfo_exists():
            return
        self.window = protect_window(ctk.CTkToplevel(self.widget))
        self.window.overrideredirect(True)
        self.window.attributes('-topmost', True)
        label = ctk.CTkLabel(self.window, text=self.text, wraplength=360, justify='left', font=('Inter', 12), text_color=TEXT, fg_color=EDGE, corner_radius=7)
        label.pack(ipadx=12, ipady=9)
        self.window.update_idletasks()
        x = min(self.widget.winfo_pointerx() + 12, self.widget.winfo_screenwidth() - self.window.winfo_width() - 15)
        y = min(self.widget.winfo_pointery() + 20, self.widget.winfo_screenheight() - self.window.winfo_height() - 15)
        self.window.geometry(f'+{max(0, x)}+{max(0, y)}')

class Studio(ctk.CTk):

    def __init__(self):
        from vhs_studio.ui.app_identity import initialize, install
        initialize()
        super().__init__()
        self.app_icon_path=install(self)
        self.saved_settings = preferences.load()
        if not isinstance(self.saved_settings, dict):
            self.saved_settings = {}
        self.language_choice=self.saved_settings.get('language_choice',self.saved_settings.get('language','system'))
        if self.language_choice not in ('de','en','system'):
            self.language_choice='system'
        self.language=preferences.system_language() if self.language_choice=='system' else self.language_choice
        self.title(self.t('VHS Studio · Familienaufnahmen aufbereiten'))
        area = (ctypes.c_long * 4)()
        if not ctypes.windll.user32.SystemParametersInfoW(0x30, 0, area, 0):
            area[:] = (0, 0, self.winfo_screenwidth(), self.winfo_screenheight()-48)
        width, height = min(1200, area[2]-area[0]-32), min(880, area[3]-area[1]-32)
        self.geometry(f'{width}x{height}+{area[0]+(area[2]-area[0]-width)//2}+{area[1]+(area[3]-area[1]-height)//2}')
        self.minsize(min(980, width), min(620, height))
        self.configure(fg_color=BG)
        self.proc = None
        self.plan = []
        self.run_config = None
        self.offset = 0
        self.events = None
        self.temp = None
        self.scanning = False
        self.publishing = False
        self.workspaces = []
        self.jobs_done = 0
        self.finished = False
        self.last_stamps_refresh = 0
        self.active_job_id = None
        self.preview_dialog = None
        self.run_warnings = []
        from vhs_studio.jobs.local_jobs import JobSnapshotReader
        self.observed_job_id=None
        self.observed_records=[]
        self.observed_view=None
        self.job_labels={}
        self.local_view=None
        self.auto_observe=True
        self.next_job_refresh=0
        self.job_snapshots=JobSnapshotReader(lambda:job_observer.snapshot(self.observed_job_id))
        self.legacy_reader=JobSnapshotReader()
        self.legacy_output=None
        self.legacy_text={}
        self.ocr_profile = self.saved_settings.get('ocr_profile')
        self.guidance = Guidance(self,self.saved_settings)
        self._build()
        self.restore_settings(self.saved_settings)
        self.sync_controls()
        from vhs_studio.automation import register_instance
        register_instance()
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.after(150, self.poll)
        self.after(2000, self.autosave)
        self.update_result = None
        self.update_info = None
        self.after(2500, self.start_update_check)
        self.after(700, lambda:self.guidance.show('welcome'))
        if '--screenshot-test' in sys.argv:
            self.after(1500, self.test_ready)

    def t(self, text):
        return translate(self.language, text)

    def label(self, parent, text, size=14, color=TEXT, weight='normal', **kwargs):
        return ctk.CTkLabel(parent, text=self.t(text), text_color=color, font=ctk.CTkFont(family='Inter', size=size, weight=weight), **kwargs)

    def section(self, number, title, row):
        heading = ctk.CTkFrame(self.body, fg_color='transparent')
        heading.grid(row=row, column=0, sticky='ew', padx=16, pady=(20, 16))
        ctk.CTkLabel(heading, text=number, font=('Consolas', 12), text_color=ACCENT).pack(side='left', padx=(0, 12))
        self.label(heading, title, 15).pack(side='left')
        content = ctk.CTkFrame(self.body, fg_color='transparent')
        content.grid(row=row+1, column=0, sticky='ew', padx=16, pady=(0, 16))
        return content

    def _build(self):
        self.grid_columnconfigure(0, minsize=352)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        header = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        header.grid(row=0, column=0, columnspan=2, sticky='ew', padx=24, pady=(16, 16))
        header.grid_columnconfigure(1, weight=1)
        self.cassette_icon = icon('cassette', size=(28,28))
        ctk.CTkLabel(header, text='', image=self.cassette_icon, width=28).grid(row=0, column=0, rowspan=2, padx=(0, 12))
        self.label(header, 'VHS Studio', 20).grid(row=0, column=1, sticky='w')
        self.version_label = self.label(header, f'v{VERSION} · MIT', 11, MUTED)
        self.version_label.grid(row=1, column=1, sticky='w')
        actions = ctk.CTkFrame(header, fg_color='transparent')
        actions.grid(row=0, column=2, rowspan=2, sticky='e')
        self.folder_icon, self.ai_icon, self.help_icon = icon('folder'), icon('ai'), icon('help')
        ctk.CTkButton(actions, text=self.t('Ausgabe öffnen'), image=self.folder_icon, width=152, height=36, fg_color='transparent', hover_color=EDGE, command=self.open_output).grid(row=0, column=0, padx=(0, 8))
        self.helpbutton = ctk.CTkButton(actions, text=self.t('So funktioniert’s'), image=self.help_icon, width=152, height=36, fg_color='transparent', hover_color=EDGE, command=self.help)
        self.helpbutton.grid(row=0, column=1, padx=(0, 8))
        self.settings_icon=icon('settings')
        self.settings_button=ctk.CTkButton(actions,text=self.t('Einstellungen'),image=self.settings_icon,width=152,height=36,fg_color='transparent',hover_color=EDGE,command=self.show_settings)
        self.settings_button.grid(row=0,column=2)

        # The setup scrolls independently; results and run controls stay in view.
        self.body = SettingsSidebar(self, width=312, fg_color=PANEL, corner_radius=8,
            scrollbar_button_color=EDGE, scrollbar_button_hover_color=MUTED)
        self.body.grid(row=1, column=0, sticky='nsew', padx=(16, 8))
        self.body.grid_columnconfigure(0, weight=1)
        paths = self.section('01', 'Aufnahmen und Ziel', 0)
        paths.grid_columnconfigure(0, weight=1)
        self.label(paths, 'Aufnahmen', 12, MUTED).grid(row=0, column=0, sticky='w', pady=(0, 4))
        self.source = ctk.CTkEntry(paths, width=220, height=36, placeholder_text=self.t('Aufnahmeordner'))
        self.source.grid(row=1, column=0, sticky='ew')
        self.source.bind('<KeyRelease>', lambda e:self.invalidate())
        self.source_button = ctk.CTkButton(paths, text='', image=self.folder_icon, width=36, height=36, command=lambda:self.browse(self.source))
        self.source_button.grid(row=1, column=1, padx=(8, 0))
        self.recursive = ctk.CTkCheckBox(paths, text=self.t('Unterordner einbeziehen'), font=('Inter', 12), checkbox_width=18, checkbox_height=18, command=self.invalidate)
        self.recursive.select()
        self.recursive.grid(row=2, column=0, columnspan=2, sticky='w', pady=(8, 16))
        self.label(paths, 'Ablage', 12, MUTED).grid(row=3, column=0, sticky='w', pady=(0, 4))
        self.mode = ctk.CTkOptionMenu(paths, values=[self.t('In Ausgabeordner exportieren'), self.t('Familienarchiv fortführen')], width=268, height=36, command=self.mode_changed)
        self.mode.grid(row=4, column=0, columnspan=2, sticky='ew')
        self.label(paths, 'Ziel', 12, MUTED).grid(row=5, column=0, sticky='w', pady=(12, 4))
        self.output = ctk.CTkEntry(paths, width=220, height=36, placeholder_text=self.t('Ausgabeordner'))
        self.output.grid(row=6, column=0, sticky='ew')
        self.output.bind('<KeyRelease>', lambda e:self.invalidate())
        self.output_button = ctk.CTkButton(paths, text='', image=self.folder_icon, width=36, height=36, command=lambda:self.browse(self.output))
        self.output_button.grid(row=6, column=1, padx=(8, 0))
        self.mode_hint = self.label(paths, 'Geprüfte MP4s im Ausgabeordner.', 12, MUTED, wraplength=272, justify='left')
        self.mode_hint.grid(row=7, column=0, columnspan=2, sticky='w', pady=(8, 0))

        steps = self.section('02', 'Restaurierung wählen', 2)
        steps.grid_columnconfigure(0, weight=1)
        self.deint = ctk.CTkSwitch(steps, text=self.t('Halbbilder korrigieren'), font=('Inter', 14), command=self.invalidate)
        self.deint.select()
        self.deint.grid(row=0, column=0, sticky='w')
        self.label(steps, 'Ruhigere Bewegung, weniger Kammstreifen', 12, MUTED, wraplength=272, justify='left').grid(row=1, column=0, sticky='w', pady=(4, 12))
        self.method = MethodChoice(steps, values=['QTGMC', 'BWDIF'], command=lambda _:self.invalidate())
        self.method.grid(row=2, column=0, sticky='ew')
        self.replace = ctk.CTkCheckBox(steps, text=self.t('BWDIF-Fassungen erneuern'), font=('Inter', 12), checkbox_width=18, checkbox_height=18, command=self.invalidate)
        self.replace.grid(row=3, column=0, sticky='w', pady=(12, 20))
        ctk.CTkFrame(steps, height=1, fg_color=EDGE).grid(row=4, column=0, sticky='ew', pady=(0, 20))
        self.upscale = ctk.CTkSwitch(steps, text=self.t('Details vergrößern'), font=('Inter', 14), command=self.invalidate)
        self.upscale.grid(row=5, column=0, sticky='w')
        self.label(steps, 'OpenProteus · zweifache Bildgröße', 12, MUTED).grid(row=6, column=0, sticky='w', pady=(4, 4))
        self.label(steps, 'Vulkan-Grafikkarte nötig. Modell wird bei Bedarf geladen; nichtkommerzielle Lizenz.', 12, MUTED, wraplength=272, justify='left').grid(row=7, column=0, sticky='w', pady=(0, 20))
        ctk.CTkFrame(steps, height=1, fg_color=EDGE).grid(row=8, column=0, sticky='ew', pady=(0, 20))
        self.ocr = ctk.CTkSwitch(steps, text=self.t('Datumsstempel lesen'), font=('Inter', 14), command=self.invalidate)
        self.ocr.grid(row=9, column=0, sticky='w')
        self.ocr_hint = self.label(steps, 'Verschiedene Aufnahmetage finden. Die Erkennung liefert Hinweise für spätere Schnitte.', 12, MUTED, wraplength=272, justify='left')
        self.ocr_hint.grid(row=10, column=0, sticky='w', pady=(4, 12))
        self.rate_label = self.label(steps, 'Scan-Raster · 1 Bild/s', 12)
        self.rate_label.grid(row=11, column=0, sticky='w', pady=(0, 8))
        self.rate = SettingsSlider(steps, from_=0, to=4, number_of_steps=4, command=self.rate_changed)
        self.rate.set(2)
        self.rate.grid(row=12, column=0, sticky='ew')
        self.label(steps, 'Nur Fundstellen · kein automatischer Schnitt.', 11, MUTED, wraplength=272).grid(row=13, column=0, sticky='w', pady=(8, 12))
        self.ocr_options_button = ctk.CTkButton(steps, text=self.t('Kamera-OCR einstellen …'), height=32, command=self.show_ocr_options)
        self.ocr_options_button.grid(row=14, column=0, sticky='ew')

        run = self.section('03', 'Ausgabe und Ausführung', 4)
        run.grid_columnconfigure(0, weight=1)
        self.label(run, 'Videoformat', 12, MUTED).grid(row=0, column=0, sticky='w', pady=(0, 4))
        self.output_profile = ctk.CTkOptionMenu(run, values=[self.t(label) for label in OUTPUT_PROFILES.values()], height=36, command=lambda _:self.invalidate())
        self.output_profile.set(self.t(OUTPUT_PROFILES['restoration']))
        self.output_profile.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(0, 12))
        self.cpu_names = ['Nebenbei', 'Schnell fertig werden']
        self.label(run, 'Arbeitsweise', 12, MUTED).grid(row=2, column=0, sticky='w', pady=(0, 4))
        self.cpu = ctk.CTkOptionMenu(run, values=[self.t(x) for x in self.cpu_names], height=36, command=self.policy_changed)
        self.cpu.grid(row=3, column=0, columnspan=2, sticky='ew', pady=(0, 8))
        self.label(run, 'Nebenbei haben andere Apps Vorrang. Beide Arbeitsweisen nutzen freie CPU-Leistung. Die KI beansprucht zusätzlich die Grafikkarte.', 12, MUTED, wraplength=272, justify='left').grid(row=4,column=0,columnspan=2,sticky='w',pady=(0,16))
        self.label(run, 'Auftragsumfang', 12, MUTED).grid(row=5, column=0, sticky='w', pady=(0,4))
        self.scope=ctk.CTkOptionMenu(run,values=[self.t('Alle ausstehenden Aufnahmen'),self.t('Anzahl begrenzen')],height=36,command=self.scope_changed)
        self.scope.grid(row=6,column=0,columnspan=2,sticky='ew',pady=(0,8))
        self.limit = ctk.CTkEntry(run, width=64, height=36)
        self.limit.insert(0, '2')
        self.limit.grid(row=7, column=1, sticky='e')
        self.limit.bind('<KeyRelease>', lambda e:self.invalidate())
        self.limit_label=self.label(run,'Höchstens',12,MUTED)
        self.limit_label.grid(row=7,column=0,sticky='w')
        self.limit.grid_remove();self.limit_label.grid_remove()

        center = ctk.CTkFrame(self, fg_color='transparent')
        center.grid(row=1, column=1, sticky='nsew', padx=(16, 24))
        center.grid_columnconfigure(0, weight=1)
        center.grid_rowconfigure(4, weight=1)
        self.queue_title = self.label(center, 'Deine Aufnahmen', 30)
        self.queue_title.configure(font=('Georgia', 30))
        self.queue_title.grid(row=0, column=0, sticky='w', pady=(8, 4))
        self.label(center, 'Prüfen. Vergleichen. Wieder ansehen.', 14, MUTED).grid(row=1, column=0, sticky='w', pady=(0, 20))
        tools = ctk.CTkFrame(center, fg_color='transparent')
        tools.grid(row=2, column=0, sticky='ew', pady=(0, 12))
        self.preview_button = ctk.CTkButton(tools, text=self.t('Kurz ausprobieren'), width=144, height=36, fg_color=EDGE, command=self.show_preview)
        self.preview_button.pack(side='left', padx=(0, 8))
        self.plan_button = ctk.CTkButton(tools, text=self.t('Arbeitsplan'), width=104, height=36, fg_color='transparent', border_width=1, border_color=EDGE, command=self.show_preflight)
        self.plan_button.pack(side='left')
        self.jobs_button=ctk.CTkButton(tools, text=self.t('Läufe'), width=80, height=36, fg_color='transparent', command=self.show_jobs)
        self.jobs_button.pack(side='right')
        self.job_bar=ctk.CTkFrame(center,fg_color=PANEL)
        self.job_bar.grid(row=3,column=0,sticky='ew',pady=(0,8))
        self.job_bar.grid_columnconfigure(1,weight=1)
        self.job_count=self.label(self.job_bar,'Aufträge',12,MUTED)
        self.job_count.grid(row=0,column=0,padx=(12,8),pady=(8,4),sticky='w')
        self.job_choice=ctk.CTkOptionMenu(self.job_bar,values=[self.t('Eigener Auftrag')],height=32,command=self.choose_job)
        self.job_choice.grid(row=0,column=1,padx=(0,12),pady=(8,4),sticky='ew')
        self.job_context=self.label(self.job_bar,'',12,MUTED,justify='left',wraplength=600)
        self.job_context.grid(row=1,column=0,columnspan=2,padx=12,pady=(0,8),sticky='w')
        self.job_bar.bind('<Configure>',lambda event:self.job_context.configure(wraplength=max(160,self.job_bar.winfo_width()-24)),add='+')
        self.job_bar.grid_remove()
        self.tabs = WorkspaceTabs(center, fg_color=PANEL, anchor='nw',
            segmented_button_fg_color=PANEL, segmented_button_unselected_color=PANEL,
            segmented_button_unselected_hover_color=EDGE,
            segmented_button_selected_color=SELECTED,
            segmented_button_selected_hover_color=EDGE,
            text_color=TEXT, corner_radius=8, height=360)
        self.tabs._segmented_button.configure(font=('Inter', 13), height=40, corner_radius=6, border_width=4, dynamic_resizing=False)
        self.tabs.grid(row=4, column=0, sticky='nsew')
        queue_tab = self.tabs.add(self.t('Dateien'))
        log_tab = self.tabs.add(self.t('Protokoll'))
        stamps = self.tabs.add(self.t('Datumsfunde'))
        tape = self.tabs.add(self.t('Aufnahme-Notizen'))
        self.tabs._segmented_button.grid_configure(sticky='ew')
        self.tabs.configure(command=self.tab_changed)
        stamps.grid_columnconfigure(0, weight=1)
        stamps.grid_rowconfigure(0, weight=1)
        queue_tab.grid_columnconfigure(0, weight=1)
        queue_tab.grid_rowconfigure(0, weight=1)
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('VHS.Treeview', background=BG, foreground=TEXT, fieldbackground=BG, borderwidth=0, bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE, relief='flat', rowheight=32, font=('Inter', 11))
        style.layout('VHS.Treeview', [('Treeview.treearea', {'sticky':'nswe'})])
        style.configure('VHS.Treeview.Heading', background=PANEL, foreground=MUTED, font=('Inter', 10), relief='flat')
        style.map('VHS.Treeview.Heading', background=[('pressed', SELECTED), ('active', EDGE)],
                  foreground=[('pressed', TEXT), ('active', TEXT)], relief=[('pressed', 'flat')])
        style.map('VHS.Treeview', background=[('selected', SELECTED)], foreground=[('selected', TEXT)])
        self.tree = ttk.Treeview(queue_tab, columns=('name', 'length', 'action', 'status'), show='headings', style='VHS.Treeview', height=4)
        for key, title, width in [('name', self.t('Aufnahme'), 200), ('length', self.t('Dauer'), 72), ('action', self.t('Bearbeitung'), 190), ('status', 'Status', 100)]:
            self.tree.heading(key, text=title, anchor='w')
            self.tree.column(key, width=width, minwidth=65, stretch=key in ('name', 'action'))
        self.tree.grid(row=0, column=0, sticky='nsew')
        horizontal = ctk.CTkScrollbar(queue_tab, orientation='horizontal', command=self.tree.xview)
        horizontal.grid(row=1, column=0, sticky='ew')
        self.tree.configure(xscrollcommand=horizontal.set)
        self.empty_queue=ctk.CTkFrame(queue_tab, fg_color=BG, corner_radius=0)
        self.empty_cassette = icon('cassette', size=(176,176))
        ctk.CTkLabel(self.empty_queue,text='',image=self.empty_cassette).pack(pady=(0, 12))
        title=self.label(self.empty_queue, 'Deine Sammlung beginnt hier', 24)
        title.configure(font=('Georgia',24))
        title.pack()
        self.label(self.empty_queue, 'Links den Aufnahmeordner wählen,\ndann unten »Dateien prüfen« starten.', 13, MUTED, justify='center').pack(pady=(8,0))
        self.empty_queue.place(relx=.5,rely=.55,anchor='center')
        from vhs_studio.ui.review_ui import ReviewWorkspace, TapeCard
        self.review_workspace = ReviewWorkspace(stamps, self.language,
            output_getter=self.review_output, on_saved=lambda: self.load_stamps(False))
        self.review_workspace.grid(row=0, column=0, sticky='nsew')
        tape.grid_columnconfigure(0, weight=1)
        tape.grid_rowconfigure(0, weight=1)
        self.tape_card = TapeCard(tape, self.language, output_getter=self.review_output,
            video_getter=lambda: [job['input'] for job in (self.observed_view['jobs'] if self.observed_view else self.plan)])
        self.tape_card.grid(row=0, column=0, sticky='nsew')
        exportbar = ctk.CTkFrame(stamps, fg_color='transparent')
        exportbar.grid(row=1, column=0, sticky='ew', pady=(9, 0))
        self.copy_data_button = ctk.CTkButton(exportbar, text=self.t('Funddaten kopieren'), width=145, height=32, fg_color=EDGE, command=lambda: self.copy_ocr(False))
        self.copy_data_button.pack(side='left', padx=(0, 8))
        self.copy_prompt_button = ctk.CTkButton(exportbar, text=self.t('KI-Prüfauftrag kopieren'), width=175, height=32, fg_color=EDGE, command=lambda: self.copy_ocr(True))
        self.copy_prompt_button.pack(side='left')
        scroll = ctk.CTkScrollbar(queue_tab, command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.tree.configure(yscrollcommand=scroll.set)
        self.log = ctk.CTkTextbox(log_tab, fg_color=BG, text_color=MUTED, font=('Consolas', 11), wrap='word')
        self.log.pack(fill='both', expand=True)
        self.log.configure(state='disabled')
        footer = ctk.CTkFrame(self, fg_color='transparent')
        footer.grid(row=2, column=0, columnspan=2, sticky='ew', padx=24, pady=(16, 16))
        footer.grid_columnconfigure(0, weight=1)
        self.status = self.label(footer, self.t('Quelle wählen und Dateien prüfen.'), 14, wraplength=480, justify='left')
        self.status.grid(row=0, column=0, sticky='w')
        self.detail = self.label(footer, self.t('Benötigte Komponenten werden bei erster Nutzung geprüft. Quellen bleiben beim Export erhalten.'), 11, MUTED, wraplength=480, justify='left')
        self.detail.grid(row=1, column=0, sticky='w', pady=(3, 8))
        self.progress = TapeProgress(footer, height=88, progress_color=ACCENT, fg_color=BG)
        self.progress.set(0)
        self.progress.grid(row=2, column=0, sticky='ew', padx=(0, 18))
        self.notifications=tk.BooleanVar(value=True)
        buttons = ctk.CTkFrame(footer, fg_color='transparent')
        buttons.grid(row=0, column=1, rowspan=3, sticky='e')
        self.scan_button = ctk.CTkButton(buttons, text=self.t('Dateien prüfen'), width=135, height=44, fg_color=EDGE, hover_color='#48443e', command=self.scan)
        self.scan_button.grid(row=0, column=0, padx=(0, 8))
        self.start_button = ctk.CTkButton(buttons, text=self.t('Restaurierung starten'), width=174, height=44, fg_color=EDGE, hover_color='#e8cc9c', text_color=BG, text_color_disabled=MUTED, font=('Inter', 13, 'bold'), state='disabled', command=self.start)
        self.start_button.grid(row=0, column=1)
        self.stop_button = ctk.CTkButton(buttons, text=self.t('Abbrechen'), width=100, height=32, fg_color='transparent', text_color=MUTED, hover_color=EDGE, command=self.stop, state='disabled')
        self.stop_button.grid(row=1, column=1, sticky='e', pady=(5, 0))
        self.pause_button = ctk.CTkButton(buttons, text=self.t('Nach Video pausieren'), width=160, height=32, fg_color='transparent', text_color=MUTED, hover_color=EDGE, command=self.pause_after_video, state='disabled')
        self.pause_button.grid(row=1, column=0, sticky='w', pady=(5, 0))
        self.options = [self.source, self.output, self.mode, self.source_button, self.output_button, self.deint, self.method, self.replace, self.upscale, self.ocr, self.recursive, self.limit, self.scope, self.rate, self.output_profile,self.ocr_options_button]
        self.tooltips = []
        self.tooltips.append(Tooltip(self.source_button, self.t('Aufnahmeordner wählen')))
        self.tooltips.append(Tooltip(self.output_button, self.t('Ausgabeordner wählen')))
        for name in ('source', 'output', 'mode', 'deint', 'method', 'replace', 'upscale', 'ocr', 'limit'):
            self.tooltips.append(Tooltip(getattr(self, name), TOOLTIPS[name][0 if self.language == 'de' else 1]))
        self.tooltips.append(Tooltip(self.ocr_hint, TOOLTIPS['ocr'][0 if self.language == 'de' else 1]))
        self.cpu_texts = (
            'Nebenbei: niedrige CPU- und Datenträgerpriorität, ohne feste Kernbegrenzung. Freie Rechenzeit bleibt nutzbar. Schnell fertig werden: normale Priorität. Eine niedrige CPU-Priorität begrenzt weder GPU-Last noch Grafikspeicher. Die Arbeitsweise kann auch im laufenden Auftrag geändert werden.',
            'In the background: low CPU and disk priority, with no fixed core limit. Spare CPU time remains available. Finish quickly: normal priority. Low CPU priority does not limit GPU load or video memory. You can change this while a job is running.')
        self.tooltips.append(Tooltip(self.cpu,self.cpu_texts[0 if self.language=='de' else 1]))
        self.tooltips.append(Tooltip(self.settings_button,self.t('Einstellungen')))
        for widget, key in ((self.rate, 'rate'), (self.copy_data_button, 'copydata'), (self.copy_prompt_button, 'copyprompt')):
            self.tooltips.append(Tooltip(widget, TOOLTIPS[key][0 if self.language == 'de' else 1]))
        self.tooltips.append(Tooltip(self.output_profile,self.t('AV1 und HEVC/H.265 speichern 10 Bit, H.264 speichert 8 Bit. 10 Bit bewahren feinere Farb- und Helligkeitsabstufungen nach der Bearbeitung; sie ergänzen keine aufgenommenen VHS-Details und bedeuten kein HDR. AV1 kann effizienter komprimieren, benötigt aber meist mehr Rechenzeit. H.264 ist auf älteren Geräten oft leichter abspielbar.')))
        for sequence in ('<Tab>', '<Shift-Tab>'):
            self.bind(sequence, lambda event:self.after_idle(self.ensure_focus_visible), add='+')
        self.after(50, lambda: self.focus_force())

    def work_mode(self):
        return 'full' if self.cpu.get()==self.t('Schnell fertig werden') else 'background'

    def policy_changed(self, value=None):
        if self.proc and not self.scanning:
            from vhs_studio.jobs import local_jobs
            try:
                if self.active_job_id:
                    local_jobs.set_policy(self.active_job_id, mode=self.work_mode())
                elif self.temp:
                    preferences.write_json(self.temp/'policy.json', dict(mode=self.work_mode()))
                self.write(self.t('Arbeitsweise für den laufenden Auftrag geändert.'))
            except (OSError,ValueError) as error:
                messagebox.showerror(self.t('Arbeitsweise'),str(error),parent=self)
                return
        self.save_settings()

    def scope_changed(self, value=None):
        limited=self.scope.get()==self.t('Anzahl begrenzen')
        for widget in (self.limit,self.limit_label):
            widget.grid() if limited else widget.grid_remove()
        self.invalidate()

    def show_settings(self, *, geometry=None, scroll=0):
        dialog=protect_window(ctk.CTkToplevel(self))
        dialog.title(self.t('Einstellungen'))
        dialog._vhs_keep_position = geometry is not None
        dialog.geometry(geometry or '680x700');dialog.minsize(620,540);dialog.transient(self)
        body=ctk.CTkScrollableFrame(dialog,fg_color=BG)
        body.pack(fill='both',expand=True,padx=20,pady=(20,12))
        body.grid_columnconfigure(0,weight=1)
        self.label(body,'Allgemein',20).grid(row=0,column=0,sticky='w',padx=12,pady=(8,16))
        language_row=ctk.CTkFrame(body,fg_color='transparent')
        language_row.grid(row=1,column=0,sticky='ew',padx=12,pady=(0,8))
        language_row.grid_columnconfigure(0,weight=1)
        self.label(language_row,'Sprache',14).grid(row=0,column=0,sticky='w')
        choices={self.t('Systemsprache'):'system','Deutsch':'de','English':'en'}
        def change_language(value):
            selected=choices[value]
            target=preferences.system_language() if selected=='system' else selected
            position=dialog.geometry();offset=body._parent_canvas.yview()[0]
            dialog.destroy()
            self.switch_language(target,choice=selected)
            self.show_settings(geometry=position,scroll=offset)
        language=LanguageMenu(language_row,choices=choices,system_language=preferences.system_language(),width=230,height=36,command=change_language)
        language.set(next(label for label,code in choices.items() if code==self.language_choice))
        language.grid(row=0,column=1,sticky='e')
        self.label(body,'Systemsprache: Deutsch bei deutscher Windows-Anzeige, sonst Englisch. Eine eigene Auswahl bleibt gespeichert.',12,MUTED,wraplength=540,justify='left').grid(row=2,column=0,sticky='w',padx=12,pady=(0,20))
        notifications=ctk.CTkCheckBox(body,text=self.t('Windows-Benachrichtigungen'),variable=self.notifications,command=self.save_settings)
        notifications.grid(row=3,column=0,sticky='w',padx=12,pady=(0,12))
        introduction=tk.BooleanVar(value=self.guidance.enabled)
        def update_intro():
            self.guidance.enabled=introduction.get();self.save_settings()
        ctk.CTkCheckBox(body,text=self.t('Neue Funktionen beim ersten Öffnen kurz erklären'),variable=introduction,command=update_intro).grid(row=4,column=0,sticky='w',padx=12,pady=(0,12))
        ctk.CTkButton(body,text=self.t('Einführung erneut anzeigen'),command=lambda:(self.guidance.reset(),dialog.destroy(),self.guidance.show('welcome',force=True)),fg_color=EDGE).grid(row=5,column=0,sticky='w',padx=12,pady=(0,24))
        self.label(body,'Beim Anmelden weiterarbeiten',20).grid(row=6,column=0,sticky='w',padx=12,pady=(0,8))
        profile=preferences.read_json(preferences.state_dir()/'autostart.json')
        enabled=bool(profile.get('enabled'))
        text=self.t('Autostart ist aktiv' if enabled else 'Autostart ist ausgeschaltet')
        self.label(body,text,13,MUTED).grid(row=7,column=0,sticky='w',padx=12)
        self.label(body,'Verwendet eine gespeicherte Kopie des Auftrags. Änderungen am aktuellen Auftrag werden erst mit »Profil übernehmen« für den Autostart gespeichert.',13,MUTED,wraplength=540,justify='left').grid(row=8,column=0,sticky='w',padx=12,pady=(4,12))
        if enabled:
            cfg=profile.get('config',{})
            self.label(body,str(cfg.get('source',''))+' → '+str(cfg.get('output','')),12,MUTED,wraplength=540,justify='left').grid(row=9,column=0,sticky='w',padx=12,pady=(0,12))
        ctk.CTkButton(body,text=self.t('Autostart einrichten'),command=lambda:(dialog.destroy(),self.show_autostart()),fg_color=EDGE).grid(row=10,column=0,sticky='w',padx=12,pady=(0,24))
        self.label(body,'Anbindung und Komponenten',20).grid(row=11,column=0,sticky='w',padx=12,pady=(0,12))
        row=ctk.CTkFrame(body,fg_color='transparent');row.grid(row=12,column=0,sticky='ew',padx=12,pady=(0,12))
        ctk.CTkButton(row,text='KI / MCP' if self.language=='de' else 'AI / MCP',image=self.ai_icon,command=lambda:(dialog.destroy(),self.show_mcp()),width=160).pack(side='left',padx=(0,12))
        ctk.CTkButton(row,text=self.t('Komponenten'),command=lambda:(dialog.destroy(),self.show_components()),width=160).pack(side='left')
        self.label(body,f'VHS Studio · v{VERSION} · MIT',12,MUTED).grid(row=13,column=0,sticky='w',padx=12,pady=(12,8))
        ctk.CTkButton(dialog,text=self.t('Schließen'),command=dialog.destroy,width=120).pack(anchor='e',padx=24,pady=(0,20))

        dialog.after_idle(lambda:body._parent_canvas.yview_moveto(scroll))

    def selected_output_profile(self):
        return next((key for key,label in OUTPUT_PROFILES.items()
                     if self.output_profile.get()==self.t(label)), 'restoration')

    def ensure_focus_visible(self, event=None):
        """Only explicit keyboard traversal reveals offscreen controls."""
        widget = event.widget if event is not None else self.focus_get()
        parent = widget
        while parent is not None and parent is not self.body:
            parent = getattr(parent, 'master', None)
        if parent is None:
            return
        canvas = self.body._parent_canvas
        bounds = canvas.bbox('all')
        if not bounds or bounds[3] <= 0:
            return
        y = widget.winfo_rooty()-canvas.winfo_rooty()
        bottom = y+widget.winfo_height()
        delta = y-10 if y < 10 else bottom-canvas.winfo_height()+10 if bottom > canvas.winfo_height()-10 else 0
        if delta:
            canvas.yview_moveto(canvas.yview()[0]+delta/bounds[3])

    def write(self, text):
        self.log.configure(state='normal')
        self.log.insert('end', time.strftime('%H:%M:%S') + '  ' + self.t(text) + '\n')
        self.log.see('end')
        self.log.configure(state='disabled')

    def invalidate(self):
        if self.proc:
            return
        self.plan = []
        self.start_button.configure(state='disabled')
        self.sync_controls()
        self.status.configure(text=self.t('Einstellungen geändert · Dateien prüfen.'))

    def sync_controls(self):
        busy=bool(self.proc)
        self.preview_button.configure(state='normal' if self.plan and not busy else 'disabled')
        self.plan_button.configure(state='normal' if self.plan and not busy else 'disabled')
        self.method.configure(state='normal' if not busy and self.deint.get() else 'disabled')
        on=bool(self.ocr.get())
        self.rate.configure(state='normal' if on and not busy else 'disabled',
            button_color=ACCENT if on else '#53616a', progress_color=ACCENT if on else EDGE)
        self.rate_label.configure(text_color=TEXT if on else MUTED)
        self.start_button.configure(fg_color=ACCENT if self.start_button.cget('state')=='normal' else EDGE)
        for tree, label, y in ((self.tree,self.empty_queue,.55),):
            if tree.get_children():
                label.place_forget()
            elif not label.place_info():
                label.place(relx=.5,rely=y,anchor='center')
        if self.observed_view and not self.proc:
            for widget in self.options:widget.configure(state='disabled')
            self.scan_button.configure(state='disabled')
            self.start_button.configure(state='disabled')
            self.preview_button.configure(state='disabled')
            self.plan_button.configure(state='normal' if self.observed_view['jobs'] and self.observed_view['config'].get('jobs') else 'disabled')
            safe=not self.observed_view['publishing']
            self.pause_button.configure(state='normal' if safe and self.observed_view['can_pause'] else 'disabled')
            self.stop_button.configure(state='normal' if safe and self.observed_view['can_cancel'] else 'disabled')

    def text_dialog(self, title, text):
        dialog = protect_window(ctk.CTkToplevel(self))
        dialog.title(title)
        dialog.geometry('880x630')
        dialog.minsize(660, 420)
        dialog.transient(self)
        box = ctk.CTkTextbox(dialog, wrap='word', font=('Inter', 13), fg_color=PANEL, text_color=TEXT)
        box.pack(fill='both', expand=True, padx=20, pady=20)
        box.insert('1.0', text)
        box.configure(state='disabled')

    def show_preflight(self):
        jobs=self.observed_view['jobs'] if self.observed_view else self.plan
        if not jobs or self.proc:
            return
        from vhs_studio.media.preflight import report
        try:
            cfg=self.observed_view['config'] if self.observed_view else self.config()
            self.text_dialog(self.t('Arbeitsplan'), report(cfg, jobs, self.language))
        except Exception as exc:
            messagebox.showerror(self.t('Arbeitsplan'), str(exc), parent=self)

    def show_components(self):
        from vhs_studio.media.preflight import components_text
        cfg = dict(deinterlace=bool(self.deint.get()), replace=bool(self.replace.get()),
                   method=self.method.get(), upscale=bool(self.upscale.get()))
        self.text_dialog(self.t('Komponenten'), components_text(self.language, cfg))

    def show_ocr_options(self):
        from vhs_studio.ui.ocr_options_ui import open_options
        selected = self.tree.selection()
        index = int(selected[0]) if selected else 0
        video = self.plan[index]['input'] if self.plan else None
        def apply(profile):
            self.ocr_profile = profile
            self.invalidate()
            self.save_settings()
        dialog=open_options(self, self.ocr_profile, self.language, on_apply=apply, video=video)
        dialog.after(100,lambda:self.guidance.show('ocr',dialog))

    def show_preview(self):
        if not self.plan or self.proc or self.observed_view:
            return
        if self.preview_dialog and self.preview_dialog.winfo_exists():
            self.preview_dialog.deiconify()
            self.preview_dialog.lift()
            return
        try:
            from vhs_studio.ui.preview_ui import PreviewDialog
            cfg = self.config()
            if not (cfg['deinterlace'] or cfg['upscale'] or cfg['replace']):
                raise ValueError(self.t('Für einen Vergleich Halbbildkorrektur oder Vergrößerung aktivieren.'))
            selection = self.tree.selection()
            selected = int(selection[0]) if selection else 0
            self.preview_dialog = PreviewDialog(self, list(self.plan), cfg, self.language, selected)
            self.preview_dialog.after(100,lambda:self.guidance.show('preview',self.preview_dialog))
        except Exception as exc:
            messagebox.showerror(self.t('Kurz ausprobieren'), str(exc), parent=self)

    def poll_jobs(self):
        result=self.job_snapshots.take()
        if result is not None:
            records,error=result
            if error is None:self.update_jobs(records)
            else:
                self.job_bar.grid()
                self.job_count.configure(text=self.t('Aufträge momentan nicht lesbar'))
        if time.monotonic()>=self.next_job_refresh and self.job_snapshots.request():
            self.next_job_refresh=time.monotonic()+1.5

    def update_jobs(self, records):
        self.observed_records=records
        count=sum(job_observer.active(row) for row in records)
        self.jobs_button.configure(text=self.t('Läufe')+(f' ({count})' if count else ''))
        self.job_count.configure(text=self.t('{count} laufend').format(count=count))
        labels={self.t('Eigener Auftrag'):None}
        for row in records:
            label=job_observer.view(row,self.language)['label']
            while label in labels:label+=' ·'
            labels[label]=row['id']
        self.job_labels=labels
        if list(labels)!=self.job_choice.cget('values'):
            self.job_choice.configure(values=list(labels))
        self.job_choice.configure(state='disabled' if self.proc else 'normal')
        if records:self.job_bar.grid()
        else:self.job_bar.grid_remove()
        if self.proc:
            self.job_choice.set(self.t('Eigener Auftrag'))
            self.job_context.configure(text=self.t('Dieses Fenster zeigt den eigenen Auftrag. Weitere Aufträge unter »Läufe«.'))
            return
        active=[row for row in records if job_observer.active(row)]
        selected=next((row for row in records if row['id']==self.observed_job_id),None)
        if self.auto_observe and active and (selected is None or not job_observer.active(selected)):
            selected=active[0]
        if selected:
            self.observe_job(selected)
            self.job_choice.set(next(label for label,key in labels.items() if key==selected['id']))
        else:
            if self.observed_view:self.leave_observed_job()
            self.job_choice.set(self.t('Eigener Auftrag'))
            self.job_context.configure(text=self.t('Aufträge auf diesem PC werden automatisch erkannt. Wähle einen Lauf zum Ansehen.'))

    def choose_job(self, label):
        if self.proc or label not in self.job_labels:return
        self.auto_observe=False
        key=self.job_labels[label]
        if key:
            record=next((row for row in self.observed_records if row['id']==key),None)
            if record:self.observe_job(record)
        else:self.leave_observed_job()

    def observe_job(self, record):
        if self.proc:return
        if self.local_view is None:
            self.local_view=dict(rows=[(key,self.tree.item(key)['values']) for key in self.tree.get_children()],
                title=self.queue_title.cget('text'),status=self.status.cget('text'),detail=self.detail.cget('text'),
                log=self.log.get('1.0','end-1c'),progress=self.progress.get(),start=self.start_button.cget('state'),
                selection=self.tree.selection(),scroll=self.tree.yview(),horizontal=self.tree.xview())
        self.observed_job_id=record['id']
        current=job_observer.view(record,self.language)
        changed=(self.observed_view or {}).get('output')!=current['output']
        rows=[tuple(self.t(str(value)) for value in row) for row in current['rows']]
        if getattr(self,'observed_rows',None)!=(record['id'],rows):
            self.tree.delete(*self.tree.get_children())
            for index,row in enumerate(rows):self.tree.insert('','end',iid=str(index),values=row)
            self.observed_rows=(record['id'],rows)
        self.observed_view=current
        self.queue_title.configure(text=self.t('Hintergrundauftrag'))
        self.job_context.configure(text=self.t('Beobachteter Lauf. Für einen neuen Auftrag »Eigener Auftrag« wählen.')+'\n'+self.t('Ablage: ')+current['output'])
        self.status.configure(text=self.t(current['status']))
        self.detail.configure(text=self.t(current['detail']))
        self.progress.configure(mode='indeterminate' if current['indeterminate'] else 'determinate')
        self.progress.set(current['progress'])
        self.progress.start() if current['running'] else self.progress.stop()
        log=current['log']+self.legacy_text.get(current['output'],'')
        if self.log.get('1.0','end-1c')!=log:
            position=self.log.yview();self.log.configure(state='normal')
            self.log.delete('1.0','end');self.log.insert('1.0',log);self.log.configure(state='disabled')
            self.log.see('end') if not position or position[1]>.98 else self.log.yview_moveto(position[0])
        self.sync_controls()
        if changed and self.tabs.get()==self.t('Datumsfunde'):self.load_stamps(False)

    def leave_observed_job(self):
        saved=self.local_view
        self.observed_job_id=None;self.observed_view=None;self.local_view=None;self.observed_rows=None
        if saved:
            self.tree.delete(*self.tree.get_children())
            for key,values in saved['rows']:self.tree.insert('','end',iid=key,values=values)
            if saved['selection']:self.tree.selection_set(saved['selection'])
            if saved['scroll']:self.tree.yview_moveto(saved['scroll'][0])
            if saved['horizontal']:self.tree.xview_moveto(saved['horizontal'][0])
            self.queue_title.configure(text=saved['title']);self.status.configure(text=saved['status'])
            self.detail.configure(text=saved['detail']);self.progress.stop()
            self.progress.configure(mode='determinate');self.progress.set(saved['progress'])
            self.log.configure(state='normal');self.log.delete('1.0','end')
            self.log.insert('1.0',saved['log']);self.log.configure(state='disabled')
            self.start_button.configure(state=saved['start'])
        for widget in self.options:widget.configure(state='normal')
        if self.mode.get()==self.t('Familienarchiv fortführen'):
            self.output.configure(state='disabled');self.output_button.configure(state='disabled')
        self.scan_button.configure(state='normal');self.stop_button.configure(state='disabled')
        self.pause_button.configure(state='disabled')
        self.job_context.configure(text=self.t('Aufträge auf diesem PC werden automatisch erkannt. Wähle einen Lauf zum Ansehen.'))
        self.sync_controls()
        if self.tabs.get()==self.t('Datumsfunde'):self.load_stamps(False)

    def show_jobs(self):
        from vhs_studio.ui.local_jobs_ui import open_jobs
        open_jobs(self, self.language, on_resume=self.resume_job)

    def resume_job(self, cfg):
        if self.proc:
            raise ValueError(self.t('Bitte zuerst den laufenden Auftrag beenden.'))
        if self.preview_dialog and self.preview_dialog.winfo_exists():
            raise ValueError(self.t('Bitte zuerst das Vorschaufenster schließen.'))
        self.plan = cfg['jobs']
        self.tree.delete(*self.tree.get_children())
        for index, job in enumerate(self.plan):
            seconds = job['seconds']
            self.tree.insert('', 'end', iid=str(index), values=(job['name'], f'{int(seconds)//60}:{seconds%60:06.3f}', self.t(job['action']), self.t('Bereit')))
        # Resume uses the immutable stored configuration, not current GUI choices.
        self.jobs_done = 0
        self.launch(cfg, False)

    def pause_after_video(self):
        if self.observed_view and not self.proc:
            self.signal_observed_job('pause')
            return
        if self.proc and not self.scanning:
            from vhs_studio.jobs import local_jobs
            try:
                if self.active_job_id:
                    local_jobs.signal(self.active_job_id, 'pause')
                else:
                    (self.temp/'pause').touch()
            except (OSError, ValueError, KeyError) as exc:
                self.pause_button.configure(state='disabled')
                self.status.configure(text=self.t('Pause nicht gesetzt · Lauf beendet oder nicht verfügbar. Details unter »Läufe«.'))
                self.write(str(exc))
                return
            self.pause_button.configure(state='disabled')
            self.status.configure(text=self.t('Pause nach dem aktuellen Video angefordert.'))

    def browse(self, entry):
        folder = filedialog.askdirectory(title=self.t('Ordner mit VHS-Aufnahmen') if entry is self.source else self.t('Ausgabeordner'), parent=self)
        if folder:
            entry.delete(0, 'end')
            entry.insert(0, folder)
            if entry is self.source and (not self.output.get()):
                default = Path(folder).parent / (Path(folder).name + ' – Aufbereitet')
                self.output.insert(0, str(default))
            if self.mode.get() == self.t('Familienarchiv fortführen'):
                self.mode_changed(self.mode.get())
            self.invalidate()

    def mode_changed(self, value):
        self.output.configure(state='normal')
        if value == self.t('Familienarchiv fortführen'):
            self.output.delete(0, 'end')
            self.output.insert(0, self.source.get())
            self.output.configure(state='disabled')
            self.output_button.configure(state='disabled')
            self.mode_hint.configure(text=self.t('Frühere Fassungen werden archiviert.'))
        else:
            self.output_button.configure(state='normal')
            if self.output.get() == self.source.get():
                self.output.delete(0, 'end')
                if self.source.get():
                    p = Path(self.source.get())
                    self.output.insert(0, str(p.parent / (p.name + ' – Aufbereitet')))
            self.mode_hint.configure(text=self.t('Geprüfte MP4s im Ausgabeordner.'))
        self.invalidate()

    def config(self):
        source = Path(self.source.get()).expanduser()
        if not self.source.get() or not source.is_dir():
            raise ValueError(self.t('Bitte einen vorhandenen Aufnahmeordner wählen.'))
        if not self.output.get():
            raise ValueError(self.t('Bitte einen Ausgabeordner wählen.'))
        output = Path(self.output.get()).expanduser()
        archive = self.mode.get() == self.t('Familienarchiv fortführen')
        if not archive and source.resolve() == output.resolve():
            raise ValueError(self.t('Für den Export bitte einen anderen Ausgabeordner wählen.'))
        limit = int(self.limit.get()) if self.scope.get()==self.t('Anzahl begrenzen') else 0
        if self.scope.get()==self.t('Anzahl begrenzen') and limit < 1:
            raise ValueError(self.t('Mindestens eine Aufnahme wählen oder »Alle ausstehenden Aufnahmen« verwenden.'))
        options = dict(deinterlace=bool(self.deint.get()), replace=bool(self.replace.get()), upscale=bool(self.upscale.get()), ocr=bool(self.ocr.get()))
        if not any(options.values()):
            raise ValueError(self.t('Bitte mindestens eine Bearbeitung aktivieren.'))
        options.update(notifications=bool(self.notifications.get()),language=self.language,
            output_profile=self.selected_output_profile())
        if self.ocr_profile is not None:
            options['ocr_profile'] = self.ocr_profile
        return dict(source=str(source.resolve()), output=str(output.resolve()), archive=archive, method=self.method.get(), recursive=bool(self.recursive.get()), limit=limit, cpu_mode=self.work_mode(), ocr_rate=[0.25, 0.5, 1.0, 2.0, 4.0][round(self.rate.get())], **options)

    def launch(self, cfg, scan):
        if self.observed_view:self.leave_observed_job()
        self.auto_observe=False
        if self.preview_dialog and self.preview_dialog.winfo_exists():
            raise ValueError(self.t('Bitte zuerst das Vorschaufenster schließen.'))
        self.active_job_id = None
        self.run_warnings = []
        self.temp = Path(tempfile.mkdtemp(prefix='VHS-Studio-'))
        self.events = self.temp / 'events.jsonl'
        self.events.touch()
        self.offset = 0
        self.scanning = scan
        self.finished = False
        self.workspaces = []
        self.publishing = False
        cfg['scan_only'] = scan
        config = self.temp / 'config.json'
        config.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf8')
        self.run_config = cfg
        args = entry_command()
        args += ['--worker', str(config), str(self.events)]
        self.stderr = (self.temp / 'error.log').open('w', encoding='utf8')
        self.proc = subprocess.Popen(args, stdout=self.stderr, stderr=self.stderr, creationflags=subprocess.CREATE_NO_WINDOW)
        for option in self.options:
            option.configure(state='disabled')
        self.scan_button.configure(state='disabled')
        self.start_button.configure(state='disabled')
        self.stop_button.configure(state='normal')
        self.pause_button.configure(state='disabled' if scan else 'normal')
        self.sync_controls()
        self.progress.configure(mode='indeterminate' if scan else 'determinate')
        if scan:
            self.progress.start()
        else:
            self.progress.set(0)
            self.progress.start()

    def scan(self):
        try:
            cfg = self.config()
            self.tree.delete(*self.tree.get_children())
            self.queue_title.configure(text=self.t('Deine Aufnahmen'))
            self.status.configure(text=self.t('Aufnahmen werden geprüft …'))
            self.write(self.t('Quelle prüfen: ') + cfg['source'])
            self.launch(cfg, True)
        except Exception as exc:
            messagebox.showerror(self.t('Ordner prüfen'), str(exc), parent=self)

    def start(self):
        if not self.plan:
            return
        try:
            cfg = self.config()
            cfg['jobs'] = self.plan
            self.jobs_done = 0
            self.write(self.t(f'Restaurierung gestartet · {len(self.plan)} Dateien'))
            self.launch(cfg, False)
        except Exception as exc:
            messagebox.showerror(self.t('Aufbereitung'), str(exc), parent=self)

    def handle_event(self, event):
        kind = event['event']
        if kind == 'policy':
            self.write(self.t('Arbeitsweise')+': '+self.t('Nebenbei' if event['mode']=='background' else 'Schnell fertig werden'))
            if event.get('warnings'):
                self.write(self.t('Priorität konnte nicht vollständig angewendet werden: ')+', '.join(event['warnings']))
        elif kind == 'registered':
            self.active_job_id = event['job_id']
        elif kind == 'warning':
            self.run_warnings.append(event['message'])
            self.write(self.t('Hinweis: ') + event['message'])
            self.detail.configure(text=self.t('Hinweise zur Ablage stehen im Protokoll.'))
            self.tabs.set(self.t('Protokoll'))
        elif kind == 'paused':
            self.finished = True
            self.status.configure(text=self.t('Lauf pausiert · offene Videos über »Läufe« fortsetzen.'))
            self.detail.configure(text=self.t('Fertige Ausgaben bleiben erhalten.'))
            self.write(self.status.cget('text'))
        elif kind == 'scan':
            self.status.configure(text=self.t(f'{event['count']} Aufnahmen gefunden …'))
        elif kind == 'plan':
            self.plan = event['jobs']
            for i, job in enumerate(self.plan):
                seconds = int(job['seconds'])
                length = self.t(f'{int(seconds) // 60}:{seconds % 60:06.3f}')
                self.tree.insert('', 'end', iid=str(i), values=(job['name'], length, self.t(job['action']), self.t('Bereit')))
            for error in event['errors']:
                self.write(error)
            self.queue_title.configure(text=self.t('Deine Aufnahmen'))
            self.status.configure(text=self.t('Eine Aufnahme bereit.') if len(self.plan)==1 else self.t(f'{len(self.plan)} Aufnahmen bereit.') if self.plan else self.t('Keine passenden Aufnahmen gefunden.'))
            self.finished = True
        elif kind == 'job':
            self.publishing = False
            self.stop_button.configure(state='normal')
            self.tree.set(str(event['index']), 'status', self.t('Läuft'))
            self.tree.see(str(event['index']))
            self.status.configure(text=event['name'])
            self.write(self.t(f'Datei {event['index'] + 1}/{event['total']} · {event['name']}'))
        elif kind == 'workspace':
            self.workspaces.append(Path(event['path']))
        elif kind == 'progress':
            self.progress.set(event['progress'])
            if event['progress'] < 1:
                self.progress.start()
            self.detail.configure(text=self.t(f'{event['label']}  ·  {event['progress'] * 100:.0f} %'))
            self.publishing = event['label'] == self.t('Prüfsumme und Ablage')
            self.stop_button.configure(state='disabled' if self.publishing else 'normal')
        elif kind == 'result':
            self.tree.set(str(event['index']), 'status', self.t(event['status']))
            self.write(event['status'] + ' · ' + event['detail'])
            self.jobs_done += 1
            self.publishing = False
        elif kind == 'done':
            self.finished = True
            self.progress.configure(mode='determinate')
            self.progress.set(1)
            self.status.configure(text=self.t(f'Fertig · {event['total'] - event['failed']} erfolgreich, {event['failed']} Fehler.'))
            self.detail.configure(text=self.t('Fertig mit Hinweisen · bitte das Protokoll prüfen.') if self.run_warnings else self.t('Ausgabe und Laufprotokoll liegen im Zielordner.'))
            self.write(self.status.cget('text'))
        elif kind == 'cancelled':
            self.finished = True
            self.status.configure(text=self.t('Lauf abgebrochen.'))
            self.detail.configure(text=self.t('Bereits fertiggestellte Ausgaben bleiben im Zielordner.'))
        elif kind == 'fatal':
            self.finished = True
            self.status.configure(text=self.t('Bearbeitung konnte nicht abgeschlossen werden.'))
            self.write(event['message'])
            self.tabs.set(self.t('Protokoll'))

    def poll(self):
        self.poll_jobs()
        if self.proc:
            try:
                with self.events.open('r', encoding='utf8') as f:
                    f.seek(self.offset)
                    while True:
                        line = f.readline()
                        if not line or not line.endswith('\n'):
                            break
                        self.offset = f.tell()
                        self.handle_event(json.loads(line))
            except (OSError, json.JSONDecodeError):
                pass
            if not self.scanning and self.run_config.get('ocr') and self.tabs.get() == self.t('Datumsfunde') and time.monotonic() - self.last_stamps_refresh > 3:
                self.last_stamps_refresh = time.monotonic()
                self.load_stamps(notify=False)
            if self.proc.poll() is not None:
                self.progress.stop()
                self.progress.configure(mode='determinate')
                if not self.finished:
                    self.status.configure(text=self.t('Bearbeitung beendet · Details im Protokoll.'))
                    try:
                        self.write((self.temp / 'error.log').read_text('utf8', errors='replace')[-2000:])
                    except OSError:
                        pass
                if not self.scanning:
                    self.load_stamps()
                self.stderr.close()
                self.proc = None
                for option in self.options:
                    option.configure(state='normal')
                if self.mode.get() == self.t('Familienarchiv fortführen'):
                    self.output.configure(state='disabled')
                    self.output_button.configure(state='disabled')
                self.scan_button.configure(state='normal')
                self.start_button.configure(state='normal' if self.scanning and self.plan else 'disabled')
                self.stop_button.configure(state='disabled')
                self.pause_button.configure(state='disabled')
                self.publishing = False
                shutil.rmtree(self.temp, ignore_errors=True)
                self.sync_controls()
            for tree,label in ((self.tree,self.empty_queue),):
                if tree.get_children():
                    label.place_forget()
        if time.monotonic()-self.last_stamps_refresh > 2 and self.tabs.get() == self.t('Datumsfunde'):
            self.last_stamps_refresh = time.monotonic()
            self.load_stamps(False)
        self.after(150, self.poll)

    def stop(self):
        if self.observed_view and not self.proc:
            if self.observed_view['can_cancel'] and not self.observed_view['publishing'] and messagebox.askyesno(
                    self.t('Aufbereitung abbrechen'),self.t('Die laufende Ausgabe verwerfen und den Lauf beenden?'),parent=self):
                self.signal_observed_job('stop')
            return
        if not self.proc or self.publishing:
            return
        if not messagebox.askyesno(self.t('Aufbereitung abbrechen'), self.t('Die laufende Ausgabe verwerfen und den Lauf beenden?'), parent=self):
            return
        (self.temp / 'stop').touch()
        self.stop_button.configure(state='disabled')
        self.status.configure(text=self.t('Lauf wird sicher beendet …'))
        self.write(self.t('Abbruch angefordert. Laufende Dateioperationen werden beendet.'))

    def signal_observed_job(self, signal):
        from vhs_studio.jobs import local_jobs
        try:
            local_jobs.signal(self.observed_job_id,signal)
            self.observed_view['can_pause' if signal=='pause' else 'can_cancel']=False
            self.sync_controls()
        except (OSError,ValueError,KeyError) as error:
            messagebox.showerror(self.t('Läufe'),str(error),parent=self)

    def destroy(self):
        if hasattr(self,'job_snapshots'):self.job_snapshots.close()
        if hasattr(self,'legacy_reader'):self.legacy_reader.close()
        super().destroy()

    def close(self):
        if any(getattr(window, 'saving', False) for window in self.open_dialogs()):
            messagebox.showinfo(self.t('Speicherung läuft'), self.t('Bitte warten, bis die Bewertung gespeichert ist.'), parent=self)
            return
        if self.proc:
            if self.publishing:
                messagebox.showinfo(self.t('Ablage läuft'), self.t('Die geprüfte Ausgabe wird gerade abgelegt. Bitte kurz warten.'), parent=self)
                return
            self.stop()
            if self.proc and self.proc.poll() is None:
                return
        if self.tape_card.dirty() and not messagebox.askyesno(self.t('Ungespeicherte Aufnahme-Notizen'),
                self.t('Nicht gespeicherte Notizen verwerfen und VHS Studio schließen?'), parent=self):
            return
        self.save_settings()
        if self.preview_dialog and self.preview_dialog.winfo_exists():
            self.preview_dialog.destroy()
        self.destroy()

    def open_output(self):
        destination=self.review_output()
        folder = Path(destination)
        if destination and folder.is_dir():
            os.startfile(str(folder))
        else:
            messagebox.showinfo(self.t('Ausgabe'), self.t('Bitte zuerst einen Ausgabeordner wählen.'), parent=self)

    def review_output(self):
        if self.observed_view:return self.observed_view['output']
        return self.run_config['output'] if self.proc and self.run_config else self.output.get()

    def load_legacy_logs(self):
        output = self.review_output()
        if not output or output in self.legacy_text or self.legacy_output is not None:
            return
        self.legacy_output=output
        self.legacy_reader.request(lambda:job_observer.legacy_logs(output))
        self.after(100,self.finish_legacy_logs)

    def finish_legacy_logs(self):
        result=self.legacy_reader.take()
        if result is None:
            self.after(100,self.finish_legacy_logs);return
        output=self.legacy_output;self.legacy_output=None
        text,error=result
        if error is not None:return
        heading=self.t('Importierte Skriptprotokolle · historischer Stand')
        self.legacy_text[output]='\n\n'+heading+'\n\n'+text if text else ''
        if self.review_output()!=output:
            if self.tabs.get()==self.t('Protokoll'):self.load_legacy_logs()
            return
        self.log.configure(state='normal')
        self.log.insert('end',self.legacy_text[output])
        self.log.see('1.0')
        self.log.configure(state='disabled')

    def tab_changed(self):
        if self.tabs.get() == self.t('Protokoll'):
            self.load_legacy_logs()
        if self.tabs.get() == self.t('Datumsfunde'):
            self.load_stamps(False)
            self.guidance.show('findings')
        elif self.tabs.get() == self.t('Aufnahme-Notizen'):
            self.tape_card.refresh()
            self.guidance.show('notes')

    def load_stamps(self, notify=True):
        self.review_workspace.refresh()

    def show_finding(self):
        self.review_workspace.open_selected()

    def rate_changed(self, value):
        self.update_rate_label(value)
        self.invalidate()

    def update_rate_label(self, value):
        rate = [0.25, 0.5, 1.0, 2.0, 4.0][round(float(value))]
        formatted = f'{rate:g}'.replace('.', ',') if self.language == 'de' else f'{rate:g}'
        self.rate_label.configure(text=self.t('Scan-Raster') + f' · {formatted} ' + self.t('Bild/s'))

    def switch_language(self, language=None, *, choice=None):
        target=language or ('en' if self.language=='de' else 'de')
        if target not in ('de','en'):
            raise ValueError('Unknown interface language.')
        self.language_choice=choice or target
        if target==self.language:
            self.save_settings()
            return
        from vhs_studio.i18n import EN
        inverse = {value:key for key,value in EN.items()}
        for de, en in TOOLTIPS.values():
            inverse[en] = de
        def canonical(text):
            return inverse.get(str(text), str(text))
        def trans(text):
            text = canonical(text)
            for de, en in TOOLTIPS.values():
                if text == de:
                    return de if self.language == 'de' else en
            return self.t(text)
        old_tabs = list(self.tabs._name_list)
        current_tab = self.tabs.get()
        selections = [(widget, canonical(widget.get())) for widget in (self.mode, self.cpu, self.output_profile,self.scope)]
        self.language=target
        if self.local_view:
            for key in ('title','status','detail'):self.local_view[key]=trans(self.local_view[key])
            self.local_view['rows']=[(key,[*values[:2],trans(values[2]),trans(values[3])])
                                     for key,values in self.local_view['rows']]
        # Update existing widgets in one event-loop turn. Preserve layout,
        # focus, entries, selected rows, logs and the prepared queue.
        def visit(widget):
            if widget in (self.review_workspace, self.tape_card) or isinstance(widget, ctk.CTkToplevel):
                return
            for option in ('text', 'placeholder_text'):
                try:
                    value = widget.cget(option)
                    if value:
                        widget.configure(**{option:trans(value)})
                except (ValueError, TypeError, tk.TclError, AttributeError):
                    pass
            if isinstance(widget, ctk.CTkOptionMenu):
                widget.configure(values=[trans(x) for x in widget.cget('values')])
            if isinstance(widget, ttk.Treeview):
                for column in widget['columns']:
                    widget.heading(column, text=trans(widget.heading(column, 'text')))
                for row in widget.get_children():
                    # Only textual processing/status columns; paths stay literal.
                    for column in ('action', 'status', 'review'):
                        if column in widget['columns']:
                            widget.set(row, column, trans(widget.set(row, column)))
            for child in widget.winfo_children():
                visit(child)
        for child in self.winfo_children():
            visit(child)
        for old in old_tabs:
            new = trans(old)
            if old != new:
                self.tabs.rename(old, new)
        self.tabs.set(trans(current_tab))
        self.tabs._segmented_button.grid_configure(sticky='ew')
        for widget, value in selections:
            widget.set(trans(value))
        self.update_rate_label(self.rate.get())
        self.title(self.t('VHS Studio · Familienaufnahmen aufbereiten'))
        for tooltip in self.tooltips:
            tooltip.leave()
            tooltip.text=trans(tooltip.text)
            if tooltip.widget is self.cpu:
                tooltip.text=self.cpu_texts[0 if self.language=='de' else 1]
        self.review_workspace.set_language(self.language)
        self.tape_card.set_language(self.language)
        self.guidance.refresh_language()
        if self.observed_records:self.update_jobs(self.observed_records)
        self.save_settings()

    def settings_snapshot(self):
        return dict(language=self.language, language_choice=self.language_choice,source=self.source.get(), output=self.output.get(),
            **self.guidance.snapshot(),
            archive=self.mode.get()==self.t('Familienarchiv fortführen'), method=self.method.get(),
            **{k:bool(getattr(self,k).get()) for k in ('deint','replace','upscale','ocr','recursive','notifications')},
            output_profile=self.selected_output_profile(),
            ocr_profile=self.ocr_profile,
            limit=self.limit.get() if self.scope.get()==self.t('Anzahl begrenzen') else '0', max_files=self.limit.get(), rate=round(self.rate.get()),
            cpu_mode=self.work_mode())

    def restore_settings(self, saved):
        if not saved:
            return
        for key in ('source', 'output', 'limit'):
            if key in saved:
                widget=getattr(self,key)
                widget.delete(0,'end')
                if str(saved[key]):
                    widget.insert(0,str(saved[key]))
        self.output_profile.set(self.t(OUTPUT_PROFILES.get(saved.get('output_profile'), OUTPUT_PROFILES['restoration'])))
        self.mode.set(self.t('Familienarchiv fortführen') if saved.get('archive') else self.t('In Ausgabeordner exportieren'))
        if saved.get('method') in ('QTGMC','BWDIF'):
            self.method.set(saved['method'])
        for name in ('deint','replace','upscale','ocr','recursive'):
            if name in saved:
                getattr(self,name).select() if saved[name] else getattr(self,name).deselect()
        self.notifications.set(bool(saved.get('notifications',True)))
        mode=normalize_mode(saved.get('cpu_mode') or ('full' if saved.get('cpu')==2 else 'background'))
        self.cpu.set(self.t(self.cpu_names[1 if mode=='full' else 0]))
        limited=str(saved.get('limit','0')) not in ('0','')
        self.scope.set(self.t('Anzahl begrenzen' if limited else 'Alle ausstehenden Aufnahmen'))
        if not limited:
            self.limit.delete(0,'end');self.limit.insert(0,str(saved.get('max_files','2')))
        self.scope_changed(self.scope.get())
        self.rate.set(max(0,min(4,int(saved.get('rate',2)))))
        self.mode_changed(self.mode.get())
        self.rate_changed(self.rate.get())
        self.status.configure(text=self.t('Letzte Einstellungen geladen · Dateien prüfen.'))

    def save_settings(self):
        try:
            current=self.settings_snapshot()
            if current != self.saved_settings:
                preferences.save(current)
                self.saved_settings=current
        except (OSError, ValueError):
            pass

    def autosave(self):
        self.save_settings()
        if self.tabs.get()==self.t('Datumsfunde'):
            self.load_stamps(notify=False)
        self.sync_controls()
        self.after(2000,self.autosave)

    def start_update_check(self):
        if not (getattr(sys,'frozen',False) or os.environ.get('VHS_STUDIO_BOOTSTRAP')=='1') or '--skip-update' in sys.argv:
            return
        import threading
        def check():
            try:
                from vhs_studio.runtime import app_updates
                info=app_updates.latest()
                if info:
                    self.update_info=info
                    self.update_result=('downloading',None)
                    staged=app_updates.stage(info)
                    self.update_result=('ready',staged)
                else:
                    self.update_result=('current',None)
            except Exception as error:
                self.update_result=('error',str(error))
        threading.Thread(target=check,daemon=True).start()
        self.after(500,self.poll_update)

    def poll_update(self):
        result=self.update_result
        if result is None:
            self.after(500,self.poll_update);return
        state,payload=result
        if state=='downloading':
            self.version_label.configure(text=f'v{VERSION} · '+self.t('Update wird geladen …'))
            self.after(500,self.poll_update);return
        if state=='ready':
            from vhs_studio.runtime import app_updates
            if self.proc or self.tape_card.dirty() or self.open_dialogs() or app_updates.other_instances():
                self.version_label.configure(text=self.t('Update bereit · wartet auf laufende Aufgaben'))
                self.after(2000,self.poll_update);return
            try:
                self.save_settings()
                app_updates.launch_helper(payload,self.update_info)
                self.destroy()
            except Exception as error:
                self.write(self.t('Update konnte nicht installiert werden: ')+str(error))
            return
        if state=='error':
            self.write(self.t('Updateprüfung nicht verfügbar: ')+payload)

    def open_dialogs(self):
        """Find nested Toplevels, including reviews parented inside tab widgets."""
        result = []
        def visit(parent):
            for child in parent.winfo_children():
                if isinstance(child, (tk.Toplevel, ctk.CTkToplevel)):
                    result.append(child)
                visit(child)
        visit(self)
        return result

    def show_autostart(self):
        dialog=protect_window(ctk.CTkToplevel(self))
        dialog.title(self.t('Autostart'))
        dialog.geometry('700x540')
        dialog.transient(self)
        try:
            active=preferences.startup_active()
        except Exception:
            active=False
        title='Autostart ist aktiv' if active else 'Autostart ist ausgeschaltet'
        self.label(dialog,self.t(title),19,weight='bold').pack(anchor='w',padx=24,pady=(22,12))
        info=('Startet nach deiner Windows-Anmeldung ohne Fenster. Verwendet eine gespeicherte Kopie dieser Konfiguration und verarbeitet die gewählte Anzahl Dateien pro Anmeldung. Erfolgreiche Autostart-Jobs werden beim nächsten Mal übersprungen; Fehler bleiben für einen erneuten Versuch erhalten.\n\nKein Administrator nötig. Kein Dienst. Die EXE muss am selben Ort bleiben. Netzwerkordner müssen bei der Anmeldung erreichbar sein. Änderungen hier im Fenster ändern einen aktiven Autostart erst nach »Profil übernehmen«.\n\nOCR und Laufprotokolle: Zielordner / _Verwaltung / VHS-Studio. Einstellungen, Autostartprofil und Hintergrundstatus: ' if self.language=='de' else 'Runs after your Windows sign-in without a window. Uses a saved snapshot of this configuration and processes the selected number of files per sign-in. Successful startup jobs are skipped next time; failed jobs remain eligible.\n\nNo administrator access or service. Keep the executable at its location. Network folders must be available at sign-in. Editing the GUI does not update an active startup profile until you apply it.\n\nOCR and run logs: destination / _Verwaltung / VHS-Studio. Settings, startup profile and background status: ')
        self.label(dialog,info+str(preferences.state_dir()),13,wraplength=645,justify='left').pack(anchor='w',padx=24,pady=8)
        status=preferences.read_json(preferences.state_dir()/'autostart-status.json')
        if status:
            self.label(dialog,json.dumps(status,ensure_ascii=False)[:240],11,MUTED,wraplength=640,justify='left').pack(padx=24,pady=8)
        def apply(enabled):
            try:
                preferences.configure_startup(self.config() if enabled else None,enabled=enabled)
                self.save_settings()
                dialog.destroy()
                self.write(self.t('Autostartprofil gespeichert.') if enabled else self.t('Autostart ausgeschaltet.'))
            except Exception as error:
                messagebox.showerror(self.t('Autostart'),str(error),parent=dialog)
        row=ctk.CTkFrame(dialog,fg_color='transparent')
        row.pack(side='bottom',fill='x',padx=24,pady=24)
        ctk.CTkButton(row,text=self.t('Deaktivieren'),fg_color=EDGE,command=lambda:apply(False)).pack(side='left')
        ctk.CTkButton(row,text=self.t('Profil übernehmen') if active else self.t('Autostart aktivieren'),command=lambda:apply(True)).pack(side='right')

    def show_review(self):
        dialog = protect_window(ctk.CTkToplevel(self))
        dialog.title(self.t('KI-Prüfauftrag ansehen'))
        dialog.geometry('800x580')
        dialog.transient(self)
        folder = archive_layout.data_folder(self.output.get())
        try:
            if not self.output.get():
                raise ValueError('No destination')
            text = review_prompt(folder, self.language)
        except (OSError, ValueError):
            text = ('VORSCHAU – nach dem OCR-Lauf stehen hier die konkreten Pfade und Funde.\n\nPrüfe die OCR-Daten und die zugehörigen Originalvideos lokal. Lies Kamerastempel visuell nach; sie können falsch eingestellt sein. Untersuche Frames vor und nach jedem vermuteten Datums- oder Szenenwechsel. Grenze den Übergang bildgenau ein und dokumentiere die Unsicherheit. Noch keine Dateien schneiden oder verändern.\n\nNach einem OCR-Lauf: Reiter Datumsfunde → KI-Prüfauftrag kopieren.' if self.language == 'de' else 'PREVIEW – actual paths and findings appear after OCR completes.\n\nReview local OCR findings and their original videos. Visually verify camera dates; they may be set incorrectly. Inspect frames before and after each suspected date or scene change. Refine boundaries to frame precision and document uncertainty. Do not cut or modify files during review.\n\nAfter an OCR run: Date findings → Copy AI review prompt.')
        box = ctk.CTkTextbox(dialog, wrap='word', font=('Inter', 13))
        box.pack(fill='both', expand=True, padx=20, pady=20)
        box.insert('1.0', text)
        box.configure(state='disabled')
        def copy():
            self.clipboard_clear()
            self.clipboard_append(text)
        ctk.CTkButton(dialog, text=self.t('KI-Prüfauftrag kopieren'), command=copy).pack(pady=(0, 20))

    def copy_ocr(self, prompt):
        try:
            destination = self.review_output()
            if not destination:
                raise ValueError('No destination selected')
            folder = archive_layout.data_folder(destination)
            if prompt:
                text = review_prompt(folder, self.language)
            else:
                text = (folder / 'OCR-Fundstellen.json').read_text('utf8')
            self.clipboard_clear()
            self.clipboard_append(text)
            self.review_workspace.notice.configure(text=self.t('KI-Prüfauftrag kopiert.' if prompt else 'Funddaten kopiert.'))
        except (OSError, ValueError):
            messagebox.showinfo(self.t('Datumsfunde'), self.t('Noch keine OCR-Daten vorhanden. Erst einen Lauf mit Datums-OCR abschließen.'), parent=self)

    def show_mcp(self):
        dialog = protect_window(ctk.CTkToplevel(self))
        dialog.title('VHS Studio · MCP')
        dialog.geometry('780x540')
        dialog.transient(self)
        exe = Path(os.environ.get('VHS_STUDIO_EXE',sys.executable)).resolve() if os.environ.get('VHS_STUDIO_BOOTSTRAP')=='1' else Path(sys.executable).resolve()
        command = [str(exe)]
        if not getattr(sys, 'frozen', False) and os.environ.get('VHS_STUDIO_BOOTSTRAP')!='1':
            command.append(str(resource_root()/'app.py'))
        config = {'mcpServers': {'vhs-studio': {'command': str(exe), 'args': command[1:] + ['--mcp']}}}
        info = 'Diese EXE mit --mcp als lokalen stdio-MCP-Server eintragen. Optionen abfragen, Quellen prüfen, Läufe starten und Status/Logs live lesen.' if self.language == 'de' else 'Register this EXE with --mcp as a local stdio MCP server. Inspect options, scan folders, start runs and read live status/logs.'
        info += ('\n\nOhne MCP-Eintrag: Eine lokale KI kann --describe und --api aufrufen. Eine laufende GUI wird lokal unter %LOCALAPPDATA%/VHS Studio/instances vermerkt. Keine automatische Anmeldung bei KI-Apps. GUI-Läufe sind separat von API-/MCP-Läufen.' if self.language == 'de' else '\n\nWithout MCP registration: a local AI can use --describe and --api. Running GUI instances leave a local descriptor in %LOCALAPPDATA%/VHS Studio/instances. No automatic AI-client registration. GUI jobs are separate from API/MCP jobs.')
        self.label(dialog, info, 13, wraplength=650, justify='left').pack(padx=22, pady=18, anchor='w')
        box = ctk.CTkTextbox(dialog, font=('Consolas', 12))
        box.pack(fill='both', expand=True, padx=22)
        text = json.dumps(config, ensure_ascii=False, indent=2)
        box.insert('1.0', text)

        def copy():
            self.clipboard_clear()
            self.clipboard_append(text)
        ctk.CTkButton(dialog, text='Konfiguration kopieren' if self.language == 'de' else 'Copy configuration', command=copy).pack(padx=22, pady=17, anchor='e')

    def help(self):
        text = HELP_EN if self.language == 'en' else HELP_DE
        text = OCR_PURPOSE[0 if self.language == 'de' else 1] + '\n\n' + text
        text += f'\n\nVHS Studio v{VERSION} · MIT\n' + ('Fremdkomponenten und Modell behalten ihre eigenen Lizenzen.' if self.language=='de' else 'Third-party tools and model weights retain their own licenses.')
        dialog = protect_window(ctk.CTkToplevel(self))
        dialog.title(self.t('So funktioniert’s'))
        dialog.geometry('780x640')
        dialog.minsize(620, 420)
        dialog.transient(self)
        dialog.configure(fg_color=BG)
        self.label(dialog, self.t('So funktioniert’s'), 20, weight='bold').pack(anchor='w', padx=24, pady=(22, 12))
        guide=ctk.CTkFrame(dialog,fg_color=PANEL)
        guide.pack(fill='x',padx=24,pady=(0,12))
        self.label(guide,self.t('Einführung und Hinweise'),15,weight='bold').pack(anchor='w',padx=14,pady=(10,4))
        enabled=tk.BooleanVar(value=self.guidance.enabled)
        def toggle_guidance():
            self.guidance.enabled=enabled.get()
            if not self.guidance.enabled and self.guidance.active:
                from vhs_studio.ui.ui_lifecycle import cancel_widget_timers
                cancel_widget_timers(self.guidance.active)
                self.guidance.active.destroy();self.guidance.active=None
            self.save_settings()
        ctk.CTkCheckBox(guide,text=self.t('Neue Funktionen beim ersten Öffnen kurz erklären'),
            variable=enabled,command=toggle_guidance).pack(anchor='w',padx=14,pady=6)
        def replay():
            self.guidance.enabled=True;self.guidance.reset()
            dialog.destroy()
            self.after(100,lambda:self.guidance.show('welcome',force=True))
        ctk.CTkButton(guide,text=self.t('Einführung erneut anzeigen'),command=replay,
            fg_color=EDGE).pack(anchor='w',padx=14,pady=(4,12))
        box = ctk.CTkTextbox(dialog, wrap='word', font=('Inter', 13), fg_color=PANEL, text_color=TEXT)
        box.pack(fill='both', expand=True, padx=24, pady=(0, 24))
        box.insert('1.0', text)
        box.configure(state='disabled')

    def test_ready(self):
        self.write(self.t('Oberfläche startbereit.'))
def main():
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('VHSStudio.Portable')
    except Exception:
        pass
    Studio().mainloop()

if __name__ == '__main__':
    main()
