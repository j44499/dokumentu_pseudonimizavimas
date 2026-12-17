"""Runs the extraction box (maskcore/boxes/extract; its limits are in box.toml), and other boxes that take a file
(run_box). Never parses content in this process."""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from maskcore import runner
from maskcore import surya

TIMEOUT = 240  # wall-clock limit; large PDFs. OCR is not done here (scans are queued for the OCR worker)


class ExtractionError(Exception):
    pass


def run(kind, data, filename="", timeout=TIMEOUT):
    return run_box("extract", [kind, filename], data, timeout, {"MASKCORE_OCR_READY": "1" if surya.available() else "0"})


def run_box(name, args, data, timeout=TIMEOUT, env=()):
    """A box's JSON answer for `data` on its input. Its error output is never read (it may quote the file)."""
    tmp = str(Path(tempfile.mkdtemp(prefix="maskcore-box-")).resolve())  # /private/var, not /var: the sandbox sees real paths
    try:
        with tempfile.TemporaryFile() as src, tempfile.TemporaryFile() as out:
            src.write(data)
            src.seek(0)
            try:
                p = runner.run(name, args, tmp=tmp, timeout=timeout,
                               env={"LANG": "C.UTF-8", "TMPDIR": tmp, "HOME": tmp, "PATH": "/usr/bin:/bin", **dict(env)},
                               stdin=src, stdout=out, stderr=subprocess.DEVNULL)
            except subprocess.TimeoutExpired:
                raise ExtractionError("extraction timed out") from None
            if p.returncode:
                raise ExtractionError(f"extraction worker failed ({p.returncode})")
            out.seek(0)
            try:
                return json.load(out)
            except ValueError:
                raise ExtractionError("extraction worker returned invalid data") from None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
