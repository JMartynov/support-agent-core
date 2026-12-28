"""Notes of the kind ``note`` (H-10): what an engineer asks for in the support chat.

They have their own slot: several per ticket, one per text. The marker ends in
``.eng.<hash of the cleaned text>``, so a repeated call finds the same note, also in a later
context. Everything else is as for a note of the kind ``draft``: ACL, stale check, kill
switch, Grounding Verifier for ``text``, Policy Gate, OCC, execution ledger and lookup before the
write.

``engineer_facts`` are what only the engineer knows. The server cannot check them, nor who said
them, so they are labelled as reported in the chat and not verified. They may not hold links or
amounts and are never evidence: a note of this server is not part of the grounding evidence
(``is_own_note``), so no customer draft can use them.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from saf_core.fsm.note import HEADER
from saf_core.guardrails.grounding import entity_kind, extract_entities, ungrounded
from saf_core.reliability import LedgerStatus
from saf_core.reliability.ledger import LedgerEntry

from . import other_tickets
from .models import WriteOutcome
from .note_slots import OPEN, any_still_open, ledger_entries, saved_markers
from .service import ENGINEER_SLOT, WARNING_SUFFIX, sha256
from .tools_write import (
    NoteWrite,
    WriteCall,
    WriteRun,
    _clean,
    _unreadable_warning,
    finish_write,
    gate,
    guarded,
    open_for_write,
    session_evidence,
    warning_note,
    write_note,
)

#: The name of the action in ledger and audit trail; see ``tools_write.NOTE_TOOL``.
TOOL_NAME = "save_engineer_note"
SLOT = ENGINEER_SLOT
#: [proposed] A runaway chat must not fill a ticket with notes.
MAX_PER_CONTEXT = 5
MAX_PER_TICKET = 20
FACTS_LABEL = "Reported in the support chat, not verified:"
NOT_SAVED = "This note was not saved. "
LINKS_STEP = NOT_SAVED + (
    "engineer_facts cannot hold links or amounts of money. Remove them, or ask the engineer to add "
    "them to the ticket by hand."
)
UNGROUNDED_STEP = NOT_SAVED + (
    "text holds details that no tool returned. If the engineer gave them, move them to "
    "engineer_facts (no links, no amounts); otherwise remove them."
)
OTHER_TICKET_STEP = NOT_SAVED + (
    "text repeats something of another ticket that you saw. Write only what belongs to this ticket."
)
OPEN_STEP = NOT_SAVED + (
    "It is not known yet whether an earlier engineer note on this ticket was stored. Ask the "
    "engineer to check the ticket. Try again later, or the engineer adds this text by hand."
)
LIMIT_STEP = NOT_SAVED + (
    "This ticket has the maximum number of saved chat notes. The engineer adds the text by hand."
)
SAME_NOTE_STEP = "The ticket already has a note with this text. Nothing more is needed."

_LINK = re.compile(
    r"://|\bwww\.|\bmailto:|\]\(|(?:^|\s)//\S|\.[a-z]{2,24}/",
    re.I,
)
_CODES = "CHF|JPY|PLN|SEK|NOK|DKK|CZK|HUF|RON|AUD|CAD|NZD|INR|BRL|CNY|RUB|UAH|TRY|ILS|ZAR"
_MORE_AMOUNTS = re.compile(
    rf"[$€£¥₹₽₩₪₺₴¢]\s?\d|\d\s?[$€£¥₹₽₩₪₺₴¢]|\b(?:{_CODES})\s?\d|\d\s?(?:{_CODES})\b", re.I
)
_MARKUP = re.compile(r"<(?=[A-Za-z/!?])")
#: The reply checks (H-07) treat what follows this heading in an agent's note as the draft of the
#: reply, not as internal text. A chat note must not switch that check off for its other parts.


@dataclass(frozen=True)
class EngineerNote:
    text: str
    facts: tuple[str, ...]

    def body(self) -> str:
        lines = [HEADER, "Saved from the support chat at the engineer's request.", self.text]
        if self.facts:
            lines += ["", FACTS_LABEL, *(f"- {fact}" for fact in self.facts)]
        return "\n".join(lines)

    def model_text(self) -> str:
        return "\n".join([self.text, *self.facts])

    def slot(self) -> str:
        """From the cleaned text, not from the rendered note: the label may change later."""
        return SLOT + sha256(json.dumps([self.text, self.facts], ensure_ascii=False))[:16]


def _printable(char: str) -> bool:
    return char in "\n\t" or unicodedata.category(char) not in ("Cc", "Cf", "Cs")


def _visible(text: str) -> str:
    return "".join(c for c in text if _printable(c))


def _one_line(fact: str) -> str:
    """Joined before the masking: a line break must not split a card or phone number."""
    spaced = _visible(re.sub(r"\s", " ", html.unescape(fact)))
    return _inert(" ".join(spaced.split()))


def _inert(visible: str) -> str:
    """Masked text that a helpdesk shows as text: no markup, no anchor."""
    return _MARKUP.sub("‹", _clean(visible)).strip()


def _note(text: str, facts: Sequence[str]) -> EngineerNote:
    one_line = [_one_line(fact) for fact in facts]
    return EngineerNote(
        _inert(_visible(html.unescape(text))), tuple(fact for fact in one_line if fact)
    )


def _has_link_or_amount(fact: str) -> bool:
    plain = unicodedata.normalize("NFKC", fact)
    kinds = {entity_kind(e) for e in extract_entities(plain)}
    found = kinds & {"url", "amount"}
    return bool(found or _LINK.search(plain) or _MORE_AMOUNTS.search(plain))


async def save_note(call: WriteCall, text: str, facts: Sequence[str]) -> WriteOutcome:
    """``call.marker_suffix`` is replaced by the slot of this text."""
    note = _note(text, facts)
    slot_call = WriteCall(
        call.backend,
        call.tool,
        call.ticket_id,
        call.correlation_id,
        call.expected_version,
        note.slot(),
    )
    run, early = await open_for_write(slot_call)
    if early is not None:
        return early
    return await guarded(run, _save(run, slot_call, note))


async def _refused_content(
    run: WriteRun, call: WriteCall, note: EngineerNote
) -> WriteOutcome | None:
    if not note.text:
        return run.finish("REJECTED", reasons=["empty_note"], errors=["text"])
    bad = [f"engineer_facts.{i}" for i, f in enumerate(note.facts) if _has_link_or_amount(f)]
    if bad:
        reasons = ["link_or_amount_in_engineer_facts"]
        return run.finish("REJECTED", reasons=reasons, errors=bad, next_step=LINKS_STEP)
    if run.view.unreadable:  # issue #58: nothing to check the text against, a person decides
        run.marker = run.view.correlation_id  # the warning of this context, not of this text
        return await _unreadable_warning(run, call)
    evidence = await session_evidence(run)
    run.ungrounded = ungrounded(extract_entities(note.text), evidence)
    if run.ungrounded:
        reasons = ["ungrounded_entities"]
        return run.finish("REJECTED", reasons=reasons, next_step=UNGROUNDED_STEP)
    own = run.view.client_text
    if run.backend.other_tickets.is_copied(note.text, run.ticket_id, evidence, own):
        return run.finish("REJECTED", reasons=[other_tickets.LABEL], next_step=OTHER_TICKET_STEP)
    return None


async def _save(run: WriteRun, call: WriteCall, note: EngineerNote) -> WriteOutcome:
    refused = await _refused_content(run, call, note)
    if refused is not None:
        return refused
    run.topic = run.backend.riskier_topic(None, run.view.client_text)
    decision = await gate(run, note.model_text())
    if decision.action == "BLOCK":
        return run.finish("BLOCKED")
    if decision.action != "AUTO_INTERNAL_NOTE":
        run.marker = run.view.correlation_id + WARNING_SUFFIX  # the warning of this context
        body = warning_note(run, "An engineer asked to save a chat note; its text was not stored.")
        written = await write_note(run, body, call.expected_version)
        return finish_write(run, written, "HITL_PAUSE")
    async with run.backend.marker_lock(f"engineer-notes:{run.ticket_id}"):
        is_open = await _earlier_note_open(run)  # first: it may settle a note that did arrive
        saved = {m for m in await _saved_markers(run) if SLOT in m}
        same = await _same_text(run, saved, note.slot())
        if same is not None:
            return _existing(run, same)
        reason = _slot_refusal(run, is_open, saved)
        if reason is not None:
            step = OPEN_STEP if reason == "earlier_engineer_note_open" else LIMIT_STEP
            return run.finish("REJECTED", reasons=[reason], next_step=step)
        return _finish(run, await write_note(run, note.body(), call.expected_version))


def _finish(run: WriteRun, written: NoteWrite) -> WriteOutcome:
    if written.status != "OK" or not written.already_existed:
        return finish_write(run, written, "WRITTEN")
    return _existing(run, written.note_id)


def _existing(run: WriteRun, note_id: str | None) -> WriteOutcome:
    return run.finish(
        "WRITTEN",
        note_id=note_id,
        already_existed=True,
        reasons=["same_note_exists"],
        next_step=SAME_NOTE_STEP,
    )


# ------------------------------------------------------------------ the slot


async def _same_text(run: WriteRun, saved: Collection[str], slot: str) -> str | None:
    """The note with this text from an earlier context. This context's own note is left to
    ``write_note``, which also settles its ledger step."""
    if run.marker in saved:
        return None
    for marker in sorted(m for m in saved if m.endswith(slot)):
        found = await run.view.gateway.find_note(run.ticket_id, marker)
        if found is not None:  # a deleted note may be written again
            return found.note_id
    return None


def _slot_refusal(run: WriteRun, is_open: bool, saved: Collection[str]) -> str | None:
    """Why another engineer note may not be written now; a repeat of the same text always may
    (it only finds or checks its own note)."""
    if run.marker in saved:
        return None
    if is_open:
        return "earlier_engineer_note_open"
    if len(saved) >= MAX_PER_TICKET:
        return "engineer_note_limit_ticket"
    here = [m for m in saved if m.startswith(run.view.correlation_id + SLOT)]
    return "engineer_note_limit_context" if len(here) >= MAX_PER_CONTEXT else None


async def _saved_markers(run: WriteRun) -> Collection[str]:
    return await saved_markers(run, _ledger_entries(run, (LedgerStatus.SUCCEEDED,)))


def _ledger_entries(run: WriteRun, statuses: Collection[LedgerStatus]) -> list[LedgerEntry]:
    """This computer's engineer notes on the ticket, also of earlier contexts. The ledger has no
    ticket id; ``workflow_runs`` links the ticket to the marker."""
    trigger = f"mcp:{run.tool}:"
    where = (
        "correlation_id IN (SELECT substr(trigger_event_id, ?) FROM workflow_runs "
        "WHERE tenant_id = ? AND ticket_id = ? AND substr(trigger_event_id, 1, ?) = ?)"
    )
    tenant = run.backend.auth.tenant_id
    args = (len(trigger) + 1, tenant, run.ticket_id, len(trigger), trigger)
    return ledger_entries(run, statuses, where, args)


async def _earlier_note_open(run: WriteRun) -> bool:
    return await any_still_open(run, _ledger_entries(run, OPEN))
