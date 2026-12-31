"""What the write tools accept, told to the model before and after a call.

The limits are read from the proposal models, so the text cannot drift from the check. A reason
names the field and the rule, never the value that was sent.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError
from pydantic_core import ErrorDetails
from saf_core.config import PolicyFile
from saf_core.models import DraftReplyProposal, HandoffCard

from .next_action import LABELS, TicketTriage

ITEM_LIMIT = 200  # HandoffCard checks the length of each item itself
_LISTED_REASONS = 20
UNKNOWN_FIELD = "(unknown field)"


def _limit(model: type[BaseModel], name: str) -> int:
    schema = model.model_json_schema()["properties"][name]
    return int(schema.get("maxLength") or schema["maxItems"])


def _text(model: type[BaseModel], name: str) -> str:
    return f'"{name}": text, at most {_limit(model, name)} characters'


def _list(model: type[BaseModel], name: str, items: str) -> str:
    return f'"{name}": list of {items}, at most {_limit(model, name)}'


def proposal_description(topics: str) -> str:
    """The description of ``proposal_json``; ``topics`` says which topic labels are accepted."""
    items = f"texts (at most {ITEM_LIMIT} characters each)"
    triage = [
        '"topic": required, a configured topic label',
        '"priority": "LOW", "MEDIUM" or "HIGH"',
        '"needs_handoff": true or false',
        _text(TicketTriage, "summary"),
        f'"next_action": the first that fits: {", ".join(LABELS)}',
        _text(TicketTriage, "reason") + " (*)",
        '"information": "complete", "missing" or "not_known" (*)',
        _list(TicketTriage, "missing", "short texts, with the missing_fields"),
        '"after_that": optional, another next_action. (*) required with next_action',
    ]
    draft = [
        _text(DraftReplyProposal, "text") + ", required",
        _list(DraftReplyProposal, "cited_kb_ids", "ids"),
        _list(DraftReplyProposal, "cited_template_ids", "ids"),
    ]
    handoff = [
        _text(HandoffCard, "symptom") + ", required",
        _list(HandoffCard, "ruled_out", items),
        _list(HandoffCard, "facts", items),
        _text(HandoffCard, "question_for_l2") + ", required",
    ]
    parts = {"triage": triage, "draft": draft, "handoff": handoff}
    shown = " ".join(f'"{name}": {{{"; ".join(fields)}}}.' for name, fields in parts.items())
    return f"An object with one or more of these parts; no other fields. {shown} {topics}"


def _counted(kind: str) -> Callable[[Mapping[str, Any]], str]:
    def say(context: Mapping[str, Any]) -> str:
        got = context.get("actual_length")
        suffix = f" (got {got})" if got is not None else ""
        return f"at most {context['max_length']} {kind}{suffix}"

    return say


_FIXED = {
    "missing": "required",
    "extra_forbidden": "not accepted, remove it",
    "list_type": "list of strings expected",
    "string_type": "text expected",
    "string_too_short": "must not be empty",
    "string_pattern_mismatch": "a single reference without spaces expected",
    "bool_type": "true or false expected",
    "bool_parsing": "true or false expected",
    "model_type": "object expected",
    "model_attributes_type": "object expected",
}


def _reason(error: ErrorDetails) -> str:
    context = dict(error.get("ctx") or {})
    kind = error["type"]
    if kind == "string_too_long":
        value = error.get("input")
        context["actual_length"] = len(value) if isinstance(value, str) else None
        return _counted("characters")(context)
    if kind == "too_long":
        return _counted("items")(context)
    if kind == "literal_error":  # the accepted values, from the model
        return f"one of {context['expected']} expected"
    if kind == "value_error":
        in_list = error["loc"][-1] in ("facts", "ruled_out")
        return f"at most {ITEM_LIMIT} characters per item" if in_list else "not accepted"
    return _FIXED.get(kind, "not valid")


def _field(error: ErrorDetails) -> str:
    """Where the error is. The name of an unknown field was chosen by the sender, so it is not
    repeated."""
    path = [str(part) for part in error["loc"]]
    if error["type"] == "extra_forbidden":
        path[-1] = UNKNOWN_FIELD
    return ".".join(path) or "body"


def error_details(exc: ValidationError) -> list[str]:
    """``"triage.summary: at most 500 characters (got 617)"`` for each field, all at once."""
    found = {f"{_field(error)}: {_reason(error)}" for error in exc.errors(include_url=False)}
    return sorted(found)[:_LISTED_REASONS]


def error_fields(exc: ValidationError) -> list[str]:
    return sorted({_field(error) for error in exc.errors(include_url=False)})


def schema_errors(exc: ValidationError) -> dict[str, Any]:
    """The invalid fields, and for each of them what is accepted."""
    return {"errors": error_fields(exc), "error_details": error_details(exc)}


def topics_line(ordinary: Sequence[str], stop_clause: str, limit: int) -> str:
    """The topic labels, listed before the first call."""
    if not ordinary:
        return f"No ordinary topic is configured: omit triage.{stop_clause}"
    more = f" (+{len(ordinary) - limit} more)" if len(ordinary) > limit else ""
    return (
        f"Topic labels: {', '.join(ordinary[:limit])}{more}.{stop_clause} Omit triage if none fits."
    )


#: At most this many ordinary topic labels are listed in a rejection's ``next_step``; stop
#: topics are always listed in full, so a model is never left guessing which labels go to a human.
TOPIC_LIST_LIMIT = 40
STOP_TOPICS_NOTE = "always go to a human; use one only if the ticket really is about it"
#: The handoff card's required fields, read from the model so the advice cannot drift from it.
HANDOFF_REQUIRED = tuple(n for n, f in HandoffCard.model_fields.items() if f.is_required())
SUMMARY_IN_HANDOFF = (
    f"put the summary in a handoff card ({' and '.join(HANDOFF_REQUIRED)} are required); "
    "use a draft only for a real customer reply"
)
NEEDS_PART = f" and {SUMMARY_IN_HANDOFF}"
EMPTY_PROPOSAL_STEP = (
    "A proposal needs at least one part: triage (with a configured topic), a draft or a handoff "
    f"card. If no topic fits, {SUMMARY_IN_HANDOFF}."
)


@dataclass(frozen=True)
class TopicChoice:
    """The configured topic labels (from the policy files, never from the proposal) and whether
    the proposal has a part besides triage."""

    topics: Sequence[str]
    stop_topics: Sequence[str]
    has_other_part: bool

    def omit(self) -> str:
        return "omit the triage section" + ("" if self.has_other_part else NEEDS_PART)

    def ordinary(self) -> list[str]:
        return sorted(set(self.topics) - set(self.stop_topics))

    def stop_clause(self) -> str:
        if not self.stop_topics:
            return ""
        return f" Stop topics ({STOP_TOPICS_NOTE}): {', '.join(sorted(self.stop_topics))}."

    def step(self) -> str:
        """What ``triage.topic`` accepts: ordinary labels first (bounded), stop topics marked
        separately; omitting triage leads when no ordinary topic is configured."""
        ordinary = self.ordinary()
        if not ordinary:
            return f"No ordinary triage topics are configured: {self.omit()}.{self.stop_clause()}"
        shown = ", ".join(ordinary[:TOPIC_LIST_LIMIT])
        more = len(ordinary) - TOPIC_LIST_LIMIT
        if more > 0:
            shown += f" (+{more} more)"
        return f"triage.topic must be one of: {shown}.{self.stop_clause()} Or {self.omit()}."


def proposal_rejection(exc: ValidationError, choice: TopicChoice, fix_step: str) -> dict[str, Any]:
    """``finish`` fields of an invalid proposal; a topic error says what is accepted."""
    errors = error_fields(exc)
    fields: dict[str, Any] = {"reasons": ["invalid_proposal_schema"], **schema_errors(exc)}
    if "triage.topic" in errors:
        others = [e for e in errors if e != "triage.topic"]
        generic = f" {fix_step}" if others else ""
        fields["next_step"] = choice.step() + generic
    return fields


def describe_proposal(policy: PolicyFile) -> str:
    """The description of ``proposal_json`` for this tenant's topics."""
    choice = topic_choice(policy, {})
    return proposal_description(
        topics_line(choice.ordinary(), choice.stop_clause(), TOPIC_LIST_LIMIT)
    )


def topic_choice(policy: PolicyFile, proposal_json: Mapping[str, Any]) -> TopicChoice:
    other = any(proposal_json.get(part) is not None for part in ("draft", "handoff"))
    return TopicChoice(tuple(policy.topics), tuple(policy.stop_topics_high), other)
