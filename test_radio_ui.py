"""Tk regression tests for Radio Desk controls and RF spectrum rendering."""
import tkinter as tk
import unittest
from types import SimpleNamespace

import scanner


class RadioUiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(self.root.destroy)

    def test_live_spectrum_shows_new_trace_on_fixed_scale_then_freezes(self):
        chart = tk.Canvas(self.root, width=600, height=150)
        chart.pack()
        self.root.update()
        state = tk.StringVar(value="WATERFALL")
        app = SimpleNamespace(chart=chart, state=state, signals=[], rf_sweep=1,
                              rf_display_fps=5, rf_iq_at=None, rf_no_iq=False,
                              rf_scale=(-85, -18), spectrum={"start": 100_000_000,
                              "stop": 101_000_000, "label": "Test",
                              "points": [[100_000_000, -70], [100_500_000, -65], [101_000_000, -70]]})
        scanner.Scanner.draw_spectrum(app)
        self.assertEqual(chart.itemcget("rf_state", "text"), "LIVE · Sweep 1")
        first = chart.coords("rf_trace")
        self.assertTrue(first)
        app.spectrum["points"][1][1] = -45
        app.rf_sweep = 2
        scanner.Scanner.draw_spectrum(app)
        second = chart.coords("rf_trace")
        self.assertEqual(first[1], second[1])
        self.assertLess(second[3], first[3])
        state.set("READY")
        scanner.Scanner.draw_spectrum(app)
        self.assertEqual(chart.itemcget("rf_state", "text"), "LAST LIVE SWEEP")
        self.assertEqual(chart.coords("rf_trace"), second)

    def test_icon_button_retains_action_label_and_updates_its_icon(self):
        label = tk.StringVar(value="Mute")
        called = []
        button = scanner.IconButton(self.root, textvariable=label,
                                    icons={"Mute": "speaker", "Unmute": "muted"},
                                    command=lambda: called.append(True))
        first = button.cget("image")
        self.assertTrue(first)
        self.assertEqual(str(button.cget("compound")), "image")
        self.assertEqual(button.action_label(), "Mute")
        label.set("Unmute")
        self.assertNotEqual(button.cget("image"), first)
        self.assertEqual(button.action_label(), "Unmute")
        button.invoke()
        self.assertEqual(called, [True])
        button.destroy()
        label.set("Mute")  # no callbacks should address a destroyed button


if __name__ == "__main__":
    unittest.main()
