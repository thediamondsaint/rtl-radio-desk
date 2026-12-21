"""Use the installed RTL-SDR tools for local audio and ADS-B reception."""

import array
import cmath
import ctypes as ct
import json
import math
import os
import re
import statistics
import subprocess
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from audio_monitor import AudioAnalyzer, AudioFilter

class Capture:
    def __init__(self):
        self.cancelled = threading.Event()
        self.process = None
        self.lock = threading.Lock()

    def attach(self, process):
        with self.lock:
            self.process = process
            if self.cancelled.is_set() and process.poll() is None:
                process.terminate()

    def stop(self):
        self.cancelled.set()
        with self.lock:
            process = self.process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except OSError:
                    pass


_winmm = ct.WinDLL("winmm")
_ptr = ct.c_void_p
_uint = ct.c_uint32
_word = ct.c_uint16


class DeviceCaps(ct.Structure):
    _fields_ = [
        ("manufacturer", _word), ("product", _word), ("version", _uint),
        ("name", ct.c_wchar * 32), ("formats", _uint), ("channels", _word),
        ("reserved", _word), ("support", _uint),
    ]


class WaveFormat(ct.Structure):
    _fields_ = [
        ("tag", _word), ("channels", _word), ("rate", _uint), ("bytes_per_second", _uint),
        ("block_align", _word), ("bits", _word), ("extra_size", _word),
    ]


class WaveHeader(ct.Structure):
    _fields_ = [
        ("data", _ptr), ("length", _uint), ("bytes_recorded", _uint),
        ("user", ct.c_size_t), ("flags", _uint), ("loops", _uint),
        ("next", _ptr), ("reserved", ct.c_size_t),
    ]


_winmm.waveOutGetDevCapsW.argtypes = [ct.c_size_t, ct.POINTER(DeviceCaps), _uint]
_winmm.waveOutOpen.argtypes = [
    ct.POINTER(_ptr), _uint, ct.POINTER(WaveFormat), ct.c_size_t, ct.c_size_t, _uint,
]
for _operation in ("waveOutPrepareHeader", "waveOutWrite", "waveOutUnprepareHeader"):
    getattr(_winmm, _operation).argtypes = [_ptr, ct.POINTER(WaveHeader), _uint]
_winmm.waveOutReset.argtypes = [_ptr]
_winmm.waveOutClose.argtypes = [_ptr]


def audio_devices():
    devices = {"Windows default": 0xFFFFFFFF}
    for index in range(_winmm.waveOutGetNumDevs()):
        caps = DeviceCaps()
        if _winmm.waveOutGetDevCapsW(index, ct.byref(caps), ct.sizeof(caps)) == 0:
            name = caps.name
            if name in devices:
                name = f"{name} ({index + 1})"
            devices[name] = index
    return devices


def _check_audio(result):
    if result:
        description = ct.create_unicode_buffer(256)
        _winmm.waveOutGetErrorTextW(result, description, len(description))
        raise RuntimeError(description.value or f"Windows audio error {result}")


class WavePlayer:
    def __init__(self, device, rate):
        self.handle = _ptr()
        self.pending = []
        info = WaveFormat(1, 1, rate, rate * 2, 2, 16, 0)
        _check_audio(_winmm.waveOutOpen(ct.byref(self.handle), device, ct.byref(info), 0, 0, 0))

    def write(self, audio, cancelled):
        while self.pending:
            header, _ = self.pending[0]
            if header.flags & 1:
                self.release(header)
                self.pending.pop(0)
            elif len(self.pending) < 3 or cancelled.wait(0.008):
                break
        if cancelled.is_set():
            return
        buffer = ct.create_string_buffer(audio)
        header = WaveHeader(ct.cast(buffer, _ptr), len(audio))
        _check_audio(_winmm.waveOutPrepareHeader(self.handle, ct.byref(header), ct.sizeof(header)))
        self.pending.append((header, buffer))
        _check_audio(_winmm.waveOutWrite(self.handle, ct.byref(header), ct.sizeof(header)))

    def release(self, header):
        _check_audio(_winmm.waveOutUnprepareHeader(self.handle, ct.byref(header), ct.sizeof(header)))

    def close(self):
        handle = self.handle
        if not handle:
            return
        self.handle = None
        try:
            _winmm.waveOutReset(handle)
        except Exception:
            pass
        for header, _ in self.pending:
            try:
                _winmm.waveOutUnprepareHeader(handle, ct.byref(header), ct.sizeof(header))
            except Exception:
                pass
        self.pending.clear()
        try:
            _winmm.waveOutClose(handle)
        except Exception:
            pass


