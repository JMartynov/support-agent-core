"""``saf-cli change ...``: the approver's side of ticket changes (issue #102).

``approve`` and ``resolve`` need a person: an interactive terminal and the passphrase of an approver
(registered with ``saf-cli reply register`` or ``saf-cli change register``). There is no option to
pass the passphrase and no "yes" flag. ``check`` only looks. ``cancel`` changes no ticket.

Exit codes: 0 done, 1 refused or not (provably) changed, 2 usage or configuration error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any, NoReturn

from saf_adapter_sdk import AdapterError, AdapterRegistryError
from saf_storage_sqlite import init_db

from ..config import SafConfig, load_config, load_configured_adapter
from ..llm_router.kill_switch import OrgKillSwitch
from ..reliability.audit_trail import AuditTrailWriter
from ..reliability.ledger import ExecutionLedger, InProgressError, utc_clock
from ..replies.approvers import ApproverFile, PersonApprover
from ..replies.cli import (
    ApproverDesk,
    Console,
    UsageError,
    identity,
    register,
    same_settings,
    show,
    unlock,
)
from ..replies.models import ReplyRefused
from .applier import ChangeApplier
from .config import ChangesConfig, load_changes_config
from .models import ChangeDraft, ChangeState
from .screen import review_lines
from .store import DECISION_TYPE, ChangeRecords, ChangeStore

_DONE = (ChangeState.APPLIED, ChangeState.CANCELLED)
_NEED_THE_FEATURE = ("register", "approve")
_NEXT = {
    ChangeState.UNKNOWN: "Do not change it by hand. Run 'saf-cli change check' in a minute.",
    ChangeState.AMBIGUOUS: "Look at the ticket, then run 'saf-cli change resolve'.",
}


def build_applier(
    config: SafConfig, changes: ChangesConfig, recheck: Callable[[], None] = lambda: None
) -> ChangeApplier:
    auth, database = identity(config)
    db = init_db(database)
    store = ChangeStore(changes.database, changes.retention_days)
    records = ChangeRecords(store, AuditTrailWriter(db), auth.tenant_id, utc_clock)
    switch = OrgKillSwitch.from_config(config)
    adapter = load_configured_adapter(config)
    ledger = ExecutionLedger(db)
    return ChangeApplier(adapter, auth, switch, records, ledger, changes, recheck)


def summary(draft: ChangeDraft) -> dict[str, Any]:
    fields = {
        "change_id": draft.change_id,
        "ticket_id": draft.ticket_id,
        "fields": draft.fields,
        "state": str(draft.state),
        "reason": draft.reason,
        "expires_at": draft.expires_at.isoformat(timespec="seconds"),
        "next_step": _NEXT.get(draft.state),
    }
    return {name: value for name, value in fields.items() if value is not None}


class _Commands:
    def __init__(self, config: SafConfig, args: argparse.Namespace, console: Console) -> None:
        self.config, self.args, self.console = config, args, console
        self.changes = load_changes_config(config)
        # An outcome that is open must be settled also after the feature was switched off.
        if not self.changes.enabled and args.command in _NEED_THE_FEATURE:
            raise ReplyRefused("ticket_changes_not_configured")
        self.desk = ApproverDesk(
            config, ApproverFile(self.changes.approver_file), console, DECISION_TYPE
        )

    def run(self) -> int:
        if self.args.command == "register":
            return register(self.desk, self.args.approver, self.args.by)
        return asyncio.run(self._with_applier())

    async def _with_applier(self) -> int:
        applier = build_applier(
            self.config, self.changes, partial(same_settings, self.args.config, self.config)
        )
        actions: dict[str, Callable[[ChangeApplier], Awaitable[int]]] = {
            "list": self._list,
            "approve": self._approve,
            "check": self._check,
            "resolve": self._resolve,
            "cancel": self._cancel,
        }
        try:
            return await actions[self.args.command](applier)
        finally:
            await applier.adapter.aclose()

    async def _list(self, applier: ChangeApplier) -> int:
        found = [summary(draft) for draft in applier.records.drafts(self.args.ticket)]
        self.console.write(json.dumps(found, indent=2))
        return 0

    async def _approve(self, applier: ChangeApplier) -> int:
        self.console.require_person()
        review = await applier.review(self.args.change_id)
        show(self.console, review_lines(review))
        self.console.require_width()
        approver = self._unlock("Passphrase to approve and change the ticket (empty to stop): ")
        approval = applier.approve(review, approver)
        return self._report(await applier.apply(approval.approval_id, approver))

    def _unlock(self, prompt: str) -> PersonApprover:
        return unlock(self.desk, self.args.approver, prompt)

    async def _check(self, applier: ChangeApplier) -> int:
        return self._report(await applier.check(self.args.change_id))

    async def _resolve(self, applier: ChangeApplier) -> int:
        self.console.require_person()
        approver = self._unlock("Passphrase to record the outcome: ")
        applied = self.args.outcome == "applied"
        applier.resolve(self.args.change_id, approver, applied=applied)
        return await self._check(applier)

    async def _cancel(self, applier: ChangeApplier) -> int:
        return self._report(applier.cancel(self.args.change_id))

    def _report(self, draft: ChangeDraft) -> int:
        self.console.write(json.dumps(summary(draft), indent=2))
        return 0 if draft.state in _DONE else 1


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def _parser() -> _Parser:
    parser = _Parser(prog="saf-cli change", description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    help_texts = {
        "register": "add an approver, also for customer replies (interactive)",
        "list": "show proposed and past changes, without names",
        "approve": "read one proposed change, approve it and make it (interactive)",
        "check": "look at a change whose outcome is open; never changes the ticket",
        "resolve": "record what the helpdesk shows for an AMBIGUOUS change (interactive)",
        "cancel": "withdraw a proposed change",
    }
    for name, text in help_texts.items():
        command = commands.add_parser(name, help=text)
        command.add_argument("--config", type=Path, help="saf.yaml (default: SAF_CONFIG)")
        if name in ("approve", "check", "resolve", "cancel"):
            command.add_argument("--change-id", required=True)
        if name in ("register", "approve", "resolve"):
            command.add_argument("--approver", required=True, help="opaque staff id")
        if name == "register":
            command.add_argument("--by", help="existing approver who vouches (from the second on)")
        if name == "list":
            command.add_argument("--ticket")
        if name == "resolve":
            command.add_argument("--outcome", required=True, choices=("applied", "not-applied"))
    return parser


def main(argv: Sequence[str], console: Console | None = None) -> int:
    """``argv`` starts with ``change`` (handed over by ``saf-cli``)."""
    try:
        args = _parser().parse_args(argv[1:])
        return _Commands(load_config(args.config), args, console or Console()).run()
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
    except ReplyRefused as exc:
        return _failed(1, refused=list(exc.reasons))
    except InProgressError:  # another process is making this change right now
        return _failed(1, refused=["in_progress"])
    except AdapterRegistryError as exc:  # names of settings and plugins only
        return _failed(2, error=str(exc))
    except AdapterError as exc:  # its message may hold ticket text: the class name only
        return _failed(2, error=type(exc).__name__)
    except UsageError as exc:
        return _failed(2, error=str(exc))


def _failed(code: int, **why: Any) -> int:
    print(json.dumps({"ok": False, **why}), file=sys.stderr)
    return code
