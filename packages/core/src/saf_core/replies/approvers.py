"""Who may approve: a person with a passphrase, or the scripted approver of a test run.

The approver file holds a salt and a verifier per approver, not the passphrase or the signing key.
Both are derived with scrypt; without the passphrase no valid approval can be written, even by
someone who can edit the database.

The format of the file is version 2: each entry says what the approver may do (``rights``). A file
without a version is version 1; its entries allow nothing until the person confirms them once.
``$version`` can name a later one, which this program refuses. A new key that limits an approver
further needs a new version: a key that is not known here is kept when the file is saved, but it has
no effect.

The rights are signed with the approver's own key. So a change of them by hand is noticed at the
next unlock, unless it was made by somebody who knows that passphrase, which includes the approver.
Whoever can write the file can also delete it and register first. Only the access rights of the file
protect against these two.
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
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from saf_adapter_sdk import IN_PROCESS, ConnectionFacts, ReplyContext

from ..reliability.audit_trail import AuditZeroPIIViolationError as AuditError
from .config import RepliesConfig
from .models import ReplyRefused
from .rights import (
    ALL_RIGHTS,
    KNOWN_RIGHTS,
    NO_RIGHTS,
    REGISTER_OTHERS,
    Rights,
    missing,
    refusal,
)

log = logging.getLogger(__name__)
MIN_PASSPHRASE = 12
SCRIPTED_ID = "scripted-test-approver"
#: Opaque staff id: no e-mail address or name, because it goes into the audit trail.
_APPROVER_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
#: Keys of the file itself; no approver id can start like this.
_FILE_KEY, _VERSION = "$", "$version"
FILE_VERSION = 2
_RIGHTS = "rights"


class Approver(Protocol):
    @property
    def approver_id(self) -> str: ...

    @property
    def scripted(self) -> bool: ...

    def sign(self, data: bytes) -> str: ...

    def allows(self, context: ReplyContext) -> bool:
        """Whether this approver may approve for this conversation at all."""
        ...

    def may_confirm(
        self,
        context: ReplyContext,
        only_supported_skips: bool = False,
        labels: Collection[str] = (),
    ) -> bool:
        """Whether this approver may confirm doubtful wording for this conversation.
        ``only_supported_skips``: see ``TextFindings``. ``labels``: the kinds; none: every kind."""
        ...


class HasKey(Protocol):
    @property
    def approver_id(self) -> str: ...

    def sign(self, data: bytes) -> str: ...


def _mac(key: bytes, data: bytes) -> str:
    return hmac.new(key, data, hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class PersonApprover:
    """The proof that somebody knew the passphrase. It holds no rights: whoever acts for this
    person asks ``ApproverFile.require``, because a program can build any object."""

    approver_id: str
    _key: bytes = field(repr=False)
    scripted: bool = False
    #: Shown when approving, so that a replaced registration is noticed.
    fingerprint: str = ""
    registered_at: str = ""
    #: The key's fingerprint until now, if this unlock stored the passphrase's check more strongly.
    renewed_from: str = ""

    def sign(self, data: bytes) -> str:
        return _mac(self._key, data)

    def allows(self, context: ReplyContext) -> bool:
        """The rights are in the file: ``ApproverFile.require``."""
        return True

    def may_confirm(
        self,
        context: ReplyContext,
        only_supported_skips: bool = False,
        labels: Collection[str] = (),
    ) -> bool:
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
        return _mac(self._key, data)

    def allows(self, context: ReplyContext) -> bool:
        return context.is_test_target is True

    def may_confirm(
        self,
        context: ReplyContext,
        only_supported_skips: bool = False,
        labels: Collection[str] = (),
    ) -> bool:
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
    # One spelling: otherwise the same key could show another fingerprint.
    salt, check = bytes.fromhex(raw["salt"]), bytes.fromhex(raw["check"])
    if len(salt) != 16 or len(check) != 32:
        raise ValueError("salt or check has a wrong length")
    cost = raw.get("scrypt", _OLD_COST)
    if cost not in _COSTS:
        raise ValueError("unknown cost settings")
    since = datetime.fromisoformat(raw["registered_at"]).isoformat()
    names = {"registered_by": str(raw["registered_by"]), "registered_at": since}
    if _RIGHTS in raw:
        _require_rights_form(raw[_RIGHTS])
    return {**raw, "salt": salt.hex(), "check": check.hex(), "scrypt": cost, **names}


def _require_rights_form(rights: _Entry) -> None:
    texts = [*rights["may"], rights["by"], rights["at"], rights["mac"]]
    if type(rights["may"]) is not list or not all(type(text) is str for text in texts):
        raise ValueError("rights have a wrong form")


def _of_version_1(raw: _Entry) -> _Entry:
    """There ``rights`` was an unknown key without effect; it must not get one now."""
    return {name: value for name, value in raw.items() if name != _RIGHTS}


def _rights_data(approver_id: str, entry: _Entry) -> bytes:
    """What the signature covers. ``kind`` keeps it apart from the signature of an approval."""
    names = ("salt", "check", "registered_at", "registered_by")
    fields = {
        "kind": "approver_rights",
        "approver_id": approver_id,
        **{name: entry[name] for name in names},
        _RIGHTS: {name: value for name, value in entry[_RIGHTS].items() if name != "mac"},
    }
    return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("utf-8")


Sign = Callable[[bytes], str]


def _sealed(approver_id: str, entry: _Entry, sign: Sign) -> _Entry:
    mac = sign(_rights_data(approver_id, entry))
    return {**entry, _RIGHTS: {**entry[_RIGHTS], "mac": mac}}


def _proven_rights(approver_id: str, entry: _Entry, sign: Sign) -> Rights:
    """The rights of the entry, if the key behind ``sign`` signed exactly them."""
    if _RIGHTS not in entry:
        raise ReplyRefused(NOT_CONFIRMED)
    mac = sign(_rights_data(approver_id, entry))
    if not hmac.compare_digest(mac.encode(), entry[_RIGHTS]["mac"].encode()):
        raise ReplyRefused("approver_rights_not_valid")
    return frozenset(entry[_RIGHTS]["may"])


def _stated_rights(entry: _Entry) -> Rights | None:
    return frozenset(entry[_RIGHTS]["may"]) if _RIGHTS in entry else None


#: Reasons that the commands explain.
NOT_CONFIRMED = "approver_rights_not_confirmed"
HAD_RIGHTS = "approver_had_rights_before"
NOBODY_WITH_EVERY_RIGHT = "nobody_left_with_every_right"
NOT_WRITABLE = "approver_file_not_writable"


def _require_can_give(giver: Rights, given: Iterable[str]) -> None:
    if lacking := missing(giver, [REGISTER_OTHERS]):
        raise refusal(lacking)
    if lacking := missing(giver, given):
        raise ReplyRefused(*(f"cannot_give:{right}" for right in lacking))


def _require_known(may: Collection[str]) -> None:
    if not KNOWN_RIGHTS.issuperset(may):
        raise ReplyRefused("unknown_right")


def _of_the_first(may: Collection[str]) -> Rights:
    """Every right. Fewer cannot be asked for: nobody could give the missing ones later."""
    if may and missing(may, ALL_RIGHTS):
        raise ReplyRefused("first_approver_gets_every_right")
    return ALL_RIGHTS


def _require_every_right(entries: dict[str, _Entry]) -> None:
    """One entry has all of them; otherwise nobody could give the missing ones any more, and only
    deleting the file would help. An unconfirmed entry does not count. Without the other
    approvers' keys it cannot be seen whether their entries were altered."""
    stated = [_stated_rights(entry) or NO_RIGHTS for entry in entries.values()]
    if all(missing(rights, ALL_RIGHTS) for rights in stated):
        raise ReplyRefused(NOBODY_WITH_EVERY_RIGHT)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class RightsChange:
    """For the audit trail: who changed what for whom."""

    action: str
    approver_id: str
    by: str
    may: Rights = NO_RIGHTS
    before: Rights = NO_RIGHTS
    #: Fingerprint of the entry's key: the same id can stand in several files.
    key: str = ""
    #: ``False``: noted a second time, because the file could not be saved.
    stored: bool = True


