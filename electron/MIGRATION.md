# Electron migration and Tkinter retirement

Electron is the front end for new work, but the Tkinter launcher stays available until the missing features and their hardware paths are checked. Retiring the Tkinter UI does not mean deleting Python: keep hardware, DSP, decoding and file formats in a headless backend.

| Area | Electron status | Remaining before Tkinter retirement |
| --- | --- | --- |
| Tuning, RF spectrum, waterfall, PCM waveform | Available; analog receive and visual refresh | Verify additional modes on real hardware; port tuning step, audio device selection and presets |
| Band scanner | Categories, custom bounds, quick tune, scan, live sweep, smart hunt; offline UI tests | Hardware check; scan-history browsing, comparisons and auto threshold |
| Audio monitor | Spectrum, waterfall, PCM waveform, input/output meters, tuning steps, eight-band EQ with presets, gain, squelch, device selection, test tone and WAV controls | Verify live device changes, EQ, and WAV recording on hardware |
| Nearby FM | ZIP/radius, cached directory with distance, WFM tuning; desktop IPC + hosted message | Directory refresh against live providers; last-scan correlation |
| Saved channels | List, filter, tune, save favorite, rename, delete, export SDR++ JSON; existing files reused in place | Verify against a real personal library before retiring the legacy browser |
| Aircraft radar | **Ported** (polar plot, trails, table, demo + live stream) | Hardware verification of live reception |
| Public safety | Existing analog watch bank and SDRTrunk integration | Bank management, hold/priority, activity history and clear digital channel handoff |
| Sensors | **Ported** (decoder, newest-per-sensor log, demo + live stream) | Hardware verification of live decoding |
| Setup and distribution | `Start Radio Desk.cmd` and offline demo available | First-run checks, installer/driver guidance and Verify button, packaging once parity is reached |

## Retirement gate

- Test every receiver action first against an offline fixture, then with the right hardware; verify Stop/retune/reload release the single tuner.
- Verify existing profiles, channel data, favorites, scan results, and recordings are readable without copying them into the repository or public site.
- Prove desktop startup and all Electron tests on a Python install without Tk. Leave archival docs and project history intact; remove the Tkinter launcher and UI only after the gates pass.

`npm test` runs the transport and scan model tests. From `electron/`, `npm exec -- electron ./e2e-scan.cjs` exercises the real desktop app with synthetic radio frames and no USB dongle.
