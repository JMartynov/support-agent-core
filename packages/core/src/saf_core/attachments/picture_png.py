"""PNG: only the parts that show the picture, and nothing behind its compressed data."""

from __future__ import annotations

import struct
import zlib
from collections.abc import Iterator

from .kinds import AttachmentRefused
from .picture_base import Picture, piece, require, require_size

HEAD = b"\x89PNG\r\n\x1a\n"
#: Everything else may hold text or is not needed to show the picture.
_KEPT = (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND")
_SINGLE = (b"IHDR", b"PLTE", b"tRNS")
#: Colour type -> values for each pixel, and the allowed bits for each value.
_COLOURS = {
    0: (1, (1, 2, 4, 8, 16)),
    2: (3, (8, 16)),
    3: (1, (1, 2, 4, 8)),
    4: (2, (8, 16)),
    6: (4, (8, 16)),
}
_PALETTE, _WITH_ALPHA = 3, (4, 6)
#: First column and row, and the steps, of the seven parts of an interlaced picture.
_PASSES = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)
_WHOLE = ((0, 0, 1, 1),)
_STEP = 1024 * 1024
#: Name, content and the whole chunk.
_Chunk = tuple[bytes, bytes, bytes]


def _chunks(data: bytes) -> Iterator[_Chunk]:
    """Up to the end mark."""
    at, name = len(HEAD), b""
    while name != b"IEND":
        (length,) = struct.unpack(">I", piece(data, at, 4))
        whole = piece(data, at, length + 12)
        name, content = whole[4:8], whole[8:-4]
        require(struct.pack(">I", zlib.crc32(whole[4:-4])) == whole[-4:])
        yield name, content, whole
        at += len(whole)


def _unpacked_size(head: bytes) -> int:
    width, height, bits, colour, packing, filters, interlaced = struct.unpack(">IIBBBBB", head)
    values, allowed = _COLOURS.get(colour, (0, ()))
    require(bits in allowed and (packing, filters) == (0, 0) and interlaced in (0, 1))
    size = 0
    for left, top, right, down in _PASSES if interlaced else _WHOLE:
        columns, rows = (width - left + right - 1) // right, (height - top + down - 1) // down
        size += rows * (1 + (columns * values * bits + 7) // 8) if columns else 0
    return size


def _require_unpacks_to(size: int, packed: bytes) -> None:
    """Unpacked in small steps and thrown away; stops as soon as it is more than ``size``."""
    stream, found, step = zlib.decompressobj(), 0, b"-"
    while step and found <= size:
        step = stream.decompress(packed, _STEP)
        found, packed = found + len(step), stream.unconsumed_tail
    require(found == size and stream.eof and not stream.unused_data)


def _require_tables(colour: int, palette: bytes, see_through: bytes) -> None:
    require(len(palette) % 3 == 0 and len(palette) <= 768)
    require(bool(palette) or colour != _PALETTE)
    longest = {0: 2, 2: 6, _PALETTE: len(palette) // 3}.get(colour, 0)
    require(len(see_through) <= longest)
    require(colour == _PALETTE or len(see_through) in (0, longest))


def _found(chunks: list[_Chunk]) -> dict[bytes, bytes]:
    """Name -> content, except ``IDAT``: its pieces belong together."""
    names = [name for name, _, _ in chunks]
    if b"acTL" in names:
        raise AttachmentRefused("moving_picture")
    require(names[0] == b"IHDR" and max(map(names.count, _SINGLE)) == 1)
    found = {name: content for name, content, _ in chunks}
    require(len(found[b"IHDR"]) == 13 and not found[b"IEND"])
    return found | {b"IDAT": b"".join(part for name, part, _ in chunks if name == b"IDAT")}


def read(data: bytes) -> Picture:
    chunks = list(_chunks(data))
    found = _found(chunks)
    head, see_through = found[b"IHDR"], found.get(b"tRNS", b"")
    width, height = struct.unpack(">II", head[:8])
    require_size(width, height)
    size = _unpacked_size(head)
    _require_tables(head[9], found.get(b"PLTE", b""), see_through)
    _require_unpacks_to(size, found[b"IDAT"])
    kept = b"".join(whole for name, _, whole in chunks if name in _KEPT)
    transparent = head[9] in _WITH_ALPHA or bool(see_through)
    return Picture("png", width, height, HEAD + kept, transparent)
