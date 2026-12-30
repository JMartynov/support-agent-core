"""``saf-cli case ...``: tickets that need a person, from their first sight until they are settled.

``update`` is for a scheduler: it stores what ``saf-cli health`` finds, closes what is settled and
tells a person about new cases, if ``human_cases.tell_by`` says how. ``take`` records who looks at a
case. ``close`` ends a case that only a run knew; every other case ends when its command from the
list was used. ``take`` and ``close`` need an interactive terminal.

Exit codes: 0 done and no case is open, 1 a case is open or the command was refused, 2 usage or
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
from ..reliability.audit_trail import AuditTrailWriter
from ..reliability.health import Look, NotCheckedError, look, place_of
from ..reliability.ledger import utc_clock
from ..replies.approvers import _APPROVER_ID
from ..replies.console import Console, UsageError, identity
from ..replies.models import ReplyRefused
from .config import HumanCasesConfig, load_human_cases_config
from .store import MOST_ATTEMPTS, Case, CaseStore, NewCase
from .tell import WAYS, tell

DECISION_TYPE = "human_case"


@dataclass
class _Desk:
    path: Path
    config: SafConfig
    settings: HumanCasesConfig
    store: CaseStore
    audit: AuditTrailWriter

    def record(self, action: str, case: Case, staff_id: str) -> None:
        ids = {"case_id": case.case_id, "ticket_id": case.ticket_id, "taken_by": staff_id}
        said = {"action": action, "case_reason": case.reason}
        self.audit.append(self.store.tenant_id, DECISION_TYPE, {**ids, **said})

    def may_write(self) -> bool:
        """An administrator who switches the AI off expects no note from this program."""
        switch, tenant = OrgKillSwitch.from_config(self.config), self.store.tenant_id
        if switch is not None:
            return switch.is_ai_enabled(tenant)
        return load_core_settings(self.config).kill_switch.ai_enabled(tenant)


def _desk(path: Path) -> _Desk:
    config = load_config(path)
    settings = load_human_cases_config(config)
    if not settings.enabled:
        raise ReplyRefused("human_cases_not_configured")
    auth, database = identity(config)
    if not database.is_file():
        raise UsageError("database not found")
    store = CaseStore(settings.database, auth.tenant_id)
    return _Desk(path, config, settings, store, AuditTrailWriter(init_db(database)))


def _commands(found: Look) -> dict[str, str]:
    return {item.id: item.settle_with for item in found.health.items}


def _update(desk: _Desk) -> tuple[dict[str, Any], int]:
    now = utc_clock()
    found = look(place_of(desk.path), now)
    listed = {item.id: item for item in found.health.items}
    asked = {case.case_id for case in desk.store.open_cases() if case.source == "run"}
    new = 0
    for item in listed.values():
        if item.id not in asked:
            case = NewCase(item.id, item.ticket_id, item.reason)
            new += desk.store.open(case, "check", now)
    # A case whose file cannot be read is not settled.
    settled = [] if found.unreadable else desk.store.close_settled(set(listed), now)
    desk.store.purge(desk.settings.retention_days, now)
    told = asyncio.run(_tell(desk, set(listed)))
    still_open = desk.store.open_cases()
    numbers = {"new": new, "settled": len(settled), "told": told, "open": len(still_open)}
    not_told = sum(case.notice != "TOLD" for case in still_open)
    report = {**numbers, "not_told": not_told, "unreadable": list(found.unreadable)}
    if found.unreadable:
        return report, 2
    return report, 1 if still_open else 0


async def _tell(desk: _Desk, listed: set[str]) -> int:
    way = WAYS.get(desk.settings.tell_by)
    waiting = [
        case
        for case in desk.store.open_cases()
        if case.ticket_id and case.case_id in listed and _is_waiting(case)
    ][: desk.settings.most_told_per_run]
    if way is None or not waiting or not desk.may_write():
        return 0
    adapter = load_configured_adapter(desk.config)
    try:
        return await tell(desk.store, way(adapter), waiting)
    finally:
        await adapter.aclose()


def _is_waiting(case: Case) -> bool:
    return case.notice == "SENDING" or (case.notice == "NONE" and case.attempts < MOST_ATTEMPTS)


def _list(desk: _Desk) -> list[dict[str, Any]]:
    commands = _commands(look(place_of(desk.path), utc_clock()))
    return [
        {**asdict(case), "settle_with": commands.get(case.case_id, "settled: run case update")}
        for case in desk.store.open_cases()
    ]


def _open_case(desk: _Desk, case_id: str) -> Case:
    case = desk.store.find(case_id)
    if case is None:
        raise ReplyRefused("no_open_case_with_this_id")
    return case


def _take(desk: _Desk, args: argparse.Namespace) -> None:
    case = _open_case(desk, args.case)
    if not desk.store.take(case.case_id, args.by, utc_clock()):
        raise ReplyRefused("somebody_has_taken_it_already")
    desk.record("case_taken", case, args.by)


def _close(desk: _Desk, args: argparse.Namespace) -> None:
    case = _open_case(desk, args.case)
    if case.source == "check":
        raise ReplyRefused("use_the_command_of_the_list_it_closes_the_case")
    if desk.store.close(case.case_id, utc_clock()):
        desk.record("case_closed", case, args.by)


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
        console.write(json.dumps(_list(desk), indent=2))
        return 0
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


def _failed(code: int, **why: Any) -> int:
    print(json.dumps({"ok": False, **why}), file=sys.stderr)
    return code
