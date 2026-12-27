"""Several notes of one kind on a ticket: which exist, and is one of them still unknown?

Used by the notes from the support chat (H-10) and by the hand-over notes (issue #113). Every note
has its own marker and ledger step, so a repeat of the same call finds its note.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from saf_core.reliability import LedgerStatus, WriteReconciler
from saf_core.reliability.ledger import LedgerEntry

from .tools_write import WriteRun, _RunQueue

#: It is not known whether the note was stored.
OPEN = (LedgerStatus.PENDING, LedgerStatus.RECONCILING, LedgerStatus.AMBIGUOUS)


async def saved_markers(run: WriteRun, mine: Sequence[LedgerEntry]) -> Collection[str]:
    """From the helpdesk: every engineer's notes count, deleted ones do not. An adapter without
    this optional read gives only the notes in its size-capped bundle; ``mine``, this computer's
    own successful writes, are then added."""
    listed = await run.view.gateway.note_markers(run.ticket_id)
    if listed is not None:
        return listed
    visible = [e.correlation_id for e in run.view.bundle.entries if e.correlation_id]
    return {*visible, *(e.correlation_id for e in mine)}


def ledger_entries(
    run: WriteRun, statuses: Collection[LedgerStatus], where: str, args: Sequence[object]
) -> list[LedgerEntry]:
    """Steps of this tenant. ``where`` is a fixed text of the caller with placeholders only."""
    marks = ", ".join("?" for _ in statuses)
    sql = f"SELECT * FROM execution_ledger WHERE tenant_id = ? AND status IN ({marks}) AND {where}"  # noqa: S608
    conn = run.backend.db.connect()
    try:
        found = conn.execute(sql, [run.backend.auth.tenant_id, *map(str, statuses), *args])
        return [LedgerEntry.from_row(row) for row in found.fetchall()]
    finally:
        conn.close()


async def any_still_open(run: WriteRun, entries: Sequence[LedgerEntry]) -> bool:
    """Another note whose outcome is unknown. Each gets one lookup first (never a write), so a
    note that did arrive no longer blocks the next one."""
    earlier = [e for e in entries if e.correlation_id != run.marker]
    if not earlier:
        return False
    caps = await run.backend.adapter.get_capabilities()
    reconciler = run.backend.reconciler(caps, _RunQueue(run))
    return any([await _still_open(run, reconciler, e) for e in earlier])


async def _still_open(run: WriteRun, reconciler: WriteReconciler, entry: LedgerEntry) -> bool:
    finder = run.view.gateway.note_finder(run.ticket_id)
    ledger = run.backend.ledger
    status = ledger.recover_expired(entry.key, reconciler.settings.window_sec).status
    if status == LedgerStatus.RECONCILING:
        status = (await reconciler.reconcile_once(entry.key, finder)).status
    elif status == LedgerStatus.AMBIGUOUS:
        status = (await reconciler.recheck_ambiguous(entry.key, finder)).status
    return status in OPEN