def _not_recorded(change: RightsChange) -> None:
    log.warning("not in the audit trail: %s", change.action)


def _not_known(approver_id: str, _key: str) -> bool:
    log.warning("not looked up in the audit trail: earlier rights of %s", approver_id)
    return False


def _version_of(head: _Entry) -> int:
    version = head.get(_VERSION, 1)
    if type(version) is not int or version < 1:
        raise ValueError("not a version")
    if version > FILE_VERSION:
        raise ReplyRefused("approver_file_from_newer_version")
    return version


def _fingerprint(entry: _Entry) -> str:
    return hashlib.sha256(f"{entry['salt']}{entry['check']}".encode()).hexdigest()[:16]


class ApproverFile:
    """Whoever can write this file can register an approver. That is why registering is audited,
    a second approver needs an existing one, and the fingerprint is shown at every approval.
    ``note`` gets every change of approvers and rights before it is stored; if it fails, nothing
    is stored; if the file cannot be saved, it gets the change again as not ``stored``.
    ``had_rights`` tells from these records whether the entry with this approver id and key
    fingerprint had rights before."""

    def __init__(
        self,
        path: Path,
        note: Callable[[RightsChange], None] = _not_recorded,
        had_rights: Callable[[str, str], bool] = _not_known,
    ) -> None:
        self.path = path
        self._note = note
        self._had_rights = had_rights

    def _read(self) -> tuple[_Entry, dict[str, _Entry]]:
        """The keys of the file itself, and the approvers."""
        if not self.path.exists():
            return {}, {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            head = {name: raw for name, raw in data.items() if name.startswith(_FILE_KEY)}
            known = _entry if _version_of(head) > 1 else lambda raw: _entry(_of_version_1(raw))
            return head, {name: known(raw) for name, raw in data.items() if name not in head}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            raise ReplyRefused("approver_file_unreadable") from None

    def _load(self) -> dict[str, _Entry]:
        return self._read()[1]

    def _save(self, entries: dict[str, _Entry]) -> None:
        """All or nothing: an interrupted write leaves the old file."""
        whole = {**self._read()[0], _VERSION: FILE_VERSION, **entries}
        draft = self.path.with_name(f"{self.path.name}.{secrets.token_hex(4)}.tmp")
        try:
            with draft.open("w", encoding="utf-8") as file:
                file.write(json.dumps(whole, indent=2) + "\n")
                file.flush()
                os.fsync(file.fileno())
            draft.replace(self.path)
        finally:
            draft.unlink(missing_ok=True)

    def _lock(self) -> sqlite3.Connection:
        """One process at a time changes the file. SQLite's own lock on a file beside it: it waits
        five seconds and ends with the process, so nothing is left behind after a crash."""
        beside = self.path.with_name(f"{self.path.name}.lock")
        try:
            conn = sqlite3.connect(beside, timeout=5, isolation_level=None)
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.Error:
                conn.close()
                raise
        except sqlite3.Error:
            raise ReplyRefused(NOT_WRITABLE) from None
        return conn

    @contextmanager
    def _changing(self) -> Iterator[dict[str, _Entry]]:
        """The entries, while no other process changes them."""
        with closing(self._lock()):
            yield self._load()

    def is_empty(self) -> bool:
        return not self._load()

    def stated(self) -> dict[str, Rights | None]:
        """What the file says, without a proof: only to tell people. ``None``: not confirmed."""
        return {name: _stated_rights(entry) for name, entry in self._load().items()}

    def rights_of(self, approver: HasKey) -> Rights:
        """What the file gives them now, proven with their key. What the object says of itself
        does not count."""
        entry = self._load().get(approver.approver_id)
        if entry is None:
            raise ReplyRefused("approver_not_registered")
        return _proven_rights(approver.approver_id, entry, approver.sign)

    def require(self, approver: HasKey, needed: Iterable[str]) -> None:
        if lacking := missing(self.rights_of(approver), needed):
            raise refusal(lacking)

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

    def register(
        self,
        approver_id: str,
        passphrase: str,
        by: PersonApprover | None = None,
        may: Collection[str] = NO_RIGHTS,
    ) -> str:
        """Add an approver; from the second on, an existing one (``by``) must vouch for them and
        gives them ``may``. The first one gets every right. Returns the fingerprint."""
        with self._changing():
            entries = self.require_new(approver_id, passphrase, by)
            _require_known(may)
            if entries and by is not None:
                _require_can_give(self.rights_of(by), may)
            rights = frozenset(may) if entries else _of_the_first(may)
            voucher = by.approver_id if by else "first_approver"
            salt = secrets.token_bytes(16)
            key, check = _derive(passphrase, salt, _COST)
            entry = {
                "salt": salt.hex(),
                "check": check,
                "scrypt": _COST,
                "registered_at": _now(),
                "registered_by": voucher,
            }
            change = RightsChange(
                "approver_registration", approver_id, voucher, rights, key=_fingerprint(entry)
            )
            self._give(entries, entry, change, partial(_mac, key))
            return _fingerprint(entry)

    def _give(
        self, entries: dict[str, _Entry], entry: _Entry, change: RightsChange, sign: Sign
    ) -> None:
        """Store the entry with exactly the rights of ``change``."""
        rights = {"may": sorted(change.may), "by": change.by, "at": _now()}
        sealed = _sealed(change.approver_id, {**entry, _RIGHTS: rights}, sign)
        self._store({**entries, change.approver_id: sealed}, change)

    def _store(self, entries: dict[str, _Entry], change: RightsChange) -> None:
        _require_every_right(entries)
        self._note(change)
        try:
            self._save(entries)
        except OSError:  # read-only, or open in another program
            self._take_back(change)
            raise ReplyRefused(NOT_WRITABLE) from None
        except ReplyRefused:  # it could not be read a second time
            self._take_back(change)
            raise

    def _take_back(self, change: RightsChange) -> None:
        """Otherwise the next ``confirm_rights`` would find rights that nobody ever had."""
        try:
            self._note(replace(change, stored=False))
        except Exception as exc:  # noqa: BLE001 - the answer is that nothing was stored
            log.error("the audit trail says a change was made that was not: %s", type(exc).__name__)

    def change_rights(
        self, approver_id: str, passphrase: str, may: Collection[str], by: PersonApprover
    ) -> None:
        """This approver has exactly ``may`` from now on. ``by`` needs what is new in it, and all
        of it for an entry without rights. Both passphrases are needed: only the approver's own
        key can sign their rights."""
        _require_known(may)
        with self._changing() as entries:
            entry, key = self._authenticated(approver_id, passphrase)
            sign = partial(_mac, key)
            before = _proven_rights(approver_id, entry, sign) if _RIGHTS in entry else NO_RIGHTS
            _require_can_give(self.rights_of(by), missing(before, may))
            change = RightsChange(
                "approver_rights_change",
                approver_id,
                by.approver_id,
                frozenset(may),
                before,
                key=_fingerprint(entry),
            )
            self._give(entries, entry, change, sign)

    def confirm_rights(self, approver_id: str, passphrase: str, may: Collection[str]) -> None:
        """Once for an entry of version 1, which allowed everything: the person says what of it
        they keep."""
        _require_known(may)
        with self._changing() as entries:
            entry, key = self._authenticated(approver_id, passphrase)
            if _RIGHTS in entry:
                raise ReplyRefused("rights_already_confirmed")
            if self._had_rights(
                approver_id, _fingerprint(entry)
            ):  # somebody deleted them; an old entry had none
                raise ReplyRefused(HAD_RIGHTS)
            if not may:
                raise ReplyRefused("rights_not_named")
            change = RightsChange(
                "approver_rights_confirmed",
                approver_id,
                approver_id,
                frozenset(may),
                key=_fingerprint(entry),
            )
            self._give(entries, entry, change, partial(_mac, key))

    def unregister(self, approver_id: str, by: PersonApprover) -> None:
        """Without the person: this is also how to take rights away from somebody absent."""
        with self._changing() as entries:
            _require_can_give(self.rights_of(by), NO_RIGHTS)
            if approver_id not in entries:
                raise ReplyRefused("approver_not_registered")
            gone = entries.pop(approver_id)
            before = (_stated_rights(gone) or NO_RIGHTS) & KNOWN_RIGHTS
            change = RightsChange(
                "approver_removal",
                approver_id,
                by.approver_id,
                before=before,
                key=_fingerprint(gone),
            )
            self._store(entries, change)

    def _authenticated(self, approver_id: str, passphrase: str) -> tuple[_Entry, bytes]:
        """The same answer for an unknown approver and a wrong passphrase."""
        unknown = {"salt": "00" * 16, "check": "", "registered_at": "", "scrypt": _COST}
        entry = self._load().get(approver_id, unknown)
        key, check = _derive(passphrase, bytes.fromhex(entry["salt"]), entry["scrypt"])
        if not hmac.compare_digest(check, entry["check"]):
            raise ReplyRefused("approver_not_authenticated")
        return entry, key

    def unlock(
        self,
        approver_id: str,
        passphrase: str,
        note_renewal: Callable[[str, str], None] = lambda _old, _new: None,
    ) -> PersonApprover:
        """``note_renewal`` gets both fingerprints before a stronger entry is stored; if it fails,
        the old entry stays. Refused if the rights are not confirmed or were changed by hand."""
        entry, key = self._authenticated(approver_id, passphrase)
        _proven_rights(approver_id, entry, partial(_mac, key))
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
            entry = _sealed(approver_id, entry, partial(_mac, key))
            with closing(self._lock()):
                entries = self._load()  # again: somebody may have registered meanwhile
                if entries.get(approver_id) != old:
                    return None
                note(_fingerprint(entry))  # before the file: no renewal that nobody can trace
                self._save({**entries, approver_id: entry})
        except (OSError, MemoryError, ValueError, sqlite3.Error, ReplyRefused, AuditError) as exc:
            log.warning("the approver's entry was not renewed: %s", type(exc).__name__)
            return None
        return entry, key
