"""Customer attachments, with or without the staff support chat (H-13, issue #110).

Every call reads the ticket again: the access rules apply and only files that the ticket shows now
can be used. What a file contains never reaches a log or the audit trail.
"""

from __future__ import annotations

import asyncio
import contextlib
from bisect import bisect_left
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Annotated

from pydantic import Field
from saf_adapter_sdk import (
    MAX_OUTPUT_TOKENS,
    AdapterError,
    CanonicalAttachmentMeta,
    CanonicalTicketBundle,
    CapabilityNotSupportedError,
)
from saf_adapter_sdk.sources import SourceAnswer
from saf_core.attachments import (
    ERROR_WORDS,
    AttachmentRefused,
    AttachmentStore,
    Coverage,
    FileRef,
    Finding,
    KnownProblem,
    Query,
    Report,
    Stored,
    Tools,
    load_known_problems,
    read_report,
    refuse_name,
)
from saf_core.attachments.archives import members
from saf_core.attachments.hiding import Hiding, visible
from saf_core.attachments.kinds import REASONS
from saf_core.attachments.passwords import passwords_in
from saf_core.gateway.gateway import GatewayError
from saf_core.guardrails.pii_strip import mask
from saf_core.guardrails.prompt_boundary import detect_prompt_injection, wrap_untrusted
from saf_core.reliability import AuditTrailWriter

from .auth import AttachmentsSection, McpSection
from .models import (
    ArchiveMember,
    DownloadedFile,
    FileExtract,
    KnownProblemFound,
    TicketFile,
    TicketFileRead,
    TicketFiles,
)
from .other_tickets import UNTRUSTED_TEXT_TAG
from .service import UNTRUSTED_ATTACHMENT_TAG, McpBackend, TicketView, clean_text, tool_error
from .shown_passwords import ShownPasswords
from .tools_read import NAME_LIMIT, cut, tokens

__all__ = ["AttachmentDesk", "Query", "enable", "list_files", "open_file"]

#: An empty list must never sound like "the customer attached nothing".
NOT_VISIBLE = (
    "Files from the customer chat or a web form may not be visible here, depending on the set-up, "
    "and very old ones may be missing. "
    "Do not conclude that the customer attached nothing: check the ticket in the helpdesk."
)
FileId = Annotated[
    str,
    Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$", description="file_id from the part files."),
]
#: Repeated to the engineer before and after a download.
UNMASKED = "File contents go to Claude unmasked, including any passwords or keys in them."
PARTLY_HIDDEN = (
    "File contents go to Claude as they are; passwords and keys are hidden only where recognised."
)
HIDDEN_NOT_FOUND = "Text that is hidden is not reported as found."
RELEASED = "the engineer released this picture for a short time"
_CERTAINTY = {
    "proposed": "possible cause, not confirmed by the product team",
    "confirmed": "cause confirmed by the product team",
}
_CAP = MAX_OUTPUT_TOKENS - 16
_WORDS_SEARCHED = ", ".join(ERROR_WORDS)
_STOPPED = {"size_limit": "the size limit was reached", "time_limit": "the time limit was reached"}


@dataclass
class AttachmentDesk:
    store: AttachmentStore
    closed_statuses: tuple[str, ...] = ()
    known: tuple[KnownProblem, ...] = ()
    hide_passwords: bool = False
    shown_passwords: ShownPasswords = field(default_factory=ShownPasswords)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def enable(backend: McpBackend, section: AttachmentsSection) -> None:
    """Old files are deleted at every start, also when the feature was switched off meanwhile."""
    store = AttachmentStore(section.folder, section.keep_days)
    with contextlib.suppress(OSError):  # a folder that cannot be read stops no server
        store.sweep()
    if not section.enabled:
        return
    path = section.known_problems_file
    known = load_known_problems(path) if path is not None else ()
    backend.attachments = AttachmentDesk(
        store, section.closed_statuses, known, section.hide_passwords
    )


