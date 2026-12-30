"""``saf-cli audit verify --tenant <tenant_id> --db <path>``.

Prints one JSON report (IDs and counts only) and exits 0 when the tenant's hash chain is intact
and no stored record holds raw PII, 1 on a violation (with the first broken ``decision_id``,
i.e. the ``seq`` of the entry), 2 on a usage error, a missing database or a tenant without any
audit entries.

Without ``--expected-head`` / ``--expected-count`` a deleted tail (the newest entries removed)
is NOT detected: the remaining chain still verifies. Save the head hash and count
(query in docs/runbook.md, section 3) outside the database, e.g. with each backup or export, and
pass them here to detect truncation.

``saf-cli audit show --tenant <tenant_id> --ticket <id> --db <path>`` prints the records of
one ticket, oldest first, with ``config_identity`` and ``run_details``: which program, rules,
prompt, model and articles led to an answer. "not recorded": the record is older, or it is about a
step that no model wrote, such as an approval, or it is the short record after a failed one. It
does not check the chain. Exit 0, or 1 when the ticket has no record.

Dead-letter queue (metadata only — Zero-PII):

- ``saf-cli dlq list --tenant <tenant_id> --db <path>`` prints a JSON list of dead-lettered runs
  (``run_id``, ``external_ticket_id``, ``error_code``, ``attempts``, ``created_at``); exit 0.
- ``saf-cli dlq replay --tenant <tenant_id> --run-id <id> --db <path>`` resets the failure
  counter of that ticket event (audited); the next delivery processes it again. Exit 0, or 1 when
  the run is not a DEAD_LETTER run of that tenant.

All exit 2 on a usage error or a database that is missing or cannot be read.

``saf-cli health --config saf.yaml``, or ``--tenant <tenant_id> --db <path>`` (``.health``): the
numbers, the tickets that need a person, and exit 1 when there is one.

Some command groups live with their packages; ``main`` hands them over unchanged:
``memory``/``gdpr`` (``saf_core.memory.cli``), ``kb`` (``saf_core.knowledge.review_queue_cli``) and
``evals`` (``saf_evals.cli``, loaded only when the ``saf-evals`` package is installed: the core
does not depend on it). ``reply`` (``saf_core.replies.cli``) approves and sends a
prepared customer reply. ``note`` (``.note_cli``) records that a chat note never
arrived, and what a person saw of the note of an automatic run.
``picture`` (``saf_core.picture_release.cli``) releases one picture of a ticket for Claude.
``spend`` (``saf_core.llm_router.spend_cli``) shows the money of the day for paid model calls.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from saf_storage_sqlite import Database

from ..gateway.dlq import DeadLetterQueue
from ..identity import recorded
from . import health
from .audit_trail import AuditTrailWriter, ChainAnchor


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="saf-cli", description="Support Agent Framework tools")
    groups = parser.add_subparsers(dest="group", required=True)
    audit = groups.add_parser("audit", help="audit trail commands")
    commands = audit.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("verify", help="verify a tenant's hash chain and Zero-PII")
    verify.add_argument("--tenant", required=True, help="tenant id")
    verify.add_argument("--db", required=True, type=Path, help="path of the SQLite database")
    verify.add_argument(
        "--expected-head",
        help="entry hash of the chain head saved earlier; must still be part of the chain",
    )
    verify.add_argument(
        "--expected-count", type=int, help="entry count saved earlier; the chain may not be shorter"
    )
    show = commands.add_parser(
        "show",
        help="the records of one ticket, with what led to them (not recorded: an older record, or "
        "a step that no model wrote)",
    )
    show.add_argument("--tenant", required=True, help="tenant id")
    show.add_argument("--ticket", required=True, help="ticket id in the helpdesk")
    show.add_argument("--db", required=True, type=Path, help="path of the SQLite database")
    _dlq_parser(groups)
    health.add_parser(groups)
    for name, text in _DELEGATED_HELP.items():  # listed in --help; parsed by their own module
        groups.add_parser(name, help=text)
    return parser


_DELEGATED_HELP = {
    "memory": "memory retention: purge-expired",
    "gdpr": "GDPR: delete-subject, dry run by default",
    "kb": "curated knowledge review queue: list, approve, reject, deprecate",
    "note": "notes with an open outcome: absent (chat), open and settle (automatic runs)",
    "case": "tickets that need a person: update (store and tell), list, take, close",
    "reply": "customer replies: list, approve, check, resolve",
    "change": "ticket changes: list, approve, check, resolve",
    "picture": "one picture of a ticket for Claude: release, list, withdraw",
    "spend": "money for paid model calls: today",
    "evals": "evals pyramid: run code / trajectory / judge / calibration tiers",
}


def _evals(argv: Sequence[str]) -> int:
    try:
        evals_cli = importlib.import_module("saf_evals.cli")
    except ImportError as exc:
        missing = isinstance(exc, ModuleNotFoundError) and exc.name == "saf_evals"
        error = (
            "saf-evals is not installed"
            if missing
            else f"saf-evals failed to import ({type(exc).__name__}: {exc.name or '?'})"
        )
        print(json.dumps({"ok": False, "error": error}), file=sys.stderr)
        return 2
    return int(evals_cli.main(argv))


#: Loaded only when its group is called.
_DELEGATED_MODULES = {
    "memory": "..memory.cli",
    "gdpr": "..memory.cli",
    "kb": "..knowledge.review_queue_cli",
    "note": ".note_cli",
    "case": "..human_cases.cli",
    "reply": "..replies.cli",
    "change": "..changes.cli",
    "picture": "..picture_release.cli",
    "spend": "..llm_router.spend_cli",
}


def _delegate(argv: Sequence[str]) -> int | None:
    """Run a command group in its own module; ``None`` for the groups parsed here."""
    group = argv[0] if argv else ""
    if group == "evals":
        return _evals(argv)
    module = _DELEGATED_MODULES.get(group)
    if module is None:
        return None
    return int(importlib.import_module(module, __package__).main(argv))


def _dlq_parser(groups: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    dlq = groups.add_parser("dlq", help="dead-letter queue commands (metadata only)")
    commands = dlq.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="list dead-lettered runs of a tenant")
    replay = commands.add_parser("replay", help="reset a dead-lettered event for reprocessing")
    replay.add_argument("--run-id", required=True, help="run_id of the DEAD_LETTER run")
    for command in (listing, replay):
        command.add_argument("--tenant", required=True, help="tenant id")
        command.add_argument("--db", required=True, type=Path, help="path of the SQLite database")


def _show(args: argparse.Namespace) -> int:
    records = AuditTrailWriter(Database(args.db)).records_of(str(args.tenant), str(args.ticket))
    if not records:
        print(json.dumps({"ok": False, "error": "no record of this ticket"}), file=sys.stderr)
        return 1
    print(json.dumps([{**r, **recorded(r)} for r in records], sort_keys=True))
    return 0


def _dlq(args: argparse.Namespace) -> int:
    queue = DeadLetterQueue(Database(args.db))
    tenant = str(args.tenant)
    if args.command == "list":
        print(json.dumps([e.as_dict() for e in queue.entries(tenant)], sort_keys=True))
        return 0
    entry = queue.replay(tenant, str(args.run_id))
    if entry is None:
        print(json.dumps({"ok": False, "error": "no dead-lettered run"}), file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, "replayed": entry.run_id}, sort_keys=True))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    delegated = _delegate(list(sys.argv[1:] if argv is None else argv))
    if delegated is not None:
        return delegated
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:  # argparse exits on --help / bad usage
        return int(exc.code or 0) if isinstance(exc.code, int) else 2
    if args.group == "health":  # finds its database itself, perhaps in saf.yaml
        return health.run(args)
    db_path: Path = args.db
    if not db_path.is_file():
        print(json.dumps({"ok": False, "error": "database not found"}), file=sys.stderr)
        return 2
    try:
        return _run(args)
    except sqlite3.Error as exc:  # not exit code 1, which says something about the records
        error = f"the database cannot be read: {type(exc).__name__}"
        print(json.dumps({"ok": False, "error": error}), file=sys.stderr)
        return 2


def _run(args: argparse.Namespace) -> int:
    if args.group == "dlq":
        return _dlq(args)
    return _show(args) if args.command == "show" else _verify(args)


def _verify(args: argparse.Namespace) -> int:
    # Read-only use: no migration, no WAL switch, the file is opened as it is.
    anchor = ChainAnchor(args.expected_head, args.expected_count)
    verdict = AuditTrailWriter(Database(args.db)).verify_chain(str(args.tenant), anchor)
    anchored = anchor != ChainAnchor()
    if verdict.entries == 0 and not anchored:  # a tenant-id typo must not pass as "verified"
        print(json.dumps({"ok": False, "error": "no audit entries for tenant"}), file=sys.stderr)
        return 2
    report = {
        "ok": verdict.ok,
        "tenant_id": verdict.tenant_id,
        "entries": verdict.entries,
        "chain_ok": verdict.chain_ok,
        "anchor_ok": verdict.anchor_ok,
        "first_broken_decision_id": verdict.first_broken_decision_id,
        "pii_violation_decision_ids": list(verdict.pii_violation_decision_ids),
    }
    print(json.dumps(report, sort_keys=True))
    return 0 if verdict.ok else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
