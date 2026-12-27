"""JPEG: a list of the segments that show the picture; every other one is left out."""

from __future__ import annotations

import re
import struct
from collections.abc import Iterator

from .picture_base import Picture, broken, piece, require

_END, _SCAN = 0xD9, 0xDA
#: Says how the colours are stored; only its last byte matters.
_ADOBE = re.compile(rb"\xeeAdobe.{7}", re.S)
#: Start of a frame, with the size: the three kinds that usual programs can show.
_FRAMES = (0xC0, 0xC1, 0xC2)
_QUANTISATION = 0xDB
_TABLES = (0xC4, _QUANTISATION)
#: In the whole file. A usual picture has at most 8, one that loads in steps about one per step.
MAX_TABLES = 100
_RESTARTS = 0xDD
_NEXT_MARKER = re.compile(rb"\xff++[^\x00\xd0-\xd7]")
#: The end of the compressed data. Only the last FF of a run is looked at, so a long run costs no
#: more than its length.
_AFTER_SCAN = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
_Part = tuple[int, bytes, bytes]


def _parts(data: bytes) -> Iterator[_Part]:
    """Marker, content and, after the start of a scan, its compressed data."""
    at = 2
    while True:
        found = _NEXT_MARKER.match(data, at)
        if found is None:
            raise broken()
        marker, at = found[0][-1], found.end()
        if marker == _END:
            return
        (length,) = struct.unpack(">H", piece(data, at, 2))
        require(length >= 2)
        content = piece(data, at, length)[2:]
        at += length
        scan = _scan(data, at) if marker == _SCAN else b""
        at += len(scan)
        yield marker, content, scan


def _scan(data: bytes, at: int) -> bytes:
    found = _AFTER_SCAN.search(data, at)
    if found is None:
        raise broken()
    return data[at : found.start()].rstrip(b"\xff")


def _count_tables(part: _Part) -> int:
    """How many tables a segment holds; each must have exactly the size that it names."""
    marker, content, _ = part
    if marker not in _TABLES:
        return 0
    at = found = 0
    while at < len(content):
        kind, number = divmod(content[at], 16)
        require(kind <= 1 and number <= 3)
        if marker == _QUANTISATION:
            size = 64 << kind
        else:
            values = sum(piece(content, at + 1, 16))
            require(values <= 256)
            size = 16 + values
        at += 1 + len(piece(content, at + 1, size))
        found += 1
    require(found > 0)
    return found


def _needed(part: _Part) -> _Part | None:
    marker, content, scan = part
    if _ADOBE.fullmatch(bytes([marker]) + content):
        return marker, b"Adobe\x00\x64\x00\x00\x00\x00" + content[-1:], scan
    expected = {
        **dict.fromkeys(_TABLES, len(content)),
        **dict.fromkeys(_FRAMES, 6 + 3 * content[5] if len(content) > 5 else 0),
        _RESTARTS: 2,
        _SCAN: 4 + 2 * content[0] if content else 0,
    }
    if marker not in expected:
        return None
    require(len(content) == expected[marker])
    return part


def read(data: bytes) -> Picture:
    parts = [needed for part in _parts(data) if (needed := _needed(part)) is not None]
    frames = [content for marker, content, _ in parts if marker in _FRAMES]
    require(len(frames) == 1 and any(marker == _SCAN for marker, _, _ in parts))
    require(sum(map(_count_tables, parts)) <= MAX_TABLES)
    height, width = struct.unpack(">HH", frames[0][1:5])
    kept = [
        struct.pack(">BBH", 0xFF, marker, len(content) + 2) + content + scan
        for marker, content, scan in parts
    ]
    return Picture("jpeg", width, height, b"\xff\xd8" + b"".join(kept) + b"\xff\xd9")
