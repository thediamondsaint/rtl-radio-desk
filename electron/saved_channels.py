"""One-shot, headless Saved Channels service for the Electron main process."""
import json
from pathlib import Path
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import radio_profile
from radio_scan import MODES

SUFFIX = "-bookmarks.json"
MODE_NAMES = {number: name for name, (number, _) in MODES.items()}
SCANS = radio_profile.DATA_HOME / "Scans"


def ordinary(path, kind):
    """Do not follow symlinks or Windows junctions/reparse points."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (kind(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def valid_label(label):
    return (isinstance(label, str) and 0 < len(label) <= 240 and
            not any(c in '<>:"/\\|?*' or ord(c) < 32 for c in label))


def sources():
    if not ordinary(SCANS, stat.S_ISDIR):
        return
    for path in sorted(SCANS.glob(f"*{SUFFIX}")):
        label = path.name.removesuffix(SUFFIX)
        if path.name.endswith(SUFFIX) and valid_label(label) and ordinary(path, stat.S_ISREG):
            yield label, path


def read_library(path):
    with path.open(encoding="utf-8-sig") as stream:
        library = json.load(stream)
    if not isinstance(library, dict) or not isinstance(library.get("bookmarks"), dict):
        raise ValueError("Invalid bookmarks file.")
    return library


def valid_entry(entry):
    if not isinstance(entry, dict):
        return False
    hz = entry.get("frequency")
    return (type(hz) in (int, float) and 0 <= hz <= 1_766_000_000
            and type(entry.get("mode")) is int)


def libraries():
    for label, path in sources():
        try:
            yield label, read_library(path)["bookmarks"]
        except (OSError, ValueError, RecursionError):
            continue


def list_channels():
    return [dict(list=label, name=name, hz=round(entry["frequency"]), mode=MODE_NAMES[entry["mode"]])
            for label, bookmarks in libraries() for name, entry in sorted(bookmarks.items())
            if valid_entry(entry) and entry["mode"] in MODE_NAMES]


def export_library():
    combined = {}
    for label, bookmarks in libraries():
        for name, entry in bookmarks.items():
            if not valid_entry(entry):
                continue
            try:
                json.dumps(entry, allow_nan=False)
            except (ValueError, RecursionError):
                continue
            unique, suffix = name, 2
            while unique in combined and combined[unique] != entry:
                unique = f"{name} ({label} {suffix})"
                suffix += 1
            combined[unique] = entry
    return {"bookmarks": combined}


def matches(request, op, *keys):
    return isinstance(request, dict) and request.get("op") == op and request.keys() == {"op", *keys}


def save_favorite(hz, mode):
    if type(hz) is not int or not 500_000 <= hz <= 1_766_000_000 or not isinstance(mode, str) or mode not in MODES:
        raise ValueError("Enter a frequency from 0.5 to 1766 MHz and choose a valid mode.")
    SCANS.mkdir(parents=True, exist_ok=True)
    if not ordinary(SCANS, stat.S_ISDIR):
        raise ValueError("Invalid scan folder.")
    path = SCANS / f"Favorites{SUFFIX}"
    try:
        path.lstat()
    except FileNotFoundError:
        library = {"bookmarks": {}}
    else:
        if not ordinary(path, stat.S_ISREG):
            raise ValueError("Invalid favorites file.")
        library = read_library(path)
    bookmarks = library["bookmarks"]
    number, bandwidth = MODES[mode]
    if any(valid_entry(entry) and (entry["frequency"], entry["mode"]) == (hz, number)
           for entry in bookmarks.values()):
        return
    base = f"{hz / 1e6:.6f}".rstrip("0").rstrip(".") + f" MHz {mode}"
    name, suffix = base, 2
    while name in bookmarks:
        name = f"{base} ({suffix})"
        suffix += 1
    bookmarks[name] = dict(frequency=hz, mode=number, bandwidth=bandwidth)
    radio_profile.write_json(path, library)


def edit_bookmark(label, name, *, new_name=None, delete=False):
    if not valid_label(label) or not isinstance(name, str) or len(name) > 1024:
        raise ValueError("Select a saved channel first.")
    # Match an actual list, not an interpreted filesystem path.
    path = dict(sources()).get(label)
    if path is None:
        raise ValueError("Saved channel list no longer exists.")
    library = read_library(path)
    bookmarks = library["bookmarks"]
    entry = bookmarks.get(name)
    if not valid_entry(entry) or entry["mode"] not in MODE_NAMES:
        raise ValueError("Saved channel no longer exists.")
    if not delete:
        if not isinstance(new_name, str) or len(new_name) > 1024 or not (new_name := new_name.strip()):
            raise ValueError("Enter a bookmark name.")
        if new_name == name:
            return
        if new_name in bookmarks:
            raise ValueError("A bookmark with that name already exists in this list.")
        bookmarks[new_name] = entry
    del bookmarks[name]
    radio_profile.write_json(path, library)


def run(request):
    if matches(request, "list"):
        return list_channels()
    if matches(request, "export"):
        return export_library()
    if matches(request, "save", "hz", "mode"):
        return save_favorite(request["hz"], request["mode"])
    if matches(request, "rename", "list", "name", "newName"):
        return edit_bookmark(request["list"], request["name"], new_name=request["newName"])
    if matches(request, "delete", "list", "name"):
        return edit_bookmark(request["list"], request["name"], delete=True)
    raise ValueError("Invalid Saved Channels request.")


if __name__ == "__main__":
    try:
        reply = {"result": run(json.loads(sys.argv[1]))}
    except ValueError as error:
        reply = {"error": str(error)}
    except (OSError, IndexError, RecursionError):
        reply = {"error": "Could not access saved channels."}
    print(json.dumps(reply))
