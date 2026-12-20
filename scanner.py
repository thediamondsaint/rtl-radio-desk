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
import receiver
import setup_tools
from audio_monitor import (BAND_CENTERS, FILTERS, FILTER_GAINS, FLOOR_DB, GAIN_LIMIT, gains_for)


RESULTS = radio_profile.DATA_HOME / "Scans"
RTL_POWER = radio_profile.DATA_HOME / "missing" / "rtl_power.exe"
SDRPP = radio_profile.DATA_HOME / "sdrpp.exe"
FREQUENCY_MANAGER = SDRPP.with_name("frequency_manager_config.json")
MODES = {"NFM": (0, 12500), "WFM": (1, 150000), "AM": (2, 10000),
         "USB": (4, 2800), "CW": (5, 500), "LSB": (6, 2800)}
FM_CHANNELS = range(88_100_000, 108_000_000, 200_000)
AM_CHANNELS = range(530_000, 1_711_000, 10_000)
AIR_CHANNELS = range(118_000_000, 137_000_000, 25_000)
WEATHER_CHANNELS = range(162_400_000, 162_551_000, 25_000)


@dataclass(frozen=True)
class Band:
    label: str
    start: int
    stop: int
    mode: str
    bin_size: int
    threshold: int
    channels: range | None = None
    peak: bool = False


