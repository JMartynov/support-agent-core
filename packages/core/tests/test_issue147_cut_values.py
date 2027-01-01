"""A text that was cut before it was masked shows no part of a masked value.

The cut goes through every position of every kind of value. What is shown must be the beginning of
the masked whole text, so nothing of a value can be left. All values are made up.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from core_testkit import Harness, rule_based, run_sync, ticket
from saf_adapter_sdk import CanonicalTicketBundle, CanonicalTimelineEntry, trim_bundle
from saf_adapter_sdk.search import MAX_EXCERPT, TicketListItem
from saf_adapter_sdk.trimming import MAX_SUBJECT_CHARS, _truncate, bundle_tokens
from saf_core.dedup.engine import RULE_SUBJECT, SUBJECT
from saf_core.guardrails import cut_text
from saf_core.guardrails.cut_text import (
    PLAIN,
    READ_CHARS,
    RULES,
    TYPED,
    UNSURE_CHARS,
    Reader,
    kinds_in,
    read_body,
    read_cut,
    read_excerpt,
    read_subject,
)
from saf_core.guardrails.pii_strip import mask

CARD = "4111 1111 1111 1111"
VALUES = {
    "card": CARD,
    "card with dashes": CARD.replace(" ", "-"),
    "card in one piece": CARD.replace(" ", ""),
    "iban": "DE89 3704 0044 0532 0130 00",
    "phone": "+49 30 1234 5678",
    "national phone": "202-555-0143",
    "address": "jane.doe@" + "example.test",
    "token": "gh" + "p_" + "a1B2" * 9,
    "web token": "eyJ" + "hbGciOiJ9" + ".eyJ" + "zdWIiOiIx" + "." + "c2lnbmF0dXJl" * 2,
    "database": "mongodb" + "://bob:" + "Ab12cd34" + "@h.example.test/x",
    "key": "-----BEGIN " + "PRIVATE KEY-----\n" + "MIIabcdef0123456789\n" * 3 + "-----END "
    "PRIVATE KEY-----",
}
READERS = {"typed": TYPED, "rules": RULES, "plain": PLAIN, "subject": SUBJECT, "both": RULE_SUBJECT}
FILL = "The import stops after some minutes. "
NOW = datetime(2026, 1, 5, 9, tzinfo=UTC)


def _bundle(subject: str, *bodies: str) -> CanonicalTicketBundle:
    entries = [
        CanonicalTimelineEntry(
            entry_id=f"e{i}", kind="client", channel="email", body=body, created_at=NOW
        )
        for i, body in enumerate(bodies)
    ]
    return CanonicalTicketBundle(
        ticket_id="t1",
        subject=subject,
        status_ref="open",
        version_token="v1",  # noqa: S106 - not a secret
        created_at=NOW,
        updated_at=NOW,
        entries=entries,
    )


def _head(shown: str) -> str:
    return shown.partition(" [TRUNCATED: ")[0]


@pytest.mark.parametrize("reader", READERS.values(), ids=READERS)
@pytest.mark.parametrize("value", VALUES.values(), ids=VALUES)
def test_every_cut_shows_the_beginning_of_the_masked_text(value: str, reader: Reader) -> None:
    whole = f"{FILL}See {value} please. {FILL}"
    masked = reader.masked(whole)
    assert value not in masked
    for cut in range(len(whole)):
        out = read_cut(_truncate(whole, cut), whole, reader)
        assert masked.startswith(_head(out)), (cut, out)
        assert mask(out) == out, cut  # a caller masks it once more
        assert not _head(out).endswith(("[", "[REDACTED:", "[REDACTED:CAR")), cut


@pytest.mark.parametrize("reader", READERS.values(), ids=READERS)
@pytest.mark.parametrize("value", VALUES.values(), ids=VALUES)
def test_every_cut_without_the_whole_text(value: str, reader: Reader) -> None:
    """Another connector, or an old one: the marker is there, the whole text is not."""
    whole = f"{FILL * 20}See {value} please. {FILL * 20}"
    masked, start = reader.masked(whole), whole.index(value)
    end = start + len(value) + 2
    for cut in (*range(start, end), *range(start + UNSURE_CHARS, end + UNSURE_CHARS)):
        out = read_cut(_truncate(whole, cut), None, reader)
        assert masked.startswith(_head(out)), (cut, out)
        assert len(_head(out)) > start - UNSURE_CHARS - 20
        assert "[TRUNCATED: at least " in out


@pytest.mark.parametrize("value", VALUES.values(), ids=VALUES)
def test_every_cut_of_an_excerpt(value: str) -> None:
    for before in range(MAX_EXCERPT - len(value) - 1, MAX_EXCERPT + 1):
        body = ("w " * MAX_EXCERPT)[: before - 1] + " " + value + " end"
        item = TicketListItem.of(_bundle("Import", body))
        out = read_excerpt(item.excerpt, len(item.excerpt) >= MAX_EXCERPT)
        assert set(out) <= {"w", " "}, before


@pytest.mark.parametrize("value", VALUES.values(), ids=VALUES)
def test_a_trimmed_ticket(value: str) -> None:
    """Through ``trim_bundle``: the subject at its limit, and the body wherever the cap falls."""
    for shift in range(0, len(value) + 1, max(1, len(value) // 8)):
        subject = "s " * (MAX_SUBJECT_CHARS // 2 - len(value)) + "w" * shift + " " * (shift > 0)
        whole = _bundle(subject + value + " end " * 40, FILL * 3 + value + " " + FILL * 300)
        for cap in (600 + shift // 4,):
            cut = trim_bundle(whole, cap)
            assert "[TRUNCATED: " in cut.subject and "[TRUNCATED: " in cut.entries[0].body
            body = _head(read_body(cut, cut.entries[0], TYPED))
            assert TYPED.masked(whole.entries[0].body).startswith(body)
            title = _head(read_subject(cut, SUBJECT))
            assert SUBJECT.masked(whole.subject).startswith(title)


def test_an_excerpt_comes_from_the_whole_ticket() -> None:
    whole = _bundle("s" * 700, "w " * 5000)
    item = TicketListItem.of(trim_bundle(whole, 800))
    assert item.subject == whole.subject and item.excerpt == whole.entries[0].body[:MAX_EXCERPT]


def test_a_value_known_only_by_its_later_context_leaves_enough_text() -> None:
    """The database password is known by the "@" behind it. The text before and after the changed
    place stays, up to the length that had room."""
    whole = "mongodb" + "://bob:" + "Ab12cd34" * 10 + "@h.example.test/x " + FILL * 40
    out = read_cut(_truncate(whole, 60), whole, TYPED)
    assert "Ab12" not in out and "[REDACTED:MONGODB_URI]" in out
    assert 40 < len(_head(out)) <= 60


#: The masked text has more characters in the same number of bytes.
_ACCENTS = "mongodb" + "://bob:" + "é" * 40 + "@h.example.test/x " + FILL * 20


def test_size_and_marker() -> None:
    for text in (
        "ä€😀 " * 300,
        FILL * 40,
        (CARD + " ") * 60,
        f"{CARD} " * 5 + "😀" * 200,
        _ACCENTS,
    ):
        for keep in range(0, 200, 7):
            cut = _truncate(text, keep)
            out = read_cut(cut, text, TYPED)
            kept, omitted = _head(out), int(out.partition("[TRUNCATED: ")[2].split()[0])
            assert len(kept) <= keep and len(kept.encode()) <= len(text[:keep].encode())
            assert len(kept.encode()) + omitted == len(TYPED.masked(text).encode())


def test_the_cap_holds_for_the_shown_text() -> None:
    whole = _bundle("Import", (VALUES["address"] + " ") * 900)
    cut = trim_bundle(whole, 2000)
    shown = cut.entries[0].model_copy(update={"body": read_body(cut, cut.entries[0], TYPED)})
    assert bundle_tokens(cut.model_copy(update={"entries": [shown]})) <= 2000


def test_a_text_that_was_not_cut_is_only_cleaned() -> None:
    for text in ("", FILL, f"See {CARD} &amp; more", "[TRUNCATED: a word]", "[1, 2] a[0]"):
        for whole in (None, text):
            for reader in READERS.values():
                assert read_cut(text, whole, reader) == reader.clean(text)


def test_the_end_of_the_part_that_is_read_is_a_cut_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """Masking a long value moves that end into the part that is shown."""
    monkeypatch.setattr(cut_text, "READ_CHARS", 1500)
    value = VALUES["card"]
    long_value = "mongodb" + "://bob:" + "x" * 700 + "@h.example.test/x "
    for lead in range(1500 - len(value) - len(long_value), 1501 - len(long_value)):
        whole = long_value + "w" * (lead - 1) + " " + value + " " + FILL * 50
        out = read_cut(_truncate(whole, 740), whole, TYPED)
        assert out.startswith("mongodb") and "w" * 200 in out and "4" not in _head(out)
        assert "[TRUNCATED: at least " in out


def test_only_known_kinds_of_a_cut_text_are_reported() -> None:
    end = " [TRUNCATED: 4 bytes omitted]"
    typed = "See [REDACTED:CARD] and [REDACTED:JANE_DOE]"
    assert kinds_in(typed + end) == ("CARD",)
    assert kinds_in(typed) == ()  # not cut: the masking itself reports the kinds


def test_a_whole_text_that_ends_in_a_marker_is_not_trusted() -> None:
    for number in ("40", "at least 40"):
        text = FILL * 30 + CARD[:9] + f" [TRUNCATED: {number} bytes omitted]"
        for whole in (None, text, text + " "):
            assert "4111" not in read_cut(text, whole, TYPED)


@pytest.mark.parametrize("known", [True, False], ids=["whole", "marker only"])
def test_the_model_and_the_note_get_no_part_of_a_cut_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, known: bool
) -> None:
    """The search in the knowledge base may use such a part, but it is not stored or logged."""
    caplog.set_level("DEBUG")
    value = VALUES["card"]
    body = FILL * 30 + value + " " + FILL * 30
    start = body.index(value)
    for cut in range(start + 1, start + len(value), 3):
        raw = ticket("t1", "Import", body)
        (tmp_path / f"{cut}").mkdir()
        harness = Harness(tmp_path / f"{cut}", [raw], rule_based())
        load = harness.adapter.get_ticket_bundle

        async def trimmed(ticket_id: str, _cut: int = cut, _load: Any = load) -> Any:
            whole = await _load(ticket_id)
            first = whole.entries[0].model_copy(update={"body": _truncate(body, _cut)})
            keep = whole if known else None
            return whole.model_copy(update={"entries": [first], "untrimmed": keep})

        monkeypatch.setattr(harness.adapter, "get_ticket_bundle", trimmed)
        assert harness.run("t1").decision is not None
        assert harness.llm is not None
        sent = str(harness.llm.requests)
        notes = str([e.body for e in run_sync(load("t1")).entries if e.kind != "client"])
        # The random ids of runs and notes can hold any digits.
        seen = re.sub(r"\b(?:run_|saf-)[0-9a-f]{24,}\b", "", sent + notes + caplog.text)
        assert "4111" not in seen, cut
        stored = b"".join(f.read_bytes() for f in (tmp_path / f"{cut}").iterdir())
        # Hashes and ids are random and can hold these four digits by chance.
        readable = re.sub(rb"[0-9a-f-]{32,}", b"", stored)
        assert b"SUCCEEDED" in stored and b"4111" not in readable, cut
        assert "[TRUNCATED: " in sent


def test_a_longer_cut_text_keeps_its_length_and_counts_the_rest() -> None:
    whole = FILL * 2000
    out = read_cut(_truncate(whole, 30_000), whole, TYPED)
    assert len(_head(out)) == 30_000
    omitted = int(out.partition("[TRUNCATED: at least ")[2].split()[0])
    assert len(whole) - 30_000 - UNSURE_CHARS - 10 <= omitted <= len(whole) - 30_000


def test_the_rules_read_the_end_of_a_cut_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is not shown, but a stop topic in it still counts."""
    harness = Harness(tmp_path, [ticket("t1", "Import", FILL)], rule_based())
    load = harness.adapter.get_ticket_bundle

    async def cut(ticket_id: str) -> Any:
        whole = await load(ticket_id)
        body = FILL * 5 + "I want a refund. [TRUNCATED: 90 bytes omitted]"
        first = whole.entries[0].model_copy(update={"body": body})
        return whole.model_copy(update={"entries": [first]})

    monkeypatch.setattr(harness.adapter, "get_ticket_bundle", cut)
    decision = harness.run("t1").decision
    assert decision is not None and "stop_topic:billing_refund" in decision.reasons


