"""ZIP and GZ archives, read as a stream and never unpacked to disk (H-13).

Sizes in the headers are written by the sender, so they can only refuse early. What counts is the
number of bytes really read (``reading``).
"""

from __future__ import annotations

import stat
import struct
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Protocol

from .kinds import AttachmentRefused, Kind, refuse_member_name
from .limits import Limits

_END = b"PK\x05\x06"
_END_SIZE = 22
_ZIP64_LOCATOR = b"PK\x06\x07"
_ENCRYPTED = 0x1
_CHUNK = 64 * 1024
#: A log that is appended to a GZ in parts has some; more are only made to keep a reader busy.
MAX_GZIP_PARTS = 1000
_BROKEN = (
    zipfile.BadZipFile,
    zlib.error,
    EOFError,
    OSError,
    struct.error,
    NotImplementedError,
    RuntimeError,
    ValueError,
)


class Readable(Protocol):
    def read(self, size: int, /) -> bytes: ...


@dataclass(frozen=True)
class Member:
    """One file in an archive, addressed by its number."""

    number: int
    name: str
    size: int
    reason: str | None = None  # why it cannot be read


class _Gunzip:
    """Reads a GZ. Not ``gzip.open``: that skips any number of empty parts within one ``read``, so
    a small file could hold the reader for minutes."""

    def __init__(self, file: IO[bytes]) -> None:
        self._file = file
        self._data = b""
        self._parts = 0
        self._next_part()

    def _next_part(self) -> None:
        self._parts += 1
        if self._parts > MAX_GZIP_PARTS:
            raise AttachmentRefused("broken_archive")
        self._unpack = zlib.decompressobj(zlib.MAX_WBITS | 16)

    def _fill(self) -> bool:
        self._data = self._data or self._file.read(_CHUNK)
        return bool(self._data)

    def read(self, size: int) -> bytes:
        """1 to ``size`` bytes, or none at the end."""
        while True:
            if self._unpack.eof:
                self._data = self._unpack.unused_data
                if not self._fill():
                    return b""
                self._next_part()
            elif not self._fill():
                raise EOFError
            found = self._unpack.decompress(self._data, size)
            self._data = self._unpack.unconsumed_tail
            if found:
                return found


@contextmanager
def broken_is_refused() -> Iterator[None]:
    try:
        yield
    except _BROKEN:
        raise AttachmentRefused("broken_archive") from None


def _check_end(end: bytes, limits: Limits) -> None:
    has_comment = end[20:] != b"\0\0"
    if has_comment or not end.startswith(_END):
        raise AttachmentRefused("broken_archive")
    count, table = struct.unpack("<HI", end[10:16])
    if count > limits.members or table > limits.contents_table_bytes:
        raise AttachmentRefused("too_many_members")


def _check_contents_table(file: IO[bytes], limits: Limits) -> None:
    """Before ``zipfile`` reads the whole table into memory. Only the usual form is accepted: the
    end record is the last thing in the file, so ``zipfile`` uses the same one."""
    size = file.seek(0, 2)
    if size < _END_SIZE + 20:
        raise AttachmentRefused("broken_archive")
    file.seek(size - _END_SIZE - 20)
    tail = file.read()
    _check_end(tail[20:], limits)
    if tail.startswith(_ZIP64_LOCATOR):
        raise AttachmentRefused("archive_format")
    file.seek(0)


def _reason(info: zipfile.ZipInfo, limits: Limits) -> str | None:
    checks = (
        (info.flag_bits & _ENCRYPTED, "password_protected"),
        (info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "archive_format"),
        (stat.S_ISLNK(info.external_attr >> 16), "link_in_archive"),
        (info.file_size > limits.unpacked_bytes, "too_large"),
    )
    found = next((reason for hit, reason in checks if hit), None)
    if found is not None:
        return found
    try:
        refuse_member_name(info.filename)
    except AttachmentRefused as exc:
        return exc.reason
    return None


@contextmanager
def _open_zip(path: Path, limits: Limits) -> Iterator[zipfile.ZipFile]:
    with path.open("rb") as file:
        _check_contents_table(file, limits)
        with zipfile.ZipFile(file) as archive:
            if len(archive.infolist()) > limits.members:
                raise AttachmentRefused("too_many_members")
            yield archive


def _files(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    return [info for info in archive.infolist() if not info.is_dir() or _has_content(info)]


def _has_content(info: zipfile.ZipInfo) -> bool:
    """A "folder" with content is a file with an odd name. (Two bytes are an empty folder that was
    compressed.)"""
    return info.file_size > 0 or info.compress_size > 2


def members(path: Path, kind: Kind, limits: Limits) -> list[Member]:
    """The files of a ZIP; none for a text and for a GZ, which holds a single file."""
    if kind != "zip":
        return []
    with broken_is_refused(), _open_zip(path, limits) as archive:
        return [
            Member(number, info.filename, info.file_size, _reason(info, limits))
            for number, info in enumerate(_files(archive), start=1)
        ]


def check_archive(path: Path, kind: Kind, limits: Limits) -> None:
    """Refuse a download that cannot be opened at all."""
    members(path, kind, limits)
    if kind == "gzip":
        with broken_is_refused(), path.open("rb") as file:
            _Gunzip(file).read(1)


@contextmanager
def open_content(path: Path, kind: Kind, number: int, limits: Limits) -> Iterator[Readable]:
    """The unpacked bytes of a file (``number`` counts for a ZIP only), as a stream."""
    if kind == "text":
        with path.open("rb") as file:
            yield file
    elif kind == "gzip":
        with path.open("rb") as file:
            yield _Gunzip(file)
    else:
        with _open_zip(path, limits) as archive, archive.open(_files(archive)[number - 1]) as inner:
            yield inner
