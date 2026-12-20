"""Analyze and equalize the live audio produced by the demodulator."""

import cmath
import math
from array import array
from dataclasses import dataclass


BAND_CENTERS = (63, 125, 250, 500, 1000, 2000, 4000, 8000)
FILTER_GAINS = {
    "Flat": (0, 0, 0, 0, 0, 0, 0, 0),
    "Voice clarity": (-6, -3, 0, 2, 4, 4, 2, -2),
    "Reduce hiss": (0, 0, 0, 0, 0, -2, -6, -10),
    "Radio comms": (-10, -8, -4, 0, 3, 5, 3, -2),
    "Bass boost": (7, 6, 4, 2, 0, 0, 0, 0),
    "Bright": (0, 0, 0, 0, 1, 3, 5, 6),
}
FILTERS = (*FILTER_GAINS, "Custom")
GAIN_LIMIT = 12.0
FLOOR_DB = -96.0
PCM_SCALE = 32768
WATERFALL_BINS = 48
EQ_Q = 1.4


def level_db(amplitude):
    return max(FLOOR_DB, 20 * math.log10(max(amplitude, 10 ** (FLOOR_DB / 20))))


def gains_for(setting):
    """Return the eight band gains (dB) for a preset name or custom tuple."""
    if isinstance(setting, str):
        return FILTER_GAINS.get(setting, FILTER_GAINS["Flat"])
    values = tuple(float(value) for value in setting)
    if len(values) != len(BAND_CENTERS):
        return FILTER_GAINS["Flat"]
    return tuple(max(-GAIN_LIMIT, min(GAIN_LIMIT, value)) for value in values)


@dataclass(frozen=True)
class AudioReading:
    bands: tuple[float, ...]
    rms_db: float
    peak_db: float
    output_db: float
    sample_rate: int
    columns: tuple[float, ...] = ()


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
        # Log-spaced columns for the audio waterfall, 40 Hz to 45% of the sample rate.
        top = min(9500.0, sample_rate * 0.45)
        self.waterfall_edges = [
            min(size // 2, math.ceil(40 * (top / 40) ** (index / WATERFALL_BINS) * size / sample_rate))
            for index in range(WATERFALL_BINS + 1)
        ]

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
        power = [abs(value) ** 2 for value in spectrum]
        bands = tuple(level_db(self.spectrum_scale * math.sqrt(sum(power[low:high]) / 1.5))
                      for low, high in self.band_bins)
        columns = []
        for index in range(WATERFALL_BINS):
            low = max(1, self.waterfall_edges[index])
            high = max(low + 1, self.waterfall_edges[index + 1])
            columns.append(level_db(self.spectrum_scale * math.sqrt(sum(power[low:high]) / 1.5)))
        rms = math.sqrt(sum(sample ** 2 for sample in raw) / len(raw)) if raw else 0
        peak = max(map(abs, raw), default=0)
        sent = max(map(abs, output), default=0)
        return AudioReading(bands, level_db(rms / PCM_SCALE), level_db(peak / PCM_SCALE),
                            level_db(sent / PCM_SCALE), self.sample_rate, tuple(columns))


class AudioFilter:
    """Volume plus a graphic peaking equalizer built from cascaded biquads."""

    def __init__(self, rate):
        self.rate = rate
        self.signature = None
        self.sections = ()
        self.z1 = []
        self.z2 = []
        self._coefficient_cache = {}

    def _coefficients(self, freq, db):
        key = (round(freq, 3), round(db, 3))
        cached = self._coefficient_cache.get(key)
        if cached is not None:
            return cached
        a = 10 ** (db / 40)
        w0 = 2 * math.pi * freq / self.rate
        alpha = math.sin(w0) / (2 * EQ_Q)
        cosine = math.cos(w0)
        a0 = 1 + alpha / a
        coefficients = [
            (1 + alpha * a) / a0,
            (-2 * cosine) / a0,
            (1 - alpha * a) / a0,
            (-2 * cosine) / a0,
            (1 - alpha / a) / a0,
        ]
        self._coefficient_cache[key] = coefficients
        return coefficients

    def _prepare(self, gains):
        gains = tuple(round(float(gain), 2) for gain in gains)
        if gains == self.signature:
            return self.sections
        self.signature = gains
        self.sections = tuple(
            tuple(self._coefficients(freq, db))
            for freq, db in zip(BAND_CENTERS, gains) if abs(db) >= 0.05
        )
        self.z1 = [0.0] * len(self.sections)
        self.z2 = [0.0] * len(self.sections)
        return self.sections

    def apply(self, samples, setting, gain):
        sections = self._prepare(gains_for(setting))
        if not sections:
            if gain == 1:
                return samples
            return array("h", (max(-PCM_SCALE, min(PCM_SCALE - 1, int(sample * gain)))
                               for sample in samples))
        output = array("h")
        z1, z2 = self.z1, self.z2
        count = len(sections)
        for sample in samples:
            value = float(sample)
            for index in range(count):
                b0, b1, b2, a1, a2 = sections[index]
                filtered = b0 * value + z1[index]
                z1[index] = b1 * value - a1 * filtered + z2[index]
                z2[index] = b2 * value - a2 * filtered
                value = filtered
            scaled = int(value * gain)
            output.append(max(-PCM_SCALE, min(PCM_SCALE - 1, scaled)))
        return output
