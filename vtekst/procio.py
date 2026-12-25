"""How the processes of the program talk to each other.

The window starts the worker, and the worker starts the process that tells the speakers
apart. A child process writes events to its standard output, one line of JSON per event.

The standard input is not used on purpose. In Windows, while one thread of a process
waits for data from an input pipe, loading libraries in the other threads of the same
process hangs for good: this happens with numpy, for example. So the worker takes its
jobs from a queue file, and "die together with the parent" is done by Windows itself
(see die_with_us).
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Callable, TextIO

CREATE_NO_WINDOW = 0x08000000


def claim_stdout() -> TextIO:
    """Takes over the standard output for the events.

    Whatever the libraries decide to print to stdout goes to stderr after this and does not
    spoil the stream of events.
    """
    channel = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return channel


def make_emitter(channel: TextIO) -> Callable[..., None]:
    lock = threading.Lock()

    def emit(event: str, **fields: Any) -> None:
        line = json.dumps({"ev": event, **fields}, ensure_ascii=False)
        with lock:
            channel.write(line + "\n")
            channel.flush()

    return emit


def python_executable() -> str:
    """What starts the child processes: pythonw.exe.

    It has no console, so no black window flashes on the screen when it is started from
    the window. The standard output still works because we pass the pipes to the child
    process ourselves.
    """
    current = Path(sys.executable)
    windowed = current.with_name("pythonw.exe")
    return str(windowed if windowed.is_file() else current)


_job = None


def die_with_us(pid: int) -> bool:
    """Ties a child process to ours: when ours ends, in any way, even in a crash, Windows
    ends the child too.

    It is done with a "job object" with the flag KILL_ON_JOB_CLOSE: the job lives while we
    keep it open, and we keep it open until the very end of the process.
    """
    if os.name != "nt":
        return False
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in "abcdef"]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    global _job
    if _job is None:
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return False
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
        extended_limit_information = 9
        if not kernel32.SetInformationJobObject(
            job, extended_limit_information, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            kernel32.CloseHandle(job)
            return False
        _job = job

    set_quota_and_terminate = 0x0100 | 0x0001
    handle = kernel32.OpenProcess(set_quota_and_terminate, False, pid)
    if not handle:
        return False
    try:
        return bool(kernel32.AssignProcessToJobObject(_job, handle))
    finally:
        kernel32.CloseHandle(handle)
