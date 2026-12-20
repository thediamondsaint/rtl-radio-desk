import bisect
import csv
import io
import json
import math
import os
import queue
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import public_safety
import radio_profile
from radio_icons import IconButton
import receiver
import setup_tools
from audio_monitor import (BAND_CENTERS, CUSTOM_FILTER, FILTERS, FILTER_GAINS, FLOOR_DB, GAIN_LIMIT,
                            band_label, equalizer_response, quantize_gain, resolve_equalizer)
from band_plan import (BANDS, CATEGORIES, CHANNEL_PLANS, Band, band_for_label, bands_for_category,
                       resolve_channel)


RESULTS = radio_profile.DATA_HOME / "Scans"
RTL_POWER = radio_profile.DATA_HOME / "missing" / "rtl_power.exe"
SDRPP = radio_profile.DATA_HOME / "sdrpp.exe"
FREQUENCY_MANAGER = SDRPP.with_name("frequency_manager_config.json")
MODES = {"NFM": (0, 12500), "WFM": (1, 150000), "AM": (2, 10000),
         "USB": (4, 2800), "CW": (5, 500), "LSB": (6, 2800)}
STEP_VALUES = ("Auto", "0.1", "1", "5", "8.33", "10", "12.5", "25", "100", "200")
EQ_CURVE_FREQUENCIES = tuple(50 * (9000 / 50) ** (step / 96) for step in range(97))
RF_DISPLAY_RATES = {"Off": 0, "1 fps": 1, "2 fps": 2, "5 fps": 5, "10 fps": 10}
RF_FLOOR_OFFSET = 12
RF_WATERFALL_SPAN = 38
AUDIO_WATERFALL_SPAN = 84
CHANNEL_WINDOWS = {"FM": (65_000, 900_000), "AM": (950, 9000),
                   "Airband": (5500, 20_000), "Weather": (5200, 20_000)}


def configure_paths(profile):
    global RTL_POWER, SDRPP, FREQUENCY_MANAGER
    found = sorted((radio_profile.DATA_HOME / "tools" / "RTL-SDR").glob("*/x64/rtl_power.exe"))
    radio = os.environ.get("RTL_POWER_EXE") or (
        Path(profile["rtl_dir"]) / "rtl_power.exe" if profile.get("rtl_dir") else None)
    RTL_POWER = Path(radio or shutil.which("rtl_power") or (
        found[-1] if found else radio_profile.DATA_HOME / "missing" / "rtl_power.exe"))
    SDRPP = Path(os.environ.get("SDRPP_EXE") or profile.get("sdrpp_exe")
                 or shutil.which("sdrpp") or radio_profile.DATA_HOME / "sdrpp.exe")
    FREQUENCY_MANAGER = SDRPP.with_name("frequency_manager_config.json")


class SetupDialog(simpledialog.Dialog):
    def __init__(self, parent, profile):
        self.profile = profile
        super().__init__(parent, "Radio Desk setup")

    def body(self, frame):
        self.zip_code = tk.StringVar(value=self.profile.get("zip", ""))
        self.radius = tk.StringVar(value=str(self.profile.get("radius", 60)))
        self.rtl = tk.StringVar(value=self.profile.get("rtl_dir", ""))
        self.sdrpp = tk.StringVar(value=self.profile.get("sdrpp_exe", ""))
        self.install = tk.BooleanVar(value=not RTL_POWER.is_file())
        ttk.Label(frame, text="US ZIP code").grid(row=0, column=0, sticky="w", padx=6, pady=6)
        first = ttk.Entry(frame, textvariable=self.zip_code, width=15)
        first.grid(row=0, column=1, sticky="w")
        ttk.Label(frame, text="Search radius (mi)").grid(row=1, column=0, sticky="w", padx=6, pady=6)
        ttk.Entry(frame, textvariable=self.radius, width=15).grid(row=1, column=1, sticky="w")
        for index, name, value in ((2, "RTL utilities folder", self.rtl),
                                   (3, "SDR++ executable (optional)", self.sdrpp)):
            ttk.Label(frame, text=name).grid(row=index, column=0, sticky="w", padx=6, pady=6)
            ttk.Entry(frame, textvariable=value, width=44).grid(row=index, column=1, padx=6)
            IconButton(frame, text="Browse", icon="folder", command=lambda key=value: self.browse(key)).grid(
                row=index, column=2, padx=6)
        ttk.Checkbutton(frame, text="Install RTL-SDR utilities if missing", variable=self.install).grid(
            row=4, column=1, sticky="w", padx=6, pady=(8, 3))
        return first

    def browse(self, value):
        if value is self.rtl:
            path = filedialog.askdirectory(parent=self)
        else:
            path = filedialog.askopenfilename(parent=self, filetypes=[("SDR++", "sdrpp.exe"), ("Programs", "*.exe")])
        if path:
            value.set(path)

    def validate(self):
        try:
            zipcode = self.zip_code.get().strip()
            if len(zipcode) != 5 or not zipcode.isascii() or not zipcode.isdecimal():
                raise ValueError("Enter a five-digit US ZIP code.")
            radius = float(self.radius.get())
            if not 1 <= radius <= radio_profile.MAX_RADIUS:
                raise ValueError(f"Enter a radius from 1 to {radio_profile.MAX_RADIUS} miles.")
            folder = self.rtl.get().strip()
            if folder and not (Path(folder) / "rtl_power.exe").is_file():
                raise ValueError("Choose the folder containing rtl_power.exe.")
        except ValueError as error:
            messagebox.showerror("Radio Desk setup", str(error), parent=self)
            return False
        return True

    def apply(self):
        result = dict(self.profile)
        zipcode = self.zip_code.get().strip()
        if result.get("zip") != zipcode:
            result.pop("place", None)
            result.pop("initial_frequency", None)
        result.update(zip=zipcode, radius=float(self.radius.get()),
                      rtl_dir=self.rtl.get().strip(), sdrpp_exe=self.sdrpp.get().strip())
        self.result = result, self.install.get()


def complete_setup(result):
    profile, install = result
    configure_paths(profile)
    if install and not RTL_POWER.is_file():
        profile["rtl_dir"] = str(setup_tools.install_rtl())
        configure_paths(profile)
    catalog = radio_profile.get_catalog(profile)
    radio_profile.write_json(radio_profile.PROFILES, profile)
    return profile, catalog


@dataclass(frozen=True)
class Signal:
    hz: int
    above_floor: float | None
    mode: str
    calls: str = ""


@dataclass(frozen=True)
class ScanChange:
    kind: str
    hz: int
    mode: str
    above_floor: float | None = None
    delta_db: float | None = None


def diff_scans(previous, current, tolerance_db=3.0, match_hz=12_500):
    """Compare two scans of the same band: new, gone, stronger and weaker signals."""
    remaining = set(range(len(previous)))
    changes = []
    for signal in current:
        best = None
        best_distance = None
        for index in remaining:
            old = previous[index]
            if old.mode != signal.mode:
                continue
            distance = abs(old.hz - signal.hz)
            if distance <= match_hz and (best_distance is None or distance < best_distance):
                best = index
                best_distance = distance
        if best is None:
            changes.append(ScanChange("new", signal.hz, signal.mode, signal.above_floor))
            continue
        remaining.discard(best)
        old = previous[best]
        old_level = old.above_floor if old.above_floor is not None else -math.inf
        new_level = signal.above_floor if signal.above_floor is not None else -math.inf
        delta = new_level - old_level
        if delta >= tolerance_db:
            changes.append(ScanChange("stronger", signal.hz, signal.mode, signal.above_floor, delta))
        elif delta <= -tolerance_db:
            changes.append(ScanChange("weaker", signal.hz, signal.mode, signal.above_floor, delta))
    for index in sorted(remaining):
        old = previous[index]
        changes.append(ScanChange("gone", old.hz, old.mode, old.above_floor))
    return changes


def suggest_threshold(powers, floor=4.0, ceiling=30.0):
    """Suggest a dB threshold from robust spread (median absolute deviation) of spectrum powers."""
    known = [float(value) for value in powers if isinstance(value, (int, float))
             and math.isfinite(value)]
    if len(known) < 8:
        return floor
    median = statistics.median(known)
    mad = statistics.median(abs(value - median) for value in known)
    spread = 1.4826 * mad
    suggested = max(floor, min(ceiling, 2.5 * spread))
    return round(suggested * 2) / 2


def identify_frequency(hz, catalog=None, local=None):
    """Return a short human description for a tuned frequency, or ''."""
    if not 500_000 <= hz <= 1_766_000_000:
        return ""
    if local:
        for bank, channels in (local.get("banks") or {}).items():
            if not isinstance(channels, list):
                continue
            for row in channels:
                if not isinstance(row, dict):
                    continue
                try:
                    if abs(int(row.get("hz", -1)) - hz) <= 12_500:
                        return f"{row.get('name', 'Channel')} · {bank}"
                except (TypeError, ValueError):
                    continue
        for row in local.get("digital") or []:
            if isinstance(row, (list, tuple)) and len(row) >= 4:
                try:
                    if abs(int(row[0]) - hz) <= 12_500:
                        return f"{row[1]} · {row[2]} ({row[3]})"
                except (TypeError, ValueError):
                    continue
    match = resolve_channel(hz, 5_000)
    if match:
        label, name = match
        return f"{name} · {label}"
    if catalog and 88_000_000 <= hz <= 108_000_000:
        stations = [station for station in catalog.get("stations", [])
                    if isinstance(station, dict) and isinstance(station.get("frequency_hz"), (int, float))]
        if stations:
            nearest = min(stations, key=lambda station: abs(station["frequency_hz"] - hz))
            if abs(nearest["frequency_hz"] - hz) <= 100_000:
                return f"{nearest.get('call', 'FM station')} · {nearest.get('city', '')}".strip(" ·")
    band = next((name for name, band in BANDS.items() if band.start <= hz <= band.stop), None)
    return f"In {band}" if band else ""


def recording_path(signal, directory, when=None):
    """Build a safe millisecond-timestamped WAV path for a recorded signal."""
    stamp = (when or datetime.now()).strftime("%Y-%m-%d_%H-%M-%S_%f")[:-3]
    mode = "".join(character for character in signal.mode.upper() if character.isalnum()) or "RX"
    mhz = f"{signal.hz / 1e6:.6f}".rstrip("0").rstrip(".")
    return Path(directory) / f"{mhz}MHz_{mode}_{stamp}.wav"


def load_bookmark_file(path):
    """Read a SDR++ bookmark file safely, returning a library dict with valid entries."""
    try:
        library = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"bookmarks": {}}
    if not isinstance(library, dict) or not isinstance(library.get("bookmarks"), dict):
        return {"bookmarks": {}}
    valid = {}
    for name, entry in library["bookmarks"].items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            continue
        frequency = entry.get("frequency")
        mode = entry.get("mode")
        if isinstance(frequency, bool) or not isinstance(frequency, (int, float)):
            continue
        if not math.isfinite(frequency) or frequency < 0 or frequency > 1_766_000_000:
            continue
        if isinstance(mode, bool) or not isinstance(mode, int):
            continue
        valid[name] = entry
    return {**library, "bookmarks": valid}


def rename_bookmark(library, old_name, new_name):
    """Rename one bookmark in a library dict, validating duplicates and empty names."""
    bookmarks = library.setdefault("bookmarks", {})
    new_name = (new_name or "").strip()
    if not new_name:
        raise ValueError("Enter a bookmark name.")
    if old_name not in bookmarks:
        raise KeyError("Select a bookmark to rename.")
    if new_name != old_name and new_name in bookmarks:
        raise ValueError("A bookmark with that name already exists.")
    bookmarks[new_name] = bookmarks.pop(old_name)
    return library


def delete_bookmark(library, name):
    """Remove one bookmark from a library dict."""
    bookmarks = library.setdefault("bookmarks", {})
    if name not in bookmarks:
        raise KeyError("Select a bookmark to delete.")
    del bookmarks[name]
    return library


def format_activity_row(row):
    """Turn a raw Voice activity CSV row into display columns."""
    if not isinstance(row, (list, tuple)) or len(row) < 4:
        return None
    stamp = str(row[0])
    try:
        stamp = datetime.fromisoformat(stamp).strftime("%m-%d %H:%M:%S")
    except ValueError:
        pass
    strength = str(row[3]).strip()
    if strength and not strength.endswith("dB"):
        strength += " dB"
    return (stamp, row[1], row[2], strength)


def filter_saved_records(records, query):
    """Filter saved-channel record dicts by case-insensitive tokens across all displayed fields."""
    tokens = [token.casefold() for token in (query or "").split() if token.strip()]
    if not tokens:
        return list(records)
    return [record for record in records
            if all(token in record["search"].casefold() for token in tokens)]


def nearby_stations(catalog, radius):
    center = catalog["center"]
    stations = []
    for station in catalog["stations"]:
        distance = radio_profile.distance_miles(station["latitude"], station["longitude"], center)
        if distance <= radius:
            stations.append({**station, "miles": distance})
    return sorted(stations, key=lambda entry: (entry["miles"], entry["frequency_hz"]))


