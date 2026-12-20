"""Local receive-only channel presets and the SDRTrunk handoff."""

import json
import os
import subprocess
import xml.etree.ElementTree as xml
from pathlib import Path

from radio_profile import DATA_HOME, write_json
from receiver import VoiceChannel


WEATHER = tuple(VoiceChannel(hz, "NOAA Weather Radio") for hz in range(162_400_000, 162_551_000, 25_000))
TRUNK_ROOT = DATA_HOME / "SDRTrunk"
TRUNK_PROFILE = Path.home() / "SDRTrunk"
PLAYLIST_FILE = DATA_HOME / "Digital channels.xml"
LOCAL_CHANNELS = DATA_HOME / "local-channels.json"
XML_SCHEMA = "http://www.w3.org/2001/XMLSchema-instance"


def channel_data(zip_code):
    local = json.loads(LOCAL_CHANNELS.read_text(encoding="utf-8")) if LOCAL_CHANNELS.exists() else {}
    if local.get("zip") == zip_code:
        return local
    return {"zip": zip_code, "banks": {}, "digital": [], "sources": {}, "quick": {}}


def banks(data):
    defaults = {"Fire & EMS": (), "Aviation voice": (), "NOAA weather": WEATHER, "My channels": ()}
    defaults.update({name: tuple(VoiceChannel(**channel) for channel in channels)
                     for name, channels in data["banks"].items()})
    return defaults


def save_channel(data, bank, channel):
    channels = data["banks"].setdefault(bank, [])
    channels[:] = [row for row in channels if row["hz"] != channel.hz]
    channels.append(vars(channel))
    write_json(LOCAL_CHANNELS, data)


def playlist(digital):
    xml.register_namespace("xsi", XML_SCHEMA)
    xsi_type = f"{{{XML_SCHEMA}}}type"
    root = xml.Element("playlist", {"version": "4"})
    for hz, name, county, mode, _ in digital:
        channel = xml.SubElement(root, "channel", {
            "system": county, "site": "Conventional", "name": name, "enabled": "false",
        })
        xml.SubElement(channel, "decode_configuration", {
            xsi_type: {"DMR": "decodeConfigDMR", "P25": "decodeConfigP25", "NXDN": "decodeConfigNXDN"}[mode],
            "ignore_crc": "false", "ignore_data_calls": "true",
        })
        xml.SubElement(channel, "source_configuration", {
            xsi_type: "sourceConfigTuner", "source_type": "TUNER", "frequency": str(hz),
        })
    doc = xml.ElementTree(root)
    xml.indent(doc, space="  ")
    return doc


def launch_decoder(digital):
    launchers = sorted(TRUNK_ROOT.glob("v*/sdr-trunk-windows-x86_64-*/bin/sdr-trunk.bat"))
    if not launchers:
        raise FileNotFoundError("The SDRTrunk Windows bundle was not found.")
    launcher = launchers[-1]
    if digital:
        PLAYLIST_FILE.parent.mkdir(parents=True, exist_ok=True)
        playlist(digital).write(PLAYLIST_FILE, encoding="utf-8", xml_declaration=True)
        default = TRUNK_PROFILE / "playlist" / "default.xml"
        if not default.exists():
            default.parent.mkdir(parents=True, exist_ok=True)
            default.write_bytes(PLAYLIST_FILE.read_bytes())
    subprocess.Popen([os.environ.get("ComSpec", "cmd.exe"), "/d", "/c", f'""{launcher}""'],
                     cwd=launcher.parent.parent, creationflags=subprocess.CREATE_NO_WINDOW)
