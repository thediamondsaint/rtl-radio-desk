"""Download verified Windows releases used by Radio Desk."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from radio_profile import DATA_HOME, request


TOOLS = DATA_HOME / "tools"


def install_release(repository, asset_prefix, destination):
    with request(f"https://api.github.com/repos/{repository}/releases/latest") as response:
        release = json.load(response)
    asset = next((item for item in release["assets"] if item["name"].startswith(asset_prefix)
                  and item["name"].endswith(".zip")), None)
    if not asset or not str(asset.get("digest", "")).startswith("sha256:"):
        raise RuntimeError(f"{repository} did not publish a matching Windows archive with a checksum.")
    destination.mkdir(parents=True, exist_ok=True)
    bundle = destination / release["tag_name"]
    if bundle.is_dir():
        return bundle
    with tempfile.TemporaryDirectory(dir=destination) as temporary:
        temp = Path(temporary)
        archive_path = temp / "release.zip"
        check = hashlib.sha256()
        with request(asset["browser_download_url"], timeout=60) as response, archive_path.open("wb") as f:
            for block in iter(lambda: response.read(256 * 1024), b""):
                check.update(block)
                f.write(block)
        if "sha256:" + check.hexdigest() != asset["digest"]:
            raise RuntimeError(f"{repository} archive did not match its published SHA-256.")
        staging = temp / "package"
        with zipfile.ZipFile(archive_path) as archive:
            for item in archive.infolist():
                path = (staging / item.filename).resolve()
                if not path.is_relative_to(staging.resolve()):
                    raise RuntimeError("The archive contains a path outside its installation directory.")
            archive.extractall(staging)
        staging.replace(bundle)
    return bundle


def install_rtl():
    package = install_release("rtlsdrblog/rtl-sdr-blog", "Release", TOOLS / "RTL-SDR")
    executables = list(package.rglob("x64/rtl_power.exe"))
    if not executables:
        raise RuntimeError("The RTL-SDR archive did not include the x64 utilities.")
    return executables[0].parent


def install_sensors():
    return install_release("merbanan/rtl_433", "rtl_433-win-x64-", DATA_HOME / "rtl_433" / "native")


def install_voice():
    root = DATA_HOME / "SDRTrunk"
    trunk = install_release("DSheirer/sdrtrunk", "sdr-trunk-windows-x86_64-", root)
    creator = install_release("DSheirer/jmbe", "jmbe-creator-windows-x86_64-", root / "creator")
    script = next(creator.rglob("creator.bat"), None)
    if not script:
        raise RuntimeError("The JMBE release did not contain its Windows creator.")
    output = Path.home() / "SDRTrunk" / "jmbe"
    output.mkdir(parents=True, exist_ok=True)
    jar = output / f"jmbe-{creator.name.removeprefix('v')}.jar"
    if not jar.is_file():
        subprocess.run(
            [os.environ.get("ComSpec", "cmd.exe"), "/d", "/c",
             f'""{script}" "{jar}""'],
            cwd=script.parent, check=True, timeout=160,
        )
    if not jar.is_file():
        raise RuntimeError("The JMBE creator did not produce the audio library.")
    return trunk


if __name__ == "__main__":
    actions = {"rtl": install_rtl, "voice": install_voice, "sensors": install_sensors}
    selected = sys.argv[1].lower() if len(sys.argv) == 2 else "rtl"
    if selected not in actions:
        raise SystemExit("Usage: python setup_tools.py [rtl|voice|sensors]")
    print(actions[selected]())
