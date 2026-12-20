# Radio Desk

A Windows receive dashboard for an RTL-SDR dongle. Sweep a band, listen to a frequency, follow aircraft with ADS-B, and save results as SDR++ bookmarks.

## First run

1. Install 64-bit Python 3.10 or newer with Tk and add it to PATH.
2. Connect the RTL-SDR and install WinUSB for its receiver interface using the [RTL-SDR Windows instructions](https://www.rtl-sdr.com/rtl-sdr-quick-start-guide/).
3. Double-click **Start Scanner.cmd** or run `python scanner.py`. Enter a five-digit US ZIP code and a search radius. Choose an existing folder containing the RTL-SDR tools or let setup download them. You can select an SDR++ executable if you want automatic bookmark sync.

The tuner can serve one receiver application at a time. Stop playback in other radio apps before starting a Radio Desk sweep, listening session, or decoder.

## What you can do

| View | Functions |
| --- | --- |
| Band scanner | FM, medium-wave AM, aviation voice, NOAA weather, shortwave, marine, amateur, and custom sweeps. View the measured spectrum and a scrolling **Live waterfall**, rank signals, and save results. |
| Nearby FM | Find licensed FM transmitters within the ZIP-centered radius and compare their frequencies with your own scans. Shared frequencies require over-the-air identification. |
| Audio monitor | Tune by frequency or step size, select gain and squelch, and watch a live audio spectrum with an audio waterfall, input and output meters. Adjust volume, mute, pick a **graphic 8-band equalizer** preset or drag custom sliders (changes apply live), or play a test tone on the selected speaker. Save favorites from the bottom tuning dock. |
| Aircraft radar | Receive 1090 MHz ADS-B identities, altitude, ground speed, and track. Plot paired position fixes, labeled local estimates, and short aircraft trails. |
| Public safety | Add analog AM or NFM frequencies to a watch bank. Set its signal threshold, mark a priority channel, hold a channel, and review a local activity log. Add published clear digital channels to the optional SDRTrunk playlist. |
| Sensors | Receive supported weather and environmental telemetry with the optional rtl_433 decoder. |

AM broadcast and shortwave need a dongle and antenna with a usable HF path. Reception ranges vary with the antenna, frequency, and terrain. Radio Desk displays the broadcasts it receives locally.

The bottom tuning dock is available on every view: step and type a frequency, change mode, adjust volume, mute, start or stop listening, and jump to the Audio monitor. **Ctrl+Enter** starts listening and **Ctrl+M** toggles mute.

Run `python -m unittest test_radio_desk` for the audio equalizer, response-curve, waterfall color/rendering and rtl_power parsing checks.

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
