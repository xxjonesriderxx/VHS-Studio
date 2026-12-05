import unittest
from threading import Event
from unittest.mock import patch

try:
    from vhs_studio.ui import startup_tray as tray
except ImportError:
    tray = None


@unittest.skipIf(tray is None, 'Requires the Windows tray bindings')
class StartupTrayTests(unittest.TestCase):
    def test_batch_owns_icon_and_readds_it_after_explorer_restarts(self):
        ready = Event()
        calls = []

        def notify(message, data):
            calls.append((message, data))
            if message == tray.win32gui.NIM_SETVERSION:
                ready.set()

        with patch.object(tray.win32gui, 'Shell_NotifyIcon', side_effect=notify):
            with tray.startup_tray('de'):
                self.assertTrue(ready.wait(3))
                hwnd = calls[0][1][0]
                self.assertTrue(tray.win32gui.IsWindow(hwnd))
                ready.clear()
                tray.win32gui.PostMessage(
                    hwnd, tray.win32gui.RegisterWindowMessage('TaskbarCreated'), 0, 0)
                self.assertTrue(ready.wait(3))

        self.assertEqual([message for message, _ in calls], [
            tray.win32gui.NIM_ADD, tray.win32gui.NIM_SETVERSION,
            tray.win32gui.NIM_ADD, tray.win32gui.NIM_SETVERSION, tray.win32gui.NIM_DELETE])
        self.assertEqual(calls[0][1][-1], 'VHS Studio · Autostart läuft')
        self.assertFalse(tray.win32gui.IsWindow(hwnd))

    def test_click_launches_once_and_keyboard_opens_existing_minimized_window(self):
        icon = tray._StartupTray('en')
        with (patch.object(tray.win32gui, 'FindWindow', return_value=0) as find,
              patch.object(tray.win32gui, 'IsIconic', return_value=True),
              patch.object(tray.win32gui, 'ShowWindow') as restore,
              patch.object(tray.win32gui, 'SetForegroundWindow') as foreground,
              patch.object(tray.subprocess, 'Popen') as launch):
            launch.return_value.poll.return_value = None
            icon.on_icon_message(1, tray._TRAY_MESSAGE, 0, tray.win32con.WM_LBUTTONUP)
            icon.on_icon_message(1, tray._TRAY_MESSAGE, 0, tray.win32con.WM_LBUTTONUP)
            launch.assert_called_once()

            find.side_effect = [0, 42]
            icon.on_icon_message(1, tray._TRAY_MESSAGE, 0, tray._NIN_KEYSELECT)
            restore.assert_called_once_with(42, tray.win32con.SW_RESTORE)
            foreground.assert_called_once_with(42)
            launch.assert_called_once()
