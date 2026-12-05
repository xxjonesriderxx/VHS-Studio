"""Windows notification-area icon for the active login batch."""
from contextlib import contextmanager, suppress
from ctypes import c_short
import logging
import os
import subprocess
import sys
from threading import Event, Thread

import win32api
import win32con
import win32gui

from vhs_studio.i18n import available_languages, translate
from vhs_studio.paths import entry_command, resource_root
from vhs_studio.ui.app_identity import MAIN_WINDOW_TITLE


_LOG = logging.getLogger(__name__)
_TRAY_MESSAGE = win32con.WM_APP + 1
_NIF_SHOWTIP = 0x80
_NIN_SELECT = win32con.WM_USER
_NIN_KEYSELECT = win32con.WM_USER + 1


@contextmanager
def startup_tray(language):
    tray = _StartupTray(language)
    thread = Thread(target=tray.run, name='VHS Studio tray', daemon=True)
    try:
        thread.start()
    except RuntimeError:
        _LOG.exception('Could not start the Windows tray icon')
        yield
        return
    try:
        yield
    finally:
        tray.stop.set()
        if tray.hwnd:
            with suppress(win32gui.error):
                win32gui.PostMessage(tray.hwnd, win32con.WM_CANCELMODE, 0, 0)
                win32gui.PostMessage(tray.hwnd, win32con.WM_CLOSE, 0, 0)
        thread.join(timeout=1)


class _StartupTray:
    def __init__(self, language):
        self.hwnd = self.icon = 0
        self.stop = Event()
        self.gui = None
        self.version4 = False
        self.tooltip = (translate(language, 'startup_tray.vhs_studio_auto_start_running'))
        self.open_label = translate(language, 'startup_tray.open_vhs_studio')

    def run(self):
        try:
            window = win32gui.WNDCLASS()
            window.hInstance = win32api.GetModuleHandle(None)
            window.lpszClassName = 'VHSStudioStartupTray'
            window.lpfnWndProc = {
                win32gui.RegisterWindowMessage('TaskbarCreated'): self.add_icon,
                _TRAY_MESSAGE: self.on_icon_message,
                win32con.WM_CLOSE: self.close_window,
            }
            atom = win32gui.RegisterClass(window)
            try:
                # Explorer broadcasts TaskbarCreated to hidden top-level windows.
                self.hwnd = win32gui.CreateWindow(atom, 'VHS Studio', 0, 0, 0, 0, 0,
                                                  0, 0, window.hInstance, None)
                try:
                    self.icon = win32gui.LoadImage(
                        0, str(resource_root() / 'assets/app.ico'), win32con.IMAGE_ICON,
                        win32api.GetSystemMetrics(win32con.SM_CXSMICON),
                        win32api.GetSystemMetrics(win32con.SM_CYSMICON), win32con.LR_LOADFROMFILE)
                    if not self.stop.is_set():
                        self.add_icon(self.hwnd)
                        win32gui.PumpMessages()
                finally:
                    with suppress(win32gui.error):
                        win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self.hwnd, 0))
                    win32gui.DestroyWindow(self.hwnd)
                    self.hwnd = 0
                    if self.icon:
                        win32gui.DestroyIcon(self.icon)
            finally:
                win32gui.UnregisterClass(window.lpszClassName, window.hInstance)
        except (OSError, win32gui.error):
            _LOG.exception('Could not run the Windows tray icon')

    def close_window(self, *_):
        win32gui.PostQuitMessage(0)
        return 0

    def add_icon(self, hwnd, *_):
        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP | _NIF_SHOWTIP
        data = (hwnd, 0, flags, _TRAY_MESSAGE, self.icon, self.tooltip)
        # Explorer may still be starting. TaskbarCreated retries the registration.
        self.version4 = False
        with suppress(win32gui.error):
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, data)
            win32gui.Shell_NotifyIcon(win32gui.NIM_SETVERSION, (*data, '', 4))
            self.version4 = True
        return 0

    def on_icon_message(self, hwnd, _message, position, event):
        event &= 0xffff
        try:
            if event in (win32con.WM_LBUTTONUP, _NIN_SELECT, _NIN_KEYSELECT):
                self.open_studio()
            elif event == (win32con.WM_CONTEXTMENU if self.version4 else win32con.WM_RBUTTONUP):
                x, y = ((c_short(position).value, c_short(position >> 16).value)
                        if self.version4 else win32gui.GetCursorPos())
                menu = win32gui.CreatePopupMenu()
                try:
                    win32gui.AppendMenu(menu, win32con.MF_STRING, 1, self.open_label)
                    with suppress(win32gui.error):
                        win32gui.SetForegroundWindow(hwnd)
                    selected = win32gui.TrackPopupMenu(
                        menu, win32con.TPM_RETURNCMD | win32con.TPM_RIGHTBUTTON,
                        x, y, 0, hwnd, None)
                    win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
                    if selected and not self.stop.is_set():
                        self.open_studio()
                finally:
                    win32gui.DestroyMenu(menu)
        except (OSError, win32gui.error):
            _LOG.exception('Could not open VHS Studio from the tray')
        return 0

    def open_studio(self):
        for language in available_languages():
            hwnd = win32gui.FindWindow('TkTopLevel', translate(language, MAIN_WINDOW_TITLE))
            if hwnd:
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(hwnd)
                return
        if self.gui is None or self.gui.poll() is not None:
            command = entry_command()
            if os.environ.get('VHS_STUDIO_BOOTSTRAP') == '1':
                command = [os.environ['VHS_STUDIO_EXE']]
            env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1') if getattr(sys, 'frozen', False) else None
            self.gui = subprocess.Popen(command, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
