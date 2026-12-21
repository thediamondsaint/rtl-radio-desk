# Nearby FM — Electron integration handoff

`fm_directory.py` and `fm-ui.js` are standalone. They do not change the receiver, legacy Tk app, or profile settings. The port covers the directory and WFM tuning; it does not wire in the legacy last-scan correlation or radar.

## Main and preload

1. Allow `/fm-ui.js` in the `radio-desk:` protocol asset set. Add a desktop-only `radio:nearby-fm` IPC handler with the same active main-frame and document checks as the receiver IPC. Run the directory request **outside** the receiver transaction queue so a refresh cannot block Stop or tuning. Allow at most one directory subprocess at a time.
2. Validate the request as `{zip?: string, radius?: number, refresh: boolean}`. ZIP must match `^[0-9]{5}$` (keep leading zeroes); radius must be finite and in `1..150`. Reject other properties and non-boolean `refresh`. Call the existing configured Python executable via `execFile` with `shell:false` and `windowsHide:true`, passing `['-u', join(__dirname,'fm_directory.py'), ...flags]`. Append `--zip`/`--radius` only when supplied and `--refresh` only when `refresh === true`. Keep the existing environment so `RADIO_DESK_HOME` still locates the legacy profile and cache. Use a process deadline (e.g. 8 s for cache reads, 120 s for refresh, which delegates to legacy downloads), `encoding:'utf8'`, and `maxBuffer:8 * 1024 * 1024`.
3. Parse one JSON object from stdout on exit 0. For errors, reject with a safe generic message; do not log argv, raw stdout/stderr, ZIP, or station data. Expose `nearbyFM: request => ipcRenderer.invoke('radio:nearby-fm', request)` alongside the existing preload methods. Leave the hosted demo offline; it can omit the API.

### CLI response

`{zip, radius, max_radius, cached, source_note, count, stations}`; each station is `{frequency_hz, call, city, format, miles}`. `count` is the full matching total, and `stations` holds the nearest 2,000 at most, sorted by miles then Hz. Cache misses return `cached:false` with no rows. A failed refresh uses the previous cache only if it matches the requested ZIP, and gives a fallback message in `source_note`. Missing/invalid ZIP or radius gives exit code 2 and no JSON. An omitted ZIP/radius uses the existing profile (radius defaults to 60 if absent). No invocation writes the profile. Only `--refresh` can contact providers and update the legacy cache, which holds one ZIP.

## Renderer

1. Add `<div id="nearby-fm"></div>` where the panel belongs (inside an existing collapsible panel if desired, but outside any other form). Load `<script src="fm-ui.js" defer></script>` before the renderer script.
2. In `init()`, after `api`, `action`, and `start` are available, call:

   ```js
   installNearbyFM(api, (hz, mode) => {
     $('frequency').value = hz / 1e6;
     $('mode').value = mode;
     void action(start);
   });
   ```

   The mount and **Update** do cache-only lookups. **Refresh directory** is the sole network-triggering UI action. The tune callback is invoked only after a frequency button is clicked and receives integer Hz and `'WFM'`.

## Offline checks

- From the repo root: `python -m unittest -v test_fm_directory`.
- From `electron/`: `npm exec -- electron ./e2e-fm.cjs`. This standalone DOM test uses a fake IPC boundary; after wiring, add an IPC smoke using a temporary `RADIO_DESK_HOME` containing synthetic cache/profile files. Do not use the user's actual directory for tests.
