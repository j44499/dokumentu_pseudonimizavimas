"""Windows: every box runs in a Job object (ctypes only, no extra package).

The Job object
- limits the box: memory (box.toml memory_mb) and processor time (cpu_seconds), per process;
- holds everything the box starts: when the box ends, times out or the program closes, the whole group is killed
  (KILL_ON_JOB_CLOSE), so nothing keeps running behind the program's back;
- turns crashes into a plain exit, without Windows' error dialog or a crash dump (a dump would hold document text).

Not yet: no network and no access to the user's files (AppContainer), which the macOS runner already gives with its
sandbox. Until then a box on Windows is limited but not walled in.

`job()`, `start()` and `stop()` are also used for the masking app's worker (maskapp/api.py): removing a file stops
its worker and every box under it at once.
"""
import ctypes
import os
import subprocess
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")

JOB_EXTENDED_LIMITS = 9  # JobObjectExtendedLimitInformation
LIMIT_PROCESS_TIME = 0x2
LIMIT_PROCESS_MEMORY = 0x100
LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x400
LIMIT_KILL_ON_JOB_CLOSE = 0x2000
CREATE_SUSPENDED = 0x4
CREATE_NO_WINDOW = 0x08000000
SEM_FAILCRITICALERRORS, SEM_NOGPFAULTERRORBOX = 0x1, 0x2


class _IO(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                 "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _Basic(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class _Extended(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", _IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


kernel32.CreateJobObjectW.restype = wintypes.HANDLE
kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]


def _check(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    return ok


def job(cpu_seconds=None, memory_mb=None):
    """A new Job object: everything in it dies when it is closed; optional per-process limits."""
    h = _check(kernel32.CreateJobObjectW(None, None))
    info = _Extended()
    flags = LIMIT_KILL_ON_JOB_CLOSE | LIMIT_DIE_ON_UNHANDLED_EXCEPTION
    if cpu_seconds:
        flags |= LIMIT_PROCESS_TIME
        info.BasicLimitInformation.PerProcessUserTimeLimit = int(cpu_seconds * 10_000_000)  # 100 ns units
    if memory_mb:
        flags |= LIMIT_PROCESS_MEMORY
        info.ProcessMemoryLimit = int(memory_mb) * 1024 ** 2
    info.BasicLimitInformation.LimitFlags = flags
    _check(kernel32.SetInformationJobObject(h, JOB_EXTENDED_LIMITS, ctypes.byref(info), ctypes.sizeof(info)))
    return h


def start(cmd, job_handle, **kw):
    """subprocess.Popen, but the process is in the Job before it runs a single instruction."""
    flags = kw.pop("creationflags", 0) | CREATE_SUSPENDED | CREATE_NO_WINDOW
    old = kernel32.SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX)  # inherited: no error dialogs
    try:
        p = subprocess.Popen(cmd, creationflags=flags, **kw)
    finally:
        kernel32.SetErrorMode(old)
    try:
        _check(kernel32.AssignProcessToJobObject(job_handle, int(p._handle)))
    except OSError:
        p.kill()
        raise
    ntdll.NtResumeProcess(int(p._handle))
    return p


def stop(job_handle):
    """Kills everything in the Job and closes it."""
    kernel32.TerminateJobObject(job_handle, 1)
    kernel32.CloseHandle(job_handle)


def close(job_handle):
    """Closes the Job: whatever is still running in it is killed."""
    kernel32.CloseHandle(job_handle)


def run(box, args, *, tmp, timeout, env, read=(), **kw):
    """Like subprocess.run, inside a Job object with the box's limits."""
    env = dict(env)
    env.update({"SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"), "TEMP": str(tmp), "TMP": str(tmp)})
    env.pop("PATH", None)  # the Unix PATH the callers set means nothing here
    data = kw.pop("input", None)
    if kw.pop("capture_output", False):
        kw["stdout"] = kw["stderr"] = subprocess.PIPE
    if data is not None:
        kw["stdin"] = subprocess.PIPE
    cmd = box.command(args)
    h = job(box.get("cpu_seconds"), box.get("memory_mb"))
    try:
        p = start(cmd, h, env=env, cwd=str(tmp), **kw)
        try:
            out, err = p.communicate(data, timeout=timeout)
        except subprocess.TimeoutExpired:
            kernel32.TerminateJobObject(h, 1)
            p.communicate()
            raise
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)
    finally:
        close(h)
