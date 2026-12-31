"""``saf-cli kb approve`` and the approvers of ``kb``: a person makes a draft article active.

It needs an interactive terminal and the passphrase of a registered approver with the right
``approve_articles``, in the same file as for customer replies. There is no option, variable or file
to pass the passphrase and no "yes" flag, so a program that can start commands cannot approve its
own draft. Without a registered approver nothing is approved. Not covered: a program that can write
to the database file itself.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from saf_storage_sqlite import Database

from ..config import SafConfig, load_config
from ..memory.clock import parse_iso
from ..replies import approver_desk
from ..replies.approver_desk import ApproverDesk, unlock
from ..replies.approvers import PersonApprover
from ..replies.cli import same_settings, show
from ..replies.console import Console, UsageError, identity
from ..replies.models import ReplyRefused
from ..replies.rights import APPROVE_ARTICLES
from ..replies.screen import field_lines, framed, printable
from .article_drafts import load_article_drafts_config
from .article_text import with_codes
from .held_review import HeldArticle, HeldArticles
from .review_queue import (
    Approval,
    InvalidTransitionError,
    KbCandidate,
    ReviewQueue,
    ReviewValidationError,
    check_approval,
)

HELD = (
    "This article comes from the helpdesk and looks like an instruction to an AI. Before you",
    "clear it:",
    "- Is every sentence meant for people? Commands for a computer are fine.",
    "- Is there a sentence that tells an assistant what to do or to say? Then stop here and",
    "  have it corrected in the helpdesk. The corrected text is checked again.",
    "- <U+...> stands for a character that nobody sees.",
)
DECISION_TYPE = "article_approver"
NO_APPROVER = (
    "no approver is registered on this computer. Nothing was approved. A person registers once, in "
    "their own terminal: saf-cli kb register --approver <staff id> --config <saf.yaml>. Then "
    "approve again"
)
READ_IT = (
    "Before you approve:",
    "- Is it right? It comes from a chat and nobody has checked it.",
    "- Look for names of people and companies. Only e-mail addresses, keys and",
    "  phone, card and bank account numbers are removed automatically.",
    "- Order numbers, IP addresses and host names are NOT removed.",
    "- <U+...> stands for a character that nobody sees. A new draft has none.",
    "- Refuse it if it holds such a character, an instruction to an AI, or words",
    "  copied from a customer.",
)
PUBLIC = "PUBLIC: it can support replies to customers. Nothing internal in it?"
INTERNAL = "internal: for staff only"


def _desk(config: SafConfig, console: Console) -> ApproverDesk:
    file = load_article_drafts_config(config).approver_file
    assert file is not None
    return ApproverDesk(config, file, console, DECISION_TYPE)


def approver_command(args: argparse.Namespace, console: Console) -> int:
    """``register``, ``rights`` and the others of ``approver_desk``."""
    return approver_desk.run(_desk(load_config(args.config), console), args)


def _database(args: argparse.Namespace, config: SafConfig) -> tuple[str, Path]:
    """From ``saf.yaml``, as the approvers. ``--tenant`` and ``--db`` may repeat it."""
    auth, database = identity(config)
    given = args.tenant or auth.tenant_id, (args.db or database).resolve()
    if given != (auth.tenant_id, database.resolve()):
        raise UsageError("--tenant and --db must be those of the mcp section in saf.yaml")
    return auth.tenant_id, database


def _fields(item: dict[str, object], args: argparse.Namespace) -> list[str]:
    """Everything that the approval decides or stores, besides the text. A name has at most 8
    letters, or a row is wider than ``MIN_COLUMNS``."""
    start, end = check_approval(_approval(args))
    fields = (
        ("TITLE", with_codes(str(item["title"]))),
        ("SCOPE", str(item["acl_scope"])),
        ("LANGUAGE", str(item["language"])),
        ("FROM", start),
        ("UNTIL", end or "no end"),
        ("VERSION", str(args.product_version or item["product_version"] or "not given")),
        ("TESTFILE", str(args.staging_file or "none")),
    )
    return [line for name, value in fields for line in field_lines(name, value)]


def _screen(item: dict[str, object], args: argparse.Namespace) -> list[str]:
    visibility = "public" if args.public else item["visibility"]
    return [
        f"Draft article {item['chunk_id']}",
        *_fields(item, args),
        f"It becomes {PUBLIC if visibility == 'public' else INTERNAL}",
        "",
        "The text. Only lines that start with ARTICLE belong to it:",
        *framed(with_codes(str(item["body"])), "ARTICLE"),
        "End of the text.",
        "",
        *READ_IT,
    ]


def _approver(desk: ApproverDesk, who: str) -> PersonApprover:
    """The one place where a person proves to be an approver of articles."""
    approver = unlock(desk, who, "Passphrase to approve this article (empty to stop): ")
    desk.approvers.require(approver, [APPROVE_ARTICLES])
    return approver


def approve(args: argparse.Namespace, console: Console) -> KbCandidate:
    config = load_config(args.config)
    tenant, database = _database(args, config)
    console.require_person()
    desk = _desk(config, console)
    if desk.approvers.is_empty():
        raise ReviewValidationError(NO_APPROVER)
    desk.require_stated(args.approver, [APPROVE_ARTICLES])
    if not database.is_file():
        raise UsageError("database not found")
    queue = ReviewQueue(Database(database), staging_path=args.staging_file)
    queue.approvers = desk.approvers
    queue.check_staging()
    item = _draft(queue, tenant, args)
    show(console, _screen(item, args))
    console.require_width()
    approver = _approver(desk, args.approver)
    same_settings(args.config, config)
    if queue.show(tenant, args.id) != item:
        raise ReplyRefused("draft_changed")
    return queue.approve(tenant, args.id, _approval(args), approver)


def clear(args: argparse.Namespace, console: Console) -> dict[str, object]:
    """A person has read an article that the sync held back. Only this text becomes usable."""
    config = load_config(args.config)
    tenant, database = _database(args, config)
    console.require_person()
    desk = _desk(config, console)
    if desk.approvers.is_empty():
        raise ReviewValidationError(NO_APPROVER.replace("approve again", "clear it again"))
    desk.require_stated(args.approver, [APPROVE_ARTICLES])
    if not database.is_file():
        raise UsageError("database not found")
    held = HeldArticles(Database(database))
    article = held.one(tenant, args.id)
    show(console, _held_screen(article))
    console.require_width()
    approver = _approver(desk, args.approver)
    same_settings(args.config, config)
    held.clear(tenant, article, approver)
    return {"chunk_id": article.chunk_id, "status": "active", "cleared_by": approver.approver_id}


def _held_screen(article: HeldArticle) -> list[str]:
    public = article.visibility == "public"
    fields = (
        ("TITLE", with_codes(article.title)),
        ("SCOPE", article.acl_scope or "everybody"),
        ("SINCE", article.since),
    )
    return [
        f"Article {printable(article.chunk_id)} from the helpdesk",
        *(line for name, value in fields for line in field_lines(name, value)),
        f"It becomes {PUBLIC if public else INTERNAL}",
        "",
        "The text. Only lines that start with ARTICLE belong to it:",
        *framed(with_codes(article.body), "ARTICLE"),
        "End of the text.",
        "",
        *HELD,
    ]


def _draft(queue: ReviewQueue, tenant: str, args: argparse.Namespace) -> dict[str, object]:
    check_approval(_approval(args))
    item = queue.show(tenant, args.id)
    if item["status"] != "draft":
        raise InvalidTransitionError(f"queue item {args.id} is {item['status']}, expected draft")
    return item


def _approval(args: argparse.Namespace) -> Approval:
    return Approval(
        reviewer=args.reviewer,
        effective_from=parse_iso(args.effective_from),
        effective_to=parse_iso(args.effective_to) if args.effective_to else None,
        product_version=args.product_version,
        visibility="public" if args.public else None,
    )
