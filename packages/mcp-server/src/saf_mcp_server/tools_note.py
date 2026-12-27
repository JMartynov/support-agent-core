"""``write_note``: one tool for the four kinds of internal notes.

Each kind keeps its own fields and its own checks (``engineer_notes``, ``tools_write``,
``tools_handover``). This module only finds the right one, and tells the model which fields a kind
has when the fields of another kind were sent.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import engineer_notes, tools_handover, tools_write
from .handover import HitlDraft
from .models import WriteOutcome
from .proposal_help import describe_proposal, error_details
from .service import McpBackend, tool_error
from .tools_handover import HitlReason
from .tools_write import NoteProposal, PatchRequest, WriteCall

Kind = Literal["note", "draft", "handover", "second_level"]
REASONS = get_args(HitlReason)
Fact = Annotated[str, Field(min_length=1, max_length=300)]


class EngineerNoteContent(BaseModel):
    """``content`` of the kind ``note``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    engineer_facts: list[Fact] = Field(default_factory=list, max_length=12)


#: The accepted fields of each kind, read from the models that check them.
FIELDS: Mapping[Kind, tuple[str, ...]] = {
    "note": tuple(EngineerNoteContent.model_fields),
    "draft": tuple(NoteProposal.model_fields),
    "handover": ("reason", *HitlDraft.model_fields),
    "second_level": tuple(PatchRequest.model_fields),
}


@dataclass(frozen=True)
class NoteRequest:
    ticket_id: str
    content: Mapping[str, Any]
    correlation_id: str | None
    expected_version: str | None

    def call(self, backend: McpBackend, action: str, suffix: str = "") -> WriteCall:
        if self.correlation_id is None:
            raise tool_error(
                "CORRELATION_ID_MISSING",
                "Call read_ticket without parts and use its correlation_id",
            )
        version = self.expected_version
        return WriteCall(backend, action, self.ticket_id, self.correlation_id, version, suffix)


async def _note(backend: McpBackend, request: NoteRequest) -> WriteOutcome:
    call = request.call(backend, engineer_notes.TOOL_NAME)
    try:
        content = EngineerNoteContent.model_validate(dict(request.content))
    except ValidationError as exc:
        raise _refused("note", error_details(exc)) from None
    return await engineer_notes.save_note(call, content.text, content.engineer_facts)


async def _draft(backend: McpBackend, request: NoteRequest) -> WriteOutcome:
    call = request.call(backend, "propose_and_record_internal_note")
    return await tools_write.propose_note(call, request.content)


async def _second_level(backend: McpBackend, request: NoteRequest) -> WriteOutcome:
    call = request.call(backend, "submit_metadata_or_handoff", ".plan")
    return await tools_write.submit_metadata(call, request.content)


async def _handover(backend: McpBackend, request: NoteRequest) -> WriteOutcome:
    """Needs no ``correlation_id``: a ticket must reach a person even when it changed or could not
    be read."""
    content = dict(request.content)
    reason = content.pop("reason", REASONS[0])
    if reason not in REASONS:
        raise _refused("handover", [f"reason: one of {', '.join(REASONS)} expected"])
    call = tools_handover.queue_call(backend, request.ticket_id, reason)
    return await tools_handover.queue_for_human(call, reason, content)


_WRITERS: Mapping[Kind, Callable[[McpBackend, NoteRequest], Awaitable[WriteOutcome]]] = {
    "note": _note,
    "draft": _draft,
    "handover": _handover,
    "second_level": _second_level,
}


def offered_kinds(backend: McpBackend) -> tuple[Kind, ...]:
    """``note`` belongs to the staff chat (H-10)."""
    return tuple(kind for kind in FIELDS if kind != "note" or backend.chat_stages is not None)


async def write(backend: McpBackend, kind: Kind, request: NoteRequest) -> WriteOutcome:
    _check_kind(kind, request.content)
    return await _WRITERS[kind](backend, request)


def _check_kind(kind: Kind, content: Mapping[str, Any]) -> None:
    """The fields of another kind: said before anything is recorded. A field that no kind has is
    left to the kind's own check, and so is every field of a hand-over: its refusal is recorded."""
    if kind == "handover":
        return
    wrong = [name for name in content if name not in FIELDS[kind] and _owners(name)]
    if wrong:
        raise _refused(kind, [f"{name}: belongs to kind {_owners(name)}" for name in wrong])


def _owners(name: str) -> str:
    return " or ".join(kind for kind, fields in FIELDS.items() if name in fields)


def _refused(kind: Kind, reasons: list[str]) -> Exception:
    accepted = ", ".join(FIELDS[kind])
    text = f"nothing was written. {'; '.join(reasons)}. Kind {kind} accepts: {accepted}."
    return tool_error("WRONG_CONTENT", text)


def describe_content(backend: McpBackend) -> str:
    """The description of ``content``, with the topics of this installation (issue #62)."""
    texts: dict[Kind, str] = {
        "note": (
            '{"text": at most 2000 characters, only facts the tools returned; "engineer_facts": '
            "list of what only the engineer told you, no links, no amounts of money}"
        ),
        "draft": describe_proposal(backend.settings.policy),
        "handover": (
            f'{{"reason": {" | ".join(REASONS)}; "summary": at most 500 characters, your '
            'findings, no word about the draft; "draft_reply": at most 2000 characters; '
            '"cited_kb_ids": list}'
        ),
        "second_level": (
            '{"handoff": as in draft; "status_ref", "priority_ref", "group_ref", '
            '"assigned_staff_ref": ids from the part values; "tags": list}'
        ),
    }
    if backend.changes is not None:
        texts["second_level"] += ' Person "me": the engineer.'
    return " ".join(f"{kind}: {texts[kind]}" for kind in offered_kinds(backend))
