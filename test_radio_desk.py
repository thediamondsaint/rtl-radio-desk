"""Unit tests for the audio processing and helper functions used by Radio Desk."""

import math
import unittest
from array import array

import audio_monitor
import scanner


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
        band = scanner.BANDS["FM broadcast"]
        single = scanner.rtl_power_arguments(band, 5, single_shot=True)
        live = scanner.rtl_power_arguments(band, 1)
        self.assertIn("-1", single)
        self.assertNotIn("-1", live)
        self.assertEqual(single[-4:], ["-i", "5", "-1", "-"])
        self.assertEqual(live[-3:], ["-i", "1", "-"])
        peak = scanner.rtl_power_arguments(scanner.BANDS["Airband voice"], 8, single_shot=True)
        self.assertIn("-P", peak)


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


if __name__ == "__main__":
    unittest.main()