def rtl_power_arguments(band, interval, single_shot=False):
    args = [str(RTL_POWER), "-f", f"{band.start}:{band.stop}:{band.bin_size}", "-g", "32.8",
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
        powers = [float(value) for value in row[6:] if value.strip()]
    except ValueError:
        return None
    if not all(map(math.isfinite, (low, high, step))) or step <= 0 or not powers:
        return None
    return low, high, step, powers


def rtl_spectrum(band, cancelled, interval=None):
    if not RTL_POWER.is_file():
        raise FileNotFoundError(f"rtl_power.exe was not found at {RTL_POWER}")
    start, stop = band.start, band.stop
    if interval is None:
        interval = max(8 if band.peak else 5, math.ceil((stop - start) / 7_000_000))
    args = rtl_power_arguments(band, interval, single_shot=True)
    with subprocess.Popen(
        args, cwd=RTL_POWER.parent, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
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
        parsed = parse_power_row(line)
        if parsed is None:
            continue
        low, high, step, powers = parsed
        for i, power in enumerate(powers):
            hz = round(low + i * step)
            if band.label == "AM" and abs(hz - (low + high) / 2) < 2 * step:
                continue
            if start <= hz <= stop and hz < high and math.isfinite(power):
                bins[hz] = max(power, bins.get(hz, -math.inf))
    if returncode or not bins:
        details = [line.strip() for line in log.splitlines() if line.strip()]
        detail = details[-1] if details else "No spectrum data returned."
        raise RuntimeError(f"{detail} Check the dongle and stop playback before scanning.")
    frequencies = sorted(bins)
    return frequencies, [bins[hz] for hz in frequencies]


def stream_waterfall(band, capture, notify, width=480):
    """Continuously sweep a band with rtl_power and emit a column per frequency."""
    if not RTL_POWER.is_file():
        raise FileNotFoundError(f"rtl_power.exe was not found at {RTL_POWER}")
    start, stop = band.start, band.stop
    args = rtl_power_arguments(band, interval=1)
    pending = {}
    last_low = None
    sweeps = 0
    with tempfile.TemporaryFile() as log:
        with subprocess.Popen(
            args, cwd=RTL_POWER.parent, stdout=subprocess.PIPE, stderr=log,
            text=True, errors="replace", bufsize=1, creationflags=subprocess.CREATE_NO_WINDOW,
        ) as sweep:
            capture.attach(sweep)
            try:
                for line in sweep.stdout:
                    if capture.cancelled.is_set():
                        break
                    line = line.strip().lstrip("\ufeff")
                    if not line:
                        continue
                    parsed = parse_power_row(line)
                    if parsed is None:
                        continue
                    low, high, step, powers = parsed
                    if pending and last_low is not None and low <= last_low + step * 0.5:
                        sweeps += 1
                        if _emit_waterfall(pending, width, start, stop, sweeps, notify):
                            pending = {}
                    last_low = low
                    for index, power in enumerate(powers):
                        if not math.isfinite(power):
                            continue
                        hz = low + index * step
                        if hz < start or hz > stop:
                            continue
                        column = min(width - 1, int((hz - start) / (stop - start) * width))
                        previous = pending.get(column)
                        if previous is None or power > previous:
                            pending[column] = power
                if pending and not capture.cancelled.is_set():
                    sweeps += 1
                    _emit_waterfall(pending, width, start, stop, sweeps, notify)
            finally:
                if sweep.poll() is None:
                    sweep.terminate()
        if not sweeps and not capture.cancelled.is_set():
            raise RuntimeError(receiver.receiver_error(log))


def _emit_waterfall(pending, width, start, stop, sweeps, notify):
    columns = [pending.get(index) for index in range(width)]
    known = [value for value in columns if value is not None]
    if not known:
        return False
    floor = statistics.median(known)
    columns = [value if value is not None else floor for value in columns]
    frequencies = [start + (index + 0.5) * (stop - start) / width for index in range(width)]
    notify(frequencies, columns, sweeps)
    return True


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


def atomic_text(path, content):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False,
    ) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def sdrpp_running():
    result = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {SDRPP.name}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, errors="replace", check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return any(row and row[0].casefold() == SDRPP.name.casefold()
               for row in csv.reader(io.StringIO(result.stdout)))


def publish_bookmarks():
    if not FREQUENCY_MANAGER.is_file() or sdrpp_running():
        return False
    try:
        library = json.loads(FREQUENCY_MANAGER.read_text(encoding="utf-8-sig"))
        lists = library["lists"]
        if not isinstance(lists, dict):
            return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    for path in sorted(RESULTS.glob("*-bookmarks.json"), key=lambda item: item.stat().st_mtime):
        bookmarks = load_bookmark_file(path)["bookmarks"]
        name = "RTL Scanner " + path.name.removesuffix("-bookmarks.json")
        group = lists.setdefault(name, {"bookmarks": {}, "showOnWaterfall": False})
        group["bookmarks"] = dict(bookmarks)
        library["selectedList"] = name
    backup = RESULTS / "SDR++ bookmarks before scanner.json"
    RESULTS.mkdir(exist_ok=True)
    if not backup.exists():
        atomic_text(backup, FREQUENCY_MANAGER.read_text(encoding="utf-8-sig"))
    if sdrpp_running():
        return False
    try:
        atomic_text(FREQUENCY_MANAGER, json.dumps(library, indent=4, ensure_ascii=False))
    except OSError:
        return False
    return True


def save_bookmarks(signals, label):
    RESULTS.mkdir(exist_ok=True)
    bookmark_path = RESULTS / f"{label}-bookmarks.json"
    library = load_bookmark_file(bookmark_path) if bookmark_path.exists() else {"bookmarks": {}}
    bookmarks = library["bookmarks"]
    known = {(entry["frequency"], entry["mode"]): name for name, entry in bookmarks.items()}
    for signal in signals:
        if signal.mode not in MODES:
            continue
        mode_id, bandwidth = MODES[signal.mode]
        name = f"{signal.hz / 1e6:.6f}".rstrip("0").rstrip(".") + f" MHz {signal.mode}"
        if signal.calls:
            candidate = signal.calls.split(", ")[0]
            name += f" ({candidate}{'?' if label == 'FM' else ''})"
        old_name = known.get((signal.hz, mode_id))
        if old_name:
            name = old_name
        bookmarks[name] = {"frequency": signal.hz, "mode": mode_id, "bandwidth": bandwidth}
    atomic_text(bookmark_path, json.dumps(library, indent=4, ensure_ascii=False))
    return bookmark_path


def save_scan(signals, band):
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")[:-3]
    csv_path = RESULTS / f"{band.label} {stamp}.csv"
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("frequency_hz", "above_local_floor_db", "mode", "candidate_call_signs"))
    for signal in signals:
        writer.writerow((signal.hz, f"{signal.above_floor:.1f}", signal.mode, signal.calls))
    atomic_text(csv_path, output.getvalue())
    atomic_text(RESULTS / "latest.csv", output.getvalue())
    try:
        save_bookmarks(signals, band.label)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return csv_path


PALETTE = {
    "bg": "#091321", "panel": "#111f31", "field": "#172a40",
    "line": "#273e56", "text": "#e8f2fa", "muted": "#9cb2c6",
    "accent": "#50e0ba", "blue": "#6bb8ff", "secondary": "#182d43",
    "panel_alt": "#0e1c2e", "grid": "#1a2d42", "warning": "#f5c542", "danger": "#ff6f61",
}

WATERFALL_STOPS = (
    (0.00, (4, 10, 24)), (0.18, (10, 32, 84)), (0.34, (16, 84, 164)),
    (0.50, (24, 168, 204)), (0.64, (72, 216, 132)), (0.78, (238, 214, 74)),
    (0.90, (255, 88, 44)), (1.00, (255, 255, 255)),
)


def _waterfall_lut():
    table = []
    stops = WATERFALL_STOPS
    for index in range(256):
        level = index / 255
        if level <= stops[0][0]:
            table.append(stops[0][1])
            continue
        for (start, color), (end, following) in zip(stops, stops[1:]):
            if level <= end:
                mix = (level - start) / (end - start) if end > start else 0.0
                table.append(tuple(round(a + (b - a) * mix) for a, b in zip(color, following)))
                break
        else:
            table.append(stops[-1][1])
    return table


WATERFALL_LUT = _waterfall_lut()
WATERFALL_TRIPLETS = tuple(bytes(color) for color in WATERFALL_LUT)
_RESAMPLE_CACHE = {}


