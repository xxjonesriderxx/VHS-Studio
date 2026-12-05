"""Optional, local first-use explanations; no media access or external service."""
from vhs_studio.i18n import translate
from vhs_studio.ui.ui_theme import BG, PANEL, TEXT, MUTED, ACCENT

CONTENT = ('welcome', 'notes', 'ocr', 'preview', 'findings')


class Guidance:
    def __init__(self, owner, settings):
        self.owner=owner
        self.enabled=settings.get('guidance_enabled',True) is not False
        saved=settings.get('guidance_seen',[])
        self.seen={key for key in saved if isinstance(key,str) and key in CONTENT} if isinstance(saved,list) else set()
        self.active=None
        self.active_key=None
        self.active_host=None

    def snapshot(self):
        return dict(guidance_enabled=self.enabled,guidance_seen=sorted(self.seen))

    def reset(self):
        self.seen.clear();self.owner.save_settings()

    def refresh_language(self):
        if self.active:
            key,host=self.active_key,self.active_host
            from vhs_studio.ui.ui_lifecycle import cancel_widget_timers
            cancel_widget_timers(self.active);self.active.destroy();self.active=None
            self.show(key,host,force=True)

    def show(self,key,host=None,force=False):
        if key not in CONTENT or (not force and (not self.enabled or key in self.seen)) or self.active:
            return False
        import customtkinter as ctk
        host=host or self.owner
        if not host.winfo_exists():return False
        title = translate(self.owner.language, f'guidance.{key}.title')
        text = translate(self.owner.language, f'guidance.{key}.body')
        width=max(300,min(530,host.winfo_width()-50))
        card=ctk.CTkFrame(host,width=width,fg_color=PANEL,border_width=1,border_color=MUTED,corner_radius=12)
        self.active=card
        self.active_key,self.active_host=key,host
        card.place(relx=.5,rely=.5,anchor='center');card.lift()
        previous_focus=host.focus_get()
        ctk.CTkLabel(card,text=title,font=('Inter',20),text_color=TEXT,
            wraplength=width-40,justify='left').pack(fill='x',padx=20,pady=(18,10))
        ctk.CTkLabel(card,text=text,font=('Inter',13),text_color=TEXT,
            wraplength=width-40,justify='left').pack(fill='x',padx=20,pady=(0,12))
        ctk.CTkLabel(card,text=(translate(self.owner.language, 'ui_guidance.turn_these_off_under_how_it')),wraplength=width-40,
            font=('Inter',11),text_color=MUTED).pack(fill='x',padx=20,pady=(0,12))
        def dismiss():
            self.seen.add(key)
            self.active=None
            from vhs_studio.ui.ui_lifecycle import cancel_widget_timers
            cancel_widget_timers(card);card.destroy()
            if previous_focus and previous_focus.winfo_exists():previous_focus.focus_set()
            self.owner.save_settings()
        def destroyed(event):
            if event.widget is card and self.active is card:self.active=None
        card.bind('<Destroy>',destroyed,add='+')
        button=ctk.CTkButton(card,text=translate(self.owner.language, 'ui_guidance.got_it'),command=dismiss,
            fg_color=ACCENT,text_color=BG)
        button.pack(anchor='e',padx=20,pady=(0,18))
        button._canvas.configure(takefocus=1)
        for binding in ('<Escape>','<Return>','<space>'):
            button._canvas.bind(binding,lambda event:dismiss())
        button._canvas.focus_set()
        return True
