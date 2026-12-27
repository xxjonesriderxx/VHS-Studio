"""Small, explicit choices without a decorative segmented-control backplate."""
import customtkinter as ctk
import tkinter as tk
from math import atan2, cos, pi, sin
import sys
import ctypes
from vhs_studio.ui.ui_theme import BG, TEXT, MUTED, ACCENT, SELECTED, EDGE


class LanguageMenu(ctk.CTkOptionMenu):
    """Actual flag images also work on Windows without emoji-font support."""
    def __init__(self, parent, *, choices, system_language, **kwargs):
        from PIL import Image, ImageDraw, ImageTk
        super().__init__(parent, values=list(choices), **kwargs)
        self._flags = {}
        for label,code in choices.items():
            code = system_language if code == 'system' else code
            if code not in ('de', 'en', 'es', 'zh'):
                continue
            image = Image.new('RGB', (60,40), '#19325b')
            draw = ImageDraw.Draw(image)
            if code == 'de':
                for y,color in ((0,'#171717'),(14,'#c73738'),(27,'#edbc45')):
                    draw.rectangle((0,y,60,y+13),fill=color)
            elif code == 'es':
                draw.rectangle((0,0,59,39),fill='#aa151b')
                draw.rectangle((0,10,59,29),fill='#f1bf00')
            elif code == 'zh':
                draw.rectangle((0,0,59,39),fill='#de2910')
                for x,y in ((10,10),(20,4),(24,8),(24,14),(20,18)):
                    large = (x,y) == (10,10)
                    radius = 6 if large else 2
                    angle = -pi/2 if large else atan2(10-y,10-x)
                    vertices = []
                    for point in range(10):
                        theta = angle + point*pi/5
                        distance = radius * (.382 if point % 2 else 1)
                        vertices.append((x+distance*cos(theta), y+distance*sin(theta)))
                    draw.polygon(vertices,fill='#ffde00')
            else:
                for line in ((0,0,60,40),(0,40,60,0)):
                    draw.line(line,fill='#f4f0e8',width=10)
                    draw.line(line,fill='#c73738',width=4)
                draw.rectangle((23,0,37,40),fill='#f4f0e8')
                draw.rectangle((0,13,60,27),fill='#f4f0e8')
                draw.rectangle((26,0,34,40),fill='#c73738')
                draw.rectangle((0,16,60,24),fill='#c73738')
            size = (round(self._apply_widget_scaling(24)),round(self._apply_widget_scaling(16)))
            self._flags[label] = ImageTk.PhotoImage(image.resize(size,Image.Resampling.LANCZOS),master=self)
        for index,label in enumerate(choices):
            if label in self._flags:
                self._dropdown_menu.entryconfigure(index,image=self._flags[label],compound='left')
        self.set(self.get())

    def set(self, value):
        super().set(value)
        if hasattr(self,'_flags'):
            self._text_label.configure(image=self._flags.get(value,''),compound='left',padx=6)

    def _dropdown_callback(self, value):
        self.set(value)
        if self._command is not None:
            self._command(value)


class UpscaleMenu(ctk.CTkOptionMenu):
    """Use a Tk list so hovering a choice can update the adjacent explanation."""

    def __init__(self, parent, *, highlight, **kwargs):
        super().__init__(parent, **kwargs)
        self.highlight = highlight
        self.popup = None

    def _clicked(self, event=None):
        if self.popup:
            self.close_popup()
            return
        if self.cget('state') == 'disabled':
            return
        values = self.cget('values')
        popup = self.popup = tk.Toplevel(self)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.transient(self.winfo_toplevel())
        options = self.popup_options = tk.Listbox(popup, height=len(values), exportselection=False,
                                                  bg=BG, fg=TEXT, selectbackground=SELECTED,
                                                  selectforeground=ACCENT, highlightbackground=EDGE,
                                                  highlightthickness=1, activestyle='none', font=('TkDefaultFont', 11))
        options.insert('end', *values)
        options.pack(fill='both', expand=True)
        current = values.index(self.get())
        options.selection_set(current)
        options.activate(current)

        def hover(event):
            index = options.nearest(event.y)
            self.highlight(values[index])
            if options.curselection() == (index,):
                return
            options.selection_clear(0, 'end')
            options.selection_set(index)
            options.activate(index)

        def accept(_):
            selection = options.curselection()
            if selection and self.cget('state') != 'disabled':
                self.close_popup()
                self._dropdown_callback(values[selection[0]])
            return 'break'

        options.bind('<Motion>', hover)
        options.bind('<<ListboxSelect>>', lambda _: self.highlight(values[options.curselection()[0]])
                     if options.curselection() else None)
        options.bind('<ButtonRelease-1>', accept)
        options.bind('<Return>', accept)
        options.bind('<space>', accept)
        options.bind('<Escape>', lambda _: self.close_popup() or 'break')
        options.bind('<FocusOut>', lambda _: self.close_popup(restore_focus=False))
        popup.update_idletasks()
        height = options.winfo_reqheight()
        x, top = self.winfo_rootx(), self.winfo_rooty()
        y = top + self.winfo_height()
        if y + height > self.winfo_screenheight():
            y = top - height
        popup.geometry(f'{self.winfo_width()}x{height}+{max(0, x)}+{max(0, y)}')
        popup.deiconify()
        options.focus_set()

    def close_popup(self, *, restore_focus=True):
        if self.popup is None:
            return
        popup, self.popup = self.popup, None
        popup.destroy()
        self.highlight(None)
        if restore_focus:
            self._canvas.focus_set()


