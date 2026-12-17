"""Builds the portable Windows program (on Windows, with Python 3.14 and pip):

    python packaging/windows/build.py OUT MODELS_ZIP LAUNCHER_EXE

OUT/Dokumentu-pseudonimizavimas/ gets:
    Dokumentų pseudonimizavimas.exe   the launcher (packaging/windows/launcher.c)
    python/                           Python's embeddable build (python.org, SHA-256 checked) with the locked
                                      packages (deps/app.lock, deps/mask-onnx.lock: exact versions, SHA-256 checked)
    app/                              maskcore and maskapp
    models/                           the release "models-v1" (masking model, dictionary; SHA-256 checked)
    LICENSE, NOTICE, README.md, PRIVACY.md
then runs a check with the built Python (imports, two test documents masked as the program does) and packs
OUT/Dokumentu-pseudonimizavimas-windows-x64.zip. Nothing is installed on the computer: the folder is the program.
"""
import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

PYTHON = ("3.14.11", "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964")  # python.org's SHA-256
MODELS = "22153d772a0f2feb1ffcaa1a15021f4a1b77cf60335031ec4562d5369cb17f16"  # release models-v1: models-v1.zip
NAME = "Dokumentu-pseudonimizavimas"
EXE = "Dokumentų pseudonimizavimas.exe"
ROOT = Path(__file__).resolve().parents[2]


def checked(data, sha, what):
    got = hashlib.sha256(data).hexdigest()
    if got != sha:
        sys.exit(f"{what}: SHA-256 {got}, expected {sha}")
    return data


def build(out, models_zip, launcher):
    app = out / NAME
    if app.exists():
        shutil.rmtree(app)
    py = app / "python"
    version, sha = PYTHON
    url = f"https://www.python.org/ftp/python/{version}/python-{version}-embed-amd64.zip"
    with urllib.request.urlopen(url, timeout=120) as r:
        zipfile.ZipFile(io.BytesIO(checked(r.read(), sha, url))).extractall(py)
    pth = next(py.glob("python3*._pth"))
    pth.write_text(f"{pth.stem}.zip\n.\n..\\app\nLib\\site-packages\nimport site\n", encoding="utf-8")
    for lock in ("deps/app.lock", "deps/mask-onnx.lock"):
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                        "--require-hashes", "--no-deps", "--prefer-binary", "--no-compile",
                        "--target", str(py / "Lib" / "site-packages"), "-r", str(ROOT / lock)], check=True)
    shutil.rmtree(py / "Lib" / "site-packages" / "bin", ignore_errors=True)  # command-line tools: not used
    for code in ("maskcore", "maskapp"):
        shutil.copytree(ROOT / code, app / "app" / code, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    with zipfile.ZipFile(io.BytesIO(checked(Path(models_zip).read_bytes(), MODELS, "models-v1.zip"))) as z:
        z.extractall(out / "models-unpacked")
    shutil.move(out / "models-unpacked" / "models-v1", app / "models")
    shutil.rmtree(out / "models-unpacked")
    shutil.copy2(launcher, app / EXE)
    for f in ("LICENSE", "NOTICE", "README.md", "PRIVACY.md"):
        shutil.copy2(ROOT / f, app / f)
    return app


def check(app):
    """With the built Python, as the launcher starts it: the window's packages load (.NET included), and two test
    documents are masked by the worker the program uses, through its boxes and the ONNX model."""
    env = {**os.environ, "MASKCORE_MODELS": str(app / "models"), "MASKCORE_MASK_MODEL": str(app / "models" / "masking"),
           "MASKCORE_MASK_PYTHON": str(app / "python" / "python.exe")}
    python = str(app / "python" / "python.exe")
    subprocess.run([python, "-I", "-c", "import webview, clr, onnxruntime, tokenizers, pypdfium2, maskapp.api"],
                   env=env, check=True, cwd=app)
    for name in ("formal.docx", "formal.pdf"):
        job = {"name": name, "data": base64.b64encode((ROOT / "tests" / "files" / name).read_bytes()).decode(),
               "mapping": {}, "added": []}
        r = subprocess.run([python, "-I", "-m", "maskapp.worker"], input=json.dumps(job).encode(), env=env,
                           capture_output=True, cwd=app, timeout=600)
        answer = json.loads(r.stdout or b"{}")
        mapping = (answer.get("result") or {}).get("mapping") or {}
        print(f"check {name}: status {answer.get('status')}, {len(mapping)} masks")
        if answer.get("status") != "paruošta" or not mapping:  # maskapp.api.DONE
            sys.exit(f"check {name} failed: {r.stderr.decode(errors='replace')[-3000:]}")


def pack(out, app):
    target = out / f"{NAME}-windows-x64.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(app.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                z.write(f, f.relative_to(out))
    print(f"{target}: {target.stat().st_size // 2**20} MB")


if __name__ == "__main__":
    out, models_zip, launcher = Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3]
    out.mkdir(parents=True, exist_ok=True)
    app = build(out, models_zip, launcher)
    check(app)
    pack(out, app)
