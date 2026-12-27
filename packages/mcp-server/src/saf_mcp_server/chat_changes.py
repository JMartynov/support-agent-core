"""What changed in a ticket since the support chat last read it (H-10), without storing the ticket.

The part ``stage`` of ``read_ticket`` returns a short token that describes what this read saw; the
chat passes it back. A change is recognised by content (hashes), never by time alone: notes carry
the clock of the laptop that wrote them, mail can arrive late with an older time, and people edit or
delete entries. Times only help to name the new entries.

The token ends up in the chat transcript, and the entries are not masked. The hashes are therefore
HMACs with a random key that stays in the local database: without it nobody can guess masked text
(a phone number, a weak password) and compare. A token from another computer is unknown here.

The hashes and the entries come from the same read of the ticket. The audit events are a second
read; a field that changes between the two is still seen next time, through the hash of the fields.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from saf_adapter_sdk import CanonicalAuditEvent, CanonicalTicketBundle, CanonicalTimelineEntry
from saf_storage_sqlite import Database

from .service import is_own_note

_VERSION = "2"  # 2: the names of the fields changed (S-02)
#: Instead of ``_VERSION``: the caller also got the messages that this token describes.
_SHOWN = "3"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MS = timedelta(milliseconds=1)
#: messages time.hash - agent notes time.hash - fields time.hash - omitted entries - check value
_TOKEN = re.compile(
    r"[23]-(-?[0-9a-f]{1,12})\.([0-9a-f]{12})-(-?[0-9a-f]{1,12})\.([0-9a-f]{8})"
    r"-(-?[0-9a-f]{1,12})\.([0-9a-f]{8})-([0-9]{1,6})-([0-9a-f]{6})",
    re.ASCII,
)
_KEY_BYTES = 32
_CREATE_KEY = (
    "CREATE TABLE IF NOT EXISTS chat_token_key "
    "(id INTEGER PRIMARY KEY CHECK (id = 1), key BLOB NOT NULL)"
)
_FIELDS = {
    "subject",
    "status_ref",
    "priority_ref",
    "group_ref",
    "category_ref",
    "sla_ref",
    "assigned_staff_ref",
    "requester_ref",
    "organization_ref",
    "is_vip",
    "is_legal_or_billing_hold",
    "custom_fields",
    "is_source_incomplete",
    "unread_note",
}
Entries = Sequence[CanonicalTimelineEntry]


@dataclass(frozen=True)
class Seen:
    """One group (messages, agent notes or fields) as a read saw it."""

    newest_ms: int
    digest: str


@dataclass(frozen=True)
class Snapshot:
    messages: Seen  # customer and staff messages and people's notes
    agent_notes: Seen
    fields: Seen
    omitted: int  # entries the adapter left out to fit its size cap


@dataclass(frozen=True)
class Changes:
    """``None`` in a flag: cannot be told (older entries were cut off, or the token is unknown)."""

    changed: bool
    new_entries: list[CanonicalTimelineEntry]
    new_agent_notes: list[CanonicalTimelineEntry]
    field_changes: list[CanonicalAuditEvent]
    edited_or_removed: bool | None
    fields_changed: bool | None
    history_incomplete: bool


UNKNOWN = Changes(True, [], [], [], None, None, True)


def _stored_key(conn: sqlite3.Connection) -> bytes | None:
    table = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chat_token_key'"
    if conn.execute(table).fetchone() is None:
        return None
    row = conn.execute("SELECT key FROM chat_token_key WHERE id = 1").fetchone()
    return bytes(row[0]) if row else None


def token_key(db: Database) -> bytes:
    """The key of this computer's tokens, created once. The write lock makes processes that start
    together agree on one key."""
    conn = db.connect()
    try:
        stored = _stored_key(conn)
        if stored is not None:
            return stored
        conn.execute("BEGIN IMMEDIATE")
        with conn:  # commits, or rolls back on an error
            conn.execute(_CREATE_KEY)
            conn.execute(
                "INSERT OR IGNORE INTO chat_token_key (id, key) VALUES (1, ?)",
                (secrets.token_bytes(_KEY_BYTES),),
            )
            return bytes(conn.execute("SELECT key FROM chat_token_key WHERE id = 1").fetchone()[0])
    finally:
        conn.close()


@dataclass(frozen=True)
class TicketHash:
    """Keyed hashes for one ticket: equal text in two tickets gives different values."""

    key: bytes = field(repr=False)
    ticket_id: str

    def __call__(self, value: object, length: int) -> str:
        raw = json.dumps([self.ticket_id, value], sort_keys=True, ensure_ascii=False)
        mac = hmac.new(self.key, raw.encode("utf-8", "surrogatepass"), hashlib.sha256)
        return mac.hexdigest()[:length]

    def entries(self, entries: Entries, length: int) -> str:
        return self(sorted([e.entry_id, e.kind, e.body] for e in entries), length)


def _ms(moment: datetime) -> int:
    return (moment - _EPOCH) // _MS


def _newest(moments: Sequence[datetime]) -> int:
    return max(map(_ms, moments), default=0)


def _seen(mac: TicketHash, entries: Entries, length: int) -> Seen:
    return Seen(_newest([e.created_at for e in entries]), mac.entries(entries, length))


def _split(
    bundle: CanonicalTicketBundle,
) -> tuple[list[CanonicalTimelineEntry], list[CanonicalTimelineEntry]]:
    """Messages and people's notes, then the notes that a Support Agent wrote."""
    ordered = sorted(bundle.entries, key=lambda e: (e.created_at, e.entry_id))
    notes = [
        e for e in ordered if e.kind == "internal_note" and is_own_note(e.body, e.is_agent_action)
    ]
    ids = {id(e) for e in notes}
    return [e for e in ordered if id(e) not in ids], notes


