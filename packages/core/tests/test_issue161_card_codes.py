"""A card number next to other digits, and its security number (issue #161). Test numbers only."""

from __future__ import annotations

import random
import re
import time

import pytest
from saf_adapter_sdk.trimming import TRUNCATION_MARKER
from saf_core.dedup.engine import RULE_SUBJECT, SUBJECT
from saf_core.guardrails.card_codes import mask_codes
from saf_core.guardrails.cut_text import PLAIN, RULES, TYPED, Reader, read_cut
from saf_core.guardrails.pii_strip import mask, strip_pii

CARD = "[REDACTED:CARD]"
CODE = "[REDACTED:CARD_CODE]"
CARDS = ["4111 1111 1111 1111", "4111-1111-1111-1111", "4111111111111111"]
CARDS += ["3782 822463 10005", "378282246310005", "3056 930902 5904", "5555 5555 5555 4444"]
SPLIT = ["4111 1111\n1111 1111", "4111 1111 1111\n1111", "3782 822463\n10005"]
READERS = [TYPED, RULES, PLAIN, SUBJECT, RULE_SUBJECT]


@pytest.mark.parametrize(
    "behind",
    [" 123", ", 123", "-123", "/123", " (123)", " | 123", "\n123", ": 123", " #123", "\t123"],
)
@pytest.mark.parametrize("card", [*CARDS, *SPLIT])
def test_the_card_and_the_number_behind_it_are_hidden(card: str, behind: str) -> None:
    found = strip_pii(f"Card {card}{behind}")
    assert not re.search(r"\d", found.text), found
    assert found.kinds == ("CARD", "CARD_CODE")


@pytest.mark.parametrize(
    "behind",
    [
        *(
            " 12/27 123",
            " 12/27, 123",
            " 12 27 123",
            " 1227 123",
            " 12.27 123",
            "\t12/27\t123",
            " code 123",
            " Code: 123",
            " 12/2027 123",
            "\n12/27\n123",
        ),
        *(" 123 12/27", "\n123\n12/27", " CVC 123", " CVV2: 123", " cvc is 123", " CVC-Code: 123"),
        *(" exp 12/27 cvc 123", " security code 123", " Pr\u00fcfnummer: 123", ", CVV 123 please"),
    ],
)
@pytest.mark.parametrize("card", [*CARDS, *SPLIT])
def test_with_an_expiry_date_or_a_name(card: str, behind: str) -> None:
    out = mask(f"Card {card}{behind}")
    assert CARD in out and CODE in out and "123" not in out
    assert not any(part in out for part in ("1111", "8224", "9309", "5555"))


GAPS = [" ", "-", "\u00a0", "\u2009", "\u202f", "&nbsp;", "&#160;", "\u2013", "\uff0d", " \u200b"]
NEXT = ["5555 5555 5555 4444", "3782 822463 10005", "202 555 0143", "+49 30 12345678"]
NEXT += ["DE89 3704 0044 0532 0130 00", "GB82 WEST 1234 5698 7654 32"]


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("second", NEXT)
def test_the_next_number_is_no_security_number(second: str, gap: str) -> None:
    """Its first digits would be hidden, and the rest would no longer look like a number."""
    for between in (", ", " ", "\n", ": ", " or "):
        text = f"4111 1111 1111 1111{between}{second.replace(' ', gap)}"
        out = mask(text)
        assert not re.search(r"\d", re.sub("&#160;", "", out)), (text, out)
        assert mask(out) == out


@pytest.mark.parametrize("before", ["Card-", "card no.", "Card:", "card_no=", "#", "Nr. "])
@pytest.mark.parametrize("card", CARDS)
def test_a_word_right_before_the_card(card: str, before: str) -> None:
    assert mask(f"{before}{card} 123") == f"{before}{CARD} {CODE}"


@pytest.mark.parametrize(
    "card", ["4111 1111-1111 1111", "4111 1111  1111 1111", "41111111 11111111"]
)
def test_mixed_gaps(card: str) -> None:
    assert mask(f"{card} 123") == f"{CARD} {CODE}"


