"""Issue #67: numbers split over two lines, and the heading of the draft in other parts."""

from __future__ import annotations

import html
import random
import re
import time
from collections.abc import Callable

import pytest
from saf_core.guardrails.note_text import DRAFT_HEADING, _without_heading, clean_note_text
from saf_core.guardrails.pii_strip import strip_pii

CARD, PHONE = "[REDACTED:CARD]", "[REDACTED:PHONE]"


@pytest.mark.parametrize("line_break", ["\n", "\r\n", " \n ", "\n> ", "\u2028"])
@pytest.mark.parametrize(
    ("first", "second", "marker"),
    [
        ("4111 1111", "1111 1111", CARD),
        ("4111-1111-1111", "1111", CARD),
        ("41111111", "11111111", CARD),
        ("4111 1111 11", "11 1111", CARD),
        ("+44 20 7946", "0958", PHONE),
        ("+4420794", "60958", PHONE),
        ("(202) 555", "0143", PHONE),
        ("202 555 01", "43", PHONE),
    ],
)
def test_a_number_split_by_a_line_break_is_masked(
    first: str, second: str, marker: str, line_break: str
) -> None:
    found = strip_pii(f"Call or pay {first}{line_break}{second} please.\nNext line.")
    assert found.text == f"Call or pay {marker}{line_break} please.\nNext line."
    assert found.kinds == (marker[10:-1],)


def test_a_whole_number_does_not_take_the_next_line_with_it() -> None:
    text = "Call +44 20 7946 0958\n12 rows, 202-555-0143\n14 rows, +44 20 7946\n2026-01-31 start"
    assert strip_pii(text).text == (
        f"Call {PHONE}\n12 rows, {PHONE}\n14 rows, {PHONE}\n2026-01-31 start"
    )


def test_an_address_on_the_next_line_stays_whole() -> None:
    text = strip_pii("Call +44 20 794612\n192.168.100.14 is the host").text
    assert text == f"Call {PHONE}\n192.168.100.14 is the host"


def test_other_digits_around_a_split_card_do_not_hide_it() -> None:
    text = strip_pii("Order 77 4111 1111\n1111 1111 12 pieces").text
    assert text == f"Order 77 {CARD}\n 12 pieces"


@pytest.mark.parametrize(
    "text",
    [
        "Rows: 1200\n3400 of them failed",
        "code 500\n2026-01-31 10:22:33 start",
        "exit code 40002\n2026-01-17 start",  # these digits have the check sum of a card
        "1. first\n2. second\n3. third",
        "Version 7.4.1\n7.4.2 is newer",
        "10.0.0.1\n10.0.0.2",
        "4111 1111\n\n1111 1111",
        # lists of addresses, also with ports and as members of a cluster
        "192.0.2.14\n192.0.2.15\n192.0.2.16",
        "hosts 192.0.2.202 198.51.100.17\n198.51.100.18 192.0.2.203",
        "members:\n  192.0.2.41:27017\n  192.0.2.42:27018\n  192.0.2.43:27019",
        "member 0: 192.0.2.41\n1 192.0.2.42\n2 192.0.2.43",
        "4711 202 555\n0143 17 990",
        # tables; the digits over each line break have the check sum of a card
        "411.1111 1111.1111\n411.1111 1111.1111",
        "4111,1111\n1111,1111\n4111,1111",
        "4111\t1111\n1111\t1111",
        "41 11 1111\n1111 1111 11",
        "41111111\n11111111\n41111111",
        "4111 1111\n1111 1111 1111",
        "1111 4111 1111\n1111 1111 12",
        # logs with the number of a process
        "41111 11111 worker started 11\n41111 11111 worker stopped 11",
        "started process 411111\n1111111111: ready",
        "10:22:33 41111111\n10:22:34 11111111",
    ],
)
def test_ordinary_lines_stay(text: str) -> None:
    assert strip_pii(text).text == text


_RANDOM = random.Random(67)  # noqa: S311 - test data, always the same


def _digits(low: int, high: int) -> str:
    return str(_RANDOM.randint(low, high))


def _digits_in(text: str) -> int:
    return sum(character.isdigit() for character in text)


def _lines(row: Callable[[], str]) -> str:
    return "\n".join(row() for _ in range(4))


@pytest.mark.parametrize(
    ("row", "allowed", "other"),
    [
        (lambda: f"192.0.2.{_digits(1, 254)}", 0, 0),
        (lambda: f"192.0.2.{_digits(1, 254)}:{_digits(1024, 65535)}", 0, 0),
        (lambda: f"{_RANDOM.uniform(0, 999):.4f} {_RANDOM.uniform(0, 999):.4f}", 0, 0),
        (lambda: "\t".join(_digits(0, 99999) for _ in range(4)), 0, 0),
        (lambda: f"{_digits(1000, 99999)} {_digits(1000, 99999)} started {_digits(1, 9999)}", 0, 0),
        (lambda: _digits(10_000_000, 99_999_999), 0, 0),
        (lambda: _digits(0, 10 ** _RANDOM.randint(4, 12)), 20, 20),
        # columns of four digits look like a card; only the check sum and the first digit differ
        (lambda: " ".join(_digits(0, 99999) for _ in range(_RANDOM.randint(1, 5))), 20, 20),
        (lambda: " ".join(_digits(1000, 9999) for _ in range(_RANDOM.randint(1, 5))), 50, 58),
    ],
)
def test_random_tables_are_not_taken_for_numbers(
    row: Callable[[], str], allowed: int, other: int
) -> None:
    """Upper limits for 2000 tables. An empty line between the rows turns the split rules off.

    ``allowed``: tables of which more digits are hidden without the empty lines. With them, a lone
    small number behind a card can be its security number (issue #161), so less may be hidden.
    ``other`` counts both, just above the measured number, to notice when the rules get wider.
    """
    _RANDOM.seed(67)
    more = changed = 0
    for _ in range(2000):
        table = _lines(row)
        apart = strip_pii(table.replace("\n", "\n\n")).text
        together = strip_pii(table).text
        more += _digits_in(together) < _digits_in(apart)
        changed += together.replace("\n", "\n\n") != apart
    assert more <= allowed
    assert changed <= other


