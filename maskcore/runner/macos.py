"""macOS: the box runs under sandbox-exec with a profile built from its box.toml, plus process limits.

sandbox-exec is deprecated by Apple but still works; it is the Mac stand-in until the containers (own setup) and
Windows' AppContainer (shipped program) replace it."""
import json
import subprocess

from maskcore.runner import limits

SYSTEM_FOLDERS = {"SYSTEM_CACHE": "/private/var/folders"}  # box.toml "write" names -> macOS folders


def _q(p):
    return json.dumps(str(p))  # a quoted path for the profile


def profile(box, tmp, read=()):
    rules = ["(version 1)(allow default)", "(deny network*)"]
    if box["network"] == "loopback":
        # Narrow on purpose: "(allow network* (local ip ...))" also let connections to the internet through
        # (found 2026-12-07 by tests/test_runner.py). Listen, accept and connect: this computer only.
        rules.append('(allow network-bind (local ip "localhost:*"))(allow network-inbound (local ip "localhost:*"))'
                     '(allow network-outbound (remote ip "localhost:*"))')
    writes = [f"(subpath {_q(tmp)})", *(f"(subpath {_q(SYSTEM_FOLDERS[w])})" for w in box["write"])]
    rules.append(f'(deny file-write*)(allow file-write* (literal "/dev/null") {" ".join(writes)})')
    if box.get("reads_only_listed"):
        rules.append('(deny file-read-data (subpath "/Users"))')
        rules.append("(allow file-read-data " + " ".join(f"(subpath {_q(p)})" for p in box.reads(read)) + ")")
    return "".join(rules)


def run(box, args, *, tmp, timeout, env, read=(), **kw):
    cmd = box.command(args)
    if box["sandbox"]:
        cmd = ["/usr/bin/sandbox-exec", "-p", profile(box, tmp, read), *cmd]
    return subprocess.run(cmd, env=env, cwd="/", timeout=timeout, preexec_fn=limits.setter(box), **kw)
