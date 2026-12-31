"""The texts of a ticket for one run: who wrote which line, and what the model may see of it."""

from __future__ import annotations

from saf_adapter_sdk import CanonicalTicketBundle

from ..config import PolicyFile
from ..form_fields import form_lines
from ..guardrails.cut_text import Reader, read_body
from ..guardrails.decoding import rule_text, shown
from ..guardrails.folding import fold
from ..guardrails.pii_strip import Redaction, mask
from ..guardrails.speaker_marks import has_marks, without_marks
from ..policy.draft_promises import PROMISE, makes_a_promise
from ..policy.topics import detect_stop_topics
from ..ticket_rules import without_own_notes

Lines = list[tuple[str, str]]


def entry_lines(bundle: CanonicalTicketBundle, reader: Reader) -> Lines:
    people = {entry_id for entry_id, _ in without_own_notes(bundle)}
    entries = [e for e in bundle.entries if e.entry_id in people]
    return [(e.kind, read_body(bundle, e, reader)) for e in entries]


def all_lines(bundle: CanonicalTicketBundle) -> Lines:
    people = {entry_id for entry_id, _ in without_own_notes(bundle)}
    return [(e.kind, rule_text(e.body)) for e in bundle.entries if e.entry_id in people]


def our_text(*readings: Lines) -> str:
    """What our own people wrote, in every reading: a draft repeats it as the model saw it."""
    return mask("\n".join(text for lines in readings for kind, text in lines if kind != "client"))


def thread(subject: str, lines: Lines) -> str:
    """The marks of the program stand only here and in the form: see ``speaker_marks``."""
    return "\n".join([f"Subject: {subject}", *(f"[{k}] {t}" for k, t in lines)])


def shown_thread(subject: str, lines: Lines) -> Redaction:
    """What the model may see. ``shown`` may choose a decoded text, and a mark can be hidden in the
    encoding; then each message is decoded alone, so that its marks can be told from ours."""
    kinds = [kind for kind, _ in lines]
    texts = [without_marks(text) for text in (subject, *(t for _, t in lines))]
    if not any(has_marks(rule_text(text)) for text in texts):
        return shown(thread(texts[0], list(zip(kinds, texts[1:], strict=True))))
    parts = [shown(text) for text in texts]
    first, *rest = (without_marks(part.text) for part in parts)
    found = dict.fromkeys(kind for part in parts for kind in part.kinds)
    return Redaction(thread(first, list(zip(kinds, rest, strict=True))), tuple(found))


def shown_form(form: tuple[tuple[str, str], ...]) -> list[str]:
    return form_lines(tuple((without_marks(label), without_marks(value)) for label, value in form))


def draft_stop_topics(draft: str, customer: str, policy: PolicyFile) -> list[str]:
    """What a draft brings in, together with what the customer asked for. Each reading on its own,
    as for a reply (``ReplyGate``). A promise counts even if no topic is found."""
    if not draft:
        return []
    found: list[tuple[str, ...]] = [
        detect_stop_topics(customer, policy.topic_keywords, policy.stop_topics_high, reading)
        for reading in dict.fromkeys((draft, fold(draft)))
    ]
    if makes_a_promise(draft):
        found.append((PROMISE,))
    return list(dict.fromkeys(topic for topics in found for topic in topics))
