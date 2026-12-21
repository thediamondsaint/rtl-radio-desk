"""Tk-free ADS-B radar stream for Electron: newline `@radio` events on stderr.

`python electron/aircraft_stream.py --radar '<json>'`

The radar settings JSON is an object with exactly these fields:

    source        "live" | "demo"
    gain          number | null          (dB; ignored for demo)
    latitude      number | null          (-90 .. 90)
    longitude     number | null          (-180 .. 180)
    radius_miles  number                 (1 .. 150)
    fps           integer                (1 .. 10)

Standard output is never used; every event is written to standard error using
the shared `electron.radio_bridge` helper/format. Cancellation happens on a
stdin line of `stop`, on EOF, or on SIGTERM/SIGINT, and always terminates the
`rtl_adsb` child in live mode.
"""
import json
import math
import os
import random
import signal
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import radio_profile
from electron.radio_bridge import emit, stop_on_input
from radio_scan import resolve_rtl_power

RADAR_FIELDS = ("source", "gain", "latitude", "longitude", "radius_miles", "fps")
MAX_CONTROL_BYTES = 4096
EARTH_RADIUS_MILES = 3958.76
DEFAULT_GAIN = 38.6
DEFAULT_CENTER = (39.5, -98.35)  # geographic center of the lower 48 US states
TRAIL_SECONDS = 90.0
TRAIL_LIMIT = 12
TRAIL_MAX = 24
TRAIL_INTERVAL = 3.0
DEMO_COUNT = 14
PLANE_FIELDS = ("address", "call", "altitude_ft", "speed_kt", "heading_deg", "position_quality",
                "position", "messages", "seconds_since_seen", "miles", "trail")


@dataclass(frozen=True)
class RadarRequest:
    source: str
    gain: float | None
    latitude: float | None
    longitude: float | None
    radius_miles: float
    fps: int


def _reject_constant(token):
    raise ValueError(f"Radar settings must be valid JSON (unexpected {token})")


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate radar field")
    return result


def _number(value, name, low, high):
    """Accept only finite ints/floats in range; booleans are rejected by type."""
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise ValueError(f"Invalid {name}")
    return float(value)


def _coordinate(value, name, limit):
    return None if value is None else _number(value, name, -limit, limit)


def parse_radar_request(raw):
    """Parse and strictly validate the `--radar` JSON document."""
    if not isinstance(raw, str):
        raise ValueError("Radar settings must be a JSON string")
    if len(raw) > MAX_CONTROL_BYTES:
        raise ValueError("Radar settings are too long")
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as error:
        raise ValueError("Invalid radar settings JSON") from error
    if not isinstance(value, dict):
        raise ValueError("Expected a radar settings object")
    if set(value) != set(RADAR_FIELDS):
        raise ValueError("Expected fields: " + ", ".join(RADAR_FIELDS))
    source = value["source"]
    if source not in ("live", "demo"):
        raise ValueError("Unknown radar source")
    gain_field = value["gain"]
    gain = None if gain_field is None else _number(gain_field, "gain", 0, 100)
    latitude = _coordinate(value["latitude"], "latitude", 90)
    longitude = _coordinate(value["longitude"], "longitude", 180)
    if (latitude is None) != (longitude is None):
        raise ValueError("Provide both latitude and longitude or neither")
    radius = _number(value["radius_miles"], "radius_miles", 1, radio_profile.MAX_RADIUS)
    fps = value["fps"]
    if type(fps) is not int or not 1 <= fps <= 10:
        raise ValueError("Invalid radar frame rate")
    return RadarRequest(source, gain, latitude, longitude, radius, fps)


def air_distance(first, second):
    """Great-circle distance in miles, matching receiver.air_distance."""
    lat1, lon1 = map(math.radians, first)
    lat2, lon2 = map(math.radians, second)
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 7917.52 * math.asin(min(1, math.sqrt(h)))


