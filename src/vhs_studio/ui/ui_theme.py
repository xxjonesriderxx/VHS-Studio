"""Quiet graphite surfaces and the warm ink of an old cassette label."""
from customtkinter.windows.widgets.theme import ThemeManager

BG = '#151515'
PANEL = '#1e1e1e'
EDGE = '#383838'
TEXT = '#eeeae2'
MUTED = '#b0aca4'
ACCENT = '#d7b985'
SELECTED = '#403a30'


def install():
    theme = ThemeManager.theme
    theme['CTk'].update(fg_color=BG)
    theme['CTkToplevel'].update(fg_color=BG)
    theme['CTkFrame'].update(fg_color=PANEL, top_fg_color=PANEL, border_color=EDGE)
    theme['CTkLabel'].update(text_color=TEXT)
    theme['CTkButton'].update(fg_color=EDGE, hover_color='#48443e', text_color=TEXT,
        text_color_disabled='#8c8983', corner_radius=6)
    theme['CTkEntry'].update(fg_color=BG, border_color=EDGE, text_color=TEXT,
        placeholder_text_color=MUTED, corner_radius=6)
    theme['CTkOptionMenu'].update(fg_color=EDGE, button_color=EDGE,
        button_hover_color='#48443e', text_color=TEXT, corner_radius=6)
    theme['DropdownMenu'].update(fg_color=PANEL, hover_color=EDGE, text_color=TEXT)
    theme['CTkSwitch'].update(progress_color=ACCENT, fg_color=EDGE,
        button_color=TEXT, button_hover_color='#ffffff', text_color=TEXT)
    theme['CTkCheckBox'].update(corner_radius=3, border_width=2,
        checkbox_width=20, checkbox_height=20, fg_color=ACCENT, hover_color='#b99d70',
        border_color=MUTED, text_color=TEXT, checkmark_color=BG)
    theme['CTkSlider'].update(fg_color=EDGE, progress_color=ACCENT,
        button_color=ACCENT, button_hover_color='#e8cc9c')
    theme['CTkTextbox'].update(fg_color=BG, border_color=EDGE, text_color=TEXT)
    theme['CTkScrollbar'].update(button_color=EDGE, button_hover_color=MUTED)
    theme['CTkProgressBar'].update(fg_color=EDGE, progress_color=ACCENT)
