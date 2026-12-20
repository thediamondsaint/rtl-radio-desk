"""Unit tests for the audio processing and helper functions used by Radio Desk."""

import math
import subprocess
import tempfile
import time
import unittest
import wave
from array import array
from datetime import datetime
from pathlib import Path

import audio_monitor
import band_plan
import public_safety
import radio_profile
import receiver
import scanner
import setup_tools


def tone(frequency, amplitude=4000, count=4800, rate=24000):
    return array("h", (int(amplitude * math.sin(2 * math.pi * frequency * i / rate))
                       for i in range(count)))


class EqualizerTests(unittest.TestCase):
    def test_flat_is_identity(self):
        samples = tone(1000)
        result = audio_monitor.AudioFilter(24000).apply(samples, "Flat", 1)
        self.assertIs(result, samples)

    def test_volume_scales_flat_audio(self):
        filtered = audio_monitor.AudioFilter(24000).apply(tone(1000), "Flat", 0.5)
        self.assertAlmostEqual(max(map(abs, filtered)), 2000, delta=2)

    def test_band_boost_and_cut(self):
        boost = audio_monitor.AudioFilter(24000).apply(tone(1000), (0, 0, 0, 0, 9, 0, 0, 0), 1)
        self.assertAlmostEqual(max(map(abs, boost)), 4000 * 10 ** (9 / 20), delta=400)
        cut = audio_monitor.AudioFilter(24000).apply(tone(100, 4000), (-12, -12, 0, 0, 0, 0, 0, 0), 1)
        self.assertLess(max(map(abs, cut)), 2000)

    def test_response_matches_audible_boost(self):
        response = audio_monitor.equalizer_response((0, 0, 0, 0, 9, 0, 0, 0), (1000,), rate=24000)
        self.assertAlmostEqual(response[0], 9.0, delta=0.4)
        self.assertEqual(audio_monitor.equalizer_response((0,) * 8, (100, 1000, 9000)), [0.0] * 3)

    def test_state_is_continuous_across_blocks(self):
        signal = tone(500, count=9600)
        whole = audio_monitor.AudioFilter(24000).apply(signal, (0, 4, 0, 0, 0, 0, 0, 0), 1)
        split_filter = audio_monitor.AudioFilter(24000)
        split = array("h")
        for start in range(0, len(signal), 4096):
            split.extend(split_filter.apply(signal[start:start + 4096], (0, 4, 0, 0, 0, 0, 0, 0), 1))
        self.assertEqual(list(whole), list(split))

    def test_quantize_and_resolve(self):
        self.assertEqual(audio_monitor.quantize_gain(20), 12.0)
        self.assertEqual(audio_monitor.quantize_gain(-20), -12.0)
        self.assertEqual(audio_monitor.quantize_gain(6.3), 6.5)
        self.assertEqual(audio_monitor.resolve_equalizer("Voice clarity"),
                         ("Voice clarity", [-6.0, -3.0, 0.0, 2.0, 4.0, 4.0, 2.0, -2.0]))
        name, gains = audio_monitor.resolve_equalizer("Custom", [0, 0, 0, 1, 0, 0, 0, 0])
        self.assertEqual((name, gains), ("Custom", [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0]))
        self.assertEqual(audio_monitor.resolve_equalizer("Bogus", [0] * 8)[0], "Flat")
        self.assertEqual(audio_monitor.resolve_equalizer("Custom")[0], "Flat")

    def test_analyzer_waterfall_columns(self):
        analyzer = audio_monitor.AudioAnalyzer(24000)
        reading = analyzer.read(tone(1000, 10000), tone(1000, 7000))
        self.assertEqual(len(reading.bands), 8)
        self.assertEqual(len(reading.columns), audio_monitor.WATERFALL_BINS)
        self.assertGreater(max(reading.columns), -20)


