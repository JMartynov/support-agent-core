"""Grounding Verifier: hard entities in a proposal must exist in the session evidence.

Hard entities are identifiers (``KB-*``, ``INV-*``, ``ERR-*``, other error codes, knowledge ids),
money amounts and URLs. ``session_evidence`` is the ticket text plus every tool response of the run.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ..models import DraftReplyProposal, GroundingVerdict, HandoffCard
from . import amounts
from .amounts import AMOUNT
from .folding import fold

#: 10 or more parts joined by "-", at least one with a letter (see ``error_code``).
LONG_CODE = (
    r"(?<![A-Z0-9])(?<![A-Z0-9]-)(?=[0-9]*+(?:-[0-9]++)*+-?[A-Z])"
    r"[A-Z0-9]++(?:-[A-Z0-9]++){9,}+[\w-]*+"
)
_KINDS_AND_PATTERNS = (
    ("reference_id", re.compile(r"\b(?:KB|INV|ERR)-[A-Z0-9][A-Z0-9-]*\b", re.I)),
    # Linear on hostile text such as "A1-A1-A1-...": a code of up to 10 parts is read
    # from a limited number of starts. A longer one has one start and is taken whole, with all that
    # is attached to it: a wrong ending must not pass as grounded.
    (
        "error_code",
        re.compile(
            rf"{LONG_CODE}|\b[A-Z][A-Z0-9]++(?:-[A-Z0-9]++){{0,8}}-\d+\b",
        ),
    ),
    ("knowledge_id", re.compile(r"\bkb_[a-z0-9_]+\b")),
    ("template_id", re.compile(r"\btpl_[a-z0-9_]+\b")),
    (
        "amount",
        AMOUNT,
    ),
    ("url", re.compile(r"\bhttps?://[^\s)>\]]+", re.I)),
)
_ENTITY_PATTERNS = tuple(pattern for _, pattern in _KINDS_AND_PATTERNS)
#: Standard names shaped like error codes (encodings, hashes, ISO norms, protocol versions):
#: never hard entities, so a correct answer that names them is not sent to a human.
_STANDARD_NAMES = re.compile(
    r"(?:UTF-(?:7|8|16|32)|UCS-[24]|SHA-(?:1|2|3|224|256|384|512)|MD-5|"
    r"ISO-(?:8601|8859|27001|27002|9001)|IEC-27001|RFC-(?:3339|5322|7519)|TLS-1|SSL-[23]|X-509|"
    r"AES-(?:128|192|256)|RSA-(?:1024|2048|3072|4096)|PBKDF-2|CP-125[0-8]|WINDOWS-125[0-8]|"
    r"IPV-[46])",
    re.I,
)


def entity_kind(entity: str) -> str:
    """The kind of a hard entity (for notes: kinds and counts, never the raw value)."""
    for kind, pattern in _KINDS_AND_PATTERNS:
        if pattern.fullmatch(entity):
            return kind
    return "identifier"


def describe_ungrounded(entities: Iterable[str]) -> str:
    """``"2 (error_code, reference_id)"``: count and kinds only. Ungrounded values come from the
    model and may be attacker-chosen (URLs, ids), so they never go into a note verbatim."""
    values = list(entities)
    kinds = sorted({entity_kind(e) for e in values})
    return f"{len(values)} ({', '.join(kinds)})"


_TOKEN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]*[A-Za-z0-9_]|[A-Za-z0-9_]")


def extract_entities(text: str) -> list[str]:
    """Hard entities in order of appearance, without duplicates."""
    found: dict[str, None] = {}  # ordered and without duplicates
    for pattern in _ENTITY_PATTERNS:
        for match in pattern.finditer(text):
            value = match.group(0).rstrip(".,;:")
            if not _STANDARD_NAMES.fullmatch(value):
                found[value] = None
    return list(found)


def _norm(value: str) -> str:
    return re.sub(r"\s+", "", value).lower()


def ungrounded(entities: Iterable[str], evidence: str) -> list[str]:
    """Entities absent from the evidence, compared as whole entities (``KB-1`` ≠ ``KB-12``).

    The evidence is tokenised with the same patterns; plain-word ids (cited knowledge or template
    ids without a prefix pattern) must appear as a whole token. Amounts are compared by currency and
    value (``amounts``).
    """
    sums = set(amounts.keys_in(evidence))
    known = {_norm(e) for e in extract_entities(evidence)}
    tokens = {_norm(t) for t in _TOKEN.findall(evidence)}

    def is_known(entity: str) -> bool:
        amount = amounts.key(entity)
        if amount is not None:
            return amount in sums
        return _norm(entity) in known or _norm(entity) in tokens

    return [e for e in entities if not is_known(e)]


#: Links and the ids of articles and templates send the reader somewhere. "KB5005565" without a dash
#: is none: updates of Windows are named like that.
#: "_" of Markdown may stand in front, but "max_kb_per_file" names no article. Nothing has to stand
#: in front of "https://". What stands before "@" is no host: "https://ours)@theirs" leads to them.
_LINK = r"[^\s)>\]]+(?:[)>\]]+@\S*)?"
_SOURCED = re.compile(
    rf"(?:https?|ftp)://{_LINK}"
    rf"|(?<!\w)_{{0,3}}(www\.{_LINK}|(?:kb|tpl)_[a-z0-9_]+|KB-[A-Z0-9][A-Z0-9-]*)",
    re.I,
)
_DASHES = re.compile("[\u2010-\u2015\u2212]")
_AFTER = ".,;:!?'\"`*_}|\\\u201c\u201d\u2019/"
#: Where a link ends in quotes, Markdown, HTML, JSON or a list.
_END = re.compile("['\"`*}|<\\\\\u201c\u201d\u2019\u00bb\u2013\u2014]|&quot;|,(?=https?:)")


def _sourced(text: str) -> dict[str, str]:
    """How each link and id is compared, and how it was written."""
    found: dict[str, str] = {}
    for reading in (text, _DASHES.sub("-", fold(text))):
        for match in _SOURCED.finditer(reading):
            value = (match[1] or match[0]).rstrip(_AFTER)
            found.setdefault(re.sub(r"^https?://", "", value.lower()), value)
    return found


def _known(sources: str) -> set[str]:
    """Also cut where a quote ends. Only here: in a draft the whole link has to be known, or it
    could lead elsewhere behind the quote."""
    keys = _sourced(_END.sub(" ", sources)) | _sourced(sources)
    return set(keys)


def unsourced(text: str, cited: Iterable[str], sources: str) -> list[str]:
    """What a text for the customer may name only if our side did: a customer can make up a link or
    an article, so the ticket alone does not prove it. ``sources``: articles, templates and
    what our own people wrote."""
    known = _known(sources)
    named = [value for key, value in _sourced(text).items() if key not in known]
    return list(dict.fromkeys([*named, *ungrounded(cited, sources)]))


def proposal_text(proposal: DraftReplyProposal | HandoffCard) -> str:
    if isinstance(proposal, DraftReplyProposal):
        cited = " ".join([*proposal.cited_kb_ids, *proposal.cited_template_ids])
        return f"{proposal.text}\n{cited}"
    return proposal.render()


def verify(
    proposal: DraftReplyProposal | HandoffCard,
    evidence: str,
    *,
    retried: bool = False,
    sources: str | None = None,
) -> GroundingVerdict:
    """``sources``: also ask ``unsourced`` about a draft. A hand-over is for colleagues and may
    repeat what the customer named."""
    missing = ungrounded(extract_entities(proposal_text(proposal)), evidence)
    if isinstance(proposal, DraftReplyProposal):
        if sources is not None:  # the evidence knows a link only as it was typed
            known = _known(sources)
            missing = [
                e for e in missing if not _SOURCED.fullmatch(e) or _sourced(e).keys() - known
            ]
        cited = [*proposal.cited_kb_ids, *proposal.cited_template_ids]
        missing += [c for c in ungrounded(cited, evidence) if c not in missing]
        if sources is not None:
            missing += [e for e in unsourced(proposal.text, cited, sources) if e not in missing]
    return GroundingVerdict(passed=not missing, ungrounded_entities=missing, retried=retried)
