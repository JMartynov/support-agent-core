"""Deterministic checks of a reply text before a customer may see it (H-07, ADR-013 section 7).

Pattern checks only: they cannot recognise a person's name or every wording of a promise. The
approver remains the control for content. Problems are short labels; matched text is never returned.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from saf_adapter_sdk import ReplyContext, reply_match_hash

from ..guardrails.grounding import extract_entities, verify
from ..guardrails.normalize import normalize
from ..guardrails.note_text import DRAFT_HEADING
from ..guardrails.pii_strip import strip_pii
from ..guardrails.rule_text import names_a_secret
from ..models import DraftReplyProposal
from .content_rules import broken_rules, unlisted_address_as_written
from .doubts import DOUBTFUL, NOT_CHECKED, TOO_MANY, Finding, located, too_many
from .german_unfit import claims_absolute_safety_in_german
from .language import unchecked_parts
from .placeholders import without_known_placeholders
from .text_shape import fold, shape_problems
from .unfit_wording import ABSOLUTE_SAFETY, LOG_ID, TOOL_NAME, claims_absolute_safety

#: An agent note may hold the draft the reply is made from, after ``DRAFT_HEADING``; that part is
#: not internal text.
_AFTER_DRAFT = "Handoff card for L2:"
_ISSUE_KEY = re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d{1,7}\b", re.I)
#: Every repeat is bounded: these run on hostile text (growth tests in test_h07_growth.py).
_SOURCE_PATH = re.compile(
    r"[\w-]{1,80}\.(?:java|kt|py|tsx?|cs|cpp|go|rs|rb|scala|gradle)(?::\d{1,7})?\b"
    r"|(?<!\w)(?:src|packages|node_modules)[/\\][\w./\\-]{1,200}"
    r"|\b[A-Za-z]:\\Users\\[\w.-]{1,80}|(?<![\w:/])/(?:home|Users)/[\w.-]{1,80}",
    re.I,
)
_INTERNAL_MARKER = re.compile(
    r"\[ref:|\bsaf-[0-9a-f]{16,}|\b(?:kb|tpl)_[a-z0-9_]+|\breply_[0-9a-f]{8,}", re.I
)
_URL = re.compile(
    r"(?:\b[a-z][a-z0-9+.-]{0,20}://|\bwww\.|\b(?:mailto|javascript|data):)[^\s)>\]\"']{1,2000}",
    re.I,
)
_MARKUP = re.compile(
    r"<\s{0,5}/?\s{0,5}[a-z!][^>]{0,500}>|\]\(|!\[|\*\*|&(?:#\w{1,10}|[a-z]{2,8});", re.I
)
_SHINGLE = 6  # consecutive words of an internal note that count as copied
_MIN_REF = 6  # shorter opaque ids would match ordinary numbers


@dataclass(frozen=True)
class Source:
    """A cited public article or enabled template."""

    source_id: str
    text: str


@dataclass(frozen=True)
class OwnWriting:
    """What this installation wrote on the ticket itself: its recorded notes, and the texts of its
    stored replies. Each reply was checked against every such note that the helpdesk listed at that
    time, so its words do not come from a later one: both restate the request (issue #183). A note
    that the helpdesk lists late is not seen; the person who approves remains the control."""

    note_refs: frozenset[str] = frozenset()
    replies: tuple[str, ...] = ()
    #: ``reply_match_hash`` of the replies it has sent: their text is no longer stored.
    sent: frozenset[str] = frozenset()


def same_text(text: str) -> str:
    """The same for a text in other letter case or with other line breaks."""
    return reply_match_hash(text.casefold())


def _is_sent_again(text: str, sent: frozenset[str]) -> bool:
    return not sent.isdisjoint({same_text(text), reply_match_hash(text)})


def _form_lines(context: ReplyContext) -> list[str]:
    return [f"{label}: {v}" for label, v in context.customer_fields if not names_a_secret(label)]


@dataclass(frozen=True)
class ReplyFacts:
    """What a reply may use, and what it must not contain."""

    #: Subject, the customer's form fields and every message the customer wrote or received.
    visible: str
    #: Internal notes of others (without the draft part of an agent's note).
    notes: str
    refs: tuple[str, ...]  # opaque ids
    own_notes: str = ""  # the notes that this installation wrote, in the same way
    replies: tuple[str, ...] = ()  # its stored replies, see ``OwnWriting``
    #: Hashes of what support has already written to the customer, see ``_is_sent_again``.
    sent: frozenset[str] = frozenset()

    @classmethod
    def of(cls, context: ReplyContext, own: OwnWriting | None = None) -> ReplyFacts:
        own = own or OwnWriting()
        messages = [e.body for e in context.entries if e.kind in ("client", "staff")]
        notes = [
            (e.entry_id in own.note_refs, _without_draft(e.body) if e.is_agent_action else e.body)
            for e in context.entries
            if e.kind == "internal_note"
        ]
        others = "\n".join(body for is_own, body in notes if not is_own)
        ours = "\n".join(body for is_own, body in notes if is_own)
        refs = (context.thread_ref, context.recipient_ref, context.after_message_ref)
        visible = "\n".join([context.subject, *_form_lines(context), *messages])
        seen = f"{visible}\n{normalize(visible)}"
        sent = {same_text(e.body) for e in context.entries if e.kind == "staff"}
        return cls(seen, others, refs, ours, own.replies, own.sent | sent)

    def internal_words(self, known: str) -> set[tuple[str, ...]]:
        """Runs of words that only our notes hold. What a stored reply of ours says is no copy of
        our own notes; in a note of a person it stays internal."""
        said = {run for reply in self.replies for run in _shingles(fold(reply))}
        return (_shingles(self.notes) | (_shingles(self.own_notes) - said)) - _shingles(known)


def _without_draft(note: str) -> str:
    before, heading, rest = note.partition(DRAFT_HEADING)
    if not heading:
        return note
    _, after, card = rest.partition(_AFTER_DRAFT)
    return before + after + card


def _found(pattern: re.Pattern[str], text: str) -> set[str]:
    return {m.group(0).rstrip(".,;:").lower() for m in pattern.finditer(text)}


def _shingles(text: str) -> set[tuple[str, ...]]:
    words = re.findall(r"\w+", text.lower())
    return {tuple(words[i : i + _SHINGLE]) for i in range(len(words) - _SHINGLE + 1)}


def _private(text: str) -> list[str]:
    return [f"contains_{kind.lower()}" for kind in strip_pii(text).kinds]


def _issue_keys(text: str, facts: ReplyFacts, known: str) -> bool:
    """Issue keys the customer does not know: upper-case ones, and any that a note mentions.
    Standard names (``UTF-8``) are not identifiers for the grounding verifier either."""
    noted = _found(_ISSUE_KEY, f"{facts.notes}\n{facts.own_notes}")
    keys = [k for k in _ISSUE_KEY.findall(text) if k.isupper() or k.lower() in noted]
    unknown = {k for k in keys if k.lower() not in _found(_ISSUE_KEY, known)}
    return any(extract_entities(k.upper()) for k in unknown)


def _internal(text: str, facts: ReplyFacts, cited: str) -> list[str]:
    known = f"{facts.visible}\n{cited}"
    noted = facts.internal_words(known)
    refs = [r for r in facts.refs if len(r) >= _MIN_REF]
    checks = (
        (_issue_keys(text, facts, known), "issue_key"),
        (bool(_found(_SOURCE_PATH, text) - _found(_SOURCE_PATH, known)), "source_path"),
        (bool(_shingles(text) & noted), "internal_note_text"),
        (bool(_INTERNAL_MARKER.search(text)) or any(r in text for r in refs), "internal_id"),
        (bool(_found(LOG_ID, text) - _found(LOG_ID, known)), "log_id"),
        (bool(TOOL_NAME.search(text)), "tool_name"),
    )
    return [label for hit, label in checks if hit]


def _unknown(cited: Iterable[str], known: set[str]) -> bool:
    return bool(set(cited) - known)


@dataclass(frozen=True)
class TextFindings:
    """What the checks say about a text. With ``problems`` it is refused."""

    problems: tuple[str, ...]
    #: Passages a person must confirm (issue #73).
    doubts: tuple[Finding, ...] = ()
    #: Id -> ``article_hash`` of the cited articles, as they were checked (G-05).
    cited: Mapping[str, str] = field(default_factory=dict)
    #: Every doubt is a skipped validation of documents that a cited public article supports.
    only_supported_skips: bool = False

    @classmethod
    def of(cls, text: str, labels: Sequence[str], doubts: tuple[Finding, ...]) -> TextFindings:
        """Only the labels of ``DOUBTFUL`` do not refuse, and not too many questions about them."""
        many = [TOO_MANY] if too_many(text, doubts) else []
        certain = [label for label in labels if label not in DOUBTFUL]
        return cls(tuple([*labels, *many]) if certain or many else (), doubts)


@dataclass(frozen=True)
class Listed:
    """What the tenant has listed as harmless, and the languages it has switched on."""

    domains: tuple[str, ...] = ()
    names: tuple[str, ...] = ()
    #: The languages that a reply may have (``customer_replies.languages``).
    languages: tuple[str, ...] = ("en",)


def _not_checked(text: str, languages: tuple[str, ...]) -> list[Finding]:
    return [Finding(NOT_CHECKED, start, end) for start, end in unchecked_parts(text, languages)]


def text_findings(
    draft: DraftReplyProposal,
    facts: ReplyFacts,
    sources: Sequence[Source],
    listed: Listed,
) -> TextFindings:
    """The findings in the text; an empty result means no check objected."""
    shape = shape_problems(draft.text)
    if "text_too_long" in shape:
        return TextFindings(tuple(shape))
    text = fold(draft.text)
    cited = "\n\n".join(s.text for s in sources)
    plain_cited = fold(cited)
    known_ids = {s.source_id for s in sources}
    known = f"{facts.visible}\n{cited}"
    evidence = "\n".join([known, *known_ids])
    checks = (
        (bool(_MARKUP.search(without_known_placeholders(text, fold(known)))), "markup"),
        (bool(_found(_URL, text) - _found(_URL, plain_cited)), "unlisted_url"),
        (unlisted_address_as_written(draft.text, cited, listed.domains), "unlisted_address"),
        (_unknown(draft.cited_kb_ids, known_ids), "unknown_knowledge_id"),
        (_unknown(draft.cited_template_ids, known_ids), "unknown_template_id"),
        (not verify(draft, evidence).passed, "ungrounded_entities"),
        (_is_sent_again(draft.text, facts.sent), "same_as_sent_reply"),
    )
    named = [name for hit, name in checks if hit]
    internal = _internal(text, facts, cited)
    names = [fold(name) for name in listed.names]
    broken = broken_rules(text, plain_cited, names)
    unchecked = _not_checked(draft.text, listed.languages)
    marked = [*located(draft.text, plain_cited, names), *unchecked]
    doubts = tuple(sorted(marked, key=lambda f: (f.start, f.end, f.label)))
    plain = " ".join(text.split())
    is_calming = claims_absolute_safety(plain) or claims_absolute_safety_in_german(plain)
    calming = [ABSOLUTE_SAFETY] if doubts and is_calming else []
    broken += [NOT_CHECKED] if unchecked else []
    labels = [*shape, *_private(text), *internal, *broken, *calming, *named]
    return TextFindings.of(draft.text, labels, doubts)
