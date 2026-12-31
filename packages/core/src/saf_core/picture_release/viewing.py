"""The copy that the person looks at. It exists only while the command waits."""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..attachments.picture_file import Picture

_PATTERN = "picture_*"


def folder_of(database: Path) -> Path:
    return database.with_name(f"{database.stem}_view")


def sweep(folder: Path, older_than_sec: float) -> int:
    """What a program that ended early, or a viewer that held the file, has left. Returns how many
    are still there."""
    for path in folder.glob(_PATTERN):
        with contextlib.suppress(OSError):
            if path.stat().st_mtime + older_than_sec <= time.time():
                path.unlink()
    return sum(1 for _ in folder.glob(_PATTERN))


@contextmanager
def view_copy(folder: Path, picture: Picture) -> Iterator[Path]:
    """The name comes from here, never from the customer; the extension from the content."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / f"picture_{uuid.uuid4().hex[:12]}.{picture.kind}"
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags, 0o600), "wb") as file:
            file.write(picture.content)
        yield path
    finally:
        with contextlib.suppress(OSError):  # a viewer holds it: the next sweep takes it
            path.unlink()
        with contextlib.suppress(OSError):  # not empty
            folder.rmdir()


def open_in_viewer(path: Path) -> None:
    """With the program that this computer uses for pictures."""
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - our own copy, checked to be a picture
        return
    program = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([program, str(path)])  # noqa: S603 - constant program, our own path
