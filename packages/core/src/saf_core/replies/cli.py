"""``saf-cli reply …``: the approver's side of customer replies (docs/customer-replies.md).

``register``, ``approve`` and ``resolve`` need a person: an interactive terminal and a passphrase.
There is no option, variable or file to pass the passphrase, and no "yes" flag. ``test-approve`` is
the scripted approver: it works only when configured, and only for test targets of the adapter.
``edit``, ``reject`` and ``cancel`` send nothing and need neither.

Results are JSON with ``state`` and ``stages``: on standard output, refusals on standard error.

Exit codes: 0 done, 1 refused or not (provably) sent, 2 usage or configuration error.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import re
import secrets
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, NoReturn

from saf_adapter_sdk import AdapterError, AdapterRegistryError
from saf_storage_sqlite import init_db

from ..config import SafConfig, load_config, load_configured_adapter, load_core_settings
from ..knowledge.engine import KnowledgeEngine
from ..llm_router.kill_switch import OrgKillSwitch
from ..models import AuthContext
from ..reliability.audit_trail import AuditTrailWriter
from ..reliability.ledger import ExecutionLedger, InProgressError, utc_clock
from .approvers import MIN_PASSPHRASE, ApproverFile, PersonApprover, ScriptedApprover
from .characters import MOST_NAMED, code_point
from .config import RepliesConfig, load_replies_config
from .desk import DECISION_TYPE, ReplyDesk, ReplyRecords
from .gate import ReplyGate, ReplyRules
from .models import UNSETTLED, Draft, ReplyRefused, ReplyState
from .screen import MIN_COLUMNS, approver_line, doubt_lines, pages, review_lines
from .sender import Confirmation, ReplySender, Review
from .store import ReplyStore
from .terminal import columns, is_terminal

_DONE = frozenset({ReplyState.SENT, ReplyState.CANCELLED})
_NEXT = {
    ReplyState.UNKNOWN: "Do not send it by hand. Run 'saf-cli reply check' in a minute.",
    ReplyState.AMBIGUOUS: "Look at the ticket in the helpdesk, then run 'saf-cli reply resolve'.",
    ReplyState.DELIVERY_FAILED: "The helpdesk reports that delivery failed; the customer may not "
    "have the message.",
}


_REMARKS = {
    "somebody_wrote_meanwhile": "The message was sent, but somebody wrote just before it: read the "
    "ticket and answer again if needed.",
    "text_changed_by_helpdesk": "The message was sent, but the helpdesk stored another text: read "
    "the ticket.",
}
_ALSO_WHEN_OFF = ("check", "resolve")
_REASON = re.compile(r"[a-z][a-z0-9_]{0,39}")
_MAX_FILE = 64 * 1024


class UsageError(Exception):
    pass


@dataclass(frozen=True)
class Console:
    """The terminal, replaceable in tests."""

    interactive: Callable[[], bool] = is_terminal
    passphrase: Callable[[str], str] = getpass.getpass
    write: Callable[[str], None] = print
    ask: Callable[[str], str] = input
    columns: Callable[[], int | None] = columns

    def require_person(self) -> None:
        if not self.interactive():
            raise ReplyRefused("needs_an_interactive_terminal")

    def require_width(self) -> None:
        """In a narrow window a text could imitate the lines of the screen."""
        width = self.columns()
        if width is None or width < MIN_COLUMNS:
            found = f"has {width} columns" if width else "does not tell its width"
            self.write(
                f"This window {found}. Approving needs at least {MIN_COLUMNS} columns, so that no "
                "line is broken. Nothing was sent. Use a wider window and start again."
            )
            raise ReplyRefused("terminal_too_narrow" if width else "terminal_width_unknown")


def _stages(draft: Draft, records: ReplyRecords) -> dict[str, Any]:
    """For programs: which steps this reply has passed."""
    approval = records.store.approval_shown(draft)
    confirmed_by = approval.confirmed_by if approval else None
    stages: dict[str, Any] = {
        "prepared": True,
        "approved": approval is not None,
        "approved_by": None if approval is None else approval.approver_id,
        "sent": draft.message_ref is not None,
        "delivery": draft.delivery,
        "finished": draft.state not in (ReplyState.PREPARED, *UNSETTLED),
    }
    return stages | ({"doubts_confirmed_by": confirmed_by} if confirmed_by else {})


def _summary(draft: Draft, records: ReplyRecords) -> dict[str, Any]:
    fields = {
        "reply_id": draft.reply_id,
        "ticket_id": draft.ticket_id,
        "state": str(draft.state),
        "reason": draft.reason,
        "channel": draft.channel,
        "message_ref": draft.message_ref,
        "delivery": draft.delivery,
        "doubtful": list(draft.doubts) or None,
        "expires_at": draft.expires_at.isoformat(timespec="seconds"),
        "next_step": _NEXT.get(draft.state) or _REMARKS.get(draft.reason or ""),
        "stages": _stages(draft, records),
    }
    return {name: value for name, value in fields.items() if value is not None}


def identity(config: SafConfig) -> tuple[AuthContext, Path]:
    """Tenant, scopes and database of the ``mcp`` section, which the preparing server uses too."""
    section = (config.model_extra or {}).get("mcp")
    if not isinstance(section, Mapping) or not section.get("tenant_id"):
        raise UsageError("saf.yaml needs an 'mcp' section with tenant_id")
    scopes = tuple(str(s) for s in section.get("acl_scopes") or ())
    auth = AuthContext(tenant_id=str(section["tenant_id"]), acl_scopes=scopes)
    return auth, config.base_dir / str(section.get("database", "saf_mcp.sqlite"))


def build_sender(
    config: SafConfig, replies: RepliesConfig, recheck: Callable[[], None] = lambda: None
) -> ReplySender:
    auth, database = identity(config)
    settings = load_core_settings(config)
    rules = ReplyRules(auth, settings, OrgKillSwitch.from_config(config), replies)
    db = init_db(database)
    audit = AuditTrailWriter(db)
    store = ReplyStore(replies.database, replies.retention_days)
    records = ReplyRecords(store, audit, auth.tenant_id, utc_clock)
    gate = ReplyGate(load_configured_adapter(config), KnowledgeEngine(db), rules, utc_clock)
    return ReplySender(gate, records, ExecutionLedger(db), replies, recheck)


def show(console: Console, lines: list[str]) -> None:
    """Page by page: nothing can scroll away unread."""
    shown = pages(lines)
    for number, page in enumerate(shown, start=1):
        console.require_width()
        console.write("\n".join(page))
        prompt = f"-- page {number} of {len(shown)}: Enter for the next page, q to stop -- "
        if number < len(shown) and console.ask(prompt).strip().lower() == "q":
            raise ReplyRefused("not_approved")


def _confirmed(console: Console, review: Review) -> list[Confirmation]:
    """One question for each doubtful passage. Each asks for a new random number, so the answers
    cannot be typed ahead, pasted at once or given from habit."""
    codes = secrets.SystemRandom().sample(range(100, 1000), len(review.questions))
    given = []
    for number, (question, code) in enumerate(zip(review.questions, codes, strict=True), start=1):
        show(console, doubt_lines(review, number))
        prompt = f"Type {code} to confirm that this passage may be sent, anything else to stop: "
        if _answer(console, prompt) != str(code):
            raise ReplyRefused("doubt_not_confirmed")
        given.append(question)
    return given


def _answer(console: Console, prompt: str) -> str:
    try:
        return console.ask(prompt).strip()
    except EOFError:
        return ""


def _text_of(path: Path) -> str:
    """The new text of ``edit``: UTF-8, without the line end an editor adds."""
    try:
        raw = path.read_bytes()[: _MAX_FILE + 1]
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise UsageError("--text-file must be a readable UTF-8 file") from None
    if len(raw) > _MAX_FILE:
        raise UsageError("--text-file is too large")
    return text.replace("\r\n", "\n").rstrip("\n")


def same_settings(path: Path | None, config: SafConfig) -> None:
    """Somebody may switch the feature off while this window waits for the passphrase."""
    try:
        now = load_config(path)
    except Exception:  # noqa: BLE001 - whatever it is, these are not the settings in use
        raise ReplyRefused("settings_not_readable") from None
    if now != config:
        raise ReplyRefused("settings_changed")


@dataclass(frozen=True)
class ApproverDesk:
    """Where approvers register and unlock their key, and how that is recorded."""

    config: SafConfig
    approvers: ApproverFile
    console: Console
    decision_type: str  # of the audit records


def unlock(desk: ApproverDesk, who: str, prompt: str) -> PersonApprover:
    """A renewed key is recorded."""
    passphrase = desk.console.passphrase(prompt)
    if not passphrase:
        raise ReplyRefused("not_approved")

    def note_renewal(old: str, new: str) -> None:
        auth, database = identity(desk.config)
        reasons = [f"approver:{who}", f"key_before:{old}", f"key_after:{new}"]
        record = {"action": "approver_key_renewal", "reasons": reasons, "approved_by": who}
        AuditTrailWriter(init_db(database)).append(auth.tenant_id, desk.decision_type, record)

    approver = desk.approvers.unlock(who, passphrase, note_renewal)
    desk.console.write(approver_line(approver))
    return approver


def register(desk: ApproverDesk, name: str, by: str | None) -> int:
    """``name``: the new approver; ``by``: the existing one who vouches."""
    approvers, console = desk.approvers, desk.console
    console.require_person()
    voucher = None
    if not approvers.is_empty():
        if not by:
            raise ReplyRefused("existing_approver_needed")
        prompt = f"Passphrase of {by}, who vouches: "
        voucher = unlock(desk, by, prompt)
    first = console.passphrase(f"New passphrase ({MIN_PASSPHRASE}+ characters): ")
    if console.passphrase("Repeat the passphrase: ") != first:
        raise ReplyRefused("passphrases_differ")
    approvers.require_new(name, first, voucher)
    auth, database = identity(desk.config)
    audit = AuditTrailWriter(init_db(database))
    # Before the file: a registration nobody can trace must not exist.
    record = {"action": "approver_registration", "reasons": [f"approver:{name}"]}
    vouched_by = voucher.approver_id if voucher else "first_approver"
    audit.append(auth.tenant_id, desk.decision_type, {**record, "approved_by": vouched_by})
    fingerprint = approvers.register(name, first, voucher)
    console.write(json.dumps({"ok": True, "approver": name, "key": fingerprint}))
    return 0


class _Commands:
    def __init__(self, config: SafConfig, args: argparse.Namespace, console: Console) -> None:
        self.args = args
        self.console = console
        self.replies = load_replies_config(config)
        # An outcome that is open must be settled also after the feature was switched off.
        if not self.replies.enabled and args.command not in _ALSO_WHEN_OFF:
            raise ReplyRefused("customer_replies_not_configured")
        self.config = config
        self.desk = ApproverDesk(
            config, ApproverFile(self.replies.approver_file), console, DECISION_TYPE
        )

    def run(self) -> int:
        if self.args.command == "register":
            return register(self.desk, self.args.approver, self.args.by)
        return asyncio.run(self._with_sender())

    async def _with_sender(self) -> int:
        sender = build_sender(
            self.config, self.replies, partial(same_settings, self.args.config, self.config)
        )
        actions: dict[str, Callable[[ReplySender], Awaitable[int]]] = {
            "list": self._list,
            "status": self._status,
            "edit": self._edit,
            "reject": self._reject,
            "purge": self._purge,
            "approve": self._approve,
            "test-approve": self._test_approve,
            "check": self._check,
            "resolve": self._resolve,
            "cancel": self._cancel,
        }
        try:
            return await actions[self.args.command](sender)
        finally:
            await sender.gate.adapter.aclose()

    async def _list(self, sender: ReplySender) -> int:
        drafts = sender.records.drafts(self.args.ticket)
        found = [_summary(d, sender.records) for d in drafts]
        self.console.write(json.dumps(found, indent=2))
        return 0

    async def _status(self, sender: ReplySender) -> int:
        self._report(sender, sender.records.draft(self.args.reply_id))
        return 0

    async def _purge(self, sender: ReplySender) -> int:
        sender.records.purge()  # already done at start-up; the command exists for a scheduler
        self.console.write(json.dumps({"ok": True}))
        return 0

    async def _edit(self, sender: ReplySender) -> int:
        """Replace a prepared text; the new one passes the same checks and is not approved."""
        desk = ReplyDesk(sender.gate, sender.records, self.replies)
        result = await desk.edit(self.args.reply_id, _text_of(self.args.text_file))
        if result.draft is None:
            named = [f"character:{code_point(c)}" for c in result.lost_characters[:MOST_NAMED]]
            raise ReplyRefused(*result.stop_reasons, *result.problems, *named)
        self._report(sender, result.draft)
        return 0

    async def _reject(self, sender: ReplySender) -> int:
        if not _REASON.fullmatch(self.args.reason):
            raise UsageError("--reason must be a short label such as wrong_answer")
        return self._report(
            sender, sender.cancel(self.args.reply_id, f"rejected:{self.args.reason}")
        )

    async def _approve(self, sender: ReplySender) -> int:
        self.console.require_person()
        review = await sender.review(self.args.reply_id)
        self.console.require_width()
        show(self.console, review_lines(review))
        confirmed = _confirmed(self.console, review)
        self.console.require_width()
        approver = self._unlock("Passphrase to approve and send (empty to stop): ")
        approval = sender.approve(review, approver, confirmed)
        return self._report(sender, await sender.send(approval.approval_id, approver))

    def _unlock(self, prompt: str) -> PersonApprover:
        return unlock(self.desk, self.args.approver, prompt)

    async def _test_approve(self, sender: ReplySender) -> int:
        approver = ScriptedApprover(self.replies)
        review = await sender.review(self.args.reply_id)
        # Marked wording: refused in ``approve`` unless the script may confirm it.
        approval = sender.approve(review, approver, review.questions)
        return self._report(sender, await sender.send(approval.approval_id, approver))

    async def _check(self, sender: ReplySender) -> int:
        return self._report(sender, await sender.check(self.args.reply_id))

    async def _resolve(self, sender: ReplySender) -> int:
        self.console.require_person()
        approver = self._unlock("Passphrase to record the outcome: ")
        delivered = self.args.outcome == "delivered"
        sender.resolve(self.args.reply_id, approver, delivered=delivered)
        return await self._status(sender)

    async def _cancel(self, sender: ReplySender) -> int:
        return self._report(sender, sender.cancel(self.args.reply_id))

    def _report(self, sender: ReplySender, draft: Draft) -> int:
        self.console.write(json.dumps(_summary(draft, sender.records), indent=2))
        return 0 if draft.state in _DONE else 1


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def _parser() -> _Parser:
    parser = _Parser(prog="saf-cli reply", description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    help_texts = {
        "register": "add an approver (interactive)",
        "list": "show prepared and past replies (never their text)",
        "approve": "read one prepared reply, approve it and send it (interactive)",
        "test-approve": "scripted approval for test targets only",
        "check": "look for a reply whose outcome is open; never sends",
        "resolve": "record what the helpdesk shows for an AMBIGUOUS reply (interactive)",
        "cancel": "withdraw a prepared reply",
        "status": "show one reply and the steps it has passed",
        "edit": "replace a prepared text by the content of a file; sends nothing",
        "reject": "refuse a prepared reply with a reason",
        "purge": "remove expired texts and old rows",
    }
    options: dict[str, tuple[str, dict[str, Any]]] = {
        "register": ("--by", {"help": "existing approver who vouches (from the second on)"}),
        "list": ("--ticket", {}),
        "edit": ("--text-file", {"required": True, "type": Path}),
        "reject": ("--reason", {"required": True, "help": "short label, e.g. wrong_answer"}),
        "resolve": ("--outcome", {"required": True, "choices": ("delivered", "not-delivered")}),
    }
    for name, text in help_texts.items():
        command = commands.add_parser(name, help=text)
        command.add_argument("--config", type=Path, help="saf.yaml (default: SAF_CONFIG)")
        if name not in ("register", "purge", "list"):
            command.add_argument("--reply-id", required=True)
        if name in ("register", "approve", "resolve"):
            command.add_argument("--approver", required=True, help="opaque staff id")
        if name in options:
            flag, settings = options[name]
            command.add_argument(flag, **settings)
    return parser


def main(argv: Sequence[str], console: Console | None = None) -> int:
    """``argv`` starts with ``reply`` (handed over by ``saf-cli``)."""
    try:
        args = _parser().parse_args(argv[1:])
        return _Commands(load_config(args.config), args, console or Console()).run()
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
    except ReplyRefused as exc:
        print(json.dumps({"ok": False, "refused": list(exc.reasons)}), file=sys.stderr)
        return 1
    except InProgressError:  # another process is sending this reply right now
        print(json.dumps({"ok": False, "refused": ["in_progress"]}), file=sys.stderr)
        return 1
    except AdapterRegistryError as exc:  # names of settings and plugins only
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
    except AdapterError as exc:  # its message may hold ticket text: the class name only
        code = str(getattr(exc, "reason", type(exc).__name__))
        print(json.dumps({"ok": False, "error": code}), file=sys.stderr)
        return 2
    except UsageError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
