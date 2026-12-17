"""icon.svg -> maskapp/static/app.ico (16 to 256 px, PNG entries): python make_icon.py (needs rsvg-convert).
The .ico is kept in git (the window and the launcher use it), so the Windows build needs no SVG tools."""
import struct
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

pngs = [subprocess.run(["rsvg-convert", "-w", str(s), "-h", str(s), str(HERE / "icon.svg")], check=True,
                       capture_output=True).stdout for s in SIZES]
out = struct.pack("<HHH", 0, 1, len(SIZES))
offset = 6 + 16 * len(SIZES)
for s, png in zip(SIZES, pngs):
    out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(png), offset)
    offset += len(png)
(HERE.parent.parent / "maskapp" / "static" / "app.ico").write_bytes(out + b"".join(pngs))
print("app.ico:", len(out) + sum(map(len, pngs)), "bytes")
