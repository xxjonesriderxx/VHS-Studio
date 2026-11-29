"""The tape follows real values; activity never invents completed progress."""
import math
import hashlib
import json
import unittest
from unittest.mock import patch

try:
    from vhs_studio import app
except ModuleNotFoundError as error:
    if error.name in ('customtkinter','PIL','psutil'):
        raise unittest.SkipTest('Install the app dependencies to check the GUI.') from error
    raise
from vhs_studio.ui.tape_progress import TapeProgress
from tests.test_product_ui import dispose
from vhs_studio.ui.cassette_art import draw_cassette, draw_band


class CommandRecorder:
    def __init__(self):
        self.commands = []

    def __getattr__(self, name):
        def draw(*coordinates, **options):
            self.commands.append((name, coordinates, options))
            return len(self.commands)
        return draw


class OriginalArtworkTests(unittest.TestCase):
    def test_drawing_commands_are_identical_to_animation_a(self):
        # Golden traces were captured from the chosen, unchanged prototype method.
        cases = [((100, 44, 0, 1), '60a879306d6b8f2e1d03923590955f124c55690af9d1aea84ab88feafb124c27'),
                 ((450, 70, .7, .4), '3c0e1b15b3e2f94414b2ed8c2fb9864021890db3b3345d229240b9d7a82af61e')]
        for values, expected in cases:
            canvas = CommandRecorder()
            draw_cassette(canvas, *values)
            self.assertEqual(len(canvas.commands), 20)
            self.assertEqual(hashlib.sha256(json.dumps(canvas.commands, sort_keys=True).encode()).hexdigest(), expected)
        points = canvas.commands[0][1]
        self.assertEqual(max(points[::2])-min(points[::2]), 82)
        self.assertEqual(max(points[1::2])-min(points[1::2]), 50)

    def test_band_keeps_original_full_strip_and_fill_colors(self):
        canvas = CommandRecorder()
        self.assertEqual(draw_band(canvas, 48, 224, 44, .5), 136)
        self.assertEqual(canvas.commands, [
            ('create_rectangle', (48, 40, 224, 48), dict(fill='#302b23', outline='#5b5141')),
            ('create_line', (48, 41, 224, 41), dict(fill='#77613e', width=1)),
            ('create_rectangle', (48, 41, 136.0, 47), dict(fill='#9e8151', outline='')),
            ('create_line', (48, 41, 136.0, 41), dict(fill='#d7b985', width=1)),
        ])


class TapeProgressTests(unittest.TestCase):
    def setUp(self):
        self.root = app.ctk.CTk()
        self.root.geometry('600x120')
        self.widget = TapeProgress(self.root, width=500)
        self.widget.pack(fill='x')
        self.root.update()
        self.addCleanup(dispose, self.root)
        self.assertEqual(self.widget.cget('height'), 88)

    def test_values_are_clamped_and_idle_and_completion_have_no_timer(self):
        self.assertIsNone(self.widget._timer)
        self.widget.set(-2)
        self.assertEqual(self.widget.get(), 0)
        self.assertIsNone(self.widget._timer)
        self.widget.start()
        self.assertIsNotNone(self.widget._timer)
        self.widget.set(1.5)
        self.assertEqual(self.widget.get(), 1)
        self.assertIsNone(self.widget._timer)
        self.assertEqual(self.widget._tape.itemcget(self.widget._percent, 'text'), '100%')
        self.widget.start()
        self.assertIsNone(self.widget._timer)
        for value in (math.inf, -math.inf, math.nan):
            with self.assertRaises(ValueError):
                self.widget.set(value)
        self.assertEqual(self.widget.get(), 1)

    def test_unknown_activity_keeps_real_value_and_stable_canvas_objects(self):
        self.widget.set(.35)
        self.widget.configure(mode='indeterminate')
        self.assertEqual(self.widget._tape.itemcget(self.widget._percent, 'text'), '…')
        count = len(self.widget._tape.find_all())
        self.widget.start()
        self.widget.after_cancel(self.widget._timer)
        self.widget._timer = None
        with patch.object(self.widget, 'after', return_value=None):
            for tick in range(100):
                self.widget._elapsed = tick*.2  # Include the original finish/fade/reset boundary.
                with patch('vhs_studio.ui.tape_progress.time.monotonic', return_value=self.widget._last_tick+.016):
                    self.widget._tick()
                self.assertEqual(len(self.widget._tape.find_all()), count)
        self.assertEqual(self.widget.get(), .35)
        self.widget.stop()
        self.assertIsNone(self.widget._timer)
        self.widget.configure(mode='determinate', progress_color='#ffffff', height=64)
        self.assertEqual(self.widget._tape.itemcget(self.widget._percent, 'text'), '35%')

    def test_resize_positions_and_destroy_cancel_the_only_callback(self):
        for width in (300, 800):
            self.root.geometry(f'{width}x120')
            self.root.update()
            self.widget.set(0)
            start = self.widget._tape.coords(self.widget._body)
            self.widget.set(1)
            end = self.widget._tape.coords(self.widget._body)
            self.assertLess(min(start[::2]), min(end[::2]))
            self.assertGreaterEqual(min(start[::2]), 0)
            self.assertLessEqual(max(end[::2]), self.widget._tape.winfo_width()-52)
        self.widget.set(0)
        self.widget.start()
        timer = self.widget._timer
        self.widget.destroy()
        self.assertNotIn(timer, self.root.tk.call('after', 'info'))


if __name__ == '__main__':
    unittest.main()
