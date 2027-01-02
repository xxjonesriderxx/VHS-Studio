import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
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
    run_startup(show_tray=True)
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
from vhs_studio.ui.ui_controls import MethodChoice, UpscaleMenu, WorkspaceTabs, SettingsSidebar, SettingsSlider, LanguageMenu
from vhs_studio.ui.ui_guidance import Guidance
from vhs_studio.media.models import DEFAULT_MODEL, MODEL_CHOICES
from vhs_studio.ui.ui_theme import BG, PANEL, EDGE, TEXT, MUTED, ACCENT, SELECTED, install
install()
from tkinter import filedialog, messagebox, ttk
import tkinter as tk
from vhs_studio.i18n import available_languages, display_key, translate
from vhs_studio.ocr.review import review_prompt
from vhs_studio.ui.app_identity import MAIN_WINDOW_TITLE
from vhs_studio.ui.ui_icons import icon
from vhs_studio.ui.ui_lifecycle import protect_window
from vhs_studio.data import preferences
from vhs_studio.data import archive_layout
from vhs_studio.app_version import VERSION
from vhs_studio.jobs.work_policy import normalize_mode
from vhs_studio.jobs import job_observer
from vhs_studio.ui.tape_progress import TapeProgress
ctk.set_appearance_mode('dark')
OUTPUT_PROFILES = {'av1':'ui.av1_10_bit', 'restoration':'ui.hevc_h_265_10_bit', 'compatible':'ui.h_264_8_bit'}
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

    def __init__(self, *, observe_job=None):
        from vhs_studio.ui.app_identity import initialize, install
        initialize()
        super().__init__()
        self.app_icon_path=install(self)
        self.saved_settings = preferences.load()
        if not isinstance(self.saved_settings, dict):
            self.saved_settings = {}
        self.language_choice=self.saved_settings.get('language_choice',self.saved_settings.get('language','system'))
        if self.language_choice not in ('system', *available_languages()):
            self.language_choice='system'
        self.language=preferences.system_language() if self.language_choice=='system' else self.language_choice
        self.title(self.t(MAIN_WINDOW_TITLE))
        area = (ctypes.c_long * 4)()
        if not ctypes.windll.user32.SystemParametersInfoW(0x30, 0, area, 0):
            area[:] = (0, 0, self.winfo_screenwidth(), self.winfo_screenheight()-48)
        width, height = min(1200, area[2]-area[0]-32), min(880, area[3]-area[1]-32)
        self.geometry(f'{width}x{height}+{area[0]+(area[2]-area[0]-width)//2}+{area[1]+(area[3]-area[1]-height)//2}')
        self.minsize(min(980, width), min(620, height))
        self.configure(fg_color=BG)
        self.proc = None
        self._stop_requested = False
        self._close_after_worker = False
        self._checkpoint_unavailable = False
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
        self.observed_job_id=observe_job
        self.observed_records=[]
        self.observed_view=None
        self.job_labels={}
        self.local_view=None
        self.auto_observe=observe_job is None
        self.next_job_refresh=0
        self.job_snapshots=JobSnapshotReader(lambda:job_observer.snapshot(self.observed_job_id))
        self.legacy_reader=JobSnapshotReader()
        self.thumbnail_reader = JobSnapshotReader()
        self.thumbnail_path = None
        self.thumbnails = {}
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
        self.update_poll_id = None
        self.update_requested = False
        self.settings_dialog = None
        self.settings_update_label = None
        self.settings_update_button = None
        self.after(2500, self.start_update_check)
        self.after(700, lambda:self.guidance.show('welcome'))
        if '--screenshot-test' in sys.argv:
            self.after(1500, self.test_ready)

    def t(self, key, **values):
        return translate(self.language, key, **values)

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
        self.label(header, 'ui.vhs_studio', 20).grid(row=0, column=1, sticky='w')
        self.version_label = self.label(header, f'v{VERSION} · MIT', 11, MUTED)
        self.version_label.grid(row=1, column=1, sticky='w')
        actions = ctk.CTkFrame(header, fg_color='transparent')
        actions.grid(row=0, column=2, rowspan=2, sticky='e')
        self.folder_icon, self.ai_icon, self.help_icon = icon('folder'), icon('ai'), icon('help')
        ctk.CTkButton(actions, text=self.t('ui.open_output'), image=self.folder_icon, width=152, height=36, fg_color='transparent', hover_color=EDGE, command=self.open_output).grid(row=0, column=0, padx=(0, 8))
        self.helpbutton = ctk.CTkButton(actions, text=self.t('ui.how_it_works'), image=self.help_icon, width=152, height=36, fg_color='transparent', hover_color=EDGE, command=self.help)
        self.helpbutton.grid(row=0, column=1, padx=(0, 8))
        self.settings_icon=icon('settings')
        self.settings_button=ctk.CTkButton(actions,text=self.t('ui.settings'),image=self.settings_icon,width=152,height=36,fg_color='transparent',hover_color=EDGE,command=self.show_settings)
        self.settings_button.grid(row=0,column=2)

        # The setup scrolls independently; results and run controls stay in view.
        self.body = SettingsSidebar(self, width=312, fg_color=PANEL, corner_radius=8,
            scrollbar_button_color=EDGE, scrollbar_button_hover_color=MUTED)
        self.body.grid(row=1, column=0, sticky='nsew', padx=(16, 8))
        self.body.grid_columnconfigure(0, weight=1)
        paths = self.section('01', 'ui.recordings_and_destination', 0)
        paths.grid_columnconfigure(0, weight=1)
        self.label(paths, 'ui.recordings', 12, MUTED).grid(row=0, column=0, sticky='w', pady=(0, 4))
        self.source = ctk.CTkEntry(paths, width=220, height=36, placeholder_text=self.t('ui.recordings_folder'))
        self.source.grid(row=1, column=0, sticky='ew')
        self.source.bind('<KeyRelease>', lambda e:self.invalidate())
        self.source_button = ctk.CTkButton(paths, text='', image=self.folder_icon, width=36, height=36, command=lambda:self.browse(self.source))
        self.source_button.grid(row=1, column=1, padx=(8, 0))
        self.recursive = ctk.CTkCheckBox(paths, text=self.t('ui.include_subfolders'), font=('Inter', 12), checkbox_width=18, checkbox_height=18, command=self.invalidate)
        self.recursive.select()
        self.recursive.grid(row=2, column=0, columnspan=2, sticky='w', pady=(8, 16))
        self.label(paths, 'ui.save_to', 12, MUTED).grid(row=3, column=0, sticky='w', pady=(0, 4))
        self.mode = ctk.CTkOptionMenu(paths, values=[self.t('ui.export_to_an_output_folder'), self.t('ui.update_family_archive')], width=268, height=36, command=self.mode_changed)
        self.mode.grid(row=4, column=0, columnspan=2, sticky='ew')
        self.label(paths, 'ui.destination', 12, MUTED).grid(row=5, column=0, sticky='w', pady=(12, 4))
        self.output = ctk.CTkEntry(paths, width=220, height=36, placeholder_text=self.t('ui.output_folder'))
        self.output.grid(row=6, column=0, sticky='ew')
        self.output.bind('<KeyRelease>', lambda e:self.invalidate())
        self.output_button = ctk.CTkButton(paths, text='', image=self.folder_icon, width=36, height=36, command=lambda:self.browse(self.output))
        self.output_button.grid(row=6, column=1, padx=(8, 0))
        self.mode_hint = self.label(paths, 'ui.verified_mp4s_in_the_output_folder', 12, MUTED, wraplength=272, justify='left')
        self.mode_hint.grid(row=7, column=0, columnspan=2, sticky='w', pady=(8, 0))

        steps = self.section('02', 'ui.choose_restoration', 2)
        steps.grid_columnconfigure(0, weight=1)
        self.deint = ctk.CTkSwitch(steps, text=self.t('ui.correct_interlacing'), font=('Inter', 14), command=self.invalidate)
        self.deint.select()
        self.deint.grid(row=0, column=0, sticky='w')
        self.label(steps, 'ui.smoother_movement_fewer_comb_artefacts', 12, MUTED, wraplength=272, justify='left').grid(row=1, column=0, sticky='w', pady=(4, 12))
        self.method = MethodChoice(steps, values=['QTGMC', 'BWDIF'], command=lambda _:self.invalidate())
        self.method.grid(row=2, column=0, sticky='ew')
        self.replace = ctk.CTkCheckBox(steps, text=self.t('ui.replace_bwdif_versions'), font=('Inter', 12), checkbox_width=18, checkbox_height=18, command=self.invalidate)
        self.replace.grid(row=3, column=0, sticky='w', pady=(12, 20))
        ctk.CTkFrame(steps, height=1, fg_color=EDGE).grid(row=4, column=0, sticky='ew', pady=(0, 20))
        self.upscale = ctk.CTkSwitch(steps, text=self.t('ui.enhance_details'), font=('Inter', 14), command=self.invalidate)
        self.upscale.grid(row=5, column=0, sticky='w')
        self.upscale_choice = tk.StringVar(value=DEFAULT_MODEL)
        self.upscale_model = UpscaleMenu(steps, values=list(MODEL_CHOICES), variable=self.upscale_choice,
                                         highlight=self.update_upscale_help, height=36, command=lambda _:self.invalidate())
        self.upscale_model.grid(row=7, column=0, sticky='ew', pady=(4, 20))
        for widget in (self.upscale, self.upscale_model):
            widget.bind('<FocusIn>', self.ensure_focus_visible)
            widget.bind('<FocusIn>', lambda _, w=widget: w.configure(text_color=ACCENT))
            widget.bind('<FocusOut>', lambda _, w=widget: w.configure(text_color=TEXT))
        self.upscale.bind('<space>', self.upscale.toggle)
        self.upscale_model.bind('<Return>', self.upscale_model._clicked)
        self.upscale_model.bind('<space>', self.upscale_model._clicked)
        self.upscale_model.bind('<Up>', self.change_upscale_model)
        self.upscale_model.bind('<Down>', self.change_upscale_model)
        self.upscale_hint = self.label(steps, 'ui.upscale_auto_hint', 12, MUTED, wraplength=272, justify='left', height=60)
        self.upscale_hint.grid(row=6, column=0, sticky='w', pady=(4, 0))
        ctk.CTkFrame(steps, height=1, fg_color=EDGE).grid(row=8, column=0, sticky='ew', pady=(0, 20))
        self.ocr = ctk.CTkSwitch(steps, text=self.t('ui.read_date_stamps'), font=('Inter', 14), command=self.invalidate)
        self.ocr.grid(row=9, column=0, sticky='w')
        self.ocr_hint = self.label(steps, 'ui.find_different_recording_dates_recognition_provides', 12, MUTED, wraplength=272, justify='left')
        self.ocr_hint.grid(row=10, column=0, sticky='w', pady=(4, 12))
        self.rate_label = self.label(steps, 'ui.default_scan_frequency', 12)
        self.rate_label.grid(row=11, column=0, sticky='w', pady=(0, 8))
        self.rate = SettingsSlider(steps, from_=0, to=4, number_of_steps=4, command=self.rate_changed)
        self.rate.set(2)
        self.rate.grid(row=12, column=0, sticky='ew')
        self.label(steps, 'ui.findings_only_no_automatic_cutting', 11, MUTED, wraplength=272).grid(row=13, column=0, sticky='w', pady=(8, 12))
        self.ocr_options_button = ctk.CTkButton(steps, text=self.t('ui.set_up_camera_ocr'), height=32, command=self.show_ocr_options)
        self.ocr_options_button.grid(row=14, column=0, sticky='ew')

        run = self.section('03', 'ui.output_and_processing', 4)
        run.grid_columnconfigure(0, weight=1)
        self.label(run, 'ui.video_format', 12, MUTED).grid(row=0, column=0, sticky='w', pady=(0, 4))
        self.output_profile = ctk.CTkOptionMenu(run, values=[self.t(label) for label in OUTPUT_PROFILES.values()], height=36, command=lambda _:self.invalidate())
        self.output_profile.set(self.t(OUTPUT_PROFILES['restoration']))
        self.output_profile.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(0, 12))
        self.cpu_names = ['ui.in_the_background', 'ui.finish_quickly']
        self.label(run, 'ui.work_policy', 12, MUTED).grid(row=2, column=0, sticky='w', pady=(0, 4))
        self.cpu = ctk.CTkOptionMenu(run, values=[self.t(x) for x in self.cpu_names], height=36, command=self.policy_changed)
        self.cpu.grid(row=3, column=0, columnspan=2, sticky='ew', pady=(0, 8))
        self.label(run, 'ui.in_the_background_other_apps_take', 12, MUTED, wraplength=272, justify='left').grid(row=4,column=0,columnspan=2,sticky='w',pady=(0,16))
        self.label(run, 'ui.job_scope', 12, MUTED).grid(row=5, column=0, sticky='w', pady=(0,4))
        self.scope=ctk.CTkOptionMenu(run,values=[self.t('ui.all_pending_recordings'),self.t('ui.limit_the_number')],height=36,command=self.scope_changed)
        self.scope.grid(row=6,column=0,columnspan=2,sticky='ew',pady=(0,8))
        self.limit = ctk.CTkEntry(run, width=64, height=36)
        self.limit.insert(0, '2')
        self.limit.grid(row=7, column=1, sticky='e')
        self.limit.bind('<KeyRelease>', lambda e:self.invalidate())
        self.limit_label=self.label(run,'ui.at_most',12,MUTED)
        self.limit_label.grid(row=7,column=0,sticky='w')
        self.limit.grid_remove();self.limit_label.grid_remove()

        center = ctk.CTkFrame(self, fg_color='transparent')
        center.grid(row=1, column=1, sticky='nsew', padx=(16, 24))
        center.grid_columnconfigure(1, weight=1)
        center.grid_rowconfigure(4, weight=1)
        self.queue_title = self.label(center, 'ui.your_recordings', 30)
        self.queue_title.configure(font=('Georgia', 30))
        self.queue_title.grid(row=0, column=0, sticky='w', pady=(8, 4))
        subtitle = self.label(center, 'ui.check_compare_watch_again', 14, MUTED)
        subtitle.grid(row=1, column=0, sticky='w', pady=(0, 20))
        tools = ctk.CTkFrame(center, fg_color='transparent')
        tools.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(0, 12))
        self.preview_button = ctk.CTkButton(tools, text=self.t('preview.try_a_short_excerpt'), width=144, height=36, fg_color=EDGE, command=self.show_preview)
        self.preview_button.pack(side='left', padx=(0, 8))
        self.plan_button = ctk.CTkButton(tools, text=self.t('ui.processing_plan'), width=104, height=36, fg_color='transparent', border_width=1, border_color=EDGE, command=self.show_preflight)
        self.plan_button.pack(side='left')
        self.jobs_button=ctk.CTkButton(tools, text=self.t('ui.jobs_2'), width=80, height=36, fg_color='transparent', command=self.show_jobs)
        self.jobs_button.pack(side='right')

        def fit_header(event):
            short = center.winfo_height() < 500
            label_width = max(self.queue_title.winfo_reqwidth(), subtitle.winfo_reqwidth())
            inline = short and center.winfo_width() >= label_width + tools.winfo_reqwidth() + 32
            self.queue_title.grid_configure(pady=(0, 0) if short else (8, 4))
            subtitle.grid_configure(pady=(0, 8 if inline else 0) if short else (0, 20))
            if inline:
                tools.grid(row=0, column=1, columnspan=1, rowspan=2, sticky='ew', padx=(24, 0), pady=(0, 8))
            else:
                tools.grid(row=2, column=0, columnspan=2, rowspan=1, sticky='ew', padx=0, pady=(0, 6 if short else 12))

        center.bind('<Configure>', fit_header, add='+')
        self.queue_title.bind('<Configure>', fit_header, add='+')
        self.job_bar=ctk.CTkFrame(center,fg_color=PANEL)
        self.job_bar.grid(row=3,column=0,columnspan=2,sticky='ew',pady=(0,8))
        self.job_bar.grid_columnconfigure(1,weight=1)
        self.job_count=self.label(self.job_bar,'ui.jobs',12,MUTED)
        self.job_count.grid(row=0,column=0,padx=(12,8),pady=(8,4),sticky='w')
        self.job_choice=ctk.CTkOptionMenu(self.job_bar,values=[self.t('ui.my_job')],height=32,command=self.choose_job)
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
        self.tabs.grid(row=4, column=0, columnspan=2, sticky='nsew')
        queue_tab = self.tabs.add(self.t('ui.files'))
        log_tab = self.tabs.add(self.t('ui.log'))
        stamps = self.tabs.add(self.t('ui.date_findings'))
        tape = self.tabs.add(self.t('review.recording_notes'))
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
        style.configure('Files.VHS.Treeview', rowheight=74)
        style.layout('Files.VHS.Treeview.Item', [('Treeitem.image', {'sticky': ''})])
        self.tree = ttk.Treeview(queue_tab, columns=('name', 'length', 'action', 'status'),
                                 show='tree headings', style='Files.VHS.Treeview', height=2)
        self.tree.column('#0', width=120, minwidth=70, stretch=False)
        for key, title, width in [('name', self.t('ui.recording'), 200), ('length', self.t('ui.duration'), 72), ('action', self.t('ui.processing'), 235), ('status', 'Status', 100)]:
            self.tree.heading(key, text=title, anchor='w')
            self.tree.column(key, width=width, minwidth={'name': 140, 'action': 165}.get(key, 65), stretch=key in ('name', 'action'))

        self.compact_files = False
        def fit_thumbnails(event):
            compact = event.width < 670 or event.height < 174
            if compact != self.compact_files:
                self.compact_files = compact
                style.configure('Files.VHS.Treeview', rowheight=42 if compact else 74)
                self.tree.column('#0', width=70 if compact else 120)

        self.tree.bind('<Configure>', fit_thumbnails)
        self.tree.grid(row=0, column=0, sticky='nsew')
        horizontal = ctk.CTkScrollbar(queue_tab, orientation='horizontal', command=self.tree.xview)
        horizontal.grid(row=1, column=0, sticky='ew')
        self.tree.configure(xscrollcommand=horizontal.set)
        self.empty_queue=ctk.CTkFrame(queue_tab, fg_color=BG, corner_radius=0)
        self.empty_cassette = icon('cassette', size=(176,176))
        ctk.CTkLabel(self.empty_queue,text='',image=self.empty_cassette).pack(pady=(0, 12))
        title=self.label(self.empty_queue, 'ui.your_collection_starts_here', 24)
        title.configure(font=('Georgia',24))
        title.pack()
        self.label(self.empty_queue, 'ui.choose_your_recordings_folder_on_the', 13, MUTED, justify='center').pack(pady=(8,0))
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
        self.copy_data_button = ctk.CTkButton(exportbar, text=self.t('ui.copy_findings'), width=145, height=32, fg_color=EDGE, command=lambda: self.copy_ocr(False))
        self.copy_data_button.pack(side='left', padx=(0, 8))
        self.copy_prompt_button = ctk.CTkButton(exportbar, text=self.t('ui.copy_ai_review_prompt'), width=175, height=32, fg_color=EDGE, command=lambda: self.copy_ocr(True))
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
        self.status = self.label(footer, self.t('ui.choose_a_source_and_check_the'), 14, wraplength=480, justify='left')
        self.status.grid(row=0, column=0, sticky='w')
        self.detail = self.label(footer, self.t('ui.required_components_are_checked_on_first'), 11, MUTED, wraplength=480, justify='left')
        self.detail.grid(row=1, column=0, sticky='w', pady=(3, 8))
        self.progress = TapeProgress(footer, height=88, progress_color=ACCENT, fg_color=BG)
        self.progress.set(0)
        self.progress.grid(row=2, column=0, sticky='ew', padx=(0, 18))
        self.notifications=tk.BooleanVar(value=True)
        buttons = ctk.CTkFrame(footer, fg_color='transparent')
        buttons.grid(row=0, column=1, rowspan=3, sticky='e')
        self.scan_button = ctk.CTkButton(buttons, text=self.t('ui.check_files'), width=135, height=44, fg_color=EDGE, hover_color='#48443e', command=self.scan)
        self.scan_button.grid(row=0, column=0, padx=(0, 8))
        self.start_button = ctk.CTkButton(buttons, text=self.t('ui.start_restoration'), width=174, height=44, fg_color=EDGE, hover_color='#e8cc9c', text_color=BG, text_color_disabled=MUTED, font=('Inter', 13, 'bold'), state='disabled', command=self.start)
        self.start_button.grid(row=0, column=1)
        self.stop_button = ctk.CTkButton(buttons, text=self.t('ui.stop_run'), width=100, height=32, fg_color='transparent', text_color=MUTED, hover_color=EDGE, command=self.stop, state='disabled')
        self.stop_button.grid(row=1, column=1, sticky='e', pady=(5, 0))
        self.pause_button = ctk.CTkButton(buttons, text=self.t('ui.pause_after_this_video'), width=160, height=32, fg_color='transparent', text_color=MUTED, hover_color=EDGE, command=self.pause_after_video, state='disabled')
        self.pause_button.grid(row=1, column=0, sticky='w', pady=(5, 0))
        self.options = [self.source, self.output, self.mode, self.source_button, self.output_button, self.deint, self.method, self.replace, self.upscale, self.upscale_model, self.ocr, self.recursive, self.limit, self.scope, self.rate, self.output_profile,self.ocr_options_button]
        self.tooltips = []
        self.tooltips.append(Tooltip(self.source_button, self.t('ui.choose_recordings_folder')))
        self.tooltips.append(Tooltip(self.output_button, self.t('ui.choose_destination_folder')))
        for name in ('source', 'output', 'mode', 'deint', 'method', 'replace', 'upscale', 'ocr', 'limit'):
            self.tooltips.append(Tooltip(getattr(self, name), self.t(f'tooltip.{name}')))
        self.tooltips.append(Tooltip(self.ocr_hint, self.t('tooltip.ocr')))
        self.tooltips.append(Tooltip(self.cpu,self.t('tooltip.cpu')))
        self.tooltips.append(Tooltip(self.settings_button,self.t('ui.settings')))
        for widget, key in ((self.rate, 'rate'), (self.copy_data_button, 'copydata'), (self.copy_prompt_button, 'copyprompt')):
            self.tooltips.append(Tooltip(widget, self.t(f'tooltip.{key}')))
        self.tooltips.append(Tooltip(self.output_profile,self.t('ui.av1_and_hevc_h_265_store')))
        self.upscale_tooltip = Tooltip(self.upscale_model, self.t('tooltip.upscale_auto'))
        self.upscale_choice.trace_add('write', lambda *_: self.update_upscale_help())
        for sequence in ('<Tab>', '<Shift-Tab>'):
            self.bind(sequence, lambda event:self.after_idle(self.ensure_focus_visible), add='+')
        self.after(50, lambda: self.focus_force())

    def work_mode(self):
        return 'full' if self.cpu.get()==self.t('ui.finish_quickly') else 'background'

    def policy_changed(self, value=None):
        if self.observed_view:
            from vhs_studio.jobs import local_jobs
            try:
                local_jobs.set_policy(self.observed_job_id, mode=self.work_mode())
            except (OSError,ValueError,KeyError) as error:
                messagebox.showerror(self.t('ui.work_policy'),str(error),parent=self)
            return
        if self.proc and not self.scanning:
            from vhs_studio.jobs import local_jobs
            try:
                if self.active_job_id:
                    local_jobs.set_policy(self.active_job_id, mode=self.work_mode())
                elif self.temp:
                    preferences.write_json(self.temp/'policy.json', dict(mode=self.work_mode()))
                self.write(self.t('ui.work_policy_changed_for_the_active'))
            except (OSError,ValueError) as error:
                messagebox.showerror(self.t('ui.work_policy'),str(error),parent=self)
                return
        self.save_settings()

    def scope_changed(self, value=None):
        limited=self.scope.get()==self.t('ui.limit_the_number')
        for widget in (self.limit,self.limit_label):
            widget.grid() if limited else widget.grid_remove()
        self.invalidate()

    def show_settings(self, *, geometry=None, scroll=0):
        dialog=protect_window(ctk.CTkToplevel(self))
        self.settings_dialog = dialog
        dialog.title(self.t('ui.settings'))
        dialog._vhs_keep_position = geometry is not None
        dialog.geometry(geometry or '680x700');dialog.minsize(620,540);dialog.transient(self)
        body=ctk.CTkScrollableFrame(dialog,fg_color=BG)
        body.pack(fill='both',expand=True,padx=20,pady=(20,12))
        body.grid_columnconfigure(0,weight=1)
        self.label(body,'ui.general',20).grid(row=0,column=0,sticky='w',padx=12,pady=(8,16))
        language_row=ctk.CTkFrame(body,fg_color='transparent')
        language_row.grid(row=1,column=0,sticky='ew',padx=12,pady=(0,8))
        language_row.grid_columnconfigure(0,weight=1)
        self.label(language_row,'ui.language',14).grid(row=0,column=0,sticky='w')
        choices={self.t('ui.windows_display_language'):'system',**{translate(code, 'language.name'): code
                     for code in available_languages()}}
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
        self.label(body,'app.system_language_help',12,MUTED,wraplength=540,justify='left').grid(row=2,column=0,sticky='w',padx=12,pady=(0,20))
        notifications=ctk.CTkCheckBox(body,text=self.t('ui.windows_notifications'),variable=self.notifications,command=self.save_settings)
        notifications.grid(row=3,column=0,sticky='w',padx=12,pady=(0,12))
        introduction=tk.BooleanVar(value=self.guidance.enabled)
        def update_intro():
            self.guidance.enabled=introduction.get();self.save_settings()
        ctk.CTkCheckBox(body,text=self.t('ui.explain_new_features_when_first_opened'),variable=introduction,command=update_intro).grid(row=4,column=0,sticky='w',padx=12,pady=(0,12))
        ctk.CTkButton(body,text=self.t('ui.show_introduction_again'),command=lambda:(self.guidance.reset(),dialog.destroy(),self.guidance.show('welcome',force=True)),fg_color=EDGE).grid(row=5,column=0,sticky='w',padx=12,pady=(0,24))
        self.label(body,'ui.continue_after_sign_in',20).grid(row=6,column=0,sticky='w',padx=12,pady=(0,8))
        profile=preferences.read_json(preferences.state_dir()/'autostart.json')
        enabled=bool(profile.get('enabled'))
        text=self.t('ui.auto_start_is_enabled' if enabled else 'ui.auto_start_is_disabled')
        self.label(body,text,13,MUTED).grid(row=7,column=0,sticky='w',padx=12)
        self.label(body,'ui.uses_a_saved_copy_of_the',13,MUTED,wraplength=540,justify='left').grid(row=8,column=0,sticky='w',padx=12,pady=(4,12))
        if enabled:
            cfg=profile.get('config',{})
            self.label(body,str(cfg.get('source',''))+' → '+str(cfg.get('output','')),12,MUTED,wraplength=540,justify='left').grid(row=9,column=0,sticky='w',padx=12,pady=(0,12))
        ctk.CTkButton(body,text=self.t('ui.set_up_auto_start'),command=lambda:(dialog.destroy(),self.show_autostart()),fg_color=EDGE).grid(row=10,column=0,sticky='w',padx=12,pady=(0,24))
        self.label(body,'ui.connections_and_components',20).grid(row=11,column=0,sticky='w',padx=12,pady=(0,12))
        row=ctk.CTkFrame(body,fg_color='transparent');row.grid(row=12,column=0,sticky='ew',padx=12,pady=(0,12))
        ctk.CTkButton(row,text=self.t('app.ai_mcp'),image=self.ai_icon,command=lambda:(dialog.destroy(),self.show_mcp()),width=160).pack(side='left',padx=(0,12))
        ctk.CTkButton(row,text=self.t('ui.components'),command=lambda:(dialog.destroy(),self.show_components()),width=160).pack(side='left')
        footer = ctk.CTkFrame(dialog, fg_color='transparent')
        footer.pack(fill='x', padx=24, pady=(0, 16))
        footer.grid_columnconfigure(0, weight=1)
        self.label(footer, f'VHS Studio · v{VERSION} · MIT', 12, MUTED).grid(row=0, column=0, sticky='w')
        self.settings_update_button = ctk.CTkButton(
            footer, width=216, height=36, fg_color=EDGE, border_color=ACCENT,
            command=lambda: self.start_update_check(manual=True))
        button = self.settings_update_button
        for binding in ('<Return>', '<space>'):
            button._canvas.bind(binding, lambda _: button.invoke())
        button._canvas.bind('<FocusIn>', lambda _: button.configure(border_width=1))
        button._canvas.bind('<FocusOut>', lambda _: button.configure(border_width=0))
        self.settings_update_button.grid(row=0, column=1, sticky='e', padx=(12, 0))
        ctk.CTkButton(footer, text=self.t('ui.close'), command=dialog.destroy, width=100, height=36).grid(
            row=0, column=2, sticky='e', padx=(12, 0))
        self.settings_update_label = self.label(footer, '', 12, MUTED, justify='left', wraplength=500)
        self.settings_update_label.grid(row=1, column=0, columnspan=3, sticky='w', pady=(8, 0))
        self.render_update()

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
        if widget.master in (self.upscale, self.upscale_model):
            y = self.upscale.winfo_rooty()-canvas.winfo_rooty()
            bottom = self.upscale_model.winfo_rooty()+self.upscale_model.winfo_height()-canvas.winfo_rooty()
        delta = y-10 if y < 10 else bottom-canvas.winfo_height()+10 if bottom > canvas.winfo_height()-10 else 0
        if delta:
            canvas.yview_moveto(canvas.yview()[0]+delta/bounds[3])

    def write(self, text, **values):
        self.log.configure(state='normal')
        self.log.insert('end', time.strftime('%H:%M:%S') + '  ' + self.t(text, **values) + '\n')
        self.log.see('end')
        self.log.configure(state='disabled')

    def invalidate(self):
        if self.proc:
            return
        self.plan = []
        self.start_button.configure(state='disabled')
        self.sync_controls()
        self.status.configure(text=self.t('ui.settings_changed_check_the_files'))

    def change_upscale_model(self, event):
        if self.upscale_model.cget('state') == 'normal':
            values = self.upscale_model.cget('values')
            index = values.index(self.upscale_model.get()) + (1 if event.keysym == 'Down' else -1)
            self.upscale_model.set(values[index % len(values)])
            self.invalidate()
        return 'break'

    def update_upscale_help(self, model=None):
        key = (model or self.upscale_model.get()).lower().replace('-', '_')
        details = self.t(f'tooltip.upscale_{key}')
        self.upscale_hint.configure(text=details if model else self.t(f'ui.upscale_{key}_hint'))
        self.upscale_tooltip.leave()
        self.upscale_tooltip.text = details

    def sync_controls(self):
        busy=bool(self.proc)
        self.preview_button.configure(state='normal' if self.plan and not busy else 'disabled')
        self.plan_button.configure(state='normal' if self.plan and not busy else 'disabled')
        self.method.configure(state='normal' if not busy and self.deint.get() else 'disabled')
        editable = not busy and not self.observed_view
        self.upscale._canvas.configure(takefocus=int(editable))
        enabled = editable and bool(self.upscale.get())
        self.upscale_model.configure(state='normal' if enabled else 'disabled')
        self.upscale_model._canvas.configure(takefocus=int(enabled))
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
            self.cpu.configure(state='normal' if self.observed_view['can_set_policy'] else 'disabled')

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
            self.text_dialog(self.t('ui.processing_plan'), report(cfg, jobs, self.language))
        except Exception as exc:
            messagebox.showerror(self.t('ui.processing_plan'), str(exc), parent=self)

    def show_components(self):
        from vhs_studio.media.preflight import components_text
        cfg = dict(deinterlace=bool(self.deint.get()), replace=bool(self.replace.get()),
                   method=self.method.get(), upscale=bool(self.upscale.get()), upscale_model=self.upscale_model.get())
        self.text_dialog(self.t('ui.components'), components_text(self.language, cfg))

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
                raise ValueError(self.t('ui.enable_deinterlacing_or_upscaling_for_a'))
            selection = self.tree.selection()
            selected = int(selection[0]) if selection else 0
            self.preview_dialog = PreviewDialog(self, list(self.plan), cfg, self.language, selected)
            self.preview_dialog.after(100,lambda:self.guidance.show('preview',self.preview_dialog))
        except Exception as exc:
            messagebox.showerror(self.t('preview.try_a_short_excerpt'), str(exc), parent=self)

    def poll_jobs(self):
        result=self.job_snapshots.take()
        if result is not None:
            records,error=result
            if error is None:self.update_jobs(records)
            else:
                self.job_bar.grid()
                self.job_count.configure(text=self.t('ui.cannot_read_jobs_right_now'))
        if time.monotonic()>=self.next_job_refresh and self.job_snapshots.request():
            self.next_job_refresh=time.monotonic()+1.5

    def update_jobs(self, records):
        self.observed_records=records
        count=sum(job_observer.active(row) for row in records)
        self.jobs_button.configure(text=self.t('ui.jobs_2')+(f' ({count})' if count else ''))
        self.job_count.configure(text=self.t('ui.count_running', count=count))
        labels={self.t('ui.my_job'):None}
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
            self.job_choice.set(self.t('ui.my_job'))
            self.job_context.configure(text=self.t('ui.this_window_shows_its_own_job'))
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
            self.job_choice.set(self.t('ui.my_job'))
            self.job_context.configure(text=self.t('ui.jobs_on_this_pc_are_detected'))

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
                selection=self.tree.selection(),scroll=self.tree.yview(),horizontal=self.tree.xview(),
                cpu_mode=self.work_mode())
        self.observed_job_id=record['id']
        current=job_observer.view(record,self.language)
        changed=(self.observed_view or {}).get('output')!=current['output']
        rows=[tuple(self.t(str(value)) for value in row) for row in current['rows']]
        if getattr(self,'observed_rows',None)!=(record['id'],rows):
            previous=getattr(self,'observed_rows',None)
            selected_paths=set()
            scroll=None
            if previous and previous[0]==record['id']:
                old_jobs=self.observed_view['jobs']
                selected_paths={old_jobs[int(key)].get('path',old_jobs[int(key)].get('input'))
                                for key in self.tree.selection() if int(key)<len(old_jobs)}
                scroll=self.tree.yview()
            self.tree.delete(*self.tree.get_children())
            for index,row in enumerate(rows):self.tree.insert('','end',iid=str(index),values=row)
            for index,job in enumerate(current['jobs']):
                if job.get('path',job.get('input')) in selected_paths:
                    self.tree.selection_add(str(index))
            if scroll:
                self.tree.yview_moveto(scroll[0])
            self.observed_rows=(record['id'],rows)
        self.observed_view=current
        self.cpu.set(self.t('ui.finish_quickly' if current['work_mode']=='full' else 'ui.in_the_background'))
        self.queue_title.configure(text=self.t('ui.background_job'))
        self.job_context.configure(text=self.t('ui.viewing_a_background_job_select_my')+'\n'+self.t('ui.destination_2')+current['output'])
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
        if changed and self.tabs.get()==self.t('ui.date_findings'):self.load_stamps(False)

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
            self.cpu.set(self.t('ui.finish_quickly' if saved['cpu_mode']=='full' else 'ui.in_the_background'))
        self.cpu.configure(state='normal')
        for widget in self.options:widget.configure(state='normal')
        if self.mode.get()==self.t('ui.update_family_archive'):
            self.output.configure(state='disabled');self.output_button.configure(state='disabled')
        self.scan_button.configure(state='normal');self.stop_button.configure(state='disabled')
        self.pause_button.configure(state='disabled')
        self.job_context.configure(text=self.t('ui.jobs_on_this_pc_are_detected'))
        self.sync_controls()
        if self.tabs.get()==self.t('ui.date_findings'):self.load_stamps(False)

    def show_jobs(self):
        from vhs_studio.ui.local_jobs_ui import open_jobs
        open_jobs(self, self.language, on_resume=self.resume_job)

    def resume_job(self, cfg):
        if self.proc:
            raise ValueError(self.t('ui.please_finish_the_active_job_first'))
        if self.preview_dialog and self.preview_dialog.winfo_exists():
            raise ValueError(self.t('ui.please_close_the_preview_window_first'))
        if self.observed_view:
            self.leave_observed_job()
        self.plan = cfg['jobs']
        self.tree.delete(*self.tree.get_children())
        for index, job in enumerate(self.plan):
            seconds = job['seconds']
            self.tree.insert('', 'end', iid=str(index), values=(job['name'], f'{int(seconds)//60}:{seconds%60:06.3f}', self.t(job['action']), self.t('ui.ready')))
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
                self.status.configure(text=self.t('ui.pause_not_set_job_stopped_or'))
                self.write(str(exc))
                return
            self.pause_button.configure(state='disabled')
            self.status.configure(text=self.t('local_jobs.pause_requested_after_the_current_video'))

    def browse(self, entry):
        folder = filedialog.askdirectory(title=self.t('ui.folder_with_vhs_recordings') if entry is self.source else self.t('ui.output_folder'), parent=self)
        if folder:
            entry.delete(0, 'end')
            entry.insert(0, folder)
            if entry is self.source and (not self.output.get()):
                default = Path(folder).parent / (Path(folder).name + ' – Aufbereitet')
                self.output.insert(0, str(default))
            if self.mode.get() == self.t('ui.update_family_archive'):
                self.mode_changed(self.mode.get())
            self.invalidate()

    def mode_changed(self, value):
        self.output.configure(state='normal')
        if value == self.t('ui.update_family_archive'):
            self.output.delete(0, 'end')
            self.output.insert(0, self.source.get())
            self.output.configure(state='disabled')
            self.output_button.configure(state='disabled')
            self.mode_hint.configure(text=self.t('ui.previous_versions_are_archived'))
        else:
            self.output_button.configure(state='normal')
            if self.output.get() == self.source.get():
                self.output.delete(0, 'end')
                if self.source.get():
                    p = Path(self.source.get())
                    self.output.insert(0, str(p.parent / (p.name + ' – Aufbereitet')))
            self.mode_hint.configure(text=self.t('ui.verified_mp4s_in_the_output_folder'))
        self.invalidate()

    def config(self):
        source = Path(self.source.get()).expanduser()
        if not self.source.get() or not source.is_dir():
            raise ValueError(self.t('ui.please_choose_an_existing_source_folder'))
        if not self.output.get():
            raise ValueError(self.t('ui.please_choose_an_output_folder'))
        output = Path(self.output.get()).expanduser()
        archive = self.mode.get() == self.t('ui.update_family_archive')
        if not archive and source.resolve() == output.resolve():
            raise ValueError(self.t('ui.please_choose_a_different_folder_for'))
        limit = int(self.limit.get()) if self.scope.get()==self.t('ui.limit_the_number') else 0
        if self.scope.get()==self.t('ui.limit_the_number') and limit < 1:
            raise ValueError(self.t('ui.choose_at_least_one_recording_or'))
        options = dict(deinterlace=bool(self.deint.get()), replace=bool(self.replace.get()), upscale=bool(self.upscale.get()), ocr=bool(self.ocr.get()))
        if not any(options.values()):
            raise ValueError(self.t('ui.please_enable_at_least_one_processing'))
        options.update(notifications=bool(self.notifications.get()),language=self.language,
            upscale_model=self.upscale_model.get(), output_profile=self.selected_output_profile())
        if self.ocr_profile is not None:
            options['ocr_profile'] = self.ocr_profile
        return dict(source=str(source.resolve()), output=str(output.resolve()), archive=archive, method=self.method.get(), recursive=bool(self.recursive.get()), limit=limit, cpu_mode=self.work_mode(), ocr_rate=[0.25, 0.5, 1.0, 2.0, 4.0][round(self.rate.get())], **options)

    def launch(self, cfg, scan):
        if self.observed_view:self.leave_observed_job()
        self.auto_observe=False
        if self.preview_dialog and self.preview_dialog.winfo_exists():
            raise ValueError(self.t('ui.please_close_the_preview_window_first'))
        self.active_job_id = None
        self.run_warnings = []
        from vhs_studio.jobs import local_jobs
        self.temp = Path(tempfile.mkdtemp(prefix='VHS-Studio-')) if scan else local_jobs.root()/uuid.uuid4().hex
        self.temp.mkdir(parents=True, exist_ok=True)
        self.events = self.temp / 'events.jsonl'
        self.events.touch()
        self.offset = 0
        self.scanning = scan
        self._stop_requested = False
        self._close_after_worker = False
        self._checkpoint_unavailable = False
        self.finished = False
        self.workspaces = []
        self.publishing = False
        cfg['scan_only'] = scan
        config = self.temp / 'config.json'
        config.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf8')
        self.run_config = cfg
        args = entry_command()
        args += ['--worker', str(config), str(self.events)]
        try:
            with (self.temp / 'error.log').open('w', encoding='utf8') as error:
                self.proc = subprocess.Popen(args, stdout=error, stderr=error, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            shutil.rmtree(self.temp, ignore_errors=True)
            raise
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
            self.thumbnails.clear()
            self.thumbnail_path = None
            self.queue_title.configure(text=self.t('ui.your_recordings'))
            self.status.configure(text=self.t('ui.checking_recordings'))
            self.write(self.t('ui.checking_source') + cfg['source'])
            self.launch(cfg, True)
        except Exception as exc:
            messagebox.showerror(self.t('ui.check_folder'), str(exc), parent=self)

    def start(self):
        if not self.plan:
            return
        try:
            cfg = self.config()
            cfg['jobs'] = self.plan
            self.jobs_done = 0
            self.write(self.t('run.started_count', count=len(self.plan)))
            self.launch(cfg, False)
        except Exception as exc:
            messagebox.showerror(self.t('ui.restoration'), str(exc), parent=self)

    def handle_event(self, event):
        kind = event['event']
        if kind == 'policy':
            self.write(self.t('ui.work_policy')+': '+self.t('ui.in_the_background' if event['mode']=='background' else 'ui.finish_quickly'))
            if event.get('warnings'):
                self.write(self.t('ui.priority_could_not_be_fully_applied')+', '.join(event['warnings']))
        elif kind == 'registered':
            self.active_job_id = event['job_id']
        elif kind == 'warning':
            self.run_warnings.append(event['message'])
            self.write(self.t('ui.notice') + event['message'])
            if event.get('checkpoint_unavailable'):
                self._checkpoint_unavailable = True
                self.detail.configure(text=self.t('run.resume_timing_unsupported'))
            else:
                self.detail.configure(text=self.t('ui.publication_notices_are_shown_in_the'))
                self.tabs.set(self.t('ui.log'))
        elif kind in ('paused','suspended'):
            self.finished = True
            self.status.configure(text=self.t('job_observer.resumable' if kind=='suspended'
                                             else 'ui.batch_paused_resume_remaining_recordings_from'))
            if kind=='paused':
                self.detail.configure(text=self.t('ui.completed_outputs_are_kept'))
            else:
                self.detail.configure(text=self.t('ui.resume_from_jobs'))
            self.write(self.status.cget('text'))
        elif kind == 'scan':
            self.status.configure(text=self.t('run.found_count', count=event['count']))
        elif kind == 'plan':
            self.plan = event['jobs']
            for i, job in enumerate(self.plan):
                seconds = int(job['seconds'])
                length = f'{int(seconds) // 60}:{seconds % 60:06.3f}'
                self.tree.insert('', 'end', iid=str(i), values=(job['name'], length, self.t(job['action']), self.t('ui.ready')))
            for error in event['errors']:
                self.write(error)
            self.queue_title.configure(text=self.t('ui.your_recordings'))
            if self.plan:
                status = (self.t('ui.one_recording_ready') if len(self.plan) == 1
                          else self.t('run.ready_count', count=len(self.plan)))
            else:
                status = self.t('ui.no_matching_recordings_found')
            self.status.configure(text=status)
            self.finished = True
        elif kind == 'job':
            self.publishing = False
            self._checkpoint_unavailable = False
            self.stop_button.configure(state='disabled' if self._stop_requested else 'normal')
            if 'recording' in event:
                job=event['recording']
                self.plan.append(job)
                seconds=int(job['seconds'])
                self.tree.insert('', 'end', iid=str(event['index']),
                                 values=(job['name'], f'{seconds//60}:{seconds%60:02d}', self.t(job['action']), ''))
            self.tree.set(str(event['index']), 'status', self.t('job_observer.running'))
            self.tree.see(str(event['index']))
            self.status.configure(text=event['name'])
            self.write('run.file_position', index=event['index'] + 1,
                       total=event['total'], name=event['name'])
        elif kind == 'workspace':
            self.workspaces.append(Path(event['path']))
        elif kind == 'progress':
            self.progress.set(event['progress'])
            if event['progress'] < 1:
                self.progress.start()
            if 'saved' in event:
                self._checkpoint_unavailable = False
                self.detail.configure(text=self.t('run.saved_progress', label=self.t(event['label']),
                                                  progress=event['progress']*100, saved=event['saved']*100))
            elif self._checkpoint_unavailable and event['label'] != 'Prüfsumme und Ablage':
                self.detail.configure(text=self.t('run.resume_timing_unsupported'))
            else:
                self.detail.configure(text=f"{self.t(event['label'])}  ·  {event['progress'] * 100:.0f} %")
            self.publishing = event['label'] == translate('de', 'ui.checksum_verification_and_publishing')
            self.stop_button.configure(state='disabled' if self.publishing or self._stop_requested else 'normal')
        elif kind == 'upscale_selection':
            self.write(event['message'])
        elif kind == 'result':
            self.tree.set(str(event['index']), 'status', self.t(event['status']))
            self.write(event['status'] + ' · ' + event['detail'])
            self.jobs_done += 1
            self.publishing = False
        elif kind == 'done':
            self.finished = True
            self.progress.configure(mode='determinate')
            self.progress.set(1)
            self.status.configure(text=self.t('run.finished_counts',
                                              successful=event['total'] - event['failed'], failed=event['failed']))
            self.detail.configure(text=self.t('ui.completed_with_notices_please_check_the') if self.run_warnings else self.t('ui.output_and_run_log_are_saved'))
            self.write(self.status.cget('text'))
        elif kind == 'cancelled':
            self.finished = True
            self.status.configure(text=self.t('ui.run_cancelled'))
            self.detail.configure(text=self.t('ui.completed_outputs_are_available_in_the'))
        elif kind == 'fatal':
            self.finished = True
            self.status.configure(text=self.t('ui.processing_could_not_be_completed'))
            self.write(event['message'])
            self.tabs.set(self.t('ui.log'))

    def poll_thumbnails(self):
        from PIL import ImageTk
        from vhs_studio.media import review_frames

        result = self.thumbnail_reader.take()
        if result is not None and self.thumbnail_path:
            frame, _ = result
            if frame is None:
                self.thumbnails[self.thumbnail_path] = None
            else:
                full = ImageTk.PhotoImage(frame, master=self.tree)
                frame.thumbnail((60, 34))
                self.thumbnails[self.thumbnail_path] = (full, ImageTk.PhotoImage(frame, master=self.tree))
            self.thumbnail_path = None
            if len(self.thumbnails) > 64:
                self.thumbnails.pop(next(iter(self.thumbnails)))

        jobs = self.observed_view['jobs'] if self.observed_view else self.plan
        if not jobs or not self.tree.winfo_ismapped() or not self.tree.exists('0'):
            return
        first, last = self.tree.yview()
        for index in range(round(first * len(jobs)), round(last * len(jobs))):
            job = jobs[index]
            path = job.get('input') or job.get('path')
            if not path:
                continue
            if path not in self.thumbnails:
                if self.thumbnail_path is None:
                    def read_frame(video=path, duration=job.get('seconds', 0)):
                        second = min(30, float(duration) * .1)
                        return review_frames.extract(video, second, size=(108, 62))

                    if self.thumbnail_reader.request(read_frame):
                        self.thumbnail_path = path
                continue
            images = self.thumbnails[path]
            if images:
                image = images[self.compact_files]
                row = str(index)
                if self.tree.item(row, 'image') != (str(image),):
                    self.tree.item(row, image=image)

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
            if not self.scanning and self.run_config.get('ocr') and self.tabs.get() == self.t('ui.date_findings') and time.monotonic() - self.last_stamps_refresh > 3:
                self.last_stamps_refresh = time.monotonic()
                self.load_stamps(notify=False)
            if self.proc.poll() is not None:
                self.progress.stop()
                self.progress.configure(mode='determinate')
                if not self.finished:
                    self.status.configure(text=self.t('ui.processing_ended_see_the_log_for'))
                    try:
                        self.write((self.temp / 'error.log').read_text('utf8', errors='replace')[-2000:])
                    except OSError:
                        pass
                if not self.scanning:
                    self.load_stamps()
                self.proc = None
                for option in self.options:
                    option.configure(state='normal')
                if self.mode.get() == self.t('ui.update_family_archive'):
                    self.output.configure(state='disabled')
                    self.output_button.configure(state='disabled')
                self.scan_button.configure(state='normal')
                self.start_button.configure(state='normal' if self.scanning and self.plan else 'disabled')
                self.stop_button.configure(state='disabled')
                self.pause_button.configure(state='disabled')
                self.publishing = False
                if self.scanning:
                    shutil.rmtree(self.temp, ignore_errors=True)
                self.sync_controls()
                if self._close_after_worker:
                    self._close_after_worker = False
                    self.after_idle(self.close)
            for tree,label in ((self.tree,self.empty_queue),):
                if tree.get_children():
                    label.place_forget()
        if time.monotonic()-self.last_stamps_refresh > 2 and self.tabs.get() == self.t('ui.date_findings'):
            self.last_stamps_refresh = time.monotonic()
            self.load_stamps(False)
        self.poll_thumbnails()
        self.after(150, self.poll)

    def stop(self, *, closing=False):
        if self.observed_view and not self.proc:
            if self.observed_view['can_cancel'] and not self.observed_view['publishing']:
                signal = self.stop_choice(self.observed_view.get('can_suspend', False))
                if signal:
                    self.signal_observed_job(signal)
            return
        if not self.proc or self.publishing or self._stop_requested:
            return
        signal = self.stop_choice(not self.scanning)
        if not signal:
            return
        if not self.proc:
            if closing:
                self.close()
            return
        try:
            (self.temp / signal).touch()
        except OSError as error:
            messagebox.showerror(self.t('ui.stop_run'),str(error),parent=self)
            return
        self._stop_requested = True
        self._close_after_worker = closing
        self.stop_button.configure(state='disabled')
        self.pause_button.configure(state='disabled')
        key = 'ui.saving_for_resume' if signal == 'suspend' else 'ui.stopping_the_run_safely'
        self.status.configure(text=self.t(key))
        self.write(self.t(key))

    def stop_choice(self, can_suspend):
        if can_suspend:
            choice = messagebox.askyesnocancel(self.t('ui.stop_run'),self.t('ui.stop_run_choices'),
                                               default=messagebox.YES,parent=self)
            return 'suspend' if choice is True else 'stop' if choice is False else None
        if messagebox.askyesno(self.t('ui.cancel_restoration'), self.t('ui.discard_the_current_temporary_output_and'), parent=self):
            return 'stop'

    def signal_observed_job(self, signal):
        from vhs_studio.jobs import local_jobs
        try:
            local_jobs.signal(self.observed_job_id,signal)
            self.observed_view['can_pause' if signal=='pause' else 'can_cancel']=False
            if signal=='suspend':
                self.observed_view['can_pause']=False
                self.observed_view['can_suspend']=False
                self.status.configure(text=self.t('ui.saving_for_resume'))
            self.sync_controls()
        except (OSError,ValueError,KeyError) as error:
            messagebox.showerror(self.t('ui.jobs_2'),str(error),parent=self)

    def destroy(self):
        if hasattr(self,'job_snapshots'):self.job_snapshots.close()
        if hasattr(self,'legacy_reader'):self.legacy_reader.close()
        if hasattr(self,'thumbnail_reader'):self.thumbnail_reader.close()
        super().destroy()

    def close(self):
        if any(getattr(window, 'saving', False) for window in self.open_dialogs()):
            messagebox.showinfo(self.t('ui.saving_in_progress'), self.t('ui.please_wait_until_the_review_has'), parent=self)
            return
        if self.proc:
            if self.publishing:
                messagebox.showinfo(self.t('ui.publishing_in_progress'), self.t('ui.the_verified_output_is_being_published'), parent=self)
                return
            self.stop(closing=True)
            return
        if self.tape_card.dirty() and not messagebox.askyesno(self.t('review.unsaved_recording_notes'),
                self.t('ui.discard_unsaved_notes_and_close_vhs'), parent=self):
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
            messagebox.showinfo(self.t('ui.output'), self.t('ui.please_choose_an_output_folder_first'), parent=self)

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
        heading=self.t('ui.imported_script_logs_historical_records')
        self.legacy_text[output]='\n\n'+heading+'\n\n'+text if text else ''
        if self.review_output()!=output:
            if self.tabs.get()==self.t('ui.log'):self.load_legacy_logs()
            return
        self.log.configure(state='normal')
        self.log.insert('end',self.legacy_text[output])
        self.log.see('1.0')
        self.log.configure(state='disabled')

    def tab_changed(self):
        if self.tabs.get() == self.t('ui.log'):
            self.load_legacy_logs()
        if self.tabs.get() == self.t('ui.date_findings'):
            self.load_stamps(False)
            self.guidance.show('findings')
        elif self.tabs.get() == self.t('review.recording_notes'):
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
        formatted = f'{rate:g}'.replace('.', self.t('language.decimal'))
        self.rate_label.configure(text=self.t('ui.scan_frequency') + f' · {formatted} ' + self.t('ui.fps'))

    def switch_language(self, language=None, *, choice=None):
        languages = available_languages()
        target = language or languages[(languages.index(self.language) + 1) % len(languages)]
        if target not in languages:
            raise ValueError('Unknown interface language.')
        self.language_choice=choice or target
        if target==self.language:
            self.save_settings()
            return
        previous = self.language
        def canonical(text):
            return display_key(previous, str(text))
        def trans(text):
            return self.t(canonical(text))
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
        self.jobs_button.configure(text=self.t('ui.jobs_2'))
        for old in old_tabs:
            new = trans(old)
            if old != new:
                self.tabs.rename(old, new)
        self.tabs.set(trans(current_tab))
        self.tabs._segmented_button.grid_configure(sticky='ew')
        for widget, value in selections:
            widget.set(trans(value))
        self.update_rate_label(self.rate.get())
        self.title(self.t(MAIN_WINDOW_TITLE))
        for tooltip in self.tooltips:
            tooltip.leave()
            tooltip.text=trans(tooltip.text)
            if tooltip.widget is self.cpu:
                tooltip.text=self.t('tooltip.cpu')
        self.update_upscale_help()
        self.review_workspace.set_language(self.language)
        self.tape_card.set_language(self.language)
        self.guidance.refresh_language()
        if self.observed_records:self.update_jobs(self.observed_records)
        self.save_settings()

    def settings_snapshot(self):
        return dict(language=self.language, language_choice=self.language_choice,source=self.source.get(), output=self.output.get(),
            **self.guidance.snapshot(),
            archive=self.mode.get()==self.t('ui.update_family_archive'), method=self.method.get(),
            **{k:bool(getattr(self,k).get()) for k in ('deint','replace','upscale','ocr','recursive','notifications')},
            upscale_model=self.upscale_model.get(), output_profile=self.selected_output_profile(),
            ocr_profile=self.ocr_profile,
            limit=self.limit.get() if self.scope.get()==self.t('ui.limit_the_number') else '0', max_files=self.limit.get(), rate=round(self.rate.get()),
            cpu_mode=self.local_view['cpu_mode'] if self.local_view else self.work_mode())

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
        self.mode.set(self.t('ui.update_family_archive') if saved.get('archive') else self.t('ui.export_to_an_output_folder'))
        if saved.get('method') in ('QTGMC','BWDIF'):
            self.method.set(saved['method'])
        model = saved.get('upscale_model')
        self.upscale_model.set(model if model in MODEL_CHOICES else DEFAULT_MODEL)
        for name in ('deint','replace','upscale','ocr','recursive'):
            if name in saved:
                getattr(self,name).select() if saved[name] else getattr(self,name).deselect()
        self.notifications.set(bool(saved.get('notifications',True)))
        mode=normalize_mode(saved.get('cpu_mode') or ('full' if saved.get('cpu')==2 else 'background'))
        self.cpu.set(self.t(self.cpu_names[1 if mode=='full' else 0]))
        limited=str(saved.get('limit','0')) not in ('0','')
        self.scope.set(self.t('ui.limit_the_number' if limited else 'ui.all_pending_recordings'))
        if not limited:
            self.limit.delete(0,'end');self.limit.insert(0,str(saved.get('max_files','2')))
        self.scope_changed(self.scope.get())
        self.rate.set(max(0,min(4,int(saved.get('rate',2)))))
        self.mode_changed(self.mode.get())
        self.rate_changed(self.rate.get())
        self.status.configure(text=self.t('ui.previous_settings_loaded_check_files'))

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
        if self.tabs.get()==self.t('ui.date_findings'):
            self.load_stamps(notify=False)
        self.sync_controls()
        self.after(2000,self.autosave)

    def updates_supported(self):
        return getattr(sys, 'frozen', False) or os.environ.get('VHS_STUDIO_BOOTSTRAP') == '1'

    def schedule_update_poll(self, delay):
        if self.update_poll_id is not None:
            self.after_cancel(self.update_poll_id)
        self.update_poll_id = self.after(delay, self.poll_update)

    def start_update_check(self, *, manual=False):
        if not self.updates_supported() or (not manual and (self.update_result or '--skip-update' in sys.argv)):
            return
        state, _ = self.update_result or ('idle', None)
        if state in ('checking', 'downloading', 'available', 'ready'):
            return
        if os.environ.get('VHS_STUDIO_OFFLINE') == '1':
            if manual:
                self.update_result = ('offline', None)
                self.render_update()
            return
        self.update_result = ('checking', None)
        self.render_update()
        import threading
        def check():
            try:
                from vhs_studio.runtime import app_updates
                info=app_updates.latest()
                if info:
                    self.update_info=info
                    self.update_result=('downloading',None)
                    staged=app_updates.stage(info)
                    self.update_result=('available' if manual else 'ready', staged)
                else:
                    self.update_result=('current',None)
            except Exception as error:
                self.update_result=('error',str(error))
        threading.Thread(target=check,daemon=True).start()
        self.schedule_update_poll(500)

    def jobs_block_update(self, *, refresh_jobs=False):
        from vhs_studio.jobs import local_jobs
        records = local_jobs.list_recent(1, include_running=True) if refresh_jobs else self.observed_records
        bootstrap = os.environ.get('VHS_STUDIO_BOOTSTRAP') == '1' and not getattr(sys, 'frozen', False)
        if self.proc and (self.scanning or not bootstrap or not any(
                row['id'] == self.active_job_id and row.get('live_update') for row in records)):
            return True
        return any(row.get('running') and not (bootstrap and row.get('live_update')) for row in records)

    def update_blocker(self, *, refresh_jobs=False):
        from vhs_studio.runtime import app_updates
        if self.jobs_block_update(refresh_jobs=refresh_jobs):
            return 'ui.update_ready_waiting_for_active_tasks'
        if self.tape_card.dirty():
            return 'ui.update_wait_for_notes'
        if any(not self.update_requested or dialog is not self.settings_dialog
               for dialog in self.open_dialogs()):
            return 'ui.update_wait_for_dialog'
        if app_updates.other_instances():
            return 'ui.update_wait_for_instance'
        return None

    def render_update(self, blocker=None):
        state, _ = self.update_result or ('idle', None)
        status_keys = {
            'checking': 'ui.checking_for_updates',
            'downloading': 'ui.downloading_update',
            'available': 'ui.update_version_available',
            'ready': blocker or 'ui.update_queued',
            'current': 'ui.up_to_date',
            'deferred': 'ui.update_deferred',
            'offline': 'ui.update_offline',
            'error': 'ui.update_check_failed',
            'failed': 'ui.admin_update_failed',
        }
        status = (self.t(status_keys[state], version=(self.update_info or {}).get('version', ''))
                  if state in status_keys else '')
        if state in ('downloading', 'ready'):
            self.version_label.configure(text=f'v{VERSION} · {status}')
        else:
            self.version_label.configure(text=f'v{VERSION} · MIT')
        if self.settings_update_button is None or not self.settings_update_button.winfo_exists():
            return
        supported = self.updates_supported()
        enabled = supported and state not in ('checking', 'downloading', 'available', 'ready')
        self.settings_update_button.configure(text=self.t('ui.check_for_updates'),
                                              state='normal' if enabled else 'disabled')
        self.settings_update_button._canvas.configure(takefocus=int(enabled))
        self.settings_update_label.configure(text=status if supported else self.t('ui.update_requires_exe'))

    def poll_update(self):
        self.update_poll_id = None
        state, payload = self.update_result or ('idle', None)
        blocker = self.update_blocker() if state == 'ready' else None
        self.render_update(blocker)
        if state in ('checking', 'downloading'):
            self.schedule_update_poll(500)
        elif state == 'available':
            if messagebox.askyesno(self.t('ui.update_title'),
                                   self.t('ui.confirm_update', version=self.update_info['version']),
                                   parent=self.update_dialog_parent()):
                self.update_requested = True
                self.update_result = ('ready', payload)
                self.schedule_update_poll(0)
            else:
                self.update_result = ('deferred', None)
            self.render_update()
        elif state == 'ready':
            from vhs_studio.runtime import app_updates
            if blocker:
                self.schedule_update_poll(1500)
                return
            try:
                blocker = self.update_blocker(refresh_jobs=True)
                if blocker:
                    self.render_update(blocker)
                    self.schedule_update_poll(1500)
                    return
                elevate = app_updates.needs_elevation()
                if elevate and not messagebox.askyesno(
                        self.t('ui.update_title'),
                        self.t('ui.admin_update_prompt', version=self.update_info['version']),
                        parent=self.update_dialog_parent()):
                    self.update_result = ('deferred', None)
                    self.render_update()
                    return
                self.save_settings()
                job_id = self.active_job_id if self.proc else self.observed_job_id
                if not job_id:
                    from vhs_studio.jobs import local_jobs
                    job_id = next((row['id'] for row in local_jobs.list_recent(1, include_running=True)
                                   if row.get('running') and row.get('live_update')), None)
                outcome = app_updates.launch_helper(
                    payload, self.update_info, elevate=elevate, language=self.language,
                    restart_args=['--observe-job', job_id] if job_id else None,
                    can_apply=lambda: self.update_blocker(refresh_jobs=True) is None
                    and (not self.proc or self.active_job_id == job_id))
                if outcome == 'cancelled':
                    self.update_result = ('deferred', None)
                    self.render_update()
                elif outcome == 'blocked':
                    self.schedule_update_poll(1500)
                else:
                    self.destroy()
            except Exception as error:
                self.update_failed(str(error))
        elif state == 'error':
            self.write(self.t('ui.update_check_unavailable') + payload)

    def update_dialog_parent(self):
        if self.settings_dialog is not None and self.settings_dialog.winfo_exists():
            return self.settings_dialog
        return self

    def update_failed(self, error):
        self.update_result = ('failed', None)
        self.render_update()
        self.write(self.t('ui.could_not_install_update') + error)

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
        dialog.title(self.t('ui.auto_start'))
        dialog.geometry('700x540')
        dialog.transient(self)
        try:
            active=preferences.startup_active()
        except Exception:
            active=False
        title='ui.auto_start_is_enabled' if active else 'ui.auto_start_is_disabled'
        self.label(dialog,self.t(title),19,weight='bold').pack(anchor='w',padx=24,pady=(22,12))
        tray_info = (self.t('app.click_the_vhs_studio_icon_in'))
        info=(self.t('app.runs_after_your_windows_sign_in'))
        self.label(dialog,tray_info+info+str(preferences.state_dir()),13,wraplength=645,justify='left').pack(anchor='w',padx=24,pady=8)
        status=preferences.read_json(preferences.state_dir()/'autostart-status.json')
        if status.get('state')=='waiting_for_network':
            self.label(dialog,'job_observer.waiting_for_network',13,MUTED).pack(anchor='w',padx=24,pady=8)
        if status:
            self.label(dialog,json.dumps(status,ensure_ascii=False)[:240],11,MUTED,wraplength=640,justify='left').pack(padx=24,pady=8)
        def apply(enabled):
            try:
                preferences.configure_startup(self.config() if enabled else None,enabled=enabled)
                self.save_settings()
                dialog.destroy()
                self.write(self.t('ui.auto_start_profile_saved') if enabled else self.t('ui.auto_start_disabled'))
            except Exception as error:
                messagebox.showerror(self.t('ui.auto_start'),str(error),parent=dialog)
        row=ctk.CTkFrame(dialog,fg_color='transparent')
        row.pack(side='bottom',fill='x',padx=24,pady=24)
        ctk.CTkButton(row,text=self.t('ui.disable'),fg_color=EDGE,command=lambda:apply(False)).pack(side='left')
        ctk.CTkButton(row,text=self.t('ui.apply_profile') if active else self.t('ui.enable_auto_start'),command=lambda:apply(True)).pack(side='right')

    def show_review(self):
        dialog = protect_window(ctk.CTkToplevel(self))
        dialog.title(self.t('ui.view_ai_review_prompt'))
        dialog.geometry('800x580')
        dialog.transient(self)
        folder = archive_layout.data_folder(self.output.get())
        try:
            if not self.output.get():
                raise ValueError('No destination')
            text = review_prompt(folder, self.language)
        except (OSError, ValueError):
            text = (self.t('app.preview_actual_paths_and_findings_appear'))
        box = ctk.CTkTextbox(dialog, wrap='word', font=('Inter', 13))
        box.pack(fill='both', expand=True, padx=20, pady=20)
        box.insert('1.0', text)
        box.configure(state='disabled')
        def copy():
            self.clipboard_clear()
            self.clipboard_append(text)
        ctk.CTkButton(dialog, text=self.t('ui.copy_ai_review_prompt'), command=copy).pack(pady=(0, 20))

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
            self.review_workspace.notice.configure(text=self.t('ui.ai_review_prompt_copied' if prompt else 'ui.findings_copied'))
        except (OSError, ValueError):
            messagebox.showinfo(self.t('ui.date_findings'), self.t('ui.no_ocr_data_yet_complete_a'), parent=self)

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
        info = self.t('app.register_this_exe_with_mcp_as')
        info += (self.t('app.without_mcp_registration_a_local_ai'))
        self.label(dialog, info, 13, wraplength=650, justify='left').pack(padx=22, pady=18, anchor='w')
        box = ctk.CTkTextbox(dialog, font=('Consolas', 12))
        box.pack(fill='both', expand=True, padx=22)
        text = json.dumps(config, ensure_ascii=False, indent=2)
        box.insert('1.0', text)

        def copy():
            self.clipboard_clear()
            self.clipboard_append(text)
        ctk.CTkButton(dialog, text=self.t('app.copy_configuration'), command=copy).pack(padx=22, pady=17, anchor='e')

    def help(self):
        text = self.t('help.ocr_purpose') + '\n\n' + self.t('help.overview')
        text += f'\n\nVHS Studio v{VERSION} · MIT\n' + (self.t('app.third_party_tools_and_model_weights'))
        dialog = protect_window(ctk.CTkToplevel(self))
        dialog.title(self.t('ui.how_it_works'))
        dialog.geometry('780x640')
        dialog.minsize(620, 420)
        dialog.transient(self)
        dialog.configure(fg_color=BG)
        self.label(dialog, self.t('ui.how_it_works'), 20, weight='bold').pack(anchor='w', padx=24, pady=(22, 12))
        guide=ctk.CTkFrame(dialog,fg_color=PANEL)
        guide.pack(fill='x',padx=24,pady=(0,12))
        self.label(guide,self.t('ui.introduction_and_guidance'),15,weight='bold').pack(anchor='w',padx=14,pady=(10,4))
        enabled=tk.BooleanVar(value=self.guidance.enabled)
        def toggle_guidance():
            self.guidance.enabled=enabled.get()
            if not self.guidance.enabled and self.guidance.active:
                from vhs_studio.ui.ui_lifecycle import cancel_widget_timers
                cancel_widget_timers(self.guidance.active)
                self.guidance.active.destroy();self.guidance.active=None
            self.save_settings()
        ctk.CTkCheckBox(guide,text=self.t('ui.explain_new_features_when_first_opened'),
            variable=enabled,command=toggle_guidance).pack(anchor='w',padx=14,pady=6)
        def replay():
            self.guidance.enabled=True;self.guidance.reset()
            dialog.destroy()
            self.after(100,lambda:self.guidance.show('welcome',force=True))
        ctk.CTkButton(guide,text=self.t('ui.show_introduction_again'),command=replay,
            fg_color=EDGE).pack(anchor='w',padx=14,pady=(4,12))
        box = ctk.CTkTextbox(dialog, wrap='word', font=('Inter', 13), fg_color=PANEL, text_color=TEXT)
        box.pack(fill='both', expand=True, padx=24, pady=(0, 24))
        box.insert('1.0', text)
        box.configure(state='disabled')

    def test_ready(self):
        self.write(self.t('ui.interface_ready'))
def main():
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('VHSStudio.Portable')
    except Exception:
        pass
    observe_job = next((value for flag,value in zip(sys.argv, sys.argv[1:]) if flag=='--observe-job'), None)
    studio = Studio(observe_job=observe_job)
    if '--update-failed' in sys.argv:
        studio.after(250, lambda: messagebox.showwarning(studio.t('ui.update_title'),
            studio.t('ui.update_failed_previous_opened'), parent=studio))
    studio.mainloop()

if __name__ == '__main__':
    main()
