"""Small, explicit choices without a decorative segmented-control backplate."""
import customtkinter as ctk
import sys
import ctypes
from ui_theme import BG, TEXT, MUTED, ACCENT, SELECTED, EDGE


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
