"""Electron's private RTL-SDR sidecar. Stdout is fixed-size binary frames only."""
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    import numpy as np
    import rf_stream  # check the shared IQ/DSP dependency before opening hardware
    import radio_profile
    import receiver
    import scanner

    hz, mode, fps, audio = sys.argv[1:]
    hz, fps = int(hz), int(fps)
    if not 500_000 <= hz <= 1_766_000_000 or mode not in ("WFM", "NFM", "AM") or fps not in (10, 20, 30, 60):
        raise ValueError("Invalid receiver settings")
    scanner.configure_paths(radio_profile.read_profile())
    capture = receiver.Capture()
    waveform = np.zeros(512, dtype="<f4")
    audio_device = receiver.audio_devices()["Windows default"]

    def stop_on_input():
        try:
            # Stop on EOF or the one supported command. Raw reads do not lock sys.stdin at interpreter exit.
            os.read(sys.stdin.fileno(), 16)
        finally:
            capture.stop()

    def preview(raw):
        values = np.frombuffer(raw, dtype="<i2")[-512:]
        waveform.fill(0)
        waveform[:len(values)] = values / 32768.0

    def publish(_center, rate, _offsets, powers):
        if not rate:
            raise RuntimeError("NumPy and SciPy are needed for live RF")
        frame = np.asarray(powers, dtype="<f4").tobytes() + waveform.tobytes()
        sys.stdout.buffer.write(frame)
        sys.stdout.buffer.flush()

    threading.Thread(target=stop_on_input, daemon=True).start()
    try:
        receiver.listen(scanner.RTL_POWER.with_name("rtl_fm.exe"), hz, mode, audio_device,
                        capture, lambda: .65 if audio == "1" else 0.0, lambda _: None,
                        rf_notify=publish, rf_fps=lambda: fps, pcm_preview=preview)
    finally:
        capture.stop()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
