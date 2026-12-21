"""Headless rtl_power transport and band scan logic shared by Radio Desk clients."""
import bisect
import csv
import io
import json
import math
import os
import shutil
import statistics
import subprocess
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import radio_profile
from band_plan import BANDS, CHANNEL_PLANS, Band, band_for_label

MODES = {"NFM": (0, 12500), "WFM": (1, 150000), "AM": (2, 10000),
         "USB": (4, 2800), "CW": (5, 500), "LSB": (6, 2800)}
CHANNEL_WINDOWS = {"FM": (65_000, 900_000), "AM": (950, 9000),
                   "Airband": (5500, 20_000), "Weather": (5200, 20_000)}


def resolve_rtl_power(profile):
    found = sorted((radio_profile.DATA_HOME / "tools" / "RTL-SDR").glob("*/x64/rtl_power.exe"))
    radio = os.environ.get("RTL_POWER_EXE") or (
        Path(profile["rtl_dir"]) / "rtl_power.exe" if profile.get("rtl_dir") else None)
    return Path(radio or shutil.which("rtl_power") or (
        found[-1] if found else radio_profile.DATA_HOME / "missing" / "rtl_power.exe"))


@dataclass(frozen=True)
class Signal:
    hz: int
    above_floor: float | None
    mode: str
    calls: str = ""


def rtl_power_arguments(executable, band, interval, single_shot=False):
    args = [str(executable), "-f", f"{band.start}:{band.stop}:{band.bin_size}", "-g", "32.8",
            "-w", "hann-poisson", "-c", "35%", "-i", str(interval)]
    if band.start < 24_000_000:
        args.append("-D")
    if band.peak:
        args.append("-P")
    if single_shot:
        args.append("-1")
    args.append("-")
    return args


def parse_power_row(line):
    """Parse one rtl_power CSV line into (low, high, step, powers) or None."""
    row = next(csv.reader(io.StringIO(line)), None)
    if not row or len(row) < 7:
        return None
    try:
        low, high, step = map(float, row[2:5])
        # MSVCRT reports invalid FFT values as -nan(ind). Keep the bin's
        # position so all subsequent readings retain their original frequencies.
        values = [value.strip() for value in row[6:] if value.strip()]
        powers = [math.nan if value.lower().lstrip('+-') == 'nan(ind)' else float(value)
                  for value in values]
    except ValueError:
        return None
    if not all(map(math.isfinite, (low, high, step))) or step <= 0 or not powers:
        return None
    return low, high, step, powers


def add_power_row(bins, band, row):
    low, high, step, powers = row
    for index, power in enumerate(powers):
        hz = round(low + index * step)
        if band.label == "AM" and abs(hz - (low + high) / 2) < 2 * step:
            continue
        if band.start <= hz <= band.stop and hz < high and math.isfinite(power):
            bins[hz] = max(power, bins.get(hz, -math.inf))


def sorted_spectrum(bins):
    frequencies = sorted(bins)
    return frequencies, [bins[hz] for hz in frequencies]


