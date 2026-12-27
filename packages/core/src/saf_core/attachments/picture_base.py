"""What the readers of all four picture types share (issue #261)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from .kinds import AttachmentRefused

PictureKind = Literal["png", "jpeg", "gif", "webp"]

#: Width and height, each.
MAX_SIDE = 8000
MAX_PIXELS = 25_000_000


@dataclass(frozen=True)
class Picture:
    kind: PictureKind
    width: int
    height: int
    #: Without the hidden data. This is what the person looks at and what Claude gets.
    content: bytes = field(repr=False)
    #: Two programs can show such a picture on different backgrounds.
    transparent: bool = False

    @property
    def mime(self) -> str:
        return f"image/{self.kind}"


def broken() -> AttachmentRefused:
    return AttachmentRefused("broken_picture")


def require(good: bool) -> None:
    if not good:
        raise broken()


def require_size(width: int, height: int) -> None:
    require(width > 0 and height > 0)
    if max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
        raise AttachmentRefused("too_many_pixels")


def piece(data: bytes, start: int, length: int) -> bytes:
    """Exactly ``length`` bytes, or the file is cut."""
    found = data[start : start + length]
    require(len(found) == length)
    return found
