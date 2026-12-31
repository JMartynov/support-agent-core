"""The log of the setup: steps, codes and places of errors. Never a key, an address or ticket text.

The person gets the texts on the screen. This file is made to be sent to somebody who helps.
"""

from __future__ import annotations

import logging
import platform
import re
import sys
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER = logging.getLogger("saf_setup")
LOGGER.addHandler(logging.NullHandler())  # without a log file nothing goes to the screen
LOGGER.propagate = False
#: Only our own short codes and names. Whatever else gets here by mistake is masked.
_SECRET = re.compile(r"saf1\.\S+|[A-Za-z0-9_-]{32,}|\S+@\S+|https?://\S+")


class _Masked(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return _SECRET.sub("[hidden]", super().format(record))


def open_log(file: Path) -> None:
    close_log()
    file.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(file, maxBytes=500_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(_Masked("%(asctime)s %(levelname)s %(message)s"))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.info(
        "started: %s, Python %s, %s %s",
        *(" ".join(sys.argv[1:2]), platform.python_version()),
        *(platform.system(), platform.release()),
    )


def close_log() -> None:
    for handler in [h for h in LOGGER.handlers if isinstance(h, RotatingFileHandler)]:
        LOGGER.removeHandler(handler)
        handler.close()


def log_error(error: BaseException) -> None:
    """Kinds and places of the whole chain. The message can hold a value, so it is left out."""
    seen: BaseException | None = error
    while seen is not None:
        frames = traceback.extract_tb(seen.__traceback__)
        places = " < ".join(f"{Path(f.filename).name}:{f.lineno}" for f in reversed(frames[-6:]))
        LOGGER.error("%s at %s", type(seen).__name__, places or "unknown")
        seen = seen.__cause__ or seen.__context__