def _resample_indices(count, width):
    key = (count, width)
    indices = _RESAMPLE_CACHE.get(key)
    if indices is None:
        indices = [min(count - 1, x * count // width) for x in range(width)]
        if len(_RESAMPLE_CACHE) >= 64:
            _RESAMPLE_CACHE.clear()
        _RESAMPLE_CACHE[key] = indices
    return indices


def _color_triplet(value):
    return WATERFALL_TRIPLETS[0 if value <= 0 else 255 if value >= 1 else int(value * 255)]


def waterfall_ppm(rows, width, height, background=(9, 19, 33)):
    """Render stacked intensity rows (oldest first, 0..1) as a P6 PPM image."""
    width, height = max(1, width), max(1, height)
    rows = list(rows)[-height:]
    background_line = bytes(background) * width
    lines = [background_line] * (height - len(rows))
    for row in rows:
        count = len(row)
        if count == width:
            lines.append(b"".join(_color_triplet(value) for value in row))
        elif count:
            lines.append(b"".join(_color_triplet(row[index]) for index in _resample_indices(count, width)))
        else:
            lines.append(background_line)
    return f"P6\n{width} {height}\n255\n".encode() + b"".join(lines)


class WaterfallView:
    """Canvas that shows the newest waterfall row at the bottom and scrolls history upward."""

    def __init__(self, canvas, empty_text="", max_rows=240):
        self.canvas = canvas
        self.empty_text = empty_text
        self.rows = deque(maxlen=max_rows)
        self.photo = None
        self.item = None
        self.empty_item = None
        self.canvas.bind("<Configure>", self.redraw, add="+")
        self.canvas.bind("<Map>", self.redraw, add="+")

    def add_row(self, values):
        self.rows.append([max(0.0, min(1.0, float(value))) for value in values])
        self.redraw()

    def set_row(self, values):
        self.rows.clear()
        self.add_row(values)

    def clear(self):
        self.rows.clear()
        if self.item is not None:
            self.canvas.delete(self.item)
            self.item = None
        self.redraw()

    def redraw(self, _event=None):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 12 or height < 12 or not self.canvas.winfo_viewable():
            return
        if not self.rows:
            if self.item is not None:
                self.canvas.delete(self.item)
                self.item = None
            if self.empty_item is None:
                self.empty_item = self.canvas.create_text(
                    width / 2, height / 2, text=self.empty_text, fill=PALETTE["muted"],
                    font=("Segoe UI", 10))
            else:
                self.canvas.itemconfigure(self.empty_item, text=self.empty_text)
            self.canvas.coords(self.empty_item, width / 2, height / 2)
            return
        if self.empty_item is not None:
            self.canvas.delete(self.empty_item)
            self.empty_item = None
        data = waterfall_ppm(self.rows, width, height)
        self.photo = tk.PhotoImage(data=data)
        if self.item is None:
            self.item = self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        else:
            self.canvas.itemconfigure(self.item, image=self.photo)


class EqSlider(tk.Canvas):
    """Compact vertical equalizer slider drawn on a canvas."""

    def __init__(self, parent, value, command, height=82):
        super().__init__(parent, width=26, height=height, background=PALETTE["panel"],
                         highlightthickness=1, highlightbackground=PALETTE["line"],
                         highlightcolor=PALETTE["accent"], takefocus=1, cursor="hand2")
        self.value = quantize_gain(value)
        self.command = command
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Up>", lambda _event: self._nudge(0.5))
        self.bind("<Down>", lambda _event: self._nudge(-0.5))
        self.bind("<Home>", lambda _event: self._nudge(-self.value))
        self.bind("<Configure>", lambda _event: self.redraw())
        self.redraw()

    def _nudge(self, delta):
        self.apply_value(self.value + delta)
        return "break"

    def _press(self, event):
        self._from_y(event.y)

    def _drag(self, event):
        self._from_y(event.y)

    def _wheel(self, event):
        self.apply_value(self.value + (0.5 if event.delta > 0 else -0.5))

    def _from_y(self, y):
        height = self.winfo_height()
        top, bottom = 9, height - 8
        fraction = max(0.0, min(1.0, 1 - (y - top) / max(1, bottom - top)))
        self.apply_value(-GAIN_LIMIT + fraction * 2 * GAIN_LIMIT)

    def set(self, value):
        """Set the handle without invoking the callback (preset/reset loads)."""
        self.value = quantize_gain(value)
        self.redraw()

    def apply_value(self, value):
        """Set a user-chosen value and notify the owner."""
        gain = quantize_gain(value)
        if self.command is not None:
            self.command(gain)
        if gain != self.value:
            self.value = gain
            self.redraw()

    def redraw(self):
        self.delete("all")
        width = self.winfo_width() or 26
        height = self.winfo_height() or 82
        p = PALETTE
        centre = width / 2
        top, bottom = 9, height - 8
        zero = top + (GAIN_LIMIT - 0) / (2 * GAIN_LIMIT) * (bottom - top)
        value_y = top + (GAIN_LIMIT - self.value) / (2 * GAIN_LIMIT) * (bottom - top)
        self.create_line(centre, top, centre, bottom, fill=p["field"], width=5, capstyle="round")
        self.create_line(centre - 8, zero, centre + 8, zero, fill=p["line"])
        if abs(self.value) > 0.01:
            self.create_line(centre, zero, centre, value_y, fill=p["accent"], width=5, capstyle="round")
        handle = p["accent"] if abs(self.value) > 0.01 else p["text"]
        self.create_oval(centre - 7, value_y - 7, centre + 7, value_y + 7,
                         fill=handle, outline=p["bg"], width=2)


class Scanner:
    def __init__(self, window, profile, catalog):
        self.window = window
        self.profile = profile
        self.catalog = catalog
        self.local = public_safety.channel_data(profile["zip"])
        self.events = queue.Queue()
        self.capture = None
        self.pending = None
        self.closing = False
        self.close_job = None
        self.aircraft = []
        self.spectrum = None
        self.rf_scale = None
        self.rf_sweep = 0
        selected_rf = profile.get("rf_display", "5 fps")
        if not isinstance(selected_rf, str) or selected_rf not in RF_DISPLAY_RATES:
            selected_rf = "5 fps"
        self.rf_display = tk.StringVar(value=selected_rf)
        self.rf_display_fps = RF_DISPLAY_RATES[selected_rf]
        self.rf_no_iq = False
        self.rf_iq_at = None
        self.signals = []
        self.last_fm = {}
        self.rows = {}
        self.level = min(1.0, max(0.0, float(profile.get("audio_volume", 0.70))))
        self.muted = False
        self.audio_reading = None
        self.audio_read_at = 0.0
        self.audio_started_at = 0.0
        self.audio_save_job = None
        self.active_signal = None
        self.active_squelch = 0
        self.radius = tk.StringVar(value=str(profile["radius"]))
        self.band_category = tk.StringVar(value="All bands")
        self.band = tk.StringVar(value="FM broadcast (88–108 MHz)")
        self.band_info = None
        self.band_selector = None
        self.start = tk.StringVar(value="144")
        self.stop = tk.StringVar(value="148")
        self.mode = tk.StringVar(value="NFM")
        self.threshold = tk.StringVar(value="7")
        self.frequency = tk.StringVar(value=str(profile.get("initial_frequency") or "98.5"))
        self.identity_text = tk.StringVar(value="")
        self.record_button_text = tk.StringVar(value="Record")
        self.smart_button_text = tk.StringVar(value="Find activity")
        self.record_requested = False
        self.recording_path = None
        self.recording_at = 0.0
        self.last_recording = None
        self.saved_query = tk.StringVar(value="")
        self.saved_entries = {}
        self.aircraft_table_at = 0.0
        self.activity_rows = deque(maxlen=120)
        self.listen_mode = tk.StringVar(value="WFM")
        self.devices = receiver.audio_devices()
        realtek = next((name for name in self.devices if "realtek" in name.lower()), "Windows default")
        previous_output = profile.get("audio_output")
        self.output = tk.StringVar(value=previous_output if previous_output in self.devices else realtek)
        self.rf_gain = tk.StringVar(value=profile.get("audio_gain", "32.8"))
        self.squelch = tk.StringVar(value=profile.get("audio_squelch", "Auto"))
        self.step = tk.StringVar(value="Auto")
        self.audio_filter = tk.StringVar(value=profile.get("audio_filter", "Flat"))
        preset, self.eq_gains = resolve_equalizer(self.audio_filter.get(), profile.get("audio_eq"))
        self.audio_filter.set(preset)
        self.eq_labels = [tk.StringVar(value=self.format_gain(value)) for value in self.eq_gains]
        self.waterfall_button_text = tk.StringVar(value="Live RF spectrum and waterfall")
        self.audio_waterfall_at = 0.0
        self.volume_control = tk.DoubleVar(value=self.level)
        self.volume_text = tk.StringVar(value=f"{self.level:.0%}")
        self.mute_text = tk.StringVar(value="Mute")
        self.audio_channel = tk.StringVar(value="Receiver ready")
        self.audio_state = tk.StringVar(value="IDLE")
        self.audio_summary = tk.StringVar(value="Waiting for audio")
        self.squelch_detail = tk.StringVar(value="Auto uses moderate squelch on VHF/UHF AM and NFM.")
        self.input_level_text = tk.StringVar(value="— dBFS RMS")
        self.output_level_text = tk.StringVar(value="— dBFS peak")
        self.input_level = tk.DoubleVar()
        self.output_level = tk.DoubleVar()
        self.state = tk.StringVar(value="READY")
        self.status = tk.StringVar(value="Stop playback in SDR++ to free the dongle for this app.")
        self.meter = tk.DoubleVar()
        self.plane_count = tk.StringVar(value="Waiting for receiver")
        self.air_gain = tk.StringVar(value="38.6")
        self.watch_bank = tk.StringVar(value="Fire & EMS")
        self.watch_squelch = tk.StringVar(value="7")
        self.watch_now = tk.StringVar(value="Ready to scan")
        self.priority = receiver.VoiceChannel(**profile["priority"]) if profile.get("priority") else None
        self.voice_rows = {}
        self.sensor_frequency = tk.StringVar(value="433.92")
        self.setup_style()
        self.build()
        self.frequency.trace_add("write", lambda *_: self.update_frequency_identity())
        self.update_frequency_identity()
        self.change_band()
        self.restore_last_scan()
        self.show_nearby()
        self.show_saved()
        self.show_watch_bank()
        self.show_activity()
        self.window.after(100, self.poll)

    def setup_style(self):
        p = PALETTE
        self.window.title("Radio Desk · RTL-SDR")
        self.window.configure(background=p["bg"])
        self.window.geometry("1340x860")
        self.window.minsize(1120, 800)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(self.window)
        style.theme_use("clam")
        style.configure(".", font=("Segoe UI", 10), background=p["bg"], foreground=p["text"])
        style.configure("TFrame", background=p["bg"])
        style.configure("Card.TFrame", background=p["panel"])
        style.configure("Dock.TFrame", background=p["panel_alt"])
        style.configure("TLabel", background=p["bg"], foreground=p["text"])
        style.configure("Card.TLabel", background=p["panel"], foreground=p["text"])
        style.configure("Muted.TLabel", foreground=p["muted"])
        style.configure("CardMuted.TLabel", background=p["panel"], foreground=p["muted"])
        style.configure("DockMuted.TLabel", background=p["panel_alt"], foreground=p["muted"])
        style.configure("Dock.TLabel", background=p["panel_alt"], foreground=p["text"])
        style.configure("Heading.TLabel", font=("Segoe UI", 11, "bold"), background=p["panel"])
        style.configure("Eyebrow.TLabel", font=("Segoe UI", 8, "bold"), foreground=p["muted"],
                        background=p["panel"])
        style.configure("DockEyebrow.TLabel", font=("Segoe UI", 8, "bold"), foreground=p["accent"],
                        background=p["panel_alt"])
        style.configure("AudioTitle.TLabel", font=("Segoe UI", 19, "bold"), background=p["panel"])
        style.configure("Title.TLabel", font=("Segoe UI", 23, "bold"))
        style.configure("State.TLabel", background=p["secondary"], foreground=p["accent"],
                        padding=(13, 7), font=("Segoe UI", 9, "bold"))
        style.configure("TButton", padding=(10, 6), background=p["secondary"],
                        foreground=p["text"], bordercolor=p["line"], lightcolor=p["secondary"],
                        darkcolor=p["secondary"], relief="flat")
        style.map("TButton", background=[("active", p["line"])],
                  bordercolor=[("focus", p["accent"])])
        style.configure("Small.TButton", padding=(6, 4), font=("Segoe UI", 10))
        style.configure("Primary.TButton", foreground=p["bg"], background=p["accent"],
                        bordercolor=p["accent"], lightcolor=p["accent"], darkcolor=p["accent"],
                        font=("Segoe UI", 10, "bold"))
        style.map("Primary.TButton", background=[("active", "#90f5d8")])
        style.configure("Danger.TButton", foreground=p["text"], background="#2a2333",
                        bordercolor="#4a3340", lightcolor="#2a2333", darkcolor="#2a2333")
        style.map("Danger.TButton", background=[("active", "#3d2d42")])
        for item in ("TEntry", "TCombobox", "TSpinbox"):
            style.configure(item, fieldbackground=p["field"], background=p["secondary"],
                            foreground=p["text"], bordercolor=p["line"], arrowcolor=p["text"],
                            insertcolor=p["text"], padding=5)
            style.map(item, fieldbackground=[("readonly", p["field"])],
                      foreground=[("readonly", p["text"])], selectbackground=[("readonly", p["field"])],
                      selectforeground=[("readonly", p["text"])],
                      bordercolor=[("focus", p["accent"])])
        style.configure("Tune.TEntry", font=("Segoe UI", 13, "bold"), padding=(8, 2),
                        fieldbackground=p["field"], foreground=p["text"], bordercolor=p["line"],
                        insertcolor=p["text"])
        style.map("Tune.TEntry", bordercolor=[("focus", p["accent"])])
        self.window.option_add("*TCombobox*Listbox.background", p["field"])
        self.window.option_add("*TCombobox*Listbox.foreground", p["text"])
        self.window.option_add("*TCombobox*Listbox.selectBackground", p["line"])
        style.configure("TNotebook", background=p["bg"], borderwidth=0)
        style.configure("TNotebook.Tab", padding=(18, 6), background=p["bg"], foreground=p["muted"],
                        font=("Segoe UI", 10))
        style.map("TNotebook.Tab", background=[("selected", p["panel"])],
                  foreground=[("selected", p["accent"])],
                  font=[("selected", ("Segoe UI", 10, "bold"))])
        style.configure("Treeview", background=p["panel"], fieldbackground=p["panel"],
                        foreground=p["text"], rowheight=28, borderwidth=0)
        style.configure("Treeview.Heading", background=p["secondary"], foreground=p["muted"],
                        font=("Segoe UI", 9, "bold"), padding=(7, 6), relief="flat")
        style.map("Treeview", background=[("selected", "#245471")])
        style.configure("Horizontal.TProgressbar", background=p["accent"], troughcolor=p["field"],
                        bordercolor=p["field"], lightcolor=p["accent"], darkcolor=p["accent"])
        style.configure("Input.Horizontal.TProgressbar", background=p["blue"], troughcolor=p["field"],
                        bordercolor=p["field"], lightcolor=p["blue"], darkcolor=p["blue"])
        for scale in ("Horizontal.TScale", "Vertical.TScale"):
            style.configure(scale, background=p["panel"], troughcolor=p["field"],
                            bordercolor=p["line"], lightcolor=p["accent"], darkcolor=p["line"])
            style.map(scale, background=[("active", p["panel"])])
        style.configure("TSeparator", background=p["line"])
        self.window.bind("<Control-m>", lambda _event: self.toggle_mute())
        self.window.bind("<Control-Return>", lambda _event: self.start_listen())

    def build(self):
        body = ttk.Frame(self.window, padding=(22, 8))
        body.pack(fill="both", expand=True)
        header = ttk.Frame(body)
        header.pack(fill="x", pady=(0, 7))
        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x")
        ttk.Label(header, text="Radio Desk", style="Title.TLabel").pack(side="left")
        self.location = ttk.Label(header, text=f'{self.catalog["place"]}  ·  {self.catalog["zip"]}',
                                  style="Muted.TLabel")
        self.location.pack(side="left", padx=22, pady=(9, 0))
        ttk.Label(header, textvariable=self.state, style="State.TLabel").pack(side="right")
        IconButton(header, text="Setup", icon="gear", style="Small.TButton",
                   command=self.edit_setup).pack(side="right", padx=(10, 0))
        ttk.Label(header, text="Ctrl+Enter listen  ·  Ctrl+M mute", style="Muted.TLabel").pack(
            side="right", padx=(0, 6))

        self.tabs = ttk.Notebook(body)
        self.tabs.pack(fill="both", expand=True)
        explore, audio, nearby, flight, safety, sensors, saved = (
            ttk.Frame(self.tabs, style="Card.TFrame", padding=10) for _ in range(7))
        self.audio_tab = audio
        self.flight_tab = flight
        for page, title in zip((explore, audio, nearby, flight, safety, sensors, saved),
                               ("Band scanner", "Audio monitor", "Nearby FM", "Aircraft radar", "Public safety",
                                "Sensors", "Saved channels")):
            self.tabs.add(page, text=title)
        self.build_audio(audio)

        controls = ttk.Frame(explore, style="Card.TFrame")
        controls.pack(fill="x", pady=(0, 8))
        category = ttk.Combobox(controls, values=CATEGORIES, textvariable=self.band_category,
                                state="readonly", width=20)
        category.pack(side="left", padx=(0, 7))
        category.bind("<<ComboboxSelected>>", self.change_category)
        self.band_selector = ttk.Combobox(controls, values=tuple(BANDS), textvariable=self.band,
                                          state="readonly", width=42)
        self.band_selector.pack(side="left")
        self.band_selector.bind("<<ComboboxSelected>>", self.change_band)
        self.custom = ttk.Frame(controls, style="Card.TFrame")
        self.custom.pack(side="left", padx=10)
        for title, var in (("From MHz", self.start), ("To MHz", self.stop)):
            ttk.Label(self.custom, text=title, style="CardMuted.TLabel").pack(side="left", padx=(0, 5))
            ttk.Entry(self.custom, textvariable=var, width=8).pack(side="left", padx=(0, 8))
        ttk.Label(self.custom, text="Scan mode", style="CardMuted.TLabel").pack(side="left", padx=(0, 4))
        ttk.Combobox(self.custom, values=tuple(MODES), textvariable=self.mode,
                     state="readonly", width=5).pack(side="left")
        self.band_range = ttk.Label(controls, style="CardMuted.TLabel")
        self.band_range.pack(side="left", padx=12)
        ttk.Button(controls, text="Scan & save", style="Primary.TButton",
                   command=self.start_scan).pack(side="right")
        IconButton(controls, textvariable=self.smart_button_text, icons={"Find activity": "search", "Stop hunt": "stop"},
                   command=self.toggle_smart).pack(side="right", padx=(0, 7))
        IconButton(controls, textvariable=self.waterfall_button_text, icons={"Live RF spectrum and waterfall": "wave", "Stop live RF": "stop"},
                   command=self.toggle_waterfall).pack(side="right", padx=(0, 7))
        threshold_box = ttk.Frame(controls, style="Card.TFrame")
        threshold_box.pack(side="right", padx=8)
        ttk.Label(threshold_box, text="Min. dB", style="CardMuted.TLabel").pack(side="left")
        ttk.Entry(threshold_box, textvariable=self.threshold, width=4).pack(side="left", padx=4)
        ttk.Button(threshold_box, text="Auto", style="Small.TButton",
                   command=self.auto_threshold).pack(side="left")
        self.rf_display_controls(explore)
        self.band_info = ttk.Label(explore, style="CardMuted.TLabel", wraplength=1200)
        self.band_info.pack(anchor="w", pady=(0, 8))

        visual = ttk.Frame(explore, style="Card.TFrame")
        visual.pack(fill="x", pady=(0, 10))
        self.chart = tk.Canvas(visual, background=PALETTE["bg"], height=128, highlightthickness=0)
        self.chart.pack(fill="x")
        self.chart.bind("<Configure>", self.draw_spectrum)
        self.chart.bind("<Map>", self.draw_spectrum)
        self.rf_waterfall = tk.Canvas(visual, background=PALETTE["bg"], height=116, highlightthickness=0)
        if self.rf_display_fps:
            self.rf_waterfall.pack(fill="x", pady=(5, 0))
        self.rf_view = WaterfallView(
            self.rf_waterfall,
            empty_text="RF waterfall · history scrolls as live RF sweeps arrive")

        results = ttk.Frame(explore, style="Card.TFrame")
        results.pack(fill="both", expand=True)
        main = ttk.Frame(results, style="Card.TFrame")
        main.pack(side="left", fill="both", expand=True, padx=(0, 12))
        side = ttk.Frame(results, style="Card.TFrame")
        side.pack(side="right", fill="both")
        self.hits_header = ttk.Label(main, text="Scan results", style="Heading.TLabel")
        self.hits_header.pack(anchor="w", pady=(0, 5))
        ttk.Label(side, text="Local channels", style="Heading.TLabel").pack(anchor="w", pady=(0, 5))
        self.hits = self.table(main, (("Frequency", 92), ("Above floor", 92), ("Mode", 55),
                                      ("Change", 78), ("Possible station", 220)), height=4)
        self.quick = self.table(side, (("Frequency", 95), ("Channel", 205)), height=4)
        self.quick_source = ttk.Button(side, text="Channel source", command=self.open_source)
        self.quick_source.pack(anchor="w", pady=(7, 0))

        rangebar = ttk.Frame(nearby, style="Card.TFrame")
        rangebar.pack(fill="x", pady=(0, 12))
        ttk.Label(rangebar, text="Search radius (mi)", style="Card.TLabel").pack(side="left", padx=(0, 7))
        radius_field = ttk.Spinbox(rangebar, from_=1, to=self.catalog["max_radius"],
                                   textvariable=self.radius, width=6, command=self.show_nearby)
        radius_field.pack(side="left")
        radius_field.bind("<Return>", self.show_nearby)
        IconButton(rangebar, text="Update", icon="refresh", command=self.show_nearby).pack(side="left", padx=7)
        self.nearby_count = ttk.Label(rangebar, style="CardMuted.TLabel")
        self.nearby_count.pack(side="left", padx=6)
        ttk.Button(rangebar, text="Station data", command=lambda: webbrowser.open(
            self.catalog["source"])).pack(side="right")
        self.nearby = self.table(nearby, (("Frequency", 115), ("Call sign", 125), ("Format", 175),
                                          ("Community of license", 245), ("Miles", 85), ("Last scan", 110)))
        ttk.Label(nearby, text=self.catalog["source_note"], style="CardMuted.TLabel").pack(
            anchor="w", pady=(6, 0))

        flightbar = ttk.Frame(flight, style="Card.TFrame")
        flightbar.pack(fill="x", pady=(0, 12))
        ttk.Label(flightbar, text="1090 MHz ADS-B", style="Heading.TLabel").pack(side="left")
        ttk.Label(flightbar, textvariable=self.plane_count, style="CardMuted.TLabel").pack(
            side="left", padx=14)
        ttk.Button(flightbar, text="Start aircraft radar", style="Primary.TButton",
                   command=self.start_aircraft).pack(side="right")
        ttk.Combobox(flightbar, textvariable=self.air_gain, values=("28.0", "32.8", "38.6", "42.1", "49.6"),
                     state="readonly", width=5).pack(side="right", padx=(4, 12))
        ttk.Label(flightbar, text="Gain dB", style="CardMuted.TLabel").pack(side="right")
        flightbody = ttk.Frame(flight, style="Card.TFrame")
        flightbody.pack(fill="both", expand=True)
        self.radar = tk.Canvas(flightbody, background=PALETTE["bg"], highlightthickness=0, width=390)
        self.radar.pack(side="left", fill="both", expand=True, padx=(0, 12))
        self.radar.bind("<Configure>", self.draw_radar)
        self.flight_table = self.table(flightbody, (("Flight / ICAO", 104), ("Altitude", 77),
                                                    ("Speed", 70), ("Miles", 60), ("Position", 82),
                                                    ("Frames", 62), ("Age", 55)),
                                       side="right", expand=False)
        ttk.Label(flight, text="Solid markers: paired ADS-B fixes. Hollow markers: estimates near the receiver.",
                  style="CardMuted.TLabel").pack(anchor="w", pady=(6, 0))

        watchbar = ttk.Frame(safety, style="Card.TFrame")
        watchbar.pack(fill="x", pady=(0, 12))
        bank = ttk.Combobox(watchbar, textvariable=self.watch_bank,
                            values=tuple(public_safety.banks(self.local)), state="readonly", width=16)
        bank.pack(side="left")
        bank.bind("<<ComboboxSelected>>", self.show_watch_bank)
        ttk.Label(watchbar, text="Squelch dB", style="CardMuted.TLabel").pack(side="left", padx=(12, 5))
        ttk.Entry(watchbar, textvariable=self.watch_squelch, width=5).pack(side="left")
        ttk.Button(watchbar, text="Scan bank", style="Primary.TButton", command=self.start_watch).pack(
            side="left", padx=(9, 6))
        IconButton(watchbar, text="Hold selected", icon="pause", command=self.hold_channel).pack(side="left", padx=(0, 6))
        IconButton(watchbar, text="Set priority", icon="star", command=self.set_priority).pack(side="left", padx=(0, 6))
        IconButton(watchbar, text="Add tuned channel", icon="plus", command=self.add_watch_channel).pack(side="left")
        ttk.Button(watchbar, text="Open digital decoder", command=self.open_decoder).pack(side="right")
        ttk.Label(safety, textvariable=self.watch_now, style="CardMuted.TLabel").pack(anchor="w", pady=(0, 7))
        safety_top = ttk.Frame(safety, style="Card.TFrame")
        safety_top.pack(fill="both", expand=True)
        analog = ttk.Frame(safety_top, style="Card.TFrame")
        analog.pack(side="left", fill="both", expand=True, padx=(0, 12))
        data = ttk.Frame(safety_top, style="Card.TFrame")
        data.pack(side="right", fill="both", expand=True)
        ttk.Label(analog, text="Analog receive bank", style="Heading.TLabel").pack(anchor="w", pady=(0, 5))
        ttk.Label(data, text="Clear digital voice · SDRTrunk", style="Heading.TLabel").pack(anchor="w", pady=(0, 5))
        self.voice_list = self.table(analog, (("Frequency", 95), ("Channel", 245), ("Priority", 76)), height=6)
        self.digital_list = self.table(data, (("Frequency", 96), ("Channel", 220),
                                              ("Mode", 64), ("Network details", 147)), height=6)
        IconButton(data, text="Add digital channel", icon="plus", command=self.add_digital_channel).pack(
            anchor="w", pady=(6, 0))
        log = ttk.Frame(safety, style="Card.TFrame")
        log.pack(fill="both", expand=True, pady=(12, 0))
        ttk.Label(log, text="Activity log", style="Heading.TLabel").pack(anchor="w", pady=(0, 5))
        self.watch_log = self.table(log, (("Local time", 180), ("Frequency", 95),
                                         ("Channel", 300), ("Above floor", 110)), height=5)

        sensor_bar = ttk.Frame(sensors, style="Card.TFrame")
        sensor_bar.pack(fill="x", pady=(0, 12))
        ttk.Label(sensor_bar, text="Environmental sensors", style="Heading.TLabel").pack(side="left")
        ttk.Combobox(sensor_bar, textvariable=self.sensor_frequency, state="readonly",
                     values=("433.92", "915", "868.3", "315"), width=8).pack(side="left", padx=(14, 5))
        ttk.Label(sensor_bar, text="MHz", style="CardMuted.TLabel").pack(side="left")
        ttk.Button(sensor_bar, text="Start sensor receiver", style="Primary.TButton",
                   command=self.start_sensors).pack(side="right")
        ttk.Label(sensors, text="Temperature, humidity, weather and similar sensors using rtl_433.",
                  style="CardMuted.TLabel").pack(anchor="w", pady=(0, 7))
        self.sensor_list = self.table(sensors, (("Seen", 170), ("Model", 230), ("Sensor ID", 110),
                                               ("Readings", 490)))
        self.sensor_events = {}

        savedbar = ttk.Frame(saved, style="Card.TFrame")
        savedbar.pack(fill="x", pady=(0, 8))
        ttk.Label(savedbar, text="Bookmarks", style="Heading.TLabel").pack(side="left")
        ttk.Button(savedbar, text="Open SDR++ with bookmarks", command=self.open_sdrpp).pack(side="right")
        IconButton(savedbar, text="Open saved files", icon="folder", command=self.open_files).pack(side="right", padx=7)
        manage = ttk.Frame(saved, style="Card.TFrame")
        manage.pack(fill="x", pady=(0, 8))
        ttk.Label(manage, text="Filter", style="CardMuted.TLabel").pack(side="left", padx=(0, 4))
        ttk.Entry(manage, textvariable=self.saved_query, width=24).pack(side="left", padx=(0, 8))
        IconButton(manage, text="Rename", icon="edit", command=self.rename_saved).pack(side="left", padx=(0, 5))
        IconButton(manage, text="Delete", icon="trash", style="Danger.TButton", command=self.delete_saved).pack(
            side="left", padx=(0, 5))
        IconButton(manage, text="Export all", icon="export", command=self.export_bookmarks).pack(side="left", padx=(0, 5))
        IconButton(manage, text="Open recordings", icon="folder", command=self.open_recordings).pack(side="right")
        self.saved = self.table(saved, (("Frequency", 120), ("Mode", 90),
                                        ("Name", 400), ("List", 150)))
        self.saved_query.trace_add("write", lambda *_: self.show_saved())

        dock = ttk.Frame(footer, padding=(14, 7), style="Card.TFrame")
        dock.pack(fill="x", pady=(8, 0))
        top = ttk.Frame(dock, style="Card.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text="LIVE TUNING", style="Eyebrow.TLabel").pack(side="left", padx=(0, 10))
        self.tuning_controls(top, width=10, mode_padx=10, show_monitor=True)
        ttk.Label(top, textvariable=self.identity_text, style="CardMuted.TLabel").pack(side="left", padx=(10, 0))
        ttk.Label(top, textvariable=self.volume_text, style="Card.TLabel").pack(side="right")
        ttk.Scale(top, from_=0, to=1, variable=self.volume_control, length=128,
                  command=self.change_volume).pack(side="right", padx=(6, 8))
        ttk.Label(top, text="Volume", style="CardMuted.TLabel").pack(side="right")
        IconButton(top, textvariable=self.mute_text, icons={"Mute": "speaker", "Unmute": "muted"}, command=self.toggle_mute).pack(side="right", padx=(0, 12))

        bottom = ttk.Frame(dock, style="Card.TFrame")
        bottom.pack(fill="x", pady=(6, 0))
        ttk.Label(bottom, textvariable=self.audio_summary, style="CardMuted.TLabel").pack(
            side="left", padx=(0, 9))
        ttk.Progressbar(bottom, variable=self.meter, maximum=100, length=96).pack(side="left")
        IconButton(bottom, text="Stop receiver", icon="stop", style="Danger.TButton",
                   command=self.stop_receiver).pack(side="right")
        IconButton(bottom, text="Listen", icon="play", ink=PALETTE["bg"], style="Primary.TButton",
                   command=lambda: self.start_listen(show_monitor=True)).pack(side="right", padx=(0, 7))
        IconButton(bottom, text="Audio monitor", icon="wave",
                   command=lambda: self.tabs.select(self.audio_tab)).pack(side="right", padx=(0, 7))
        IconButton(bottom, text="Save favorite", icon="star", command=self.save_current).pack(side="right", padx=(0, 7))
        IconButton(bottom, textvariable=self.record_button_text, icons={"Record": "record", "Stop rec": "stop"}, command=self.toggle_recording).pack(
            side="right", padx=(0, 7))
        ttk.Label(footer, textvariable=self.status, style="Muted.TLabel", wraplength=1200).pack(
            fill="x", pady=(6, 0))

    def mode_control(self, parent):
        control = ttk.Combobox(parent, values=tuple(MODES), textvariable=self.listen_mode,
                               state="readonly", width=5)
        control.bind("<<ComboboxSelected>>", self.apply_tuning)
        return control

    def tuning_controls(self, parent, *, width=10, step_pad=0, mode_padx=12, show_monitor=False):
        ttk.Button(parent, text="−", width=3, style="Small.TButton",
                   command=lambda: self.step_frequency(-1)).pack(side="left")
        entry = ttk.Entry(parent, textvariable=self.frequency, width=width, style="Tune.TEntry")
        entry.pack(side="left", padx=4)
        entry.bind("<Return>", lambda _: self.start_listen(show_monitor=show_monitor))
        ttk.Button(parent, text="+", width=3, style="Small.TButton",
                   command=lambda: self.step_frequency(1)).pack(side="left")
        ttk.Label(parent, text="MHz", style="CardMuted.TLabel").pack(side="left", padx=(6, 10))
        self.mode_control(parent).pack(side="left", padx=(0, mode_padx))
        ttk.Label(parent, text="Step", style="CardMuted.TLabel").pack(side="left", padx=(0, 4))
        ttk.Combobox(parent, textvariable=self.step, state="readonly", width=5,
                     values=STEP_VALUES).pack(side="left", padx=(0, step_pad))

    def build_audio(self, page):
        header = ttk.Frame(page, style="Card.TFrame")
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, textvariable=self.audio_channel, style="AudioTitle.TLabel").pack(side="left")
        ttk.Label(header, textvariable=self.audio_state, style="State.TLabel").pack(side="right")
        control = ttk.Frame(page, style="Card.TFrame")
        control.pack(fill="x", pady=(0, 12))
        self.tuning_controls(control, width=11, step_pad=12)
        ttk.Label(control, text="RF gain", style="CardMuted.TLabel").pack(side="left", padx=(0, 4))
        gain = ttk.Combobox(control, textvariable=self.rf_gain, state="readonly", width=6,
                            values=("Auto", "0.0", "14.4", "19.7", "25.4", "32.8", "38.6", "42.1", "49.6"))
        gain.pack(side="left", padx=(0, 12))
        gain.bind("<<ComboboxSelected>>", self.apply_audio_controls)
        ttk.Label(control, text="Squelch", style="CardMuted.TLabel").pack(side="left", padx=(0, 4))
        squelch = ttk.Combobox(control, textvariable=self.squelch, state="readonly", width=6,
                               values=("Auto", "Off", "8", "16", "24", "32", "48", "64", "90", "120"))
        squelch.pack(side="left")
        squelch.bind("<<ComboboxSelected>>", self.apply_audio_controls)
        IconButton(control, text="Stop", icon="stop", style="Danger.TButton",
                   command=self.stop_receiver).pack(side="right")
        IconButton(control, text="Listen", icon="play", ink=PALETTE["bg"], style="Primary.TButton", command=self.start_listen).pack(
            side="right", padx=(0, 7))
        IconButton(control, textvariable=self.record_button_text, icons={"Record": "record", "Stop rec": "stop"},
                   command=self.toggle_recording).pack(side="right", padx=(0, 7))

        self.rf_display_controls(page)
        middle = ttk.Frame(page, style="Card.TFrame")
        middle.pack(fill="both", expand=True)
        spectrum = ttk.Frame(middle, style="Card.TFrame")
        spectrum.pack(fill="both", expand=True, side="left", padx=(0, 18))
        heading = ttk.Frame(spectrum, style="Card.TFrame")
        heading.pack(fill="x")
        ttk.Label(heading, text="Live audio spectrum", style="Heading.TLabel").pack(side="left")
        ttk.Label(heading, text="Input before volume and EQ · dBFS", style="CardMuted.TLabel").pack(
            side="right")
        self.audio_graph = tk.Canvas(spectrum, background=PALETTE["bg"], height=150, highlightthickness=0)
        self.audio_graph.pack(fill="both", expand=True, pady=(6, 6))
        self.audio_graph.bind("<Configure>", self.draw_audio)
        ttk.Label(spectrum, text="Audio waterfall · newest audio at the bottom", style="CardMuted.TLabel").pack(
            anchor="w", pady=(2, 4))
        self.audio_waterfall = tk.Canvas(spectrum, background=PALETTE["bg"], height=104,
                                         highlightthickness=0)
        self.audio_waterfall.pack(fill="x")
        self.audio_view = WaterfallView(
            self.audio_waterfall, "Audio waterfall appears while the receiver is running")

        meters = ttk.Frame(spectrum, style="Card.TFrame")
        meters.pack(fill="x", pady=(9, 0))
        meters.columnconfigure(0, weight=1)
        meters.columnconfigure(1, weight=1)
        for column, (label, variable, text, bar_style) in enumerate((
            ("Receiver input", self.input_level, self.input_level_text, "Input.Horizontal.TProgressbar"),
            ("Speaker output", self.output_level, self.output_level_text, "Horizontal.TProgressbar"),
        )):
            block = ttk.Frame(meters, style="Card.TFrame")
            block.grid(row=0, column=column, sticky="ew", padx=(0, 14) if column == 0 else (14, 0))
            row = ttk.Frame(block, style="Card.TFrame")
            row.pack(fill="x")
            ttk.Label(row, text=label, style="CardMuted.TLabel").pack(side="left")
            ttk.Label(row, textvariable=text, style="Card.TLabel").pack(side="right")
            ttk.Progressbar(block, variable=variable, maximum=100, style=bar_style).pack(
                fill="x", pady=(4, 0))

        output = ttk.Frame(middle, style="Card.TFrame")
        output.pack(fill="y", side="right")
        ttk.Label(output, text="Speaker output", style="Heading.TLabel").pack(anchor="w")
        device = ttk.Combobox(output, values=tuple(self.devices), textvariable=self.output,
                              state="readonly", width=30)
        device.pack(fill="x", pady=(6, 8))
        device.bind("<<ComboboxSelected>>", self.apply_audio_controls)
        controls = ttk.Frame(output, style="Card.TFrame")
        controls.pack(fill="x", pady=(0, 6))
        IconButton(controls, textvariable=self.mute_text, icons={"Mute": "speaker", "Unmute": "muted"}, command=self.toggle_mute).pack(side="left")
        self.test_button = IconButton(controls, text="Test speaker", icon="speaker", command=self.test_output)
        self.test_button.pack(side="right")
        volume_row = ttk.Frame(output, style="Card.TFrame")
        volume_row.pack(fill="x", pady=(6, 4))
        ttk.Label(volume_row, text="Volume", style="CardMuted.TLabel").pack(side="left", padx=(0, 8))
        ttk.Scale(volume_row, from_=0, to=1, variable=self.volume_control, length=140,
                  command=self.change_volume).pack(side="left")
        ttk.Label(volume_row, textvariable=self.volume_text, style="Card.TLabel").pack(side="right")

        ttk.Separator(output, orient="horizontal").pack(fill="x", pady=(10, 9))
        eq_header = ttk.Frame(output, style="Card.TFrame")
        eq_header.pack(fill="x")
        ttk.Label(eq_header, text="Equalizer", style="Heading.TLabel").pack(side="left")
        eq = ttk.Combobox(eq_header, textvariable=self.audio_filter, values=FILTERS,
                          state="readonly", width=13)
        eq.pack(side="right")
        eq.bind("<<ComboboxSelected>>", self.apply_equalizer)
        self.eq_curve = tk.Canvas(output, background=PALETTE["bg"], height=58, highlightthickness=0)
        self.eq_curve.pack(fill="x", pady=(6, 6))
        self.eq_curve.bind("<Configure>", self.draw_eq_curve)
        sliders = ttk.Frame(output, style="Card.TFrame")
        sliders.pack(fill="x")
        self.eq_sliders = []
        for index, centre in enumerate(BAND_CENTERS):
            sliders.columnconfigure(index, weight=1)
            column = ttk.Frame(sliders, style="Card.TFrame")
            column.grid(row=0, column=index, sticky="nsew")
            ttk.Label(column, textvariable=self.eq_labels[index], style="Card.TLabel",
                      font=("Segoe UI", 8, "bold")).pack()
            slider = EqSlider(column, self.eq_gains[index],
                              lambda value, position=index: self.on_eq_slider(position, value))
            slider.pack(pady=2)
            self.eq_sliders.append(slider)
            label = band_label(centre)
            ttk.Label(column, text=label, style="CardMuted.TLabel",
                      font=("Segoe UI", 8)).pack()
        eq_footer = ttk.Frame(output, style="Card.TFrame")
        eq_footer.pack(fill="x", pady=(6, 0))
        ttk.Label(eq_footer, text="Live · drag sliders for custom EQ", style="CardMuted.TLabel").pack(side="left")
        IconButton(eq_footer, text="Reset", icon="refresh", style="Small.TButton", command=self.reset_equalizer).pack(side="right")
        ttk.Label(output, textvariable=self.squelch_detail, style="CardMuted.TLabel",
                  wraplength=270).pack(anchor="w", pady=(10, 0))
        self.draw_eq_curve()

    def table(self, parent, columns, height=9, side="top", expand=True):
        box = ttk.Frame(parent, style="Card.TFrame")
        box.pack(side=side, fill="both", expand=expand)
        table = ttk.Treeview(box, columns=list(range(len(columns))), show="headings", height=height)
        for index, (label, width) in enumerate(columns):
            table.heading(index, text=label)
            table.column(index, width=width, minwidth=49, stretch=index == len(columns) - 1)
        bar = ttk.Scrollbar(box, command=table.yview)
        table.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        table.pack(side="left", fill="both", expand=True)
        table.tag_configure("alternate", background="#15263a")
        table.bind("<<TreeviewSelect>>", self.select_channel)
        table.bind("<Double-1>", self.listen_to_row)
        self.rows[table] = {}
        return table

    def fill(self, table, records):
        table.delete(*table.get_children())
        self.rows[table] = {}
        keys = []
        for index, (values, signal) in enumerate(records):
            key = table.insert("", "end", values=values,
                               tags=("alternate",) if index % 2 else ())
            keys.append(key)
            if signal is not None:
                self.rows[table][key] = signal
        return keys

    @staticmethod
    def megahertz(hz):
        return f"{hz / 1e6:.6f}".rstrip("0").rstrip(".")

    def filtered_bands(self, category=None):
        return bands_for_category(category or self.band_category.get())

    def change_category(self, _event=None):
        choices = self.filtered_bands()
        if self.band_selector is not None:
            self.band_selector.configure(values=choices)
        if choices and self.band.get() not in choices:
            self.band.set(choices[0])
        self.change_band()

    def change_band(self, _event=None):
        band = BANDS[self.band.get()]
        if self.band_category.get() not in ("All bands", band.category):
            self.band_category.set(band.category)
            if self.band_selector is not None:
                self.band_selector.configure(values=self.filtered_bands())
        if band.label == "Custom":
            self.band_range.pack_forget()
            if self.band_selector is not None:
                self.custom.pack(side="left", after=self.band_selector, padx=10)
            else:
                self.custom.pack(side="left", padx=10)
        else:
            self.custom.pack_forget()
            self.band_range.configure(text=f"{self.megahertz(band.start)}–{self.megahertz(band.stop)} MHz · {band.mode}")
            if self.band_selector is not None:
                self.band_range.pack(side="left", after=self.band_selector, padx=12)
            else:
                self.band_range.pack(side="left", padx=12)
        self.threshold.set(str(band.threshold))
        channels = self.quick_channels(band.label)
        if band.label == "FM" and not channels:
            try:
                radius = self.radius_value()
            except (ValueError, TypeError):
                radius = float(self.profile.get("radius", 60) or 60)
            channels = {row["frequency_hz"]: row["call"]
                        for row in nearby_stations(self.catalog, radius)[:8]}
        self.fill(self.quick, [((self.megahertz(hz), name), Signal(hz, None, band.mode, name))
                               for hz, name in channels.items()])
        self.quick_source.state(["!disabled"] if channels else ["disabled"])
        if self.band_info is not None:
            suffix = f"  ·  {len(channels)} shortcut channels" if channels else ""
            self.band_info.configure(text=band.description + suffix)

    def update_frequency_identity(self):
        try:
            hz = round(float(self.frequency.get()) * 1e6)
        except (ValueError, OverflowError, tk.TclError):
            self.identity_text.set("")
            return
        if not 500_000 <= hz <= 1_766_000_000:
            self.identity_text.set("Out of range (0.5–1766 MHz)")
            return
        self.identity_text.set(identify_frequency(hz, self.catalog, self.local))

    def auto_threshold(self):
        spectrum = self.spectrum if isinstance(self.spectrum, dict) else {}
        points = spectrum.get("points")
        values = []
        if isinstance(points, list):
            for pair in points:
                if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    value = pair[1]
                    if (isinstance(value, (int, float)) and not isinstance(value, bool)
                            and math.isfinite(value)):
                        values.append(float(value))
        if len(values) < 8:
            self.status.set("Run a scan or live waterfall first, then press Auto.")
            return
        suggested = suggest_threshold(values)
        self.threshold.set(f"{suggested:g}")
        self.status.set(f"Auto threshold {suggested:g} dB from measured noise spread.")

    def open_source(self):
        band = BANDS[self.band.get()]
        source = self.local["sources"].get("Aviation voice" if band.label == "Airband" else "NOAA weather"
                                           if band.label == "Weather" else "")
        webbrowser.open(source or self.catalog["format_source"])

    def edit_setup(self):
        if self.capture is not None:
            self.status.set("Stop the receiver before changing setup.")
            return
        dialog = SetupDialog(self.window, self.profile)
        if dialog.result:
            try:
                old_zip = self.profile.get("zip")
                self.profile, self.catalog = complete_setup(dialog.result)
                self.local = public_safety.channel_data(self.profile["zip"])
                self.priority = None
                self.profile.pop("priority", None)
                if old_zip != self.profile.get("zip"):
                    self.last_fm.clear()
                try:
                    radio_profile.write_json(radio_profile.PROFILES, self.profile)
                except OSError:
                    pass
                self.radius.set(str(self.profile["radius"]))
                self.location.configure(text=f'{self.catalog["place"]}  ·  {self.catalog["zip"]}')
                self.show_nearby()
                self.show_watch_bank()
                self.change_band()
                self.update_frequency_identity()
                self.status.set("Setup saved on this computer.")
            except (OSError, ValueError, RuntimeError, KeyError) as error:
                configure_paths(self.profile)
                self.status.set(str(error))

    def quick_channels(self, label):
        channels = self.local["quick"].get(label)
        if channels:
            return {int(hz): name for hz, name in channels.items()}
        plan = CHANNEL_PLANS.get(label)
        if plan:
            return dict(plan)
        if label == "Weather":
            return {channel.hz: channel.name for channel in public_safety.WEATHER}
        return {}

    def radius_value(self):
        value = float(self.radius.get())
        if not 1 <= value <= self.catalog["max_radius"]:
            raise ValueError(f'Enter a radius from 1 to {self.catalog["max_radius"]} miles.')
        return value

    def show_nearby(self, _event=None):
        try:
            radius = self.radius_value()
        except ValueError:
            self.status.set(f'Enter a radius from 1 to {self.catalog["max_radius"]} miles.')
            return
        stations = nearby_stations(self.catalog, radius)
        stations.sort(key=lambda entry: (-self.last_fm.get(entry["frequency_hz"], -math.inf),
                                         entry["miles"]))
        self.nearby_count.configure(text=f"{len(stations)} licensed entries")
        if self.profile["radius"] != radius:
            self.profile["radius"] = radius
            radio_profile.write_json(radio_profile.PROFILES, self.profile)
        records = []
        for entry in stations:
            hz = entry["frequency_hz"]
            strength = self.last_fm.get(hz)
            values = (self.megahertz(hz), entry["call"], entry.get("format", "—"), entry["city"],
                      f'{entry["miles"]:.1f}', f"+{strength:.1f} dB" if strength is not None else "—")
            records.append((values, Signal(hz, strength, "WFM", entry["call"])))
        self.fill(self.nearby, records)
        self.draw_radar()

    def show_hits(self, signals, changes=None):
        self.signals = signals
        self.hits_header.configure(text=f"Scan results  ·  {len(signals)} detected")
        change_map = {}
        for change in changes or ():
            if change.kind == "new":
                change_map[(change.hz, change.mode)] = "NEW"
            elif change.kind == "stronger":
                change_map[(change.hz, change.mode)] = f"+{change.delta_db:.1f} dB"
            elif change.kind == "weaker":
                change_map[(change.hz, change.mode)] = f"-{abs(change.delta_db):.1f} dB"
        self.fill(self.hits, [
            ((self.megahertz(signal.hz), f"+{signal.above_floor:.1f} dB", signal.mode,
              change_map.get((signal.hz, signal.mode), ""), signal.calls or "—"), signal)
            for signal in signals
        ])

    def show_saved(self):
        mode_ids = {info[0]: name for name, info in MODES.items()}
        entries = []
        for path in sorted(RESULTS.glob("*-bookmarks.json")):
            library = load_bookmark_file(path)
            for name, data in sorted(library["bookmarks"].items()):
                mode = mode_ids.get(data["mode"])
                if not mode:
                    continue
                signal = Signal(round(data["frequency"]), None, mode, name)
                list_name = path.name.removesuffix("-bookmarks.json")
                values = (self.megahertz(signal.hz), mode, name, list_name)
                entries.append({"path": path, "name": name, "values": values,
                                "search": " ".join((self.megahertz(signal.hz), mode, name, list_name)),
                                "signal": signal})
        visible = filter_saved_records(entries, self.saved_query.get())
        keys = self.fill(self.saved, [(entry["values"], entry["signal"]) for entry in visible])
        self.saved_entries = dict(zip(keys, visible))
        if self.saved_query.get().strip():
            self.status.set(f"Showing {len(visible)} of {len(entries)} saved channels.")

    def selected_saved(self):
        selection = self.saved.selection()
        entry = self.saved_entries.get(selection[0]) if selection else None
        if entry is None:
            self.status.set("Select a saved channel first.")
        return entry

    def persist_bookmark_file(self, path, library):
        atomic_text(path, json.dumps(library, indent=4, ensure_ascii=False))
        try:
            publish_bookmarks()
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            pass

    def rename_saved(self):
        entry = self.selected_saved()
        if entry is None:
            return
        new_name = simpledialog.askstring("Rename bookmark", "New bookmark name:",
                                         initialvalue=entry["name"], parent=self.window)
        if new_name is None:
            return
        library = load_bookmark_file(entry["path"])
        try:
            rename_bookmark(library, entry["name"], new_name)
            self.persist_bookmark_file(entry["path"], library)
        except (OSError, ValueError, KeyError) as error:
            self.status.set(str(error))
            return
        self.show_saved()
        self.status.set(f"Renamed bookmark to {new_name.strip()}.")

    def delete_saved(self):
        entry = self.selected_saved()
        if entry is None:
            return
        if not messagebox.askyesno("Delete bookmark", f"Delete '{entry['name']}'?",
                                   parent=self.window):
            return
        library = load_bookmark_file(entry["path"])
        try:
            delete_bookmark(library, entry["name"])
            self.persist_bookmark_file(entry["path"], library)
        except (OSError, ValueError, KeyError) as error:
            self.status.set(str(error))
            return
        self.show_saved()
        self.status.set(f"Deleted bookmark '{entry['name']}'.")

    def export_bookmarks(self):
        combined = {}
        for path in sorted(RESULTS.glob("*-bookmarks.json")):
            label = path.name.removesuffix("-bookmarks.json")
            for name, data in load_bookmark_file(path)["bookmarks"].items():
                unique = name
                suffix = 2
                while unique in combined and combined[unique] != data:
                    unique = f"{name} ({label} {suffix})"
                    suffix += 1
                combined[unique] = data
        if not combined:
            self.status.set("No bookmarks to export.")
            return
        path = filedialog.asksaveasfilename(
            parent=self.window, title="Export bookmarks", defaultextension=".json",
            initialfile="Radio Desk bookmarks.json", filetypes=[("SDR++ bookmarks", "*.json")])
        if not path:
            return
        try:
            atomic_text(Path(path), json.dumps({"bookmarks": combined}, indent=4, ensure_ascii=False))
        except OSError as error:
            self.status.set(f"Could not export bookmarks. {error}")
            return
        self.status.set(f"Exported {len(combined)} bookmarks to {Path(path).name}.")

    def open_recordings(self):
        directory = RESULTS / "Recordings"
        try:
            directory.mkdir(parents=True, exist_ok=True)
            os.startfile(directory)
        except OSError as error:
            self.status.set(f"Could not open recordings. {error}")

    @staticmethod
    def read_scan(path):
        with path.open(encoding="utf-8", newline="") as stream:
            return [Signal(int(row["frequency_hz"]), float(row["above_local_floor_db"]),
                           row["mode"], row["candidate_call_signs"])
                    for row in csv.DictReader(stream)]

    def restore_last_scan(self):
        try:
            latest = RESULTS / "latest.csv"
            if latest.exists():
                self.show_hits(self.read_scan(latest))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.status.set("A previous scan could not be loaded. Run a new scan.")
        try:
            fm = sorted(RESULTS.glob("FM *.csv"))
            if fm:
                self.last_fm = {row.hz: row.above_floor for row in self.read_scan(fm[-1])}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            path = RESULTS / "latest-spectrum.json"
            if path.exists():
                spectrum = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(spectrum, dict):
                    raise ValueError("Spectrum file is not an object.")
                self.apply_spectrum(spectrum)
                label = spectrum.get("label")
                if label == "Custom":
                    if all(isinstance(spectrum.get(key), (int, float)) for key in ("start", "stop")):
                        self.start.set(self.megahertz(spectrum["start"]))
                        self.stop.set(self.megahertz(spectrum["stop"]))
                    if spectrum.get("mode") in MODES:
                        self.mode.set(spectrum["mode"])
                    self.band.set("Custom range")
                    self.change_band()
                else:
                    name = band_for_label(label)
                    if name and BANDS[name].label != "Custom" and name != self.band.get():
                        self.band.set(name)
                        self.change_band()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.status.set("A previous spectrum could not be loaded.")

    def select_channel(self, event):
        table = event.widget
        selection = table.selection()
        signal = self.rows[table].get(selection[0]) if selection else None
        if signal:
            self.frequency.set(self.megahertz(signal.hz))
            self.listen_mode.set(signal.mode)

    def listen_to_row(self, event):
        table = event.widget
        row = table.identify_row(event.y)
        signal = self.rows[table].get(row)
        if signal:
            self.frequency.set(self.megahertz(signal.hz))
            self.listen_mode.set(signal.mode)
            self.start_listen()

    def change_volume(self, value):
        self.level = float(value)
        self.volume_text.set(f"{self.level:.0%}")
        self.schedule_audio_save()

    def effective_volume(self):
        return 0.0 if self.muted else self.level

    def toggle_mute(self):
        self.muted = not self.muted
        self.mute_text.set("Unmute" if self.muted else "Mute")
        self.update_audio_meter()

    @staticmethod
    def format_gain(value):
        if abs(value) < 0.05:
            return "0"
        formatted = f"{value:+.1f}".rstrip("0").rstrip(".")
        return formatted if formatted not in ("+0", "-0") else "0"

    def equalizer_setting(self):
        return tuple(self.eq_gains)

    def show_band(self, index, gain):
        self.eq_gains[index] = gain
        self.eq_sliders[index].set(gain)
        self.eq_labels[index].set(self.format_gain(gain))

    def apply_equalizer(self, _event=None):
        name = self.audio_filter.get()
        if name not in FILTER_GAINS:
            return
        for index, gain in enumerate(FILTER_GAINS[name]):
            self.show_band(index, float(gain))
        self.draw_eq_curve()
        self.schedule_audio_save()

    def on_eq_slider(self, index, value):
        gain = quantize_gain(value)
        self.show_band(index, gain)
        if self.audio_filter.get() != CUSTOM_FILTER:
            self.audio_filter.set(CUSTOM_FILTER)
            self.status.set("Custom equalizer — changes apply to live audio immediately.")
        self.draw_eq_curve()
        self.schedule_audio_save()

    def reset_equalizer(self):
        self.audio_filter.set("Flat")
        self.apply_equalizer()

    def draw_eq_curve(self, _event=None):
        canvas = getattr(self, "eq_curve", None)
        if canvas is None:
            return
        width, height = canvas.winfo_width(), canvas.winfo_height()
        canvas.delete("all")
        if width < 40 or height < 20:
            return
        p = PALETTE
        left, right, top, bottom = 8, width - 8, 7, height - 7
        for db in (GAIN_LIMIT, 0, -GAIN_LIMIT):
            y = top + (GAIN_LIMIT - db) / (2 * GAIN_LIMIT) * (bottom - top)
            canvas.create_line(left, y, right, y, fill=p["grid"], dash=() if db == 0 else (2, 3))
        for centre in BAND_CENTERS:
            x = left + (math.log2(centre / 50) / math.log2(9000 / 50)) * (right - left)
            canvas.create_line(x, bottom, x, bottom - 3, fill=p["line"])
        rate = 32000 if self.listen_mode.get() == "WFM" else 24000
        response = equalizer_response(self.eq_gains, EQ_CURVE_FREQUENCIES, rate)
        points = [
            (left + (right - left) * step / 96,
             top + (GAIN_LIMIT - value) / (2 * GAIN_LIMIT) * (bottom - top))
            for step, value in enumerate(response)
        ]
        canvas.create_line(*[coordinate for point in points for coordinate in point],
                           fill=p["accent"], width=1.6, smooth=True)
        canvas.create_text(right, top - 4, text="dB", anchor="e", fill=p["muted"], font=("Segoe UI", 7))

    def rf_display_controls(self, parent):
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x", pady=(0, 4))
        ttk.Label(row, text="Live RF refresh", style="CardMuted.TLabel").pack(side="left", padx=(0, 6))
        rate = ttk.Combobox(row, textvariable=self.rf_display, values=tuple(RF_DISPLAY_RATES),
                            state="readonly", width=8)
        rate.pack(side="left")
        rate.bind("<<ComboboxSelected>>", self.change_rf_display)
        ttk.Label(row, text="Applies to the RF spectrum and waterfall in Band scanner",
                  style="CardMuted.TLabel").pack(side="left", padx=8)

    def change_rf_display(self, _event=None):
        self.rf_display_fps = RF_DISPLAY_RATES[self.rf_display.get()]
        if self.rf_display_fps:
            self.rf_waterfall.pack(fill="x", pady=(5, 0), after=self.chart)
        else:
            self.rf_waterfall.pack_forget()
        self.draw_spectrum()
        self.schedule_audio_save()

    def rf_frames_per_second(self):
        return self.rf_display_fps

    def publish_rf(self, center, rate, offsets, powers):
        self.events.put(("rf_iq", center, rate, offsets, powers))

    def schedule_audio_save(self):
        if self.audio_save_job is not None:
            self.window.after_cancel(self.audio_save_job)
        self.audio_save_job = self.window.after(400, self.save_audio_preferences)

    def save_audio_preferences(self):
        self.audio_save_job = None
        self.profile.update(audio_volume=self.level, audio_output=self.output.get(),
                            audio_gain=self.rf_gain.get(), audio_squelch=self.squelch.get(),
                            audio_filter=self.audio_filter.get(), audio_eq=list(self.eq_gains),
                            rf_display=self.rf_display.get())
        try:
            radio_profile.write_json(radio_profile.PROFILES, self.profile)
        except OSError as error:
            self.status.set(f"Could not save audio preferences. {error}")

    def squelch_for(self, signal):
        setting = self.squelch.get()
        if setting == "Auto":
            return 24 if signal.hz >= 30_000_000 and signal.mode in ("AM", "NFM") else 0
        return 0 if setting == "Off" else int(setting)

    def step_frequency(self, direction):
        try:
            signal = self.tuned_signal()
        except ValueError as error:
            self.status.set(str(error))
            return
        default = {"WFM": 200, "NFM": 12.5, "AM": 10 if signal.hz < 2_000_000 else 25}
        step = default.get(signal.mode, 1) if self.step.get() == "Auto" else float(self.step.get())
        hz = signal.hz + direction * round(step * 1000)
        if 500_000 <= hz <= 1_766_000_000:
            self.frequency.set(self.megahertz(hz))
            self.apply_tuning()

    def apply_tuning(self, _event=None):
        if self.state.get() == "LIVE AUDIO":
            self.start_listen()

    def apply_audio_controls(self, _event=None):
        self.schedule_audio_save()
        if self.state.get() == "LIVE AUDIO" and self.active_signal:
            self.start_listen(signal=self.active_signal)

    def test_output(self):
        if self.muted or self.level == 0:
            self.status.set("Unmute and raise the Radio Desk volume to run the speaker test.")
            return
        self.test_button.state(["disabled"])
        self.status.set(f"Playing a test tone on {self.output.get()}.")
        threading.Thread(target=self.test_output_worker,
                         args=(self.devices[self.output.get()], self.level), daemon=True).start()

    def test_output_worker(self, device, level):
        try:
            receiver.test_speaker(device, level)
        except Exception as error:
            self.events.put(("speaker_test", f"Speaker test failed. {error}"))
        else:
            self.events.put(("speaker_test", "Test tone sent to the selected speaker."))

    def tuned_signal(self):
        try:
            hz = round(float(self.frequency.get()) * 1e6)
        except (ValueError, OverflowError):
            raise ValueError("Enter a frequency in MHz.") from None
        if not 500_000 <= hz <= 1_766_000_000:
            raise ValueError("Enter a frequency from 0.5 to 1766 MHz.")
        return Signal(hz, None, self.listen_mode.get())

    def save_current(self):
        try:
            selected = self.tuned_signal()
            path = save_bookmarks([selected], "Favorites")
        except (OSError, ValueError, OverflowError, KeyError) as error:
            self.status.set(str(error))
        else:
            self.show_saved()
            self.status.set(f"Saved {self.megahertz(selected.hz)} MHz to {path.name}.")

    def submit(self, label, work, *args):
        if self.capture is not None:
            self.pending = (label, work, args)
            self.capture.stop()
            self.status.set("Switching receiver activity…")
            self.sync_waterfall_button()
            self.sync_smart_button()
            return
        self.capture = receiver.Capture()
        self.state.set(label)
        if label in ("WATERFALL", "SMART SCAN", "LIVE AUDIO", "VOICE SCAN"):
            self.rf_no_iq = False
            self.reset_rf_view()
            self.draw_spectrum()
        self.audio_reading = None
        self.active_signal = None
        self.active_squelch = 0
        self.audio_started_at = time.monotonic()
        if label == "LIVE AUDIO":
            self.active_signal, _, self.active_squelch = args[:3]
            self.audio_channel.set(f"{self.megahertz(self.active_signal.hz)} MHz  ·  {self.active_signal.mode}")
            selected = self.squelch.get()
            actual = str(self.active_squelch) if self.active_squelch else "off"
            self.squelch_detail.set(f"Squelch: {actual}" + (" (Auto)" if selected == "Auto" else ""))
            self.audio_waterfall_at = 0.0
            self.audio_view.clear()
        elif label == "VOICE SCAN":
            self.audio_channel.set("Voice scan")
            self.squelch_detail.set("Voice scan uses the bank's RF threshold.")
        elif label == "SMART SCAN":
            self.audio_channel.set("Smart hunt")
            self.squelch_detail.set("Smart hunt automatically seeks active traffic.")
        else:
            self.audio_channel.set("Receiver ready")
        self.update_audio_meter()
        self.draw_audio()
        self.sync_waterfall_button()
        self.sync_smart_button()
        threading.Thread(target=self.worker, args=(self.capture, work, args), daemon=True).start()

    def worker(self, capture, work, args):
        error = ""
        try:
            work(capture, *args)
        except Exception as exc:  # always post done so the UI can never wedge
            if not capture.cancelled.is_set():
                error = str(exc) or type(exc).__name__
        finally:
            self.events.put(("done", error))

    def scan_band(self):
        band = BANDS[self.band.get()]
        if band.label == "Custom":
            start = round(float(self.start.get()) * 1e6)
            stop = round(float(self.stop.get()) * 1e6)
            if not 500_000 <= start < stop <= 1_766_000_000 or stop - start < 10_000:
                raise ValueError("Use 0.5–1766 MHz and a span of at least 0.010 MHz.")
            band = Band("Custom", start, stop, self.mode.get(), band.bin_size, band.threshold)
        threshold = float(self.threshold.get())
        if not 0 < threshold <= 60:
            raise ValueError("Use a threshold above 0 dB and at most 60 dB.")
        stations = nearby_stations(self.catalog, self.radius_value()) if band.label == "FM" else []
        return band, threshold, stations

    def start_scan(self):
        try:
            band, threshold, stations = self.scan_band()
        except (ValueError, OverflowError) as error:
            self.status.set(f"Check the scan settings. {error}")
            return
        self.status.set(f"Scanning {self.megahertz(band.start)}–{self.megahertz(band.stop)} MHz…")
        self.submit("SCANNING", self.scan, band, threshold, stations, self.quick_channels(band.label))

    def waterfall_active(self):
        if self.pending is not None:
            return self.pending[0] == "WATERFALL"
        return self.state.get() == "WATERFALL"

    def sync_waterfall_button(self):
        self.waterfall_button_text.set("Stop live RF" if self.waterfall_active() else "Live RF spectrum and waterfall")

    def toggle_waterfall(self):
        if self.waterfall_active():
            self.stop_receiver()
        else:
            self.start_waterfall()

    def smart_active(self):
        if self.pending is not None:
            return self.pending[0] == "SMART SCAN"
        return self.state.get() == "SMART SCAN"

    def sync_smart_button(self):
        self.smart_button_text.set("Stop hunt" if self.smart_active() else "Find activity")

    def toggle_smart(self):
        if self.smart_active():
            self.stop_receiver()
        else:
            self.start_smart_scan()

    def start_smart_scan(self):
        try:
            band, threshold, stations = self.scan_band()
            output = self.devices[self.output.get()]
            gain = None if self.rf_gain.get() == "Auto" else float(self.rf_gain.get())
        except (ValueError, OverflowError, KeyError) as error:
            self.status.set(f"Check the scan settings. {error}")
            return
        self.rf_view.clear()
        self.status.set(f"Smart hunt on {self.megahertz(band.start)}–{self.megahertz(band.stop)} MHz · "
                        "sweeping, ranking new activity and tuning in automatically")
        self.submit("SMART SCAN", self.smart_hunt, band, threshold, stations, output, gain,
                    self.quick_channels(band.label))

    def smart_hunt(self, capture, band, threshold, stations, output, gain, labels):
        previous = {}
        tried = {}
        sweeps = 0
        failures = 0
        executable = RTL_POWER.with_name("rtl_fm.exe")
        while not capture.cancelled.is_set():
            try:
                frequencies, powers = rtl_spectrum(band, capture.cancelled, interval=1)
            except Exception as error:
                if capture.cancelled.is_set():
                    break
                failures += 1
                if failures >= 3:
                    raise
                self.events.put(("status", f"Smart hunt · sweep failed ({failures}/3): {error}"))
                capture.cancelled.wait(0.5)
                continue
            failures = 0
            if capture.cancelled.is_set():
                break
            sweeps += 1
            signals = find_signals(frequencies, powers, threshold, band, stations, labels)
            spacing = max(1, len(frequencies) // 1000)
            skyline = [[frequencies[index], round(max(powers[index:index + spacing]), 2)]
                       for index in range(0, len(frequencies), spacing)]
            self.events.put(("smart_sweep", band, threshold, skyline, signals, sweeps))
            now = time.monotonic()
            candidates = []
            for signal in signals:
                key = round(signal.hz / 12_500)
                prior = previous.get(key)
                changed = prior is None or abs((signal.above_floor or 0) - prior) >= 4
                previous[key] = signal.above_floor or 0
                if now - tried.get(key, -999) < 25:
                    continue
                candidates.append((0 if changed else 1, -signal.above_floor, key, signal, changed))
            if not candidates:
                capture.cancelled.wait(0.5)
                continue
            candidates.sort(key=lambda item: (item[0], item[1]))
            _, _, key, candidate, changed = candidates[0]
            tried[key] = time.monotonic()
            self.events.put(("smart_listen", candidate, changed, sweeps))
            readings = []

            def notify(reading):
                readings.append(reading)
                self.events.put(("level", reading))

            receiver.listen(executable, candidate.hz, band.mode, output, capture,
                            self.effective_volume, notify, squelch=0, quiet_timeout=1.5,
                            gain=gain, equalizer=lambda: self.equalizer_setting(),
                            max_duration=12 if changed else 7,
                            rf_notify=self.publish_rf, rf_fps=self.rf_frames_per_second)
            if capture.cancelled.is_set():
                break
            heard = any(reading.peak_db > FLOOR_DB + 12 for reading in readings)
            self.events.put(("smart_result", candidate, changed, heard, sweeps))

    def start_waterfall(self):
        try:
            band, threshold, stations = self.scan_band()
        except (ValueError, OverflowError) as error:
            self.status.set(f"Check the scan settings. {error}")
            return
        self.rf_view.clear()
        self.status.set(f"Live RF on {self.megahertz(band.start)}–{self.megahertz(band.stop)} MHz · "
                        "streaming live sweeps")
        self.submit("WATERFALL", self.water_stream, band, threshold, stations,
                    self.quick_channels(band.label))

    def water_stream(self, capture, band, threshold, stations, labels):
        def publish(frequencies, powers, sweeps):
            signals = find_signals(frequencies, powers, threshold, band, stations, labels)
            self.events.put(("waterfall", band, threshold, frequencies, powers, sweeps, signals))
        stream_waterfall(band, capture, publish)

    def rf_waterfall_row(self, powers):
        known = [value for value in powers if math.isfinite(value)]
        if not known:
            return [0.0]
        floor = statistics.median(known)
        return [max(0.0, min(1.0, (value - floor + RF_FLOOR_OFFSET) / RF_WATERFALL_SPAN))
                for value in powers]

    def reset_rf_view(self):
        self.rf_scale = self.spectrum = self.rf_iq_at = None
        self.rf_sweep = 0
        self.signals = []
        self.rf_view.clear()

    def apply_spectrum(self, spectrum, sweep=0):
        if not isinstance(spectrum, dict):
            return
        start, stop = spectrum.get("start"), spectrum.get("stop")
        points = spectrum.get("points")
        if not isinstance(start, (int, float)) or not isinstance(stop, (int, float)) or stop <= start:
            self.draw_spectrum()
            return
        if isinstance(points, list):
            clean = []
            for pair in points:
                if (isinstance(pair, (list, tuple)) and len(pair) >= 2
                        and isinstance(pair[0], (int, float)) and isinstance(pair[1], (int, float))
                        and math.isfinite(pair[1])):
                    clean.append([pair[0], pair[1]])
            spectrum = {**spectrum, "points": clean}
            previous = self.spectrum
            if sweep and previous and (start, stop) != (previous["start"], previous["stop"]):
                self.rf_scale = None
                self.rf_view.clear()
            self.spectrum = spectrum
            if clean:
                powers = [value for _, value in clean]
                self.rf_sweep = sweep
                if sweep:
                    if self.rf_scale is None:
                        floor = statistics.median(powers)
                        self.rf_scale = (floor - 15, max(floor + 55, max(powers) + 6))
                    floor = self.rf_scale[0]
                    self.rf_view.add_row([(power - floor) / (self.rf_scale[1] - floor) for power in powers])
                else:
                    self.rf_scale = None
                    self.rf_view.set_row(self.rf_waterfall_row(powers))
        if self.chart.winfo_viewable():
            self.draw_spectrum()

    def scan(self, capture, band, threshold, stations, labels):
        previous = []
        try:
            earlier = sorted(RESULTS.glob(f"{band.label} *.csv"), key=lambda item: item.stat().st_mtime)
            if earlier:
                previous = self.read_scan(earlier[-1])
        except (OSError, ValueError, KeyError, TypeError):
            previous = []
        frequencies, powers = rtl_spectrum(band, capture.cancelled)
        signals = find_signals(frequencies, powers, threshold, band, stations, labels)
        if capture.cancelled.is_set():
            return
        changes = diff_scans(previous, signals) if previous else []
        path = save_scan(signals, band)
        spacing = max(1, len(frequencies) // 1000)
        skyline = []
        for index in range(0, len(frequencies), spacing):
            values = powers[index:index + spacing]
            skyline.append([frequencies[index], round(max(values), 2)])
        spectrum = {"start": band.start, "stop": band.stop, "points": skyline,
                    "label": band.label, "mode": band.mode}
        atomic_text(RESULTS / "latest-spectrum.json", json.dumps(spectrum))
        try:
            synced = publish_bookmarks() if signals else False
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            synced = False
        self.events.put(("scan", signals, spectrum, path, synced, changes))

    def start_listen(self, show_monitor=False, *, signal=None):
        try:
            signal = signal or self.tuned_signal()
            output = self.devices[self.output.get()]
            squelch = self.squelch_for(signal)
            gain = None if self.rf_gain.get() == "Auto" else float(self.rf_gain.get())
        except (ValueError, OverflowError, KeyError) as error:
            self.record_requested = False
            self.record_button_text.set("Record")
            self.status.set(str(error))
            return
        if show_monitor:
            self.tabs.select(self.audio_tab)
        self.status.set(f"Listening on {self.megahertz(signal.hz)} MHz {signal.mode} · {self.output.get()}")
        self.submit("LIVE AUDIO", self.play_audio, signal, output, squelch, gain,
                    bool(self.record_requested))

    def play_audio(self, capture, signal, output, squelch, gain, record=False):
        recorder = None
        if record:
            try:
                rate = 32_000 if signal.mode == "WFM" else 24_000
                path = recording_path(signal, RESULTS / "Recordings")
                recorder = receiver.AudioRecorder(path, rate)
                self.events.put(("recording_started", str(path)))
            except OSError as error:
                self.events.put(("recording_saved", "", 0.0, str(error)))
                recorder = None
        try:
            receiver.listen(RTL_POWER.with_name("rtl_fm.exe"), signal.hz, signal.mode,
                            output, capture, self.effective_volume,
                            lambda reading: self.events.put(("level", reading)),
                            squelch=squelch, gain=gain, equalizer=lambda: self.equalizer_setting(),
                            recorder=recorder, rf_notify=self.publish_rf,
                            rf_fps=self.rf_frames_per_second)
        finally:
            if recorder is not None:
                recorder.close()
                duration = recorder.duration
                if duration <= 0 and not recorder.error:
                    try:
                        recorder.path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    self.events.put(("recording_saved", "", 0.0, "No audio was recorded."))
                else:
                    self.events.put(("recording_saved", str(recorder.path), duration, recorder.error))

    def toggle_recording(self):
        if self.record_requested or self.recording_path is not None:
            self.record_requested = False
            self.record_button_text.set("Record")
            if self.pending is not None:
                label, work, args = self.pending
                if label == "LIVE AUDIO" and len(args) >= 5:
                    updated = list(args)
                    updated[4] = False
                    self.pending = (label, work, tuple(updated))
                self.status.set("Recording stopped." if self.recording_path else "Recording cancelled.")
                return
            if self.state.get() == "LIVE AUDIO" and self.active_signal is not None:
                self.start_listen(signal=self.active_signal)
            else:
                self.status.set("Recording stopped." if self.recording_path else "Recording cancelled.")
            return
        self.record_requested = True
        self.record_button_text.set("Stop rec")
        if self.state.get() == "LIVE AUDIO" and self.active_signal is not None:
            self.start_listen(signal=self.active_signal)
        else:
            self.start_listen()

    def start_aircraft(self):
        self.aircraft = []
        self.aircraft_table_at = 0.0
        for item in self.flight_table.get_children():
            self.flight_table.delete(item)
        self.plane_count.set("Listening for aircraft frames…")
        self.status.set("Receiving 1090 MHz aircraft broadcasts from your antenna.")
        self.submit("AIRCRAFT RX", self.track_aircraft, float(self.air_gain.get()))

    def track_aircraft(self, capture, gain):
        receiver.receive_aircraft(RTL_POWER.with_name("rtl_adsb.exe"), capture,
                                  lambda rows: self.events.put(("aircraft", rows)),
                                  tuple(self.catalog["center"]), gain)

    def show_watch_bank(self, _event=None):
        channels = public_safety.banks(self.local).get(self.watch_bank.get(), ())
        self.fill(self.voice_list, [
            ((self.megahertz(channel.hz), channel.name, "●" if channel == self.priority else ""),
             Signal(channel.hz, None, channel.mode, channel.name)) for channel in channels
        ])
        self.voice_rows = dict(zip(self.voice_list.get_children(), channels))
        self.fill(self.digital_list, [
            ((self.megahertz(hz), name, mode, note), None)
            for hz, name, _area, mode, note in self.local["digital"]
        ])

    def selected_voice_channel(self):
        selected = self.voice_list.selection()
        return self.voice_rows.get(selected[0]) if selected else None

    def set_priority(self):
        channel = self.selected_voice_channel()
        if channel is None:
            self.status.set("Select a channel in the analog bank.")
            return
        self.priority = None if channel == self.priority else channel
        self.profile["priority"] = vars(self.priority) if self.priority else None
        radio_profile.write_json(radio_profile.PROFILES, self.profile)
        self.show_watch_bank()
        self.status.set(f"Priority: {self.priority.name}" if self.priority else "Priority cleared.")
        if self.state.get() == "VOICE SCAN":
            self.start_watch()

    def hold_channel(self):
        channel = self.selected_voice_channel()
        if channel is None:
            self.status.set("Select an analog channel to hold.")
            return
        self.frequency.set(self.megahertz(channel.hz))
        self.listen_mode.set(channel.mode)
        self.watch_now.set(f"Holding {channel.name} · {self.megahertz(channel.hz)} MHz")
        self.start_listen()

    def add_watch_channel(self):
        try:
            signal = self.tuned_signal()
            if signal.mode not in ("AM", "NFM"):
                raise ValueError("Choose AM or NFM for a voice scan bank.")
        except (ValueError, OverflowError) as error:
            self.status.set(str(error))
            return
        name = simpledialog.askstring("Add analog channel", "Channel name", parent=self.window)
        if name and name.strip():
            public_safety.save_channel(self.local, "My channels",
                                       receiver.VoiceChannel(signal.hz, name.strip(), signal.mode))
            self.watch_bank.set("My channels")
            self.show_watch_bank()

    def add_digital_channel(self):
        raw = simpledialog.askstring("Add digital channel",
                                     "Enter frequency in MHz, mode (DMR/P25/NXDN), and name, separated by commas.",
                                     parent=self.window)
        if not raw:
            return
        try:
            frequency, mode, name = (item.strip() for item in raw.split(",", 2))
            hz = round(float(frequency) * 1e6)
            mode = mode.upper()
            if not 24_000_000 <= hz <= 1_766_000_000 or mode not in ("DMR", "P25", "NXDN") or not name:
                raise ValueError()
        except (ValueError, OverflowError):
            self.status.set("Use a frequency from 24 to 1766 MHz and mode DMR, P25, or NXDN.")
            return
        original = self.local["digital"]
        self.local["digital"] = [row for row in original if (row[0], row[3]) != (hz, mode)]
        self.local["digital"].append((hz, name, "My channels", mode, ""))
        radio_profile.write_json(public_safety.LOCAL_CHANNELS, self.local)
        self.show_watch_bank()

    def start_watch(self):
        try:
            threshold = float(self.watch_squelch.get())
            if not 0 < threshold <= 35:
                raise ValueError()
        except ValueError:
            self.status.set("Enter a squelch threshold above 0 dB and at most 35 dB.")
            return
        channels = public_safety.banks(self.local).get(self.watch_bank.get(), ())
        if not channels:
            self.status.set("Add a frequency to My channels or choose a populated scan bank.")
            return
        self.watch_now.set(f"Scanning {len(channels)} analog channels")
        self.status.set("Checking each frequency for a signal above its local noise floor.")
        self.submit("VOICE SCAN", self.watch, channels, self.priority, threshold, self.devices[self.output.get()])

    def watch(self, capture, channels, priority, threshold, output):
        receiver.watch_voice(
            RTL_POWER.with_name("rtl_fm.exe"), channels, priority, threshold, output,
            capture, self.effective_volume, lambda reading: self.events.put(("level", reading)),
            lambda channel, strength: self.events.put(("watch", channel, strength)),
            equalizer=lambda: self.equalizer_setting(),
            rf_notify=self.publish_rf, rf_fps=self.rf_frames_per_second,
        )

    def show_activity(self):
        path = RESULTS / "Voice activity.csv"
        if not path.is_file():
            return
        try:
            with path.open(encoding="utf-8", errors="replace", newline="") as f:
                rows = [row for row in csv.reader(f)][1:]
        except (OSError, csv.Error):
            return
        self.activity_rows = deque((row for row in rows if len(row) >= 4), maxlen=120)
        self.display_activity()

    def display_activity(self):
        records = []
        for row in reversed(self.activity_rows):
            display = format_activity_row(row)
            if display:
                records.append((display, None))
        self.fill(self.watch_log, records)

    def log_activity(self, channel, strength):
        self.watch_now.set(f"Active · {channel.name} · {self.megahertz(channel.hz)} MHz")
        self.audio_channel.set(f"{self.megahertz(channel.hz)} MHz  ·  {channel.mode}")
        RESULTS.mkdir(parents=True, exist_ok=True)
        path = RESULTS / "Voice activity.csv"
        row = (datetime.now().astimezone().isoformat(timespec="seconds"),
               self.megahertz(channel.hz), channel.name, f"+{strength:.1f}")
        self.activity_rows.append(row)
        try:
            needs_header = not path.exists() or path.stat().st_size == 0
            with path.open("a", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                if needs_header:
                    writer.writerow(("local_time", "frequency_mhz", "channel", "above_floor_db"))
                writer.writerow(row)
        except OSError as error:
            self.status.set(f"Could not write the activity log. {error}")
        self.display_activity()

    def open_decoder(self):
        launchers = list(public_safety.TRUNK_ROOT.glob("v*/sdr-trunk-windows-x86_64-*/bin/sdr-trunk.bat"))
        if not launchers:
            self.status.set("Install SDRTrunk with: python setup_tools.py voice")
            return
        self.submit("DIGITAL DECODER", self.handoff, tuple(self.local["digital"]))

    def handoff(self, _capture, digital):
        public_safety.launch_decoder(digital)
        self.events.put(("status", "SDRTrunk launched. In Playlist Editor, start a clear digital channel."))

    def start_sensors(self):
        try:
            frequency = float(self.sensor_frequency.get())
        except ValueError:
            self.status.set("Choose a sensor frequency from the list.")
            return
        self.sensor_events.clear()
        self.fill(self.sensor_list, [])
        self.status.set(f"Listening for environmental sensors on {frequency:g} MHz.")
        self.submit("SENSOR RX", self.sensors, frequency)

    def sensors(self, capture, frequency):
        root = radio_profile.DATA_HOME / "rtl_433"
        executables = sorted(root.glob("native*/**/rtl_433.exe"))
        if not executables:
            raise RuntimeError("Install rtl_433 with: python setup_tools.py sensors")
        receiver.receive_sensors(executables[-1], frequency, capture,
                                 lambda data: self.events.put(("sensor", data)))

    def show_sensor(self, data):
        key = (data.get("model", "Sensor"), str(data.get("id", data.get("channel", "—"))))
        values = [f"{data[name]:g}{unit}" for name, unit in (
            ("temperature_C", " °C"), ("temperature_F", " °F"), ("humidity", "% RH"),
            ("pressure_hPa", " hPa"), ("wind_avg_km_h", " km/h wind"), ("rain_mm", " mm rain"),
            ("moisture", "% moisture"),
        ) if isinstance(data.get(name), (float, int))]
        if not values:
            return
        self.sensor_events[key] = (str(data.get("time", "")), *key, " · ".join(values))
        self.fill(self.sensor_list, [(row, None) for row in reversed(self.sensor_events.values())])

    def stop_receiver(self):
        self.pending = None
        self.record_requested = False
        self.record_button_text.set("Record")
        if self.capture is not None:
            self.capture.stop()
            self.status.set("Stopping receiver…")
            self.sync_waterfall_button()
            self.sync_smart_button()

    @staticmethod
    def meter_percent(db):
        return max(0, min(100, (db + 60) / 60 * 100))

    def update_audio_meter(self):
        reading = self.audio_reading
        if reading is None:
            active = self.state.get()
            labels = {
                "VOICE SCAN": ("SCANNING", "Checking the voice bank"),
                "WATERFALL": ("WATERFALL", "Streaming live RF sweeps"),
                "SCANNING": ("SCANNING", "Sweeping the band"),
                "AIRCRAFT RX": ("ADS-B", "Listening at 1090 MHz"),
                "SENSOR RX": ("SENSORS", "Listening for telemetry"),
                "SMART SCAN": ("HUNTING", "Seeking active signals"),
                "DIGITAL DECODER": ("HANDOFF", "Launching SDRTrunk"),
            }
            if active == "LIVE AUDIO" and self.active_squelch and time.monotonic() - self.audio_started_at > 1.2:
                badge, summary = "SQUELCH CLOSED", "Waiting for a stronger signal"
            elif active == "LIVE AUDIO":
                badge, summary = "WAITING", "Waiting for audio"
            elif active in labels:
                badge, summary = labels[active]
            else:
                badge, summary = "IDLE", "Audio stopped"
            self.input_level.set(0)
            self.output_level.set(0)
            self.meter.set(0)
            self.input_level_text.set("— dBFS RMS")
            self.output_level_text.set("— dBFS peak")
        else:
            output = FLOOR_DB if self.muted or self.level == 0 else reading.output_db
            self.input_level.set(self.meter_percent(reading.rms_db))
            self.output_level.set(self.meter_percent(output))
            self.meter.set(self.meter_percent(output))
            self.input_level_text.set(f"{reading.rms_db:.0f} dBFS RMS")
            self.output_level_text.set(f"{output:.0f} dBFS peak")
            if reading.peak_db <= FLOOR_DB and self.active_squelch > 0:
                badge, summary = "SQUELCH CLOSED", "Waiting for a stronger signal"
            elif reading.peak_db < -75:
                badge, summary = "QUIET", "Audio stream open"
            elif self.muted or self.level == 0:
                badge, summary = "MUTED", "Input signal present"
            else:
                badge = "AUDIO ACTIVE"
                summary = f"Output {output:.0f} dBFS"
                if reading.peak_db > -0.15:
                    summary += " · input clipping"
        if self.recording_path:
            elapsed = max(0.0, time.monotonic() - self.recording_at)
            summary = f"REC {int(elapsed) // 60:02d}:{int(elapsed) % 60:02d} · {summary}"
        self.audio_state.set(badge)
        self.audio_summary.set(summary)

    def push_audio_waterfall(self, reading):
        if self.tabs.select() != str(self.audio_tab) or not reading.columns:
            return
        self.audio_view.add_row([(value - FLOOR_DB) / AUDIO_WATERFALL_SPAN for value in reading.columns])

    def draw_audio(self, _event=None):
        graph = self.audio_graph
        graph.delete("all")
        p = PALETTE
        w, h = graph.winfo_width(), graph.winfo_height()
        if w < 160 or h < 80:
            return
        left, right, top, bottom = 44, w - 18, 19, h - 30
        for db in (0, -12, -24, -36, -48, -60, -72):
            y = top + (-db / 72) * (bottom - top)
            graph.create_line(left, y, right, y, fill=p["grid"] if db else p["line"])
            graph.create_text(left - 7, y, text=str(db), anchor="e", fill=p["muted"],
                              font=("Segoe UI", 9))
        band_width = (right - left) / len(BAND_CENTERS)
        reading = self.audio_reading
        for index, frequency in enumerate(BAND_CENTERS):
            center = left + band_width * (index + 0.5)
            label = band_label(frequency)
            graph.create_text(center, bottom + 14, text=label, fill=p["muted"],
                              font=("Segoe UI", 8))
            width = band_width * 0.31
            graph.create_rectangle(center - width, top, center + width, bottom,
                                   fill="#132539", outline="")
            if reading:
                value = max(-72, min(0, reading.bands[index]))
                y = top + (-value / 72) * (bottom - top)
                graph.create_rectangle(center - width, y, center + width, bottom,
                                       fill=p["accent"], outline="")
                if value > -60:
                    graph.create_line(center - width, y, center + width, y,
                                      fill="#d9fff4", width=1)
        graph.create_text(right, bottom + 14, text="Hz", anchor="e", fill=p["muted"],
                          font=("Segoe UI", 8))

    def poll(self):
        redraw_audio = False
        handled = 0
        try:
            while handled < 200:
                try:
                    message = self.events.get_nowait()
                except queue.Empty:
                    break
                handled += 1
                try:
                    if self.handle_event(message):
                        redraw_audio = True
                except Exception as error:  # one bad event must not freeze the UI
                    self.status.set(f"UI error: {error}")
            if self.audio_reading is not None and time.monotonic() - self.audio_read_at > 0.8:
                self.audio_reading = None
                redraw_audio = True
            if redraw_audio:
                self.update_audio_meter()
                self.draw_audio()
            elif (self.state.get() == "LIVE AUDIO" and self.audio_state.get() == "WAITING"
                  and self.active_squelch and time.monotonic() - self.audio_started_at > 1.2):
                self.update_audio_meter()
            elif self.recording_path:
                self.update_audio_meter()
            if self.tabs.select() == str(self.flight_tab):
                self.refresh_aircraft()
        except Exception as error:
            try:
                self.status.set(f"UI error: {error}")
            except tk.TclError:
                pass
        finally:
            if not self.closing:
                try:
                    self.window.after(100, self.poll)
                except tk.TclError:
                    pass

    def handle_event(self, message):
        redraw_audio = False
        kind = message[0]
        if kind == "done":
            ended = self.state.get()
            capture = self.capture
            stopped = capture.cancelled.is_set() if capture is not None else False
            self.capture = None
            self.state.set("READY")
            if ended in ("WATERFALL", "SMART SCAN", "LIVE AUDIO", "VOICE SCAN"):
                self.draw_spectrum()
            self.active_signal = None
            self.active_squelch = 0
            self.audio_reading = None
            self.audio_channel.set("Receiver ready")
            self.record_requested = False
            self.record_button_text.set("Record")
            self.recording_path = None
            if ended == "VOICE SCAN":
                self.watch_now.set("Ready to scan")
            if ended == "AIRCRAFT RX":
                self.plane_count.set("Waiting for receiver")
            self.sync_waterfall_button()
            self.sync_smart_button()
            redraw_audio = True
            recent = self.last_recording
            if message[1]:
                self.status.set(message[1])
            elif stopped:
                if recent and recent[0] and not recent[2] and time.monotonic() - recent[3] < 5:
                    self.status.set(f"Recording saved · {recent[0].name} · {recent[1]:.1f} s")
                elif ended == "WATERFALL":
                    self.status.set("Live waterfall stopped.")
                elif ended == "SMART SCAN":
                    self.status.set("Smart hunt stopped.")
                else:
                    self.status.set("Receiver stopped.")
            if self.closing:
                if self.close_job is not None:
                    try:
                        self.window.after_cancel(self.close_job)
                    except tk.TclError:
                        pass
                    self.close_job = None
                self.window.destroy()
                return redraw_audio
            if self.pending is not None:
                label, work, args = self.pending
                self.pending = None
                self.status.set({"LIVE AUDIO": "Starting audio on the selected output…",
                                 "SCANNING": "Scanning the selected band…",
                                 "WATERFALL": "Switching to live waterfall…",
                                 "SMART SCAN": "Starting smart hunt…",
                                 "AIRCRAFT RX": "Listening for aircraft frames…"}.get(label, "Switching receiver…"))
                self.submit(label, work, *args)
        elif kind == "level":
            self.audio_reading = message[1]
            now = time.monotonic()
            self.audio_read_at = now
            if now - self.audio_waterfall_at >= 0.20:
                self.audio_waterfall_at = now
                self.push_audio_waterfall(self.audio_reading)
            redraw_audio = True
        elif kind == "rf_iq":
            _, center, rate, offsets, powers = message
            if not rate:
                self.rf_no_iq = True
                self.draw_spectrum()
            elif self.rf_display_fps:
                self.rf_iq_at = time.monotonic()
                self.signals = []
                self.apply_spectrum({"start": center - rate / 2, "stop": center + rate / 2,
                                     "label": f"Tuned RF · {rate // 1000} kS/s",
                                     "points": [[center + offset, power] for offset, power in zip(offsets, powers)]},
                                    sweep=self.rf_sweep + 1)
        elif kind == "waterfall":
            _, band, threshold, frequencies, powers, sweeps, signals = message
            if sweeps % 2 == 1:
                self.show_hits(signals)
            else:
                self.signals = signals
            if self.rf_display_fps:
                self.rf_iq_at = None
                self.apply_spectrum({
                    "start": band.start, "stop": band.stop, "label": band.label, "mode": band.mode,
                    "points": [[round(hz), round(power, 2)] for hz, power in zip(frequencies, powers)],
                }, sweep=sweeps)
            self.status.set(f"Live RF · sweep {sweeps} · {len(signals)} signals above "
                            f"+{threshold:g} dB")
        elif kind == "smart_sweep":
            _, band, threshold, skyline, signals, sweeps = message
            self.show_hits(signals)
            if self.rf_display_fps:
                self.rf_iq_at = None
                self.apply_spectrum({"start": band.start, "stop": band.stop, "label": band.label,
                                     "mode": band.mode, "points": skyline}, sweep=sweeps)
            self.status.set(f"Smart hunt · sweep {sweeps} · {len(signals)} signals above "
                            f"+{threshold:g} dB · ranking activity")
        elif kind == "smart_listen":
            _, candidate, changed, _sweeps = message
            self.active_signal = candidate
            self.audio_channel.set(f"Smart hunt · {self.megahertz(candidate.hz)} MHz · {candidate.mode}")
            self.status.set(f"Smart hunt · tuning {self.megahertz(candidate.hz)} MHz "
                            f"(+{candidate.above_floor:.1f} dB{' · new activity' if changed else ''})…")
            self.audio_waterfall_at = 0.0
            self.audio_view.clear()
            redraw_audio = True
        elif kind == "smart_result":
            _, candidate, _changed, heard, _sweeps = message
            self.active_signal = None
            self.audio_channel.set("Smart hunt")
            if heard:
                self.status.set(f"Smart hunt · heard activity on {self.megahertz(candidate.hz)} MHz "
                                "— continuing search")
            else:
                self.status.set(f"Smart hunt · {self.megahertz(candidate.hz)} MHz was quiet "
                                "— continuing search")
            redraw_audio = True
        elif kind == "recording_started":
            self.recording_path = message[1]
            self.recording_at = time.monotonic()
            self.record_requested = True
            self.record_button_text.set("Stop rec")
            self.status.set(f"Recording · {Path(self.recording_path).name}")
            redraw_audio = True
        elif kind == "recording_saved":
            _, path, duration, error = message
            self.recording_path = None
            path_obj = Path(path) if path else None
            self.last_recording = (path_obj, duration, error, time.monotonic())
            if error:
                self.status.set(f"Recording failed. {error}")
            elif path_obj:
                self.status.set(f"Recording saved · {path_obj.name} · {duration:.1f} s")
            if not self.record_requested:
                self.record_button_text.set("Record")
            redraw_audio = True
        elif kind == "speaker_test":
            self.test_button.state(["!disabled"])
            self.status.set(message[1])
        elif kind == "aircraft":
            self.aircraft = message[1]
        elif kind == "watch":
            self.log_activity(message[1], message[2])
        elif kind == "sensor":
            self.show_sensor(message[1])
        elif kind == "status":
            self.status.set(message[1])
        elif kind == "scan":
            _, signals, self.spectrum, path, synced, changes = message
            self.show_hits(signals, changes)
            self.apply_spectrum(self.spectrum)
            if self.spectrum["label"] == "FM":
                self.last_fm = {row.hz: row.above_floor for row in signals}
                self.show_nearby()
            self.show_saved()
            remark = ("SDR++ bookmarks synced." if synced else
                      "CSV and SDR++ bookmarks saved." if signals else
                      "Try a lower threshold or check antenna coverage.")
            new = sum(change.kind == "new" for change in changes)
            gone = sum(change.kind == "gone" for change in changes)
            moved = sum(change.kind in ("stronger", "weaker") for change in changes)
            summary = (f" · {new} new · {gone} gone · {moved} changed" if changes else "")
            self.status.set(f"{len(signals)} signals{summary} · {path.name} · {remark}")
        return redraw_audio

    def draw_spectrum(self, _event=None):
        graph = self.chart
        graph.delete("all")
        p = PALETTE
        w, h = graph.winfo_width(), graph.winfo_height()
        if w < 50 or h < 50:
            return
        graph.create_text(13, 9, anchor="nw", text="RF Spectrum", fill=p["text"], font=("Segoe UI", 10, "bold"))
        state = self.state.get()
        listening = state in ("LIVE AUDIO", "VOICE SCAN")
        active = self.rf_display_fps and state in ("WATERFALL", "SMART SCAN", "LIVE AUDIO", "VOICE SCAN")
        message = None
        if not self.rf_display_fps:
            badge, message = "OFF", "Choose a refresh rate to turn live RF back on."
        elif self.rf_no_iq and listening:
            badge, message = "AUDIO ONLY", "Install NumPy and SciPy to see RF while listening."
        elif active:
            if self.rf_iq_at is not None:
                badge = "LIVE · Tuned RF" if time.monotonic() - self.rf_iq_at < 1.5 else "LAST LIVE FRAME"
            else:
                badge = f"LIVE · Sweep {self.rf_sweep}" if self.rf_sweep else "WAITING FOR RF…"
        else:
            badge = "LAST LIVE SWEEP" if self.rf_sweep else "SNAPSHOT" if self.spectrum else "IDLE"
        graph.create_text(125, 11, anchor="nw", text=badge, tags="rf_state",
                          fill=p["accent"] if active and not message else p["muted"], font=("Segoe UI", 9, "bold"))
        if message or not self.spectrum or not self.spectrum.get("points"):
            if message is None:
                message = "Waiting for receiver data…" if active else "Listen or click the waveform icon to start live RF."
            graph.create_text(w / 2, h / 2, text=message,
                              fill=p["muted"], font=("Segoe UI", 11))
            return
        lo, hi = self.spectrum["start"], self.spectrum["stop"]
        values = self.spectrum["points"]
        if self.rf_scale is None:
            ordered = sorted(value for _, value in values)
            bottom, top = ordered[len(ordered) // 12] - 3, ordered[-1] + 3
        else:
            bottom, top = self.rf_scale
        x0, x1, y0, y1 = 55, w - 33, 33, h - 24
        x_for = lambda f: x0 + (f - lo) / (hi - lo) * (x1 - x0)
        for tick in range(6):
            hz = lo + (hi - lo) * tick / 5
            x = x_for(hz)
            graph.create_line(x, y0, x, y1, fill=p["line"])
            graph.create_text(x, y1 + 13, text=f"{hz / 1e6:.2f}", fill=p["muted"], font=("Segoe UI", 8))
        for tick in range(4):
            y = y0 + (y1 - y0) * tick / 3
            graph.create_line(x0, y, x1, y, fill=p["line"])
            graph.create_text(x0 - 7, y, anchor="e", text=f"{top - (top - bottom) * tick / 3:.0f}",
                              fill=p["muted"], font=("Segoe UI", 8))
        curve = [(x_for(min(hi, max(lo, hz))),
                  y1 - (min(top, max(bottom, value)) - bottom) / (top - bottom) * (y1 - y0))
                 for hz, value in values]
        if len(curve) >= 2:
            graph.create_polygon(curve[0][0], y1, *[v for point in curve for v in point],
                                 curve[-1][0], y1, fill="#153c4d", outline="")
            graph.create_line(*[v for point in curve for v in point], fill=p["accent"], width=1.6, tags="rf_trace")
        for signal in self.signals[:8]:
            if lo <= signal.hz <= hi:
                x = x_for(signal.hz)
                graph.create_line(x, y0, x, y1, fill=p["blue"], dash=(2, 4))
        graph.create_text(w - 12, 11, text=f'{self.spectrum["label"]} · MHz / dB (relative)', anchor="ne",
                          fill=p["muted"], font=("Segoe UI", 9))

    def refresh_aircraft(self):
        now = time.monotonic()
        if now - self.aircraft_table_at < 0.5:
            self.draw_radar()
            return
        self.aircraft_table_at = now
        desired = {}
        for plane in self.aircraft:
            if now - plane.last_seen >= 120:
                continue
            miles = receiver.air_distance(plane.position, self.catalog["center"]) if plane.position else None
            desired[plane.address] = (
                plane.call or plane.address,
                f"{plane.altitude:,} ft" if plane.altitude is not None else "—",
                f"{plane.speed:.0f} kt" if plane.speed is not None else "—",
                f"{miles:.1f}" if miles is not None else "—",
                plane.position_quality or "—", plane.messages, f"{now - plane.last_seen:.0f} s")
        tree = self.flight_table
        existing = set(tree.get_children())
        for index, (iid, values) in enumerate(desired.items()):
            if iid in existing:
                current = tree.item(iid, "values")
                if tuple(str(value) for value in current) != tuple(str(value) for value in values):
                    tree.item(iid, values=values)
            else:
                tree.insert("", "end", iid=iid, values=values,
                            tags=("alternate",) if index % 2 else ())
        for iid in existing - set(desired):
            tree.delete(iid)
        if self.aircraft:
            fixes = sum(plane.position is not None and now - plane.position_seen < 45
                        for plane in self.aircraft)
            self.plane_count.set(f"{len(desired)} aircraft heard · {fixes} current fixes")
        self.draw_radar()

    def draw_radar(self, _event=None):
        graph = self.radar
        graph.delete("all")
        w, h = graph.winfo_width(), graph.winfo_height()
        if w < 50 or h < 50:
            return
        p = PALETTE
        x, y, scale = w / 2, h / 2, min(w, h) / 2 - 24
        try:
            radius = self.radius_value()
        except ValueError:
            radius = 60
        for proportion in (0.25, 0.5, 0.75, 1):
            r = scale * proportion
            graph.create_oval(x - r, y - r, x + r, y + r, outline=p["line"])
            graph.create_text(x + 6, y - r + 8, text=f"{radius * proportion:g} mi", anchor="w",
                              fill=p["muted"], font=("Segoe UI", 8))
        graph.create_line(x - scale, y, x + scale, y, fill=p["line"])
        graph.create_line(x, y - scale, x, y + scale, fill=p["line"])
        graph.create_text(x, 12, text="N", fill=p["blue"], font=("Segoe UI", 9, "bold"))
        graph.create_oval(x - 4, y - 4, x + 4, y + 4, fill=p["blue"], outline="")
        graph.create_text(x + 10, y + 12, text=self.catalog["zip"], anchor="w", fill=p["muted"])
        lat0, lon0 = self.catalog["center"]
        now = time.monotonic()
        def project(point):
            lat, lon = point
            east = (lon - lon0) * 69.05 * math.cos(math.radians(lat0))
            return x + east * scale / radius, y - (lat - lat0) * 69.05 * scale / radius

        for plane in self.aircraft:
            point = plane.position
            if point is None or now - plane.position_seen > 45 or receiver.air_distance(point, (lat0, lon0)) > radius:
                continue
            px, py = project(point)
            trail = [project(old) for stamp, old in plane.trail if now - stamp < 90
                     and receiver.air_distance(old, (lat0, lon0)) <= radius]
            if len(trail) > 1:
                graph.create_line(*[value for step in trail for value in step], fill=p["line"], width=2)
            if plane.heading is not None:
                bearing = math.radians(plane.heading)
                graph.create_line(px, py, px + 15 * math.sin(bearing), py - 15 * math.cos(bearing),
                                  fill=p["accent"], width=1.5)
            graph.create_oval(px - 4, py - 4, px + 4, py + 4,
                              outline=p["accent"], fill=p["accent"] if plane.position_quality == "Paired" else "")
            graph.create_text(px + 8, py, text=plane.call or plane.address, anchor="w",
                              fill=p["text"], font=("Segoe UI", 8, "bold"))

    def close(self):
        if self.audio_save_job is not None:
            self.window.after_cancel(self.audio_save_job)
            self.save_audio_preferences()
        if self.capture is not None:
            self.closing = True
            if self.close_job is None:
                self.close_job = self.window.after(2000, self.force_close)
            self.stop_receiver()
        else:
            self.window.destroy()

    def force_close(self):
        self.close_job = None
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def open_files(self):
        RESULTS.mkdir(exist_ok=True)
        os.startfile(RESULTS)

    def open_sdrpp(self):
        try:
            if self.capture is not None:
                self.status.set("Stop the receiver before opening SDR++.")
                return
            if not SDRPP.is_file():
                raise FileNotFoundError(f"SDR++ was not found at {SDRPP}")
            if sdrpp_running():
                self.status.set("Close SDR++ to sync bookmarks, or import the bookmark JSON in Frequency Manager.")
                return
            if RESULTS.is_dir() and any(RESULTS.glob("*-bookmarks.json")) and FREQUENCY_MANAGER.is_file():
                if not publish_bookmarks():
                    self.status.set("Use Frequency Manager → Import to load the saved JSON.")
                    return
            subprocess.Popen([str(SDRPP)], cwd=SDRPP.parent)
            self.status.set("In SDR++, open Frequency Manager and double-click a saved channel.")
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            self.status.set(str(error))


if __name__ == "__main__":
    window = tk.Tk()
    try:
        profile = radio_profile.read_profile()
        configure_paths(profile)
        if not profile.get("zip"):
            window.withdraw()
            while not profile.get("zip"):
                dialog = SetupDialog(window, profile)
                if not dialog.result:
                    window.destroy()
                    raise SystemExit(0)
                try:
                    profile, catalog = complete_setup(dialog.result)
                except (OSError, ValueError, RuntimeError, KeyError) as error:
                    messagebox.showerror("Radio Desk setup", str(error), parent=window)
            window.deiconify()
        else:
            catalog = radio_profile.get_catalog(profile)
        Scanner(window, profile, catalog)
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        window.withdraw()
        messagebox.showerror("Radio Desk", str(error), parent=window)
    else:
        window.mainloop()