def delete_all(section: McpSection, base: Path) -> int:
    """Also when attachments are switched off: files may be left from before."""
    return AttachmentStore(section.attachment_settings.under(base).folder).delete_all()


# ------------------------------------------------------------------ the ticket and its files


@dataclass(frozen=True)
class OpenTicket:
    backend: McpBackend
    desk: AttachmentDesk
    view: TicketView

    @property
    def whole(self) -> CanonicalTicketBundle:
        return self.view.bundle.untrimmed or self.view.bundle

    def ref(self, file_id: str) -> FileRef:
        return FileRef(self.backend.auth.tenant_id, self.view.bundle.ticket_id, file_id)

    def file(self, file_id: str) -> CanonicalAttachmentMeta:
        """Only a file of this ticket, whatever id the model passes."""
        found = next((a for a in self.whole.attachments if a.attachment_id == file_id), None)
        if found is None:
            raise tool_error("NOT_FOUND", "this ticket shows no attachment with that file_id")
        return found

    def record(self, file_id: str, status: str, sha256: str | None = None) -> None:
        fields = {
            "tool": "download_ticket_attachment",
            "ticket_id": self.view.bundle.ticket_id,
            "attachment_id": file_id,
            "status": status,
            "content_hash": sha256,
            "staff_ref": self.backend.auth.staff_ref,
        }
        given = {name: value for name, value in fields.items() if value is not None}
        audit = AuditTrailWriter(self.backend.db)
        audit.append(self.backend.auth.tenant_id, "attachment_download", given)


def require_ai(backend: McpBackend) -> None:
    if not backend.ai_enabled():
        raise tool_error("AI_SWITCHED_OFF", "the AI kill switch is on")


async def _open(backend: McpBackend, view: TicketView) -> OpenTicket:
    desk = backend.attachments
    if desk is None:
        raise tool_error("ATTACHMENTS_OFF")
    require_ai(backend)
    await asyncio.to_thread(desk.store.sweep)
    if view.bundle.status_ref in desk.closed_statuses:
        desk.store.delete_ticket(backend.auth.tenant_id, view.bundle.ticket_id)
        raise tool_error("TICKET_CLOSED", "the files of a closed ticket are deleted")
    return OpenTicket(backend, desk, view)


def refused(reason: str, hint: str = "") -> Exception:
    return tool_error("ATTACHMENT_REFUSED", f"{reason}: {REASONS[reason]}{hint}")


# ------------------------------------------------------------------ list


def _name(filename: str) -> str:
    return wrap_untrusted(cut(clean_text(filename), NAME_LIMIT), UNTRUSTED_ATTACHMENT_TAG)


def _item(ticket: OpenTicket, meta: CanonicalAttachmentMeta) -> TicketFile:
    entries = (e for e in ticket.whole.entries if meta.attachment_id in e.attachment_ids)
    entry = next(entries, None)
    stored = ticket.desk.store.get(ticket.ref(meta.attachment_id))
    item = TicketFile(
        file_id=meta.attachment_id,
        filename=_name(meta.filename),
        size_bytes=meta.size_bytes or None,
        added_by=entry.kind if entry else "unknown",
        added_at=entry.created_at if entry else None,
        state="not_downloaded" if stored is None else "downloaded",
    )
    try:
        refuse_name(meta.filename)
    except AttachmentRefused as exc:
        reason = exc.reason
    else:
        return item
    pictures = ticket.backend.pictures
    if pictures is not None and pictures.release_of(ticket.ref(meta.attachment_id)) is not None:
        return item.model_copy(update={"reason": RELEASED})
    return item.model_copy(update={"state": "not_supported", "reason": REASONS[reason]})


def _what_claude_sees(desk: AttachmentDesk) -> str:
    return PARTLY_HIDDEN if desk.hide_passwords else UNMASKED


