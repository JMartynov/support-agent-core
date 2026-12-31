"""``saf-cli memory`` and ``saf-cli gdpr``.

    saf-cli memory purge-expired --tenant t1 --db agent.db [--now <iso>] [--blob-dir ./blobs]
    saf-cli gdpr delete-subject --tenant t1 --subject subj_pseudo_42 --db agent.db --dry-run
    saf-cli gdpr delete-subject --tenant t1 --subject subj_pseudo_42 --db agent.db --confirm \\
        --erasure-copy /other/disk/saf_erasures.jsonl \\
        --blob-dir ./blobs --staging-file evals/golden_staging.jsonl
    saf-cli gdpr repeat-erasures --tenant t1 --db agent.db --confirm --since <iso> \\
        --erasure-copy /other/disk/saf_erasures.jsonl

``delete-subject`` without ``--confirm`` is a dry run: it prints counters and deletes nothing.
``--staging-file`` (repeatable) names golden-staging JSONL files from which the lines of the
subject's review-queue candidates are removed.
A confirmed erasure is first written to ``saf_erasures.jsonl`` next to ``--db`` and to the
copy that ``--erasure-copy`` names (``.erasure_list``); without both nothing is erased. After a
restore ``repeat-erasures`` erases again who was erased since ``--since`` (the start of the backup
minus one hour); without ``--confirm`` it only counts. ``--all`` repeats the whole list, also for
people whose data was stored again, lawfully, before the backup. One failure does not stop the
others: ``done`` and ``not_done`` count the people, and the same call can be repeated.
``--replies-db`` names the customer-reply store; it is required when ``saf_replies.sqlite``
lies next to ``--db``, so that an erasure does not silently leave it out. A store with another name
or in another folder cannot be noticed: name it yourself.
Output is one JSON object with ids and counts only (never the subject reference or stored text).
Exit codes: 0 done, 1 refused (rows reference blobs but no ``--blob-dir`` was given) or the rows
were erased but the clean-up is incomplete (a blob file could not be removed — it is retried on
the next run — a blob reference was refused, a staging file could not be rewritten, the audit
record could not be written (``audit_write_failed``) or blob names are still queued under another
blob directory: ``blobs_queued_other_dirs``), 2 usage error, missing or uninitialised database.
"database unavailable … nothing was changed" (exit 1) is only printed for an error before the
commit; once rows are erased every later failure is a label in ``errors``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from datetime import timedelta
from pathlib import Path

from saf_adapter_sdk import AdapterRegistryError
from saf_storage_sqlite import Database

from ..attachments.erasure import FILES_LEFT, Erasure, erase, tickets_of
from ..picture_release.config import PICTURES
from ..picture_release.viewing import folder_of, sweep
from .blob_pending import queued_elsewhere
from .blobs import BlobStore
from .clock import opened, parse_iso, utc_now
from .erasure_list import ErasureList, ErasureNotListedError, NoErasureListError, is_opaque
from .errors import BlobDirectoryRequiredError
from .manager import ErasureTargets, MemoryConfig, MemoryManager
from .retention import MARKS_KEPT

GROUPS = ("memory", "gdpr")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="saf-cli", description="memory retention and GDPR")
    groups = parser.add_subparsers(dest="group", required=True)
    memory = groups.add_parser("memory", help="memory retention").add_subparsers(
        dest="command", required=True
    )
    purge = memory.add_parser("purge-expired", help="delete expired message_dag/case_summaries")
    purge.add_argument("--now", help="reference time, ISO-8601 with timezone (default: now)")
    purge.add_argument(
        "--marks-days",
        type=int,
        default=MARKS_KEPT.days,
        help="delete the marks for duplicates of tickets that are older (default: %(default)s)",
    )
    gdpr = groups.add_parser("gdpr", help="GDPR tools").add_subparsers(
        dest="command", required=True
    )
    delete = gdpr.add_parser("delete-subject", help="erase one data subject (dry run by default)")
    delete.add_argument("--subject", required=True, help="pseudonymous subject reference")
    repeat = gdpr.add_parser(
        "repeat-erasures", help="after a restore: erase everyone on the list again"
    )
    which = repeat.add_mutually_exclusive_group(required=True)
    which.add_argument(
        "--since", help="ISO-8601 with timezone: the start of the backup minus one hour"
    )
    which.add_argument("--all", action="store_true", help="the whole list, whenever that was")
    for command in (delete, repeat):
        _erasure_options(command)
    for command in (purge, delete, repeat):
        command.add_argument("--tenant", required=True, help="tenant id")
        command.add_argument("--db", required=True, type=Path, help="SQLite database path")
        command.add_argument("--blob-dir", type=Path, help="out-of-band blob store directory")
    return parser


def _erasure_options(command: argparse.ArgumentParser) -> None:
    mode = command.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="only count (the default)")
    mode.add_argument("--confirm", action="store_true", help="really delete")
    command.add_argument(
        "--erasure-copy",
        type=Path,
        help="second copy of the list of erasures, in another folder than the database",
    )
    command.add_argument(
        "--staging-file",
        type=Path,
        action="append",
        default=[],
        help="golden-staging JSONL to remove the subject's candidate lines from (repeatable)",
    )
    command.add_argument(
        "--replies-db", type=Path, help="customer-reply store (saf_replies.sqlite)"
    )
    command.add_argument(
        "--attachments-dir", type=Path, help="downloaded customer attachments (saf_attachments)"
    )


def _fail(message: str, code: int) -> int:
    print(json.dumps({"ok": False, "error": message}), file=sys.stderr)
    return code


def _store(args: argparse.Namespace) -> BlobStore | None:
    return BlobStore(args.blob_dir) if args.blob_dir is not None else None


def _purge(manager: MemoryManager, args: argparse.Namespace) -> dict[str, object]:
    now = parse_iso(args.now) if args.now else None  # validated in main()
    kept = timedelta(days=args.marks_days)
    return manager.purge_expired(str(args.tenant), now, marks_kept=kept).as_dict()


def _delete(manager: MemoryManager, args: argparse.Namespace, db: Database) -> dict[str, object]:
    subject = str(args.subject)
    if args.confirm:
        _list(args).record(str(args.tenant), subject, utc_now())
    body = _erase(manager, args, db, subject)
    if not is_opaque(subject):
        _warn(body, "erasure_not_repeatable")
    return body


def _list(args: argparse.Namespace) -> ErasureList:
    return ErasureList.beside(Path(args.db), Path(args.erasure_copy))


def _repeat(manager: MemoryManager, args: argparse.Namespace, db: Database) -> dict[str, object]:
    """One failure must not stop the others, nor hide who is done."""
    since = None if args.all else parse_iso(args.since)  # validated in main()
    listed = _list(args).read(str(args.tenant), since)
    found, errors, not_done = 0, [], 0
    for subject in listed.subjects:
        was_stored, labels = _repeat_one(manager, args, db, subject)
        found += was_stored
        not_done += bool(labels)
        errors += labels
    return {
        "dry_run": not args.confirm,
        "erasures": len(listed.subjects),
        "found_again": found,
        "done": len(listed.subjects) - not_done if args.confirm else 0,
        "not_done": not_done,
        "problems": list(listed.problems),
        "errors": list(dict.fromkeys(errors)),
    }


def _repeat_one(
    manager: MemoryManager, args: argparse.Namespace, db: Database, subject: str
) -> tuple[bool, list[str]]:
    """Whether the person was in the database again, and what went wrong."""
    was_stored = False
    try:
        was_stored = _is_stored(manager, str(args.tenant), subject)
        body = _erase(manager, args, db, subject)
    except (sqlite3.Error, OSError, BlobDirectoryRequiredError) as exc:
        if "no such table" in str(exc):  # not a database of this program: nothing was changed
            raise
        return was_stored, [f"failed:{type(exc).__name__}"]
    labels = [] if _complete(body) else ["erasure_incomplete"]
    return was_stored, labels + [str(label) for label in _labels(body, "errors")]


def _is_stored(manager: MemoryManager, tenant_id: str, subject: str) -> bool:
    return any(manager.delete_subject(tenant_id, subject).counts.values())


def _erase(
    manager: MemoryManager, args: argparse.Namespace, db: Database, subject: str
) -> dict[str, object]:
    targets = ErasureTargets(_store(args), tuple(args.staging_file))
    with opened(db) as conn:  # first: the rows that name the tickets are about to be deleted
        tickets = tickets_of(conn, str(args.tenant), subject)
    report = manager.delete_subject(
        str(args.tenant), subject, confirm=bool(args.confirm), targets=targets
    )
    body = report.as_dict()
    if args.replies_db is not None:
        _delete_replies(args, subject, body)
    if args.attachments_dir is not None:
        _delete_attachments(args, tickets, body)
    if args.confirm:
        _delete_picture_copies(Path(args.db), body)
    return body


def _delete_picture_copies(db: Path, body: dict[str, object]) -> None:
    """A copy that a viewer held names no person, so all of them go. Only next to ``--db``."""
    if sweep(folder_of(db.with_name(PICTURES.name)), older_than_sec=0):
        _add_error(body, "picture_copies:left")


def _delete_attachments(
    args: argparse.Namespace, tickets: Sequence[str], body: dict[str, object]
) -> None:
    try:
        done = erase(args.attachments_dir, str(args.tenant), tickets, confirm=bool(args.confirm))
    except OSError:
        done = Erasure(0, failed=1)
    body["attachment_files"] = done.files
    if done.failed:
        _add_error(body, "attachments:failed")
    if done.others:
        _warn(body, FILES_LEFT)


def _labels(body: Mapping[str, object], name: str) -> list[object]:
    found = body.get(name)
    return list(found) if isinstance(found, list) else []


def _warn(body: dict[str, object], text: str) -> None:
    body["warnings"] = [*_labels(body, "warnings"), text]


def _add_error(body: dict[str, object], label: str) -> None:
    """The other rows may be erased already: report it, the run counts as incomplete."""
    body["errors"] = [*_labels(body, "errors"), label]


def _delete_replies(args: argparse.Namespace, subject: str, body: dict[str, object]) -> None:
    from ..replies.models import ReplyRefused  # only when asked for
    from ..replies.store import ReplyStore

    try:
        store = ReplyStore(args.replies_db, create=False)
        rows = store.delete_subject(str(args.tenant), subject, confirm=args.confirm)
        body["customer_reply_rows"] = rows
        return
    except ReplyRefused as exc:  # its key is missing, or a reply is not settled yet
        problem = exc.reasons[0]
    except AdapterRegistryError:
        problem = "file_of_a_newer_program"
    except (sqlite3.Error, OSError):
        problem = "failed"
    _add_error(body, f"customer_replies:{problem}")


def _replies_problem(args: argparse.Namespace) -> str | None:
    if args.group != "gdpr":
        return None
    if args.replies_db is not None:
        return None if Path(args.replies_db).is_file() else "replies database not found"
    beside = Path(args.db).with_name("saf_replies.sqlite").is_file()
    return "saf_replies.sqlite lies next to --db: pass --replies-db" if beside else None


def _attachments_problem(args: argparse.Namespace) -> str | None:
    if args.group != "gdpr":
        return None
    if args.attachments_dir is not None:
        return None if Path(args.attachments_dir).is_dir() else "attachments directory not found"
    beside = Path(args.db).with_name("saf_attachments").is_dir()
    return "saf_attachments lies next to --db: pass --attachments-dir" if beside else None


def _list_problem(args: argparse.Namespace) -> str | None:
    """Both files are asked for before anything is erased: with the disk of the database the list
    next to it is lost as well."""
    needed = args.group == "gdpr" and (args.confirm or args.command == "repeat-erasures")
    if not needed:
        return None
    copy = args.erasure_copy
    if copy is None:
        return "name the second copy of the list of erasures: --erasure-copy"
    folder = Path(copy).resolve().parent
    if not folder.is_dir():
        return "the folder of --erasure-copy does not exist"
    if folder.samefile(Path(args.db).resolve().parent):
        return "--erasure-copy must be in another folder than the database"
    first, second = _list(args).files
    is_one = first.exists() and second.exists() and first.samefile(second)
    return "--erasure-copy is the same file as the list next to the database" if is_one else None


def _complete(body: dict[str, object]) -> bool:
    """``False`` when a blob file failed or was refused, or the clean-up reported an error."""
    blobs = body.get("blob_files")
    incomplete = isinstance(blobs, dict) and (blobs["failed"] or blobs["refused"])
    return not incomplete and not body.get("errors") and not body.get("problems")


def _nothing_queued_elsewhere(
    db: Database, tenant_id: str, store: BlobStore | None, body: dict[str, object]
) -> bool:
    """After a purge or a confirmed erasure: the tenant's names still queued under another
    ``--blob-dir`` (or an unreadable list) are reported in ``blobs_queued_other_dirs`` and make the
    run incomplete; other tenants' queued names are not this run's concern."""
    if body.get("dry_run"):
        return True
    elsewhere = queued_elsewhere(db, tenant_id, store)
    if elsewhere != 0:
        body["blobs_queued_other_dirs"] = "unknown" if elsewhere is None else elsewhere
    return elsewhere == 0


def _valid_time(text: str) -> bool:
    try:
        parse_iso(text)
    except ValueError:
        return False
    return True


def _bad_now(args: argparse.Namespace) -> bool:
    return args.group == "memory" and bool(args.now) and not _valid_time(str(args.now))


def _bad_since(args: argparse.Namespace) -> bool:
    since = getattr(args, "since", None)
    return since is not None and not _valid_time(str(since))


def _bad_blob_dir(args: argparse.Namespace) -> bool:
    return args.blob_dir is not None and not Path(args.blob_dir).is_dir()


def _usage_problem(args: argparse.Namespace) -> str | None:
    """The first usage error (exit 2), checked before anything is opened."""
    if not Path(args.db).is_file():
        return "database not found"
    if _bad_blob_dir(args):
        return "blob directory not found"
    if _bad_now(args):
        return "invalid --now (ISO-8601 with timezone expected)"
    if _bad_since(args):
        return "invalid --since (ISO-8601 with timezone expected)"
    if getattr(args, "marks_days", 1) < 1:
        return "invalid --marks-days (1 or more expected)"
    if not str(getattr(args, "subject", "x")).strip():  # an unset variable of a script
        return "--subject is empty"
    return _replies_problem(args) or _attachments_problem(args) or _list_problem(args)


def _run(manager: MemoryManager, args: argparse.Namespace, db: Database) -> dict[str, object]:
    if args.group == "memory":
        return _purge(manager, args)
    act = _delete if args.command == "delete-subject" else _repeat
    return act(manager, args, db)


def _execute(args: argparse.Namespace) -> int:
    db = Database(Path(args.db))
    manager = MemoryManager(db, config=MemoryConfig(blob_store=_store(args)))
    try:
        body = _run(manager, args, db)
    except ErasureNotListedError as exc:
        return _fail(f"the list of erasures could not be written ({exc}); nothing was erased", 1)
    except NoErasureListError:
        return _fail("no list of erasures found: look for the copy, or use your own records", 2)
    except OSError as exc:  # never a traceback after a commit; the JSON names the error type
        return _fail(f"file error ({type(exc).__name__})", 1)
    except BlobDirectoryRequiredError:
        return _fail("rows reference blob files: pass --blob-dir", 1)
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return _fail("database is not initialised", 2)
        return _fail("database unavailable (e.g. locked); nothing was changed", 1)  # pre-commit
    clear = _nothing_queued_elsewhere(db, str(args.tenant), manager.blob_store, body)
    ok = _complete(body) and clear  # both run: the report always lists queued names
    print(json.dumps({"ok": ok, "tenant_id": str(args.tenant), **body}, sort_keys=True))
    return 0 if ok else 1


def main(argv: Sequence[str]) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0) if isinstance(exc.code, int) else 2
    problem = _usage_problem(args)
    return _fail(problem, 2) if problem is not None else _execute(args)
