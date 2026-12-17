"""The boxes' rules (maskcore/boxes/*/box.toml) and how the runner turns them into what is started."""
import sys
from pathlib import Path

import pytest

from maskcore import paths, runner
macos = None if sys.platform == "win32" else __import__("maskcore.runner.macos", fromlist=["macos"])

BOXES = ["extract", "mask", "ocr"]


@pytest.mark.parametrize("name", BOXES)
def test_every_box_has_complete_rules(name):
    box = runner.box(name)
    for key in ("environment", "start", "network", "read", "write", "sandbox"):
        assert key in box, f"{name}/box.toml: {key} missing"
    assert box["environment"] in runner.ENVIRONMENTS
    assert box["network"] in ("none", "loopback")
    for folder in box["read"]:
        assert hasattr(paths, folder), f"{name}/box.toml: unknown folder {folder}"
    for folder in box["write"]:
        if macos:  # the macOS sandbox's named system folders; Windows has no such list yet
            assert folder in macos.SYSTEM_FOLDERS
    if "script" in box["start"]:
        assert (box.folder / box["start"]["script"]).is_file()


def test_commands_start_the_box_code_in_isolated_mode():
    assert runner.box("extract").command(["file", "a.pdf"])[1:] == ["-I", "-m", "maskcore.boxes.extract.main", "file", "a.pdf"]
    mask = runner.box("mask").command(["code", "model"])
    assert mask[0] == str(paths.MASK_PYTHON) and mask[1:] == ["-I", str(paths.BOXES / "mask" / "main.py"), "code", "model"]
    assert runner.box("extract").python == Path(sys.executable)


@pytest.mark.skipif(sys.platform == "win32", reason="Unix runners; Windows: test_runner_windows.py")
def test_mac_profiles_follow_the_rules():
    tmp = Path("/private/tmp/box")
    mask = macos.profile(runner.box("mask"), tmp)
    assert "(deny network*)" in mask and "localhost" not in mask
    assert '(deny file-read-data (subpath "/Users"))' in mask  # user files closed ...
    assert f'(subpath "{paths.MASK_MODEL.resolve()}")' in mask  # ... except the model it needs
    assert '(allow file-write* (literal "/dev/null") (subpath "/private/tmp/box"))' in mask  # writes: own folder only
    ocr = macos.profile(runner.box("ocr"), tmp)
    assert '(allow network-outbound (remote ip "localhost:*"))' in ocr  # Surya <-> llama-server only
    assert '(subpath "/private/var/folders")' in ocr
    extra = macos.profile(runner.box("mask"), tmp, read=["/private/tmp/other-model"])
    assert '(subpath "/private/tmp/other-model")' in extra


@pytest.mark.skipif(sys.platform == "win32", reason="Unix runners; Windows: test_runner_windows.py")
def test_limits_are_applied_in_the_box(tmp_path):
    """A tiny script started with the extraction box's rules reports the limits it runs under."""
    probe = tmp_path / "probe.py"
    probe.write_text("import resource; print(resource.getrlimit(resource.RLIMIT_CORE)[0], "
                     "resource.getrlimit(resource.RLIMIT_CPU)[0])")
    box = runner.box("extract")
    box["start"] = {"script": str(probe)}  # an absolute path: Path joins it as it is
    p = runner.system.run(box, [], tmp=tmp_path, timeout=30, env={}, capture_output=True, text=True)
    assert p.stdout.split() == ["0", str(box["cpu_seconds"])]  # no crash dumps; the CPU limit from box.toml


@pytest.mark.skipif(sys.platform != "darwin", reason="the Mac sandbox; Windows gets its own self-test")
@pytest.mark.parametrize("name", ["extract", "ocr"])
def test_a_box_cannot_escape(name, tmp_path):
    """Code running in the box tries to read the user's files, write outside its folder and use the network."""
    secret = Path(__file__).resolve().parent.parent / "data" / f"escape-test-{name}.txt"  # where the real archive lives
    secret.parent.mkdir(exist_ok=True)
    secret.write_text("private")
    outside = Path.home() / f"maskcore-escape-test-{name}.txt"
    probe = tmp_path / "probe.py"  # in the box's own folder, which it may read
    probe.write_text(f"""
import socket
def attempt(f):
    try:
        f(); return "ALLOWED"
    except OSError:
        return "blocked"
print(attempt(lambda: open({str(secret)!r}).read()))
print(attempt(lambda: open({str(outside)!r}, "w").write("x")))
print(attempt(lambda: socket.create_connection(("1.1.1.1", 443), timeout=5)))
print(attempt(lambda: open({str(tmp_path / 'own.txt')!r}, "w").write("x")))  # its own folder: allowed
""")
    box = runner.box(name)
    box["start"] = {"script": str(probe)}
    box["environment"] = "app"  # same rules, the test's Python
    try:
        p = runner.system.run(box, [], tmp=tmp_path.resolve(), timeout=60, env={}, read=[tmp_path],
                              capture_output=True, text=True)
    finally:
        secret.unlink()
        outside.unlink(missing_ok=True)
    assert p.stdout.split() == ["blocked", "blocked", "blocked", "ALLOWED"], (p.stdout, p.stderr[-500:])
