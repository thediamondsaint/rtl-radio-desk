"""Local receive-only channel presets and the SDRTrunk handoff."""

import json
import os
import subprocess
import sys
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
JMBE_PREF_KEY = r"Software\JavaSoft\Prefs\io\github\dsheirer\preference\decoder"
JMBE_PREF_VALUE = "path.jmbe.library.1.0.0"


def _windows_pref_encode(value):
    """Match how Java's WindowsPreferences stores a path value in the registry."""
    encoded = []
    for char in value:
        if "A" <= char <= "Z":
            encoded.append("/" + char)
        elif char == "\\":
            encoded.append("//")
        else:
            encoded.append(char)
    return "".join(encoded)


def _windows_pref_decode(value):
    decoded = []
    index = 0
    while index < len(value):
        if value[index:index + 2] == "//":
            decoded.append("\\")
            index += 2
        elif value[index] == "/" and index + 1 < len(value) and "A" <= value[index + 1] <= "Z":
            decoded.append(value[index + 1])
            index += 2
        else:
            decoded.append(value[index])
            index += 1
    return "".join(decoded)


def configure_jmbe():
    """Point SDRTrunk's saved preference at the JMBE codec built by setup."""
    if sys.platform != "win32":
        return
    import winreg

    jars = sorted((TRUNK_PROFILE / "jmbe").glob("jmbe-*.jar"))
    if not jars:
        return
    jar = jars[-1]
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, JMBE_PREF_KEY) as key:
        try:
            current = winreg.QueryValueEx(key, JMBE_PREF_VALUE)[0]
        except FileNotFoundError:
            current = ""
        if not current or not Path(_windows_pref_decode(current)).is_file():
            winreg.SetValueEx(key, JMBE_PREF_VALUE, 0, winreg.REG_SZ, _windows_pref_encode(str(jar)))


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
    root = launcher.parent.parent
    java = launcher.with_name("java.exe")
    if not java.is_file():
        raise FileNotFoundError("The bundled SDRTrunk Java runtime was not found.")
    try:
        configure_jmbe()
    except OSError:
        pass
    args = [
        str(java), "--add-exports=javafx.base/com.sun.javafx.event=ALL-UNNAMED",
        "--add-modules=jdk.incubator.vector", "--enable-preview",
        "--enable-native-access=ALL-UNNAMED,javafx.graphics",
        "--sun-misc-unsafe-memory-access=allow",
        "-classpath", str(root / "lib" / "*"), "io.github.dsheirer.gui.SDRTrunk",
    ]
    log = TRUNK_ROOT / "startup.log"
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(args, cwd=root, stdout=output, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        process.wait(timeout=1.2)
    except subprocess.TimeoutExpired:
        return
    raise RuntimeError(f"SDRTrunk exited during startup. See {log}.")
