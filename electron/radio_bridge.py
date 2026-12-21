"""Electron RTL-SDR sidecar: fixed binary stdout, optional @radio JSON on stderr."""
import json
import math
import os
import struct
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from itertools import islice
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import radio_profile
from audio_monitor import BAND_CENTERS, FILTER_GAINS, GAIN_LIMIT
from radio_scan import (FRAME_BINS, MODES, live_spectra, parse_scan_request,
                        resolve_rtl_power, rtl_spectrum, run_scan, save_local_scan)


FRAME = struct.Struct(f"<{2 * FRAME_BINS}f")
SILENCE = (0.0,) * FRAME_BINS
MAX_CONTROL_BYTES = 4096
DEFAULT_DEVICE = 0xFFFFFFFF
EVENT_LOCK = threading.Lock()


@dataclass(frozen=True)
class ListenSettings:
    device: int = DEFAULT_DEVICE
    gain: float | None = 32.8
    squelch: float = 0
    volume: float = 0.65
    muted: bool = False
    eq: tuple = FILTER_GAINS["Flat"]


def json_object(raw):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON field")
        return result

    if len(raw) > MAX_CONTROL_BYTES:
        raise ValueError("Audio JSON is too long")
    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError) as error:
        raise ValueError("Invalid audio JSON") from error
    if not isinstance(value, dict):
        raise ValueError("Expected an audio JSON object")
    return value


def require_fields(value, *fields):
    if value.keys() != set(fields):
        raise ValueError("Expected fields: " + ", ".join(fields))


def number(value, name, low=-math.inf, high=math.inf):
    try:
        if type(value) in (int, float) and low <= value <= high and math.isfinite(value):
            return value
    except OverflowError:
        pass
    raise ValueError(f"Invalid {name}")


def device_id(value):
    if value is None:
        return DEFAULT_DEVICE
    if type(value) is not int or not 0 <= value <= DEFAULT_DEVICE:
        raise ValueError("Invalid audio device")
    return value


def boolean(value, name):
    if type(value) is not bool:
        raise ValueError(f"Invalid {name}")
    return value


def mix_settings(value):
    eq = value["eq"]
    if not isinstance(eq, list) or len(eq) != len(BAND_CENTERS):
        raise ValueError("Expected eight EQ gains")
    return (number(value["volume"], "volume", 0, 1), boolean(value["muted"], "muted"),
            tuple(number(db, "EQ gain", -GAIN_LIMIT, GAIN_LIMIT) for db in eq))


def listen_settings(raw):
    value = json_object(raw)
    require_fields(value, "device", "gain", "squelch", "volume", "muted", "eq")
    gain = value["gain"]
    return ListenSettings(device_id(value["device"]), None if gain is None else number(gain, "gain"),
                          number(value["squelch"], "squelch", 0), *mix_settings(value))


def list_audio_devices():
    import receiver

    devices = [{"id": index, "name": name[:64]}
               for name, index in islice(receiver.audio_devices().items(), 64)]
    presets = [{"name": name, "gains": gains} for name, gains in FILTER_GAINS.items()]
    print(json.dumps({"devices": devices, "presets": presets}, separators=(",", ":")), flush=True)


def speaker_test(raw):
    import receiver

    value = json_object(raw)
    require_fields(value, "device", "volume")
    receiver.test_speaker(device_id(value["device"]), number(value["volume"], "volume", 0, 1))


def write_frame(stream, powers, waveform=SILENCE):
    stream.write(FRAME.pack(*powers, *waveform))
    stream.flush()


def emit(event):
    line = "@radio " + json.dumps(event, allow_nan=False, separators=(",", ":")) + "\n"
    with EVENT_LOCK:
        sys.stderr.write(line)
        sys.stderr.flush()


def stop_on_input(fd, stop, handle=None):
    """Raw reads allow the daemon thread to be left blocked on normal exit."""
    pending = b""
    discarding = False
    try:
        while chunk := os.read(fd, MAX_CONTROL_BYTES):
            parts = chunk.split(b"\n")
            for index, part in enumerate(parts):
                if not discarding:
                    if len(pending) + len(part) <= MAX_CONTROL_BYTES:
                        pending += part
                    else:
                        pending = b""
                        discarding = True
                if index != len(parts) - 1:
                    if not discarding:
                        line = pending.strip()
                        if line == b"stop":
                            return
                        if line and handle is not None:
                            handle(line)
                    pending = b""
                    discarding = False
            if not discarding and pending.strip() == b"stop":
                return  # legacy senders can stop without a newline or EOF
    except OSError:
        pass  # stdin or the event pipe was closed
    finally:
        stop()


