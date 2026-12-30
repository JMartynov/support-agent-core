"""``saf-cli case ...``: tickets that need a person, from their first sight until they are settled.

``update`` is for a scheduler: it stores what ``saf-cli health`` finds, closes what is settled and
tells a person about new cases, if ``human_cases.tell_by`` says how. ``take`` records who looks at a
case. ``close`` ends a case that only a run knew, or a run without an end that is too old for
health; every other case ends when its command from the list was used. ``take`` and ``close`` need
an interactive terminal.

Exit codes: 0 done, 1 health has a problem, a case is open or the command was refused, 2 usage or
configuration error, or the check failed in part: then no case is closed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from saf_adapter_sdk import AdapterRegistryError
from saf_storage_sqlite import init_db

from ..config import SafConfig, load_config, load_configured_adapter, load_core_settings
from ..llm_router.kill_switch import OrgKillSwitch
from ..reliability.audit_trail import AuditTrailWriter, AuditZeroPIIViolationError
from ..reliability.health import Health, NotCheckedError, look, place_of
from ..reliability.ledger import utc_clock
from ..replies.approvers import _APPROVER_ID
from ..replies.config import load_replies_config
from ..replies.console import Console, UsageError, identity
from ..replies.models import ReplyRefused
from ..replies.store import ReplyStore
from .config import HumanCasesConfig, load_human_cases_config
from .store import MOST_ATTEMPTS, Case, CaseStore, NewCase
from .tell import WAYS, tell

DECISION_TYPE = "human_case"
#: A write that is being done or looked for at this moment settles by itself.
SETTLES_ITSELF_MIN = 5
_EXPIRED = "too old for health: look at the ticket, then saf-cli case close"
_NOT_CHECKED = "not checked: a file cannot be read"


@dataclass
class _Desk:
    path: Path
    config: SafConfig
    settings: HumanCasesConfig
    store: CaseStore
    database: Path

    def record(self, action: str, case: Case, staff_id: str) -> None:
        ids = {"case_id": case.case_id, "ticket_id": case.ticket_id, "taken_by": staff_id}
        said = {"action": action, "case_reason": case.reason}
        audit = AuditTrailWriter(init_db(self.database))
        try:
            audit.append(self.store.tenant_id, DECISION_TYPE, {**ids, **said})
        except AuditZeroPIIViolationError:  # for example an id that looks like a card number
            raise ReplyRefused("by_must_be_an_opaque_staff_id") from None

    def may_write(self) -> bool:
        """An administrator who switches the AI off expects no note from this program."""
        switch, tenant = OrgKillSwitch.from_config(self.config), self.store.tenant_id
        if switch is not None:
            return switch.is_ai_enabled(tenant)
        return load_core_settings(self.config).kill_switch.ai_enabled(tenant)

    def replies(self) -> ReplyStore | None:
        """Prepared replies must survive our note. Without a file none was ever prepared."""
        replies = load_replies_config(self.config)
        if not replies.enabled or not replies.database.is_file():
            return None
        return ReplyStore(replies.database, replies.retention_days)


def _desk(path: Path) -> _Desk:
    config = load_config(path)
    settings = load_human_cases_config(config)
    if not settings.enabled:
        raise ReplyRefused("human_cases_not_configured")
    auth, database = identity(config)
    if not database.is_file():
        raise UsageError("database not found")
    return _Desk(path, config, settings, CaseStore(settings.database, auth.tenant_id), database)


def _update(desk: _Desk) -> tuple[dict[str, Any], int]:
    now = utc_clock()
    found = look(place_of(desk.path), now)
    health = found.health
    items = [item for item in health.items if item.id not in health.asked]
    cases = [NewCase(item.id, item.ticket_id, item.reason) for item in items]
    new = sum(desk.store.open(case, "check", now) for case in cases)
    # A case whose file cannot be read is not settled, and neither is one that only got too old.
    known = {case.case_id for case in cases} | health.expired
    settled = [] if found.unreadable else desk.store.close_settled(known, now)
    desk.store.purge(desk.settings.retention_days, now)
    told = asyncio.run(_tell(desk, _to_tell(health)))
    still_open = desk.store.open_cases()
    reached = {case.ticket_id for case in still_open if case.notice == "TOLD"}
    report = {
        "new": new,
        "settled": len(settled),
        "told": told,
        "open": len(still_open),
        "not_told": sum(not c.ticket_id or c.ticket_id not in reached for c in still_open),
        "problems": health.problems,
        "unreadable": list(found.unreadable),
    }
    if found.unreadable:
        return report, 2
    return report, 1 if still_open or health.problems else 0


def _to_tell(health: Health) -> set[str]:
    return {
        item.id
        for item in health.items
        if not item.reason.startswith("unclear_") or item.age_min >= SETTLES_ITSELF_MIN
    }


async def _tell(desk: _Desk, listed: set[str]) -> int:
    way = WAYS.get(desk.settings.tell_by)
    waiting = [
        case
        for case in desk.store.open_cases()
        if case.ticket_id and case.case_id in listed and _is_waiting(case)
    ]
    if way is None or not waiting or not desk.may_write():
        return 0
    adapter = load_configured_adapter(desk.config)
    try:
        chosen = way(adapter, desk.store.tenant_id, desk.replies())
        return await tell(desk.store, chosen, waiting, desk.settings.most_told_per_run)
    finally:
        await adapter.aclose()


def _is_waiting(case: Case) -> bool:
    return case.notice == "SENDING" or (case.notice == "NONE" and case.attempts < MOST_ATTEMPTS)


def _list(desk: _Desk) -> tuple[list[dict[str, Any]], int]:
    found = look(place_of(desk.path), utc_clock())
    commands = {item.id: item.settle_with for item in found.health.items}
    commands |= dict.fromkeys(found.health.expired, _EXPIRED)
    other = _NOT_CHECKED if found.unreadable else "settled: run saf-cli case update"
    shown = [
        {**asdict(case), "settle_with": commands.get(case.case_id, other)}
        for case in desk.store.open_cases()
    ]
    return shown, 2 if found.unreadable else 0


def _open_case(desk: _Desk, case_id: str) -> Case:
    case = desk.store.find(case_id)
    if case is None:
        raise ReplyRefused("no_open_case_with_this_id")
    return case


def _take(desk: _Desk, args: argparse.Namespace) -> None:
    """The record comes first, so that nothing is taken or closed without a trace."""
    case = _open_case(desk, args.case)
    if case.taken_by is not None:
        raise ReplyRefused("somebody_has_taken_it_already")
    desk.record("case_taken", case, args.by)
    if not desk.store.take(case.case_id, args.by, utc_clock()):
        desk.record("case_not_taken", case, args.by)
        raise ReplyRefused("somebody_has_taken_it_already")


def _close(desk: _Desk, args: argparse.Namespace) -> None:
    case = _open_case(desk, args.case)
    if case.source == "check":
        expired = look(place_of(desk.path), utc_clock()).health.expired
        if case.case_id not in expired:
            raise ReplyRefused("use_the_command_of_the_list_it_closes_the_case")
    desk.record("case_closed", case, args.by)
    desk.store.close(case.case_id, utc_clock())


def _run(args: argparse.Namespace, console: Console) -> int:
    if args.command in ("take", "close"):
        console.require_person()
        if not _APPROVER_ID.fullmatch(args.by):
            raise ReplyRefused("by_must_be_an_opaque_staff_id")
    desk = _desk(args.config)
    if args.command == "update":
        report, code = _update(desk)
        console.write(json.dumps(report, sort_keys=True))
        return code
    if args.command == "list":
        shown, code = _list(desk)
        console.write(json.dumps(shown, indent=2))
        return code
    (_take if args.command == "take" else _close)(desk, args)
    console.write(json.dumps({"ok": True, "case": args.case}))
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="saf-cli case", description=(__doc__ or "").split("\n")[0]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    known = {
        "update": "for a scheduler: store new cases, close settled ones, tell a person",
        "list": "the open cases, each with the command that settles it",
        "take": "record that you look at a case (interactive)",
        "close": "end a case that only a run knew (interactive)",
    }
    for name, text in known.items():
        command = commands.add_parser(name, help=text)
        command.add_argument("--config", type=Path, required=True, help="saf.yaml")
        if name in ("take", "close"):
            command.add_argument("--case", required=True, help="case_id from the list")
            command.add_argument("--by", required=True, help="opaque staff id, no name")
    return parser


def main(argv: Sequence[str], console: Console | None = None) -> int:
    """``argv`` starts with ``case`` (handed over by ``saf-cli``)."""
    try:
        return _run(_parser().parse_args(argv[1:]), console or Console())
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    except ReplyRefused as exc:
        return _failed(1, refused=list(exc.reasons))
    except (AdapterRegistryError, UsageError, NotCheckedError) as exc:
        return _failed(2, error=str(exc))
    except sqlite3.Error:
        return _failed(2, error="a database is locked or cannot be read; try again")
    except Exception as exc:  # noqa: BLE001 - exit code 1 would mean "a case is open"
        return _failed(2, error=type(exc).__name__)


def _failed(code: int, **why: Any) -> int:
    print(json.dumps({"ok": False, **why}), file=sys.stderr)
    return code
