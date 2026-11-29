"""Small, explicit choices without a decorative segmented-control backplate."""
import customtkinter as ctk
import tkinter as tk


class MethodChoice(ctk.CTkFrame):
    def __init__(self, parent, values, command=None):
        super().__init__(parent, fg_color='transparent', height=34)
        self.values, self.command = tuple(values), command
        self.value, self.state = self.values[0], 'normal'
        self.buttons = {}
        for index, value in enumerate(self.values):
            self.grid_columnconfigure(index, weight=1, uniform='method')
            button=tk.Button(self,text=value,font=('Segoe UI',11,'bold'),
                width=1,pady=5,borderwidth=2,relief='solid',takefocus=True,
                command=lambda selected=value:self.choose(selected))
            button.grid(row=0,column=index,sticky='ew',padx=(0,6) if index<len(self.values)-1 else 0)
            button.bind('<Return>',lambda event,selected=value:self.choose(selected))
            self.buttons[value]=button
        self.paint()

    def paint(self):
        for value,button in self.buttons.items():
            selected=value==self.value
            button.configure(state=self.state,background='#315a52' if selected else '#111820',
                activebackground='#3b7065',activeforeground='#ffffff',
                foreground='#ecf2f5',disabledforeground='#9eafbc',
                highlightthickness=2,highlightbackground='#69d8bd' if selected else '#78909f',
                highlightcolor='#ecf2f5')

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
