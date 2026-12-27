"""Made-up customer files for the H-13 tests. Passwords are ``FAKE_`` values."""

from __future__ import annotations

import gzip
import io
import struct
import zipfile
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

from saf_core.attachments import AttachmentStore, FileRef, Query, Report, Stored, Tools, read_report
from saf_core.attachments.limits import Limits

REF = FileRef("tenant_test", "t_1", "9001")
CAUSE = "java.net.ConnectException: Connection refused"
LOG = "\n".join(
    [
        "Example Desktop 4.2.1 on Linux",
        "10:00:01 INFO start",
        *(f"10:00:{n:02d} INFO tick {n}" for n in range(2, 40)),
        "10:01:00 ERROR cannot open connection 17",
        f"Caused by: {CAUSE}",
        "10:01:05 ERROR cannot open connection 18",
        "10:01:06 INFO stop",
    ]
)


def zipped(files: Mapping[str, bytes | str], method: int = zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


def bomb(megabytes: int) -> bytes:
    """A small GZ that unpacks to ``megabytes``."""
    return gzip.compress(b"0123456789abcde\n" * 65536 * megabytes)


def patched_size(archive: bytes, size: int) -> bytes:
    """The contents table of a ZIP with one file says ``size`` instead of the truth."""
    at = archive.index(b"PK\x01\x02") + 24
    return archive[:at] + struct.pack("<I", size) + archive[at + 4 :]


async def chunks(content: bytes, size: int = 1000) -> AsyncIterator[bytes]:
    for start in range(0, len(content), size):
        yield content[start : start + size]


def store(tmp_path: Path, **extra: Any) -> AttachmentStore:
    return AttachmentStore(tmp_path / "files", **extra)


async def saved(tmp_path: Path, content: bytes | str, **extra: Any) -> Stored:
    data = content.encode() if isinstance(content, str) else content
    return await store(tmp_path, **extra).save(REF, chunks(data))


def report(stored: Stored, query: Query | None = None, **extra: Any) -> Report:
    extra.setdefault("hide_passwords", True)  # not the default of the product
    return read_report(stored, query or Query(), Tools(**extra))


def small(**values: Any) -> Limits:
    return Limits(**values)