async def list_files(backend: McpBackend, view: TicketView) -> TicketFiles:
    """The newest files that fit. The search starts at the newest one, because measuring all files
    of a very long ticket again and again would block the server (#187)."""
    ticket, ticket_id = await _open(backend, view), view.bundle.ticket_id
    metas = ticket.whole.attachments
    note = f"{_what_claude_sees(ticket.desk)} {NOT_VISIBLE}"
    item = cache(lambda index: _item(ticket, metas[index]))

    def newest(count: int) -> TicketFiles:
        omitted = len(metas) - count
        files = [item(index) for index in range(omitted, len(metas))]
        return TicketFiles(ticket_id=ticket_id, files=files, files_omitted=omitted, note=note)

    def too_long(count: int) -> bool:
        return tokens(newest(count)) > _CAP

    most = 1
    while most < len(metas) and not too_long(most):
        most *= 2
    most = min(most, len(metas))
    return newest(bisect_left(range(1, most + 1), True, key=too_long))


# ------------------------------------------------------------------ download


async def stream_of(backend: McpBackend, file_id: str) -> AsyncGenerator[bytes, None]:
    stream = await backend.guarded(lambda: backend.adapter.download_attachment_stream(file_id))
    if stream is None:
        raise CapabilityNotSupportedError("this helpdesk connection cannot download files")
    try:
        async for chunk in stream:
            yield chunk
    finally:
        close = getattr(stream, "aclose", None)
        if close is not None:
            await close()


async def _fetch(ticket: OpenTicket, meta: CanonicalAttachmentMeta) -> Stored:
    refuse_name(meta.filename)
    store = ticket.desk.store
    if meta.size_bytes > store.limits.download_bytes:
        raise AttachmentRefused("too_large")
    async with aclosing(stream_of(ticket.backend, meta.attachment_id)) as stream:
        return await store.save(ticket.ref(meta.attachment_id), stream)


async def _fetch_and_record(ticket: OpenTicket, meta: CanonicalAttachmentMeta) -> Stored:
    """The attempt is recorded before anything is requested, and then how it ended, whatever
    happens. No file stays without its record."""
    file_id = meta.attachment_id
    ticket.record(file_id, "started")
    outcome, sha256 = "failed", None
    try:
        stored = await _fetch(ticket, meta)
        outcome = "stopped:kill_switch"
        require_ai(ticket.backend)
        outcome, sha256 = "downloaded", stored.sha256
    except AttachmentRefused as exc:
        outcome = f"refused:{exc.reason}"
        pictures = ticket.backend.pictures
        hint = "" if pictures is None else await pictures.hint(ticket, file_id, exc.reason)
        raise refused(exc.reason, hint) from None
    except (AdapterError, GatewayError) as exc:
        code = str(getattr(exc, "code", "ADAPTER_ERROR"))
        raise tool_error(code, type(exc).__name__) from None
    finally:
        _settle(ticket, file_id, outcome, sha256)
    return stored


def _settle(ticket: OpenTicket, file_id: str, outcome: str, sha256: str | None) -> None:
    keep = False
    try:
        ticket.record(file_id, outcome, sha256)
        keep = outcome == "downloaded"
    finally:
        if not keep:
            ticket.desk.store.discard(ticket.ref(file_id))


async def open_files(backend: McpBackend, ticket_id: str) -> OpenTicket:
    desk = backend.attachments
    if desk is None:
        raise tool_error("ATTACHMENTS_OFF")
    require_ai(backend)  # before anything is asked of the helpdesk
    return await _open(backend, await backend.open_ticket(ticket_id))


async def open_file(ticket: OpenTicket, file_id: str, query: Query) -> TicketFileRead:
    """Downloads the file if it is not here yet, then reads it; the ticket is read once. The list of
    an archive comes with the first look only: a search does not need it again."""
    about, new = await _download(ticket, file_id)
    content = await _read(ticket, file_id, query)
    return TicketFileRead(file=about if new or query == Query() else None, content=content)


