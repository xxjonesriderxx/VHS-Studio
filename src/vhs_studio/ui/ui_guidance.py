"""Optional, local first-use explanations; no media access or external service."""
from vhs_studio.ui.ui_theme import BG, PANEL, TEXT, MUTED, ACCENT

CONTENT = {
 'welcome': (
  ('Deine Aufnahmen restaurieren', 'Restore your recordings'),
  ('Wähle zuerst Aufnahme- und Zielordner. Aktiviere die gewünschten Schritte und klicke auf »Dateien prüfen«. Danach kannst du einen kurzen Vergleich ausprobieren oder die Restaurierung starten.\n\nDatumsstempel und Aufnahme-Notizen sind freiwillige Hilfen zum Ordnen deiner Erinnerungen.',
   'Choose a recordings folder and a destination. Select the steps you need and click “Check files”. Then try a short comparison or start restoration.\n\nDate stamps and recording notes are optional ways to organise your memories.')),
 'notes': (
  ('Ein Merkzettel zum späteren Nachlesen', 'A reference for later viewing'),
  ('Damit du beim späteren Ansehen noch weißt, wer zu sehen ist, wo es war und woran sich deine Familie erinnert. Deine Angaben öffnest du hier in VHS Studio wieder: denselben Zielordner und dieselbe Aufnahme wählen.\n\nGespeichert wird eine separate Begleitdatenbank im Zielordner. Die Angaben werden nicht ins Bild eingebrannt, nicht in Video-Metadaten eingebettet und derzeit nicht automatisch von OCR oder KI verwendet.\n\nZeitmarken kannst du als Textdatei exportieren, z. B. »00:12:30 – Geburtstagskuchen«. Im Videoplayer gehst du selbst zu dieser Position. Es entstehen keine anklickbaren Videokapitel.',
   'Remember who appears, where it happened and what your family recalls when you watch later. Reopen these notes here in VHS Studio by choosing the same destination and recording.\n\nThey are saved in a separate companion database in your destination. They are not burned into the picture or embedded in video metadata. OCR and AI do not currently use them automatically.\n\nExport time markers as a text file, such as “00:12:30 – Birthday cake”. Seek to that position yourself in your video player. This does not create clickable video chapters.')),
 'ocr': (
  ('Wo zeigt deine Kamera das Datum?', 'Where does your camera show the date?'),
  ('Die Texterkennung sucht nach eingeblendeten Kameradaten. Standardmäßig werden nur die vier Bildecken gelesen. Lade ein Bild aus deiner Aufnahme, um die markierten Bereiche zu prüfen. Bei Bedarf kannst du die Bereiche und das Datumsformat anpassen.\n\nBei kurzen Jahreszahlen wählst du ausdrücklich den passenden Zeitraum: zum Beispiel »95« → 1995 oder »05« → 2005. Vierstellige Jahreszahlen bleiben unverändert. Eine falsch eingestellte Kamerauhr kann trotzdem ein falsches Datum zeigen.',
   'Text recognition looks for visible camera dates. By default it reads only the four corners. Load a frame from your recording to inspect the highlighted areas, then adjust the areas and date format if needed.\n\nFor short years, explicitly select the relevant period: for example “95” → 1995 or “05” → 2005. Four-digit years stay unchanged. A wrongly set camera clock can still show an incorrect date.')),
 'preview': (
  ('Erst kurz ausprobieren', 'Try a short excerpt first'),
  ('Wähle eine Stelle mit Bewegung und erstelle einen 10- oder 20-Sekunden-Vergleich. Links siehst du das Original, rechts die ausgewählte Restaurierung. Beide laufen synchron und ohne Ton.\n\nEs entstehen nur temporäre Vorschauclips. Beim Schließen werden sie entfernt; deine Aufnahme bleibt erhalten.',
   'Choose a scene with motion and create a 10- or 20-second comparison. The original is on the left and your selected restoration on the right, playing together without audio.\n\nOnly temporary preview clips are created. They are removed when you close the preview; your recording is preserved.')),
 'findings': (
  ('Datumsfunde sind Hinweise', 'Date findings are clues'),
  ('Hier erscheinen erkannte Kameradaten mit ihrer Position im Video. Öffne eine Gruppe und wähle einen einzelnen Fund, um die Bilder anzusehen. Du kannst die Lesung bestätigen, korrigieren oder als unklar markieren.\n\nDie ursprüngliche OCR-Lesung bleibt erhalten. Ein Kameradatum beweist noch nicht, wann eine Szene tatsächlich aufgenommen wurde.',
   'Recognised camera dates appear here with their video positions. Expand a group and choose an individual finding to inspect its frames. Confirm, correct or mark the reading uncertain.\n\nThe original OCR reading is preserved. A camera date does not prove when the scene was actually recorded.')),
}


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
        de=self.owner.language=='de';index=0 if de else 1
        title,text=CONTENT[key]
        width=max(300,min(530,host.winfo_width()-50))
        card=ctk.CTkFrame(host,width=width,fg_color=PANEL,border_width=1,border_color=MUTED,corner_radius=12)
        self.active=card
        self.active_key,self.active_host=key,host
        card.place(relx=.5,rely=.5,anchor='center');card.lift()
        previous_focus=host.focus_get()
        ctk.CTkLabel(card,text=title[index],font=('Inter',20),text_color=TEXT,
            wraplength=width-40,justify='left').pack(fill='x',padx=20,pady=(18,10))
        ctk.CTkLabel(card,text=text[index],font=('Inter',13),text_color=TEXT,
            wraplength=width-40,justify='left').pack(fill='x',padx=20,pady=(0,12))
        ctk.CTkLabel(card,text=('Abschaltbar unter »So funktioniert’s« → Einführung.' if de else
            'Turn these off under “How it works” → Introduction.'),wraplength=width-40,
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
        button=ctk.CTkButton(card,text='Verstanden' if de else 'Got it',command=dismiss,
            fg_color=ACCENT,text_color=BG)
        button.pack(anchor='e',padx=20,pady=(0,18))
        button._canvas.configure(takefocus=1)
        for binding in ('<Escape>','<Return>','<space>'):
            button._canvas.bind(binding,lambda event:dismiss())
        button._canvas.focus_set()
        return True