SPACED = [CARD.replace(" ", "  "), CARD.replace(" ", "\u00a0"), "4111 <b>1111</b> 1111 1111"]


@pytest.mark.parametrize("value", SPACED)
def test_a_subject_is_cleaned_before_it_is_masked(tmp_path: Path, value: str) -> None:
    for start in ("Card ", "", "From: ", "> "):
        for reader in (SUBJECT, RULE_SUBJECT):
            assert "1111" not in reader.masked(start + value), start
    harness = Harness(tmp_path, [ticket("t1", f"Card {value}", FILL)], rule_based())
    harness.run("t1")
    assert harness.llm is not None and harness.llm.requests
    assert "1111" not in str(harness.llm.requests)


def test_a_subject_that_looks_like_a_header_stays() -> None:
    assert SUBJECT.clean("Re: From: the  new office") == "From: the new office"


@pytest.mark.parametrize("reader", READERS.values(), ids=READERS)
@pytest.mark.parametrize("filler", ["&gt; quoted ", "re&#102;und now ", "a &amp;amp; b "])
def test_encoded_lines_do_not_protect_the_end(reader: Reader, filler: str) -> None:
    """The rules add decoded lines behind the text; the cut value is then not at the end."""
    lines = (f"{filler}{a}{b}\n" for a in "abcdefgh" for b in "abcdefgh")  # equal ones count once
    start = "".join(lines) + "See "
    for size in range(4, len(CARD)):
        cut = start + CARD[:size] + " [TRUNCATED: 90 bytes omitted]"
        assert "4111" not in read_cut(cut, None, reader), size
    whole = "mongodb" + "://bob:" + "x" * READ_CHARS + "@h.example.test/x " + start
    assert "4111" not in read_cut(cut, whole, reader)


def test_the_model_gets_no_part_of_a_value_in_a_cut_subject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subject = f"Import {CARD} stops"
    harness = Harness(tmp_path, [ticket("t1", subject, FILL)], rule_based())
    load = harness.adapter.get_ticket_bundle

    async def cut(ticket_id: str) -> Any:
        whole = await load(ticket_id)
        return whole.model_copy(update={"subject": _truncate(subject, 16), "untrimmed": whole})

    monkeypatch.setattr(harness.adapter, "get_ticket_bundle", cut)
    harness.run("t1")
    assert harness.llm is not None and "[TRUNCATED: " in str(harness.llm.requests)
    assert "4111" not in str(harness.llm.requests)
