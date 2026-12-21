"""Offline regressions for the Electron rtl_433 sensor stream; never open a dongle."""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from electron import sensor_stream as stream


ROOT = Path(__file__).resolve().parent


def events(stderr):
    return [json.loads(line.removeprefix("@radio ")) for line in stderr.getvalue().splitlines()]


class OneTickEvent(threading.Event):
    def wait(self, timeout=None):
        self.set()
        return True


class OneTick:
    """Cancellation handle that stops after a single demo pass."""

    def __init__(self):
        self.cancelled = OneTickEvent()


class ValidationTests(unittest.TestCase):
    def parse(self, payload):
        return stream.parse_sensors(json.dumps(payload))

    def test_accepts_in_range_requests(self):
        for source in ("live", "demo"):
            for hz, fps in ((500_000, 1), (433_920_000, 5), (1_766_000_000, 10)):
                with self.subTest(source=source, hz=hz, fps=fps):
                    settings = self.parse({"source": source, "frequency_hz": hz, "fps": fps})
                    self.assertEqual((settings.source, settings.frequency_hz, settings.fps),
                                     (source, hz, fps))

    def test_rejects_malformed_requests(self):
        bad = [
            {"source": "live", "frequency_hz": 433_920_000},                    # missing fps
            {"source": "live", "frequency_hz": 433_920_000, "fps": 1, "gain": 2},  # unknown key
            {"source": "fm", "frequency_hz": 433_920_000, "fps": 1},            # bad source
            {"source": "live", "frequency_hz": 499_999, "fps": 1},              # below range
            {"source": "live", "frequency_hz": 1_766_000_001, "fps": 1},        # above range
            {"source": "live", "frequency_hz": 433.92, "fps": 1},               # not an integer
            {"source": "live", "frequency_hz": "433920000", "fps": 1},          # string
            {"source": "live", "frequency_hz": True, "fps": 1},                 # bool
            {"source": "live", "frequency_hz": float("nan"), "fps": 1},         # non-finite
            {"source": "live", "frequency_hz": float("inf"), "fps": 1},         # non-finite
            {"source": "live", "frequency_hz": 433_920_000, "fps": 0},          # fps too low
            {"source": "live", "frequency_hz": 433_920_000, "fps": 11},         # fps too high
            {"source": "live", "frequency_hz": 433_920_000, "fps": 1.0},        # float fps
        ]
        for payload in bad:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.parse(payload)
        for raw in ("[]", "17", "not json", '{"source":"live","frequency_hz":1,"fps":1,}',
                    '{"source":"live","frequency_hz":1,"frequency_hz":2,"fps":1}',
                    '{"source":"live","frequency_hz":1,"fps":1}'.ljust(4100)):
            with self.subTest(raw=raw[:60]), self.assertRaises(ValueError):
                stream.parse_sensors(raw)


class SummaryTests(unittest.TestCase):
    def test_single_and_multi_unit_summaries(self):
        self.assertEqual(stream.summary(stream.sensor_values({"temperature_C": 21.5, "humidity": 44})),
                         "21.5 \u00b0C \u00b7 44% RH")
        self.assertEqual(stream.summary(stream.sensor_values(
            {"temperature_C": 21.5, "temperature_F": 70.7, "humidity": 44})),
            "21.5 \u00b0C \u00b7 70.7 \u00b0F \u00b7 44% RH")
        self.assertEqual(stream.summary(stream.sensor_values(
            {"wind_avg_km_h": 12, "rain_mm": 0.4, "pressure_hPa": 1013.2, "moisture": 48})),
            "1013.2 hPa \u00b7 12 km/h wind \u00b7 0.4 mm rain \u00b7 48% moisture")

    def test_readings_without_a_recognised_measurement_are_ignored(self):
        store = stream.SensorStore()
        with redirect_stderr(StringIO()) as stderr:
            stream.publish(store, {"model": "X", "id": 1, "rssi": -12.3, "battery_ok": 1})
            stream.publish(store, {"model": "X", "id": 1})
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(store.latest(), [])


