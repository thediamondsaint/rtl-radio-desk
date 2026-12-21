"""Offline regression tests for the Electron ADS-B radar stream.

These tests never open real hardware: the live path is exercised with a patched
receiver and a stand-in decoder process, and demo mode is fully synthetic.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / 'electron' / 'aircraft_stream.py'

import receiver
from electron import aircraft_stream as stream


CENTER = (39.5, -98.35)
LIVE = dict(source='live', gain=None, latitude=CENTER[0], longitude=CENTER[1], radius_miles=60, fps=5)
DEMO = dict(source='demo', gain=38.6, latitude=CENTER[0], longitude=CENTER[1], radius_miles=60, fps=10)


def make_plane(address, position=None, **fields):
    values = dict(call='', altitude=None, speed=None, heading=None, position_quality='',
                  messages=1, last_seen=0.0, trail=())
    values.update(fields)
    return SimpleNamespace(address=address, position=position, call=values['call'],
                           altitude=values['altitude'], speed=values['speed'],
                           heading=values['heading'], position_quality=values['position_quality'],
                           messages=values['messages'], last_seen=values['last_seen'],
                           trail=deque(values['trail'], maxlen=stream.TRAIL_MAX))


def parse(**overrides):
    return stream.parse_radar_request(json.dumps({**DEMO, **overrides}))


class RadarRequestTests(unittest.TestCase):
    def test_accepts_valid_live_and_demo(self):
        live = stream.parse_radar_request(json.dumps(LIVE))
        self.assertEqual((live.source, live.gain, live.latitude, live.longitude, live.radius_miles, live.fps),
                         ('live', None, CENTER[0], CENTER[1], 60.0, 5))
        demo = stream.parse_radar_request(json.dumps(dict(DEMO, latitude=None, longitude=None)))
        self.assertEqual(demo.source, 'demo')
        self.assertIsNone(demo.latitude)
        self.assertIsNone(demo.longitude)

    def test_rejects_malformed_settings(self):
        payloads = [
            {**DEMO, 'extra': 1},                                  # unknown key
            {k: v for k, v in DEMO.items() if k != 'fps'},         # missing field
            {**DEMO, 'source': 'radio'},                           # bad source
            {**DEMO, 'source': 3},
            {**DEMO, 'gain': True},                                # bool is not a number
            {**DEMO, 'gain': 'auto'},
            {**DEMO, 'gain': -1},
            {**DEMO, 'gain': 101},
            {**DEMO, 'latitude': 91},
            {**DEMO, 'longitude': 181},
            {**DEMO, 'latitude': 10, 'longitude': None},           # partial coordinate
            {**DEMO, 'radius_miles': 0},
            {**DEMO, 'radius_miles': 151},
            {**DEMO, 'fps': 0},
            {**DEMO, 'fps': 11},
            {**DEMO, 'fps': 1.5},
            {**DEMO, 'fps': True},
            [],
            'not json',
        ]
        for payload in payloads:
            raw = payload if isinstance(payload, str) else json.dumps(payload)
            with self.subTest(payload=raw[:80]), self.assertRaises(ValueError):
                stream.parse_radar_request(raw)
        with self.assertRaises(ValueError):
            stream.parse_radar_request(None) if not isinstance(None, str) else None

    def test_rejects_non_json_constants_and_duplicate_keys(self):
        tail = '"latitude":null,"longitude":null,"radius_miles":60,"fps":5'
        for token in ('NaN', 'Infinity', '-Infinity'):
            raw = '{"source":"demo","gain":' + token + ',' + tail + '}'
            with self.subTest(token=token), self.assertRaises(ValueError):
                stream.parse_radar_request(raw)
        with self.assertRaises(ValueError):
            stream.parse_radar_request('{"source":"demo","source":"live",' + tail + '}')


class SnapshotTests(unittest.TestCase):
    def test_positionless_listed_and_out_of_radius_positioned_dropped(self):
        near = make_plane('A00001', stream.offset_point(CENTER, 0, 10))
        far = make_plane('A00002', stream.offset_point(CENTER, 0, 90))
        unknown = make_plane('A00003', None)
        records = stream.snapshot_planes([near, far, unknown], 100.0, CENTER, 60)
        self.assertEqual([r['address'] for r in records], ['A00001', 'A00003'])
        blank = records[1]
        self.assertIsNone(blank['position'])
        self.assertIsNone(blank['miles'])
        self.assertEqual(blank['trail'], [])
        self.assertEqual(set(blank), set(stream.PLANE_FIELDS))

    def test_orders_by_miles_then_address(self):
        planes = [make_plane('ZZZZZZ', stream.offset_point(CENTER, 0, 40)),
                  make_plane('AAAAAA', stream.offset_point(CENTER, 90, 40)),
                  make_plane('MMMMMM', stream.offset_point(CENTER, 0, 5))]
        records = stream.snapshot_planes(planes, 100.0, CENTER, 60)
        self.assertEqual([r['address'] for r in records], ['MMMMMM', 'AAAAAA', 'ZZZZZZ'])
        miles = [r['miles'] for r in records]
        self.assertEqual(miles, sorted(miles))

    def test_trail_drops_old_and_far_points_and_keeps_last_twelve(self):
        now = 1000.0
        near = stream.offset_point(CENTER, 0, 5)
        far = stream.offset_point(CENTER, 0, 90)
        trail = [(now - step, near) for step in range(15)]        # 15 fresh, in-radius points
        trail.append((now - 200.0, near))                         # older than 90 s
        trail.append((now - 1.0, far))                            # outside the radius
        plane = make_plane('A00001', near, trail=trail)
        record = stream.snapshot_planes([plane], now, CENTER, 60)[0]
        self.assertEqual(len(record['trail']), 12)
        self.assertTrue(all(isinstance(point, list) and len(point) == 2 for point in record['trail']))
        self.assertNotIn([round(far[0], 6), round(far[1], 6)], record['trail'])

    def test_record_fields_and_seconds_since_seen(self):
        now = 500.0
        point = stream.offset_point(CENTER, 45, 12)
        plane = make_plane('AB12CD', point, call='TEST123', altitude=35000, speed=412.34,
                           heading=88.8, position_quality='Paired', messages=7, last_seen=498.5)
        record = stream.snapshot_planes([plane], now, CENTER, 60)[0]
        self.assertEqual(record['address'], 'AB12CD')
        self.assertEqual(record['call'], 'TEST123')
        self.assertEqual(record['altitude_ft'], 35000)
        self.assertEqual(record['speed_kt'], 412.3)
        self.assertEqual(record['heading_deg'], 88.8)
        self.assertEqual(record['position_quality'], 'Paired')
        self.assertEqual(record['messages'], 7)
        self.assertEqual(record['seconds_since_seen'], 1.5)
        self.assertAlmostEqual(record['miles'], 12.0, delta=0.2)


class DemoFeedTests(unittest.TestCase):
    def test_snapshot_wellformed_sorted_and_within_radius(self):
        request = parse()
        feed = stream.DemoFeed(request, start=1000.0)
        records = stream.snapshot_planes(feed.planes(1000.0), 1000.0, feed.center, request.radius_miles)
        self.assertEqual(len(records), stream.DEMO_COUNT)
        self.assertEqual(len({r['address'] for r in records}), stream.DEMO_COUNT)
        miles = [r['miles'] for r in records]
        self.assertEqual(miles, sorted(miles))
        for record in records:
            self.assertEqual(set(record), set(stream.PLANE_FIELDS))
            self.assertIsNotNone(record['position'])
            self.assertLessEqual(record['miles'], request.radius_miles + 1e-6)
            self.assertIsInstance(record['trail'], list)

    def test_moves_with_constant_speed_and_accumulates_trails(self):
        request = parse()
        feed = stream.DemoFeed(request, start=1000.0)
        samples = [stream.snapshot_planes(feed.planes(1000.0 + step), 1000.0 + step,
                                          feed.center, request.radius_miles) for step in (0, 2, 4, 6, 8)]
        positions = [{r['address']: r['position'] for r in sample} for sample in samples]
        addresses = set(positions[0])
        self.assertTrue(all(set(frame) == addresses for frame in positions))
        for address in addresses:
            points = [frame[address] for frame in positions]
            for earlier, later in zip(points, points[1:]):
                self.assertNotEqual(earlier, later)               # keeps moving
            chords = [stream.air_distance(points[i], points[i + 1]) for i in range(len(points) - 1)]
            self.assertTrue(all(chord > 0 for chord in chords))
            self.assertAlmostEqual(chords[0], chords[1], delta=max(0.05, chords[0] * 0.2))
            traveled = [sum(chords[:index]) for index in range(1, len(chords) + 1)]
            self.assertEqual(traveled, sorted(traveled))          # strictly increasing path length
        for record in samples[-1]:
            self.assertGreaterEqual(len(record['trail']), 2)      # trails build up over time

    def test_deterministic_and_falls_back_to_default_center(self):
        request = parse(latitude=None, longitude=None)
        first = stream.DemoFeed(request, start=1000.0)
        second = stream.DemoFeed(request, start=1000.0)
        self.assertEqual(first.center, stream.DEFAULT_CENTER)
        left = stream.snapshot_planes(first.planes(1030.0), 1030.0, first.center, request.radius_miles)
        right = stream.snapshot_planes(second.planes(1030.0), 1030.0, second.center, request.radius_miles)
        self.assertEqual([r['address'] for r in left], [r['address'] for r in right])
        self.assertEqual([r['position'] for r in left], [r['position'] for r in right])


class CliTests(unittest.TestCase):
    def run_stream(self, payload, aircraft_wanted=2, timeout=15):
        child = subprocess.Popen([sys.executable, str(SCRIPT), '--radar', payload],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, cwd=ROOT)
        collected = []

        def reader():
            for line in iter(child.stderr.readline, ''):
                collected.append(line)

        watcher = threading.Thread(target=reader, daemon=True)
        watcher.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if sum('"type":"aircraft"' in line for line in collected) >= aircraft_wanted:
                break
            time.sleep(0.02)
        child.stdin.write('stop\n')
        child.stdin.flush()
        try:
            child.stdin.close()
        except OSError:
            pass
        code = child.wait(timeout=timeout)
        watcher.join(2)
        stdout = child.stdout.read()
        child.stdout.close()
        child.stderr.close()
        return code, collected, stdout

    @staticmethod
    def events(lines):
        return [json.loads(line[len('@radio '):]) for line in lines if line.startswith('@radio ')]

    def test_import_needs_no_tk_or_hardware_module(self):
        result = subprocess.run([sys.executable, '-c', (
            'import sys; import electron.aircraft_stream; '
            'print(("tkinter" in sys.modules), ("receiver" in sys.modules))'
        )], cwd=ROOT, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'False False')

    def test_invalid_settings_exit_nonzero_with_error_only_on_stderr(self):
        for payload in ('{"source":"live"}', 'not json',
                        '{"source":"demo","source":"live","gain":null,"latitude":null,'
                        '"longitude":null,"radius_miles":60,"fps":5}'):
            with self.subTest(payload=payload[:60]):
                result = subprocess.run([sys.executable, str(SCRIPT), '--radar', payload],
                                        capture_output=True, text=True, timeout=15, cwd=ROOT)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, '')
                events = self.events(result.stderr.splitlines())
                self.assertEqual(events[-1]['type'], 'error')

    def test_demo_streams_wellformed_planes_then_stops(self):
        code, lines, stdout = self.run_stream(json.dumps(DEMO))
        self.assertEqual(code, 0)
        self.assertEqual(stdout, '')                             # never writes to stdout
        events = self.events(lines)
        self.assertEqual(events[0]['type'], 'status')
        self.assertEqual(events[-1]['type'], 'done')
        center = next(event for event in events if event['type'] == 'center')
        self.assertEqual(set(center), {'type', 'latitude', 'longitude', 'radius_miles'})
        self.assertEqual(center['radius_miles'], DEMO['radius_miles'])
        snapshots = [event for event in events if event['type'] == 'aircraft']
        self.assertGreaterEqual(len(snapshots), 2)
        for snapshot in snapshots:
            self.assertEqual(len(snapshot['planes']), stream.DEMO_COUNT)
            for plane in snapshot['planes']:
                self.assertEqual(set(plane), set(stream.PLANE_FIELDS))
                self.assertLessEqual(plane['miles'], DEMO['radius_miles'] + 1e-6)
                self.assertIsNotNone(plane['position'])

    def test_live_missing_rtl_adsb_reports_error(self):
        with tempfile.TemporaryDirectory() as home:
            env = {key: value for key, value in os.environ.items() if key != 'RTL_POWER_EXE'}
            env['RADIO_DESK_HOME'] = home
            result = subprocess.run([sys.executable, str(SCRIPT), '--radar', json.dumps(LIVE)],
                                    capture_output=True, text=True, timeout=15, env=env, cwd=ROOT)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '')
        events = self.events(result.stderr.splitlines())
        self.assertEqual(events[-1]['type'], 'error')
        self.assertIn('rtl_adsb', events[-1]['message'])

    def test_stdin_stop_terminates_and_reaps_decoder(self):
        holder = {}

        def standin(executable, capture, notify, receiver_position=None, gain=38.6):
            decoder = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
            holder['decoder'] = decoder
            capture.attach(decoder)
            while not capture.cancelled.wait(0.05):
                pass

        request = stream.parse_radar_request(json.dumps(LIVE))
        read_fd, write_fd = os.pipe()
        finished, events = threading.Event(), []

        def run():
            try:
                stream.run_radar(request, control_fd=read_fd)
            finally:
                finished.set()

        try:
            with patch.object(receiver, 'receive_aircraft', side_effect=standin), \
                    patch.object(stream, 'resolve_adsb', return_value=Path(sys.executable)), \
                    patch.object(stream.radio_profile, 'read_profile', return_value={}), \
                    patch.object(stream, 'emit', side_effect=events.append):
                thread = threading.Thread(target=run, daemon=True)
                thread.start()
                deadline = time.monotonic() + 5
                while 'decoder' not in holder and time.monotonic() < deadline:
                    time.sleep(0.02)
                decoder = holder.get('decoder')
                self.assertIsNotNone(decoder, 'stand-in decoder never started')
                self.assertIsNone(decoder.poll())
                os.write(write_fd, b'stop\n')
                self.assertTrue(finished.wait(5), 'stream did not stop promptly')
                thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertIsNotNone(decoder.poll(), 'decoder was not reaped')
        finally:
            os.close(write_fd)
            os.close(read_fd)
        self.assertTrue(any(event.get('type') == 'done' for event in events))


if __name__ == '__main__':
    unittest.main()
