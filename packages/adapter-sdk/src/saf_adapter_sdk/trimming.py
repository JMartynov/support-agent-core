"""Hard output token cap for ticket bundles (T-04 FR-04-03, TC-04-03).

The estimate is deliberately conservative and dependency-free:
``max(len(text) / 3.5, len(text.encode("utf-8")) / 4.0)``, the same formula the dev assets use.
"""

from __future__ import annotations

import json
import math
from bisect import bisect_left

from .models import CanonicalTicketBundle, CanonicalTimelineEntry

MAX_OUTPUT_TOKENS = 2000
#: A subject in a bundle over the cap is cut to this, so it cannot push out the message.
MAX_SUBJECT_CHARS = 500
#: So many related tickets stay in a bundle over the cap, the one it was merged into first.
TRIMMED_RELATED = 10
TRUNCATION_MARKER = "[TRUNCATED: {n} bytes omitted]"


def estimate_tokens(text: str) -> int:
    return math.ceil(max(len(text) / 3.5, len(text.encode("utf-8")) / 4.0))


def bundle_tokens(bundle: CanonicalTicketBundle) -> int:
    return estimate_tokens(json.dumps(bundle.model_dump(mode="json"), ensure_ascii=False))


def _truncate(text: str, keep_chars: int) -> str:
    keep_chars = max(keep_chars, 0)
    if keep_chars >= len(text):
        return text
    kept = text[:keep_chars]
    omitted = len(text.encode("utf-8")) - len(kept.encode("utf-8"))
    return kept + " " + TRUNCATION_MARKER.format(n=omitted)


def trim_bundle(
    bundle: CanonicalTicketBundle, max_tokens: int = MAX_OUTPUT_TOKENS
) -> CanonicalTicketBundle:
    """Return a bundle that fits ``max_tokens``.

    One entry is protected: the newest customer/staff message (the newest entry when there is
    none, e.g. only notes; internal notes, also a human's, are not messages). Older entries are
    dropped first (oldest first), then entries newer than the protected one (notes); all of
    them are counted in ``older_entries_omitted``.
    If the protected entry alone is still too large, its body is cut and marked with
    ``[TRUNCATED: <N> bytes omitted]``. So a long customer reply that arrived while the agent
    was writing its note is never replaced by that note (T-12 review R5-1).

    A subject over ``MAX_SUBJECT_CHARS`` is cut first, and ``related`` to
    ``TRIMMED_RELATED``. No other metadata is trimmed: if it alone
    (custom fields, ...) is over the cap, the result is the protected entry with an empty body and
    may still exceed ``max_tokens``.

    The bundle as it was is kept in ``untrimmed`` for the deterministic rules (never dumped).
    """
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    if bundle_tokens(bundle) <= max_tokens:
        return bundle
    whole = bundle.untrimmed or bundle
    short = _fewer_related(bundle.model_copy(update={"untrimmed": whole}))
    if not bundle.entries:
        return bundle if len(short.related) == len(bundle.related) else short
    subject = _truncate(bundle.subject, MAX_SUBJECT_CHARS)
    return _trim_entries(short.model_copy(update={"subject": subject}), max_tokens)


def _fewer_related(bundle: CanonicalTicketBundle) -> CanonicalTicketBundle:
    ordered = sorted(bundle.related, key=lambda r: r.relation != "merged_into")
    kept = ordered[:TRIMMED_RELATED]
    omitted = bundle.related_omitted + len(ordered) - len(kept)
    return bundle.model_copy(update={"related": kept, "related_omitted": omitted})


def _trim_entries(bundle: CanonicalTicketBundle, max_tokens: int) -> CanonicalTicketBundle:
    """Starts with the protected entry alone and searches for the largest number that fits.
    Dropping one entry at a time measured a very long ticket thousands of times (#190)."""
    entries = list(bundle.entries)
    keep = _protected_index(entries)
    order = _drop_order(len(entries), keep)

    def kept(count: int) -> CanonicalTicketBundle:
        return _without(bundle, entries, set(order[: len(entries) - count]))

    def too_long(count: int) -> bool:
        return bundle_tokens(kept(count)) > max_tokens

    most = 1
    while most < len(entries) and not too_long(most):
        most *= 2
    most = min(most, len(entries))
    fitting = bisect_left(range(1, most + 1), True, key=too_long)
    return kept(fitting) if fitting else _cut_to_fit(kept(1), entries[keep], max_tokens)


def is_message(entry: CanonicalTimelineEntry) -> bool:
    """A customer or staff message: internal notes (the agent's or a human's) are not."""
    return entry.kind in ("client", "staff") and not entry.is_agent_action


def _protected_index(entries: list[CanonicalTimelineEntry]) -> int:
    """The newest customer/staff message, else the newest entry."""
    messages = [i for i, e in enumerate(entries) if is_message(e)]
    return messages[-1] if messages else len(entries) - 1


def _drop_order(count: int, keep: int) -> list[int]:
    """Entries older than ``keep`` (oldest first), then the newer ones (agent notes)."""
    return [*range(keep), *range(keep + 1, count)]


def _without(
    bundle: CanonicalTicketBundle, entries: list[CanonicalTimelineEntry], dropped: set[int]
) -> CanonicalTicketBundle:
    kept = [e for i, e in enumerate(entries) if i not in dropped]
    omitted = bundle.older_entries_omitted + len(dropped)
    return bundle.model_copy(update={"entries": kept, "older_entries_omitted": omitted})


def _cut_to_fit(
    candidate: CanonicalTicketBundle, newest: CanonicalTimelineEntry, max_tokens: int
) -> CanonicalTicketBundle:
    """Binary search for the longest body of the only remaining entry that fits."""
    low, high = 0, len(newest.body)
    best = _cut(candidate, newest, 0)
    while low <= high:
        mid = (low + high) // 2
        attempt = _cut(candidate, newest, mid)
        if bundle_tokens(attempt) <= max_tokens:
            best, low = attempt, mid + 1
        else:
            high = mid - 1
    return best


def _cut(
    bundle: CanonicalTicketBundle, entry: CanonicalTimelineEntry, keep_chars: int
) -> CanonicalTicketBundle:
    cut_entry = entry.model_copy(update={"body": _truncate(entry.body, keep_chars)})
    return bundle.model_copy(update={"entries": [cut_entry]})