class StoreTests(unittest.TestCase):
    def publish(self, store, model, ident_key, ident, **values):
        reading = {"model": model, ident_key: ident, "time": "2026-12-20T00:00:00", **values}
        stream.publish(store, reading)

    def test_keeps_newest_per_key_newest_first(self):
        store = stream.SensorStore()
        with redirect_stderr(StringIO()) as stderr:
            self.publish(store, "A", "id", 1, temperature_C=20.0)
            self.publish(store, "B", "id", 2, temperature_C=30.0)
            self.publish(store, "A", "id", 1, temperature_C=21.5)  # updates A, A becomes newest
        latest = store.latest()
        self.assertEqual([entry["label"] for entry in latest], ["A \u00b7 1", "B \u00b7 2"])
        self.assertEqual(latest[0]["values"], {"temperature_C": 21.5})
        self.assertEqual(latest[0]["summary"], "21.5 \u00b0C")
        # Each event carries the full, correctly ordered latest list.
        self.assertEqual([entry["label"] for entry in events(stderr)[-1]["latest"]],
                         ["A \u00b7 1", "B \u00b7 2"])

    def test_channel_is_used_when_id_is_absent(self):
        store = stream.SensorStore()
        with redirect_stderr(StringIO()) as stderr:
            self.publish(store, "Bresser-3in1", "channel", 3, rain_mm=0.4)
        self.assertEqual(store.latest()[0]["label"], "Bresser-3in1 \u00b7 3")
        self.assertEqual(json.loads(stderr.getvalue().splitlines()[0].removeprefix("@radio "))["label"],
                         "Bresser-3in1 \u00b7 3")

    def test_latest_is_capped_at_one_hundred_newest_first(self):
        store = stream.SensorStore()
        with redirect_stderr(StringIO()):
            for index in range(101):
                self.publish(store, "Sensor", "id", index, temperature_C=float(index))
        latest = store.latest()
        self.assertEqual(len(latest), 100)
        self.assertEqual(latest[0]["label"], "Sensor \u00b7 100")   # newest first
        self.assertNotIn("Sensor \u00b7 0", [entry["label"] for entry in latest])


class StopTests(unittest.TestCase):
    def spawn_sleeper(self):
        return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def test_stop_line_reaps_a_stand_in_decoder(self):
        capture = stream.Capture()
        child = self.spawn_sleeper()
        try:
            capture.attach(child)
            self.assertIsNone(child.poll())
            with patch.object(stream.os, "read", side_effect=[b"stop\n"]):
                stream.stop_on_input(0, capture.stop)
            self.assertIsNotNone(child.poll(), "decoder was not terminated")
        finally:
            if child.poll() is None:
                child.kill()

    def test_eof_also_reaps_a_stand_in_decoder(self):
        capture = stream.Capture()
        child = self.spawn_sleeper()
        try:
            capture.attach(child)
            with patch.object(stream.os, "read", side_effect=[b""]):
                stream.stop_on_input(0, capture.stop)
            self.assertIsNotNone(child.poll(), "decoder was not terminated on EOF")
        finally:
            if child.poll() is None:
                child.kill()


