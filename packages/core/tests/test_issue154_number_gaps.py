"""Issue #154: numbers with unusual gaps, and IBANs with dashes. Only published example numbers."""

from __future__ import annotations

import random
import time
from pathlib import Path
from string import ascii_uppercase, digits

import pytest
from core_testkit import Harness, rule_based, ticket
from saf_core.dedup.engine import RULE_SUBJECT, SUBJECT
from saf_core.guardrails.cut_text import PLAIN, RULES, TYPED, Reader
from saf_core.guardrails.pii_strip import mask, strip_pii

READERS = {"typed": TYPED, "rules": RULES, "plain": PLAIN, "subject": SUBJECT, "both": RULE_SUBJECT}
VALUES = {
    "CARD": "4111 1111 1111 1111",
    "PHONE": "+49 30 1234 5678",
    "IBAN": "DE89 3704 0044 0532 0130 00",
}
WRITTEN = ["&nbsp;", "&nbsp", "&#160;", "&#xA0;", "&#32;", "&ensp;", "&thinsp;", "&#8239;"]
WRITTEN += ["&amp;nbsp;", "&amp;amp;nbsp;", "&zwnj;", "&#8209;", " &nbsp;", "&nbsp;&nbsp;"]
TYPED_GAPS = ["\u00a0", "\u2007", "\u2009", "\u202f", "\u3000", "\u200b", "\u2011", "\u2013"]
TYPED_GAPS += ["\uff0d", "\ufe0f", "\u034f", "\u180e"]


@pytest.mark.parametrize("reader", READERS.values(), ids=READERS)
@pytest.mark.parametrize("gap", WRITTEN + TYPED_GAPS)
def test_a_number_with_unusual_gaps_is_masked(reader: Reader, gap: str) -> None:
    for kind, value in VALUES.items():
        written = value.replace(" ", gap)
        out = reader.masked(f"See {written} please")
        assert f"[REDACTED:{kind}]" in out, (kind, out)
        assert not any(group in out for group in ("1111", "5678", "3704")), (kind, out)
        assert mask(out) == out


@pytest.mark.parametrize("gap", WRITTEN + TYPED_GAPS)
def test_the_model_gets_no_card_number_of_a_subject(tmp_path: Path, gap: str) -> None:
    subject = f"Card {VALUES['CARD'].replace(' ', gap)}"
    harness = Harness(tmp_path, [ticket("t1", subject, "The import stops.")], rule_based())
    harness.run("t1")
    assert harness.llm is not None and harness.llm.requests
    assert "1111" not in str(harness.llm.requests)


@pytest.mark.parametrize(
    "text",
    [
        "It takes 10&nbsp;seconds, 20\u201330 rows",
        "1\u202f234\u202f567 rows in 3&nbsp;files",
        "A&amp;B, R&D; 5 &lt; 6, 7&lt;8",
        "Version 2026.1\u00a0(64&nbsp;bit)",
        "4111\t1111\t1111\t1111",  # columns of a table
        "4111&copy;1111&copy;1111&copy;1111",
    ],
)
def test_a_text_without_a_value_stays_as_it_was_written(text: str) -> None:
    assert strip_pii(text).text == text


def test_other_references_next_to_a_masked_number_stay() -> None:
    assert mask("a@b.example 5&nbsp;6") == "[REDACTED:EMAIL] 5&nbsp;6"
    card = VALUES["CARD"].replace(" ", "&nbsp;")
    assert mask(f"R&amp;D, 1\t2: {card}") == "R&amp;D, 1\t2: [REDACTED:CARD]"


#: Hidden as written, but the plain reading makes one number of it that is no card.
AS_WRITTEN = [f"{VALUES['CARD']}{gap}123" for gap in ("\u2009", "&nbsp;", "\u202f")]
AS_WRITTEN += ["4111111111111111\u200b22", VALUES["PHONE"], VALUES["IBAN"], VALUES["CARD"]]
#: Hidden in the plain reading only; the last one is a harmless row of numbers.
IN_PLAIN = [value.replace(" ", gap) for value in VALUES.values() for gap in ("\u2009", "&nbsp;")]
IN_PLAIN += ["4\u202f111\u202f111\u202f111\u202f111\u202f111"]


@pytest.mark.parametrize("second", IN_PLAIN)
@pytest.mark.parametrize("first", AS_WRITTEN)
def test_values_of_both_readings_are_hidden(first: str, second: str) -> None:
    alone = strip_pii(first).kinds
    for text in (f"See {first}, or {second}.", f"See {second}, or {first}."):
        for out in (strip_pii(text), strip_pii(TYPED.clean(text))):
            assert not any(part in out.text for part in ("1111", "5678", "3704", "111\u202f")), out
            assert set(alone) <= set(out.kinds) and out.text.count("[REDACTED:") >= 2


@pytest.mark.parametrize(
    "written",
    ["DE89-3704-0044-0532-0130-00", "GB82-WEST-1234-5698-7654-32", "de89-3704-0044-0532-0130-00"],
)
def test_an_iban_with_dashes_is_masked(written: str) -> None:
    assert mask(f"IBAN: {written}, or ({written})") == "IBAN: [REDACTED:IBAN], or ([REDACTED:IBAN])"
    assert mask(f"IBAN-{written}") == "IBAN-[REDACTED:IBAN]"


@pytest.mark.parametrize(
    "text",
    [
        "DE88-3704-0044-0532-0130-00",  # wrong check digits
        "DE89-3704-0044-0532-0130",  # too short
        "DE89-3704-0044-0532-0130-00-A7",  # a longer id
        "KEY-DE89-3704-0044-0532-0130-00",
        "DE89-370-400-44-0532-0130-00",  # nobody writes it so
        "DE89-3704 0044-0532 0130-00",
        "XX89-3704-0044-0532-0130-00",  # no country
        "550e8400-e29b-41d4-a716-446655440000",
    ],
)
def test_other_ids_with_dashes_stay(text: str) -> None:
    assert "[REDACTED:IBAN]" not in mask(text)


def test_random_licence_keys_stay() -> None:
    rng = random.Random(154)  # noqa: S311 - made-up keys

    def key(groups: int, size: int) -> str:
        return "-".join(
            "".join(rng.choices(ascii_uppercase + digits, k=size)) for _ in range(groups)
        )

    keys = [key(*shape) for shape in ((5, 4), (4, 5), (5, 5), (6, 4)) for _ in range(2500)]
    assert sum(mask(k) != k for k in keys) <= 1


@pytest.mark.parametrize(
    "piece",
    ["4111&nbsp;", "&amp;", "&nbsp", "1\u2009", "A&#", "1\u200b", "DE89-", "1&amp;amp;amp;"],
)
def test_the_time_grows_with_the_length_only(piece: str) -> None:
    def seconds(size: int) -> float:
        text = (piece * size)[:size]
        rounds = []
        for _ in range(3):
            start = time.perf_counter()
            mask(text)
            rounds.append(time.perf_counter() - start)
        return min(rounds)

    assert seconds(80_000) < 12 * max(seconds(20_000), 0.005)
