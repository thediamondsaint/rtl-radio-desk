"""Headless, cache-first Nearby FM directory for the Electron bridge."""
import argparse
import json
from pathlib import Path
import re
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import radio_profile

DEFAULT_RADIUS = 60
MAX_ROWS = 2000


def read_object(path, limit):
    """Read a legacy JSON file without trusting its size or shape."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
        data = json.loads(raw.decode("utf-8")) if len(raw) <= limit else None
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ""


def coordinates(value):
    return (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(number) in (int, float) and -bound <= number <= bound
                    for number, bound in zip(value, (90, 180))))


def usable(catalog, zip_code):
    return (catalog.get("zip") == zip_code and coordinates(catalog.get("center"))
            and isinstance(catalog.get("stations"), list))


def list_stations(catalog, radius):
    rows = []
    for station in catalog["stations"]:
        if not isinstance(station, dict):
            continue
        hz = station.get("frequency_hz")
        call = text(station.get("call"), 32)
        point = (station.get("latitude"), station.get("longitude"))
        if not call or type(hz) is not int or not 88_000_000 < hz < 108_000_000 or not coordinates(point):
            continue
        miles = radio_profile.distance_miles(*point, catalog["center"])
        if miles <= radius:
            rows.append({"frequency_hz": hz, "call": call, "city": text(station.get("city"), 120),
                         "format": text(station.get("format"), 120), "miles": miles})
    return sorted(rows, key=lambda row: (row["miles"], row["frequency_hz"]))


def refresh_catalog(zip_code):
    """Delegate downloading and writing to the legacy implementation."""
    try:
        catalog = radio_profile.get_catalog({"zip": zip_code}, force=True)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile):
        return None
    # The legacy backend returns an empty, unsaved catalog with an unavailable note
    # when every provider fails; a successfully downloaded empty catalog is valid.
    if usable(catalog, zip_code) and text(catalog.get("source_note"), 512).startswith("Sources:"):
        return catalog
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--zip", help="Five-digit ZIP; defaults to the saved profile")
    parser.add_argument("--radius", type=float, help="Miles; defaults to the saved profile or 60")
    parser.add_argument("--refresh", action="store_true", help="Explicitly download and update the FM cache")
    args = parser.parse_args()
    if args.zip is not None and args.radius is not None:
        profile = {}
    else:
        profile = read_object(radio_profile.PROFILES, 64 * 1024)
    zip_code = args.zip if args.zip is not None else profile.get("zip", "")
    if not isinstance(zip_code, str) or not re.fullmatch(r"[0-9]{5}", zip_code):
        parser.error("Enter a five-digit US ZIP code.")
    raw_radius = args.radius if args.radius is not None else profile.get("radius", DEFAULT_RADIUS)
    try:
        radius = float(raw_radius) if not isinstance(raw_radius, bool) else 0
    except (TypeError, ValueError, OverflowError):
        radius = 0
    if not 1 <= radius <= radio_profile.MAX_RADIUS:
        parser.error(f"Enter a radius from 1 to {radio_profile.MAX_RADIUS} miles.")
    catalog = read_object(radio_profile.FM_DATA, 16 * 1024 * 1024)
    refreshed = refresh_catalog(zip_code) if args.refresh else None
    if refreshed is not None:
        catalog = refreshed
    cached = usable(catalog, zip_code)
    rows = list_stations(catalog, radius) if cached else []
    note = (text(catalog.get("source_note"), 512) if cached else
            "No station directory cached for this ZIP. Select Refresh directory to download it.")
    if args.refresh and refreshed is None:
        note = ("Refresh failed. Showing the saved directory. " + note if cached else
                "Refresh failed. Check the ZIP or try again later.")
    print(json.dumps({"zip": zip_code, "radius": radius, "max_radius": radio_profile.MAX_RADIUS,
                      "cached": cached, "source_note": note, "count": len(rows), "stations": rows[:MAX_ROWS]},
                     allow_nan=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