class PowerParsingTests(unittest.TestCase):
    def test_parse_power_row(self):
        parsed = scanner.parse_power_row("2026-12-19, 21:00:00, 88000000, 88125000, 25000, 65536, -40.1, , -42.2")
        self.assertEqual(parsed[:3], (88000000.0, 88125000.0, 25000.0))
        self.assertEqual(parsed[3], [-40.1, -42.2])
        self.assertIsNone(scanner.parse_power_row("not, a, row"))
        self.assertIsNone(scanner.parse_power_row("date, time, 1, 2, 0, -40"))

    def test_rtl_power_arguments(self):
        band = scanner.BANDS["FM broadcast (88–108 MHz)"]
        single = scanner.rtl_power_arguments(band, 5, single_shot=True)
        live = scanner.rtl_power_arguments(band, 1)
        self.assertIn("-1", single)
        self.assertNotIn("-1", live)
        self.assertEqual(single[-4:], ["-i", "5", "-1", "-"])
        self.assertEqual(live[-3:], ["-i", "1", "-"])
        peak = scanner.rtl_power_arguments(scanner.BANDS["Airband voice (118–137 MHz)"], 8, single_shot=True)
        self.assertIn("-P", peak)

    def test_band_catalogue_is_valid(self):
        import band_plan
        self.assertEqual(len(band_plan.BANDS), len(set(band_plan.BANDS)))
        for name, band in band_plan.BANDS.items():
            self.assertLess(band.start, band.stop, name)
            self.assertIn(band.mode, scanner.MODES, name)
            self.assertIn(band.category, band_plan.CATEGORIES, name)
            self.assertTrue(band.description, name)
            self.assertGreaterEqual(band.start, 500_000, name)
            self.assertLessEqual(band.stop, 1_766_000_000, name)
            self.assertGreaterEqual(band.bin_size, 100, name)
            self.assertLess(band.bin_size, band.stop - band.start, name)
        self.assertTrue(all(key in band_plan.CATEGORIES[1:] for key in ("Broadcast", "Shortwave & HF",
                                                                          "Amateur radio", "Aviation")))
        for category in band_plan.CATEGORIES:
            if category != "All bands":
                self.assertTrue(any(b.category == category for b in band_plan.BANDS.values()), category)
        for label, plan in band_plan.CHANNEL_PLANS.items():
            self.assertTrue(plan, label)
            for hz, channel in plan.items():
                self.assertIsInstance(hz, int)
                self.assertTrue(channel, label)
        self.assertEqual(len(band_plan.CHANNEL_PLANS["FRS"]), 22)
        self.assertEqual(len(band_plan.CHANNEL_PLANS["CB"]), 40)
        self.assertEqual(len(band_plan.CHANNEL_PLANS["PMR"]), 8)
        self.assertEqual(len(band_plan.CHANNEL_PLANS["MURS"]), 5)
        self.assertEqual(band_plan.CHANNEL_PLANS["CB"][27_185_000], "CB 19 · highway")
        self.assertEqual(len(band_plan.bands_for_category("All bands")), len(band_plan.BANDS))
        self.assertEqual(band_plan.bands_for_category("Custom"), ("Custom range",))
        self.assertEqual(band_plan.band_for_label("FM"), "FM broadcast (88–108 MHz)")
        self.assertEqual(band_plan.band_for_label("Shortwave"), "Shortwave · full sweep (3–30 MHz)")
        self.assertIsNone(band_plan.band_for_label("not-a-real-label"))
        for label, plan in band_plan.CHANNEL_PLANS.items():
            band = next((b for b in band_plan.BANDS.values() if b.label == label), None)
            if band is None or band.label == "Shortwave":
                continue
            for hz in plan:
                self.assertTrue(band.start <= hz <= band.stop, f"{label} shortcut {hz} outside band")

    def test_quick_channel_precedence(self):
        class Dummy:
            local = {"quick": {"FM": {"88500000": "Local station"},
                               "Weather": {"162400000": "Local WX"}}}
        self.assertEqual(scanner.Scanner.quick_channels(Dummy(), "FM"),
                         {88_500_000: "Local station"})
        self.assertEqual(scanner.Scanner.quick_channels(Dummy(), "Weather"),
                         {162_400_000: "Local WX"})
        self.assertEqual(len(scanner.Scanner.quick_channels(Dummy(), "CB")), 40)
        self.assertEqual(len(scanner.Scanner.quick_channels(Dummy(), "FRS")), 22)
        self.assertEqual(scanner.Scanner.quick_channels(Dummy(), "MURS")[151_820_000], "MURS 1 (151.820)")


