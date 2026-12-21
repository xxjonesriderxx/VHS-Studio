"""Consistent first-party window/taskbar identity for source and EXE launches."""
import ctypes
import hashlib
import sys

APP_ID='VHSStudio.Portable'
MAIN_WINDOW_TITLE='app.window_title'


def initialize():
    if sys.platform=='win32':
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)


def icon_path():
    from vhs_studio.ui.icon import ico_bytes
    from vhs_studio.data.preferences import state_dir
    data=ico_bytes()
    path=state_dir()/'icons'/('vhs-studio-'+hashlib.sha256(data).hexdigest()[:16]+'.ico')
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.is_file() or path.read_bytes()!=data:
        import os,uuid
        temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            temporary.write_bytes(data);os.replace(temporary,path)
        finally:temporary.unlink(missing_ok=True)
    return path


def install(root):
    path=icon_path()
    def apply(window):
        if getattr(window,'_vhs_icon_path',None)==str(path):return
        window.iconbitmap(str(path))
        window._vhs_icon_path=str(path)
    apply(root)
    def mapped(event):
        import tkinter as tk
        if isinstance(event.widget,tk.Toplevel):
            apply(event.widget)
            from vhs_studio.ui.ui_lifecycle import dark_title_bar, place_dialog
            dark_title_bar(event.widget)
            place_dialog(event.widget)
    root.bind_all('<Map>',mapped,add='+')
    return path