BANDS = {
    "FM broadcast": Band("FM", 88_000_000, 108_000_000, "WFM", 25_000, 7, FM_CHANNELS),
    "AM broadcast": Band("AM", 520_000, 1_730_000, "AM", 1000, 11, AM_CHANNELS),
    "Airband voice": Band("Airband", 117_987_500, 137_000_000, "AM", 3200, 11, AIR_CHANNELS, True),
    "NOAA weather": Band("Weather", 162_375_000, 162_575_000, "NFM", 3200, 8, WEATHER_CHANNELS),
    "2 m amateur": Band("2m", 144_000_000, 148_000_000, "NFM", 5000, 10, peak=True),
    "70 cm amateur": Band("70cm", 420_000_000, 450_000_000, "NFM", 5000, 10, peak=True),
    "Marine VHF": Band("Marine", 156_000_000, 162_025_000, "NFM", 5000, 10, peak=True),
    "Shortwave": Band("Shortwave", 3_000_000, 22_000_000, "AM", 2500, 10),
    "Custom": Band("Custom", 144_000_000, 148_000_000, "NFM", 5000, 8),
}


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
            ttk.Button(frame, text="Browse", command=lambda key=value: self.browse(key)).grid(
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


def nearby_stations(catalog, radius):
    center = catalog["center"]
    stations = []
    for station in catalog["stations"]:
        distance = radio_profile.distance_miles(station["latitude"], station["longitude"], center)
        if distance <= radius:
            stations.append({**station, "miles": distance})
    return sorted(stations, key=lambda entry: (entry["miles"], entry["frequency_hz"]))


def rtl_spectrum(band, cancelled):
    if not RTL_POWER.is_file():
        raise FileNotFoundError(f"rtl_power.exe was not found at {RTL_POWER}")
    start, stop = band.start, band.stop
    interval = max(8 if band.peak else 5, math.ceil((stop - start) / 7_000_000))
    args = [str(RTL_POWER), "-f", f"{start}:{stop}:{band.bin_size}", "-g", "32.8",
            "-w", "hann-poisson", "-c", "35%", "-i", str(interval), "-1", "-"]
    if band.peak:
        args.insert(-1, "-P")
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
        raise RuntimeError("Stop playback in SDR++ to free the dongle, then scan again.")
    bins = {}
    for row in csv.reader(io.StringIO(output)):
        if len(row) < 7:
            continue
        try:
            low, high, step = map(float, row[2:5])
            powers = list(map(float, row[6:]))
        except ValueError:
            continue
        if not all(map(math.isfinite, (low, high, step))) or step <= 0:
            continue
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
    args = [str(RTL_POWER), "-f", f"{start}:{stop}:{band.bin_size}", "-g", "32.8",
            "-w", "hann-poisson", "-c", "35%", "-i", "1", "-"]
    if band.peak:
        args.insert(-1, "-P")
    pending = {}
    last_low = None
    sweeps = 0
    with tempfile.TemporaryFile() as log, subprocess.Popen(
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
                row = next(csv.reader(io.StringIO(line)), None)
                if not row or len(row) < 7:
                    continue
                try:
                    low, high, step = map(float, row[2:5])
                    powers = [float(value) for value in row[6:] if value.strip()]
                except ValueError:
                    continue
                if not math.isfinite(step) or step <= 0 or not powers:
                    continue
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
        log.seek(0)
        output = log.read().decode("utf-8", errors="replace")
        if any(term in output for term in ("usb_claim_interface", "Failed to open rtlsdr", "Resource busy")):
            raise RuntimeError("The dongle is busy or unavailable. Stop playback in SDR++ or SDRTrunk.")
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        raise RuntimeError(lines[-1] if lines else "No waterfall data returned. Check the dongle.")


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
    if band.channels is not None:
        calls_by_frequency = {}
        for station in stations:
            calls_by_frequency.setdefault(station["frequency_hz"], []).append(station["call"])
        width, neighborhood = {
            "FM": (65_000, 900_000), "AM": (950, 9000),
            "Airband": (5500, 20_000), "Weather": (5200, 20_000),
        }[band.label]
        for hz in band.channels:
            left = bisect.bisect_left(frequencies, hz - width)
            right = bisect.bisect_right(frequencies, hz + width)
            near = bisect.bisect_left(frequencies, hz - neighborhood)
            far = bisect.bisect_right(frequencies, hz + neighborhood)
            floor = powers[near:left] + powers[right:far]
            minimum = 3 if band.label == "FM" else 1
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
        previous = None
        for index, (hz, level) in enumerate(zip(frequencies, powers)):
            nearby = powers[max(0, index - 18):max(0, index - 2)] + powers[index + 3:index + 19]
            strength = level - statistics.median(nearby) if nearby else 0.0
            if strength >= threshold:
                signal = Signal(hz, strength, band.mode)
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
    library = json.loads(FREQUENCY_MANAGER.read_text(encoding="utf-8-sig"))
    lists = library["lists"]
    for path in sorted(RESULTS.glob("*-bookmarks.json"), key=lambda item: item.stat().st_mtime):
        bookmarks = json.loads(path.read_text(encoding="utf-8"))["bookmarks"]
        if not bookmarks:
            continue
        name = "RTL Scanner " + path.name.removesuffix("-bookmarks.json")
        group = lists.setdefault(name, {"bookmarks": {}, "showOnWaterfall": False})
        group["bookmarks"].update(bookmarks)
        library["selectedList"] = name
    backup = RESULTS / "SDR++ bookmarks before scanner.json"
    RESULTS.mkdir(exist_ok=True)
    if not backup.exists():
        atomic_text(backup, FREQUENCY_MANAGER.read_text(encoding="utf-8-sig"))
    if sdrpp_running():
        return False
    atomic_text(FREQUENCY_MANAGER, json.dumps(library, indent=4, ensure_ascii=False))
    return True


def save_bookmarks(signals, label):
    RESULTS.mkdir(exist_ok=True)
    bookmark_path = RESULTS / f"{label}-bookmarks.json"
    library = (json.loads(bookmark_path.read_text(encoding="utf-8"))
               if bookmark_path.exists() else {"bookmarks": {}})
    bookmarks = library["bookmarks"]
    known = {(entry["frequency"], entry["mode"]): name for name, entry in bookmarks.items()}
    for signal in signals:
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
    save_bookmarks(signals, band.label)
    atomic_text(RESULTS / "latest.csv", output.getvalue())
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
    for index in range(256):
        level = index / 255
        for start, color in WATERFALL_STOPS:
            end, following = next(((limit, rgb) for limit, rgb in WATERFALL_STOPS if limit >= level), (1, color))
            if level <= end:
                if start == end:
                    table.append(color)
                else:
                    mix = (level - start) / (end - start)
                    table.append(tuple(round(a + (b - a) * mix) for a, b in zip(color, following)))
                break
    return table


WATERFALL_LUT = _waterfall_lut()


def waterfall_ppm(rows, width, height, background=(9, 19, 33)):
    """Render stacked intensity rows (oldest first, 0..1) as a P6 PPM image."""
    width, height = max(1, width), max(1, height)
    body = bytearray(bytes(background) * (width * height))
    rows = list(rows)[-height:]
    first_y = height - len(rows)
    lut = WATERFALL_LUT
    for offset, row in enumerate(rows):
        y = first_y + offset
        count = len(row)
        if not count:
            continue
        base = y * width * 3
        for x in range(width):
            value = row[min(count - 1, x * count // width)]
            color = lut[0 if value <= 0 else 255 if value >= 1 else int(value * 255)]
            position = base + x * 3
            body[position] = color[0]
            body[position + 1] = color[1]
            body[position + 2] = color[2]
    return f"P6\n{width} {height}\n255\n".encode() + bytes(body)


class WaterfallView:
    """Canvas that shows the newest waterfall row at the bottom and scrolls history upward."""

    def __init__(self, canvas, empty_text="", max_rows=240):
        self.canvas = canvas
        self.empty_text = empty_text
        self.rows = deque(maxlen=max_rows)
        self.photo = None
        self.item = None
        self.empty_item = None
        self.background = PALETTE["bg"]
        self.canvas.bind("<Configure>", self.redraw, add="+")

    def add_row(self, values):
        self.rows.append([max(0.0, min(1.0, float(value))) for value in values])
        self.redraw()

    def set_row(self, values):
        self.rows.clear()
        self.rows.append([max(0.0, min(1.0, float(value))) for value in values])
        self.redraw()

    def clear(self):
        self.rows.clear()
        if self.item is not None:
            self.canvas.delete(self.item)
            self.item = None
        self.redraw()

    def redraw(self, _event=None):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 12 or height < 12:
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

    def level_row(self, columns, low, high, count=0):
        span = max(high - low, 1e-6)
        values = [(value - low) / span for value in columns]
        if count and count > 1:
            values = values[-count:]
        return values


class EqSlider(tk.Canvas):
    """Compact vertical equalizer slider drawn on a canvas."""

    def __init__(self, parent, value, command, height=82):
        super().__init__(parent, width=26, height=height, background=PALETTE["panel"],
                         highlightthickness=0, cursor="hand2")
        self.value = float(value)
        self.command = command
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Configure>", lambda _event: self.redraw())
        self.redraw()

    def _press(self, event):
        self._from_y(event.y)

    def _drag(self, event):
        self._from_y(event.y)

    def _wheel(self, event):
        self.set_value(self.value + (0.5 if event.delta > 0 else -0.5), notify=True)

    def _from_y(self, y):
        height = self.winfo_height()
        top, bottom = 9, height - 8
        fraction = max(0.0, min(1.0, 1 - (y - top) / max(1, bottom - top)))
        self.set_value(-GAIN_LIMIT + fraction * 2 * GAIN_LIMIT, notify=True)

    def set(self, value):
        self.value = max(-GAIN_LIMIT, min(GAIN_LIMIT, float(value)))
        self.redraw()

    def set_value(self, value, notify=False):
        value = round(max(-GAIN_LIMIT, min(GAIN_LIMIT, float(value))) * 2) / 2
        if notify and self.command is not None:
            self.command(value)
        if value != self.value or not notify:
            self.value = value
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
        self.aircraft = []
        self.spectrum = None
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
        self.band = tk.StringVar(value="FM broadcast")
        self.start = tk.StringVar(value="144")
        self.stop = tk.StringVar(value="148")
        self.mode = tk.StringVar(value="NFM")
        self.threshold = tk.StringVar(value="7")
        self.frequency = tk.StringVar(value=str(profile.get("initial_frequency") or "98.5"))
        self.listen_mode = tk.StringVar(value="WFM")
        self.devices = receiver.audio_devices()
        realtek = next((name for name in self.devices if "realtek" in name.lower()), "Windows default")
        previous_output = profile.get("audio_output")
        self.output = tk.StringVar(value=previous_output if previous_output in self.devices else realtek)
        self.rf_gain = tk.StringVar(value=profile.get("audio_gain", "32.8"))
        self.squelch = tk.StringVar(value=profile.get("audio_squelch", "Auto"))
        self.step = tk.StringVar(value="Auto")
        self.audio_filter = tk.StringVar(value=profile.get("audio_filter", "Flat"))
        preset = self.audio_filter.get() if self.audio_filter.get() in FILTERS else "Flat"
        stored_gains = profile.get("audio_eq")
        if (isinstance(stored_gains, list) and len(stored_gains) == len(BAND_CENTERS)
                and all(isinstance(value, (int, float)) for value in stored_gains)):
            self.eq_gains = [max(-GAIN_LIMIT, min(GAIN_LIMIT, float(value))) for value in stored_gains]
            if self.eq_gains != list(FILTER_GAINS.get(preset, FILTER_GAINS["Flat"])):
                preset = "Custom"
        else:
            self.eq_gains = [float(value) for value in gains_for(preset)]
        self.audio_filter.set(preset)
        self.eq_updating = False
        self.eq_sliders = []
        self.eq_labels = [tk.StringVar(value=(f"{value:+.1f}".rstrip("0").rstrip(".")
                                               if abs(value) >= 0.05 else "0")) for value in self.eq_gains]
        self.waterfall_live = False
        self.waterfall_sweeps = 0
        self.waterfall_button_text = tk.StringVar(value="Live waterfall")
        self.audio_waterfall_at = 0.0
        self.rf_view = None
        self.audio_view = None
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
        self.window.minsize(1120, 780)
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
        ttk.Label(header, text="Radio Desk", style="Title.TLabel").pack(side="left")
        self.location = ttk.Label(header, text=f'{self.catalog["place"]}  ·  {self.catalog["zip"]}',
                                  style="Muted.TLabel")
        self.location.pack(side="left", padx=22, pady=(9, 0))
        ttk.Label(header, textvariable=self.state, style="State.TLabel").pack(side="right")
        ttk.Button(header, text="Setup", style="Small.TButton",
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
        controls.pack(fill="x", pady=(0, 12))
        selector = ttk.Combobox(controls, values=tuple(BANDS), textvariable=self.band,
                                state="readonly", width=16)
        selector.pack(side="left")
        selector.bind("<<ComboboxSelected>>", self.change_band)
        self.custom = ttk.Frame(controls, style="Card.TFrame")
        self.custom.pack(side="left", padx=10)
        for title, var in (("From MHz", self.start), ("To MHz", self.stop)):
            ttk.Label(self.custom, text=title, style="CardMuted.TLabel").pack(side="left", padx=(0, 5))
            ttk.Entry(self.custom, textvariable=var, width=8).pack(side="left", padx=(0, 8))
        ttk.Combobox(self.custom, values=tuple(MODES), textvariable=self.mode,
                     state="readonly", width=5).pack(side="left")
        self.band_range = ttk.Label(controls, style="CardMuted.TLabel")
        self.band_range.pack(side="left", padx=12)
        ttk.Button(controls, text="Scan & save", style="Primary.TButton",
                   command=self.start_scan).pack(side="right")
        ttk.Button(controls, textvariable=self.waterfall_button_text,
                   command=self.toggle_waterfall).pack(side="right", padx=(0, 7))
        ttk.Entry(controls, textvariable=self.threshold, width=5).pack(side="right", padx=8)
        ttk.Label(controls, text="Min. dB", style="CardMuted.TLabel").pack(side="right")

        visual = ttk.Frame(explore, style="Card.TFrame")
        visual.pack(fill="x", pady=(0, 10))
        self.chart = tk.Canvas(visual, background=PALETTE["bg"], height=128, highlightthickness=0)
        self.chart.pack(fill="x")
        self.chart.bind("<Configure>", self.draw_spectrum)
        self.rf_waterfall = tk.Canvas(visual, background=PALETTE["bg"], height=116, highlightthickness=0)
        self.rf_waterfall.pack(fill="x", pady=(5, 0))
        self.rf_view = WaterfallView(
            self.rf_waterfall,
            empty_text="Press  Live waterfall  for a scrolling RF spectrogram · single scans appear here too")

        results = ttk.Frame(explore, style="Card.TFrame")
        results.pack(fill="both", expand=True)
        main = ttk.Frame(results, style="Card.TFrame")
        main.pack(side="left", fill="both", expand=True, padx=(0, 12))
        side = ttk.Frame(results, style="Card.TFrame")
        side.pack(side="right", fill="both")
        self.hits_header = ttk.Label(main, text="Scan results", style="Heading.TLabel")
        self.hits_header.pack(anchor="w", pady=(0, 5))
        ttk.Label(side, text="Local channels", style="Heading.TLabel").pack(anchor="w", pady=(0, 5))
        self.hits = self.table(main, (("Frequency", 100), ("Above floor", 110), ("Mode", 65),
                                      ("Possible station", 240)), height=4)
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
        ttk.Button(rangebar, text="Update", command=self.show_nearby).pack(side="left", padx=7)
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
        ttk.Button(watchbar, text="Hold selected", command=self.hold_channel).pack(side="left", padx=(0, 6))
        ttk.Button(watchbar, text="Set priority", command=self.set_priority).pack(side="left", padx=(0, 6))
        ttk.Button(watchbar, text="Add tuned channel", command=self.add_watch_channel).pack(side="left")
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
        ttk.Button(data, text="Add digital channel", command=self.add_digital_channel).pack(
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
        savedbar.pack(fill="x", pady=(0, 12))
        ttk.Label(savedbar, text="Bookmarks", style="Heading.TLabel").pack(side="left")
        ttk.Button(savedbar, text="Open SDR++ with bookmarks", command=self.open_sdrpp).pack(side="right")
        ttk.Button(savedbar, text="Open saved files", command=self.open_files).pack(side="right", padx=7)
        self.saved = self.table(saved, (("Frequency", 120), ("Mode", 90),
                                        ("Name", 400), ("List", 150)))

        dock = ttk.Frame(body, padding=(14, 7), style="Card.TFrame")
        dock.pack(fill="x", pady=(8, 0))
        top = ttk.Frame(dock, style="Card.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text="LIVE TUNING", style="Eyebrow.TLabel").pack(side="left", padx=(0, 10))
        ttk.Button(top, text="−", width=3, style="Small.TButton",
                   command=lambda: self.step_frequency(-1)).pack(side="left")
        tune = ttk.Entry(top, textvariable=self.frequency, width=10, style="Tune.TEntry")
        tune.pack(side="left", padx=4)
        tune.bind("<Return>", lambda _: self.start_listen(show_monitor=True))
        ttk.Button(top, text="+", width=3, style="Small.TButton",
                   command=lambda: self.step_frequency(1)).pack(side="left")
        ttk.Label(top, text="MHz", style="CardMuted.TLabel").pack(side="left", padx=(6, 10))
        self.mode_control(top).pack(side="left", padx=(0, 10))
        ttk.Label(top, text="Step", style="CardMuted.TLabel").pack(side="left", padx=(0, 4))
        ttk.Combobox(top, textvariable=self.step, state="readonly", width=5,
                     values=("Auto", "0.1", "1", "5", "8.33", "10", "12.5", "25", "100", "200")).pack(side="left")
        ttk.Label(top, textvariable=self.volume_text, style="Card.TLabel").pack(side="right")
        ttk.Scale(top, from_=0, to=1, variable=self.volume_control, length=128,
                  command=self.change_volume).pack(side="right", padx=(6, 8))
        ttk.Label(top, text="Volume", style="CardMuted.TLabel").pack(side="right")
        ttk.Button(top, textvariable=self.mute_text, command=self.toggle_mute).pack(side="right", padx=(0, 12))

        bottom = ttk.Frame(dock, style="Card.TFrame")
        bottom.pack(fill="x", pady=(6, 0))
        ttk.Label(bottom, textvariable=self.audio_summary, style="CardMuted.TLabel").pack(
            side="left", padx=(0, 9))
        ttk.Progressbar(bottom, variable=self.meter, maximum=100, length=96).pack(side="left")
        ttk.Button(bottom, text="Stop receiver", style="Danger.TButton",
                   command=self.stop_receiver).pack(side="right")
        ttk.Button(bottom, text="Listen", style="Primary.TButton",
                   command=lambda: self.start_listen(show_monitor=True)).pack(side="right", padx=(0, 7))
        ttk.Button(bottom, text="Audio monitor",
                   command=lambda: self.tabs.select(self.audio_tab)).pack(side="right", padx=(0, 7))
        ttk.Button(bottom, text="Save favorite", command=self.save_current).pack(side="right", padx=(0, 7))
        ttk.Label(body, textvariable=self.status, style="Muted.TLabel", wraplength=1200).pack(
            fill="x", pady=(6, 0))

    def mode_control(self, parent):
        control = ttk.Combobox(parent, values=tuple(MODES), textvariable=self.listen_mode,
                               state="readonly", width=5)
        control.bind("<<ComboboxSelected>>", self.apply_tuning)
        return control

    def build_audio(self, page):
        header = ttk.Frame(page, style="Card.TFrame")
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, textvariable=self.audio_channel, style="AudioTitle.TLabel").pack(side="left")
        ttk.Label(header, textvariable=self.audio_state, style="State.TLabel").pack(side="right")
        control = ttk.Frame(page, style="Card.TFrame")
        control.pack(fill="x", pady=(0, 12))
        ttk.Button(control, text="−", width=3, style="Small.TButton",
                   command=lambda: self.step_frequency(-1)).pack(side="left")
        frequency = ttk.Entry(control, textvariable=self.frequency, width=11, style="Tune.TEntry")
        frequency.pack(side="left", padx=4)
        frequency.bind("<Return>", lambda _: self.start_listen())
        ttk.Button(control, text="+", width=3, style="Small.TButton",
                   command=lambda: self.step_frequency(1)).pack(side="left")
        ttk.Label(control, text="MHz", style="CardMuted.TLabel").pack(side="left", padx=(6, 10))
        self.mode_control(control).pack(side="left", padx=(0, 12))
        ttk.Label(control, text="Step", style="CardMuted.TLabel").pack(side="left", padx=(0, 4))
        ttk.Combobox(control, textvariable=self.step, state="readonly", width=5,
                     values=("Auto", "0.1", "1", "5", "8.33", "10", "12.5", "25", "100", "200")).pack(
                         side="left", padx=(0, 12))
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
        ttk.Button(control, text="Stop", style="Danger.TButton",
                   command=self.stop_receiver).pack(side="right")
        ttk.Button(control, text="Listen", style="Primary.TButton", command=self.start_listen).pack(
            side="right", padx=(0, 7))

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
        ttk.Button(controls, textvariable=self.mute_text, command=self.toggle_mute).pack(side="left")
        self.test_button = ttk.Button(controls, text="Test speaker", command=self.test_output)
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
            label = f"{centre // 1000}k" if centre >= 1000 else str(centre)
            ttk.Label(column, text=label, style="CardMuted.TLabel",
                      font=("Segoe UI", 8)).pack()
        eq_footer = ttk.Frame(output, style="Card.TFrame")
        eq_footer.pack(fill="x", pady=(6, 0))
        ttk.Label(eq_footer, text="Live · drag sliders for custom EQ", style="CardMuted.TLabel").pack(side="left")
        ttk.Button(eq_footer, text="Reset", style="Small.TButton", command=self.reset_equalizer).pack(side="right")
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
        for index, (values, signal) in enumerate(records):
            key = table.insert("", "end", values=values,
                               tags=("alternate",) if index % 2 else ())
            if signal is not None:
                self.rows[table][key] = signal

    @staticmethod
    def megahertz(hz):
        return f"{hz / 1e6:.6f}".rstrip("0").rstrip(".")

    def change_band(self, _event=None):
        band = BANDS[self.band.get()]
        if band.label == "Custom":
            self.band_range.pack_forget()
            self.custom.pack(side="left", after=self.custom.master.winfo_children()[0], padx=10)
        else:
            self.custom.pack_forget()
            self.band_range.configure(text=f"{self.megahertz(band.start)}–{self.megahertz(band.stop)} MHz · {band.mode}")
            self.band_range.pack(side="left", after=self.custom.master.winfo_children()[0], padx=12)
        self.threshold.set(str(band.threshold))
        channels = self.quick_channels(band.label)
        if band.label == "FM" and not channels:
            channels = {row["frequency_hz"]: row["call"]
                        for row in nearby_stations(self.catalog, self.radius_value())[:8]}
        self.fill(self.quick, [((self.megahertz(hz), name), Signal(hz, None, band.mode, name))
                               for hz, name in channels.items()])
        self.quick_source.state(["!disabled"] if channels else ["disabled"])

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
                self.profile, self.catalog = complete_setup(dialog.result)
                self.local = public_safety.channel_data(self.profile["zip"])
                self.priority = None
                self.radius.set(str(self.profile["radius"]))
                self.location.configure(text=f'{self.catalog["place"]}  ·  {self.catalog["zip"]}')
                self.show_nearby()
                self.show_watch_bank()
                self.change_band()
                self.status.set("Setup saved on this computer.")
            except (OSError, ValueError, RuntimeError, KeyError) as error:
                configure_paths(self.profile)
                self.status.set(str(error))

    def quick_channels(self, label):
        channels = self.local["quick"].get(label)
        if channels:
            return {int(hz): name for hz, name in channels.items()}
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

    def show_hits(self, signals):
        self.signals = signals
        self.hits_header.configure(text=f"Scan results  ·  {len(signals)} detected")
        self.fill(self.hits, [
            ((self.megahertz(signal.hz), f"+{signal.above_floor:.1f} dB", signal.mode,
              signal.calls or "—"), signal) for signal in signals
        ])

    def show_saved(self):
        mode_ids = {info[0]: name for name, info in MODES.items()}
        records = []
        for path in sorted(RESULTS.glob("*-bookmarks.json")):
            try:
                entries = json.loads(path.read_text(encoding="utf-8"))["bookmarks"]
                for name, data in sorted(entries.items()):
                    mode = mode_ids.get(data["mode"])
                    if mode:
                        signal = Signal(round(data["frequency"]), None, mode, name)
                        records.append(((self.megahertz(signal.hz), mode, name,
                                         path.name.removesuffix("-bookmarks.json")), signal))
            except (OSError, ValueError, KeyError):
                self.status.set(f"Could not load {path.name}.")
        self.fill(self.saved, records)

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
            fm = sorted(RESULTS.glob("FM *.csv"))
            if fm:
                self.last_fm = {row.hz: row.above_floor for row in self.read_scan(fm[-1])}
            path = RESULTS / "latest-spectrum.json"
            if path.exists():
                self.spectrum = json.loads(path.read_text(encoding="utf-8"))
                if self.rf_view is not None and self.spectrum.get("points"):
                    powers = [value for _, value in self.spectrum["points"]]
                    self.rf_view.set_row(self.rf_waterfall_row(powers))
                label = self.spectrum.get("label")
                name = next((key for key, band in BANDS.items() if band.label == label), None)
                if name and name != "Custom" and name != self.band.get():
                    self.band.set(name)
                    self.change_band()
        except (OSError, ValueError, KeyError):
            self.status.set("A previous scan could not be loaded. Run a new scan.")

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

    def format_gain(self, value):
        return f"{value:+.1f}".rstrip("0").rstrip(".").replace("-0", "0") if abs(value) >= 0.05 else "0"

    def equalizer_setting(self):
        return tuple(self.eq_gains)

    def apply_equalizer(self, _event=None):
        name = self.audio_filter.get()
        if name in FILTER_GAINS:
            self.eq_updating = True
            for index, gain in enumerate(FILTER_GAINS[name]):
                self.eq_gains[index] = float(gain)
                if index < len(self.eq_sliders):
                    self.eq_sliders[index].set(gain)
                self.eq_labels[index].set(self.format_gain(gain))
            self.eq_updating = False
        self.draw_eq_curve()
        self.schedule_audio_save()

    def on_eq_slider(self, index, value):
        if self.eq_updating:
            return
        gain = round(max(-GAIN_LIMIT, min(GAIN_LIMIT, float(value))) * 2) / 2
        self.eq_gains[index] = gain
        if index < len(self.eq_sliders):
            self.eq_sliders[index].set(gain)
        self.eq_labels[index].set(self.format_gain(gain))
        if self.audio_filter.get() != "Custom":
            self.audio_filter.set("Custom")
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
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 40 or height < 20:
            return
        p = PALETTE
        left, right, top, bottom = 8, width - 8, 7, height - 7
        middle = (top + bottom) / 2
        for db in (GAIN_LIMIT, 0, -GAIN_LIMIT):
            y = top + (GAIN_LIMIT - db) / (2 * GAIN_LIMIT) * (bottom - top)
            canvas.create_line(left, y, right, y, fill=p["grid"], dash=() if db == 0 else (2, 3))
        for index, centre in enumerate(BAND_CENTERS):
            x = left + (math.log2(centre / 50) / math.log2(9000 / 50)) * (right - left)
            canvas.create_line(x, bottom, x, bottom - 3, fill=p["line"])
        points = []
        for step in range(97):
            x = left + (right - left) * step / 96
            freq = 50 * (9000 / 50) ** (step / 96)
            response = sum(gain * math.exp(-0.5 * (math.log2(freq / centre) / 0.55) ** 2)
                           for centre, gain in zip(BAND_CENTERS, self.eq_gains))
            response = max(-GAIN_LIMIT, min(GAIN_LIMIT, response))
            y = top + (GAIN_LIMIT - response) / (2 * GAIN_LIMIT) * (bottom - top)
            points.append((x, y))
        if len(points) >= 2:
            canvas.create_line(*[value for point in points for value in point],
                               fill=p["accent"], width=1.6, smooth=True)
        canvas.create_text(right, top - 4, text="dB", anchor="e", fill=p["muted"], font=("Segoe UI", 7))

    def schedule_audio_save(self):
        if self.audio_save_job is not None:
            self.window.after_cancel(self.audio_save_job)
        self.audio_save_job = self.window.after(400, self.save_audio_preferences)

    def save_audio_preferences(self):
        self.audio_save_job = None
        self.profile.update(audio_volume=self.level, audio_output=self.output.get(),
                            audio_gain=self.rf_gain.get(), audio_squelch=self.squelch.get(),
                            audio_filter=self.audio_filter.get(), audio_eq=list(self.eq_gains))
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
        except (OSError, RuntimeError) as error:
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
            return
        self.capture = receiver.Capture()
        self.state.set(label)
        self.audio_reading = None
        self.active_signal = None
        self.active_squelch = 0
        self.audio_started_at = time.monotonic()
        if label == "LIVE AUDIO":
            self.active_signal, _, self.active_squelch, _ = args
            self.audio_channel.set(f"{self.megahertz(self.active_signal.hz)} MHz  ·  {self.active_signal.mode}")
            selected = self.squelch.get()
            actual = str(self.active_squelch) if self.active_squelch else "off"
            self.squelch_detail.set(f"Squelch: {actual}" + (" (Auto)" if selected == "Auto" else ""))
            self.audio_waterfall_at = 0.0
            if self.audio_view is not None:
                self.audio_view.clear()
        elif label == "VOICE SCAN":
            self.audio_channel.set("Voice scan")
            self.squelch_detail.set("Voice scan uses the bank's RF threshold.")
        else:
            self.audio_channel.set("Receiver ready")
        self.update_audio_meter()
        self.draw_audio()
        threading.Thread(target=self.worker, args=(self.capture, work, args), daemon=True).start()

    def worker(self, capture, work, args):
        error = ""
        try:
            work(capture, *args)
        except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
            if not capture.cancelled.is_set():
                error = str(exc)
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

    def toggle_waterfall(self):
        if self.waterfall_live:
            self.stop_receiver()
        else:
            self.start_waterfall()

    def start_waterfall(self):
        try:
            band, threshold, stations = self.scan_band()
        except (ValueError, OverflowError) as error:
            self.status.set(f"Check the scan settings. {error}")
            return
        self.waterfall_live = True
        self.waterfall_sweeps = 0
        self.waterfall_threshold = threshold
        self.waterfall_button_text.set("Stop live")
        self.rf_view.clear()
        self.status.set(f"Live waterfall on {self.megahertz(band.start)}–{self.megahertz(band.stop)} MHz · "
                        "streaming a sweep every second")
        self.submit("WATERFALL", self.water_stream, band, threshold, stations,
                    self.quick_channels(band.label))

    def water_stream(self, capture, band, threshold, stations, labels):
        def publish(frequencies, powers, sweeps):
            signals = find_signals(frequencies, powers, threshold, band, stations, labels)
            self.events.put(("waterfall", band, frequencies, powers, sweeps, signals))
        stream_waterfall(band, capture, publish)

    def rf_waterfall_row(self, powers):
        known = [value for value in powers if math.isfinite(value)]
        if not known:
            return [0.0]
        floor = statistics.median(known)
        return [max(0.0, min(1.0, (value - floor + 12) / 38)) for value in powers]

    def clear_waterfall_activity(self):
        self.waterfall_live = False
        self.waterfall_button_text.set("Live waterfall")

    def scan(self, capture, band, threshold, stations, labels):
        frequencies, powers = rtl_spectrum(band, capture.cancelled)
        signals = find_signals(frequencies, powers, threshold, band, stations, labels)
        if capture.cancelled.is_set():
            return
        path = save_scan(signals, band)
        spacing = max(1, len(frequencies) // 1000)
        skyline = []
        for index in range(0, len(frequencies), spacing):
            values = powers[index:index + spacing]
            skyline.append([frequencies[index], round(max(values), 2)])
        spectrum = {"start": band.start, "stop": band.stop, "points": skyline, "label": band.label}
        atomic_text(RESULTS / "latest-spectrum.json", json.dumps(spectrum))
        try:
            synced = publish_bookmarks() if signals else False
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            synced = False
        self.events.put(("scan", signals, spectrum, path, synced))

    def start_listen(self, show_monitor=False, *, signal=None):
        try:
            signal = signal or self.tuned_signal()
            output = self.devices[self.output.get()]
            squelch = self.squelch_for(signal)
            gain = None if self.rf_gain.get() == "Auto" else float(self.rf_gain.get())
        except (ValueError, OverflowError, KeyError) as error:
            self.status.set(str(error))
            return
        if show_monitor:
            self.tabs.select(self.audio_tab)
        self.status.set(f"Listening on {self.megahertz(signal.hz)} MHz {signal.mode} · {self.output.get()}")
        self.submit("LIVE AUDIO", self.play_audio, signal, output, squelch, gain)

    def play_audio(self, capture, signal, output, squelch, gain):
        receiver.listen(RTL_POWER.with_name("rtl_fm.exe"), signal.hz, signal.mode,
                        output, capture, self.effective_volume,
                        lambda reading: self.events.put(("level", reading)),
                        squelch=squelch, gain=gain, equalizer=lambda: self.equalizer_setting())

    def start_aircraft(self):
        self.aircraft = []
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
        )

    def show_activity(self):
        path = RESULTS / "Voice activity.csv"
        if not path.is_file():
            return
        with path.open(encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))[1:][-120:]
        self.fill(self.watch_log, [(row, None) for row in reversed(rows)])

    def log_activity(self, channel, strength):
        self.watch_now.set(f"Active · {channel.name} · {self.megahertz(channel.hz)} MHz")
        self.audio_channel.set(f"{self.megahertz(channel.hz)} MHz  ·  {channel.mode}")
        RESULTS.mkdir(parents=True, exist_ok=True)
        path = RESULTS / "Voice activity.csv"
        needs_header = not path.exists()
        with path.open("a", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            if needs_header:
                writer.writerow(("local_time", "frequency_mhz", "channel", "above_floor_db"))
            writer.writerow((datetime.now().astimezone().isoformat(timespec="seconds"),
                             self.megahertz(channel.hz), channel.name, f"+{strength:.1f}"))
        self.show_activity()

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
        self.sensor_events.clear()
        self.fill(self.sensor_list, [])
        self.status.set(f"Listening for environmental sensors on {self.sensor_frequency.get()} MHz.")
        self.submit("SENSOR RX", self.sensors, float(self.sensor_frequency.get()))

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
        if self.capture is not None:
            self.capture.stop()
            self.status.set("Stopping receiver…")

    @staticmethod
    def meter_percent(db):
        return max(0, min(100, (db + 60) / 60 * 100))

    def update_audio_meter(self):
        reading = self.audio_reading
        if reading is None:
            active = self.state.get()
            if active == "LIVE AUDIO" and self.active_squelch and time.monotonic() - self.audio_started_at > 1.2:
                badge, summary = "SQUELCH CLOSED", "Waiting for a stronger signal"
            elif active == "LIVE AUDIO":
                badge, summary = "WAITING", "Waiting for audio"
            elif active == "VOICE SCAN":
                badge, summary = "SCANNING", "Checking the voice bank"
            elif active == "WATERFALL":
                badge, summary = "WATERFALL", "Streaming live RF sweeps"
            elif active == "SCANNING":
                badge, summary = "SCANNING", "Sweeping the band"
            elif active == "AIRCRAFT RX":
                badge, summary = "ADS-B", "Listening at 1090 MHz"
            elif active == "SENSOR RX":
                badge, summary = "SENSORS", "Listening for telemetry"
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
        self.audio_state.set(badge)
        self.audio_summary.set(summary)

    def push_audio_waterfall(self, reading):
        if self.audio_view is None or not getattr(reading, "columns", ()):
            return
        self.audio_view.add_row([(value + 96) / 84 for value in reading.columns])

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
            label = f"{frequency // 1000}k" if frequency >= 1000 else str(frequency)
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
        while True:
            try:
                message = self.events.get_nowait()
            except queue.Empty:
                break
            if message[0] == "done":
                ended = self.state.get()
                stopped = self.capture.cancelled.is_set()
                self.capture = None
                self.state.set("READY")
                self.active_signal = None
                self.active_squelch = 0
                self.audio_reading = None
                self.audio_channel.set("Receiver ready")
                if ended == "WATERFALL":
                    self.clear_waterfall_activity()
                redraw_audio = True
                if message[1]:
                    self.status.set(message[1])
                elif stopped:
                    self.status.set("Live waterfall stopped." if ended == "WATERFALL" else "Receiver stopped.")
                if self.closing:
                    self.window.destroy()
                    return
                if self.pending is not None:
                    label, work, args = self.pending
                    self.pending = None
                    self.status.set({"LIVE AUDIO": "Starting audio on the selected output…",
                                     "SCANNING": "Scanning the selected band…",
                                     "AIRCRAFT RX": "Listening for aircraft frames…"}.get(label, "Switching receiver…"))
                    self.submit(label, work, *args)
            elif message[0] == "level":
                self.audio_reading = message[1]
                now = time.monotonic()
                self.audio_read_at = now
                if now - self.audio_waterfall_at >= 0.16:
                    self.audio_waterfall_at = now
                    self.push_audio_waterfall(self.audio_reading)
                redraw_audio = True
            elif message[0] == "waterfall":
                _, band, frequencies, powers, sweeps, signals = message
                self.waterfall_sweeps = sweeps
                self.spectrum = {
                    "start": band.start, "stop": band.stop, "label": band.label,
                    "points": [[round(hz), round(power, 2)] for hz, power in zip(frequencies, powers)],
                }
                self.draw_spectrum()
                if self.rf_view is not None:
                    self.rf_view.add_row(self.rf_waterfall_row(powers))
                if sweeps == 1 or sweeps % 2 == 1:
                    self.show_hits(signals)
                else:
                    self.signals = signals
                threshold = getattr(self, "waterfall_threshold", 0)
                self.status.set(f"Live waterfall · sweep {sweeps} · {len(signals)} signals above "
                                f"+{threshold:g} dB")
            elif message[0] == "speaker_test":
                self.test_button.state(["!disabled"])
                self.status.set(message[1])
            elif message[0] == "aircraft":
                self.aircraft = message[1]
            elif message[0] == "watch":
                self.log_activity(message[1], message[2])
            elif message[0] == "sensor":
                self.show_sensor(message[1])
            elif message[0] == "status":
                self.status.set(message[1])
            elif message[0] == "scan":
                _, signals, self.spectrum, path, synced = message
                self.show_hits(signals)
                self.draw_spectrum()
                if self.rf_view is not None and self.spectrum.get("points"):
                    powers = [value for _, value in self.spectrum["points"]]
                    self.rf_view.set_row(self.rf_waterfall_row(powers))
                if self.spectrum["label"] == "FM":
                    self.last_fm = {row.hz: row.above_floor for row in signals}
                    self.show_nearby()
                self.show_saved()
                remark = ("SDR++ bookmarks synced." if synced else
                          "CSV and SDR++ bookmarks saved." if signals else
                          "Try a lower threshold or check antenna coverage.")
                self.status.set(f"{len(signals)} signals · {path.name} · {remark}")
        if self.audio_reading is not None and time.monotonic() - self.audio_read_at > 0.8:
            self.audio_reading = None
            redraw_audio = True
        if redraw_audio:
            self.update_audio_meter()
            self.draw_audio()
        elif (self.state.get() == "LIVE AUDIO" and self.audio_state.get() == "WAITING"
              and self.active_squelch and time.monotonic() - self.audio_started_at > 1.2):
            self.update_audio_meter()
        if self.tabs.select() == str(self.flight_tab):
            self.refresh_aircraft()
        self.window.after(100, self.poll)

    def draw_spectrum(self, _event=None):
        graph = self.chart
        graph.delete("all")
        p = PALETTE
        w, h = graph.winfo_width(), graph.winfo_height()
        if w < 50 or h < 50:
            return
        graph.create_text(13, 11, anchor="nw", text="RF spectrum", fill=p["muted"], font=("Segoe UI", 9, "bold"))
        if not self.spectrum or not self.spectrum.get("points"):
            graph.create_text(w / 2, h / 2, text="Run a sweep to display the measured spectrum.",
                              fill=p["muted"], font=("Segoe UI", 11))
            return
        lo, hi = self.spectrum["start"], self.spectrum["stop"]
        values = self.spectrum["points"]
        ordered = sorted(value for _, value in values)
        bottom, top = ordered[len(ordered) // 12] - 3, max(ordered) + 3
        x0, x1, y0, y1 = 24, w - 24, 36, h - 26
        x_for = lambda f: x0 + (f - lo) / (hi - lo) * (x1 - x0)
        for tick in range(6):
            hz = lo + (hi - lo) * tick / 5
            x = x_for(hz)
            graph.create_line(x, y0, x, y1, fill=p["line"])
            graph.create_text(x, y1 + 13, text=f"{hz / 1e6:.2f}", fill=p["muted"], font=("Segoe UI", 8))
        for tick in range(4):
            y = y0 + (y1 - y0) * tick / 3
            graph.create_line(x0, y, x1, y, fill=p["line"])
        curve = [(x_for(hz), y1 - (max(bottom, value) - bottom) / (top - bottom) * (y1 - y0))
                 for hz, value in values]
        if len(curve) >= 2:
            graph.create_polygon(curve[0][0], y1, *[v for point in curve for v in point],
                                 curve[-1][0], y1, fill="#153c4d", outline="")
            graph.create_line(*[v for point in curve for v in point], fill=p["accent"], width=1.3)
        for signal in self.signals[:8]:
            if lo <= signal.hz <= hi:
                x = x_for(signal.hz)
                graph.create_line(x, y0, x, y1, fill=p["blue"], dash=(2, 4))
        graph.create_text(w - 12, 11, text=f'{self.spectrum["label"]} · MHz', anchor="ne",
                          fill=p["muted"], font=("Segoe UI", 9))

    def refresh_aircraft(self):
        now = time.monotonic()
        rows = []
        for plane in self.aircraft:
            if now - plane.last_seen >= 120:
                continue
            miles = receiver.air_distance(plane.position, self.catalog["center"]) if plane.position else None
            rows.append(((plane.call or plane.address, f"{plane.altitude:,} ft" if plane.altitude is not None else "—",
                          f"{plane.speed:.0f} kt" if plane.speed is not None else "—",
                          f"{miles:.1f}" if miles is not None else "—",
                          plane.position_quality or "—", plane.messages, f"{now - plane.last_seen:.0f} s"), None))
        self.fill(self.flight_table, rows)
        if self.aircraft:
            fixes = sum(plane.position is not None and now - plane.position_seen < 45
                        for plane in self.aircraft)
            self.plane_count.set(f"{len(rows)} aircraft heard · {fixes} current fixes")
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
            self.stop_receiver()
        else:
            self.window.destroy()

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
            if RESULTS.is_dir() and any(RESULTS.glob("*-bookmarks.json")) and not publish_bookmarks():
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
