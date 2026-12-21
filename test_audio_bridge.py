"""Headless Audio Monitor IPC regressions; never open a tuner or audio endpoint."""
import array
import json
import math
import subprocess
import tempfile
import unittest
import wave
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import receiver
from audio_monitor import FILTER_GAINS
from electron import radio_bridge as bridge


LISTEN = ['98500000', 'WFM', '20', '1']
SETTINGS = dict(device=None, gain=None, squelch=24, volume=0.5, muted=False, eq=[0] * 8)


def command(kind, **data):
    return json.dumps(dict(type=kind, **data)).encode() + b'\n'


def events(stderr):
    return [json.loads(line.removeprefix('@radio ')) for line in stderr.getvalue().splitlines()]


class AudioBridgeTests(unittest.TestCase):
    def test_live_loads_dsp_before_reading_the_control_pipe(self):
        import sys
        from importlib.util import find_spec
        if not find_spec('numpy') or not find_spec('scipy'):
            self.skipTest('Optional live DSP dependencies are absent')
        script = """
import sys,time
from electron import radio_bridge as bridge
original = bridge.BridgeControl.start_input_monitor
def start(self, *args):
    original(self, *args)
    time.sleep(.15)
bridge.BridgeControl.start_input_monitor = start
def fake_listen(*args, **kwargs):
    import rf_stream
    print('DSP ready', flush=True)
if sys.argv[1] == 'listen':
    bridge.listen = fake_listen
    bridge.play_live(98500000, 'WFM', 30, False)
else:
    from types import SimpleNamespace
    bridge.run_scan = fake_listen
    bridge.play_scan(SimpleNamespace(operation='hunt', band=None))
"""
        for mode in ('listen', 'hunt'):
            with self.subTest(mode=mode), subprocess.Popen([sys.executable, '-u', '-c', script, mode],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
                try:
                    child.wait(timeout=8)  # keep the pipe open, as Electron does
                except subprocess.TimeoutExpired:
                    child.kill()
                    self.fail('DSP import stalled while the control pipe was open')
                stdout, stderr = child.communicate()
                self.assertEqual(child.returncode, 0, stderr)
                self.assertIn(b'DSP ready', stdout)

    def test_extended_positional_settings_are_forwarded(self):
        with patch.object(bridge, 'play_live') as play:
            bridge.main(LISTEN + [json.dumps(SETTINGS)])
        args = play.call_args.args
        self.assertEqual(args[:4], (98_500_000, 'WFM', 20, True))
        self.assertEqual((args[4].device, args[4].gain, args[4].squelch), (0xFFFFFFFF, None, 24))
        self.assertEqual((args[4].volume, args[4].muted, args[4].eq), (0.5, False, (0,) * 8))

    def test_extended_settings_reject_malformed_values_before_playback(self):
        cases = [dict(SETTINGS, **overrides) for overrides in (
            {'device': True}, {'device': -1}, {'device': 0x100000000}, {'device': 0.2},
            {'gain': 'auto'}, {'gain': float('nan')}, {'squelch': None}, {'squelch': -1},
            {'volume': True}, {'volume': 1.01}, {'volume': float('inf')}, {'muted': 0},
            {'eq': [0] * 7}, {'eq': [0] * 7 + [12.1]}, {'eq': [False] * 8}, {'path': 'bad.wav'},
        )]
        raw = [json.dumps(case) for case in [*cases, [], {k: v for k, v in SETTINGS.items() if k != 'eq'}]]
        raw.extend((' ' * 8192 + json.dumps(SETTINGS), json.dumps(SETTINGS)[:-1] + ',"gain":0}'))
        with patch.object(bridge, 'play_live') as play:
            for payload in raw:
                with self.subTest(payload=payload[:100]), self.assertRaises(ValueError):
                    bridge.main(LISTEN + [payload])
        play.assert_not_called()

    def test_device_mode_returns_bounded_json_and_shared_presets(self):
        devices = {'Windows default': 0xFFFFFFFF, 'Prüfung': 4,
                   **{f'Test {i}': i + 5 for i in range(500)}}
        with patch.object(receiver, 'audio_devices', return_value=devices), redirect_stdout(StringIO()) as out:
            bridge.main(['--audio-devices'])
        payload = json.loads(out.getvalue())
        self.assertLess(len(out.getvalue()), 32_768)
        self.assertEqual(payload['devices'][:2], [{'id': 0xFFFFFFFF, 'name': 'Windows default'},
                                                  {'id': 4, 'name': 'Prüfung'}])
        self.assertEqual(payload['presets'], [{'name': name, 'gains': list(gains)}
                                              for name, gains in FILTER_GAINS.items()])

    def test_speaker_mode_validates_and_plays_without_stdout(self):
        with patch.object(receiver, 'test_speaker') as play, redirect_stdout(StringIO()) as out:
            for device in (None, 0xFFFFFFFF, 4):
                bridge.main(['--speaker-test', json.dumps({'device': device, 'volume': 0.25})])
                play.assert_called_once_with(0xFFFFFFFF if device is None else device, 0.25)
                play.reset_mock()
            for invalid in ({'device': None, 'volume': '1'}, {'device': -1, 'volume': 1},
                            {'device': None, 'volume': 1, 'hz': 1000}):
                with self.assertRaises(ValueError):
                    bridge.main(['--speaker-test', json.dumps(invalid)])
            play.assert_not_called()
        self.assertEqual(out.getvalue(), '')

    def test_input_discards_entire_overlong_line_and_accepts_fragmented_commands(self):
        received = []
        stopped = Mock()
        chunks = [b' ' * 4096, b' ' * 4096, b'stop\n{"type":',
                  b'"record","enabled":true}\r\nstop\n{"type":"ignored"}\n']
        with patch.object(bridge.os, 'read', side_effect=chunks):
            bridge.stop_on_input(0, stopped, received.append)
        stopped.assert_called_once_with()
        self.assertEqual(received, [b'{"type":"record","enabled":true}'])

    def test_recording_close_removes_empty_wav_and_rejects_late_start(self):
        monitor = bridge.ManualAudio(144_000_000, 'NFM', True, bridge.ListenSettings())
        with tempfile.TemporaryDirectory() as temp, redirect_stderr(StringIO()) as stderr, \
                patch.object(bridge.radio_profile, 'DATA_HOME', Path(temp)):
            monitor.command(command('record', enabled=True))
            self.assertEqual(len(list(Path(temp).rglob('*.wav'))), 1)
            monitor.close()
            monitor.command(command('record', enabled=True))
            self.assertEqual(list(Path(temp).rglob('*.wav')), [])
        self.assertEqual([event['active'] for event in events(stderr)], [True, False])

    def test_recording_errors_are_nonfatal(self):
        monitor = bridge.ManualAudio(144_000_000, 'NFM', True, bridge.ListenSettings())
        with tempfile.TemporaryDirectory() as temp, redirect_stderr(StringIO()) as stderr, \
                patch.object(bridge.radio_profile, 'DATA_HOME', Path(temp)):
            with patch.object(receiver, 'AudioRecorder', side_effect=PermissionError('denied')):
                monitor.command(command('record', enabled=True))
            monitor.command(command('record', enabled=True))
            with patch.object(wave.Wave_write, 'writeframes', side_effect=OSError('disk full')):
                monitor.write(bytes(512))
            monitor.close()
            self.assertEqual(list(Path(temp).rglob('*.wav')), [])
        statuses = events(stderr)
        self.assertEqual([event['active'] for event in statuses], [False, True, False])
        self.assertIn('denied', statuses[0]['message'])
        self.assertIn('disk full', statuses[-1]['message'])

    def test_bad_controls_do_not_change_mix_or_accept_paths(self):
        monitor = bridge.ManualAudio(144_000_000, 'NFM', True, bridge.ListenSettings())
        with redirect_stderr(StringIO()) as stderr:
            monitor.command(command('audio', volume=0.2, muted=False, eq=[0] * 8))
            monitor.command(command('audio', volume=0.9, muted=0, eq=[0] * 8))
            monitor.command(command('record', enabled=True, path='external.wav'))
        self.assertEqual(monitor.mix(), ((0,) * 8, 0.2))
        self.assertEqual([event['type'] for event in events(stderr)], ['error', 'error'])

    def test_manual_stream_updates_dsp_and_records_processed_pcm_without_retune(self):
        rate = 32_000
        pcm = array.array('h', (round(4000 * math.sin(math.tau * 1000 * i / rate)) for i in range(512)))
        written = []
        stderr, frames = StringIO(), BytesIO()
        control_hook = None

        class FakeDemod:
            iq_rate = 256_000
            def __init__(self, mode, squelch):
                self.config = (mode, squelch)
                self.block = 0

            def read_iq(self, data):
                return data

            def spectrum(self, _):
                return (), bridge.SILENCE

            def audio(self, _):
                transitions = (
                    command('record', enabled=True),
                    command('audio', volume=0.25, muted=True, eq=[0] * 8),
                    command('audio', volume=0.25, muted=False, eq=[0] * 8),
                    command('audio', volume=0.25, muted=False, eq=[0] * 4 + [12] + [0] * 3),
                    command('record', enabled=False),
                )
                assert control_hook is not None
                control_hook(transitions[self.block].strip())
                self.block += 1
                return pcm, True

        def fake_input(_self, handle=None):
            nonlocal control_hook
            control_hook = handle

        class FakeTuner:
            stdout = BytesIO(bytes(16384 * 5))

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                self.stdout.close()

            def poll(self):
                return 0

        settings = bridge.listen_settings(json.dumps(dict(SETTINGS, device=3)))
        with tempfile.TemporaryDirectory() as temp, redirect_stderr(stderr), \
                patch.object(bridge.radio_profile, 'DATA_HOME', Path(temp)), \
                patch.object(bridge, 'resolve_rtl_power', return_value=Path(temp) / 'rtl_power.exe'), \
                patch.object(bridge.radio_profile, 'read_profile', return_value={}), \
                patch.object(bridge.BridgeControl, 'start_input_monitor', fake_input), \
                patch.object(bridge.sys, 'stdout', SimpleNamespace(buffer=frames)), \
                patch('rf_stream.IQDemodulator', side_effect=FakeDemod) as demod, \
                patch.object(receiver, 'WavePlayer') as player:
            # The actual DSP/recording path runs with synthetic IQ and a fake WinMM sink.
            player.return_value.write.side_effect = lambda data, _: written.append(data)
            tuner = Mock(return_value=FakeTuner())
            clock = iter(i * 0.12 for i in range(100))
            with patch.object(receiver, 'subprocess', SimpleNamespace(
                        Popen=tuner, PIPE=subprocess.PIPE,
                        CREATE_NO_WINDOW=subprocess.CREATE_NO_WINDOW)), \
                    patch.object(receiver, 'time', SimpleNamespace(monotonic=lambda: next(clock))), \
                    self.assertRaisesRegex(RuntimeError, 'stopped without returning data'):
                bridge.play_live(98_500_000, 'WFM', 20, True, settings)
            tuner.assert_called_once()
            self.assertNotIn('-g', tuner.call_args.args[0])
            recordings = list((Path(temp) / 'Scans' / 'Recordings').glob('*.wav'))
            self.assertEqual(len(recordings), 1)
            with wave.open(str(recordings[0]), 'rb') as recording:
                self.assertEqual((recording.getnchannels(), recording.getsampwidth(), recording.getframerate()),
                                 (1, 2, rate))
                self.assertEqual(recording.readframes(recording.getnframes()), b''.join(written[:4]))
        player.assert_called_once_with(3, rate)
        demod.assert_called_once_with('WFM', 24)
        self.assertEqual(len(frames.getvalue()), 5 * bridge.FRAME.size)
        self.assertEqual(len(written), 5)
        self.assertEqual(written[1], bytes(len(written[1])))
        self.assertEqual(array.array('h', written[2]), array.array('h', (int(x * 0.25) for x in pcm)))
        self.assertGreater(max(array.array('h', written[3])), max(array.array('h', written[2])))
        audio = [event for event in events(stderr) if event['type'] == 'audio']
        self.assertGreaterEqual(len(audio), 3)
        self.assertTrue(all(event['rate'] == rate for event in audio))
        self.assertTrue(all(len(event['bands']) == 8 and len(event['columns']) == 48 for event in audio))
        self.assertTrue(any(event['outputPeak'] == -96 and event['peak'] > -96 for event in audio))
        self.assertEqual([event['active'] for event in events(stderr) if event['type'] == 'recording'],
                         [True, False])


if __name__ == '__main__':
    unittest.main()
