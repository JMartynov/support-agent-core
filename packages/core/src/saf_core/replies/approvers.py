"""Who may approve (H-07): a person with a passphrase, or the scripted approver of a test run.

The approver file holds a salt and a verifier per approver, not the passphrase or the signing key.
Both are derived with scrypt; without the passphrase no valid approval can be written, even by
someone who can edit the database.

The format of the file is version 1, and a file without a version is one too. ``$version`` names a
later one, which this program refuses. A new key that limits what an approver may do needs a new
version: a key that is not known here is kept when the file is saved, but it has no effect.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from saf_adapter_sdk import IN_PROCESS, ConnectionFacts, ReplyContext

from ..reliability.audit_trail import AuditZeroPIIViolationError as AuditError
from .config import RepliesConfig
from .models import ReplyRefused

log = logging.getLogger(__name__)
MIN_PASSPHRASE = 12
SCRIPTED_ID = "scripted-test-approver"
#: Opaque staff id: no e-mail address or name, because it goes into the audit trail.
_APPROVER_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
#: Keys of the file itself; no approver id can start like this.
_FILE_KEY, _VERSION = "$", "$version"
FILE_VERSION = 1


class Approver(Protocol):
    @property
    def approver_id(self) -> str: ...

    @property
    def scripted(self) -> bool: ...

    def sign(self, data: bytes) -> str: ...

    def allows(self, context: ReplyContext) -> bool:
        """Whether this approver may approve for this conversation at all."""
        ...

    def may_confirm(self, context: ReplyContext, only_supported_skips: bool = False) -> bool:
        """Whether this approver may confirm doubtful wording for this conversation.
        ``only_supported_skips``: see ``TextFindings``."""
        ...


@dataclass(frozen=True)
class PersonApprover:
    approver_id: str
    _key: bytes = field(repr=False)
    scripted: bool = False
    #: Shown when approving, so that a replaced registration is noticed.
    fingerprint: str = ""
    registered_at: str = ""
    #: The key's fingerprint until now, if this unlock stored the passphrase's check more strongly.
    renewed_from: str = ""

    def sign(self, data: bytes) -> str:
        return hmac.new(self._key, data, hashlib.sha256).hexdigest()

    def allows(self, context: ReplyContext) -> bool:
        return True

    def may_confirm(self, context: ReplyContext, only_supported_skips: bool = False) -> bool:
        return True


def is_local_emulator(connection: ConnectionFacts | None) -> bool:
    """Proven: the adapter talks to its emulator, in this process or at a loopback IP address.
    Unknown, a host name or any other address is no proof."""
    if connection is None or connection.emulator is not True:
        return False
    if connection.address == IN_PROCESS:
        return True
    try:
        return ipaddress.ip_address(connection.address).is_loopback
    except ValueError:
        return False


class ScriptedApprover:
    """Unattended test runs only. Needs ``scripted_approver.enabled`` and a conversation the
    adapter calls a test target (test system and allowlisted recipient). Its key exists only in
    this process, so its approvals are worthless anywhere else."""

    approver_id = SCRIPTED_ID
    scripted = True

    def __init__(self, config: RepliesConfig) -> None:
        if not (config.enabled and config.scripted_approver.enabled):
            raise ReplyRefused("scripted_approver_off")
        self._key = secrets.token_bytes(32)
        section = config.scripted_approver
        self._may_confirm = section.confirm_doubtful_on_emulator
        # Asked again here: a copied section goes past the checks of the configuration.
        self._may_confirm_skips = (
            section.confirm_data_validation_on_test_account is True
            and config.test_targets_only is True
        )

    def sign(self, data: bytes) -> str:
        return hmac.new(self._key, data, hashlib.sha256).hexdigest()

    def allows(self, context: ReplyContext) -> bool:
        return context.is_test_target is True

    def may_confirm(self, context: ReplyContext, only_supported_skips: bool = False) -> bool:
        """Only if configured and for a test target. Any wording: on the emulator only. On a test
        account of a real helpdesk: only a skipped validation of documents that a cited public
        article supports, and only if the adapter names a reason why it is a test
        account, which can be the owner's own configuration."""
        if not self.allows(context):
            return False
        if self._may_confirm is True and is_local_emulator(context.connection):
            return True
        has_reason = bool(context.test_target_basis)
        return self._may_confirm_skips and has_reason and only_supported_skips is True


#: The only accepted cost settings (N, r, p). An entry without the field has the first one.
_OLD_COST, _COST = "n=32768,r=8,p=1", "n=131072,r=8,p=1"
_COSTS = {_OLD_COST: 2**15, _COST: 2**17}


def _derive(passphrase: str, salt: bytes, cost: str) -> tuple[bytes, str]:
    n = _COSTS[cost]  # needs 1024 * n bytes; twice as much is allowed
    raw = hashlib.scrypt(
        passphrase.encode("utf-8"), salt=salt, n=n, r=8, p=1, maxmem=2048 * n, dklen=64
    )
    return raw[:32], hashlib.sha256(raw[32:]).hexdigest()


_Entry = dict[str, Any]


def _entry(raw: _Entry) -> _Entry:
    """A complete, well-formed entry with every key it has, also an unknown one; anything else
    raises ``ValueError`` or ``KeyError``."""
    if len(bytes.fromhex(raw["salt"])) != 16 or len(bytes.fromhex(raw["check"])) != 32:
        raise ValueError("salt or check has a wrong length")
    cost = raw.get("scrypt", _OLD_COST)
    if cost not in _COSTS:
        raise ValueError("unknown cost settings")
    since = datetime.fromisoformat(raw["registered_at"]).isoformat()
    names = {"registered_by": str(raw["registered_by"]), "registered_at": since}
    return {**raw, "scrypt": cost, **names}


