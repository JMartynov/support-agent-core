"""``saf-cli kb`` — Curated KB Review Queue CLI.

    saf-cli kb list --status draft --tenant t1 --db agent.db
    saf-cli kb show --id kbq-17-20261221T090000000000Z-1a2b3c4d --tenant t1 --db agent.db
    saf-cli kb approve --id <chunk id> --reviewer lead_support \\
        --effective-from 2026-12-21T00:00:00Z \\
        [--effective-to <iso>] [--product-version <v>] [--staging-file <jsonl>] \\
        --tenant t1 --db agent.db
    saf-cli kb reject --id <chunk id> --reason "<reason>" --tenant t1 --db agent.db
    saf-cli kb deprecate --id <chunk id> --tenant t1 --db agent.db
    saf-cli kb words [--id <article id> [--set "<words>" --reviewer lead_support]] \\
        --tenant t1 --db agent.db

``kb words`` shows or replaces the search words of any article, also of one from the helpdesk:
terms between commas that customers use and the article does not. ``--set ""`` removes them.
``--id`` is the queue item's ``chunk_id`` as ``kb list`` and ``kb show`` print it, never the
numeric row id: row ids are reused after a reject or an erasure, so a decision could otherwise
reach a draft the reviewer never saw.

The logic is in ``review_queue.py``. Output is JSON: ids, statuses, labels and masked titles;
only ``show`` prints the (masked) body, so a reviewer sees what they approve. ``approve`` appends
the approved solution to ``--staging-file`` (golden-eval staging), if given; when that export
fails the item stays approved and audited and the command exits 1.
Exit codes: 0 done; 1 validation failure (missing or malformed ``--reviewer``,
``--effective-from`` and other arguments, unknown id, a transition that is not allowed), a locked
or unavailable database (nothing changed), or a decision that was committed but whose audit
record failed (``audit_write_failed``); 2 missing or uninitialised database.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from saf_storage_sqlite import Database

from ..guardrails.pii_strip import mask
from ..memory.clock import parse_iso
from .review_queue import (
    Approval,
    KbCandidate,
    ReviewQueue,
    ReviewQueueError,
    ReviewValidationError,
)
from .search_words import SearchWords


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise _UsageError(message)


def _iso(text: str) -> str:
    parse_iso(text)  # validated here, parsed again for the Approval
    return text


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="saf-cli", description="curated knowledge review queue")
    groups = parser.add_subparsers(dest="group", required=True, parser_class=_Parser)
    commands = groups.add_parser("kb", help="review queue").add_subparsers(
        dest="command", required=True, parser_class=_Parser
    )
    listing = commands.add_parser("list", help="list queue items")
    listing.add_argument(
        "--status", choices=("draft", "active", "deprecated", "all"), default="draft"
    )
    show = commands.add_parser("show", help="one queue item with its masked body and acl_scope")
    approve = commands.add_parser("approve", help="draft -> active")
    approve.add_argument("--reviewer", required=True, help="reviewer role label")
    approve.add_argument("--effective-from", required=True, type=_iso, help="ISO-8601 with zone")
    approve.add_argument("--effective-to", type=_iso, help="ISO-8601 with zone")
    approve.add_argument("--product-version", help="product version label")
    approve.add_argument("--staging-file", type=Path, help="golden-eval staging JSONL to append to")
    reject = commands.add_parser("reject", help="remove a draft")
    reject.add_argument("--reason", required=True, help="why (masked before storage)")
    deprecate = commands.add_parser("deprecate", help="active -> deprecated")
    for command in (show, approve, reject, deprecate):
        command.add_argument("--id", required=True, help="queue item chunk id (kbq-...)")
    words = commands.add_parser("words", help="search words of an article")
    words.add_argument("--id", help="article id; without it: every article with search words")
    words.add_argument("--set", help='the new words, for example "no sound, cannot log in"')
    words.add_argument("--reviewer", help="role label of the person who sets them")
    for command in (listing, show, approve, reject, deprecate, words):
        command.add_argument("--tenant", required=True, help="tenant id")
        command.add_argument("--db", required=True, type=Path, help="SQLite database path")
    return parser


def _run(queue: ReviewQueue, args: argparse.Namespace) -> object:
    tenant = str(args.tenant)
    if args.command == "list":
        return [c.as_dict() for c in queue.list_items(tenant, args.status)]
    if args.command == "show":
        return queue.show(tenant, str(args.id))
    item: KbCandidate
    if args.command == "approve":
        approval = Approval(
            reviewer=str(args.reviewer),
            effective_from=parse_iso(args.effective_from),
            effective_to=parse_iso(args.effective_to) if args.effective_to else None,
            product_version=args.product_version,
        )
        item = queue.approve(tenant, str(args.id), approval)
    elif args.command == "reject":
        item = queue.reject(tenant, str(args.id), str(args.reason))
        return {"id": item.id, "chunk_id": item.chunk_id, "status": "rejected"}
    else:
        item = queue.deprecate(tenant, str(args.id))
    return item.as_dict()


def _words(words: SearchWords, args: argparse.Namespace) -> object:
    if args.set is None:
        return [article.as_dict() for article in words.show(str(args.tenant), args.id)]
    if not args.id or not args.reviewer:
        raise ReviewValidationError("--set needs --id and --reviewer")
    return words.set(str(args.tenant), args.id, args.set, args.reviewer).as_dict()


def _fail(message: str, code: int) -> int:
    print(json.dumps({"ok": False, "error": message}), file=sys.stderr)
    return code


def main(argv: Sequence[str]) -> int:
    try:
        args = _parser().parse_args(argv)
    except _UsageError as exc:
        return _fail(f"invalid arguments: {mask(str(exc))}", 1)  # Exit code 1
    except SystemExit as exc:  # --help
        return int(exc.code or 0) if isinstance(exc.code, int) else 1
    if not Path(args.db).is_file():
        return _fail("database not found", 2)
    return _execute(args)


def _execute(args: argparse.Namespace) -> int:
    try:
        db = Database(Path(args.db))
        if args.command == "words":
            result = _words(SearchWords(db), args)
        else:
            staging = getattr(args, "staging_file", None)
            result = _run(ReviewQueue(db, staging_path=staging), args)
    except ReviewQueueError as exc:
        return _fail(str(exc), 1)
    except OSError as exc:  # never a traceback; the message names the error type only
        return _fail(f"file error ({type(exc).__name__})", 1)
    except sqlite3.OperationalError as exc:  # raised before a commit: nothing was changed
        if "no such table" in str(exc):
            return _fail("database is not initialised", 2)
        if "no such column" in str(exc):
            return _fail("database of an older version: start the server once, then repeat", 2)
        return _fail("database unavailable (e.g. locked); nothing was changed", 1)
    print(json.dumps({"ok": True, "result": result}, sort_keys=True))
    return 0