def test_four_digits_are_a_security_number_too() -> None:
    assert mask("3782 822463 10005 1234") == f"{CARD} {CODE}"
    assert mask("378282246310005, 1234") == f"{CARD}, {CODE}"


@pytest.mark.parametrize("before", ["123 ", "55 ", "2026 ", "Order 4711, "])
@pytest.mark.parametrize("card", CARDS)
def test_digits_before_the_card_do_not_uncover_it(card: str, before: str) -> None:
    assert mask(f"{before}{card} 12") == f"{before}{CARD} 12"


def test_two_possible_cards_in_one_row_are_both_hidden() -> None:
    assert mask("Row 4006 4111 1006 1111 1234 end") == f"Row {CARD} end"


def test_a_security_number_with_its_name_before_the_card() -> None:
    assert mask("CVC 123, 4111 1111 1111 1111") == f"CVC {CODE}, {CARD}"
    assert mask("cvc&nbsp;123") != "cvc&nbsp;123"
    assert mask("My CVV is 123.") == f"My CVV is {CODE}."


@pytest.mark.parametrize("gap", ["\u00a0", "\u2009", "&nbsp;", "\u200b ", "\u2013"])
def test_unusual_gaps_before_the_security_number(gap: str) -> None:
    for text in (f"4111 1111 1111 1111{gap}123", f"4111{gap}1111{gap}1111{gap}1111{gap}123"):
        assert mask(text).startswith(CARD) and "123" not in mask(text), text


@pytest.mark.parametrize("reader", READERS)
def test_every_reader_hides_both(reader: Reader) -> None:
    out = reader.masked("Payment 4111 1111 1111 1111 123 failed")
    assert "1111" not in out and "123" not in out and "failed" in out


@pytest.mark.parametrize("reader", READERS)
def test_a_text_cut_at_any_place_shows_neither(reader: Reader) -> None:
    text = "Payment 4111 1111 1111 1111 123 failed"
    for size in range(9, len(text)):
        cut = text[:size] + " " + TRUNCATION_MARKER.format(n=len(text) - size)
        for whole in (text, None):
            out = reader.mask(read_cut(cut, whole, reader))
            assert not re.search(r"\d", out.partition("[TRUNCATED")[0]), (size, whole, out)


@pytest.mark.parametrize(
    "text",
    [
        "{}, 150.00 EUR",
        "{} 5678 9012",
        "{} 2026-12-24 10:22",
        "{}\n123\n456",
        "{}\n500 rows",
        "{}\n1127 123",
        "{}\n12/27/2026",
        "{}\n123 1127",
        "{}\n123 12/27/2026",
        "{}\n12/27 123 rows",
        "security code 123",
        "4111 1111 1111 1112 123",
        "order 123 4567, build 1234",
        "version 4.1.1 after 123 days",
        "CVC 12345",
    ],
)
def test_other_numbers_stay(text: str) -> None:
    assert mask(text.format("4111 1111 1111 1111")) == text.format(CARD)


@pytest.mark.parametrize(
    "piece",
    [
        "4111 ",
        "4111 1111\n",
        "cvc is code ",
        "[REDACTED:CARD]\n",
        "[REDACTED:CARD] 12 ",
        "[REDACTED:CARD]\nexp ",
        "4111 1111 1111 1111 exp 12/27 ",
        "&nbsp",
    ],
)
def test_the_time_grows_with_the_length_only(piece: str) -> None:
    def seconds(size: int) -> float:
        text = (piece * size)[:size]
        rounds = []
        for _ in range(3):
            start = time.process_time()
            mask(text)
            rounds.append(time.process_time() - start)
        return min(rounds)

    assert seconds(80_000) < 12 * max(seconds(20_000), 0.05)


_RANDOM = random.Random(161)  # noqa: S311 - test data, always the same


def _row(groups: int, last: int) -> str:
    row = [str(_RANDOM.randint(1000, 9999)) for _ in range(groups)]
    return " ".join([*row, str(_RANDOM.randint(10 ** (last - 1), 10**last - 1))])