class WaterfallTests(unittest.TestCase):
    def test_color_lut_is_smooth_at_stop(self):
        lut = scanner.WATERFALL_LUT
        self.assertEqual(lut[0], (4, 10, 24))
        self.assertEqual(lut[255], (255, 255, 255))
        self.assertEqual(lut[46], (10, 32, 84))
        for index in range(1, 256):
            step = max(abs(a - b) for a, b in zip(lut[index], lut[index - 1]))
            self.assertLessEqual(step, 10, f"color jump at LUT index {index}")

    def test_ppm_image_size(self):
        rows = [[0.0, 0.5, 1.0], [1.0, 0.5, 0.0]]
        image = scanner.waterfall_ppm(rows, width=12, height=5)
        header, body = image.split(b"\n", 3)[:3], image.split(b"\n", 3)[3]
        self.assertEqual(header[1], b"12 5")
        self.assertEqual(len(body), 12 * 5 * 3)

    def test_gain_format(self):
        self.assertEqual(scanner.Scanner.format_gain(-0.5), "-0.5")
        self.assertEqual(scanner.Scanner.format_gain(0.0), "0")
        self.assertEqual(scanner.Scanner.format_gain(-12.0), "-12")
        self.assertEqual(scanner.Scanner.format_gain(3.5), "+3.5")


