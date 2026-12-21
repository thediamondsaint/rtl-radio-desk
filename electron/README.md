# Radio Desk · Electron foundation

A Windows desktop app built with web UI technologies while keeping the RTL-SDR backend local. It runs alongside the Tkinter project, not as a replacement for it yet. Only one app can actively use the USB tuner at a time.

## Run

```powershell
cd electron
npm ci
npm start
```

Select **RTL-SDR · live**, enter a frequency, choose an analog mode (WFM, NFM, AM, USB, LSB, or CW), and click the play button. **Play audio** routes audio to the Windows default device; the waveform is measured before volume. Python on `PATH` must have NumPy/SciPy (`python -m pip install numpy scipy`) and the existing Radio Desk RTL-SDR setup. Set `RADIO_DESK_PYTHON` to an absolute Python executable path if needed. To try it without hardware, use **Synthetic demo** or `npm start -- --demo`; choose a sample signal and refresh rate, and use the freeze button to hold all three charts without stopping the receiver.

[GitHub Pages](https://thediamondsaint.github.io/rtl-radio-desk/) runs the same UI and drawing worker with synthetic frames only; it does not access USB or play receiver audio. Edit the UI in `electron/`, generate the band manifest with `python electron/build-catalogue.py` from the repo root if `band_plan.py` changes, then run `npm run pages` in `electron/` to update the public assets. `npm run pages:check` catches UI drift. The former showcase is preserved at `/legacy.html` on the project site.

## Views

Six tabs sit under the receiver toolbar, which stays available everywhere: **Monitor** (RF spectrum, RF waterfall, PCM waveform), **Scanner** (band tools and results with the RF charts), **Audio** (levels, audio spectrum and waterfall, EQ, recording), **Radar** (ADS-B aircraft), **Sensors** (rtl_433 telemetry), and **Library** (saved channels and Nearby FM). The shared chart canvases move with the tab, so switching views never restarts capture.

Keyboard first, like a modern desktop tool: **Ctrl K** opens a command palette for every action, band, and view; **1**–**6** switch views, **Space** starts or restarts, **Esc** stops, **F** freezes the charts, **S** scans the selected band, **/** focuses the frequency box, **?** lists the shortcuts. On the charts, hovering reads the trace under the pointer and clicking retunes the receiver to it; the header always shows the current peak. The active view, band, radar range, and source are remembered between sessions. Arrow keys also move between tabs.

## Radar and Sensors

**Radar** plots 1090 MHz ADS-B position fixes on a polar plot centred on your saved ZIP: paired fixes as filled markers, single-frame reports hollow, with heading vectors, trails, and a sortable table of callsign, altitude, speed, distance, message count, and age. **Sensors** decodes 433/868 MHz telemetry with `rtl_433` and keeps the newest reading per sensor, formatted like the legacy app (for example `21.5 °C · 44 % RH · 1013.2 hPa`). Both views have a synthetic source that needs no tuner, and both run as separate supervised Python streams (`aircraft_stream.py`, `sensor_stream.py`) that emit validated `@radio` JSON on stderr, so a decoder crash cannot take down the UI.

Live radar and sensors need the tuner; only one feature can use it at a time. `python -m unittest test_aircraft_stream test_sensor_stream` covers parsing, validation, and shutdown offline; `npm exec -- electron ./e2e-tabs.cjs` covers the views, palette, shortcuts, and demo rendering.

## Desktop shortcut and icon

`npm run icon` redraws `assets/radio-desk.ico` (stdlib only), and `npm run shortcut` writes **Radio Desk** to the desktop pointing at Electron with that icon — or use `make-shortcut.cmd` in Explorer. `npm run shot -- <view> <file.png>` captures the UI for review or docs where GPU capture is available.

## Band scanner

Open **Band scanner** to filter the shared 40-band catalogue by category, choose a custom frequency range, or tune a shortcut. **Scan once** shows detections above the selected threshold and saves a local CSV for live scans; **Live sweep** continuously displays the full band; **Smart hunt** alternates between sweeping and briefly listening to detected activity. Click a result frequency to listen directly. All three workflows have a synthetic mode for testing without a tuner. The main toolbar's Stop button ends whichever operation owns the receiver.

## Audio monitor

Open **Audio monitor** for input and output peak meters, RMS, an audio-frequency spectrum and waterfall, and an eight-band EQ with presets and a response graph. Volume, mute, and EQ can be adjusted during manual playback. Output device, RF gain, and squelch apply on the next start. Use **Test speaker** to check the Windows audio path, and **Record WAV** to capture post-EQ, post-volume audio during live playback started with **Play audio** enabled. Muting or turning the volume to zero records silence. **Open recordings** opens the local folder. The synthetic demo exercises the displays and EQ preview without playing or recording tuner audio. Repeat the offline UI check with `npm exec -- electron ./e2e-audio.cjs`.

## Saved channels and Nearby FM

**Saved channels** lists every `*-bookmarks.json` under the local Scans folder with unsaved-write-free reads. Filter by name, frequency, mode, or list; click a frequency to tune; **Save favorite** records the current tuning; rename, delete, and **Export all (SDR++)** write the existing SDR++ bookmark format. Destinations outside the Scans folder are refused and writes are staged atomically.

**Nearby FM** reads the cached station directory for a ZIP code and radius, lists licensed transmitters nearest-first with distance, and tunes a station in WFM. **Update** reads the cache only; **Refresh directory** is the single action that contacts providers and updates the local cache. Opening the panel uses the saved profile ZIP when the field is empty.

Offline checks: `npm test`, then `npm run e2e` for the six Electron smokes (shell/tabs, spectrum/scan, audio, saved channels, FM renderer, FM IPC). Python side: `python -m unittest test_saved_channels test_fm_directory` from the repo root, plus `python electron/verify-live.py` with the tuner connected.

## Design decisions from the research

- **Keep capture and DSP out of the Electron main process.** Electron recommends avoiding work that blocks the main process or renderer.[1] Reuse the tested Python IQ path through a supervised child instead of rewriting the DSP as a native Node addon. The child owns analog audio playback; a slow chart can drop visual frames without losing queued audio. Do not send raw IQ to Chromium. The interface is a fixed binary frame with 512 RF bins and 512 pre-volume PCM samples.
- **Use binary IPC with backpressure.** Electron supports passing ports via `postMessage` and `MessageChannelMain`.[2] The main process keeps one in-flight frame and one newest pending frame; the worker acknowledges a frame after drawing. This is deliberately lossy for the display. A localhost WebSocket or SharedArrayBuffer was not needed for this desktop scope; reconsider only if remote viewing or a measured copy bottleneck warrants it.
- **Start with a worker canvas, not WebGL.** `OffscreenCanvas` can move drawing into a worker.[4] The worker renders all three charts, inserts only one waterfall row per frame into a fixed ring, then draws from that ring. The renderer's DOM thread just handles controls and counters. GPU acceleration features and WebGL are not assumptions for meeting the initial target. Profile first before adding shaders or moving FFTs to a new implementation.
- **Treat the desktop shell as a privilege boundary.** Electron recommends sandboxed, context-isolated renderers.[3] The app loads only a small allowlist of local assets, exposes named commands through preload, and validates receiver settings in the main process. It opens no listener or local web server.

## Measured on the development PC

Five-second runs after the first frame, with the Electron window open. Draw time is worker-side CPU time; frame age starts at Electron main-process receipt and ends after drawing. Neither includes USB acquisition or GPU presentation.

| Run | Produced | Drawn | Dropped | Drawn FPS | Worker draw p95 | Main receipt → draw p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Real RTL-SDR, WFM, requested 30 fps | 150 | 150 | 0 | 29.9 | 0.5 ms | 16 ms |
| Synthetic overload | 630 | 302 | 327 | 60.3 | 0.7 ms | 25 ms |

One frame can remain in flight at the benchmark cutoff. In the live run, 149 of 150 frames had nonzero demodulated waveform data. `npm test` exercises binary framing, mailbox backpressure, and renderer input validation. `npm run live-test` and `npm run bench` repeat the measurements. The live test defaults to 98.5 MHz, WFM, with audio playback muted.

This is not full feature parity or a packaged installer. See the [migration checklist](MIGRATION.md) for remaining features and the criteria for retiring the Tkinter UI.

## Sources

[1] https://www.electronjs.org/docs/latest/tutorial/performance — Electron performance
[2] https://www.electronjs.org/docs/latest/tutorial/message-ports — Electron MessagePorts
[3] https://www.electronjs.org/docs/latest/tutorial/security — Electron security
[4] https://developer.mozilla.org/en-US/docs/Web/API/OffscreenCanvas — MDN OffscreenCanvas
