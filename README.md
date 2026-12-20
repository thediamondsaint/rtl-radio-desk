# Radio Desk

A Windows receive dashboard for an RTL-SDR dongle. Sweep any of 40 curated radio bands, listen with a real equalizer, follow aircraft with ADS-B, and save results as SDR++ bookmarks.

**Project page with screenshots and a full feature tour:** https://thediamondsaint.github.io/rtl-radio-desk/

## First run

1. Install 64-bit Python 3.10 or newer with Tk and add it to PATH.
2. Connect the RTL-SDR and install WinUSB for its receiver interface using the [RTL-SDR Windows instructions](https://www.rtl-sdr.com/rtl-sdr-quick-start-guide/).
3. Double-click **Start Scanner.cmd** or run `python scanner.py`. Enter a five-digit US ZIP code and a search radius. Choose an existing folder containing the RTL-SDR tools or let setup download them. You can select an SDR++ executable if you want automatic bookmark sync.

The tuner can serve one receiver application at a time. Stop playback in other radio apps before starting a Radio Desk sweep, listening session, or decoder.

## What you can do

| View | Functions |
| --- | --- |
| Band scanner | Choose a **category** (Broadcast, Shortwave & HF, Amateur radio, Aviation, Marine, Weather & space, Public safety & business, Consumer radios, Data & remote control, Custom) to filter the band list, then pick from **40 built-in bands** — FM/AM/VHF TV, full shortwave and 49/41/31/25/19/16/13 m meter bands, CB 11 m, 10 m/6 m/2 m/1.25 m/70 cm/33 cm/23 cm amateur, civil airband, VOR/ILS, UHF military air, ADS-B, marine VHF/AIS, NOAA weather, weather-satellite APT, 21 cm hydrogen line, VHF/UHF/800 MHz public safety, FRS/GMRS, MURS, PMR446, 315/433/868/915 MHz ISM/remotes, paging and a Custom range. Each band shows its range, mode, bin size, threshold and a tuning hint, plus built-in **shortcut channels** (CB 1–40, 22 FRS/GMRS, marine, ham calling, WX, time signals and more). View the measured spectrum and a scrolling **Live waterfall**, rank signals, and save results. **Find activity** runs an intelligent hunt: it sweeps, ranks new or changing signals above static carriers, tunes to the best candidate and moves on when it goes quiet. **Auto** suggests a threshold from the measured noise floor spread; the results table's **Change** column compares each scan with the previous scan of that band (NEW / +dB / −dB). |
| Nearby FM | Find licensed FM transmitters within the ZIP-centered radius and compare their frequencies with your own scans. Shared frequencies require over-the-air identification. |
| Audio monitor | Tune by frequency or step size, select gain and squelch, and watch a live audio spectrum with an audio waterfall, input and output meters. Adjust volume, mute, pick a **graphic 8-band equalizer** preset or drag custom sliders (changes apply live), or play a test tone on the selected speaker. **Record** saves processed live audio as timestamped 16-bit WAV files under `Scans/Recordings`. The dock's frequency hint identifies the tuned channel from shortcut plans, local FM stations, public-safety/digital banks and the band catalogue. Save favorites from the bottom tuning dock. |
| Aircraft radar | Receive 1090 MHz ADS-B identities, altitude, ground speed, and track. Plot paired position fixes, labeled local estimates, and short aircraft trails. |
| Public safety | Add analog AM or NFM frequencies to a watch bank. Set its signal threshold, mark a priority channel, hold a channel, and review a local activity log. Add published clear digital channels to the optional SDRTrunk playlist. |
| Sensors | Receive supported weather and environmental telemetry with the optional rtl_433 decoder. |
| Saved channels | Filter, rename, delete, export all bookmarks as one SDR++ JSON, and open the WAV recordings folder. Closing SDR++ syncs deletions as well as additions. |

AM broadcast and shortwave are scanned with direct sampling enabled (`-D`), and listening below 24 MHz adds `rtl_fm -E direct`. Reception ranges vary with the antenna, frequency, and terrain. Radio Desk displays the broadcasts it receives locally.

The bottom tuning dock is available on every view: step and type a frequency, change mode, adjust volume, mute, start or stop listening, record to WAV, and jump to the Audio monitor. **Ctrl+Enter** starts listening and **Ctrl+M** toggles mute.

Run `python -m unittest test_radio_desk` for 25 checks covering the audio equalizer, response curve, waterfall color/rendering, WAV recorder, scan diffing, frequency identity lookup, bookmark manager, rtl_power parsing, band catalogue and hardening helpers.

## Optional open-source tools

| Tool | Installation and use |
| --- | --- |
| [RTL-SDR Blog tools](https://github.com/rtlsdrblog/rtl-sdr-blog) | First-run setup or `python setup_tools.py rtl`. Provides the receiver driver library and the sweep, audio, and ADS-B utilities. |
| [SDRTrunk](https://github.com/DSheirer/sdrtrunk) + [JMBE](https://github.com/DSheirer/jmbe) | `python setup_tools.py voice`. Add clear digital channels under Public safety and click **Open digital decoder**; Radio Desk links the locally built JMBE library on launch. In SDRTrunk, use **Playlist Editor** to start a channel. If an existing playlist is active, import **Digital channels.xml** from the Radio Desk data folder. SDRTrunk also allows manual setup of clear P25 trunked systems. A single tuner can follow calls that fit its available tuner bandwidth. |
| [rtl_433](https://github.com/merbanan/rtl_433) | `python setup_tools.py sensors`. Then start the sensor receiver under **Sensors**. The integration enables environmental sensor protocols. |
| [SDR++](https://github.com/AlexandreRouma/SDRPlusPlus) | Set its executable path in Setup. Use **Saved channels → Open SDR++ with bookmarks**, or import a bookmark JSON file in Frequency Manager. |

The installation helpers verify published SHA-256 digests and keep upstream programs outside this repository. Those programs retain their own licenses. This repository contains Radio Desk's MIT-licensed source.

Aircraft position and ground-track decoding use public protocol descriptions from [The 1090 Megahertz Riddle](https://mode-s.org/1090mhz/). [FlightAware dump1090](https://github.com/flightaware/dump1090), the [Windows Dump1090 port](https://github.com/gvanem/Dump1090), and [readsb](https://github.com/wiedehopf/readsb) are useful references for a future native aircraft backend. [SatDump](https://github.com/SatDump/SatDump) covers satellite decoding with appropriate RTL-SDR hardware and antennas.

## Local data

Setup, cached transmitter data, favorites, activity logs, and scan results live in `%LOCALAPPDATA%\RadioDesk` by default. ZIP coordinates come from the [US Census Gazetteer](https://www.census.gov/geographies/reference-files/time-series/geo/gazetteer-files.html). The directory lookup requests transmitter records for the area around that ZIP using public GIS data. Aircraft data, RF reception logs, and installed decoder binaries stay on the PC.
