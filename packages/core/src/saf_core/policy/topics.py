"""Deterministic keyword signals over ticket text (configured per deployment, never hardcoded).

``topic_keywords`` maps a topic to regular expressions. They serve two purposes:
- detect stop topics independently of the model (a "hacked" proposal cannot hide a refund);
- give the kill-switch path (no LLM) a topic for the mandatory-field checklist.

The patterns run under a time limit (``guardrails.text_rules``). When a text could not be checked
against all of them, ``detect_stop_topics`` adds ``TEXT_RULE_LIMIT``: whether a stop topic is
present is then unknown, and the policy engine sends the ticket to a person.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from ..guardrails.text_rules import TEXT_RULE_LIMIT, scan
from .sensitive_requests import Said, requests_in, without_our_sentences


def _scores(text: str, topic_keywords: Mapping[str, Sequence[str]]) -> tuple[dict[str, int], bool]:
    """Pattern hits per topic (topics without a hit are left out), and whether all were checked."""
    rules = [(topic, pattern) for topic, pats in topic_keywords.items() for pattern in pats]
    result = scan(text, [pattern for _, pattern in rules])
    scores: dict[str, int] = {}
    for (topic, _), match in zip(rules, result.matches, strict=True):
        if match is not None:
            scores[topic] = scores.get(topic, 0) + 1
    return scores, result.complete


def topic_scores(text: str, topic_keywords: Mapping[str, Sequence[str]]) -> dict[str, int]:
    return _scores(text, topic_keywords)[0]


def guess_topic(text: str, topic_keywords: Mapping[str, Sequence[str]]) -> str | None:
    """The topic with most keyword hits (ties: alphabetical), or ``None``."""
    scores = topic_scores(text, topic_keywords)
    if not scores:
        return None
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def detect_stop_topics(
    text: str | Sequence[Said],
    topic_keywords: Mapping[str, Sequence[str]],
    stop_topics: Iterable[str],
    our_reply: str = "",
) -> tuple[str, ...]:
    """The configured stop topics found by the tenant's keywords or, for the default stop topics,
    by the neutral wording rules of the core (issue #57). ``our_reply`` is a text that support
    wants to send after ``text``. Everyday sentences of support are left out of its own parts only,
    so a plain text counts as the customer's."""
    earlier = [Said(text, "customer")] if isinstance(text, str) else text
    parts = [*earlier, Said(our_reply, "proposed")]
    scores, complete = _scores("\n".join(map(without_our_sentences, parts)), topic_keywords)
    found = scores.keys() | requests_in(parts)
    hits = sorted(t for t in stop_topics if t in found)
    return tuple(hits if complete else [*hits, TEXT_RULE_LIMIT])