def offset_point(point, bearing_deg, distance_miles):
    """Project a point along a compass bearing by a great-circle distance."""
    lat0, lon0 = map(math.radians, point)
    angular = distance_miles / EARTH_RADIUS_MILES
    bearing = math.radians(bearing_deg)
    latitude = math.asin(math.sin(lat0) * math.cos(angular)
                         + math.cos(lat0) * math.sin(angular) * math.cos(bearing))
    longitude = lon0 + math.atan2(math.sin(bearing) * math.sin(angular) * math.cos(lat0),
                                  math.cos(angular) - math.sin(lat0) * math.sin(latitude))
    return math.degrees(latitude), ((math.degrees(longitude) + 180) % 360) - 180


def _optional_number(value, digits):
    if value is None:
        return None
    value = float(value)
    return round(value, digits) if math.isfinite(value) else None


def _point(value, digits):
    if value is None:
        return None
    return [round(value[0], digits), round(value[1], digits)]


def plane_record(plane, now, center, radius):
    """One plane's radar record, or None when it is a positioned plane outside the radius."""
    position = plane.position
    miles = air_distance(center, position) if (position is not None and center is not None) else None
    if miles is not None and miles > radius:
        return None
    trail = []
    for stamp, point in plane.trail:
        if now - stamp > TRAIL_SECONDS:
            continue
        if center is not None and air_distance(center, point) > radius:
            continue
        trail.append([round(point[0], 6), round(point[1], 6)])
    return {
        "address": plane.address,
        "call": plane.call,
        "altitude_ft": plane.altitude,
        "speed_kt": _optional_number(plane.speed, 1),
        "heading_deg": _optional_number(plane.heading, 1),
        "position_quality": plane.position_quality,
        "position": _point(position, 6),
        "messages": plane.messages,
        "seconds_since_seen": round(max(0.0, now - plane.last_seen), 1),
        "miles": _optional_number(miles, 2),
        "trail": trail[-TRAIL_LIMIT:],
    }


def snapshot_planes(planes, now, center, radius):
    """Build the sorted plane list: by miles, then address (positionless planes last)."""
    records = [record for record in (plane_record(plane, now, center, radius) for plane in planes)
               if record is not None]
    records.sort(key=lambda record: (record["miles"] if record["miles"] is not None else math.inf,
                                     record["address"]))
    return records


def center_event(center, radius):
    latitude, longitude = center if center is not None else (None, None)
    return {"type": "center", "latitude": latitude, "longitude": longitude, "radius_miles": radius}


@dataclass
class DemoTarget:
    address: str
    call: str
    altitude: int
    speed: float
    orbit_center: tuple
    orbit_radius: float
    phase: float
    omega: float
    direction: int
    heading: float = 0.0
    position: tuple | None = None
    position_quality: str = "Demo"
    messages: int = 0
    last_seen: float = 0.0
    trail: deque = field(default_factory=lambda: deque(maxlen=TRAIL_MAX))


class DemoFeed:
    """Deterministic synthetic radar: no dongle, no hardware, no receiver import."""

    def __init__(self, request, start=None):
        if request.latitude is not None:
            self.center = (request.latitude, request.longitude)
        else:
            self.center = DEFAULT_CENTER
        self.radius = request.radius_miles
        self.started = time.monotonic() if start is None else start
        self.targets = self._build()

    def _build(self):
        center, radius = self.center, self.radius
        targets = []
        for index in range(DEMO_COUNT):
            address = f"{0xA10000 + index * 0x1F3:06X}"
            rng = random.Random(f"adsb-demo:{address}")  # seeded by address; fully reproducible
            orbit_center = offset_point(center, rng.uniform(0, 360), rng.uniform(0, radius * 0.3))
            orbit_radius = rng.uniform(radius * 0.15, radius * 0.5)
            direction = rng.choice((1, -1))
            speed = rng.uniform(120, 520)  # knots
            omega = math.degrees((speed * 1.150779 / 3600.0) / orbit_radius)  # deg of orbit per second
            call = "".join(rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(3)) + f"{rng.randrange(10, 1000)}"
            targets.append(DemoTarget(address=address, call=call,
                                      altitude=rng.randrange(1, 41) * 1000, speed=speed,
                                      orbit_center=orbit_center, orbit_radius=orbit_radius,
                                      phase=rng.uniform(0, 360), omega=omega, direction=direction))
        return targets

    def start(self):
        pass

    def close(self):
        pass

    def pop_error(self):
        return None

    def planes(self, now):
        elapsed = max(0.0, now - self.started)
        rows = []
        for target in self.targets:
            theta = target.phase + target.direction * target.omega * elapsed
            point = offset_point(target.orbit_center, theta, target.orbit_radius)
            target.position = point
            target.heading = (theta + 90 * target.direction) % 360
            target.last_seen = now
            target.messages = int(elapsed) + 1
            if not target.trail or now - target.trail[-1][0] >= TRAIL_INTERVAL:
                target.trail.append((now, point))
            rows.append(target)
        return rows


