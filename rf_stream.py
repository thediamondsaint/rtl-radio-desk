"""Demodulate analog audio and measure RF power from the same rtl_fm raw IQ stream."""
import math

import numpy as np
from scipy import signal

FFT_BINS = 512
# rtl_fm emits signed interleaved 16-bit IQ, with a short boxcar decimator.
# Its signed 8-bit input is summed by floor(1 MHz / requested rate) + 1.


class IQDemodulator:
    def __init__(self, mode, squelch=0):
        self.mode = mode
        self.squelch = squelch
        self.iq_rate = 256_000 if mode == "WFM" else 240_000
        self.audio_rate = 32_000 if mode == "WFM" else 24_000
        self._ratio = self.iq_rate // self.audio_rate
        self._full = 127 * (1_000_000 // self.iq_rate + 1)
        self._sample = 0
        self._last = 0j
        self._window = np.hanning(FFT_BINS)
        self._offsets = np.fft.fftshift(np.fft.fftfreq(FFT_BINS, 1 / self.iq_rate)).tolist()
        self._shift = -1600 if mode in ("USB", "CW") else 1600 if mode == "LSB" else 0
        cutoff = {"WFM": 100_000, "NFM": 9_000, "AM": 5_000}.get(mode, 1450)
        self._channel = signal.butter(5, cutoff, fs=self.iq_rate, output="sos")
        self._channel_zi = np.zeros((len(self._channel), 2), dtype=complex)
        audio_pass = (28, 14_000) if mode == "WFM" else (95, 4_200 if mode == "AM" else 3200)
        self._audio_filter = signal.butter(5, audio_pass, "bandpass", fs=self.iq_rate, output="sos")
        self._audio_zi = np.zeros((len(self._audio_filter), 2))
        self._deemph_zi = np.zeros(1)

    def read_iq(self, data):
        pairs = np.frombuffer(data, dtype="<i2").reshape(-1, 2)
        return pairs[:, 0] + 1j * pairs[:, 1]

    def spectrum(self, iq):
        frames = min(len(iq) // FFT_BINS, 8)
        tail = iq[-frames * FFT_BINS:].reshape(frames, FFT_BINS)
        fft = np.fft.fftshift(np.fft.fft(tail * self._window, axis=1), axes=1)
        power = np.mean(np.abs(fft / (self._full * self._window.sum())) ** 2, axis=0)
        return self._offsets, (10 * np.log10(np.maximum(1e-11, power))).tolist()

    def audio(self, iq):
        if self._shift:
            phase = np.exp(np.arange(self._sample, self._sample + len(iq)) *
                           (2j * np.pi * self._shift / self.iq_rate))
            iq = iq * phase
        channel, self._channel_zi = signal.sosfilt(self._channel, iq, zi=self._channel_zi)
        strength = np.std(channel) if self.mode != "AM" else np.sqrt(np.mean(np.abs(channel) ** 2))
        opened = not self.squelch or strength * 128 / self._full >= self.squelch
        if self.mode in ("WFM", "NFM"):
            preceding = np.concatenate(([self._last], channel[:-1]))
            self._last = channel[-1]
            deviation = 75_000 if self.mode == "WFM" else 5_000
            demod = np.angle(channel * preceding.conj()) * (self.iq_rate / (math.tau * deviation))
        elif self.mode == "AM":
            demod = np.abs(channel) * (2 / self._full)
        else:
            demod = np.real(channel * phase.conj()) * (2 / self._full)
        filtered, self._audio_zi = signal.sosfilt(self._audio_filter, demod, zi=self._audio_zi)
        if self.mode == "WFM":
            decay = math.exp(-1 / (75e-6 * self.iq_rate))
            filtered, self._deemph_zi = signal.lfilter((1 - decay,), (1, -decay), filtered, zi=self._deemph_zi)
        audio = filtered[(-self._sample) % self._ratio::self._ratio]
        self._sample += len(iq)
        if not opened:
            audio = np.zeros_like(audio)
        return np.clip(audio * 20_000, -32768, 32767).astype("<i2"), opened
