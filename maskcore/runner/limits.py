"""Process limits on macOS and Linux (setrlimit), set in the child just before the box starts."""
import resource
import sys


def setter(box):
    """A function for subprocess.run(preexec_fn=...) applying box.toml's limits. No crash dumps, ever: a dump
    would hold the document's text."""
    def apply():
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if "cpu_seconds" in box:
            resource.setrlimit(resource.RLIMIT_CPU, (box["cpu_seconds"],) * 2)
        if "file_size_mb" in box:
            resource.setrlimit(resource.RLIMIT_FSIZE, (box["file_size_mb"] * 1024 ** 2,) * 2)
        if "memory_mb" in box and sys.platform == "linux":  # macOS does not enforce RLIMIT_AS
            resource.setrlimit(resource.RLIMIT_AS, (box["memory_mb"] * 1024 ** 2,) * 2)
    return apply