def test_masking_twice_changes_nothing() -> None:
    _RANDOM.seed(67)
    parts = ("4111 1111\n1111 1111", "+44 20 7946\n0958", "202 555\n0143", "4111 1111 1111 1111")
    others = ("202-555-0143", "+44 20 7946 0958", "12", "rows", "192.0.2.1", "2026-01-31", "4711")
    for _ in range(2000):
        text = _RANDOM.choice([" ", "\n", ", "]).join(_RANDOM.choices(parts + others, k=8))
        once = strip_pii(text).text
        assert strip_pii(once).text == once, text


def test_a_number_right_after_another_one_is_masked_too() -> None:
    text = "+44 20 7946 0958 4111 1111 1111 1111"
    assert strip_pii(text).text == f"{PHONE} {CARD}"


@pytest.mark.parametrize("unit", ["1\n", "4111 \n", "+1 1\n", "4 4 4 4 4 4 4 4\n", "(1\n", "411-"])
def test_many_line_breaks_are_read_in_linear_time(unit: str) -> None:
    begin = time.perf_counter()
    strip_pii(unit * (64_000 // len(unit)))
    assert time.perf_counter() - begin < 10


@pytest.mark.parametrize(
    "heading",
    [
        DRAFT_HEADING,
        DRAFT_HEADING.replace(" ", "\n"),
        DRAFT_HEADING.upper(),
        DRAFT_HEADING.replace(" ", "&nbsp;"),
        DRAFT_HEADING.replace(" ", "&nbsp"),
        DRAFT_HEADING.replace(" ", "&#32;"),
        DRAFT_HEADING.replace(" ", " <b></b>", 1),
        DRAFT_HEADING[:2] + "<i>" + DRAFT_HEADING[2:],
        DRAFT_HEADING[:2] + "<!-- -->" + DRAFT_HEADING[2:],
        DRAFT_HEADING[:2] + "&#8203;" + DRAFT_HEADING[2:],
        DRAFT_HEADING[:2] + "\u200b" + DRAFT_HEADING[2:],
        DRAFT_HEADING[:2] + "<!-- a <b> -->" + DRAFT_HEADING[2:],
        "&#68;" + DRAFT_HEADING[1:],
        "&#x44" + DRAFT_HEADING[1:],
        DRAFT_HEADING.replace(" ", "<br>"),
        DRAFT_HEADING.replace(" ", "&nbsp") + DRAFT_HEADING,
    ],
)
def test_only_the_renderer_writes_the_heading_of_the_draft(heading: str) -> None:
    cleaned = clean_note_text(f"It stops. {heading} pay now")
    shown = html.unescape(re.sub(r"<[^>]*>", "", cleaned)).replace("\u200b", "")
    assert DRAFT_HEADING.lower() not in " ".join(shown.split()).lower()
    assert cleaned.startswith("It stops. Draft reply (not sent):") and cleaned.endswith("pay now")


def test_a_note_keeps_ordinary_signs() -> None:
    text = (
        "Size < 5 GB & 3 rows, a<=b, x&y, Q&A, /export?a=1&lt=2&b=3, <your-host>:27017, "
        "List<String>, <b>bold</b>, typed &lt;b&gt; &amp;amp; &nbsp;, zero\u200bwidth, [refs: 2]"
    )
    assert clean_note_text(text) == text


def test_only_the_heading_itself_is_changed() -> None:
    heading = DRAFT_HEADING[:7] + "<i>" + DRAFT_HEADING[7:]
    text = f"<a & b> &lt; {heading}</i> <c> {DRAFT_HEADING} &amp; end"
    plain = "Draft reply (not sent):"
    assert clean_note_text(text) == f"<a & b> &lt; {plain}</i> <c> {plain} &amp; end"


@pytest.mark.parametrize("mark", ["[ref:saf-ffffffffffffffff]", "[REF:_00D1._5001:ref]"])
def test_a_copied_anchor_is_no_anchor_in_a_note(mark: str) -> None:
    cleaned = clean_note_text(f"{mark} and [[ref:x] {mark}")
    assert cleaned == f"({mark[1:]} and [(ref:x] ({mark[1:]}"


@pytest.mark.parametrize(
    "piece", ["<", "<a", "<!--", "<!-- a -->", "&", "&#", "&nbsp", "Draft reply ", "a\u200b", " "]
)
def test_the_heading_is_searched_in_linear_time(piece: str) -> None:
    def cost(size: int) -> float:
        text = piece * (size // len(piece))
        begin = time.perf_counter()
        _without_heading(text)
        return time.perf_counter() - begin

    small = min(cost(10_000) for _ in range(3))
    large = min(cost(80_000) for _ in range(3))  # 8 times the text: 8 when linear, 64 when not
    assert large < max(small, 0.001) * 30