def _require_known_version(head: _Entry) -> None:
    version = head.get(_VERSION, FILE_VERSION)
    if type(version) is not int or version < 1:
        raise ValueError("not a version")
    if version > FILE_VERSION:
        raise ReplyRefused("approver_file_from_newer_version")


def _fingerprint(entry: _Entry) -> str:
    return hashlib.sha256(f"{entry['salt']}{entry['check']}".encode()).hexdigest()[:16]


class ApproverFile:
    """Whoever can write this file can register an approver. That is why registering is audited,
    a second approver needs an existing one, and the fingerprint is shown at every approval."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> tuple[_Entry, dict[str, _Entry]]:
        """The keys of the file itself, and the approvers."""
        if not self.path.exists():
            return {}, {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            head = {name: raw for name, raw in data.items() if name.startswith(_FILE_KEY)}
            _require_known_version(head)
            return head, {name: _entry(raw) for name, raw in data.items() if name not in head}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            raise ReplyRefused("approver_file_unreadable") from None

    def _load(self) -> dict[str, _Entry]:
        return self._read()[1]

    def _save(self, entries: dict[str, _Entry]) -> None:
        """All or nothing: an interrupted write leaves the old file."""
        whole = {**self._read()[0], **entries}
        draft = self.path.with_name(f"{self.path.name}.{secrets.token_hex(4)}.tmp")
        try:
            with draft.open("w", encoding="utf-8") as file:
                file.write(json.dumps(whole, indent=2) + "\n")
                file.flush()
                os.fsync(file.fileno())
            draft.replace(self.path)
        finally:
            draft.unlink(missing_ok=True)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """One process at a time changes the file. SQLite's own lock on a file beside it: it waits
        five seconds and ends with the process, so nothing is left behind after a crash."""
        beside = self.path.with_name(f"{self.path.name}.lock")
        with closing(sqlite3.connect(beside, timeout=5, isolation_level=None)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            yield

    def is_empty(self) -> bool:
        return not self._load()

    def require_new(
        self, approver_id: str, passphrase: str, by: PersonApprover | None = None
    ) -> dict[str, _Entry]:
        """The present entries, if this registration is allowed."""
        entries = self._load()
        vouched = by is not None and by.approver_id in entries
        valid = bool(_APPROVER_ID.match(approver_id)) and approver_id != SCRIPTED_ID
        checks = {
            "invalid_approver_id": valid,
            "passphrase_too_short": len(passphrase) >= MIN_PASSPHRASE,
            # Replacing an approver needs a deliberate edit of the file.
            "approver_already_registered": approver_id not in entries,
            "existing_approver_needed": vouched or not entries,
        }
        failed = [reason for reason, passed in checks.items() if not passed]
        if failed:
            raise ReplyRefused(failed[0])
        return entries

    def register(self, approver_id: str, passphrase: str, by: PersonApprover | None = None) -> str:
        """Add an approver; from the second on, an existing one (``by``) must vouch for them.
        Returns the fingerprint."""
        try:
            with self._locked():
                return self._registered(approver_id, passphrase, by)
        except sqlite3.Error:
            raise ReplyRefused("approver_file_not_writable") from None

    def _registered(self, approver_id: str, passphrase: str, by: PersonApprover | None) -> str:
        entries = self.require_new(approver_id, passphrase, by)
        salt = secrets.token_bytes(16)
        entries[approver_id] = {
            "salt": salt.hex(),
            "check": _derive(passphrase, salt, _COST)[1],
            "scrypt": _COST,
            "registered_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "registered_by": by.approver_id if by else "first_approver",
        }
        self._save(entries)
        return _fingerprint(entries[approver_id])

    def unlock(
        self,
        approver_id: str,
        passphrase: str,
        note_renewal: Callable[[str, str], None] = lambda _old, _new: None,
    ) -> PersonApprover:
        """The same answer for an unknown approver and a wrong passphrase. ``note_renewal`` gets
        both fingerprints before a stronger entry is stored; if it fails, the old entry stays."""
        unknown = {"salt": "00" * 16, "check": "", "registered_at": "", "scrypt": _COST}
        entry = self._load().get(approver_id, unknown)
        key, check = _derive(passphrase, bytes.fromhex(entry["salt"]), entry["scrypt"])
        if not hmac.compare_digest(check, entry["check"]):
            raise ReplyRefused("approver_not_authenticated")
        renewed_from = ""
        if entry["scrypt"] != _COST:
            note = partial(note_renewal, _fingerprint(entry))
            if renewed := self._renewed(approver_id, passphrase, entry, note):
                renewed_from = _fingerprint(entry)
                entry, key = renewed
        return PersonApprover(
            approver_id,
            key,
            fingerprint=_fingerprint(entry),
            registered_at=entry["registered_at"],
            renewed_from=renewed_from,
        )

    def _renewed(
        self,
        approver_id: str,
        passphrase: str,
        old: _Entry,
        note: Callable[[str], None],
    ) -> tuple[_Entry, bytes] | None:
        """The entry with today's cost, stored. ``None``: that was not possible, for example with
        too little memory; the old one still works."""
        try:
            salt = secrets.token_bytes(16)
            key, check = _derive(passphrase, salt, _COST)
            entry = {**old, "salt": salt.hex(), "check": check, "scrypt": _COST}
            with self._locked():
                entries = self._load()  # again: somebody may have registered meanwhile
                if entries.get(approver_id) != old:
                    return None
                note(_fingerprint(entry))  # before the file: no renewal that nobody can trace
                self._save({**entries, approver_id: entry})
        except (OSError, MemoryError, ValueError, sqlite3.Error, ReplyRefused, AuditError) as exc:
            log.warning("the approver's entry was not renewed: %s", type(exc).__name__)
            return None
        return entry, key