async def _download(ticket: OpenTicket, file_id: str) -> tuple[DownloadedFile, bool]:
    """What the file is, and whether it was fetched now."""
    backend = ticket.backend
    meta = ticket.file(file_id)
    async with ticket.desk.lock:
        require_ai(backend)  # waiting may have taken long
        here = ticket.desk.store.get(ticket.ref(file_id))
        stored = here or await _fetch_and_record(ticket, meta)
        found, suspicious = _members(ticket, stored)
    omitted = 0
    while True:
        result = DownloadedFile(
            ticket_id=ticket.view.bundle.ticket_id,
            file_id=file_id,
            kind=stored.kind,
            size_bytes=stored.size,
            members=found,
            members_omitted=omitted,
            prompt_injection_suspected=suspicious,
            note=_what_claude_sees(ticket.desk),
            deleted_after=datetime.fromtimestamp(stored.delete_after, UTC),
        )
        if tokens(result) <= _CAP:
            return result, here is None
        found, omitted = found[:-1], omitted + 1


def _members(ticket: OpenTicket, stored: Stored) -> tuple[list[ArchiveMember], bool]:
    """The files in an archive, and whether a name looks like an instruction to the model."""
    found = members(stored.path, stored.kind, ticket.desk.store.limits)
    names = [visible(m.name) for m in found]
    if ticket.desk.hide_passwords:
        shown = [Hiding()(name) for name in names]
    else:
        shown = names
        ticket.desk.shown_passwords.remember(ticket.view.bundle.ticket_id, passwords_in(names))
    listed = [
        ArchiveMember(
            member=m.number,
            name=wrap_untrusted(cut(name, NAME_LIMIT), UNTRUSTED_ATTACHMENT_TAG),
            size_bytes=m.size,
            reason=REASONS[m.reason] if m.reason else None,
        )
        for m, name in zip(found, shown, strict=True)
    ]
    return listed, any(detect_prompt_injection(name) for name in names)


async def local_file(backend: McpBackend, ticket_id: str, file_id: str) -> tuple[Path, str]:
    """Path and name of a downloaded file, for an internal source that examines it."""
    ticket = await _open(backend, await backend.open_ticket(ticket_id))
    meta = ticket.file(file_id)
    stored = ticket.desk.store.get(ticket.ref(file_id))
    if stored is None:
        raise tool_error("NOT_DOWNLOADED", "open the file with open_ticket_file first")
    return stored.path, clean_text(meta.filename)


def protected(backend: McpBackend, ticket_id: str, answer: SourceAnswer) -> SourceAnswer:
    """The rules for passwords, as when the file is read here."""
    desk = backend.attachments
    if desk is not None and desk.hide_passwords:
        return SourceAnswer(_hidden(answer.internal), _hidden(answer.from_file))
    if desk is not None:
        desk.shown_passwords.remember(ticket_id, passwords_in(answer.from_file.splitlines()))
    return answer


def _hidden(text: str) -> str:
    return "\n".join(map(Hiding(), text.split("\n")))


# ------------------------------------------------------------------ read


def _place(member: int | None, line: int) -> str:
    return str(line) if member is None else f"{member}:{line}"


def _line(finding: Finding) -> str:
    similar = f" (+{finding.count - 1} similar)" if finding.count > 1 else ""
    return f"{_place(finding.member, finding.line)}: {finding.text}{similar}"


def _gaps(coverage: Coverage) -> list[str]:
    unread = coverage.members_total - coverage.members_read
    found = (
        (coverage.stopped_by, _STOPPED.get(coverage.stopped_by or "", "")),
        (unread, f"{unread} of {coverage.members_total} files in the archive were not read"),
        (coverage.cut_lines, f"{coverage.cut_lines} very long lines were cut"),
        (coverage.undecodable, f"{coverage.undecodable} characters could not be decoded"),
        (coverage.hidden_lines, f"{coverage.hidden_lines} lines of a private key are hidden"),
    )
    return [text for applies, text in found if applies]


