"""Local settings and ZIP-centered US FM directory."""

import csv
import io
import json
import math
import os
import re
import tempfile
import threading
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path


DATA_HOME = Path(os.environ.get("RADIO_DESK_HOME")
                 or Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "RadioDesk")
PROFILES = DATA_HOME / "profile.json"
FM_DATA = DATA_HOME / "fm-directory.json"
ZIP_DATA = DATA_HOME / "US-zcta-gazetteer.zip"
MAX_RADIUS = 150
CENSUS = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2026_Gazetteer/2026_Gaz_zcta_national.zip"
NATIONAL = "https://services1.arcgis.com/CD5mKowwN6nIaqd8/arcgis/rest/services/Infrastructure_HVRA_Source_Data_FM_TransTowers/FeatureServer/0"
FLORIDA = "https://sagittarius.at.geoplan.ufl.edu/arcgis/rest/services/fgdl/FCC/MapServer/1"
MAX_DOWNLOAD = 256 * 1024 * 1024
_WRITE_LOCK = threading.Lock()


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if urllib.parse.urlsplit(target).scheme.lower() != "https":
            raise ValueError("Refusing a non-HTTPS redirect.")
        return super().redirect_request(req, fp, code, msg, headers, target)


_OPENER = urllib.request.build_opener(_HttpsOnlyRedirects)


def request(url, timeout=15):
    if urllib.parse.urlsplit(url).scheme.lower() != "https":
        raise ValueError("Radio Desk only downloads over HTTPS.")
    return _OPENER.open(urllib.request.Request(url, headers={
        "User-Agent": "Radio-Desk/1.0",
    }), timeout=timeout)