class AudioRecorder:
    """Write processed mono 16-bit PCM to a WAV file, bounded by max_seconds."""

    def __init__(self, path, rate, max_seconds=600):
        import wave

        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.rate = rate
        self.max_frames = max(1, int(rate * max_seconds))
        self.frames = 0
        self.closed = False
        self.limit_reached = False
        self.error = ""
        self._wave = wave.open(str(self.path), "wb")
        self._wave.setnchannels(1)
        self._wave.setsampwidth(2)
        self._wave.setframerate(rate)

    def write(self, pcm_bytes):
        if self.closed or self.error:
            return
        allowed = (self.max_frames - self.frames) * 2
        if allowed <= 0:
            self.limit_reached = True
            return
        data = pcm_bytes[:allowed]
        try:
            self._wave.writeframes(data)
        except Exception as error:  # disk full or device error must not kill audio
            self.error = str(error)
            self.close()
            return
        self.frames += len(data) // 2
        if self.frames >= self.max_frames:
            self.limit_reached = True

    @property
    def duration(self):
        return self.frames / self.rate if self.rate else 0.0

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self._wave.close()
        except Exception as error:
            if not self.error:
                self.error = str(error)


def receiver_error(log):
    log.seek(0)
    output = log.read().decode("utf-8", errors="replace")
    if any(term in output for term in ("usb_claim_interface", "Failed to open rtlsdr", "Resource busy")):
        return "The dongle is busy or unavailable. Stop playback in SDR++ or SDRTrunk and check the USB connection."
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return lines[-1] if lines else "The receiver stopped without returning data."


