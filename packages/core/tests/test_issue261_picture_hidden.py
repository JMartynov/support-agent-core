"""Issue #261, review: no crafted picture blocks the program or carries more than is needed."""

from __future__ import annotations

import struct
import time

import pytest
from h07_testkit import run
from h13_testkit import chunks
from saf_core.attachments.kinds import AttachmentRefused
from saf_core.attachments.picture_file import fetch, read_picture
from saf_core.attachments.picture_jpeg import MAX_TABLES
from saf_testkit import made_up_pictures as made_up

SECRET = b"SECRET_METADATA"
END = made_up.png_chunk(b"IEND", b"")
SCAN = b"\x12\xff\x00"


def _with_run(length: int, end: bytes) -> bytes:
    data = made_up.jpeg()
    return data[: data.index(SCAN)] + b"\xff" * length + end


@pytest.mark.parametrize("end", [b"\0\xff\xd9", b"\xd9", b""])
def test_a_long_run_of_one_byte_takes_no_time(end: bytes) -> None:
    data = _with_run(3_000_000, end)
    start = time.perf_counter()
    try:
        read_picture(data)
    except AttachmentRefused as exc:
        assert exc.reason == "broken_picture"
    assert time.perf_counter() - start < 2


def test_another_file_than_the_expected_one_is_not_read_at_all() -> None:
    with pytest.raises(AttachmentRefused) as caught:
        run(fetch(chunks(b"no picture"), expected="0" * 64))
    assert caught.value.reason == "picture_changed"


@pytest.mark.parametrize("marker", [*range(0x02, 0xC0, 17), 0xC8, 0xCC, 0xDC, 0xDE, 0xDF])
def test_a_jpeg_keeps_only_known_segments(marker: int) -> None:
    _gone(marker)


@pytest.mark.parametrize("marker", [*range(0xE0, 0xFF)])
def test_a_jpeg_loses_every_note(marker: int) -> None:
    _gone(marker)


def _gone(marker: int) -> None:
    data = made_up.jpeg()
    more = struct.pack(">BBH", 0xFF, marker, len(SECRET) + 2) + SECRET
    assert read_picture(data[:2] + more + data[2:]) == read_picture(data)


DQT, DHT = 0xDB, 0xC4
TWO_CODES = b"\x02" + bytes(15) + b"ab"


def _with_tables(marker: int, *segments: bytes) -> bytes:
    data = made_up.jpeg()
    more = [struct.pack(">BBH", 0xFF, marker, len(s) + 2) + s for s in segments]
    return data[:2] + b"".join(more) + data[2:]


@pytest.mark.parametrize(
    ("marker", "tables"),
    [
        (DQT, b"\x00" + bytes(64) + b"\x13" + bytes(128)),
        (DHT, b"\x00" + TWO_CODES + b"\x13" + TWO_CODES),
        (DHT, b"\x11" + bytes(14) + b"\x80\x80" + bytes(256)),
    ],
)
def test_real_jpeg_tables_stay(marker: int, tables: bytes) -> None:
    assert tables in read_picture(_with_tables(marker, tables)).content


@pytest.mark.parametrize(
    ("marker", "tables"),
    [
        (DQT, b""),
        (DQT, SECRET),
        (DQT, b"\x00" + bytes(63)),
        (DQT, b"\x00" + bytes(64) + SECRET),
        (DQT, b"\x04" + bytes(64)),
        (DQT, b"\x20" + bytes(256)),
        (DHT, b""),
        (DHT, SECRET),
        (DHT, b"\x00" + TWO_CODES[:-1]),
        (DHT, b"\x00" + TWO_CODES + SECRET),
        (DHT, b"\x04" + TWO_CODES),
        (DHT, b"\x20" + TWO_CODES),
        (DHT, b"\x00" + bytes(14) + b"\x80\x81" + bytes(257)),
    ],
)
def test_other_data_in_a_jpeg_table_is_refused(marker: int, tables: bytes) -> None:
    with pytest.raises(AttachmentRefused) as caught:
        read_picture(_with_tables(marker, tables))
    assert caught.value.reason == "broken_picture"


def test_the_number_of_jpeg_tables_is_limited() -> None:
    table = b"\x00" + TWO_CODES
    assert read_picture(_with_tables(DHT, *[table] * MAX_TABLES))
    for segments in ([table] * (MAX_TABLES + 1), [table * (MAX_TABLES + 1)]):
        with pytest.raises(AttachmentRefused):
            read_picture(_with_tables(DHT, *segments))


def test_the_adobe_segment_keeps_only_how_colours_are_stored() -> None:
    data = made_up.jpeg()
    adobe = b"\xff\xee\x00\x0eAdobe" + b"HIDDEN" + b"\x02"
    content = read_picture(data[:2] + adobe + data[2:]).content
    assert b"HIDDEN" not in content and b"Adobe\x00\x64\x00\x00\x00\x00\x02" in content


@pytest.mark.parametrize("name", [b"tRNS", b"PLTE"])
def test_a_png_with_a_wrong_or_second_table_is_refused(name: bytes) -> None:
    good = {b"tRNS": b"\0\0", b"PLTE": bytes(6)}[name]
    for pieces in ([SECRET + b"xx"], [good, good]):
        more = [made_up.png_chunk(name, piece) for piece in pieces]
        with pytest.raises(AttachmentRefused):
            read_picture(made_up.png(4, 3, *more))


def test_a_png_ends_with_its_picture() -> None:
    data = made_up.png()
    late = [
        made_up.png_chunk(b"IEND", SECRET),
        made_up.png_chunk(b"IDAT", SECRET) + END,  # behind the end of the compressed data
    ]
    for tail in late:
        with pytest.raises(AttachmentRefused):
            read_picture(data.replace(END, tail))


@pytest.mark.parametrize("rows", [2, 4, 1_000_000])
def test_a_png_unpacks_to_exactly_its_size(rows: int) -> None:
    with pytest.raises(AttachmentRefused):
        read_picture(made_up.png(4, 3, rows=rows))


def test_an_interlaced_png_is_accepted() -> None:
    assert read_picture(made_up.interlaced_png()).width == 5


@pytest.mark.parametrize("kind", [0xF9, 0xFE, 0x01, 0xFF])
def test_a_gif_keeps_no_block_with_other_data(kind: int) -> None:
    more = bytes([0x21, kind, len(SECRET)]) + SECRET + b"\0"
    data = made_up.gif().replace(made_up.GIF_IMAGE, more + made_up.GIF_IMAGE)
    try:
        assert SECRET not in read_picture(data).content
    except AttachmentRefused as exc:
        assert kind == 0xF9 and exc.reason == "broken_picture"


def test_a_gif_ends_with_its_picture() -> None:
    late = made_up.GIF_IMAGE[:-1] + bytes([len(SECRET)]) + SECRET + b"\0"
    for image in (late, made_up.GIF_IMAGE.replace(b"\x02\x44\x01", b"\x03\x44\x01S")):
        with pytest.raises(AttachmentRefused):
            read_picture(made_up.gif().replace(made_up.GIF_IMAGE, image))


def test_a_transparent_picture_is_named() -> None:
    see_through = made_up.png(4, 3, made_up.png_chunk(b"tRNS", b"\0\0"))
    control = b"\x21\xf9\x04\x01\0\0\0\0"
    gif = made_up.gif().replace(made_up.GIF_IMAGE, control + made_up.GIF_IMAGE)
    for data in (see_through, gif, made_up.webp(flags=0x10)):
        assert read_picture(data).transparent
    for data in made_up.ALL.values():
        assert not read_picture(data).transparent
