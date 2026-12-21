"""Opt-in Windows tuner smoke: isolated recordings and scan data; no user writes."""
import array
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from radio_profile import read_profile
from radio_scan import resolve_rtl_power


def run(args, env, scenario):
    cmd = [sys.executable, '-u', str(ROOT / 'electron/radio_bridge.py'), *args]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env, cwd=ROOT) as p:
        events, frames = queue.Queue(), [0]
        def read_frames():
            while block := p.stdout.read(4096):
                if len(block) == 4096:
                    frames[0] += 1
        def read_events():
            for line in p.stderr:
                if line.startswith(b'@radio '):
                    events.put(json.loads(line[7:]))
        workers = [threading.Thread(target=fn, daemon=True) for fn in (read_frames, read_events)]
        for worker in workers:
            worker.start()
        def until(predicate, seconds=15):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                try:
                    event = events.get(timeout=.2)
                except queue.Empty:
                    if p.poll() is not None:
                        break
                    continue
                if event['type'] == 'error':
                    raise RuntimeError(event['message'])
                if predicate(event):
                    return event
            raise RuntimeError('Timed out waiting for a receiver event')
        def send(**command):
            p.stdin.write(json.dumps(command).encode() + b'\n'); p.stdin.flush()
        try:
            scenario(until, send, frames)
        finally:
            if p.poll() is None:
                try:
                    p.stdin.write(b'stop\n'); p.stdin.flush()
                except BrokenPipeError:
                    pass
            try:
                p.wait(timeout=6)
            except subprocess.TimeoutExpired:
                subprocess.run(['taskkill.exe', '/PID', str(p.pid), '/T', '/F'], capture_output=True)
                p.wait(timeout=4)
                raise
            for worker in workers:
                worker.join(timeout=2)
    assert p.returncode == 0, p.returncode
    return frames[0]


def main():
    scratch = os.environ.get('TMPDIR')
    executable = resolve_rtl_power(read_profile()).resolve()
    with tempfile.TemporaryDirectory(dir=scratch if scratch and Path(scratch).is_dir() else None) as temp:
        env = dict(os.environ, RTL_POWER_EXE=str(executable), RADIO_DESK_HOME=temp)
        mix = dict(device=None, gain=32.8, squelch=0, volume=.03, muted=False, eq=[0]*8)
        def audio(until, send, frames):
            event = until(lambda e: e['type']=='audio' and e['outputPeak']>-80)
            assert event['rate']==32000 and frames[0]>0
            send(type='record', enabled=True)
            until(lambda e: e['type']=='recording' and e['active'])
            time.sleep(.55)
            send(type='audio', volume=.03, muted=True, eq=[-6,-3,0,2,4,4,2,-2])
            until(lambda e: e['type']=='audio' and e['peak']>-80 and e['outputPeak']==-96)
            send(type='record', enabled=False)
            until(lambda e: e['type']=='recording' and not e['active'] and e['message'].startswith('Saved '))
        frames = run(['98500000','WFM','30','1',json.dumps(mix)],env,audio)
        wav, = Path(temp).rglob('*.wav')
        with wave.open(str(wav),'rb') as f:
            samples = array.array('h', f.readframes(f.getnframes()))
            assert f.getframerate()==32000 and len(samples)>4000 and max(map(abs,samples))>0
        print('Live FM: RF frames, nonzero audio, mute/EQ command, WAV readback, and Stop passed.',frames)
        settings = dict(band='Custom',threshold=5,start=98_000_000,stop=99_000_000,mode='WFM',fps=20,audio=False)
        def scan(until, _send, _frames):
            until(lambda e:e['type']=='hits')
            until(lambda e:e['type']=='done')
        assert run(['--scan',json.dumps(dict(settings,operation='scan'))],env,scan)>0
        assert list(Path(temp).rglob('*.csv'))
        def sweep(until, _send, _frames):
            until(lambda e:e['type']=='hits' and e['sweep']>=2)
        assert run(['--scan',json.dumps(dict(settings,operation='sweep'))],env,sweep)>=2
        print('Live scan CSV, two sweep frames, and receiver reuse passed.')
        def hunt(until, _send, frames):
            axis = until(lambda e:e['type']=='axis' and e['span']==256, seconds=20)
            assert axis['mode']=='WFM'
            before = frames[0]
            deadline = time.monotonic() + 3
            while frames[0]<=before+3 and time.monotonic()<deadline:
                time.sleep(.05)
            assert frames[0]>before+3
        run(['--scan',json.dumps(dict(settings,operation='hunt',threshold=.5))],env,hunt)
        print('Live Smart Hunt switched from sweeping to tuned RF and stopped cleanly.')

if __name__ == '__main__':
    main()
