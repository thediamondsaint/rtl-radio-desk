"""Draw the Radio Desk app icon (multi-size .ico, stdlib only) and write it to assets/."""
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).with_name("assets") / "radio-desk.ico"
SIZES = (256, 128, 64, 48, 32, 16)


def rounded_square(x, y, size, radius):
    """True when the pixel sits inside a rounded square of the given size."""
    r = radius
    cx = min(max(x, r), size - 1 - r)
    cy = min(max(y, r), size - 1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r or (r <= x < size - r) or (r <= y < size - r)


def blend(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def pixel(x, y, size):
    """One RGBA pixel of the icon: mint-to-blue tile, dark dish, three signal arcs."""
    if not rounded_square(x, y, size, size * 0.22):
        return (0, 0, 0, 0)
    shade = blend((110, 231, 199), (47, 127, 191), (x + y) / (2 * size))
    cx, cy = size / 2, size * 0.66
    distance = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
    # Radiating signal arcs centred on the receiver dot.
    for ratio in (0.22, 0.33, 0.44):
        if abs(distance - size * ratio) < size * 0.030:
            return (11, 17, 22, 255)
    if distance < size * 0.125:
        return (11, 17, 22, 255)
    return (*shade, 255)


def png(size):
    rows = []
    for y in range(size):
        row = bytearray(b"\x00")
        for x in range(size):
            row.extend(pixel(x, y, size))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    images = [(size, png(size)) for size in SIZES]
    directory = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, payload = b"", b""
    for size, data in images:
        entries += struct.pack("<BBBBHHII", 0 if size == 256 else size, 0 if size == 256 else size,
                               0, 0, 1, 32, len(data), offset)
        payload += data
        offset += len(data)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(directory + entries + payload)
    print(f"{OUT} ({OUT.stat().st_size} bytes, {len(images)} sizes)")


if __name__ == "__main__":
    main()
