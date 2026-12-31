"""One tool for all internal sources of this computer (``mcp.sources``).

Without a configured source the tool does not exist, and nothing tells that it could. The answers
are for staff: they may support a note, but a customer reply that repeats them is refused.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from saf_adapter_sdk import MAX_OUTPUT_TOKENS
from saf_adapter_sdk.sources import (
    FileResearch,
    InternalSource,
    SourceAnswer,
    SourceError,
    load_source,
)
from saf_core.guardrails.pii_strip import mask
from saf_core.guardrails.prompt_boundary import detect_prompt_injection, wrap_untrusted
from saf_core.reliability import AuditTrailWriter

from . import attachments
from .auth import SourceSection
from .models import InternalAnswer
from .other_tickets import UNTRUSTED_TEXT_TAG
from .service import McpBackend, tool_error
from .tools_read import tokens

log = logging.getLogger(__name__)
UNTRUSTED_SOURCE_TAG = "untrusted_internal_source"
TIMEOUT_SEC = 120
#: Of one part as it is sent, without the other fields.
PART_CHARS = 5000
#: Of a line that is longer than a part; one character can take twelve.
PIECE = 400
FILE_CHARS = 2500
NOTE = (
    "Internal: for the engineer and for notes. Never put file names, code, commits or issue "
    "numbers into a customer reply; say in plain words what the customer can do."
)


@dataclass
class SourceDesk:
    sources: Mapping[str, InternalSource]
    #: The last answer of each question, so that the next part needs no new search.
    last: dict[tuple[str, ...], SourceAnswer] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def describe(self) -> str:
        lines = []
        for name, source in self.sources.items():
            files = " Can examine a ticket's file." if isinstance(source, FileResearch) else ""
            lines.append(f"{name}: {source.description}{files}")
        return "\n".join(lines)


def enable(backend: McpBackend, sections: Mapping[str, SourceSection]) -> None:
    """A source that is configured but cannot be loaded stops the start: silently missing knowledge
    would look like 'nothing found'."""
    if sections:
        loaded = {name: load_source(s.plugin, s.options) for name, s in sections.items()}
        backend.sources = SourceDesk(loaded)


@dataclass(frozen=True)
class Asked:
    source: str
    question: str
    ticket_id: str
    file_id: str | None = None
    part: int = 1


_BOUNDARY = len(json.dumps(wrap_untrusted("", UNTRUSTED_SOURCE_TAG)))


def _size(text: str) -> int:
    """As the client receives it: marked characters and other alphabets take more room."""
    return len(json.dumps(wrap_untrusted(text, UNTRUSTED_SOURCE_TAG))) - _BOUNDARY


def _pieces(line: str) -> list[str]:
    if _size(line) <= PART_CHARS:
        return [line]
    return [line[start : start + PIECE] for start in range(0, len(line), PIECE)]


def _parts(text: str) -> list[str]:
    """Whole lines, as long as a line fits."""
    parts = [""]
    size = 0
    for piece in (p for line in text.splitlines(keepends=True) for p in _pieces(line)):
        more = _size(piece)
        if parts[-1] and size + more > PART_CHARS:
            parts.append("")
            size = 0
        parts[-1] += piece
        size += more
    return parts


async def _of_file(backend: McpBackend, source: FileResearch, asked: Asked) -> SourceAnswer:
    path, name = await attachments.local_file(backend, asked.ticket_id, str(asked.file_id))
    answer = await asyncio.to_thread(source.research_file, Path(path), name, asked.question)
    return attachments.protected(backend, asked.ticket_id, answer)


async def _answer(backend: McpBackend, source: InternalSource, asked: Asked) -> SourceAnswer:
    if asked.file_id is None:
        work = asyncio.to_thread(source.ask, asked.question)
    elif isinstance(source, FileResearch):
        work = _of_file(backend, source, asked)
    else:
        raise tool_error("NOT_SUPPORTED", "this source cannot examine files")
    try:
        return await asyncio.wait_for(work, TIMEOUT_SEC)
    except TimeoutError:
        raise tool_error("SOURCE_TIMEOUT", "ask a narrower question") from None
    except SourceError as exc:
        raise tool_error("SOURCE_FAILED", str(exc)) from None


def _require_ai(backend: McpBackend) -> None:
    if not backend.ai_enabled():
        raise tool_error("AI_SWITCHED_OFF", "the AI kill switch is on")


async def ask(backend: McpBackend, asked: Asked) -> InternalAnswer:
    desk = backend.sources
    if desk is None or asked.source not in desk.sources:
        raise tool_error("NOT_FOUND", "there is no source with this name")
    _require_ai(backend)
    # Access rules, also for a question without a file. Before the record: a ticket that was refused
    # is no work of this engineer (``gone.own_work``), and the refusal has a record of its own.
    await backend.open_ticket(asked.ticket_id)
    status = "failed"
    try:
        answer = await _found(backend, desk, asked)
        status = "answered"
    finally:
        _record(backend, asked, status)
    return _shown(backend, asked, answer)


async def _found(backend: McpBackend, desk: SourceDesk, asked: Asked) -> SourceAnswer:
    key = (asked.source, asked.question, asked.ticket_id, asked.file_id or "")
    async with desk.lock:
        if asked.part == 1 or key not in desk.last:
            desk.last = {key: await _answer(backend, desk.sources[asked.source], asked)}
        elif asked.file_id is not None:  # it may be deleted, or the ticket closed, since part 1
            await attachments.local_file(backend, asked.ticket_id, asked.file_id)
        answer = desk.last[key]
    _require_ai(backend)  # waiting may have taken long
    return answer


def _record(backend: McpBackend, asked: Asked, status: str) -> None:
    """Who asked which source about which ticket; neither the question nor the answer."""
    fields = {
        "tool": "ask_internal_source",
        "ticket_id": asked.ticket_id,
        "attachment_id": asked.file_id,
        "internal_source": asked.source,
        "status": status,
        "staff_ref": backend.auth.staff_ref,
    }
    given = {name: value for name, value in fields.items() if value is not None}
    AuditTrailWriter(backend.db).append(backend.auth.tenant_id, "internal_source_asked", given)


def _fitting(asked: Asked, parts: int, of_file: str, text: str) -> InternalAnswer:
    """The text of the source stays whole; the part of the file gives way."""
    while True:
        result = InternalAnswer(
            ticket_id=asked.ticket_id,
            source=asked.source,
            extract=wrap_untrusted(of_file, UNTRUSTED_TEXT_TAG) if of_file else None,
            internal=wrap_untrusted(text, UNTRUSTED_SOURCE_TAG),
            part=asked.part,
            parts=parts,
            prompt_injection_suspected=detect_prompt_injection(f"{of_file}\n{text}"),
            note=NOTE,
        )
        if tokens(result) <= MAX_OUTPUT_TOKENS or not of_file:
            return result
        of_file = of_file[: len(of_file) * 3 // 4] if len(of_file) > 200 else ""


def _shown(backend: McpBackend, asked: Asked, answer: SourceAnswer) -> InternalAnswer:
    parts = _parts(answer.internal)
    if asked.part > len(parts):
        raise tool_error("NOT_FOUND", f"the answer has {len(parts)} parts")
    text = parts[asked.part - 1]
    of_file = answer.from_file[:FILE_CHARS] if asked.part == 1 else ""
    result = _fitting(asked, len(parts), of_file, text)
    # All of it, not only what fitted: the internal part can repeat the customer's own text.
    backend.other_tickets.remember({"extract": answer.from_file}, asked.ticket_id)
    backend.other_tickets.remember_internal(text)
    if not result.prompt_injection_suspected:
        if result.extract:  # the customer's file: it proves no link and no article
            backend.evidence.add(asked.ticket_id, mask(result.extract))
        backend.evidence.add_internal(asked.ticket_id, mask(text))
    return result
