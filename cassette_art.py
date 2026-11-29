"""The exact Animation A cassette artwork; standard-library Canvas commands only.

Design method: Unslop by Damir Sokolovsky (@heydamir), CC BY 4.0.
"""
import math

BG = '#151515'
PANEL = '#1e1e1e'
TEXT = '#eeeae2'
MUTED = '#b0aca4'
ACCENT = '#d7b985'


def blend(color, amount, background_color=BG):
    foreground = tuple(int(color[i:i+2], 16) for i in (1, 3, 5))
    background = tuple(int(background_color[i:i+2], 16) for i in (1, 3, 5))
    return '#' + ''.join(f'{round(b+(f-b)*amount):02x}' for f, b in zip(foreground, background))


def draw_cassette(canvas, x, y, angle, opacity=1):
        c = canvas
        ink = lambda color: blend(color, opacity)
        c.create_polygon(x-36, y-25, x+36, y-25, x+41, y-20,
                         x+41, y+20, x+36, y+25, x-36, y+25,
                         x-41, y+20, x-41, y-20,
                         fill=ink('#302e29'), outline=ink(ACCENT), width=1.5)
        c.create_rectangle(x-31, y-18, x+31, y-10, fill=ink('#c8b78f'), outline='')
        c.create_text(x, y-14, text='VHS', font=('Consolas', 7, 'bold'), fill=ink(BG))
        c.create_rectangle(x-30, y-5, x+30, y+13, fill=ink(BG), outline=ink('#5d5547'))
        c.create_line(x-10, y+4, x+10, y+4, fill=ink('#b9a783'), width=1)
        for center in (x-19, x+19):
            c.create_oval(center-9, y-5, center+9, y+13, outline=ink('#c5bda9'), width=1.5)
            c.create_oval(center-3, y+1, center+3, y+7, fill=ink('#302e29'), outline=ink(ACCENT))
            for spoke in range(3):
                a = angle + spoke*math.tau/3
                c.create_line(center+4*math.cos(a), y+4+4*math.sin(a),
                              center+7*math.cos(a), y+4+7*math.sin(a),
                              fill=ink('#c5bda9'), width=1.2)
        c.create_polygon(x-22, y+19, x+22, y+19, x+27, y+24, x-27, y+24,
                         fill=ink(BG), outline='')
        for screw_x in (x-35, x+35):
            for screw_y in (y-19, y+19):
                c.create_oval(screw_x-1, screw_y-1, screw_x+1, screw_y+1,
                              fill=ink(MUTED), outline='')


def draw_band(canvas, left, right, y, progress, opacity=1):
    c = canvas
    c.create_rectangle(left, y-4, right, y+4, fill='#302b23', outline='#5b5141')
    c.create_line(left, y-3, right, y-3, fill='#77613e', width=1)
    tip = left+(right-left)*progress
    if progress > 0:
        c.create_rectangle(left, y-3, tip, y+3,
                           fill=blend('#9e8151', opacity, '#302b23'), outline='')
        c.create_line(left, y-3, tip, y-3, fill=blend(ACCENT, opacity, '#77613e'), width=1)
    return tip


def activity_phase(elapsed):
    """Ten seconds of travel, a readable finish, then a quiet crossfade reset."""
    t = elapsed % 11.5
    if t < 10:
        return t/10, 1.0, False
    if t < 10.7:
        return 1.0, 1.0, True
    if t < 11.1:
        return 1.0, 1-(t-10.7)/.4, True
    return 0.0, (t-11.1)/.4, True
