"""Local receive-only channel presets and the SDRTrunk handoff."""

import json
import os
import re
import subprocess
import sys
import tempfile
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


def _version_key(path):
    numbers = re.findall(r"\d+", path.name)
    return tuple(int(value) for value in numbers) if numbers else (0,)


def configure_jmbe():
    """Point SDRTrunk's saved preference at the JMBE codec built by setup."""
    if sys.platform != "win32":
        return
    import winreg

    jars = sorted((TRUNK_PROFILE / "jmbe").glob("jmbe-*.jar"), key=_version_key)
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


def _default_channel_data(zip_code):
    return {"zip": zip_code, "banks": {}, "digital": [], "sources": {}, "quick": {}}


def channel_data(zip_code):
    local = {}
    try:
        loaded = json.loads(LOCAL_CHANNELS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        loaded = {}
    if isinstance(loaded, dict) and loaded.get("zip") == zip_code:
        local = loaded
    data = _default_channel_data(zip_code)
    if not local:
        return data
    for key in ("banks", "sources", "quick"):
        if isinstance(local.get(key), dict):
            data[key] = local[key]
    if isinstance(local.get("digital"), list):
        data["digital"] = [row for row in local["digital"]
                           if isinstance(row, (list, tuple)) and len(row) == 5]
    return data


def banks(data):
    defaults = {"Fire & EMS": (), "Aviation voice": (), "NOAA weather": WEATHER, "My channels": ()}
    for name, channels in data.get("banks", {}).items():
        if not isinstance(channels, list):
            continue
        valid = []
        for row in channels:
            try:
                valid.append(VoiceChannel(**row))
            except (TypeError, ValueError):
                continue
        defaults[name] = tuple(valid)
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
    decoders = {"DMR": "decodeConfigDMR", "P25": "decodeConfigP25", "NXDN": "decodeConfigNXDN"}
    for row in digital or ():
        if not isinstance(row, (list, tuple)) or len(row) != 5:
            continue
        hz, name, county, mode, _ = row
        decoder = decoders.get(str(mode).upper())
        if decoder is None:
            continue
        try:
            frequency = str(int(hz))
        except (TypeError, ValueError):
            continue
        channel = xml.SubElement(root, "channel", {
            "system": str(county), "site": "Conventional", "name": str(name), "enabled": "false",
        })
        xml.SubElement(channel, "decode_configuration", {
            xsi_type: decoder, "ignore_crc": "false", "ignore_data_calls": "true",
        })
        xml.SubElement(channel, "source_configuration", {
            xsi_type: "sourceConfigTuner", "source_type": "TUNER", "frequency": frequency,
        })
    doc = xml.ElementTree(root)
    xml.indent(doc, space="  ")
    return doc


def _atomic_write_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".tmp",
                                         delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def launch_decoder(digital):
    launchers = sorted(TRUNK_ROOT.glob("v*/sdr-trunk-windows-x86_64-*/bin/sdr-trunk.bat"),
                       key=lambda path: _version_key(path.parents[2]))
    if not launchers:
        raise FileNotFoundError("The SDRTrunk Windows bundle was not found.")
    launcher = launchers[-1]
    if digital:
        PLAYLIST_FILE.parent.mkdir(parents=True, exist_ok=True)
        playlist(digital).write(PLAYLIST_FILE, encoding="utf-8", xml_declaration=True)
        rendered = PLAYLIST_FILE.read_bytes()
        default = TRUNK_PROFILE / "playlist" / "default.xml"
        if not default.exists() or default.read_bytes() != rendered:
            if default.exists() and not (TRUNK_PROFILE / "playlist" / "default.xml.bak").exists():
                (TRUNK_PROFILE / "playlist" / "default.xml.bak").write_bytes(default.read_bytes())
            _atomic_write_bytes(default, rendered)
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
    with log.open("a", encoding="utf-8") as output:
        process = subprocess.Popen(args, cwd=root, stdout=output, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        process.wait(timeout=1.2)
    except subprocess.TimeoutExpired:
        return process
    if process.returncode:
        raise RuntimeError(f"SDRTrunk exited during startup with code {process.returncode}. See {log}.")
    return None
