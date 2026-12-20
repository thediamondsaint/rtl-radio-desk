"""Local settings and ZIP-centered US FM directory."""

import csv
import io
import json
import math
import os
import re
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path


DATA_HOME = Path(os.environ.get("RADIO_DESK_HOME", Path(os.environ["LOCALAPPDATA"]) / "RadioDesk"))
PROFILES = DATA_HOME / "profile.json"
FM_DATA = DATA_HOME / "fm-directory.json"
ZIP_DATA = DATA_HOME / "US-zcta-gazetteer.zip"
MAX_RADIUS = 150
CENSUS = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2026_Gazetteer/2026_Gaz_zcta_national.zip"
NATIONAL = "https://services1.arcgis.com/CD5mKowwN6nIaqd8/arcgis/rest/services/Infrastructure_HVRA_Source_Data_FM_TransTowers/FeatureServer/0"
FLORIDA = "https://sagittarius.at.geoplan.ufl.edu/arcgis/rest/services/fgdl/FCC/MapServer/1"


def request(url, timeout=15):
    return urllib.request.urlopen(urllib.request.Request(url, headers={
        "User-Agent": "Radio-Desk/1.0",
    }), timeout=timeout)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def read_profile():
    return json.loads(PROFILES.read_text(encoding="utf-8")) if PROFILES.exists() else {}


def zip_center(zip_code):
    if re.fullmatch(r"[0-9]{5}", zip_code) is None:
        raise ValueError("Enter a five-digit US ZIP code.")
    if not ZIP_DATA.exists():
        DATA_HOME.mkdir(parents=True, exist_ok=True)
        with request(CENSUS) as download:
            data = download.read()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if not archive.namelist():
                raise ValueError("The Census ZIP directory was empty.")
        ZIP_DATA.write_bytes(data)
    with zipfile.ZipFile(ZIP_DATA) as archive, archive.open(archive.namelist()[0]) as source:
        reader = csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig"), delimiter="|")
        reader.fieldnames = [name.strip() for name in reader.fieldnames]
        for row in reader:
            if row["GEOID"].strip() == zip_code:
                return float(row["INTPTLAT"]), float(row["INTPTLONG"])
    raise ValueError("The Census directory has no area coordinate for this ZIP code.")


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
            if "error" in data:
                raise RuntimeError(f"Station directory returned error {data['error'].get('code')}.")
            rows = data["features"]
            for row in rows:
                attrs = row["attributes"]
                location = row.get("geometry") or {}
                call = (attrs.get("CALLSIGN") or "").strip()
                frequency = re.search(r"\d+(?:\.\d+)?", attrs.get("FREQUENCY") or "")
                if not call or not frequency or "x" not in location or "y" not in location:
                    continue
                hz = round(float(frequency[0]) * 1e6)
                lat, lon = location["y"], location["x"]
                if not 88_000_000 < hz < 108_000_000 or distance_miles(lat, lon, center) > MAX_RADIUS:
                    continue
                city = (attrs.get("CITY") or "").title()
                state = attrs.get("STATE") or ""
                station = {"call": call, "frequency_hz": hz, "city": f"{city}, {state}".strip(", "),
                           "latitude": lat, "longitude": lon}
                key = (call, hz)
                prior = stations.get(key)
                if prior is None or distance_miles(lat, lon, center) < distance_miles(
                    prior["latitude"], prior["longitude"], center,
                ):
                    stations[key] = station
            if not rows or not data.get("exceededTransferLimit"):
                break
            offset += len(rows)
    return stations


def get_catalog(profile, force=False):
    zip_code = profile["zip"]
    cached = json.loads(FM_DATA.read_text(encoding="utf-8")) if FM_DATA.exists() else {}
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
        except (OSError, ValueError, KeyError, RuntimeError):
            continue
    if not sources and cached.get("zip") == zip_code:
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