def listen(executable, frequency, mode, device, capture, volume, notify,
           squelch=0, quiet_timeout=None, gain=32.8, equalizer=lambda: "Flat", recorder=None,
           max_duration=None, rf_notify=None, rf_fps=lambda: 0, pcm_preview=None, *,
           audio_mix=None, meter_closed_squelch=False):
    modes = {"WFM": "wbfm", "NFM": "fm", "AM": "am",
             "USB": "usb", "LSB": "lsb", "CW": "usb"}
    if mode not in modes:
        raise ValueError(f"Unsupported listening mode: {mode}")
    rate = 32_000 if mode == "WFM" else 24_000
    tuned = frequency - 700 if mode == "CW" else frequency
    demod = None
    if rf_notify is not None:
        try:
            from rf_stream import IQDemodulator
        except ImportError:
            rf_notify(frequency, 0, (), ())  # audio-only fallback
        else:
            demod = IQDemodulator(mode, squelch)
    commands = [str(executable), "-f", str(tuned), "-M", "raw" if demod else modes[mode]]
    if demod:
        commands += ["-s", str(demod.iq_rate)]
    if tuned < 24_000_000:
        commands += ["-E", "direct"]
    if gain is not None:
        commands += ["-g", str(gain)]
    if squelch and demod is None:
        commands += ["-l", str(squelch)]
    commands.append("-")
    analyzer = AudioAnalyzer(rate)
    audio_filter = AudioFilter(rate)
    player = WavePlayer(device, rate)
    leftover = b""
    try:
        with tempfile.TemporaryFile() as log, subprocess.Popen(
            commands, cwd=executable.parent, stdout=subprocess.PIPE, stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ) as demodulator:
            capture.attach(demodulator)
            last_update = 0.0
            next_rf = 0.0
            previous_fps = 0
            last_active = time.monotonic()
            started = last_active
            try:
                while not capture.cancelled.is_set():
                    if max_duration is not None and time.monotonic() - started >= max_duration:
                        break
                    block = demodulator.stdout.read(16_384 if demod else 4096)
                    if not block:
                        if not capture.cancelled.is_set():
                            raise RuntimeError(receiver_error(log))
                        break
                    data = leftover + block
                    unit = 4 if demod else 2
                    end = len(data) - len(data) % unit
                    leftover = data[end:]
                    if not end:
                        continue
                    now = time.monotonic()
                    opened = True
                    if demod:
                        iq = demod.read_iq(data[:end])
                        fps = rf_fps()
                        if fps != previous_fps:
                            next_rf, previous_fps = now, fps
                        if fps and len(iq) >= 512 and now >= next_rf:
                            offsets, powers = demod.spectrum(iq)
                            if rf_notify is not None:
                                rf_notify(tuned, demod.iq_rate, offsets, powers)
                            next_rf += 1 / fps
                            if next_rf <= now:
                                next_rf = now + 1 / fps
                        pcm, opened = demod.audio(iq)
                        raw = array.array("h", pcm.tobytes())
                    else:
                        raw = array.array("h", data[:end])
                    if quiet_timeout is not None and raw:
                        if max(map(abs, raw)) > 120:
                            last_active = now
                        elif now - last_active > quiet_timeout:
                            break
                    if pcm_preview is not None:
                        pcm_preview(raw)
                    eq, level = audio_mix() if audio_mix is not None else (equalizer(), volume())
                    audio = audio_filter.apply(raw, eq, level)
                    encoded = audio.tobytes()
                    if recorder is not None:
                        recorder.write(encoded)
                    player.write(encoded, capture.cancelled)
                    if (opened or meter_closed_squelch) and now - last_update >= 0.10 and raw:
                        notify(analyzer.read(raw, audio))
                        last_update = time.monotonic()
            finally:
                if demodulator.poll() is None:
                    demodulator.terminate()
    finally:
        if recorder is not None:
            recorder.close()
        player.close()


def test_speaker(device, volume):
    """Play a short, gently tapered tone on the selected Windows output."""
    rate = 32_000
    duration = 0.34
    length = round(rate * duration)
    fade = round(rate * 0.025)
    amplitude = 3000 * volume
    tone = array.array("h", (
        int(amplitude * min(1, i / fade, (length - 1 - i) / fade)
            * math.sin(math.tau * 660 * i / rate)) for i in range(length)
    ))
    player = WavePlayer(device, rate)
    try:
        player.write(tone.tobytes(), threading.Event())
        time.sleep(duration + 0.11)
    finally:
        player.close()


def bits(message, start, width):
    return (message >> (112 - start - width)) & ((1 << width) - 1)


def frame_valid(message):
    # Mode S parity detects corrupt radio frames.
    remainder = message
    generator = 0x1FFF409
    while remainder.bit_length() > 24:
        remainder ^= generator << (remainder.bit_length() - 25)
    return remainder == 0


def longitude_zones(latitude):
    if abs(latitude) > 87:
        return 1
    if abs(latitude) == 87:
        return 2
    radians = math.radians(latitude)
    return math.floor(2 * math.pi / math.acos(
        1 - (1 - math.cos(math.pi / 30)) / math.cos(radians) ** 2
    ))


