"""Общение между процессами программы.

Окно запускает обработчик, обработчик — разделение по говорящим. Дочерний
процесс пишет события в свой стандартный вывод, по строке JSON на событие.

Стандартный ввод нарочно не используется. В Windows, пока один поток процесса
ждёт данных из входного канала, загрузка библиотек в других потоках того же
процесса зависает намертво — так повисает, например, numpy. Поэтому задания обработчик
берёт из файла очереди, а «умри вместе с родителем» обеспечивает сама Windows
(см. die_with_us).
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
    """Забирает стандартный вывод под события.

    Всё, что библиотеки вздумают напечатать в stdout, после этого уходит в
    stderr и не портит поток событий.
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
    """Чем запускать дочерние процессы: pythonw.exe.

    У него нет консоли, поэтому при запуске из окна на экране не мелькает
    чёрное окно. Стандартный вывод при этом работает, потому что мы сами
    передаём дочернему процессу каналы.
    """
    current = Path(sys.executable)
    windowed = current.with_name("pythonw.exe")
    return str(windowed if windowed.is_file() else current)


_job = None


def die_with_us(pid: int) -> bool:
    """Привязывает дочерний процесс к нашему: когда наш завершится — как угодно,
    хоть аварийно, — Windows сама завершит и дочерний.

    Механизм — «объект задания» с флагом KILL_ON_JOB_CLOSE: задание живёт, пока
    мы держим его открытым, а держим мы его до самой смерти процесса.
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
