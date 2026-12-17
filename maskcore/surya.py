"""OCR with Surya 2.5 (Datalab), run locally through llama.cpp. Slow (about 90 s a page): a program
should run it in the background, not while the user waits.

Chosen 2026-12-02 over Tesseract and Apple Vision: on a real scanned contract it read names, account
numbers and phone numbers correctly where the others did not. Model licence (.models/surya/LICENSE-model):
free below $5M revenue or funding a year, and not for a product competing with Datalab's.

Runs in its box (maskcore/boxes/ocr/box.toml): network only on this computer's loopback (Surya talks to the
llama.cpp server it starts), writes only to a private temporary folder and the system's per-user cache folder.
"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from maskcore import paths, runner

CLI = paths.SURYA_ENV / "bin" / "surya_ocr"
MODEL = paths.SURYA_MODELS / "surya-2.5.gguf"
MMPROJ = paths.SURYA_MODELS / "surya-2.5-mmproj.gguf"
SERVER = paths.LLAMA_CPP / "llama-server"
SECONDS_PER_PAGE = 240  # time limit; measured about 90 s a page


class SuryaError(Exception):
    pass


def available():
    return os.environ.get("MASKCORE_OCR") != "off" and all(p.exists() for p in (CLI, MODEL, MMPROJ, SERVER))


def read(data, suffix, pages=None):
    """{page number (from 1): text}. `pages` limits a PDF to those pages (from 1). Runs the OCR box
    (maskcore/boxes/ocr, rules in box.toml) with Surya's environment; its answer is checked like any untrusted input."""
    if not available():
        raise SuryaError("Surya is not installed")
    tmp = Path(tempfile.mkdtemp(prefix="maskcore-surya-")).resolve()
    try:
        env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp), "XDG_CACHE_HOME": str(tmp), "TMPDIR": str(tmp),
               "LANG": "C.UTF-8", "HF_HUB_OFFLINE": "1", "SURYA_INFERENCE_BACKEND": "llamacpp",
               "LLAMA_CPP_BINARY": str(SERVER), "SURYA_GGUF_LOCAL_MODEL_PATH": str(MODEL),
               "SURYA_GGUF_LOCAL_MMPROJ_PATH": str(MMPROJ)}
        try:
            p = runner.run("ocr", [suffix, ",".join(str(p) for p in pages or [])], tmp=tmp, env=env, input=data,
                           capture_output=True, timeout=60 + SECONDS_PER_PAGE * len(pages or [1]))
        except subprocess.TimeoutExpired:
            raise SuryaError("Surya timed out") from None
        if p.returncode:  # its log may quote the text: never shown
            raise SuryaError(f"Surya failed ({p.returncode})")
        try:
            out = {int(n): t for n, t in json.loads(p.stdout).items()}
        except (ValueError, AttributeError, TypeError):
            raise SuryaError("Surya returned invalid data") from None
        if not all(isinstance(t, str) for t in out.values()):
            raise SuryaError("Surya returned invalid data")
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
