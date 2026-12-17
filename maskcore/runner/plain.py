"""Linux (and any system without its own runner): process limits only. In the planned containers the isolation
(no network, read-only files, no data volume) comes from the container itself."""
import subprocess

from maskcore.runner import limits


def run(box, args, *, tmp, timeout, env, read=(), **kw):
    return subprocess.run(box.command(args), env=env, cwd="/", timeout=timeout, preexec_fn=limits.setter(box), **kw)