class RadarCapture:
    """Capture-like object receiver.receive_aircraft attaches its decoder to."""

    def __init__(self):
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.process = None

    def attach(self, process):
        with self.lock:
            self.process = process
            if self.cancelled.is_set() and process.poll() is None:
                process.terminate()

    def stop(self):
        self.cancelled.set()
        with self.lock:
            process = self.process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2.0)
            except Exception:
                try:
                    process.kill()
                except OSError:
                    pass


class LiveFeed:
    """Run receiver.receive_aircraft on a worker thread and expose its latest rows."""

    def __init__(self, executable, request):
        self.executable = executable
        self.center = (request.latitude, request.longitude) if request.latitude is not None else None
        self.radius = request.radius_miles
        self.gain = request.gain
        self.capture = RadarCapture()
        self.lock = threading.Lock()
        self.rows = []
        self.error = None
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        import receiver  # hardware module: imported only for the live path

        def notify(rows):
            with self.lock:
                self.rows = list(rows)

        try:
            receiver.receive_aircraft(self.executable, self.capture, notify, self.center,
                                      self.gain if self.gain is not None else DEFAULT_GAIN)
        except Exception as error:  # surface to the main loop, which exits non-zero
            with self.lock:
                self.error = error

    def planes(self, now):
        with self.lock:
            return list(self.rows)

    def pop_error(self):
        with self.lock:
            error, self.error = self.error, None
            return error

    def close(self):
        self.capture.stop()
        if self.thread is not None:
            self.thread.join(timeout=5)


def resolve_adsb(profile):
    return resolve_rtl_power(profile).with_name("rtl_adsb.exe")


def make_source(request):
    if request.source == "demo":
        return DemoFeed(request)
    executable = resolve_adsb(radio_profile.read_profile())
    if not executable.is_file():
        raise FileNotFoundError(f"rtl_adsb.exe was not found at {executable}")
    return LiveFeed(executable, request)


def install_stop_signals(stop_event):
    def handler(_signum, _frame):
        stop_event.set()

    for name in ("SIGTERM", "SIGINT"):
        number = getattr(signal, name, None)
        if number is None:
            continue
        try:
            signal.signal(number, handler)
        except (ValueError, OSError, RuntimeError):
            pass  # only the main thread may install handlers


def run_radar(request, control_fd=None):
    stop_event = threading.Event()
    install_stop_signals(stop_event)
    source = make_source(request)
    fd = sys.stdin.fileno() if control_fd is None else control_fd
    threading.Thread(target=stop_on_input, args=(fd, stop_event.set), daemon=True).start()
    emit({"type": "status",
          "message": "Starting synthetic ADS-B radar" if request.source == "demo"
                     else "Starting ADS-B radar on 1090 MHz"})
    try:
        source.start()
        emit(center_event(source.center, request.radius_miles))
        interval = 1.0 / request.fps
        next_tick = time.monotonic()
        while not stop_event.is_set():
            now = time.monotonic()
            emit({"type": "aircraft",
                  "planes": snapshot_planes(source.planes(now), now, source.center, request.radius_miles)})
            error = source.pop_error()
            if error is not None:
                raise error
            next_tick += interval
            delay = next_tick - time.monotonic()
            if delay > 0:
                stop_event.wait(delay)
            else:
                next_tick = time.monotonic()
    finally:
        source.close()
    emit({"type": "done", "message": "Stopped."})


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[0] != "--radar":
        raise ValueError("Expected --radar followed by one radar JSON argument")
    run_radar(parse_radar_request(args[1]))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        emit({"type": "error", "message": str(error)})
        sys.exit(1)
