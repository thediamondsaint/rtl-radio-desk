"""Offline regression tests for Electron's Python scanner and frame protocol."""
import csv
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent
BRIDGE = ROOT / 'electron' / 'radio_bridge.py'
SETTINGS = dict(operation='scan', band='Weather', threshold=8, fps=30, audio=False)


class BandScanTests(unittest.TestCase):
    def test_windows_nan_bin_keeps_adjacent_frequency_alignment(self):
        from radio_scan import parse_power_row, add_power_row
        from band_plan import Band
        row = parse_power_row('2026-12-20, 20:11:05, 98000000, 98100000, 10000, 10, -30, -nan(ind), -20')
        self.assertIsNotNone(row)
        bins = {}
        add_power_row(bins, Band('Custom', 98000000, 98100000, 'WFM', 10000, 5), row)
        self.assertEqual(bins, {98000000: -30, 98020000: -20})

    def test_invalid_cli_request_returns_error_and_no_binary_output(self):
        result = subprocess.run(
            [sys.executable, str(BRIDGE), '--scan', json.dumps(dict(SETTINGS, threshold=True))],
            capture_output=True, timeout=5,
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b'')
        event, = result.stderr.decode().splitlines()
        self.assertTrue(event.startswith('@radio '), event)
        error = json.loads(event[7:])
        self.assertEqual(error['type'], 'error')
        self.assertIn('threshold', error['message'].lower())

    def test_bridge_validation_ignores_noncustom_range_and_mode(self):
        from radio_scan import parse_scan_request

        request = parse_scan_request(json.dumps(dict(SETTINGS, start=[], stop='bad', mode=False)))
        self.assertEqual((request.band.label, request.band.mode), ('Weather', 'NFM'))
        for changes in (
            {'operation': 'listen'}, {'band': 'weather'}, {'threshold': 61},
            {'threshold': float('nan')}, {'fps': 19}, {'audio': 1}, {'extra': 1},
            {'band': 'Custom', 'start': 145_000_000.0, 'stop': 146_000_000, 'mode': 'AM'},
            {'band': 'Custom', 'start': 145_000_000, 'stop': 145_000_001, 'mode': 'AM'},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                parse_scan_request(json.dumps(dict(SETTINGS, **changes)))
        custom = parse_scan_request(json.dumps(dict(SETTINGS, band='Custom',
                                                       start=145_000_000, stop=146_000_000, mode='USB')))
        self.assertEqual((custom.band.start, custom.band.stop, custom.band.mode),
                         (145_000_000, 146_000_000, 'USB'))

    def test_imports_do_not_load_tk_or_legacy_scanner(self):
        result = subprocess.run([sys.executable, '-c', (
            'import sys; import electron.radio_bridge; import radio_scan; '
            'assert not {"tkinter", "_tkinter", "scanner"}.intersection(sys.modules)'
        )], cwd=ROOT, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_positional_playback_accepts_all_legacy_analog_modes(self):
        from electron import radio_bridge

        for mode in ('WFM', 'NFM', 'AM', 'USB', 'LSB', 'CW'):
            with self.subTest(mode=mode), patch.object(radio_bridge, 'play_live') as play:
                radio_bridge.main(['145000000', mode, '30', '0'])
                play.assert_called_once_with(145_000_000, mode, 30, False)

    @staticmethod
    def synthetic(band, *, hit=True):
        frequencies = list(range(band.start, band.stop, 1000))
        powers = [-80.0] * len(frequencies)
        if hit:
            for index, hz in enumerate(frequencies):
                if abs(hz - 162_400_000) <= 4800:
                    powers[index] = -60
        return frequencies, powers

    def test_injected_one_shot_outputs_axis_hits_silent_frame_and_local_csv(self):
        from electron import radio_bridge
        from radio_scan import parse_scan_request, run_scan, save_local_scan

        request = parse_scan_request(json.dumps(SETTINGS))
        events, frames = [], io.BytesIO()
        with tempfile.TemporaryDirectory() as directory:
            run_scan(request, threading.Event(), events.append, lambda p: radio_bridge.write_frame(frames, p),
                     sample=lambda interval: self.synthetic(request.band),
                     save=lambda hits, band: save_local_scan(Path(directory), hits, band))
            path, = Path(directory).glob('*.csv')
            with path.open(newline='', encoding='utf-8') as stream:
                row, = list(csv.DictReader(stream))
            self.assertEqual(row['frequency_hz'], '162400000')
            self.assertIn(path.name, events[-1]['message'])
        self.assertEqual([e['type'] for e in events], ['status', 'axis', 'hits', 'done'])
        self.assertEqual(events[1], {'type': 'axis', 'hz': 162475000, 'span': 200.0, 'mode': 'NFM'})
        hit, = events[2]['hits']
        self.assertEqual(hit, {'hz': 162400000, 'mode': 'NFM', 'strength': 20.0,
                               'name': 'WX-1 162.400 MHz'})
        self.assertEqual(events[2]['sweep'], 1)
        self.assertEqual(len(frames.getvalue()), 4096)
        spectrum = struct.unpack('<1024f', frames.getvalue())
        self.assertEqual(max(spectrum[:512]), -60)
        self.assertEqual(spectrum[512:], (0,) * 512)

    def test_live_sweep_streams_until_cancelled_without_listening_or_saving(self):
        from radio_scan import parse_scan_request, run_scan

        request = parse_scan_request(json.dumps(dict(SETTINGS, operation='sweep')))
        cancelled, events, frames = threading.Event(), [], []

        def sweep():
            yield self.synthetic(request.band)
            yield self.synthetic(request.band, hit=False)
            cancelled.set()
            yield self.synthetic(request.band)

        run_scan(request, cancelled, events.append, frames.append, sweep=sweep)
        hits = [e for e in events if e['type'] == 'hits']
        self.assertEqual([(e['sweep'], len(e['hits'])) for e in hits], [(1, 1), (2, 0)])
        self.assertEqual(len(frames), 2)
        self.assertEqual(sum(e['type'] == 'axis' for e in events), 1)
        self.assertEqual(events[-1]['type'], 'done')

    def test_live_power_groups_segments_and_reaps_cancelled_child(self):
        from electron.radio_bridge import BridgeControl
        from radio_scan import live_spectra, parse_scan_request

        band = parse_scan_request(json.dumps(SETTINGS)).band
        first = '2026-01-01,00:00:00,162375000,162475000,50000,10,-80,-70'
        second = '2026-01-01,00:00:00,162475000,162575000,50000,10,-80,-60'
        script = f'import time; print({first!r}); print({second!r}); print({first!r}, flush=True); time.sleep(5)'
        control = BridgeControl()
        with patch('radio_scan.rtl_power_arguments', return_value=[sys.executable, '-c', script]):
            with control.substream() as session:
                spectra = live_spectra(Path(sys.executable), band, session)
                self.addCleanup(spectra.close)
                self.assertEqual(next(spectra),
                                 ([162375000, 162425000, 162475000, 162525000], [-80, -70, -80, -60]))
                control.stop()
                self.assertEqual(list(spectra), [])
                self.assertIsNotNone(session.process.poll())

    def test_hunt_releases_sweep_before_listening_and_applies_cooldown(self):
        from radio_scan import parse_scan_request, run_scan

        request = parse_scan_request(json.dumps(dict(SETTINGS, operation='hunt')))
        cancelled, events, calls = threading.Event(), [], []

        def sample(interval):
            calls.append(('sample', interval))
            if calls.count(('sample', interval)) == 3:
                cancelled.set()
            return self.synthetic(request.band)

        def listen(signal, dwell):
            calls.append(('listen', signal.hz, dwell))

        with patch.object(cancelled, 'wait', return_value=False):
            run_scan(request, cancelled, events.append, lambda _: None,
                     sample=sample, listen=listen, clock=lambda: 10)
        self.assertEqual(calls, [('sample', 1), ('listen', 162400000, 12), ('sample', 1), ('sample', 1)])
        self.assertEqual(sum(e['type'] == 'axis' for e in events), 2)
        self.assertEqual(events[-1]['type'], 'done')

    def test_hunt_ends_after_bounded_consecutive_empty_sweeps(self):
        from radio_scan import parse_scan_request, run_scan

        request = parse_scan_request(json.dumps(dict(SETTINGS, operation='hunt')))
        cancelled, events = threading.Event(), []
        with patch.object(cancelled, 'wait', return_value=False):
            run_scan(request, cancelled, events.append, lambda _: None,
                     sample=lambda _: self.synthetic(request.band, hit=False))
        self.assertLessEqual(sum(e['type'] == 'hits' for e in events), 10)
        self.assertIn('no signals', events[-1]['message'].lower())

    def test_stop_and_eof_cancel_active_tuner(self):
        from electron.radio_bridge import BridgeControl, stop_on_input

        for command in (b'stop', b''):
            with self.subTest(command=command):
                control = BridgeControl()
                read_fd, write_fd = os.pipe()
                stopper = threading.Thread(target=stop_on_input, args=(read_fd, control.stop), daemon=True)
                with control.substream() as session:
                    stopper.start()
                    try:
                        if command:
                            os.write(write_fd, b'status\nst')
                            os.write(write_fd, b'op')
                        else:
                            os.close(write_fd)
                            write_fd = None
                        self.assertTrue(session.cancelled.wait(2))
                        self.assertTrue(control.cancelled.is_set())
                    finally:
                        if write_fd is not None:
                            os.close(write_fd)
                        stopper.join(2)
                        os.close(read_fd)


if __name__ == '__main__':
    unittest.main()