def aircraft_position(even, odd):
    """Resolve an airborne compact-position pair within its valid time window."""
    if abs(even[2] - odd[2]) > 10:
        return None
    y_even, x_even = (value / 131072 for value in even[:2])
    y_odd, x_odd = (value / 131072 for value in odd[:2])
    j = math.floor(59 * y_even - 60 * y_odd + 0.5)
    lat_even = 6 * (j % 60 + y_even)
    lat_odd = (360 / 59) * (j % 59 + y_odd)
    lat_even = lat_even - 360 if lat_even >= 270 else lat_even
    lat_odd = lat_odd - 360 if lat_odd >= 270 else lat_odd
    if abs(lat_even) > 90 or abs(lat_odd) > 90:
        return None
    zones = longitude_zones(lat_even)
    if zones != longitude_zones(lat_odd):
        return None
    use_odd = odd[2] > even[2]
    ni = max(1, zones - use_odd)
    m = math.floor(x_even * (zones - 1) - x_odd * zones + 0.5)
    longitude = (360 / ni) * (m % ni + (x_odd if use_odd else x_even))
    return lat_odd if use_odd else lat_even, ((longitude + 180) % 360) - 180


def aircraft_position_near(frame, odd, reference):
    """Resolve one airborne CPR frame near an approximate receiver location."""
    y, x = (value / 131072 for value in frame[:2])
    lat_ref, lon_ref = reference
    d_lat = 360 / (60 - odd)
    lat_index = math.floor(lat_ref / d_lat) + math.floor(0.5 + lat_ref % d_lat / d_lat - y)
    latitude = d_lat * (lat_index + y)
    if abs(latitude) > 90:
        return None
    d_lon = 360 / max(1, longitude_zones(latitude) - odd)
    lon_index = math.floor(lon_ref / d_lon) + math.floor(0.5 + lon_ref % d_lon / d_lon - x)
    longitude = ((d_lon * (lon_index + x) + 180) % 360) - 180
    return latitude, longitude


def air_distance(first, second):
    lat1, lon1 = map(math.radians, first)
    lat2, lon2 = map(math.radians, second)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 7917.52 * math.asin(min(1, math.sqrt(h)))


@dataclass
class Aircraft:
    address: str
    last_seen: float
    call: str = ""
    altitude: int | None = None
    position: tuple | None = None
    cpr: dict = field(default_factory=dict)
    messages: int = 0
    speed: float | None = None
    heading: float | None = None
    position_seen: float = 0.0
    position_quality: str = ""
    trail: deque = field(default_factory=lambda: deque(maxlen=24))

    def update_position(self, point, quality, now):
        self.position = point
        self.position_quality = quality
        self.position_seen = now
        if not self.trail or now - self.trail[-1][0] >= 3:
            self.trail.append((now, point))

    def snapshot(self):
        return Aircraft(self.address, self.last_seen, self.call, self.altitude, self.position,
                        messages=self.messages, speed=self.speed, heading=self.heading,
                        position_seen=self.position_seen, position_quality=self.position_quality,
                        trail=deque(self.trail, maxlen=24))


