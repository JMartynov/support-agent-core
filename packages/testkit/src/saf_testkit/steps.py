"""One tool holds several steps: ``read_ticket:times`` is the part ``times`` of ``read_ticket``,
``write_note:handover`` a note of that kind.

Tests, scripted sessions and checks name the step, so they say what they mean and do not depend on
how the steps are grouped into tools. Recorded sessions from before the grouping (December 2026)
use one tool per step; ``OLD_NAMES`` reads them.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

READ, NOTE, FIND, FILE = "read_ticket", "write_note", "find_tickets", "open_ticket_file"
KNOWLEDGE, REPLY = "search_knowledge", "prepare_customer_reply"
#: Only where the local settings name an internal source; no scene of every helpdesk needs it.
SOURCE = "ask_internal_source"
MESSAGES, TIMES, CUSTOMER = f"{READ}:messages", f"{READ}:times", f"{READ}:customer"
HISTORY, STAGE, GUIDE = f"{READ}:history", f"{READ}:stage", f"{READ}:guide"
FILES, REPLIES, VALUES = f"{READ}:files", f"{READ}:replies", f"{READ}:values"
CHANGES = f"{READ}:changes"
#: The customer's other tickets.
OTHER_TICKETS = f"{READ}:other_tickets"
FREE_NOTE, DRAFT = f"{NOTE}:note", f"{NOTE}:draft"
HANDOVER, SECOND_LEVEL = f"{NOTE}:handover", f"{NOTE}:second_level"
#: A correction becomes a draft article; off by default.
ARTICLE = f"{NOTE}:article"
FOUND, COUNTS, NEXT = f"{FIND}:found", f"{FIND}:counts", f"{FIND}:next"
FILE_INFO, FILE_TEXT = f"{FILE}:file", f"{FILE}:content"
#: One picture that a person has released.
FILE_PICTURE = f"{FILE}:picture"

OLD_NAMES: Mapping[str, str] = {
    "get_ticket_investigation_bundle": MESSAGES,
    "get_ticket_full_history": HISTORY,
    "search_verified_knowledge": KNOWLEDGE,
    "get_customer_episodic_context": CUSTOMER,
    "calculate_sla_and_rules": TIMES,
    "open_ticket_chat": STAGE,
    "get_customer_reply_status": REPLIES,
    "list_ticket_attachments": FILES,
    "download_ticket_attachment": FILE_INFO,
    "read_ticket_attachment": FILE_TEXT,
    "count_tickets": COUNTS,
    "propose_and_record_internal_note": DRAFT,
    "submit_metadata_or_handoff": SECOND_LEVEL,
    "queue_for_human_approval": HANDOVER,
    "save_engineer_note": FREE_NOTE,
}
#: The tools that every server had before the grouping.
OLD_BASE_TOOLS = frozenset(
    {
        "get_ticket_investigation_bundle",
        "get_ticket_full_history",
        "search_verified_knowledge",
        "get_customer_episodic_context",
        "calculate_sla_and_rules",
        "propose_and_record_internal_note",
        "submit_metadata_or_handoff",
        "queue_for_human_approval",
    }
)
#: Read without ``parts``; ``stage`` too where the staff chat is on.
USUAL_PARTS = ("messages", "times", "customer")


def request(step: str, arguments: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The tool call for one step. Fields of a note may stand next to ``ticket_id``."""
    tool, _, detail = step.partition(":")
    args = dict(arguments)
    if tool == READ and detail:
        return tool, {**args, "parts": [detail]}
    if step == COUNTS:
        return tool, {**args, "count_by": "status"}
    if step == NEXT:
        return tool, {**args, "sort": "next"}
    if tool == NOTE and detail:
        outside = {"ticket_id", "correlation_id", "expected_version", "content"}
        more = {key: value for key, value in args.items() if key not in outside}
        rest = {key: value for key, value in args.items() if key in outside}
        content = {**as_object(rest.get("content")), **more} if more else rest.get("content", {})
        return tool, {**rest, "kind": detail, "content": content}
    return tool, args


