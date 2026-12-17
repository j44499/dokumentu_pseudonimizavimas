"""icon.svg -> msix/Assets/*.png, the MSIX package's tile and taskbar images: python make_store_assets.py
(needs rsvg-convert). The PNGs are kept in git, so the Windows build needs no SVG tools. Names follow the MSIX
resource qualifiers (scale-N, targetsize-N, altform-unplated); packaging/windows/msix.py indexes them with makepri."""
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "msix" / "Assets"
FILES = {}
for scale in (100, 125, 150, 200, 400):
    FILES[f"Square44x44Logo.scale-{scale}.png"] = (44 * scale // 100, 0)
    FILES[f"Square150x150Logo.scale-{scale}.png"] = (150 * scale // 100, 0.2)  # tile: icon with a margin
    FILES[f"StoreLogo.scale-{scale}.png"] = (50 * scale // 100, 0)
for size in (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 256):
    FILES[f"Square44x44Logo.targetsize-{size}.png"] = (size, 0)
    FILES[f"Square44x44Logo.targetsize-{size}_altform-unplated.png"] = (size, 0)
    FILES[f"Square44x44Logo.targetsize-{size}_altform-lightunplated.png"] = (size, 0)

ASSETS.mkdir(parents=True, exist_ok=True)
for old in ASSETS.glob("*.png"):
    old.unlink()
svg = (HERE / "icon.svg").read_text(encoding="utf-8")
for name, (size, margin) in FILES.items():
    pad = 64 * margin / (1 - 2 * margin) if margin else 0
    padded = svg.replace('viewBox="0 0 64 64"', f'viewBox="{-pad} {-pad} {64 + 2 * pad} {64 + 2 * pad}"')
    png = subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size)], input=padded.encode(), check=True,
                         capture_output=True).stdout
    (ASSETS / name).write_bytes(png)
print(f"{len(FILES)} images in {ASSETS}")
