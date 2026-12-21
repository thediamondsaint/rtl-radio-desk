"""Electron rtl_433 environmental-sensor sidecar: newline-delimited @radio JSON on stderr.

Tk-free companion to scanner.py's sensor receiver. It resolves the newest
rtl_433.exe exactly like scanner.py's Scanner.sensors, streams raw rtl_433 JSON
readings through receiver.receive_sensors, and republishes each recognised
reading (plus a stable 'latest' list) to Electron over stderr. Nothing is ever
written to stdout.
"""
import json
import math
import os
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import radio_profile


MAX_CONTROL_BYTES = 4096
LATEST_LIMIT = 100

# Field name -> unit, in scanner.py Scanner.show_sensor order. The summary and
# the 'values' map use exactly these names, units and formatting.
MEASUREMENTS = (
    ("temperature_C", " °C"),
    ("temperature_F", " °F"),
    ("humidity", "% RH"),
    ("pressure_hPa", " hPa"),
    ("wind_avg_km_h", " km/h wind"),
    ("rain_mm", " mm rain"),
    ("moisture", "% moisture"),
)


@dataclass(frozen=True)
class SensorSettings:
    source: str
    frequency_hz: int
    fps: int


def json_object(raw):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON field")
        return result

    if len(raw) > MAX_CONTROL_BYTES:
        raise ValueError("Sensor JSON is too long")
    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError) as error:
        raise ValueError("Invalid sensor JSON") from error
    if not isinstance(value, dict):
        raise ValueError("Expected a sensor JSON object")
    return value


def require_fields(value, *fields):
    if value.keys() != set(fields):
        raise ValueError("Expected fields: " + ", ".join(fields))


def integer(value, name, low, high):
    # type() is int rejects bool and every float, including NaN and infinities.
    if type(value) is int and low <= value <= high:
        return value
    raise ValueError(f"Invalid {name}")


def parse_sensors(raw):
    value = json_object(raw)
    require_fields(value, "source", "frequency_hz", "fps")
    if value["source"] not in ("live", "demo"):
        raise ValueError("Invalid sensor source")
    return SensorSettings(value["source"],
                          integer(value["frequency_hz"], "frequency", 500_000, 1_766_000_000),
                          integer(value["fps"], "frame rate", 1, 10))


def emit(event):
    line = "@radio " + json.dumps(event, allow_nan=False, separators=(",", ":")) + "\n"
    sys.stderr.write(line)
    sys.stderr.flush()


def stop_on_input(fd, stop):
    """Return on a 'stop' line or EOF, always releasing the stream via stop()."""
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
                    if not discarding and pending.strip() == b"stop":
                        return
                    pending = b""
                    discarding = False
            if not discarding and pending.strip() == b"stop":
                return  # legacy senders can stop without a newline or EOF
    except OSError:
        pass  # stdin or the event pipe was closed
    finally:
        stop()


class Capture:
    """Cancellation handle plus at most one decoder child, mirroring receiver.Capture."""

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
            except OSError:
                pass


def sensor_key(reading):
    model = reading.get("model", "Sensor")
    ident = str(reading.get("id", reading.get("channel", "\u2014")))
    return model, ident


def sensor_values(reading):
    return {name: reading[name] for name, _ in MEASUREMENTS
            if isinstance(reading.get(name), (int, float))}


def summary(values):
    return " \u00b7 ".join(f"{values[name]:g}{unit}" for name, unit in MEASUREMENTS if name in values)


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


class SensorStore:
    """Newest record per (model, id-or-channel) key, exposed newest-first, capped."""

    def __init__(self):
        self._records = {}
        self._seq = 0

    def update(self, key, record):
        self._seq += 1
        record = dict(record)
        record["_seq"] = self._seq
        self._records[key] = record

    def latest(self):
        records = sorted(self._records.values(), key=lambda record: record["_seq"], reverse=True)
        return [{"label": record["label"], "time": record["time"], "summary": record["summary"],
                 "values": record["values"]} for record in records[:LATEST_LIMIT]]


def publish(store, reading):
    """Emit one sensor event; readings without a recognised measurement are ignored."""
    if not isinstance(reading, dict):
        return
    values = sensor_values(reading)
    if not values:
        return
    model, ident = sensor_key(reading)
    stamp = reading.get("time") if isinstance(reading.get("time"), str) else None
    record = {"label": f"{model} \u00b7 {ident}", "time": stamp or now_iso(),
              "summary": summary(values), "values": values}
    store.update((model, ident), record)
    emit({"type": "sensor", "reading": reading, "label": record["label"],
          "time": record["time"], "latest": store.latest()})


def load_receiver():
    import receiver
    return receiver


def run_live(settings, capture):
    receiver = load_receiver()
    executables = sorted((radio_profile.DATA_HOME / "rtl_433").glob("native*/**/rtl_433.exe"))
    if not executables:
        raise RuntimeError("Install rtl_433 with: python setup_tools.py sensors")
    emit({"type": "status",
          "message": f"Listening for environmental sensors on {settings.frequency_hz / 1e6:g} MHz."})
    store = SensorStore()
    # receiver.receive_sensors formats its frequency argument as MHz ("-f <n>M").
    receiver.receive_sensors(executables[-1], settings.frequency_hz / 1e6, capture,
                             lambda reading: publish(store, reading))


# (model, key, value, base readings). The third element names id vs channel so
# both key shapes are exercised without a dongle.
DEMO_SENSORS = (
    ("Acurite-Tower", "id", 1234, {"temperature_C": 21.5, "humidity": 44}),
    ("Oregon-THGR122N", "id", 291,
     {"temperature_C": 18.0, "temperature_F": 64.4, "humidity": 55}),
    ("Bresser-3in1", "channel", 3,
     {"temperature_C": 15.2, "wind_avg_km_h": 12.0, "rain_mm": 0.4, "pressure_hPa": 1013.2}),
)


def demo_readings(step, stamp):
    """Deterministic synthetic readings; values vary with a step counter, never randomness."""
    readings = []
    for model, key, ident, base in DEMO_SENSORS:
        reading = {"model": model, key: ident, "time": stamp}
        for name, value in base.items():
            wobble = (step % 12 - 6) * (0.3 if name.startswith("temperature") else 0.05)
            reading[name] = round(value + wobble, 2)
        readings.append(reading)
    return readings


def run_demo(settings, capture):
    store = SensorStore()
    interval = 1.0 / settings.fps
    emit({"type": "status",
          "message": f"Demo sensor stream on {settings.frequency_hz / 1e6:g} MHz."})
    step = 0
    while not capture.cancelled.is_set():
        for reading in demo_readings(step, now_iso()):
            if capture.cancelled.is_set():
                break
            publish(store, reading)
        step += 1
        if capture.cancelled.wait(interval):
            break


def install_signal_handler(capture):
    def handler(_signum, _frame):
        capture.stop()

    try:
        signal.signal(signal.SIGTERM, handler)
    except (ValueError, AttributeError, OSError):
        pass  # not on the main thread, or SIGTERM is unavailable


def run(settings):
    capture = Capture()
    install_signal_handler(capture)
    threading.Thread(target=stop_on_input, args=(sys.stdin.fileno(), capture.stop),
                     daemon=True).start()
    try:
        if settings.source == "live":
            run_live(settings, capture)
        else:
            run_demo(settings, capture)
    finally:
        capture.stop()
    emit({"type": "done", "message": "Sensor stream stopped."})


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[0] != "--sensors":
        raise ValueError("Expected one JSON argument after --sensors")
    run(parse_sensors(args[1]))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        emit({"type": "error", "message": str(error)})
        sys.exit(1)
