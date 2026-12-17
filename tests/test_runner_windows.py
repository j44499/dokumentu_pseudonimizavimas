"""The Windows runner (maskcore/runner/windows.py): Job objects. Runs on Windows only (GitHub Actions)."""
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

PY = sys.executable


class Box(dict):
    """The part of runner.Box that windows.run uses."""
    def __init__(self, code, **limits):
        super().__init__(limits)
        self.code = code

    def command(self, args):
        return [PY, "-I", "-c", self.code, *args]


def run(box, tmp_path, timeout=30, **kw):
    from maskcore.runner import windows
    return windows.run(box, [], tmp=tmp_path, timeout=timeout, env={}, capture_output=True, text=True, **kw)


def test_a_box_runs_and_answers(tmp_path):
    p = run(Box("import sys; print(sys.stdin.read().upper())"), tmp_path, input="sveiki")
    assert p.returncode == 0 and p.stdout.strip() == "SVEIKI"


def test_memory_limit_stops_a_greedy_box(tmp_path):
    p = run(Box("x = bytearray(400 * 1024 * 1024); print('got it')", memory_mb=100), tmp_path)
    assert p.returncode != 0 and "got it" not in p.stdout


def test_processor_time_limit_stops_a_busy_box(tmp_path):
    t0 = time.time()
    p = run(Box("while True: pass", cpu_seconds=2), tmp_path, timeout=60)
    assert p.returncode != 0 and time.time() - t0 < 30


def test_timeout_kills_the_box_and_what_it_started(tmp_path):
    marker = tmp_path / "late.txt"
    child = f"import time, pathlib; time.sleep(6); pathlib.Path(r'{marker}').write_text('x')"
    code = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(60)"
    with pytest.raises(subprocess.TimeoutExpired):
        run(Box(code), tmp_path, timeout=2)
    time.sleep(8)
    assert not marker.exists()  # the started program died with the box


def test_closing_the_job_kills_everything_in_it(tmp_path):
    from maskcore.runner import windows
    marker = tmp_path / "late.txt"
    h = windows.job()
    p = windows.start([PY, "-c", f"import time, pathlib; time.sleep(4); pathlib.Path(r'{marker}').write_text('x')"], h)
    windows.stop(h)
    p.wait(10)
    time.sleep(6)
    assert not marker.exists()


def test_a_crash_ends_at_once_without_a_dialog(tmp_path):
    t0 = time.time()
    p = run(Box("import ctypes; ctypes.string_at(0)"), tmp_path, timeout=30)
    assert p.returncode != 0 and time.time() - t0 < 20
