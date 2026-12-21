"""Exercise the Nearby FM CLI against synthetic legacy profile and cache files."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parent
CLI = ROOT / "electron" / "fm_directory.py"


class FMDirectoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.profile = {"zip": "00001", "radius": 20, "place": "Fixture"}
        self.write("profile.json", self.profile)
        self.catalog: dict[str, object] = {
            "zip": "00001", "center": [0, 0], "max_radius": 150,
            "source_note": "Synthetic station directory.",
            "stations": [
                self.station("TEST-FAR", 100_100_000, 1),
                self.station("TEST-NEAR-HI", 102_100_000, 0.1),
                self.station("TEST-NEAR-LO", 91_100_000, 0.1, format="Fixture format"),
            ],
        }
        self.write("fm-directory.json", self.catalog)

    @staticmethod
    def station(call, hz, lat, **extra):
        return dict(call=call, frequency_hz=hz, city="Fixture, ZZ", latitude=lat,
                    longitude=0, **extra)

    def write(self, name, value):
        (self.home / name).write_text(json.dumps(value), encoding="utf-8")

    def run_cli(self, *args, configure=""):
        # Check the headless/no-network boundary even on lookup failures.
        script = """
import runpy, sys
sys.modules['tkinter'] = None
import radio_profile

def forbidden(*args, **kwargs):
    raise AssertionError('Unexpected network request')

radio_profile.request = forbidden
""" + configure + "\nrunpy.run_path(sys.argv.pop(1), run_name='__main__')"
        return subprocess.run([sys.executable, "-X", "utf8", "-c", script, str(CLI), *args],
                              cwd=ROOT, env={**os.environ, "RADIO_DESK_HOME": str(self.home)},
                              capture_output=True, encoding="utf-8", timeout=10)

    def test_profile_cache_returns_nearest_first_with_distances(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual((value["zip"], value["radius"], value["count"]), ("00001", 20, 2))
        self.assertEqual(value["source_note"], self.catalog["source_note"])
        self.assertEqual([s["call"] for s in value["stations"]], ["TEST-NEAR-LO", "TEST-NEAR-HI"])
        self.assertAlmostEqual(value["stations"][0]["miles"], 6.91, places=2)
        self.assertEqual(value["stations"][0]["format"], "Fixture format")
        self.assertEqual(json.loads((self.home / "profile.json").read_text()), self.profile)

    def test_other_zip_does_not_use_old_cache_or_fetch(self):
        cache = (self.home / "fm-directory.json").read_bytes()
        result = self.run_cli("--zip", "00002", "--radius", "8.5")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual((data["zip"], data["radius"], data["cached"], data["stations"]),
                         ("00002", 8.5, False, []))
        self.assertIn("Refresh", data["source_note"])
        self.assertEqual((self.home / "fm-directory.json").read_bytes(), cache)

    def test_invalid_input_does_not_reach_catalog(self):
        for args in [("--zip", "0001"), ("--zip", "１２３４５"), ("--radius", "nan"),
                     ("--radius", "0"), ("--radius", "151")]:
            with self.subTest(args=args):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertNotIn("Unexpected network request", result.stderr)

    def test_malformed_station_rows_do_not_break_good_stations(self):
        stations = self.catalog["stations"]
        assert isinstance(stations, list)
        stations.extend([None, self.station("TEST-NONFM", 500_000, 0),
                         self.station("TEST-BAD-LAT", 91_500_000, "NaN")])
        self.write("fm-directory.json", self.catalog)
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["count"], 2)

    def test_direct_cli_caps_result_rows_without_hiding_total(self):
        (self.home / "profile.json").unlink()
        self.catalog["stations"] = [self.station(f"TEST-{index}", 99_100_000, 0) for index in range(2001)]
        self.write("fm-directory.json", self.catalog)
        result = subprocess.run([sys.executable, str(CLI), "--zip", "00001", "--radius", "1"],
                                cwd=CLI.parent, env={**os.environ, "RADIO_DESK_HOME": str(self.home)},
                                capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual((data["count"], len(data["stations"])), (2001, 2000))

    def test_explicit_refresh_reuses_legacy_catalog_writer(self):
        with zipfile.ZipFile(self.home / "US-zcta-gazetteer.zip", "w") as archive:
            archive.writestr("zcta.txt", "GEOID|INTPTLAT|INTPTLONG\n00002|0|0\n")
        configure = """
import io, json

def synthetic_request(url, timeout=15):
    assert url.startswith(radio_profile.NATIONAL + '/query?')
    return io.StringIO(json.dumps({"features": [{"attributes": {"CALLSIGN":"TEST-REFRESH",
        "FREQUENCY":"99.9", "CITY":"FIXTURE", "STATE":"ZZ"}, "geometry":{"x":0,"y":0}}]}))

radio_profile.request = synthetic_request
"""
        result = self.run_cli("--zip", "00002", "--radius", "10", "--refresh", configure=configure)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual((data["cached"], data["stations"][0]["call"]), (True, "TEST-REFRESH"))
        self.assertEqual(json.loads((self.home / "fm-directory.json").read_text())["zip"], "00002")
        self.assertEqual(json.loads((self.home / "profile.json").read_text()), self.profile)

    def test_refresh_failure_keeps_matching_cache(self):
        cache = (self.home / "fm-directory.json").read_bytes()
        result = self.run_cli("--refresh", configure="""
def unavailable(*args, **kwargs):
    raise OSError('fixture service unavailable')

radio_profile.request = unavailable
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual((data["cached"], data["count"]), (True, 2))
        self.assertIn("Refresh failed", data["source_note"])
        self.assertEqual((self.home / "fm-directory.json").read_bytes(), cache)


if __name__ == "__main__":
    unittest.main()