def write_json(path, data):
    """Write JSON atomically with a unique temp file, fsync, and a writer lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with _WRITE_LOCK:
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=path.parent, prefix=path.name + ".",
                suffix=".tmp", delete=False, newline="",
            ) as stream:
                temporary = Path(stream.name)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            temporary = None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def _read_json(path, default=None):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def read_profile():
    return _read_json(PROFILES, {})


def _download_census(data_limit=MAX_DOWNLOAD):
    DATA_HOME.mkdir(parents=True, exist_ok=True)
    with request(CENSUS, timeout=60) as download:
        chunks = []
        total = 0
        while True:
            chunk = download.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > data_limit:
                raise ValueError("The Census ZIP archive is larger than expected.")
            chunks.append(chunk)
    data = b"".join(chunks)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if not any(not name.endswith("/") and name.lower().endswith(".txt")
                   for name in archive.namelist()):
            raise ValueError("The Census ZIP directory was empty.")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=ZIP_DATA.parent, prefix=ZIP_DATA.name + ".",
                                         suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, ZIP_DATA)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _census_rows():
    with zipfile.ZipFile(ZIP_DATA) as archive:
        members = [name for name in archive.namelist()
                   if not name.endswith("/") and name.lower().endswith(".txt")]
        if not members:
            raise ValueError("The Census ZIP directory was empty.")
        member = next((name for name in members if "zcta" in name.lower()), members[0])
        with archive.open(member) as source:
            reader = csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig"), delimiter="|")
            if not reader.fieldnames:
                return
            reader.fieldnames = [name.strip() for name in reader.fieldnames]
            for row in reader:
                yield row


def _find_zip(zip_code):
    for row in _census_rows():
        if (row.get("GEOID") or "").strip() == zip_code:
            return float(row["INTPTLAT"]), float(row["INTPTLONG"])
    return None


def zip_center(zip_code):
    if re.fullmatch(r"[0-9]{5}", zip_code) is None:
        raise ValueError("Enter a five-digit US ZIP code.")
    if not ZIP_DATA.exists():
        _download_census()
    try:
        result = _find_zip(zip_code)
    except (OSError, zipfile.BadZipFile, KeyError, ValueError, TypeError):
        ZIP_DATA.unlink(missing_ok=True)
        _download_census()
        result = _find_zip(zip_code)
    if result is None:
        raise ValueError("The Census directory has no area coordinate for this ZIP code.")
    return result


def distance_miles(latitude, longitude, center):
    lat1, lon1 = map(math.radians, center)
    lat2, lon2 = map(math.radians, (latitude, longitude))
    a = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 3958.76 * 2 * math.asin(min(1, math.sqrt(a)))


def _bounding_boxes(center, radius):
    lat, lon = center
    lat_delta = math.degrees(radius / 3958.76) + 0.02
    lon_delta = lat_delta / math.cos(math.radians(min(89, abs(lat) + lat_delta)))
    south, north = max(-90, lat - lat_delta), min(90, lat + lat_delta)
    west, east = lon - lon_delta, lon + lon_delta
    if west < -180:
        return [(west + 360, south, 180, north), (-180, south, east, north)]
    if east > 180:
        return [(west, south, 180, north), (-180, south, east - 360, north)]
    return [(west, south, east, north)]


def _directory(url, center):
    stations = {}
    for box in _bounding_boxes(center, MAX_RADIUS):
        offset = 0
        while True:
            query = urllib.parse.urlencode({
                "f": "json", "where": "STATUS='LIC' AND SERVICE IN ('FM','FL','FX','FB')",
                "geometry": ",".join(map(str, box)), "geometryType": "esriGeometryEnvelope",
                "inSR": "4326", "outSR": "4326", "returnGeometry": "true",
                "outFields": "OBJECTID,CALLSIGN,FREQUENCY,CITY,STATE",
                "orderByFields": "OBJECTID", "resultOffset": offset, "resultRecordCount": 1000,
            })
            with request(url + "/query?" + query) as stream:
                data = json.load(stream)
            if not isinstance(data, dict):
                raise ValueError("Station directory returned an unexpected response.")
            if "error" in data:
                raise RuntimeError(f"Station directory returned error {data['error'].get('code')}.")
            rows = data.get("features")
            if not isinstance(rows, list):
                raise ValueError("Station directory returned no feature list.")
            for row in rows:
                if not isinstance(row, dict):
                    continue
                attrs = row.get("attributes") or {}
                location = row.get("geometry") or {}
                if not isinstance(attrs, dict) or not isinstance(location, dict):
                    continue
                call = (attrs.get("CALLSIGN") or "").strip()
                frequency = re.search(r"\d+(?:\.\d+)?", attrs.get("FREQUENCY") or "")
                if not call or not frequency or "x" not in location or "y" not in location:
                    continue
                try:
                    hz = round(float(frequency[0]) * 1e6)
                    lat, lon = float(location["y"]), float(location["x"])
                    distance = distance_miles(lat, lon, center)
                except (TypeError, ValueError):
                    continue
                if not 88_000_000 < hz < 108_000_000 or distance > MAX_RADIUS:
                    continue
                city = (attrs.get("CITY") or "").title()
                state = attrs.get("STATE") or ""
                station = {"call": call, "frequency_hz": hz, "city": f"{city}, {state}".strip(", "),
                           "latitude": lat, "longitude": lon}
                key = (call, hz)
                prior = stations.get(key)
                if prior is None or distance < distance_miles(
                    prior["latitude"], prior["longitude"], center,
                ):
                    stations[key] = station
            if not rows or not data.get("exceededTransferLimit"):
                break
            offset += len(rows)
            if offset > 100_000:
                break
    return stations


def get_catalog(profile, force=False):
    zip_code = profile.get("zip")
    if not zip_code:
        raise ValueError("Enter a five-digit US ZIP code in Setup.")
    raw_cache = _read_json(FM_DATA, {})
    cached = raw_cache if (isinstance(raw_cache.get("zip"), str)
                           and isinstance(raw_cache.get("center"), list)
                           and isinstance(raw_cache.get("stations"), list)) else {}
    if cached.get("zip") == zip_code and not force:
        return cached
    center = zip_center(zip_code)
    stations = {}
    sources = []
    for url, label in ((NATIONAL, "US HIFLD archive (2021)"), (FLORIDA, "Florida FGDL")):
        if url == FLORIDA and not (23 < center[0] < 34 and -91 < center[1] < -76):
            continue
        try:
            stations.update(_directory(url, center))
            sources.append(label)
        except (OSError, ValueError, KeyError, RuntimeError, TypeError, AttributeError):
            continue
    if not sources and cached.get("zip") == zip_code and not force:
        return cached
    result = {
        "zip": zip_code, "place": profile.get("place", "US ZIP"), "center": center,
        "max_radius": MAX_RADIUS, "stations": list(stations.values()),
        "source": NATIONAL, "format_source": NATIONAL,
        "source_note": ("Sources: " + " and ".join(sources) + ". Reception varies with your antenna."
                        if sources else "Station directory unavailable. Live scanning is available."),
    }
    if sources:
        write_json(FM_DATA, result)
    return result
