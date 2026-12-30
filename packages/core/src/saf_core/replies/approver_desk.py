"""Who may approve, for every approver's command: ``saf-cli reply``, ``change``, ``picture``
and ``kb`` share one file of approvers and these subcommands. Every change of the file through
them is recorded in the audit trail before it is made.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from saf_storage_sqlite import init_db

from ..config import SafConfig
from ..reliability.audit_trail import AuditTrailWriter
from .approvers import (
    HAD_RIGHTS,
    MIN_PASSPHRASE,
    NOBODY_WITH_EVERY_RIGHT,
    NOT_CONFIRMED,
    ApproverFile,
    PersonApprover,
    RightsChange,
)
from .console import Console, UsageError, identity
from .models import ReplyRefused
from .rights import ALL_RIGHTS, KNOWN_RIGHTS, Rights, missing, refusal
from .screen import approver_line, printable

_EVERYTHING = "all"
#: So that a record of an approver without rights differs from one of a version without rights.
_NOTHING = "may:nothing"
_RIGHTS_RECORDED = """
SELECT 1 FROM audit_trail_decisions
WHERE json_extract(decision_json, '$.reasons[0]') = :who
  AND json_extract(decision_json, '$.action') IN
    ('approver_registration', 'approver_rights_change', 'approver_rights_confirmed')
  AND json_extract(decision_json, '$.reasons[1]') LIKE 'may:%'