def coverage_text(coverage: Coverage, member: int | None = None) -> str:
    """How much was read, so that a file that was read in part never looks clean."""
    read_ = f"Read: {coverage.lines} lines"
    if member is not None:
        read_ += f" in file {member} of the archive"
    elif coverage.members_total:
        read_ += f" in {coverage.members_read} of {coverage.members_total} files of the archive"
    gaps = _gaps(coverage)
    return f"{read_}. NOT EVERYTHING WAS READ: {'; '.join(gaps)}." if gaps else f"{read_}, all."


def _result_text(ticket: OpenTicket, report: Report, query: Query) -> str:
    if query.find is not None:
        start = f", searched from line {query.from_line} on" if query.from_line > 1 else ""
        hidden = f" {HIDDEN_NOT_FOUND}" if ticket.desk.hide_passwords else ""
        at_least = "At least " if report.more else ""
        return f"{at_least}{report.matches} lines contain the text{start}.{hidden}"
    if query.from_line > 1:
        return "Lines as requested."
    return f"{_problems_text(ticket, report)} Error lines are those with: {_WORDS_SEARCHED}."


def _problems_text(ticket: OpenTicket, report: Report) -> str:
    if report.problems:
        return f"{len(report.problems)} known problems match; see how certain each one is."
    if not ticket.desk.known:
        return "No known problems are configured; error lines only."
    return "No known problem found in the part that was read."


async def _read(ticket: OpenTicket, file_id: str, query: Query) -> FileExtract:
    backend, ticket_id = ticket.backend, ticket.view.bundle.ticket_id
    ticket.file(file_id)
    ref, desk = ticket.ref(file_id), ticket.desk
    async with desk.lock:  # one search at a time
        require_ai(backend)
        stored = desk.store.get(ref)
        if stored is None:
            raise tool_error("NOT_DOWNLOADED", "the file was deleted; open it again")
        tools = Tools(desk.known, desk.store.limits, hide_passwords=desk.hide_passwords)
        try:
            report = await asyncio.to_thread(read_report, stored, query, tools)
        except AttachmentRefused as exc:
            raise refused(exc.reason) from None
    require_ai(backend)
    desk.shown_passwords.remember(ticket_id, report.passwords)
    return _extract(ticket, file_id, query, report)


def _extract(ticket: OpenTicket, file_id: str, query: Query, report: Report) -> FileExtract:
    while True:
        result = _extract_of(ticket, file_id, query, report)
        if tokens(result) <= _CAP or not report.lines:
            break
        kept = len(report.lines) * 4 // 5
        report = replace(report, lines=report.lines[:kept], more=True)
    # A note may cite what the engineer was shown, in the form in which notes are masked.
    if not result.prompt_injection_suspected:
        ticket.backend.evidence.add_strings(ticket.view.bundle.ticket_id, mask(result.extract))
    return result


def _extract_of(ticket: OpenTicket, file_id: str, query: Query, report: Report) -> FileExtract:
    lines = report.lines
    text = "\n".join(_line(f) for f in lines)
    how_much = coverage_text(report.coverage, query.member)
    one_file = report.coverage.members_total <= 1
    pages = report.more and one_file and bool(lines) and query != Query(query.member)
    return FileExtract(
        ticket_id=ticket.view.bundle.ticket_id,
        file_id=file_id,
        summary=f"{_result_text(ticket, report, query)} {how_much}",
        everything_read=report.coverage.everything,
        known_problems=[
            KnownProblemFound(
                problem_id=p.problem.id,
                meaning=p.problem.meaning,
                certainty=_CERTAINTY[p.problem.status],
                found_at=[_place(*place) for place in p.places],
            )
            for p in report.problems[:10]
        ],
        extract=wrap_untrusted(text, UNTRUSTED_TEXT_TAG),
        more=report.more,
        next_from_line=lines[-1].line + 1 if pages else None,
        prompt_injection_suspected=detect_prompt_injection(text),
    )