def snapshot(
    mac: TicketHash, bundle: CanonicalTicketBundle, events: Sequence[CanonicalAuditEvent]
) -> Snapshot:
    messages, notes = _split(bundle)
    fields = bundle.model_dump(mode="json", include=_FIELDS)
    fields["attachments"] = sorted(a.attachment_id for a in bundle.attachments)
    return Snapshot(
        messages=_seen(mac, messages, 12),
        agent_notes=_seen(mac, notes, 8),
        fields=Seen(_newest([e.occurred_at for e in events]), mac(fields, 8)),
        omitted=bundle.older_entries_omitted,
    )


# ------------------------------------------------------------------ token


def token_of(mac: TicketHash, seen: Snapshot) -> str:
    groups = (seen.messages, seen.agent_notes, seen.fields)
    parts = [f"{g.newest_ms:x}.{g.digest}" for g in groups]
    body = "-".join([_VERSION, *parts, str(seen.omitted)])
    return f"{body}-{mac(body, 6)}"


def as_shown(mac: TicketHash, token: str) -> str:
    body = _SHOWN + token.rpartition("-")[0][len(_VERSION) :]
    return f"{body}-{mac(body, 6)}"


def is_shown(mac: TicketHash, token: str) -> bool:
    return token.startswith(f"{_SHOWN}-") and parse_token(mac, token) is not None


def parse_token(mac: TicketHash, token: str) -> Snapshot | None:
    """``None`` for anything but a token of this ticket from this computer. The check value catches
    a token that a model copied wrongly; a forged one would only give a wrong answer about a ticket
    the caller may read anyway."""
    match = _TOKEN.fullmatch(token)
    if match is None or match[8] != mac(token.rpartition("-")[0], 6):
        return None
    groups = [Seen(int(match[i], 16), match[i + 1]) for i in (1, 3, 5)]
    return Snapshot(groups[0], groups[1], groups[2], int(match[7]))


# ------------------------------------------------------------------ comparison


def _added(mac: TicketHash, now: Entries, then: Seen) -> tuple[list[CanonicalTimelineEntry], bool]:
    """The entries that can be named as new, and whether they explain the whole difference. One
    entry with an older time (a late mail) is found by leaving out each older entry in turn."""

    def as_before(entries: Entries) -> bool:
        return mac.entries(entries, len(then.digest)) == then.digest

    if as_before(now):
        return [], True
    new = [e for e in now if _ms(e.created_at) > then.newest_ms]
    rest = [e for e in now if _ms(e.created_at) <= then.newest_ms]
    if as_before(rest):
        return new, True
    for i, late in enumerate(rest):
        if as_before([*rest[:i], *rest[i + 1 :]]):
            return [late, *new], True
    return new, False


def _field_changes(
    then: Snapshot, now: Snapshot, events: Sequence[CanonicalAuditEvent]
) -> tuple[list[CanonicalAuditEvent], bool]:
    new = [e for e in events if _ms(e.occurred_at) > then.fields.newest_ms]
    people = [e for e in new if not e.is_agent_action]
    return people, bool(people) or then.fields.digest != now.fields.digest


def _edited_or_removed(then: Snapshot, now: Snapshot, explained: bool) -> bool | None:
    if then.omitted != now.omitted:
        return None  # a different part of the history was cut off: cannot be compared
    if not explained:
        return True
    return None if now.omitted else False  # an edit in the part cut off would not be seen


def changes_since(
    mac: TicketHash,
    then: Snapshot,
    bundle: CanonicalTicketBundle,
    events: Sequence[CanonicalAuditEvent],
) -> Changes:
    now = snapshot(mac, bundle, events)
    messages, notes = _split(bundle)
    new_entries, explained = _added(mac, messages, then.messages)
    entries_changed = bool(new_entries) or not explained or then.omitted != now.omitted
    field_changes, fields_changed = _field_changes(then, now, events)
    return Changes(
        changed=entries_changed or fields_changed,
        new_entries=new_entries,
        new_agent_notes=_added(mac, notes, then.agent_notes)[0],
        field_changes=field_changes,
        edited_or_removed=_edited_or_removed(then, now, explained),
        fields_changed=fields_changed,
        history_incomplete=now.omitted > 0,
    )