class LiveTests(unittest.TestCase):
    def test_missing_rtl_433_reports_the_install_hint(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(stream.radio_profile, "DATA_HOME", Path(temp)), \
                patch.object(stream, "load_receiver",
                             return_value=SimpleNamespace(receive_sensors=lambda *a: None)), \
                redirect_stderr(StringIO()):
            with self.assertRaisesRegex(RuntimeError, "setup_tools.py sensors"):
                stream.run_live(stream.SensorSettings("live", 433_920_000, 1), stream.Capture())

    def test_live_streams_through_the_newest_rtl_433_in_mhz(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "rtl_433"
            for name in ("a", "b"):
                exe = root / "native" / name / "rtl_433.exe"
                exe.parent.mkdir(parents=True)
                exe.write_text("")
            calls = {}
            fake = SimpleNamespace(receive_sensors=lambda exe, freq, capture, notify: calls.update(
                exe=exe, freq=freq, notify=notify))
            with patch.object(stream.radio_profile, "DATA_HOME", Path(temp)), \
                    patch.object(stream, "load_receiver", return_value=fake), \
                    redirect_stderr(StringIO()) as stderr:
                stream.run_live(stream.SensorSettings("live", 915_000_000, 1), stream.Capture())
            self.assertEqual(calls["exe"], root / "native" / "b" / "rtl_433.exe")
            self.assertEqual(calls["freq"], 915.0)  # receive_sensors formats MHz
            # The notify callback republishes a reading as a sensor event.
            with redirect_stderr(stderr):
                calls["notify"]({"model": "Acurite-Tower", "id": 1234, "temperature_C": 21.5,
                                 "humidity": 44, "time": "2026-12-20T00:00:00"})
            self.assertEqual([event["type"] for event in events(stderr)], ["status", "sensor"])


class DemoTests(unittest.TestCase):
    def test_demo_readings_are_deterministic_and_vary_by_step(self):
        self.assertEqual(stream.demo_readings(0, "T"), stream.demo_readings(0, "T"))
        self.assertNotEqual(stream.demo_readings(0, "T"), stream.demo_readings(1, "T"))

    def test_demo_emits_well_formed_sensor_events_without_stdout(self):
        with redirect_stderr(StringIO()) as stderr, redirect_stdout(StringIO()) as out:
            stream.run_demo(stream.SensorSettings("demo", 433_920_000, 10), OneTick())
        self.assertEqual(out.getvalue(), "")
        found = events(stderr)
        self.assertEqual(found[0]["type"], "status")
        sensors = [event for event in found if event["type"] == "sensor"]
        self.assertEqual(len(sensors), len(stream.DEMO_SENSORS))
        self.assertFalse([event for event in found if event["type"] == "error"])
        for event in sensors:
            self.assertEqual(set(event), {"type", "reading", "label", "time", "latest"})
            self.assertIsInstance(event["reading"], dict)
            self.assertIn(" \u00b7 ", event["label"])
            self.assertIsInstance(event["time"], str)
            self.assertTrue(event["latest"])
            for entry in event["latest"]:
                self.assertEqual(set(entry), {"label", "time", "summary", "values"})
                self.assertTrue(entry["summary"])


class CliTests(unittest.TestCase):
    def run_stream(self, payload, *, stop=True):
        script = str(ROOT / "electron" / "sensor_stream.py")
        child = subprocess.Popen([sys.executable, "-u", script, "--sensors", payload],
                                 cwd=str(ROOT), stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert child.stdin is not None and child.stderr is not None
        first = child.stderr.readline()
        if stop:
            child.stdin.write(b"stop\n")
            child.stdin.flush()
        try:
            child.stdin.close()
        except OSError:
            pass
        out, rest = child.communicate(timeout=15)
        return child.returncode, first, out, rest

    def test_demo_cli_emits_records_then_stops_cleanly(self):
        code, first, out, rest = self.run_stream(
            json.dumps({"source": "demo", "frequency_hz": 433_920_000, "fps": 10}))
        self.assertEqual(code, 0, rest)
        self.assertEqual(out, b"")  # nothing on stdout, ever
        lines = (first + rest).decode().splitlines()
        self.assertTrue(all(line.startswith("@radio ") for line in lines), lines)
        found = [json.loads(line.removeprefix("@radio ")) for line in lines]
        self.assertEqual(found[-1]["type"], "done")
        self.assertTrue(any(event["type"] == "sensor" for event in found))

    def test_bad_cli_input_errors_on_stderr_and_exits_nonzero(self):
        for payload in ("{}", '{"source":"live","frequency_hz":1,"fps":1}', "so not json"):
            with self.subTest(payload=payload):
                script = str(ROOT / "electron" / "sensor_stream.py")
                child = subprocess.run([sys.executable, script, "--sensors", payload],
                                       cwd=str(ROOT), capture_output=True, timeout=15)
                self.assertNotEqual(child.returncode, 0)
                self.assertEqual(child.stdout, b"")
                self.assertEqual(child.stderr.count(b"@radio "), 1)
                self.assertEqual(json.loads(child.stderr.decode().removeprefix("@radio "))["type"],
                                 "error")


if __name__ == "__main__":
    unittest.main()
