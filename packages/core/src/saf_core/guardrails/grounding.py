"""Grounding Verifier (FR-06-07): hard entities in a proposal must exist in the session evidence.

Hard entities are identifiers (``KB-*``, ``INV-*``, ``ERR-*``, other error codes, knowledge ids),
money amounts and URLs. ``session_evidence`` is the ticket text plus every tool response of the run.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ..models import DraftReplyProposal, GroundingVerdict, HandoffCard

#: 10 or more parts joined by "-", at least one with a letter (see ``error_code``).
LONG_CODE = (
    r"(?<![A-Z0-9])(?<![A-Z0-9]-)(?=[0-9]*+(?:-[0-9]++)*+-?[A-Z])"
    r"[A-Z0-9]++(?:-[A-Z0-9]++){9,}+[\w-]*+"
)
#: As written, in capitals only. Codes that are also words or names (TRY, RON) are left out.
_CODES = r"(?-i:CHF|JPY|PLN|SEK|NOK|DKK|CZK|HUF|AUD|CAD|NZD|INR|BRL|CNY|UAH|ILS|ZAR)"
_KINDS_AND_PATTERNS = (
    ("reference_id", re.compile(r"\b(?:KB|INV|ERR)-[A-Z0-9][A-Z0-9-]*\b", re.I)),
    # Linear on hostile text such as "A1-A1-A1-..." (issue #58): a code of up to 10 parts is read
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
        re.compile(
            r"(?:[$€£]\s?\d[\d,]*(?:\.\d+)?"
            rf"|\b(?:USD|EUR|GBP|{_CODES})\s?\d[\d,]*(?:\.\d+)?"
            r"|\b\d++(?:,++\d++){0,12},*+(?:\.\d+)?\s?"
            rf"(?:[€£¥]|(?:USD|EUR|GBP|{_CODES}|dollars?|bucks|euros?|pounds?)\b))",
            re.I,
        ),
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
    ids without a prefix pattern) must appear as a whole token.
    """
    known = {_norm(e) for e in extract_entities(evidence)}
    tokens = {_norm(t) for t in _TOKEN.findall(evidence)}
    return [e for e in entities if _norm(e) not in known and _norm(e) not in tokens]


def proposal_text(proposal: DraftReplyProposal | HandoffCard) -> str:
    if isinstance(proposal, DraftReplyProposal):
        cited = " ".join([*proposal.cited_kb_ids, *proposal.cited_template_ids])
        return f"{proposal.text}\n{cited}"
    return proposal.render()


def verify(
    proposal: DraftReplyProposal | HandoffCard, evidence: str, *, retried: bool = False
) -> GroundingVerdict:
    missing = ungrounded(extract_entities(proposal_text(proposal)), evidence)
    if isinstance(proposal, DraftReplyProposal):
        cited = [*proposal.cited_kb_ids, *proposal.cited_template_ids]
        missing += [c for c in ungrounded(cited, evidence) if c not in missing]
    return GroundingVerdict(passed=not missing, ungrounded_entities=missing, retried=retried)