def audio_event(reading):
    emit({"type": "audio", "peak": reading.peak_db, "outputPeak": reading.output_db,
          "rms": reading.rms_db, "bands": reading.bands, "columns": reading.columns,
          "rate": reading.sample_rate})


class ManualAudio:
    """One listen stream's mix and optional post-processing WAV sink."""
    def __init__(self, hz, mode, audio, settings):
        self.hz, self.mode, self.audio = hz, mode, audio
        self.settings = settings
        self.controls = (settings.volume, settings.muted, settings.eq)
        self.lock = threading.Lock()
        self.recorder = None
        self.closed = False

    def mix(self):
        volume, muted, eq = self.controls
        return eq, volume if self.audio and not muted else 0.0

    def command(self, line):
        try:
            value = json_object(line)
            if value.get("type") == "audio":
                require_fields(value, "type", "volume", "muted", "eq")
                self.controls = mix_settings(value)
            elif value.get("type") == "record":
                require_fields(value, "type", "enabled")
                self.set_recording(boolean(value["enabled"], "enabled"))
            else:
                raise ValueError("Unknown audio command")
        except ValueError as error:
            emit({"type": "error", "message": str(error)})

    @staticmethod
    def recording_status(active, message):
        emit({"type": "recording", "active": active, "message": message})

    def set_recording(self, enabled):
        import receiver

        with self.lock:
            if self.closed:
                return
            if enabled and self.recorder is None:
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                name = f"{self.hz / 1e6:.6f}MHz_{self.mode}_{stamp}_{uuid4().hex[:8]}.wav"
                path = radio_profile.DATA_HOME / "Scans" / "Recordings" / name
                try:
                    self.recorder = receiver.AudioRecorder(path, 32_000 if self.mode == "WFM" else 24_000)
                except OSError as error:
                    self.recording_status(False, f"Could not start recording: {error}"[:300])
                else:
                    self.recording_status(True, f"Recording · {name}")
            elif not enabled and self.recorder is not None:
                self.finish_recording()

    def finish_recording(self):
        """Finalize and report one recording; caller owns self.lock."""
        recorder, self.recorder = self.recorder, None
        if recorder is None:
            return
        recorder.close()
        error = recorder.error
        if not recorder.frames:
            try:
                recorder.path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                error = error or str(cleanup_error)
        if error:
            message = f"Recording failed: {error}"[:300]
        elif not recorder.frames:
            message = "No audio recorded."
        else:
            message = f"Saved {recorder.path.name}"
            if recorder.limit_reached:
                message += " (time limit reached)"
        self.recording_status(False, message)

    def write(self, pcm):
        with self.lock:
            if self.recorder is not None:
                self.recorder.write(pcm)
                if self.recorder.error or self.recorder.limit_reached:
                    self.finish_recording()

    def close(self):
        with self.lock:
            self.closed = True
            self.finish_recording()


class TunerSession:
    """A cancellable rtl_fm or live rtl_power child for one substream."""
    def __init__(self):
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.process = None

    def attach(self, process):
        with self.lock:
            self.process = process
            if self.cancelled.is_set() and process.poll() is None:
                process.terminate()

    def stop(self):
        with self.lock:
            if self.cancelled.is_set():
                return
            self.cancelled.set()
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()
        # The owning subprocess context reaps the process before switching.


class BridgeControl:
    def __init__(self):
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.active = None

    def stop(self):
        with self.lock:
            self.cancelled.set()
            if self.active is not None:
                self.active.stop()

    @contextmanager
    def substream(self):
        session = TunerSession()
        with self.lock:
            if self.active is not None:
                raise RuntimeError("Receiver is already in use")
            self.active = session
            if self.cancelled.is_set():
                session.stop()
        try:
            yield session
        finally:
            with self.lock:
                self.active = None

    def start_input_monitor(self, handle=None):
        threading.Thread(target=stop_on_input, args=(sys.stdin.fileno(), self.stop, handle), daemon=True).start()