LIMIT 1
"""
_HELP = {
    "register": "add an approver, for replies, ticket changes, pictures and articles (interactive)",
    "rights": "replace what an approver may do; both persons are needed (interactive)",
    "confirm-rights": "keep an entry from before the rights existed (interactive)",
    "unregister": "remove an approver (interactive)",
    "approvers": "show who is registered and what the file says they may do",
}
COMMANDS = frozenset(_HELP)


@dataclass(frozen=True)
class ApproverDesk:
    """Where approvers register and unlock their key, and how that is recorded."""

    config: SafConfig
    path: Path
    console: Console
    decision_type: str  # of the audit records
    approvers: ApproverFile = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "approvers", ApproverFile(self.path, self._note, self._had_rights))

    def _note(self, change: RightsChange) -> None:
        """Before the file: a change nobody can trace must not exist."""
        reasons = [
            f"approver:{change.approver_id}",
            *([f"may:{right}" for right in sorted(change.may)] or [_NOTHING]),
            *(f"before:{right}" for right in sorted(change.before)),
        ]
        self.record({"action": change.action, "reasons": reasons, "approved_by": change.by})

    def _had_rights(self, approver_id: str) -> bool:
        """From the records of ``_note``. Of every tenant: they can share the approver file."""
        conn = init_db(identity(self.config)[1]).connect()
        try:
            row = conn.execute(_RIGHTS_RECORDED, {"who": f"approver:{approver_id}"}).fetchone()
        finally:
            conn.close()
        return row is not None

    def record(self, fields: dict[str, Any]) -> None:
        auth, database = identity(self.config)
        AuditTrailWriter(init_db(database)).append(auth.tenant_id, self.decision_type, fields)

    def require_stated(self, who: str, needed: Collection[str]) -> None:
        """Tells early that this person may not, and who may. It only reads the file, so it
        can refuse but never allow: the signed rights are checked after the passphrase. An
        unknown name gets no other answer here than a wrong passphrase later."""
        stated = self.approvers.stated()
        if who not in stated:
            return
        rights = stated[who]
        if rights is None:
            self.console.write(_how_to_confirm(who))
            raise ReplyRefused(NOT_CONFIRMED)
        if lacking := missing(rights, needed):
            able = [name for name, has in stated.items() if has and not missing(has, needed)]
            self.console.write("\n".join(_who_may(who, lacking, able)))
            raise refusal(lacking)


def _who_may(who: str, lacking: Collection[str], able: Collection[str]) -> list[str]:
    names = ", ".join(printable(name) for name in able)
    others = f"These approvers may: {names}." if able else "No registered approver may."
    return [
        "",
        f"{who} may not approve this. Missing: {', '.join(lacking)}.",
        f"{others} (As the approver file says.)",
    ]


def _how_to_confirm(who: str) -> str:
    return (
        f"The entry of {who} states no rights, so it allows nothing. If it is from before the "
        "rights existed, confirm it once and name what this person needs: "
        f"confirm-rights --approver {who} --may RIGHT. If it had rights before, ask another "
        "approver to give them again."
    )


def _explained(who: str) -> dict[str, str]:
    return {
        HAD_RIGHTS: f"The audit trail says that {who} had rights before, so this is no old entry. "
        f"Ask another approver: rights --approver {who} --by ANOTHER_APPROVER --may RIGHT",
        NOBODY_WITH_EVERY_RIGHT: "At least one approver must have every right (--may all), so "
        "that no right is lost for this installation. Nobody would have. Nothing was changed.",
    }


def unlock(desk: ApproverDesk, who: str, prompt: str) -> PersonApprover:
    """A renewed key is recorded."""
    passphrase = _passphrase(desk, prompt)

    def note_renewal(old: str, new: str) -> None:
        reasons = [f"approver:{who}", f"key_before:{old}", f"key_after:{new}"]
        desk.record({"action": "approver_key_renewal", "reasons": reasons, "approved_by": who})

    try:
        approver = desk.approvers.unlock(who, passphrase, note_renewal)
    except ReplyRefused as exc:
        if NOT_CONFIRMED in exc.reasons:
            desk.console.write(_how_to_confirm(who))
        raise
    desk.console.write(approver_line(approver))
    return approver


def _passphrase(desk: ApproverDesk, prompt: str) -> str:
    passphrase = desk.console.passphrase(prompt)
    if not passphrase:
        raise ReplyRefused("not_approved")
    return passphrase


def _voucher(desk: ApproverDesk, by: str | None) -> PersonApprover:
    if not by:
        raise ReplyRefused("existing_approver_needed")
    return unlock(desk, by, f"Passphrase of {by}, who vouches: ")


def _named(args: argparse.Namespace) -> Rights:
    given = frozenset(args.may or ())
    if unknown := given - KNOWN_RIGHTS - {_EVERYTHING}:
        known = ", ".join(sorted(KNOWN_RIGHTS))
        raise UsageError(f"unknown right {sorted(unknown)[0]!r}; known: {_EVERYTHING}, {known}")
    return ALL_RIGHTS if _EVERYTHING in given else given


def register(desk: ApproverDesk, args: argparse.Namespace) -> int:
    """``args.approver``: the new approver; ``args.by``: the existing one who vouches."""
    name, may, console = args.approver, _named(args), desk.console
    voucher = None if desk.approvers.is_empty() else _voucher(desk, args.by)
    first = console.passphrase(f"New passphrase ({MIN_PASSPHRASE}+ characters): ")
    if console.passphrase("Repeat the passphrase: ") != first:
        raise ReplyRefused("passphrases_differ")
    fingerprint = desk.approvers.register(name, first, voucher, may)
    return _told(desk, name, key=fingerprint)


def _change(desk: ApproverDesk, args: argparse.Namespace) -> int:
    """The person is needed too: only their own key can sign their rights."""
    may, who = _named(args), args.approver
    by = _voucher(desk, args.by)
    passphrase = _passphrase(desk, f"Passphrase of {who}, whose rights change: ")
    desk.approvers.change_rights(who, passphrase, may, by)
    return _told(desk, who)


def _confirm(desk: ApproverDesk, args: argparse.Namespace) -> int:
    who, may = args.approver, _named(args)
    desk.console.write(f"{who} will have: {', '.join(sorted(may)) or 'nothing'}")
    passphrase = _passphrase(desk, "Your passphrase to confirm (empty to stop): ")
    desk.approvers.confirm_rights(who, passphrase, may)
    return _told(desk, who)


def _unregister(desk: ApproverDesk, args: argparse.Namespace) -> int:
    desk.approvers.unregister(args.approver, _voucher(desk, args.by))
    desk.console.write(json.dumps({"ok": True, "removed": args.approver}))
    return 0


def _list(desk: ApproverDesk, _: argparse.Namespace) -> int:
    stated = desk.approvers.stated()
    rows = [
        {"approver": name, "confirmed": rights is not None, "may": sorted(rights or ())}
        for name, rights in stated.items()
    ]
    desk.console.write(json.dumps(rows, indent=2))
    return 0


def _told(desk: ApproverDesk, name: str, **more: str) -> int:
    may = sorted(desk.approvers.stated()[name] or ())
    desk.console.write(json.dumps({"ok": True, "approver": name, **more, "may": may}))
    return 0


_ACTIONS: dict[str, Callable[[ApproverDesk, argparse.Namespace], int]] = {
    "register": register,
    "rights": _change,
    "confirm-rights": _confirm,
    "unregister": _unregister,
    "approvers": _list,
}


def run(desk: ApproverDesk, args: argparse.Namespace) -> int:
    if args.command != "approvers":
        desk.console.require_person()
    try:
        return _ACTIONS[args.command](desk, args)
    except ReplyRefused as exc:
        for reason, text in _explained(getattr(args, "approver", "")).items():
            if reason in exc.reasons:
                desk.console.write(text)
        raise


def add_commands(commands: argparse._SubParsersAction[Any]) -> None:
    for name, text in _HELP.items():
        command = commands.add_parser(name, help=text)
        command.add_argument("--config", type=Path, help="saf.yaml (default: SAF_CONFIG)")
        if name == "approvers":
            continue
        command.add_argument("--approver", required=True, help="opaque staff id")
        if name != "confirm-rights":
            command.add_argument("--by", help="who vouches; needs register_others")
        if name != "unregister":
            command.add_argument(
                "--may", action="append", metavar="RIGHT", help="repeat it for each right, or 'all'"
            )
