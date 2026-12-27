"""Issue #261: a picture is recognised by its content, limited, and freed of hidden data."""

from __future__ import annotations

import struct
from typing import Any

import pytest
from h07_testkit import run
from h13_testkit import chunks
from saf_core.attachments.kinds import AttachmentRefused, kind_of
from saf_core.attachments.picture_file import MAX_PIXELS, MAX_SIDE, fetch, read_picture
from saf_testkit import made_up_pictures as made_up


def reason(data: bytes, **limits: Any) -> str:
    with pytest.raises(AttachmentRefused) as caught:
        run(fetch(chunks(data), **limits))
    return caught.value.reason


@pytest.mark.parametrize("kind", made_up.ALL)
def test_the_type_and_size_come_from_the_content_and_hidden_data_goes(kind: str) -> None:
    data = made_up.ALL[kind]
    picture = read_picture(data)
    size = (1, 1) if kind == "gif" else (4, 3)
    assert (picture.kind, picture.width, picture.height) == (kind, *size)
    assert picture.mime == f"image/{kind}"
    assert made_up.HIDDEN in data and made_up.HIDDEN not in picture.content
    assert read_picture(picture.content) == picture  # still a whole picture; nothing more to remove


def test_what_belongs_to_the_picture_stays_unchanged() -> None:
    assert b"\x12\xff\x00\x34\xff\xd0\x56\xff\xd9" in read_picture(made_up.jpeg()).content
    adobe = b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00\x01"
    with_adobe = made_up.jpeg().replace(b"\xff\xc0", adobe + b"\xff\xc0", 1)
    assert adobe in read_picture(with_adobe).content
    see_through = made_up.png_chunk(b"tRNS", b"\0\0")
    assert see_through in read_picture(made_up.png(4, 3, see_through)).content


@pytest.mark.parametrize("kind", made_up.ALL)
def test_every_cut_of_the_file_is_refused(kind: str) -> None:
    whole = read_picture(made_up.ALL[kind]).content
    for length in range(12, len(whole)):
        with pytest.raises(AttachmentRefused):
            read_picture(whole[:length])


@pytest.mark.parametrize(
    "data",
    [b"", b"PK\x03\x04", b"%PDF-1.7", b"<svg/>", b"BM" + bytes(60), b"RIFF\x04\0\0\0WAVE"],
)
def test_another_file_is_no_picture(data: bytes) -> None:
    assert reason(data) == "not_a_picture"


@pytest.mark.parametrize("make", [made_up.png, made_up.jpeg, made_up.gif, made_up.webp])
def test_a_small_file_that_unpacks_to_a_huge_picture_is_refused(make: Any) -> None:
    assert reason(make(MAX_SIDE + 1, 1)) == "too_many_pixels"
    side = int(MAX_PIXELS**0.5) + 1
    assert reason(make(side, side)) == "too_many_pixels"
    assert read_picture(make(MAX_SIDE, 10)).width == MAX_SIDE


def test_too_many_bytes_stop_the_download() -> None:
    assert reason(made_up.png() + bytes(5000), most=4000) == "picture_too_large"


def test_a_picture_that_moves_is_refused() -> None:
    moving = made_up.png(4, 3, made_up.png_chunk(b"acTL", struct.pack(">II", 2, 0)))
    for data in (moving, made_up.gif(images=2), made_up.webp(flags=0x02)):
        assert reason(data) == "moving_picture"


def test_sizes_that_contradict_each_other_are_refused() -> None:
    assert reason(made_up.png(0, 3)) == "broken_picture"
    outside = made_up.gif().replace(made_up.GIF_IMAGE[:9], b"\x2c\0\0\0\0\xff\xff\xff\xff")
    assert reason(outside) == "broken_picture"
    webp = made_up.webp()
    assert reason(webp.replace(webp[24:30], b"\x01\0\0\x01\0\0", 1)) == "broken_picture"
    assert reason(made_up.png().replace(b"\0\0\0\x04", b"\0\0\0\x05", 1)) == "broken_picture"


def test_a_webp_that_calls_itself_a_text_is_named_a_picture() -> None:
    with pytest.raises(AttachmentRefused, match="image"):
        kind_of(made_up.webp())
