"""Analyze and optionally filter the live audio produced by the demodulator."""

import cmath
import math
from array import array
from dataclasses import dataclass


BAND_CENTERS = (63, 125, 250, 500, 1000, 2000, 4000, 8000)
FILTERS = ("Flat", "Voice clarity", "Reduce hiss")
FLOOR_DB = -96.0
PCM_SCALE = 32768


def level_db(amplitude):
    return max(FLOOR_DB, 20 * math.log10(max(amplitude, 10 ** (FLOOR_DB / 20))))


@dataclass(frozen=True)
class AudioReading:
    bands: tuple[float, ...]
    rms_db: float
    peak_db: float
    output_db: float
    sample_rate: int


class AudioAnalyzer:
    """One-sided, Hann-windowed spectrum and levels in dBFS."""

    SIZE = 1024

    def __init__(self, sample_rate):
        self.sample_rate = sample_rate
        size = self.SIZE
        bits = size.bit_length() - 1
        self.order = [int(f"{index:0{bits}b}"[::-1], 2) for index in range(size)]
        self.window = [0.5 - 0.5 * math.cos(2 * math.pi * i / (size - 1)) for i in range(size)]
        self.spectrum_scale = 2 / (sum(self.window) * PCM_SCALE)
        self.stages = []
        span = 2
        while span <= size:
            self.stages.append((span, [cmath.exp(-2j * math.pi * k / span) for k in range(span // 2)]))
            span *= 2
        boundaries = [BAND_CENTERS[0] / math.sqrt(2)]
        boundaries.extend(math.sqrt(a * b) for a, b in zip(BAND_CENTERS, BAND_CENTERS[1:]))
        boundaries.append(BAND_CENTERS[-1] * math.sqrt(2))
        self.band_bins = [(max(1, math.ceil(low * size / sample_rate)),
                           min(size // 2, math.ceil(high * size / sample_rate)))
                          for low, high in zip(boundaries, boundaries[1:])]

    def read(self, raw, output):
        samples = raw[-self.SIZE:]
        if len(samples) < self.SIZE:
            samples = [*samples, *([0] * (self.SIZE - len(samples)))]
        spectrum = [complex(samples[i] * self.window[i]) for i in self.order]
        for span, weights in self.stages:
            half = span // 2
            for start in range(0, self.SIZE, span):
                for index, weight in enumerate(weights, start):
                    even = spectrum[index]
                    odd = spectrum[index + half] * weight
                    spectrum[index] = even + odd
                    spectrum[index + half] = even - odd
        bands = tuple(level_db(self.spectrum_scale * math.sqrt(
            sum(abs(value) ** 2 for value in spectrum[low:high]) / 1.5
        )) for low, high in self.band_bins)
        rms = math.sqrt(sum(sample ** 2 for sample in raw) / len(raw)) if raw else 0
        peak = max(map(abs, raw), default=0)
        sent = max(map(abs, output), default=0)
        return AudioReading(bands, level_db(rms / PCM_SCALE), level_db(peak / PCM_SCALE),
                            level_db(sent / PCM_SCALE), self.sample_rate)


class AudioFilter:
    def __init__(self, rate):
        self.rate = rate
        self.setting = FILTERS[0]
        self.low = 0.0
        self.high = 0.0
        self.previous = 0.0
        self.high_alpha = math.exp(-2 * math.pi * 280 / rate)
        self.low_alpha = {
            "Voice clarity": 1 - math.exp(-2 * math.pi * 3100 / rate),
            "Reduce hiss": 1 - math.exp(-2 * math.pi * 4000 / rate),
        }

    def apply(self, samples, setting, gain):
        if setting == "Flat":
            self.setting = setting
            if gain == 1:
                return samples
            return array("h", (int(sample * gain) for sample in samples))
        if setting != self.setting:
            self.setting = setting
            self.low = self.high = self.previous = 0.0
        low_alpha = self.low_alpha[setting]
        output = array("h")
        for sample in samples:
            value = sample
            if setting == "Voice clarity":
                self.high = self.high_alpha * (self.high + sample - self.previous)
                self.previous = sample
                value = self.high
            self.low += low_alpha * (value - self.low)
            output.append(max(-PCM_SCALE, min(PCM_SCALE - 1, int(self.low * gain))))
        return output
