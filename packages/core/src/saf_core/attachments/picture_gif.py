"""GIF: one image, how it is shown, and nothing behind its compressed data."""

from __future__ import annotations

import struct
from collections.abc import Iterator

from .kinds import AttachmentRefused
from .picture_base import Picture, piece, require, require_size

_IMAGE, _EXTENSION, _TRAILER, _CONTROL = 0x2C, 0x21, 0x3B, 0xF9
_MOST_CODES = 4096


def _colours(flags: int) -> int:
    """Bytes of the colour table that follows."""
    return 3 * 2 ** ((flags & 7) + 1) if flags & 0x80 else 0


def _sub_blocks(data: bytes, start: int) -> int:
    """Where a row of small blocks ends."""
    at = start
    while length := data[at]:
        at += length + 1
    return at + 1


def _blocks(data: bytes, start: int) -> Iterator[tuple[int, bytes]]:
    """Kind and the whole block, up to the end mark."""
    at = start
    while (kind := data[at]) != _TRAILER:
        if kind == _IMAGE:
            end = _sub_blocks(data, at + 11 + _colours(data[at + 9]))
        else:
            require(kind == _EXTENSION)
            kind, end = data[at + 1], _sub_blocks(data, at + 2)
        yield kind, piece(data, at, end - at)
        at = end


def _joined(image: bytes, start: int) -> bytes:
    parts, at = [], start
    while length := image[at]:
        parts.append(image[at + 1 : at + 1 + length])
        at += length + 1
    return b"".join(parts)


class _Codes:
    """Follows the compressed data without making a picture: how many pixels each code stands
    for."""

    def __init__(self, bits: int) -> None:
        require(2 <= bits <= 8)
        self.clear = 1 << bits
        self.first_width = bits + 1
        self.reset()

    def reset(self) -> None:
        self.pixels = [1] * self.clear + [0, 0]
        self.width = self.first_width
        self.before = 0

    def take(self, code: int) -> int:
        """Pixels of this code; the table grows as in every reader of GIF."""
        known = len(self.pixels)
        if self.before and known < _MOST_CODES:
            self.pixels.append(self.before + 1)
            if known + 1 == 1 << self.width and self.width < 12:
                self.width += 1
        require(code < len(self.pixels) and self.pixels[code] > 0)
        self.before = self.pixels[code]
        return self.before


def _require_ends_with_picture(packed: bytes, bits: int, pixels: int) -> None:
    codes, found = _Codes(bits), 0
    waiting = have = 0
    for at, byte in enumerate(packed, start=1):
        waiting |= byte << have
        have += 8
        while have >= codes.width:
            code = waiting & ((1 << codes.width) - 1)
            waiting >>= codes.width
            have -= codes.width
            if code == codes.clear + 1:
                require(found == pixels and at == len(packed) and waiting == 0)
                return
            if code == codes.clear:
                codes.reset()
                continue
            found += codes.take(code)
            require(found <= pixels)
    require(found == pixels and waiting == 0)  # some programs leave the end code out


def _image(blocks: list[tuple[int, bytes]]) -> tuple[bytes, bytes]:
    """The image and what stands before it about transparency."""
    kinds = [kind for kind, _ in blocks]
    if kinds.count(_IMAGE) > 1:
        raise AttachmentRefused("moving_picture")
    require(_IMAGE in kinds)
    at = kinds.index(_IMAGE)
    controls = [whole for kind, whole in blocks[:at] if kind == _CONTROL]
    require(all(len(whole) == 8 and whole[2] == 4 for whole in controls))
    return blocks[at][1], b"".join(controls[-1:])


def read(data: bytes) -> Picture:
    width, height, flags = struct.unpack("<HHB", piece(data, 6, 5))
    require_size(width, height)
    start = 13 + _colours(flags)
    head = piece(data, 0, start)
    image, control = _image(list(_blocks(data, start)))
    left, top, wide, high = struct.unpack("<HHHH", image[1:9])
    require(left + wide <= width and top + high <= height)
    at = 10 + _colours(image[9])
    _require_ends_with_picture(_joined(image, at + 1), image[at], wide * high)
    see_through = bool(control and control[3] & 1) or (wide, high) != (width, height)
    content = head + control + image + bytes([_TRAILER])
    return Picture("gif", width, height, content, see_through)
