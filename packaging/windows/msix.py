"""Packs the built program (packaging/windows/build.py) as an MSIX for the Microsoft Store (on Windows, with the
Windows SDK's makepri and makeappx):

    python packaging/windows/msix.py OUT VERSION        VERSION like 1.0.0.0 (the last number must be 0 for the Store)

Takes OUT/Dokumentu-pseudonimizavimas/, adds msix/AppxManifest.xml, the images in msix/Assets and their index
(resources.pri), names the launcher DokumentuPseudonimizavimas.exe (an ASCII name for the manifest; the launcher
finds its folder itself) and writes OUT/Dokumentu-pseudonimizavimas-VERSION-x64.msix, unsigned: the Store signs it.
"""
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "Dokumentu-pseudonimizavimas"
EXE = "Dokumentų pseudonimizavimas.exe"


def sdk_tool(name):
    kits = Path(r"C:\Program Files (x86)\Windows Kits\10\bin")
    found = sorted(kits.glob(rf"10.*\x64\{name}"), key=lambda p: [int(x) for x in p.parent.parent.name.split(".")])
    if not found:
        sys.exit(f"{name} not found in {kits}")
    return str(found[-1])


def main(out, version):
    if not re.fullmatch(r"\d+\.\d+\.\d+\.0", version):
        sys.exit(f"version {version!r}: use four numbers ending in .0, like 1.0.0.0")
    app = out / NAME
    stage = out / "msix-stage"
    if stage.exists():
        shutil.rmtree(stage)
    shutil.copytree(app, stage, ignore=shutil.ignore_patterns("__pycache__"))  # left by build.py's check
    (stage / EXE).rename(stage / "DokumentuPseudonimizavimas.exe")
    manifest = (HERE / "msix" / "AppxManifest.xml").read_text(encoding="utf-8").replace("VERSION", version)
    # Only the manifest and the images are indexed: indexing the whole program would put every file in the PRI.
    pri = out / "msix-pri"
    if pri.exists():
        shutil.rmtree(pri)
    shutil.copytree(HERE / "msix" / "Assets", pri / "Assets")
    (pri / "AppxManifest.xml").write_text(manifest, encoding="utf-8")
    makepri = sdk_tool("makepri.exe")
    subprocess.run([makepri, "createconfig", "/cf", str(pri / "priconfig.xml"), "/dq", "lt-LT", "/pv", "10.0.0", "/o"],
                   check=True)
    subprocess.run([makepri, "new", "/pr", str(pri), "/cf", str(pri / "priconfig.xml"), "/mn",
                    str(pri / "AppxManifest.xml"), "/of", str(pri / "resources.pri"), "/o"], check=True)
    shutil.copytree(pri / "Assets", stage / "Assets")
    shutil.copy2(pri / "resources.pri", stage / "resources.pri")
    (stage / "AppxManifest.xml").write_text(manifest, encoding="utf-8")
    target = out / f"{NAME}-{version}-x64.msix"
    subprocess.run([sdk_tool("makeappx.exe"), "pack", "/d", str(stage), "/p", str(target), "/o"], check=True)
    print(f"{target}: {target.stat().st_size // 2**20} MB")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), sys.argv[2])