def rtl_spectrum(executable, band, cancelled, interval=None):
    if not executable.is_file():
        raise FileNotFoundError(f"rtl_power.exe was not found at {executable}")
    if interval is None:
        interval = max(8 if band.peak else 5, math.ceil((band.stop - band.start) / 7_000_000))
    args = rtl_power_arguments(executable, band, interval, single_shot=True)
    with subprocess.Popen(
        args, cwd=executable.parent, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as sweep:
        deadline = time.monotonic() + 2 * interval + 12
        while True:
            if cancelled.is_set() or time.monotonic() >= deadline:
                sweep.kill()
                sweep.communicate()
                message = "Scan cancelled." if cancelled.is_set() else "The receiver did not finish the scan."
                raise RuntimeError(message)
            try:
                output, log = sweep.communicate(timeout=0.4)
                break
            except subprocess.TimeoutExpired:
                continue
        returncode = sweep.returncode
    if any(word in log for word in ("usb_claim_interface", "Resource busy", "Failed to open rtlsdr")):
        raise RuntimeError("Stop playback in SDR++ or SDRTrunk to free the dongle, then scan again.")
    bins = {}
    for line in io.StringIO(output):
        row = parse_power_row(line.lstrip("\ufeff"))
        if row is not None:
            add_power_row(bins, band, row)
    if returncode or not bins:
        details = [line.strip() for line in log.splitlines() if line.strip()]
        detail = details[-1] if details else "No spectrum data returned."
        raise RuntimeError(f"{detail} Check the dongle and stop playback before scanning.")
    return sorted_spectrum(bins)


def find_signals(frequencies, powers, threshold, band, stations, labels=None):
    found = []
    labels = labels or {}
    if len(frequencies) > 1:
        differences = [b - a for a, b in zip(frequencies[:5], frequencies[1:6]) if b > a]
        spacing = min(differences) if differences else band.bin_size
    else:
        spacing = band.bin_size
    spacing = max(spacing, 1)
    if band.channels is not None:
        calls_by_frequency = {}
        for station in stations:
            calls_by_frequency.setdefault(station["frequency_hz"], []).append(station["call"])
        base_width, base_neighborhood = CHANNEL_WINDOWS.get(
            band.label, (max(band.bin_size * 2, 5000), max(band.bin_size * 8, 20_000)))
        width = max(base_width, spacing * 0.75)
        neighborhood = max(base_neighborhood, spacing * 4)
        minimum = 3 if band.label == "FM" and spacing <= 25_000 else 1
        for hz in band.channels:
            left = bisect.bisect_left(frequencies, hz - width)
            right = bisect.bisect_right(frequencies, hz + width)
            near = bisect.bisect_left(frequencies, hz - neighborhood)
            far = bisect.bisect_right(frequencies, hz + neighborhood)
            floor = powers[near:left] + powers[right:far]
            if right - left < minimum or len(floor) < 3:
                continue
            channel = powers[left:right]
            level = max(channel) if band.label in ("AM", "Airband") else statistics.median(channel)
            strength = level - statistics.median(floor)
            if strength >= threshold:
                calls = ", ".join(dict.fromkeys(calls_by_frequency.get(hz, [])))
                source = labels.get(hz, calls)
                found.append(Signal(hz, strength, band.mode, source))
    else:
        label_items = sorted((int(hz), name) for hz, name in labels.items())
        label_keys = [item[0] for item in label_items]
        label_tolerance = max(2000, min(15_000, MODES[band.mode][1] * 0.8))

        def label_for(hz):
            if not label_keys:
                return ""
            position = bisect.bisect_left(label_keys, hz)
            options = [index for index in (position - 1, position) if 0 <= index < len(label_items)]
            if not options:
                return ""
            best = min(options, key=lambda index: abs(label_items[index][0] - hz))
            frequency, name = label_items[best]
            return name if abs(frequency - hz) <= label_tolerance else ""

        previous = None
        for index, (hz, level) in enumerate(zip(frequencies, powers)):
            nearby = powers[max(0, index - 18):max(0, index - 2)] + powers[index + 3:index + 19]
            strength = level - statistics.median(nearby) if nearby else 0.0
            if strength >= threshold:
                signal = Signal(hz, strength, band.mode, label_for(hz))
                if previous and hz - previous < MODES[band.mode][1]:
                    if strength > found[-1].above_floor:
                        found[-1] = signal
                else:
                    found.append(signal)
                previous = hz
    return sorted(found, key=lambda signal: (-signal.above_floor, signal.hz))


FRAME_BINS = 512
DISPLAY_HITS = 100
HUNT_EMPTY_LIMIT = 6
HUNT_COOLDOWN = 25


@dataclass(frozen=True)
class ScanRequest:
    operation: str
    band: Band
    threshold: float
    fps: int
    audio: bool


def parse_scan_request(argument):
    def reject_constant(token):
        raise ValueError(f"Scan settings must be valid JSON (unexpected {token})")

    def object_with_unique_keys(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate scan setting")
        return result

    value = json.loads(argument, object_pairs_hook=object_with_unique_keys, parse_constant=reject_constant)
    fields = {"operation", "band", "threshold", "start", "stop", "mode", "fps", "audio"}
    if not isinstance(value, dict) or value.keys() - fields:
        raise ValueError("Invalid scan settings")
    operation = value.get("operation")
    if operation not in ("scan", "sweep", "hunt"):
        raise ValueError("Invalid scan operation")
    key = band_for_label(value.get("band"))
    if key is None:
        raise ValueError("Unknown scan band label")
    band = BANDS[key]
    if band.label == "Custom":
        start, stop, mode = (value.get(field) for field in ("start", "stop", "mode"))
        if (type(start) is not int or type(stop) is not int or
                not 500_000 <= start < stop <= 1_766_000_000 or stop - start < 10_000):
            raise ValueError("Use integer Hz from 500000 to 1766000000 and a span of at least 10000 Hz")
        if not isinstance(mode, str) or mode not in MODES:
            raise ValueError("Invalid custom demodulation mode")
        band = replace(band, start=start, stop=stop, mode=mode)
    threshold, fps, audio = (value.get(field) for field in ("threshold", "fps", "audio"))
    if type(threshold) not in (int, float) or not 0 < threshold <= 60:
        raise ValueError("Scan threshold must be above 0 dB and at most 60 dB")
    if type(fps) is not int or fps not in (10, 20, 30, 60) or type(audio) is not bool:
        raise ValueError("Invalid scan frame rate or audio setting")
    return ScanRequest(operation, band, float(threshold), fps, audio)


def power_sweeps(lines, band, cancelled):
    """Collect frequency segments; rtl_power starts each new sweep at the low edge."""
    bins = {}
    last_low = None
    for line in lines:
        if cancelled.is_set():
            return
        row = parse_power_row(line.strip().lstrip("\ufeff"))
        if row is None:
            continue
        low, _, step, _ = row
        if bins and last_low is not None and low <= last_low + step * 0.5:
            yield sorted_spectrum(bins)
            bins = {}
        last_low = low
        add_power_row(bins, band, row)
    # Do not publish a partial sweep on cancellation or an unexpected process exit.


def live_spectra(executable, band, capture):
    if not executable.is_file():
        raise FileNotFoundError(f"rtl_power.exe was not found at {executable}")
    with tempfile.TemporaryFile() as log, subprocess.Popen(
        rtl_power_arguments(executable, band, interval=1), cwd=executable.parent,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log, text=True,
        errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as process:
        try:
            capture.attach(process)
            yield from power_sweeps(process.stdout, band, capture.cancelled)
            if not capture.cancelled.is_set():
                log.seek(0)
                details = log.read().decode("utf-8", errors="replace").strip().splitlines()
                raise RuntimeError(details[-1] if details else "Live RF sweep stopped unexpectedly.")
        finally:
            if process.poll() is None:
                process.terminate()


def spectrum_columns(band, frequencies, powers):
    """Peak-pool onto a uniform band axis; fill unsampled columns with the floor."""
    columns = [None] * FRAME_BINS
    width = band.stop - band.start
    for hz, power in zip(frequencies, powers):
        if not band.start <= hz <= band.stop or not math.isfinite(power):
            continue
        index = min(FRAME_BINS - 1, int((hz - band.start) * FRAME_BINS / width))
        if columns[index] is None or power > columns[index]:
            columns[index] = power
    known = [power for power in columns if power is not None]
    floor = statistics.median(known) if known else -110.0
    return [floor if power is None else power for power in columns]


def save_local_scan(directory, signals, band):
    """Write a legacy-readable result only; no bookmarks, sync, or profile changes."""
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    path = directory / f"{band.label} {stamp}.csv"
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("frequency_hz", "above_local_floor_db", "mode", "candidate_call_signs"))
        for signal in signals:
            writer.writerow((signal.hz, f"{signal.above_floor:.1f}", signal.mode, signal.calls))
    return path


def run_scan(request, cancelled, emit, publish, *, sample=None, sweep=None,
             listen=None, save=None, clock=time.monotonic):
    """Run the selected workflow synchronously; injected transports must release on return."""
    band = request.band
    labels = CHANNEL_PLANS.get(band.label, {})
    sweeps = 0
    showing_band = False

    def text(kind, message):
        emit({"type": kind, "message": message})

    def report(frequencies, powers):
        nonlocal sweeps, showing_band
        signals = find_signals(frequencies, powers, request.threshold, band, [], labels)
        if cancelled.is_set():
            return []
        if not showing_band:
            emit({"type": "axis", "hz": (band.start + band.stop) / 2,
                  "span": (band.stop - band.start) / 1000, "mode": band.mode})
            showing_band = True
        publish(spectrum_columns(band, frequencies, powers))
        sweeps += 1
        emit({"type": "hits", "sweep": sweeps, "hits": [
            {"hz": signal.hz, "mode": signal.mode, "strength": signal.above_floor,
             "name": signal.calls} for signal in signals[:DISPLAY_HITS]
        ]})
        return signals

    operation = request.operation
    activity = {"scan": "Scanning", "sweep": "Sweeping", "hunt": "Hunting"}[operation]
    text("status", f"{activity} {band.label}…")
    message = "Stopped."
    try:
        if not cancelled.is_set() and operation == "scan":
            frequencies, powers = sample(None)
            signals = report(frequencies, powers)
            if not cancelled.is_set():
                message = f"Scan complete: {len(signals)} signal(s)."
                if save is not None:
                    try:
                        path = save(signals, band)
                    except OSError as error:
                        message += f" Could not save local CSV: {error.strerror or error}."
                    else:
                        message += f" Saved locally in Scans: {path.name}"
        elif not cancelled.is_set() and operation == "sweep":
            with closing(sweep()) as spectra:
                for frequencies, powers in spectra:
                    if cancelled.is_set():
                        break
                    report(frequencies, powers)
        elif not cancelled.is_set() and operation == "hunt":
            previous, cooldown = {}, {}
            empty = 0
            while not cancelled.is_set():
                signals = report(*sample(1))
                if cancelled.is_set():
                    break
                empty = 0 if signals else empty + 1
                if empty >= HUNT_EMPTY_LIMIT:
                    message = f"No signals above threshold in {empty} consecutive sweeps."
                    break
                now = clock()
                current, candidates = {}, []
                for signal in signals:
                    key = round(signal.hz / 12_500)
                    current.setdefault(key, signal.above_floor)
                    prior = previous.get(key)
                    changed = prior is None or abs(signal.above_floor - prior) >= 4
                    if now >= cooldown.get(key, -math.inf):
                        candidates.append((not changed, -signal.above_floor, signal.hz, key, signal))
                previous = current
                cooldown = {key: until for key, until in cooldown.items() if until > now}
                if not candidates:
                    cancelled.wait(0.5)
                    continue
                static, _, _, key, signal = min(candidates, key=lambda item: item[:3])
                text("status", f"Watching {signal.hz / 1e6:.6f} MHz {signal.mode}…")
                showing_band = False
                listen(signal, 7 if static else 12)
                cooldown[key] = clock() + HUNT_COOLDOWN
                if not cancelled.is_set():
                    text("status", f"Returning to {band.label} sweep…")
    except (OSError, RuntimeError):
        if not cancelled.is_set():
            raise
    text("done", "Stopped." if cancelled.is_set() else message)