def listen(executable, hz, mode, fps, audio, session, *, dwell=None, monitor=None):
    import numpy as np
    import rf_stream  # check the shared IQ/DSP dependencies before opening hardware
    import receiver

    if session.cancelled.is_set():
        return
    waveform = np.zeros(FRAME_BINS, dtype="<f4")
    audio_device = monitor.settings.device if monitor is not None else DEFAULT_DEVICE

    def preview(raw):
        values = np.frombuffer(raw, dtype="<i2")[-FRAME_BINS:]
        waveform.fill(0)
        waveform[:len(values)] = values / 32768.0

    def publish(_center, rate, _offsets, powers):
        if not rate:
            raise RuntimeError("NumPy and SciPy are needed for live RF")
        write_frame(sys.stdout.buffer, powers, waveform)

    # receiver.listen checks dwell between reads. The watchdog also bounds a stalled read.
    watchdog = threading.Timer(dwell + 0.5, session.stop) if dwell is not None else None
    if watchdog is not None:
        watchdog.start()
    options = {} if monitor is None else dict(squelch=monitor.settings.squelch,
                                              gain=monitor.settings.gain, audio_mix=monitor.mix,
                                              recorder=monitor, meter_closed_squelch=True)
    try:
        receiver.listen(executable, hz, mode, audio_device, session,
                        lambda: .65 if audio else 0.0, audio_event if monitor is not None else lambda _: None,
                        quiet_timeout=1.5 if dwell is not None else None, max_duration=dwell,
                        rf_notify=publish, rf_fps=lambda: fps, pcm_preview=preview, **options)
    finally:
        if watchdog is not None:
            watchdog.cancel()
            watchdog.join()


def play_live(hz, mode, fps, audio, settings=ListenSettings()):
    # Import native extensions before a Windows CRT read blocks on the control pipe.
    import rf_stream
    import receiver

    executable = resolve_rtl_power(radio_profile.read_profile()).with_name("rtl_fm.exe")
    control = BridgeControl()
    monitor = ManualAudio(hz, mode, audio, settings)
    control.start_input_monitor(monitor.command)
    try:
        with control.substream() as session:
            listen(executable, hz, mode, fps, audio, session, monitor=monitor)
    finally:
        monitor.close()  # also covers failures before the receiver owns the recorder


def play_scan(request):
    if request.operation == 'hunt':
        # Smart Hunt can open an audio substream after the pipe reader starts.
        import rf_stream
        import receiver

    executable = resolve_rtl_power(radio_profile.read_profile())
    control = BridgeControl()
    control.start_input_monitor()

    def sweep():
        with control.substream() as session:
            yield from live_spectra(executable, request.band, session)

    def watch(signal, dwell):
        with control.substream() as session:
            if session.cancelled.is_set():
                return
            emit({"type": "axis", "hz": signal.hz, "span": 256 if signal.mode == "WFM" else 240,
                  "mode": signal.mode})
            listen(executable.with_name("rtl_fm.exe"), signal.hz, signal.mode,
                   request.fps, request.audio, session, dwell=dwell)

    run_scan(request, control.cancelled, emit, lambda powers: write_frame(sys.stdout.buffer, powers),
             sample=lambda interval: rtl_spectrum(executable, request.band, control.cancelled, interval),
             sweep=sweep, listen=watch,
             save=lambda hits, band: save_local_scan(radio_profile.DATA_HOME / "Scans", hits, band))


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] == "--audio-devices":
        if len(args) != 1:
            raise ValueError("--audio-devices takes no arguments")
        list_audio_devices()
        return
    if args and args[0] == "--speaker-test":
        if len(args) != 2:
            raise ValueError("Expected one JSON argument after --speaker-test")
        speaker_test(args[1])
        return
    if args and args[0] == "--scan":
        if len(args) != 2:
            raise ValueError("Expected one JSON argument after --scan")
        play_scan(parse_scan_request(args[1]))
        return
    if len(args) not in (4, 5):
        raise ValueError("Expected receiver frequency, mode, frame rate, audio and optional audio settings")
    hz, mode, fps, audio = args[:4]
    hz, fps = int(hz), int(fps)
    if not 500_000 <= hz <= 1_766_000_000 or mode not in MODES or fps not in (10, 20, 30, 60):
        raise ValueError("Invalid receiver settings")
    settings = (listen_settings(args[4]),) if len(args) == 5 else ()
    play_live(hz, mode, fps, audio == "1", *settings)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        if sys.argv[1:2] in (["--scan"], ["--audio-devices"], ["--speaker-test"]) or len(sys.argv) == 6:
            emit({"type": "error", "message": str(error)})
        else:
            print(str(error), file=sys.stderr)
        sys.exit(1)
