"""``saf-cli kb`` — Curated KB Review Queue CLI.

    saf-cli kb list --status draft --tenant t1 --db agent.db
    saf-cli kb show --id kbq-17-20261221T090000000000Z-1a2b3c4d --tenant t1 --db agent.db
    saf-cli kb register --approver <staff id> [--by <existing approver> --may <right>] \\
        --config saf.yaml   (also rights, confirm-rights, unregister, approvers)
    saf-cli kb approve --id <chunk id> --approver <staff id> --reviewer lead_support \\
        --effective-from 2026-12-21T00:00:00Z --config saf.yaml [--public] \\
        [--effective-to <iso>] [--product-version <v>] [--staging-file <jsonl>]
    saf-cli kb reject --id <chunk id> --reason "<reason>" --tenant t1 --db agent.db
    saf-cli kb deprecate --id <chunk id> --tenant t1 --db agent.db
    saf-cli kb held --tenant t1 --db agent.db
    saf-cli kb clear --id <article id> --approver <staff id> --config saf.yaml
    saf-cli kb words [--id <article id> [--set "<words>" --reviewer lead_support]] \\
        --tenant t1 --db agent.db

``kb held`` lists the articles from the helpdesk that look like an instruction to an AI. No search
finds them until an approver has read the text in ``kb clear`` or it is corrected in the helpdesk.

``kb words`` shows or replaces the search words of any article, also of one from the helpdesk:
terms between commas that customers use and the article does not. ``--set ""`` removes them.
``--id`` is the queue item's ``chunk_id`` as ``kb list`` and ``kb show`` print it, never the
numeric row id: row ids are reused after a reject or an erasure, so a decision could otherwise
reach a draft the reviewer never saw.

``approve`` needs a person: an interactive terminal and the passphrase of a registered approver
with the right ``approve_articles`` (``approval_cli.py``). ``reject`` and ``deprecate`` only
take something away and need neither.

The logic is in ``review_queue.py``. Output is JSON: ids, statuses, labels and masked titles;
only ``show`` prints the (masked) body, so a reviewer sees what they approve. ``approve`` appends
the approved solution to ``--staging-file`` (golden-eval staging), if given; when that export
fails the item stays approved and audited and the command exits 1.
Exit codes: 0 done; 1 validation failure (missing or malformed ``--reviewer``,
``--effective-from`` and other arguments, unknown id, a transition that is not allowed), a locked
or unavailable database (nothing changed), or a decision that was committed but whose audit
record failed (``audit_write_failed``), or an approval that was refused (``refused``: no person, no
passphrase); 2 missing or uninitialised database, or a wrong ``saf.yaml``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from saf_adapter_sdk import AdapterRegistryError
from saf_storage_sqlite import Database

from ..guardrails.pii_strip import mask
from ..memory.clock import parse_iso
from ..replies import approver_desk
from ..replies.console import Console, UsageError
from ..replies.models import ReplyRefused
from . import approval_cli
from .held_review import HeldArticles
from .review_queue import (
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
    approve = commands.add_parser("approve", help="draft -> active (interactive, passphrase)")
    approve.add_argument("--public", action="store_true", help="customers' replies may cite it")
    approve.add_argument("--approver", required=True, help="opaque staff id")
    approve.add_argument("--config", type=Path, help="saf.yaml (default: SAF_CONFIG)")
    held = commands.add_parser("held", help="helpdesk articles that wait for a person")
    clear = commands.add_parser("clear", help="use a held article (interactive, passphrase)")
    clear.add_argument("--id", required=True, help="article id, from 'kb held'")
    clear.add_argument("--approver", required=True, help="opaque staff id")
    clear.add_argument("--config", type=Path, help="saf.yaml (default: SAF_CONFIG)")
    approver_desk.add_commands(commands)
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
    for command in (listing, show, approve, reject, deprecate, words, held, clear):
        needed = command not in (approve, clear)  # their saf.yaml names both
        command.add_argument("--tenant", required=needed, help="tenant id")
        command.add_argument("--db", required=needed, type=Path, help="SQLite database path")
    return parser


def _run(queue: ReviewQueue, args: argparse.Namespace) -> object:
    tenant = str(args.tenant)
    if args.command == "list":
        return [c.as_dict() for c in queue.list_items(tenant, args.status)]
    if args.command == "show":
        return queue.show(tenant, str(args.id))
    item: KbCandidate
    if args.command == "reject":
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


def main(argv: Sequence[str], console: Console | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except _UsageError as exc:
        return _fail(f"invalid arguments: {mask(str(exc))}", 1)  # Exit code 1
    except SystemExit as exc:  # --help
        return int(exc.code or 0) if isinstance(exc.code, int) else 1
    if args.command in _FOR_PERSONS:
        return _by_person(args, console or Console())
    if not Path(args.db).is_file():
        return _fail("database not found", 2)
    return _execute(args, _result)


_FOR_PERSONS = approver_desk.COMMANDS | {"approve", "clear"}


def _by_person(args: argparse.Namespace, console: Console) -> int:
    try:
        if args.command == "clear":
            return _execute(args, lambda given: approval_cli.clear(given, console), console.write)
        if args.command != "approve":
            return approval_cli.approver_command(args, console)
        return _execute(
            args, lambda given: approval_cli.approve(given, console).as_dict(), console.write
        )
    except ReplyRefused as exc:
        print(json.dumps({"ok": False, "refused": list(exc.reasons)}), file=sys.stderr)
        return 1
    except (AdapterRegistryError, UsageError) as exc:  # names of settings only
        return _fail(str(exc), 2)


def _result(args: argparse.Namespace) -> object:
    db = Database(Path(args.db))
    if args.command == "held":
        return [article.as_dict() for article in HeldArticles(db).waiting(str(args.tenant))]
    return _words(SearchWords(db), args) if args.command == "words" else _run(ReviewQueue(db), args)


def _execute(
    args: argparse.Namespace,
    work: Callable[[argparse.Namespace], object],
    write: Callable[[str], None] = print,
) -> int:
    try:
        result = work(args)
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
    write(json.dumps({"ok": True, "result": result}, sort_keys=True))
    return 0
