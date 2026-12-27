"""Since when the customer has no public answer, as far as the messages prove it (issue #174).

The status history often does not say who has to act; the messages do. Written by code, never by a
model. In doubt the result is "unknown": a false "answered" would hide a customer who waits.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Literal, NamedTuple

from saf_adapter_sdk import CanonicalTicketBundle, CanonicalTimelineEntry

State = Literal["answered", "unanswered", "unknown"]


class Unanswered(NamedTuple):
    state: State
    #: The first customer message after our last answer; only with ``unanswered``.
    since: datetime | None = None


_UNKNOWN = Unanswered("unknown")


def unanswered(bundle: CanonicalTicketBundle, now: datetime) -> Unanswered:
    """Automatic messages neither ask nor answer; a note is no answer. A message of staff that may
    be automatic (``is_auto_reply`` is ``None``) never proves an answer; the customer may then wait
    longer than ``since`` says. An automatic one of the customer after our last answer: unknown."""
    whole = bundle.untrimmed or bundle
    messages = _messages(whole)
    if _hides_messages(bundle, whole) or not _tells(messages, now):
        return _UNKNOWN
    asked = [m for m in messages if m.kind == "client"]
    replies = [m for m in messages if m.kind == "staff"]
    if replies:
        return _after_a_reply(whole, asked, replies)
    if whole.older_entries_omitted:
        return _UNKNOWN  # an earlier message without an answer may be missing
    return Unanswered("unanswered", asked[0].created_at)


def _hides_messages(bundle: CanonicalTicketBundle, whole: CanonicalTicketBundle) -> bool:
    """What was not read, or was written elsewhere, may hold a question or an answer."""
    is_incomplete = bundle.is_source_incomplete or whole.is_source_incomplete
    return is_incomplete or _answered_elsewhere(whole)


def _tells(messages: Sequence[CanonicalTimelineEntry], now: datetime) -> bool:
    """False without a message, or when the clocks differ."""
    return bool(messages) and messages[-1].created_at <= now


def _after_a_reply(
    whole: CanonicalTicketBundle,
    asked: Sequence[CanonicalTimelineEntry],
    replies: Sequence[CanonicalTimelineEntry],
) -> Unanswered:
    later = [m for m in asked if m.created_at > replies[-1].created_at]
    if later:
        return Unanswered("unanswered", later[0].created_at)
    return _last_word_is_ours(whole, replies)


def _last_word_is_ours(
    whole: CanonicalTicketBundle, replies: Sequence[CanonicalTimelineEntry]
) -> Unanswered:
    """Answered only if a person certainly wrote after everything from the customer's side. A
    message that looks automatic counts here: a mailing list marks a customer's mail that way."""
    by_people = [r.created_at for r in replies if r.is_auto_reply is False]
    received = [e.created_at for e in whole.entries if e.kind == "client"]
    if by_people and all(at < by_people[-1] for at in received):
        return Unanswered("answered")
    return _UNKNOWN


def _messages(bundle: CanonicalTicketBundle) -> list[CanonicalTimelineEntry]:
    found = [e for e in bundle.entries if e.kind != "internal_note" and not e.is_auto_reply]
    return sorted(found, key=lambda e: e.created_at)


def _answered_elsewhere(bundle: CanonicalTicketBundle) -> bool:
    """Also when a ticket was left out and nobody knows whether this one was merged into it."""
    if any(r.relation == "merged_into" for r in bundle.related):
        return True
    return bundle.related_omitted > 0 and not bundle.is_merge_known
