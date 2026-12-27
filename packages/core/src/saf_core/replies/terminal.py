"""Is there a real terminal? (H-07)

On Windows ``isatty()`` is also true for the ``NUL`` device, so the console itself is asked. This
protects against accidents (a script, a pipe, a scheduled task). It does not prove that a person is
there: a program can open a console of its own. The passphrase is the actual proof.
"""

from __future__ import annotations

import os
import sys
from typing import IO, Any


def _is_console(stream: IO[Any]) -> bool:
    if not stream.isatty():
        return False
    if sys.platform != "win32":
        return True
    import ctypes
    import msvcrt

    mode = ctypes.c_ulong()
    handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
    return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))


def columns() -> int | None:
    """How wide the window is; ``None`` when nobody can tell. No environment variable is asked: it
    could say anything."""
    try:
        return os.get_terminal_size(sys.stdout.fileno()).columns or None
    except (AttributeError, OSError, ValueError):
        return None


def is_terminal() -> bool:
    try:
        return _is_console(sys.stdin) and _is_console(sys.stdout)
    except (AttributeError, OSError, ValueError):  # closed or replaced streams
        return False