def answer(step: str, result: Mapping[str, Any]) -> dict[str, Any]:
    """The step's own part of the tool's answer."""
    tool, _, detail = step.partition(":")
    if tool == NOTE or not detail:
        return dict(result)
    part = result.get(detail)
    missing = as_object(result.get("not_available"))
    if part is None and detail in missing:
        return {"error": str(missing[detail])}
    return {detail: part} if isinstance(part, str) else dict(part or {})


def whole(step: str, part: Mapping[str, Any]) -> dict[str, Any]:
    """The tool's answer that holds this part: for sessions that a test makes up."""
    tool, _, detail = step.partition(":")
    return dict(part) if tool == NOTE or not detail or "error" in part else {detail: dict(part)}


Step = tuple[str, dict[str, Any], dict[str, Any] | None]


def taken_apart(tool: str, given: Mapping[str, Any], result: Any) -> list[Step]:
    """The steps of one recorded call, each with its input and its own part of the answer. The
    content of a note is in ``content``, however it was sent. A part that failed is a step with its
    ``error``; a part that nobody asked for is no step."""
    whole = dict(result) if isinstance(result, Mapping) else None
    if tool in OLD_NAMES:
        step = OLD_NAMES[tool]
        return [(step, _old_input(step, given), whole)]
    names = _names(tool, given, whole)
    if tool == NOTE:
        given = {**given, "content": as_object(given.get("content"))}
    failed = whole is None or "error" in whole
    parts = [(name, dict(given), whole if failed else answer(name, whole or {})) for name in names]
    return [part for part in parts if part[2] or failed]


def _names(tool: str, given: Mapping[str, Any], result: Mapping[str, Any] | None) -> list[str]:
    if tool == READ:
        return [f"{READ}:{part}" for part in _parts(given, result)]
    if tool == NOTE:
        return [f"{NOTE}:{given.get('kind')}"]
    if tool == FIND:
        if given.get("count_by"):
            return [COUNTS]
        return [NEXT if given.get("sort") == "next" else FOUND]
    return _file_steps(result or {}) if tool == FILE else [tool]


def _file_steps(result: Mapping[str, Any]) -> list[str]:
    return [FILE_PICTURE] if "picture" in result else [FILE_INFO, FILE_TEXT]


def _parts(given: Mapping[str, Any], result: Mapping[str, Any] | None) -> list[str]:
    if result is not None and "error" not in result:
        names = dict.fromkeys([*result, *as_object(result.get("not_available"))])
        return [name for name in names if f"{READ}:{name}" in _READS and _has(result, name)]
    asked = given.get("parts")
    parts = list(USUAL_PARTS if asked is None else map(str, asked))
    parts += ["stage"] if given.get("since") else []
    parts += ["history"] if given.get("page") else []
    return list(dict.fromkeys(parts))


def _has(result: Mapping[str, Any], name: str) -> bool:
    return bool(result.get(name)) or name in as_object(result.get("not_available"))


#: Where the content of a note was before the grouping.
_OLD_CONTENT = {DRAFT: "proposal_json", SECOND_LEVEL: "patch_json", HANDOVER: "draft_bundle"}


def _old_input(step: str, given: Mapping[str, Any]) -> dict[str, Any]:
    args = dict(given)
    if step.partition(":")[0] != NOTE:
        return args
    content = as_object(args.pop(_OLD_CONTENT.get(step, ""), None))
    content |= {k: args.pop(k) for k in ("reason", "text", "engineer_facts") if k in args}
    return {**args, "content": content}


def as_object(value: Any) -> dict[str, Any]:
    """A model sometimes sends an object as text."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {}
    return dict(value) if isinstance(value, Mapping) else {}


_READS = frozenset(
    {
        MESSAGES,
        TIMES,
        CUSTOMER,
        HISTORY,
        STAGE,
        GUIDE,
        FILES,
        REPLIES,
        VALUES,
        CHANGES,
        OTHER_TICKETS,
    }
)