@pytest.mark.parametrize(
    ("groups", "last", "most"), [(4, 3, 16), (4, 2, 16), (3, 3, 12), (2, 3, 0)]
)
def test_rows_of_ordinary_numbers_mostly_stay(groups: int, last: int, most: int) -> None:
    """In percent. Before, one of ten rows with the digits of a card was hidden."""
    _RANDOM.seed(161)
    hidden = sum(CARD in mask(_row(groups, last)) for _ in range(2000))
    assert hidden <= most * 20


def test_a_phone_number_next_to_a_security_number() -> None:
    """Without the security number it stands alone in its line."""
    out = strip_pii("(0170)&nbsp;1234567, jane.doe@example.test CVC 123")
    assert out.text == f"[REDACTED:PHONE], [REDACTED:EMAIL] CVC {CODE}"
    assert out.kinds == ("EMAIL", "CARD_CODE", "PHONE")


def test_random_texts_stay_after_the_second_masking() -> None:
    _RANDOM.seed(161)
    words = [*CARDS, *NEXT, "(0170) 1234567", "0171 1234567", "jane.doe@example.test", "row"]
    words += ["123", "CVC 123", "12/27", "1234", "5678", "2026-12-24", "code", "security code 123"]
    for _ in range(3000):
        parts = [w.replace(" ", _RANDOM.choice(GAPS)) for w in _RANDOM.choices(words, k=6)]
        once = mask("".join(p + _RANDOM.choice([" ", ", ", "\n", ": "]) for p in parts))
        assert mask(once) == once


def test_masking_twice_changes_nothing() -> None:
    for card in [*CARDS, *SPLIT]:
        for behind in (" 123 456", " 123, 456", " 1227 1234 123", "\n123\n\n456", " 123 CVC 123"):
            once = mask(card + behind)
            assert mask(once) == once and mask_codes(once) == once


@pytest.mark.parametrize(
    "text",
    [
        "4111 1111\n1111 1111 1111",  # month 11 of 2011 is no expiry date of a card in use
        "4111 1111\n1111 1111 0119",
        "4111 1111\n1111 1111 1250",
        "started process 411111\n1111111111: ready",
        "started process 411111\n1111111111: 12345 rows",
        "started process 411111\n1111111111: 12 rows",
        "started process 411111\n1111111111: export of codes",
    ],
)
def test_a_table_or_a_log_over_a_line_break_stays(text: str) -> None:
    assert strip_pii(text).text == text


@pytest.mark.parametrize("behind", [" 1227", " 0120", " 1249"])
def test_an_expiry_date_behind_a_split_card_does_not_hide_it(behind: str) -> None:
    assert strip_pii(f"4111 1111\n1111 1111{behind}").text.startswith("[REDACTED:CARD]")


@pytest.mark.parametrize(
    "name", ["", "CVC ", "cvv: ", "Security code ", "Sicherheitscode ", "code "]
)
def test_a_colon_and_the_security_number_behind_a_split_card(name: str) -> None:
    masked = strip_pii(f"4111 1111\n1111 1111: {name}123").text
    assert not any(character.isdigit() for character in masked)


@pytest.mark.parametrize(
    "behind", ["12/27", "12/2027 123", "exp 12/27", "Expiry: 12/27", "expires 1/27"]
)
def test_a_colon_and_the_expiry_date_behind_a_split_card(behind: str) -> None:
    masked = strip_pii(f"4111 1111\n1111 1111: {behind}").text
    assert masked.startswith("[REDACTED:CARD]") and "1111" not in masked


@pytest.mark.parametrize("name", ["", "exp ", "Exp: ", "EXP. ", "expiry ", "expires: "])
@pytest.mark.parametrize("card", ["4111 1111 1111 1111", "4111 1111\n1111 1111"])
def test_the_security_number_behind_a_named_expiry_date(card: str, name: str) -> None:
    for between in (" ", ", ", ": ", "\n"):
        for rest in (f"{name}12/27 123", f"{name}12/2027, 1234", f"123 {name}12/27"):
            masked = strip_pii(f"{card}{between}{rest}").text
            assert "[REDACTED:CARD]" in masked, (between, rest)
            assert not re.search(r"(?<!\d)(?<!/)\d{3,4}(?!\d)", masked), (between, rest, masked)
