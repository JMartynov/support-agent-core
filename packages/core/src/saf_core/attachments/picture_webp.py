"""WEBP: the image, its transparency and a new head; camera data and profiles are left out."""

from __future__ import annotations

import struct
from collections.abc import Iterator

from .kinds import AttachmentRefused
from .picture_base import Picture, piece, require

_ALPHA, _MOVES = 0x10, 0x02
_Chunk = tuple[bytes, bytes]


def _chunks(data: bytes) -> Iterator[_Chunk]:
    (length,) = struct.unpack("<I", piece(data, 4, 4))
    require(length >= 4)
    body, at = piece(data, 12, length - 4), 0
    while at < len(body):
        name = piece(body, at, 4)
        (size,) = struct.unpack("<I", piece(body, at + 4, 4))
        yield name, piece(body, at + 8, size)
        at += 8 + size + size % 2


def _size(name: bytes, content: bytes) -> tuple[int, int]:
    if name == b"VP8L":
        require(content[0] == 0x2F)
        (bits,) = struct.unpack("<I", content[1:5])
        return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
    require(content[3:6] == b"\x9d\x01\x2a")
    width, height = struct.unpack("<HH", content[6:10])
    return width & 0x3FFF, height & 0x3FFF


def _shows_through(chunk: _Chunk) -> bool:
    """The flag of the long form, a part of its own, or the bit in the image."""
    name, content = chunk
    if name == b"VP8X":
        return bool(content[0])
    return name == b"ALPH" or (name == b"VP8L" and bool(content[4] & 0x10))


def _file(chunks: tuple[_Chunk, ...]) -> bytes:
    body = b"WEBP" + b"".join(
        name + struct.pack("<I", len(content)) + content + b"\0" * (len(content) % 2)
        for name, content in chunks
    )
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _moves(chunks: list[_Chunk]) -> bool:
    names = {name for name, _ in chunks}
    flags = [content[0] for name, content in chunks if name == b"VP8X"]
    return bool(names & {b"ANIM", b"ANMF"}) or any(flag & _MOVES for flag in flags)


def _extended(old: bytes, width: int, height: int) -> _Chunk:
    """The head of the long form, which must name the real size; only transparency is kept."""
    canvas = struct.pack("<I", width - 1)[:3] + struct.pack("<I", height - 1)[:3]
    require(old[4:] == canvas)
    return b"VP8X", bytes([old[0] & _ALPHA, 0, 0, 0]) + canvas


def read(data: bytes) -> Picture:
    chunks = list(_chunks(data))
    if _moves(chunks):
        raise AttachmentRefused("moving_picture")
    images = [chunk for chunk in chunks if chunk[0] in (b"VP8 ", b"VP8L")]
    require(len(images) == 1)
    width, height = _size(*images[0])
    heads = [_extended(old, width, height) for name, old in chunks if name == b"VP8X"]
    alpha = [chunk for chunk in chunks if chunk[0] == b"ALPH"]
    kept = (*heads[:1], *alpha[:1], images[0])
    return Picture("webp", width, height, _file(kept), any(map(_shows_through, kept)))
