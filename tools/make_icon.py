"""Draws JARVIS's app icon (a cyan reactor ring) as PNGs and a Windows .ico. Standard library only.
Run once: python3 tools/make_icon.py  (the results are committed in ui/)."""
import math
import struct
import zlib
from pathlib import Path

UI = Path(__file__).resolve().parent.parent / "ui"


def draw(n: int) -> bytes:
    rows = []
    c = (n - 1) / 2
    for y in range(n):
        row = bytearray([0])
        for x in range(n):
            dx, dy = (x - c) / n, (y - c) / n
            r = math.hypot(dx, dy)
            a = (math.degrees(math.atan2(dy, dx)) + 360) % 360
            bg = 0.5 - r                                   # rounded dark tile
            alpha = 255 if r < 0.48 else max(0, int(255 * (0.5 - r) / 0.02)) if r < 0.5 else 0
            col = (6, 14, 24)
            ring = abs(r - 0.33) < 0.035                   # outer ring
            tick = abs(r - 0.40) < 0.02 and int(a // 15) % 2 == 0   # dashed ticks
            core = r < 0.14                                # glowing core
            glow = max(0.0, 1 - r / 0.22)
            if ring or tick:
                col = (64, 214, 255)
            elif core:
                col = (190, 245, 255)
            elif glow:
                k = glow * 0.6
                col = tuple(int(b + (t - b) * k) for b, t in zip(col, (64, 214, 255)))
            _ = bg
            row += bytes((*col, alpha))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ico(pngs: dict[int, bytes]) -> bytes:
    head = struct.pack("<HHH", 0, 1, len(pngs))
    off = 6 + 16 * len(pngs)
    dirs, body = b"", b""
    for n, p in pngs.items():
        dirs += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(p), off + len(body))
        body += p
    return head + dirs + body


if __name__ == "__main__":
    for n in (192, 512):
        (UI / f"icon-{n}.png").write_bytes(draw(n))
    (UI / "jarvis.ico").write_bytes(ico({n: draw(n) for n in (16, 32, 48, 256)}))
    print("wrote ui/icon-192.png, ui/icon-512.png, ui/jarvis.ico")
