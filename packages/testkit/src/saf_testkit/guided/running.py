"""Only one demo of a helpdesk at a time: a second start must never clean up a running one."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .desk import DemoError


def _take(handle: int) -> None:
    """The system gives the lock back when the process ends, however it ends."""
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def only_one(workspace: Path) -> Iterator[None]:
    """The lock lies beside the workspace, so it holds for every copy of the repository."""
    path = workspace.with_name(f"{workspace.name}.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        try:
            _take(handle)
        except OSError:
            raise DemoError(
                "this demo or its test is already running in another window. End it there first."
            ) from None
        yield
    finally:
        os.close(handle)