class MethodChoice(ctk.CTkFrame):
    def __init__(self, parent, values, command=None):
        super().__init__(parent, fg_color='transparent', height=34)
        self.values, self.command = tuple(values), command
        self.value, self.state = self.values[0], 'normal'
        self.buttons = {}
        for index, value in enumerate(self.values):
            self.grid_columnconfigure(index, weight=1, uniform='method')
            button=ctk.CTkButton(self,text=value,font=('Inter',13),
                width=1,height=36,border_width=0,corner_radius=6,
                command=lambda selected=value:self.choose(selected))
            button.grid(row=0,column=index,sticky='ew',padx=(0,8) if index<len(self.values)-1 else 0)
            button.bind('<Return>',lambda event,selected=value:self.choose(selected))
            button.bind('<space>',lambda event,selected=value:self.choose(selected))
            button._canvas.configure(takefocus=True)
            button.bind('<FocusIn>',lambda event:self.paint())
            button.bind('<FocusOut>',lambda event:self.paint())
            self.buttons[value]=button
        self.paint()

    def paint(self):
        for value,button in self.buttons.items():
            selected=value==self.value
            focused=self.focus_get() in (button._canvas,button._text_label)
            button.configure(state=self.state,fg_color=SELECTED if selected else BG,
                hover_color=EDGE,text_color=ACCENT if selected else TEXT,text_color_disabled=MUTED,
                border_width=2 if focused else 0,border_color=TEXT)

    def choose(self,value):
        if self.state=='disabled':return
        self.set(value)
        if self.command:self.command(value)

    def get(self):return self.value

    def set(self,value):
        if value not in self.values:raise ValueError('Unknown deinterlacing method.')
        self.value=value;self.paint()

    def configure(self,**kwargs):
        if 'state' in kwargs:self.state=kwargs.pop('state');self.paint()
        if kwargs:super().configure(**kwargs)

    def cget(self,key):
        return self.state if key=='state' else super().cget(key)


class SettingsSlider(ctk.CTkSlider):
    """Wheel input belongs to the enclosing scroller, never the stored value."""
    def _mouse_scroll_event(self,event):
        parent=self.master
        while parent is not None:
            if isinstance(parent,ctk.CTkScrollableFrame):
                canvas=parent._parent_canvas
                if sys.platform.startswith('linux'):
                    canvas.event_generate(f'<Button-{event.num}>')
                else:
                    canvas.event_generate('<MouseWheel>',delta=event.delta)
                break
            parent=getattr(parent,'master',None)
        return 'break'


class WorkspaceTabs(ctk.CTkTabview):
    # Keep the navigation entirely inside the same surface as every result page.
    _outer_spacing=0
    _outer_button_overhang=0
    _button_height=44

    def set(self,name):
        if name not in self._tab_dict:
            raise ValueError(f'Unknown tab: {name}')
        self._current_name=name
        self._segmented_button.set(name)
        self._grid_forget_all_tabs(exclude_name=name)
        self._set_grid_current_tab()


class SettingsSidebar(ctk.CTkScrollableFrame):
    """Batch wheel bursts and repaint the Windows child windows once per frame."""
    def __init__(self,*args,**kwargs):
        self._wheel_pixels=0
        self._wheel_after=None
        super().__init__(*args,**kwargs)
        self._scrollbar.configure(command=self.scroll_view)

    def _mouse_wheel_all(self,event):
        if not self._check_if_valid_scroll(event.widget):
            return
        self.wheel_from_control(event)

    def wheel_from_control(self,event):
        if sys.platform.startswith('linux'):
            pixels=-20 if event.num==4 else 20
        else:
            pixels=-event.delta/6 if sys.platform.startswith('win') else -event.delta
        self._wheel_pixels+=pixels
        if self._wheel_after is None:
            self._wheel_after=self.after(16,self.flush_wheel)
        return 'break'

    def flush_wheel(self):
        self._wheel_after=None
        pixels=round(self._wheel_pixels)
        self._wheel_pixels-=pixels
        self.scroll_view('scroll',pixels,'units')

    def scroll_view(self,*args):
        self._parent_canvas.yview(*args)
        self.update_idletasks()
        if sys.platform=='win32':
            # Tk's canvas scroll can copy stale pixels from native child windows.
            ctypes.windll.user32.RedrawWindow(self._parent_canvas.winfo_id(),None,None,0x185)

    def destroy(self):
        if self._wheel_after is not None:
            self.after_cancel(self._wheel_after)
            self._wheel_after=None
        super().destroy()
