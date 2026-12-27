"""The session's private temporary folder: config dir of the CLI and the MCP config file.

The MCP config may hold server secrets (``--server-secret``). It is deleted as soon as the CLI
reports the MCP server connected (``system/init``; the CLI does not read it again), and the folder
when the session ends. A harness killed hard leaves its folder behind; every new session first
removes ``saf-claude-*`` folders whose owner process is gone.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path

PREFIX = "saf-claude-"
OWNER = "owner.pid"
#: A folder without an owner file this old is stale (an owner file is written right after
#: the folder is created, so a younger one may belong to a harness that is starting).
GRACE_SEC = 60.0
STILL_ACTIVE = 259
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def pid_alive(pid: int) -> bool:
    """Whether a process with this id runs (an unknown state counts as alive: keep the folder)."""
    if pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return True
        return True
    return _windows_pid_alive(pid)


def _windows_pid_alive(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    k32.OpenProcess.restype = wintypes.HANDLE
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        denied: bool = ctypes.get_last_error() == 5  # type: ignore[attr-defined,unused-ignore]
        return denied  # access denied: the process exists
    try:
        code = wintypes.DWORD()
        ok = k32.GetExitCodeProcess(wintypes.HANDLE(handle), ctypes.byref(code))
        return not ok or code.value == STILL_ACTIVE
    finally:
        k32.CloseHandle(wintypes.HANDLE(handle))


def _owner(folder: Path) -> int | None:
    try:
        return int((folder / OWNER).read_text("ascii").strip())
    except (OSError, ValueError):
        return None


def _stale(folder: Path, alive: Callable[[int], bool], now: float) -> bool:
    owner = _owner(folder)
    if owner is not None:
        return not alive(owner)
    try:
        return now - folder.stat().st_mtime > GRACE_SEC
    except OSError:
        return False


def remove_stale(root: Path | None = None, alive: Callable[[int], bool] = pid_alive) -> list[Path]:
    """Deletes the session folders of processes that are gone; returns them."""
    base = Path(root or tempfile.gettempdir())
    now = time.time()
    removed = []
    for folder in base.glob(f"{PREFIX}*"):
        if folder.is_dir() and _stale(folder, alive, now):
            shutil.rmtree(folder, ignore_errors=True)
            removed.append(folder)
    return removed


@contextlib.contextmanager
def session_folder(root: Path | None = None) -> Iterator[Path]:
    """A fresh private folder owned by this process (stale ones are removed first)."""
    remove_stale(root)
    with tempfile.TemporaryDirectory(prefix=PREFIX, dir=root, ignore_cleanup_errors=True) as folder:
        path = Path(folder)
        (path / OWNER).write_text(str(os.getpid()), "ascii")
        yield path


def discard(path: Path | None) -> None:
    """Removes a file now (the MCP config once the server is connected)."""
    if path is not None:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