def ingest_aircraft(raw, aircraft, now, receiver_position=None):
    match = re.fullmatch(rb"\*([a-fA-F0-9]{28});", raw.strip())
    if not match:
        return False
    frame = int(match.group(1), 16)
    fmt = bits(frame, 0, 5)
    if fmt != 17 and not (fmt == 18 and bits(frame, 5, 3) == 0):
        return False
    if not frame_valid(frame):
        return False
    address = f"{bits(frame, 8, 24):06X}"
    entry = aircraft.setdefault(address, Aircraft(address, now))
    entry.messages += 1
    entry.last_seen = now
    category = bits(frame, 32, 5)
    if 1 <= category <= 4:
        alphabet = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ#####_###############0123456789######"
        entry.call = "".join(alphabet[bits(frame, 40 + 6 * i, 6)] for i in range(8))
        entry.call = entry.call.replace("#", "").replace("_", " ").strip()
    elif category == 19 and bits(frame, 37, 3) in (1, 2):
        east = bits(frame, 46, 10)
        north = bits(frame, 57, 10)
        if east and north:
            scale = 4 if bits(frame, 37, 3) == 2 else 1
            east = (east - 1) * (-scale if bits(frame, 45, 1) else scale)
            north = (north - 1) * (-scale if bits(frame, 56, 1) else scale)
            entry.speed = math.hypot(east, north)
            if entry.speed:
                entry.heading = math.degrees(math.atan2(east, north)) % 360
    elif 9 <= category <= 18 or 20 <= category <= 22:
        if category <= 18:
            altitude = bits(frame, 40, 12)
            if altitude & 0x10:
                entry.altitude = (((altitude >> 1) & 0x7F0) | (altitude & 0xF)) * 25 - 1000
        odd = bits(frame, 53, 1)
        entry.cpr[odd] = (bits(frame, 54, 17), bits(frame, 71, 17), now)
        point = None
        if 0 in entry.cpr and 1 in entry.cpr:
            point = aircraft_position(entry.cpr[0], entry.cpr[1])
        if point:
            entry.update_position(point, "Paired", now)
        elif receiver_position is not None:
            reference = (entry.position if entry.position is not None
                         and now - entry.position_seen < 35 else receiver_position)
            point = aircraft_position_near(entry.cpr[odd], odd, reference)
            if point and air_distance(reference, point) <= (22 if reference is entry.position else 150):
                entry.update_position(point, "Estimated", now)
    return True


