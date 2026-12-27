"""Small made-up pictures for tests, without a program for pictures (issue #261).

``HIDDEN`` stands for what real pictures carry unseen: the name of a computer or a place.
"""

from __future__ import annotations

import struct
import zlib

HIDDEN = b"FAKE_HIDDEN_IN_PICTURE"


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(width: int = 4, height: int = 3, *more: bytes, rows: int | None = None) -> bytes:
    """Grey, with a comment, and something behind the end. ``more``: chunks before the content.
    ``rows``: other than ``height``; a huge picture gets few, because nobody may unpack it."""
    head = png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
    comment = png_chunk(b"tEXt", b"Comment\0" + HIDDEN)
    count = min(height, 100) if rows is None else rows
    body = png_chunk(b"IDAT", zlib.compress((b"\0" + b"\x80" * width) * count)) + png_chunk(
        b"IEND", b""
    )
    return b"\x89PNG\r\n\x1a\n" + head + comment + b"".join(more) + body + HIDDEN


def interlaced_png() -> bytes:
    """5 x 5 pixels: seven passes, two of them with one pixel in a row."""
    head = png_chunk(b"IHDR", struct.pack(">IIBBBBB", 5, 5, 8, 0, 0, 0, 1))
    sizes = ((1, 1), (1, 1), (2, 1), (1, 2), (3, 1), (2, 3), (5, 2))
    data = b"".join((b"\0" + b"\x80" * wide) * high for wide, high in sizes)
    body = png_chunk(b"IDAT", zlib.compress(data)) + png_chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + head + body


def _segment(marker: int, content: bytes) -> bytes:
    return struct.pack(">BBH", 0xFF, marker, len(content) + 2) + content


def jpeg(width: int = 4, height: int = 3) -> bytes:
    """The structure is real, the compressed data is not."""
    frame = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    notes = _segment(0xE1, b"Exif\0\0" + HIDDEN) + _segment(0xFE, HIDDEN)
    scan = _segment(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"\x12\xff\x00\x34\xff\xd0\x56"
    return b"\xff\xd8" + notes + _segment(0xC0, frame) + scan + b"\xff\xd9" + HIDDEN


GIF_IMAGE = b"\x2c" + struct.pack("<HHHHB", 0, 0, 1, 1, 0) + b"\x02\x02\x44\x01\x00"


def gif(width: int = 1, height: int = 1, images: int = 1) -> bytes:
    head = b"GIF89a" + struct.pack("<HHBBB", width, height, 0x80, 0, 0) + b"\0\0\0\xff\xff\xff"
    comment = b"\x21\xfe" + bytes([len(HIDDEN)]) + HIDDEN + b"\0"
    return head + comment + GIF_IMAGE * images + b"\x3b" + HIDDEN


def _webp_chunk(name: bytes, content: bytes) -> bytes:
    return name + struct.pack("<I", len(content)) + content + b"\0" * (len(content) % 2)


def webp(width: int = 4, height: int = 3, flags: int = 0x0C) -> bytes:
    """The long form, with camera data. The compressed data is not real."""
    size = struct.pack("<I", width - 1)[:3] + struct.pack("<I", height - 1)[:3]
    head = _webp_chunk(b"VP8X", bytes([flags, 0, 0, 0]) + size)
    bits = (width - 1) | (height - 1) << 14
    image = _webp_chunk(b"VP8L", b"\x2f" + struct.pack("<I", bits) + b"\0\0")
    body = b"WEBP" + head + image + _webp_chunk(b"EXIF", HIDDEN)
    return b"RIFF" + struct.pack("<I", len(body)) + body + HIDDEN


ALL = {"png": png(), "jpeg": jpeg(), "gif": gif(), "webp": webp()}
