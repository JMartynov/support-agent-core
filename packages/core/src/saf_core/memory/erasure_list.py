"""The list of erasures outside the database (G-09, safe restore).

A restored backup brings back people whose data was erased after it was made. This list says whom to
erase again. It holds only the tenant, the opaque reference of the person and the time, one JSON
object per line, and stands in two files: one next to the database and a copy in another place, so
that the loss of one disk does not take both. An entry is written to both, and forced to the disk,
before anything is erased.

A reference that looks like an e-mail address or a phone number, or that has spaces, is not written
down: nobody deletes this list, so it should not hold personal data. The entry then says only that
a person must repeat it by hand. A name in one word looks like any other reference and is written
down: use references that say nothing about the person.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .clock import iso, parse_iso

FILE_NAME = "saf_erasures.jsonl"
#: One word without a sign of an address.
_OPAQUE = re.compile(r"[^\s@]{1,256}")
_PHONE_SIGNS = frozenset("+()./-")
#: The byte that is locked while a line is added. Far behind the text, so that readers do not wait.
_LOCKED_BYTE = 1 << 40


class ErasureNotListedError(Exception):
    """The list could not be written, so nothing may be erased."""


class NoErasureListError(Exception):
    """Neither file is there. That is no proof that nobody was erased."""


@dataclass(frozen=True)
class ListedErasures:
    subjects: tuple[str, ...]
    #: Labels of what a person must look at.
    problems: tuple[str, ...] = ()


def is_opaque(subject_ref: str) -> bool:
    is_word = _OPAQUE.fullmatch(subject_ref) is not None
    return is_word and not _is_like_a_phone(subject_ref.rpartition(":")[2])


def _is_like_a_phone(text: str) -> bool:
    """Seven digits or more, with the signs of a phone number or an international prefix. Digits
    alone are an id: helpdesks use them."""
    digits = sum(char.isdigit() for char in text)
    if digits < 7 or not all(char.isdigit() or char in _PHONE_SIGNS for char in text):
        return False
    return digits < len(text) or text.startswith("00")


@dataclass(frozen=True)
class ErasureList:
    files: Sequence[Path]

    @classmethod
    def beside(cls, database: Path, copy: Path) -> ErasureList:
        return cls((database.resolve().with_name(FILE_NAME), copy))

    def record(self, tenant_id: str, subject_ref: str, at: datetime) -> None:
        """Returns only when the entry is on the disk in every file."""
        subject = subject_ref if is_opaque(subject_ref) else None
        entry = {"tenant": tenant_id, "subject": subject, "at": iso(at)}
        line = json.dumps(entry, sort_keys=True, ensure_ascii=False)
        try:
            for file in self.files:
                _append(file, line)
        except OSError as exc:
            raise ErasureNotListedError(type(exc).__name__) from None

    def read(self, tenant_id: str, since: datetime | None) -> ListedErasures:
        """The entries of every file together; ``since`` leaves out earlier ones."""
        present = [file for file in self.files if file.is_file()]
        if not present:
            raise NoErasureListError
        lines = [line for file in present for line in _lines(file)]
        entries = [entry for entry in map(_entry, lines) if entry is not None]
        mine = [
            entry.subject
            for entry in entries
            if entry.tenant == tenant_id and (since is None or entry.at >= since)
        ]
        found = (
            (len(present) < len(self.files), "one_list_missing"),
            (len(entries) < len(lines), "damaged_lines"),
            (None in mine, "repeat_by_hand"),
        )
        subjects = dict.fromkeys(subject for subject in mine if subject is not None)
        return ListedErasures(tuple(subjects), tuple(label for is_so, label in found if is_so))


@contextmanager
def _locked(handle: int) -> Iterator[None]:
    """Two erasures at the same time must not write over each other. The system gives the lock back
    when the process ends. On Windows the wait ends after some seconds with an ``OSError``."""
    if sys.platform == "win32":
        import msvcrt

        os.lseek(handle, _LOCKED_BYTE, os.SEEK_SET)
        msvcrt.locking(handle, msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            os.lseek(handle, _LOCKED_BYTE, os.SEEK_SET)
            msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX)
        yield  # closing the file ends the lock


def _append(file: Path, line: str) -> None:
    descriptor = os.open(file, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "r+b") as out, _locked(descriptor):
        size = out.seek(0, os.SEEK_END)
        if size:  # an entry that was cut off must not swallow this one
            out.seek(size - 1)
            line = line if out.read(1) == b"\n" else f"\n{line}"
            out.seek(0, os.SEEK_END)
        out.write(f"{line}\n".encode())
        out.flush()
        os.fsync(out.fileno())


def _lines(file: Path) -> list[bytes]:
    return [line for line in file.read_bytes().splitlines() if line.strip()]


@dataclass(frozen=True)
class _Entry:
    tenant: str
    subject: str | None
    at: datetime


def _entry(line: bytes) -> _Entry | None:
    """``None``: not readable."""
    try:
        raw = json.loads(line)
        tenant, subject, at = raw["tenant"], raw["subject"], parse_iso(str(raw["at"]))
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(tenant, str) or not isinstance(subject, str | None):
        return None
    return _Entry(tenant, subject, at)