def receive_aircraft(executable, capture, notify, receiver_position=None, gain=38.6):
    aircraft = {}
    with tempfile.TemporaryFile() as log, subprocess.Popen(
        [str(executable), "-g", str(gain), "-"],
        cwd=executable.parent, stdout=subprocess.PIPE, stderr=log,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as decoder:
        capture.attach(decoder)
        last_update = 0.0
        try:
            while not capture.cancelled.is_set():
                line = decoder.stdout.readline()
                if not line:
                    if not capture.cancelled.is_set():
                        raise RuntimeError(receiver_error(log))
                    break
                now = time.monotonic()
                if ingest_aircraft(line, aircraft, now, receiver_position) and now - last_update >= 0.35:
                    aircraft = {key: row for key, row in aircraft.items() if now - row.last_seen < 120}
                    rows = [row.snapshot() for row in aircraft.values()]
                    notify(rows)
                    last_update = now
        finally:
            if decoder.poll() is None:
                decoder.terminate()


@dataclass(frozen=True)
class VoiceChannel:
    hz: int
    name: str
    mode: str = "NFM"


def voice_schedule(channels, priority):
    """Check a priority channel between each pair of regular channels."""
    if priority not in channels or len(channels) < 2:
        return list(channels)
    regular = [channel for channel in channels if channel != priority]
    result = []
    for index in range(0, len(regular), 2):
        result.extend([priority, *regular[index:index + 2]])
    return result


class VoiceProbe:
    """Measure RF energy at a channel against adjacent bins before opening audio."""

    SAMPLE_RATE = 1_024_000
    WINDOW_SIZE = 256
    BIN_HZ = SAMPLE_RATE // WINDOW_SIZE
    BIN_CENTER = 24
    CHANNEL_SHIFT = BIN_CENTER * BIN_HZ

    def __init__(self, library):
        with os.add_dll_directory(str(library.parent)):
            self.radio = ct.CDLL(str(library))
        self.device = _ptr()
        self.buffer = (ct.c_ubyte * 32768)()
        self.count = ct.c_int()
        hann = [0.5 - 0.5 * math.cos(2 * math.pi * i / (self.WINDOW_SIZE - 1))
                for i in range(self.WINDOW_SIZE)]
        self.weights = [[window * cmath.exp(-2j * math.pi * bin_id * i / self.WINDOW_SIZE)
                         for i, window in enumerate(hann)]
                        for bin_id in (23, 24, 25, 17, 18, 19, 29, 30, 31)]

    def __enter__(self):
        if self.radio.rtlsdr_open(ct.byref(self.device), 0) != 0:
            raise RuntimeError("The dongle is busy or unavailable. Stop playback in SDR++ or SDRTrunk.")
        try:
            self.configure("rtlsdr_set_sample_rate", self.SAMPLE_RATE)
            self.configure("rtlsdr_set_tuner_gain_mode", 1)
            self.configure("rtlsdr_set_tuner_gain", 328)
        except RuntimeError:
            self.radio.rtlsdr_close(self.device)
            raise
        return self

    def __exit__(self, *_exc):
        self.radio.rtlsdr_close(self.device)

    def configure(self, name, *values):
        if getattr(self.radio, name)(self.device, *values) != 0:
            raise RuntimeError(f"The RTL-SDR could not complete {name}.")

    def read(self):
        self.configure("rtlsdr_read_sync", self.buffer, len(self.buffer), ct.byref(self.count))
        return self.count.value

    def measure(self, hz):
        self.configure("rtlsdr_set_center_freq", hz - self.CHANNEL_SHIFT)
        self.configure("rtlsdr_reset_buffer")
        self.read()
        length = self.read()
        powers = []
        size = 2 * self.WINDOW_SIZE
        for start in range(0, length - size + 1, size * 6):
            samples = [complex(self.buffer[i] - 127.5, self.buffer[i + 1] - 127.5)
                       for i in range(start, start + size, 2)]
            powers.append([abs(sum(weight * sample for weight, sample in zip(kernel, samples))) ** 2
                           for kernel in self.weights])
        if not powers:
            return None
        channel = max(statistics.mean(row[i] for row in powers) for i in range(3))
        floor = statistics.median(statistics.mean(row[i] for row in powers) for i in range(3, 9))
        return 10 * math.log10((1 + channel) / (1 + floor))


def watch_voice(executable, channels, priority, threshold, device, capture, volume, notify_level,
                notify_hit, equalizer=lambda: "Flat", rf_notify=None, rf_fps=lambda: 0):
    schedule = voice_schedule(channels, priority)
    if not schedule:
        return
    position = 0
    probe = VoiceProbe(executable.with_name("rtlsdr.dll"))
    while not capture.cancelled.is_set():
        with probe:
            for _ in range(len(schedule)):
                if capture.cancelled.is_set():
                    return
                channel = schedule[position]
                position = (position + 1) % len(schedule)
                strength = probe.measure(channel.hz)
                if strength is None:
                    continue
                if strength >= threshold:
                    break
            else:
                channel = None
        if channel is not None and not capture.cancelled.is_set():
            notify_hit(channel, strength)
            listen(executable, channel.hz, channel.mode, device, capture, volume,
                   notify_level, quiet_timeout=1.15, equalizer=equalizer,
                   rf_notify=rf_notify, rf_fps=rf_fps)
        else:
            capture.cancelled.wait(0.08)


def receive_sensors(executable, frequency, capture, notify):
    weather_protocols = (8, 10, 11, 12, 18, 20, 32, 34, 40, 41, 52, 54, 55, 69, 73, 74,
                         75, 76, 78, 79, 84, 97, 112, 113, 119, 124, 142, 155, 162, 163)
    commands = [str(executable), "-c", "0", "-d", "0", "-f", f"{frequency:g}M",
                "-F", "json", "-M", "time:iso"]
    for protocol in weather_protocols:
        commands += ["-R", str(protocol)]
    with tempfile.TemporaryFile() as log, subprocess.Popen(
        commands, cwd=executable.parent, stdout=subprocess.PIPE, stderr=log,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as decoder:
        capture.attach(decoder)
        try:
            while not capture.cancelled.is_set():
                line = decoder.stdout.readline()
                if not line:
                    if not capture.cancelled.is_set():
                        raise RuntimeError(receiver_error(log))
                    break
                try:
                    reading = json.loads(line)
                except ValueError:
                    continue
                if isinstance(reading, dict):
                    notify(reading)
        finally:
            if decoder.poll() is None:
                decoder.terminate()
