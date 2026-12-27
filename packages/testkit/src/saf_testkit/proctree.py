"""Kill a process and everything it started, at once (the CLI and its MCP server).

Windows: the process is put into a Job object right after it starts; terminating the job ends
the process and every child it has started since, in one call. POSIX: the process leads its own
session (``start_new_session``), so one SIGKILL to the group ends it with its children.

If the harness itself is killed hard (SIGKILL, no clean-up), Linux still ends the CLI: it starts
with ``PR_SET_PDEATHSIG`` = SIGKILL (:func:`die_with_parent`); the MCP server then sees its stdin
close. On macOS there is no such call: after a hard kill of the harness the CLI may finish its
current prompt (documented limit). Windows: the job is closed with the harness, which kills it.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
from collections.abc import Callable
from typing import Any

PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000


def _kernel32() -> Any:
    import ctypes

    return ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]


def _windows_job(pid: int) -> int | None:
    """A job holding ``pid`` that kills its processes when closed; ``None`` if unavailable."""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [  # noqa: RUF012 - ctypes layout
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [  # noqa: RUF012 - ctypes layout
            ("BasicLimitInformation", Basic),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    k32 = _kernel32()
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.OpenProcess.restype = wintypes.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = Extended()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k32.SetInformationJobObject(
        wintypes.HANDLE(job),
        JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    process = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
    attached = bool(process) and bool(
        k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(process))
    )
    if process:
        k32.CloseHandle(wintypes.HANDLE(process))
    if not attached:
        k32.CloseHandle(wintypes.HANDLE(job))
        return None
    return int(job)


class ProcessTree:
    """Attach right after the process starts; ``kill`` ends it and its children."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._job = _windows_job(pid) if sys.platform == "win32" else None

    @property
    def attached(self) -> bool:
        return sys.platform != "win32" or self._job is not None

    def kill(self) -> None:
        if sys.platform != "win32":
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.pid, signal.SIGKILL)
            return
        if self._job is not None:
            from ctypes import wintypes

            k32 = _kernel32()
            k32.TerminateJobObject(wintypes.HANDLE(self._job), 1)
            k32.CloseHandle(wintypes.HANDLE(self._job))
            self._job = None


PR_SET_PDEATHSIG = 1


def _set_parent_death_signal() -> None:  # pragma: no cover - runs in the child before exec
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_PDEATHSIG, getattr(signal, "SIGKILL", 9), 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_PDEATHSIG) failed")


def die_with_parent() -> Callable[[], None] | None:
    """A ``preexec_fn`` that makes the child die with the harness (Linux only, else None)."""
    return _set_parent_death_signal if sys.platform.startswith("linux") else None
