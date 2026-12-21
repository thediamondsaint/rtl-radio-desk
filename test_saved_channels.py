"""Offline checks against the same one-shot command Electron invokes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SIDECAR = Path(__file__).parent / "electron" / "saved_channels.py"


class SavedChannelsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.scans = self.home / "Scans"
        self.scans.mkdir()

    def put(self, label, bookmarks, **metadata):
        path = self.scans / f"{label}-bookmarks.json"
        path.write_text(json.dumps({**metadata, "bookmarks": bookmarks}), encoding="utf-8")
        return path

    def call(self, op, **args):
        result = subprocess.run(
            [sys.executable, str(SIDECAR), json.dumps({"op": op, **args})],
            env={**os.environ, "RADIO_DESK_HOME": str(self.home)},
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_lists_original_files_without_rewriting_or_exposing_paths(self):
        path = self.put("Airband", {
            "Tower Café": {"frequency": 121_500_000.4, "mode": 2, "bandwidth": 10000},
            "bad": {"frequency": float("inf"), "mode": 2},
            "unplayable SDR++ mode": {"frequency": 122_000_000, "mode": 99},
        }, showOnWaterfall=True)
        before = path.read_bytes()
        (self.scans / "FM-bookmarks.json").write_text("not JSON", encoding="utf-8")
        self.assertEqual(self.call("list"), {"result": [
            {"list": "Airband", "name": "Tower Café", "hz": 121_500_000, "mode": "AM"},
        ]})
        self.assertEqual(before, path.read_bytes())

    def test_saves_current_favorite_in_tk_format_without_duplicate_or_metadata_loss(self):
        save = {"hz": 98_500_000, "mode": "WFM"}
        self.assertEqual(self.call("save", **save), {"result": None})
        path = self.scans / "Favorites-bookmarks.json"
        entry = {"frequency": 98_500_000, "mode": 1, "bandwidth": 150000}
        self.assertEqual(json.loads(path.read_text()), {"bookmarks": {"98.5 MHz WFM": entry}})
        entry["comment"] = "keep this"
        self.put("Favorites", {"My station": entry}, showOnWaterfall=True)
        self.assertEqual(self.call("save", **save), {"result": None})
        self.assertEqual(json.loads(path.read_text()), {
            "showOnWaterfall": True, "bookmarks": {"My station": entry},
        })

    def test_save_rejects_bad_tuning_and_does_not_overwrite_corrupt_library(self):
        path = self.scans / "Favorites-bookmarks.json"
        for args in ({"hz": True, "mode": "AM"}, {"hz": 499_999, "mode": "AM"},
                     {"hz": 121_500_000, "mode": "bad"}, {"hz": 121_500_000, "mode": "AM", "path": "evil"}):
            self.assertIn("error", self.call("save", **args))
        self.assertFalse(path.exists())
        path.write_bytes(b"corrupt original")
        self.assertIn("error", self.call("save", hz=121_500_000, mode="AM"))
        self.assertEqual(path.read_bytes(), b"corrupt original")

    def test_save_does_not_clobber_a_different_bookmark_with_the_generated_name(self):
        existing = {"frequency": 95_500_000, "mode": 1, "bandwidth": 150000}
        path = self.put("Favorites", {"98.5 MHz WFM": existing})
        self.assertEqual(self.call("save", hz=98_500_000, mode="WFM"), {"result": None})
        bookmarks = json.loads(path.read_text())["bookmarks"]
        self.assertEqual(bookmarks["98.5 MHz WFM"], existing)
        self.assertEqual(bookmarks["98.5 MHz WFM (2)"]["frequency"], 98_500_000)

    def test_rename_delete_only_selected_entry_preserving_the_rest(self):
        entry = {"frequency": 121_500_000, "mode": 2, "bandwidth": 10_000, "note": "test"}
        other = {"frequency": 122_000_000, "mode": 99}
        invalid = {"frequency": -1, "mode": 2}
        path = self.put("Airband", {"Tower": entry, "Hidden": other, "Invalid": invalid}, metadata=[1, 2])
        duplicate = self.put("Other", {"Tower": entry})
        before = duplicate.read_bytes()
        self.assertEqual(self.call("rename", list="Airband", name="Tower", newName=" Café "), {"result": None})
        saved = json.loads(path.read_text())
        self.assertEqual(saved, {"metadata": [1, 2], "bookmarks": {"Café": entry, "Hidden": other, "Invalid": invalid}})
        for new_name in (" ", "Hidden"):
            self.assertIn("error", self.call("rename", list="Airband", name="Café", newName=new_name))
        self.assertEqual(json.loads(path.read_text()), saved)
        self.assertEqual(self.call("delete", list="Airband", name="Café"), {"result": None})
        self.assertIn("error", self.call("delete", list="Airband", name="Café"))
        self.assertEqual(json.loads(path.read_text()), {"metadata": [1, 2], "bookmarks": {"Hidden": other, "Invalid": invalid}})
        self.assertEqual(duplicate.read_bytes(), before)

    def test_only_legacy_lists_are_mutable_and_traversal_does_not_escape(self):
        path = self.home / "Outside-bookmarks.json"
        path.write_bytes(b'{"bookmarks":{"Sentinel":{"frequency":123000000,"mode":2}}}')
        for label in ("../Outside", r"..\Outside", str(path), "Airband:stream", "Unknown"):
            self.assertIn("error", self.call("delete", list=label, name="Sentinel"))
        self.assertEqual(path.read_bytes(), b'{"bookmarks":{"Sentinel":{"frequency":123000000,"mode":2}}}')

    def test_linked_bookmarks_are_not_loaded_or_mutated(self):
        path = self.home / "Outside-bookmarks.json"
        path.write_text('{"bookmarks":{"Sentinel":{"frequency":123000000,"mode":2}}}')
        try:
            (self.scans / "Favorites-bookmarks.json").symlink_to(path)
        except (NotImplementedError, OSError) as error:
            self.skipTest(str(error))
        self.assertEqual(self.call("list"), {"result": []})
        self.assertIn("error", self.call("delete", list="Favorites", name="Sentinel"))
        self.assertIn("error", self.call("save", hz=123_000_000, mode="AM"))

    def test_linked_scans_directory_is_not_used(self):
        self.scans.rmdir()
        target = self.home / "Other"
        target.mkdir()
        original = target / "Favorites-bookmarks.json"
        original.write_text('{"bookmarks":{"Sentinel":{"frequency":123000000,"mode":2}}}')
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(self.scans))
        else:
            self.scans.symlink_to(target, target_is_directory=True)
        before = original.read_bytes()
        self.assertEqual(self.call("list"), {"result": []})
        self.assertIn("error", self.call("delete", list="Favorites", name="Sentinel"))
        self.assertIn("error", self.call("save", hz=123_000_000, mode="AM"))
        self.assertEqual(original.read_bytes(), before)

    def test_exports_one_sdrpp_library_without_touching_originals(self):
        tower = {"frequency": 121_500_000, "mode": 2, "bandwidth": 10000}
        other = {"frequency": 162_550_000, "mode": 0, "bandwidth": 12500}
        hidden = {"frequency": 99_000_000, "mode": 99, "bandwidth": 1000}
        paths = [self.put("A", {"Common": tower}), self.put("B", {"Common": tower}),
                 self.put("C", {"Common": other, "Hidden": hidden, "Invalid": {"frequency": -1, "mode": 0},
                                "Non-JSON metadata": {**other, "bandwidth": float("inf")}})]
        before = [path.read_bytes() for path in paths]
        self.assertEqual(self.call("export"), {"result": {"bookmarks": {
            "Common": tower, "Common (C 2)": other, "Hidden": hidden,
        }}})
        self.assertIn("error", self.call("export", destination=str(paths[0])))
        self.assertEqual([path.read_bytes() for path in paths], before)
