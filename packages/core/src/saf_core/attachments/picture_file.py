"""One picture, checked and without its hidden data (issue #261).

The type comes from the content, never from the name. What a viewer does not need is left out:
comments, camera data and place, colour profiles, small previews, and anything behind the end of the
picture. No picture is made here: the compressed data of PNG and GIF is only followed to its end,
in small steps; that of JPEG and WEBP is not looked into. What can be *seen* stays, also names and
passwords.
"""

from __future__ import annotations

import asyncio
import re
import struct
import zlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from hashlib import sha256

from . import picture_gif, picture_jpeg, picture_png, picture_webp
from .kinds import AttachmentRefused
from .picture_base import MAX_PIXELS, MAX_SIDE, Picture, broken, require_size

__all__ = ["MAX_PICTURE_BYTES", "MAX_PIXELS", "MAX_SIDE", "Fetched", "Picture", "fetch"]
__all__ += ["read_picture"]

MAX_PICTURE_BYTES = 3 * 1024 * 1024


@dataclass(frozen=True)
class Fetched:
    #: Of the file as it is in the ticket.
    sha256: str
    size: int
    picture: Picture


async def fetch(
    chunks: AsyncIterator[bytes], most: int = MAX_PICTURE_BYTES, expected: str = ""
) -> Fetched:
    """The picture that arrives, only in memory; refused as soon as it is too large. ``expected``:
    its SHA-256; another file is refused before anything in it is read."""
    data = bytearray()
    async for chunk in chunks:
        data += chunk
        if len(data) > most:
            raise AttachmentRefused("picture_too_large")
    whole = bytes(data)
    found = sha256(whole).hexdigest()
    if expected and found != expected:
        raise AttachmentRefused("picture_changed")
    return Fetched(found, len(whole), await asyncio.to_thread(read_picture, whole))


def read_picture(data: bytes) -> Picture:
    """``AttachmentRefused`` for everything that is not one whole, still picture within the
    limits."""
    for begins, reader in _READERS:
        if begins.match(data):
            try:
                picture = reader(data)
            except (struct.error, IndexError, zlib.error):
                raise broken() from None
            require_size(picture.width, picture.height)
            return picture
    raise AttachmentRefused("not_a_picture")


_READERS: tuple[tuple[re.Pattern[bytes], Callable[[bytes], Picture]], ...] = (
    (re.compile(re.escape(picture_png.HEAD)), picture_png.read),
    (re.compile(rb"\xff\xd8\xff"), picture_jpeg.read),
    (re.compile(rb"GIF8[79]a"), picture_gif.read),
    (re.compile(rb"RIFF.{4}WEBP", re.S), picture_webp.read),
)
