"""Starts a box (maskcore/boxes/NAME) by the rules in its box.toml. The only operating-system-specific code:
macos.py turns the rules into the macOS sandbox profile plus limits; plain.py applies the limits only (Linux,
where the container does the isolation); windows.py puts each box in a Job object (AppContainer later).

    runner.run("extract", ["email", ""], tmp=folder, timeout=240, env={...}, stdin=f, stdout=g)

Every box is bytes in, text or JSON out. A box's answer is untrusted: the caller checks it.
"""
import os
import sys
import tomllib
from pathlib import Path

from maskcore import paths

if sys.platform == "darwin":
    from maskcore.runner import macos as system
elif sys.platform == "win32":
    from maskcore.runner import windows as system
else:
    from maskcore.runner import plain as system

PASSED_ON = ("MASKCORE_MODELS", "MASKCORE_MASK_MODEL", "MASKCORE_MASK_PYTHON")  # paths only (maskcore.paths)
ENVIRONMENTS = {  # box.toml "environment" -> its Python
    "app": lambda: _console(Path(sys.executable)),
    "mask": lambda: paths.MASK_PYTHON,
    "ocr": lambda: paths.python_in(paths.SURYA_ENV),
}


def _console(python):
    """pythonw.exe (the window's Python on Windows) has no standard output of its own: boxes run with python.exe from
    the same folder, without a console window (the Windows runner creates them with CREATE_NO_WINDOW)."""
    if python.name.lower() == "pythonw.exe" and (python.parent / "python.exe").exists():
        return python.parent / "python.exe"
    return python


class Box(dict):
    """A box's rules (box.toml) plus where it is."""

    @property
    def folder(self):
        return paths.BOXES / self["name"]

    @property
    def python(self):
        return ENVIRONMENTS[self["environment"]]()

    def command(self, args):
        start = self["start"]
        if "module" in start:
            return [str(self.python), "-I", "-m", start["module"], *args]
        return [str(self.python), "-I", str(self.folder / start["script"]), *args]

    def reads(self, extra=()):
        """Folders the box may read: its environment, its own code, the folders box.toml names, `extra`."""
        env = self.python.parent.parent.resolve()
        return [env, self.folder.resolve(), *(getattr(paths, n).resolve() for n in self["read"]),
                *(Path(p).resolve() for p in extra)]


def box(name):
    return Box(tomllib.loads((paths.BOXES / name / "box.toml").read_text()), name=name)


def run(name, args, *, tmp, timeout, env, read=(), **kw):
    """subprocess.run of the box; `tmp` is its private temporary folder, `read` extra readable folders.
    Raises subprocess.TimeoutExpired like subprocess.run."""
    env = {**env, **{k: v for k, v in os.environ.items() if k in PASSED_ON}}  # where the models are, in a box too
    return system.run(box(name), args, tmp=Path(tmp), timeout=timeout, env=env, read=read, **kw)
