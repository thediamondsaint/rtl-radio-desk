"""Download verified Windows releases used by Radio Desk."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from radio_profile import DATA_HOME, request


TOOLS = DATA_HOME / "tools"
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_UNCOMPRESSED = 2 * 1024 * 1024 * 1024
MAX_ENTRIES = 10_000


def install_release(repository, asset_prefix, destination):
    with request(f"https://api.github.com/repos/{repository}/releases/latest") as response:
        release = json.load(response)
    if not isinstance(release, dict) or not isinstance(release.get("assets"), list):
        raise RuntimeError(f"{repository} did not return a valid release listing.")
    tag = re.sub(r"[^A-Za-z0-9._+-]", "_", str(release.get("tag_name", ""))).strip(".")
    if not tag or tag in (".", ".."):
        raise RuntimeError(f"{repository} release has no usable tag name.")
    asset = next((item for item in release["assets"]
                  if isinstance(item, dict) and isinstance(item.get("name"), str)
                  and item["name"].startswith(asset_prefix) and item["name"].endswith(".zip")), None)
    if not asset or not str(asset.get("digest", "")).startswith("sha256:"):
        raise RuntimeError(f"{repository} did not publish a matching Windows archive with a checksum.")
    destination.mkdir(parents=True, exist_ok=True)
    bundle = destination / tag
    if bundle.is_dir():
        return bundle
    with tempfile.TemporaryDirectory(dir=destination) as temporary:
        temp = Path(temporary)
        archive_path = temp / "release.zip"
        check = hashlib.sha256()
        total = 0
        with request(asset["browser_download_url"], timeout=60) as response, archive_path.open("wb") as f:
            while True:
                block = response.read(256 * 1024)
                if not block:
                    break
                total += len(block)
                if total > MAX_ARCHIVE_BYTES:
                    raise RuntimeError(f"{repository} archive is larger than expected.")
                check.update(block)
                f.write(block)
        if "sha256:" + check.hexdigest() != asset["digest"]:
            raise RuntimeError(f"{repository} archive did not match its published SHA-256.")
        staging = temp / "package"
        with zipfile.ZipFile(archive_path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ENTRIES:
                raise RuntimeError("The archive contains too many entries.")
            if sum(item.file_size for item in infos) > MAX_UNCOMPRESSED:
                raise RuntimeError("The archive expands beyond the expected size.")
            for item in infos:
                path = (staging / item.filename).resolve()
                if not path.is_relative_to(staging.resolve()):
                    raise RuntimeError("The archive contains a path outside its installation directory.")
                if (item.external_attr >> 16) & 0o170000 == 0o120000:
                    raise RuntimeError("The archive contains a symbolic link.")
            archive.extractall(staging)
        staging.replace(bundle)
    return bundle


def _require_files(package, patterns, message):
    missing = [pattern for pattern in patterns if not list(package.rglob(pattern))]
    if missing:
        raise RuntimeError(f"{message} Missing: {', '.join(missing)}")


def install_rtl():
    package = install_release("rtlsdrblog/rtl-sdr-blog", "Release", TOOLS / "RTL-SDR")
    _require_files(package, ("x64/rtl_power.exe", "x64/rtl_fm.exe", "x64/rtl_adsb.exe", "x64/rtlsdr.dll"),
                   "The RTL-SDR archive did not include the x64 utilities.")
    executables = list(package.rglob("x64/rtl_power.exe"))
    return executables[0].parent


def install_sensors():
    package = install_release("merbanan/rtl_433", "rtl_433-win-x64-", DATA_HOME / "rtl_433" / "native")
    _require_files(package, ("rtl_433.exe",), "The rtl_433 archive did not include rtl_433.exe.")
    return package


def _creator_command(script, partial):
    """Launch the batch creator directly (no shell), safely handling spaces in paths."""
    return [str(script), str(partial)]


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
        partial = output / f"jmbe-{creator.name.removeprefix('v')}.part.jar"
        partial.unlink(missing_ok=True)
        process = subprocess.Popen(
            _creator_command(script, partial),
            cwd=script.parent, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            output_text, _ = process.communicate(timeout=160)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            process.kill()
            partial.unlink(missing_ok=True)
            raise RuntimeError("The JMBE creator timed out.")
        if process.returncode or not partial.is_file() or partial.stat().st_size == 0:
            partial.unlink(missing_ok=True)
            detail = (output_text or "").strip().splitlines()[-1:] or [""]
            raise RuntimeError(f"The JMBE creator did not produce the audio library. {detail[0]}".strip())
        try:
            with zipfile.ZipFile(partial) as archive:
                if archive.testzip() is not None:
                    raise RuntimeError("The JMBE library archive is corrupt.")
        except Exception:
            partial.unlink(missing_ok=True)
            raise
        os.replace(partial, jar)
    if not jar.is_file():
        raise RuntimeError("The JMBE creator did not produce the audio library.")
    return trunk


if __name__ == "__main__":
    actions = {"rtl": install_rtl, "voice": install_voice, "sensors": install_sensors}
    if len(sys.argv) != 2 or sys.argv[1].lower() not in actions:
        raise SystemExit("Usage: python setup_tools.py [rtl|voice|sensors]")
    selected = sys.argv[1].lower()
    print(actions[selected]())