class SmartHelperTests(unittest.TestCase):
    def test_diff_scans(self):
        previous = [scanner.Signal(100_000_000, 10.0, "NFM"), scanner.Signal(101_000_000, 12.0, "NFM"),
                    scanner.Signal(102_000_000, 8.0, "NFM")]
        current = [scanner.Signal(100_000_000, 11.0, "NFM"), scanner.Signal(101_000_000, 16.5, "NFM"),
                   scanner.Signal(103_000_000, 9.0, "NFM")]
        changes = {(change.kind, change.hz): change for change in scanner.diff_scans(previous, current)}
        self.assertIn(("stronger", 101_000_000), changes)
        self.assertAlmostEqual(changes[("stronger", 101_000_000)].delta_db, 4.5)
        self.assertIn(("gone", 102_000_000), changes)
        self.assertIn(("new", 103_000_000), changes)
        self.assertNotIn(("stronger", 100_000_000), changes)
        self.assertEqual(scanner.diff_scans([], current)[0].kind, "new")
        self.assertEqual([change.kind for change in scanner.diff_scans(previous, previous)], [])

    def test_suggest_threshold(self):
        self.assertEqual(scanner.suggest_threshold([-50.0] * 20), 4.0)
        quiet = [-70 + ((index % 5) - 2) for index in range(100)]
        self.assertEqual(scanner.suggest_threshold(quiet), 4.0)
        noisy = [-70 + (index % 17) * 0.8 for index in range(120)]
        self.assertGreater(scanner.suggest_threshold(noisy), 4.0)
        spiked = quiet[:] + [-20.0]
        self.assertEqual(scanner.suggest_threshold(spiked), 4.0)
        self.assertGreaterEqual(scanner.suggest_threshold(quiet, ceiling=10), 4.0)
        self.assertEqual(scanner.suggest_threshold([1.0, 2.0]), 4.0)

    def test_identify_frequency(self):
        self.assertEqual(scanner.identify_frequency(27_185_000), "CB 19 · highway · CB")
        self.assertIn("emergency", scanner.identify_frequency(121_500_000))
        self.assertTrue(scanner.identify_frequency(121_500_000).endswith("· Airband"))
        self.assertIn("FRS/GMRS 1", scanner.identify_frequency(462_562_500))
        self.assertIn("APRS", scanner.identify_frequency(144_390_000))
        self.assertEqual(band_plan.resolve_channel(446_006_250), ("PMR", "PMR446 1"))
        self.assertIsNone(band_plan.resolve_channel(27_190_000, 1000))
        catalog = {"stations": [{"frequency_hz": 98_500_000, "call": "WFSY", "city": "Panama City, FL"}]}
        self.assertEqual(scanner.identify_frequency(98_500_000, catalog), "WFSY · Panama City, FL")
        local = {"banks": {"My channels": [{"hz": 155_123_000, "name": "Test Fire"}]}, "digital": []}
        self.assertEqual(scanner.identify_frequency(155_123_000, None, local), "Test Fire · My channels")
        self.assertTrue(scanner.identify_frequency(459_900_000).startswith("In "))
        self.assertEqual(scanner.identify_frequency(10_000), "")

    def test_recording_path(self):
        when = datetime(2026, 12, 19, 23, 45, 1)
        path = scanner.recording_path(scanner.Signal(144_390_000, None, "NFM"), Path("C:/tmp"), when)
        self.assertEqual(path.name, "144.39MHz_NFM_2026-12-19_23-45-01_000.wav")
        path = scanner.recording_path(scanner.Signal(98_500_000, None, "WFM"), Path("C:/tmp"), when)
        self.assertEqual(path.name, "98.5MHz_WFM_2026-12-19_23-45-01_000.wav")

    def test_activity_format(self):
        row = ["2026-12-19T20:05:13-06:00", "118.95", "Tower", "+7.8"]
        display = scanner.format_activity_row(row)
        self.assertEqual(display[0], "12-19 20:05:13")
        self.assertEqual(display[3], "+7.8 dB")
        self.assertIsNone(scanner.format_activity_row(["short"]))
        self.assertEqual(scanner.format_activity_row(["bad", "1", "x", "5"])[0], "bad")

    def test_bookmark_manager_helpers(self):
        library = {"bookmarks": {"A": {"frequency": 100_000_000, "mode": 1, "bandwidth": 1}}}
        renamed = scanner.rename_bookmark(library, "A", "B")
        self.assertIn("B", renamed["bookmarks"])
        self.assertNotIn("A", renamed["bookmarks"])
        with self.assertRaises(ValueError):
            scanner.rename_bookmark(renamed, "B", "  ")
        scanner.delete_bookmark(renamed, "B")
        self.assertEqual(renamed["bookmarks"], {})
        with self.assertRaises(KeyError):
            scanner.delete_bookmark(renamed, "B")
        records = [
            {"search": "98.5 WFM WFSY Favorites"},
            {"search": "446.0 NFM calling 70cm"},
            {"search": "121.5 AM guard Airband"},
        ]
        self.assertEqual(len(scanner.filter_saved_records(records, "wfm wfsy")), 1)
        self.assertEqual(len(scanner.filter_saved_records(records, "")), 3)
        self.assertEqual(scanner.filter_saved_records(records, "zzz"), [])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test-bookmarks.json"
            path.write_text('{"bookmarks": {"Good": {"frequency": 1e8, "mode": 1}, "Bad": 5}}',
                            encoding="utf-8")
            loaded = scanner.load_bookmark_file(path)
            self.assertEqual(list(loaded["bookmarks"]), ["Good"])
            broken = Path(directory) / "broken.json"
            broken.write_text("not json", encoding="utf-8")
            self.assertEqual(scanner.load_bookmark_file(broken), {"bookmarks": {}})
            weird = Path(directory) / "weird.json"
            weird.write_text('{"bookmarks": {"Inf": {"frequency": Infinity, "mode": 1}, '
                             '"Neg": {"frequency": -5, "mode": 1}}}', encoding="utf-8")
            self.assertEqual(scanner.load_bookmark_file(weird), {"bookmarks": {}})

    def test_audio_recorder_wav(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.wav"
            recorder = receiver.AudioRecorder(path, 24000, max_seconds=1)
            tone = array("h", (int(3000 * math.sin(2 * math.pi * 440 * i / 24000)) for i in range(4800)))
            recorder.write(tone[:2400].tobytes())
            recorder.write(tone[2400:].tobytes())
            recorder.close()
            recorder.close()
            self.assertFalse(recorder.error)
            self.assertAlmostEqual(recorder.duration, 0.2, delta=0.02)
            with wave.open(str(path), "rb") as wav:
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertEqual(wav.getframerate(), 24000)
                frames = wav.readframes(wav.getnframes())
                self.assertEqual(len(frames), 4800 * 2)
            limited = receiver.AudioRecorder(Path(directory) / "limited.wav", 1000, max_seconds=0.01)
            limited.write(b"\x00\x00" * 1000)
            limited.close()
            self.assertTrue(limited.limit_reached)
            self.assertAlmostEqual(limited.duration, 0.01, delta=0.002)

    def test_rtl_power_direct_sampling_flag(self):
        shortwave = scanner.rtl_power_arguments(band_plan.BANDS["Shortwave · 49 m (5.9–6.2 MHz)"], 5)
        fm = scanner.rtl_power_arguments(band_plan.BANDS["FM broadcast (88–108 MHz)"], 5)
        self.assertIn("-D", shortwave)
        self.assertNotIn("-D", fm)

    def test_find_signals_live_resolution_and_labels(self):
        # Resampled live waterfall grid for Airband (480 columns -> ~39.6 kHz spacing)
        band = band_plan.BANDS["Airband voice (118–137 MHz)"]
        count = 480
        start, stop = band.start, band.stop
        frequencies = [start + (index + 0.5) * (stop - start) / count for index in range(count)]
        powers = [-70.0 for _ in frequencies]
        guard = 121_500_000
        nearest = min(range(count), key=lambda index: abs(frequencies[index] - guard))
        for index in range(max(0, nearest - 2), min(count, nearest + 3)):
            powers[index] = -32.0
        signals = scanner.find_signals(frequencies, powers, 10, band, [], {121_500_000: "121.5 guard"})
        self.assertTrue(any(abs(signal.hz - guard) < 100_000 for signal in signals))
        # Peak detection path snaps shortcut channel labels
        marine = band_plan.BANDS["Marine VHF (156–162.05 MHz)"]
        frequencies = [marine.start + (index + 0.5) * (marine.stop - marine.start) / count
                       for index in range(count)]
        powers = [-70.0 for _ in frequencies]
        index = min(range(count), key=lambda item: abs(frequencies[item] - 156_800_000))
        powers[index] = -30.0
        signals = scanner.find_signals(frequencies, powers, 10, marine, [], {156_800_000: "Marine Ch 16"})
        self.assertTrue(signals)
        self.assertEqual(signals[0].calls, "Marine Ch 16")

    def test_public_safety_hardening(self):
        self.assertGreater(public_safety._version_key(Path("jmbe-3.10.0.jar")),
                           public_safety._version_key(Path("jmbe-3.9.0.jar")))
        document = public_safety.playlist([(155_000_000, "Bad", "Area", "P25", ""), ("bad",)])
        root = document.getroot()
        children = list(root)
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0].get("name"), "Bad")
        self.assertEqual(public_safety.banks({"banks": {"Test": [{"hz": 1, "name": "x"}, 3,
                                                                    {"bad": "row"}]}})["Test"],
                         (receiver.VoiceChannel(1, "x"),))
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "Radio Desk Test"
            folder.mkdir()
            script = folder / "creator.bat"
            script.write_text("@echo off\r\necho created>\"%~1\"\r\n", encoding="ascii")
            partial = folder / "out part.jar"
            result = subprocess.run(setup_tools._creator_command(script, partial), cwd=folder,
                                    capture_output=True, text=True, timeout=10,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(partial.is_file())
        with self.assertRaises(ValueError):
            radio_profile.request("http://example.com/file.zip")

    def test_profile_atomic_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            radio_profile.write_json(path, {"zip": "32455", "list": [1, 2]})
            radio_profile.write_json(path, {"zip": "32456", "list": []})
            self.assertEqual(radio_profile._read_json(path, {}), {"zip": "32456", "list": []})
            self.assertEqual(radio_profile._read_json(Path(directory) / "missing.json", {}), {})
            self.assertEqual(radio_profile._read_json(path, []), [])


if __name__ == "__main__":
    unittest.main()
