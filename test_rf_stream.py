"""Regression checks for shared RF and audio processing."""
import unittest

try:
    import numpy as np
    import scipy.signal
except ImportError:
    np = None


@unittest.skipIf(np is None, "shared receiver needs numpy and scipy")
class RFStreamTests(unittest.TestCase):
    def test_fm_audio_and_rf_come_from_the_same_iq_block(self):
        from rf_stream import IQDemodulator
        demod = IQDemodulator("WFM")
        t = np.arange(32000) / demod.iq_rate
        iq = (300 * np.exp(1j * (5 * np.sin(2 * np.pi * 1000 * t))) +
              250 * np.exp(2j * np.pi * 50_000 * t))
        audio, opened = demod.audio(iq)
        self.assertTrue(opened)
        self.assertEqual(len(audio), 4000)
        bins = np.abs(np.fft.rfft(audio[800:] * np.hanning(3200)))
        self.assertAlmostEqual(np.argmax(bins) * 10, 1000, delta=10)
        offsets, powers = demod.spectrum(iq)
        peak = max((p, f) for f, p in zip(offsets, powers) if 40_000 < f < 60_000)
        self.assertAlmostEqual(peak[1], 50_000, delta=500)

    def test_squelch_mutes_audio_without_stopping_rf(self):
        from rf_stream import IQDemodulator
        demod = IQDemodulator("NFM", squelch=24)
        t = np.arange(12000) / demod.iq_rate
        data = 2 * np.exp(2j * np.pi * 20_000 * t)
        audio, opened = demod.audio(data)
        self.assertFalse(opened)
        self.assertFalse(audio.any())
        self.assertEqual(len(demod.spectrum(data)[0]), 512)
