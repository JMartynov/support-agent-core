"""Neutral helpers for the customer-reply tests: a fake helpdesk with threads, a movable
clock, one engineer's desk and the approver's sender."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TypeVar

from saf_adapter_sdk import CanonicalKnowledgeItem
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core import AuthContext, CoreSettings, OrgKillSwitch
from saf_core.config import PolicyFile
from saf_core.knowledge.engine import KnowledgeEngine
from saf_core.models import DraftReplyProposal
from saf_core.reliability import AuditTrailWriter, ExecutionLedger
from saf_core.replies import (
    Draft,
    RepliesConfig,
    ReplyDesk,
    ReplyGate,
    ReplyRecords,
    ReplyRules,
    ReplyStore,
)
from saf_core.replies.config import ScriptedApproverSection
from saf_core.replies.sender import ReplySender
from saf_storage_sqlite import init_db
from saf_testkit.approvers import made_up_approvers

T = TypeVar("T")
TENANT = "tenant_test"
START = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
TEXT = "Hello,\n\nplease check that DNS can resolve the SRV record of your cluster.\n\nBest regards"
SWITCH_ON = "tenants:\n  tenant_test:\n    ai_enabled: true\n    customer_replies_enabled: true\n"
KEYWORDS = {
    "connectivity_dns": [r"\bsrv\b", r"cannot connect"],
    "billing_refund": [r"\brefund", r"money back"],
    "licensing_transfer": [r"transfer (?:my |the )?licen[cs]e"],
    "access_reset": [r"reset (?:my |the )?(?:access|password)"],
    "gdpr_delete": [r"delete (?:all )?my (?:personal )?data"],
}


def register_approvers(root: Path) -> Path:
    """The file for ``approver_file``, with ``ALICE`` and ``BOB``. Both have every right."""
    path = root / "bench_approvers.json"
    made_up_approvers(path, "staff_alice", "staff_bob")
    return path


with TemporaryDirectory() as _folder:
    ALICE, BOB = made_up_approvers(Path(_folder) / "approvers.json", "staff_alice", "staff_bob")


def run(coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def policy(**extra: Any) -> PolicyFile:
    values = {"topics": {"connectivity_dns": {"risk": "LOW"}}, "topic_keywords": KEYWORDS}
    return PolicyFile.model_validate({**values, **extra})


def reply_ticket(body: str = "querySrv ENOTFOUND on connect", **extra: Any) -> dict[str, Any]:
    first = {"entry_id": "e1", "kind": "client", "channel": "chat", "body": body}
    return {
        "ticket_id": "t1",
        "subject": "Cannot connect",
        "status_ref": "open",
        "requester_ref": "contact_a",
        "acl_scope": "l1",
        "created_at": START - timedelta(hours=2),
        "entries": [{**first, "created_at": START - timedelta(hours=2)}, *extra.pop("entries", ())],
        **extra,
    }


def article(item_id: str, body: str, **extra: Any) -> CanonicalKnowledgeItem:
    values = {
        "id": item_id,
        "source_type": "article",
        "title": "Article",
        "body": body,
        "visibility": "public",
        "status": "active",
        "language": "en",
        "effective_from": date(2025, 1, 1),
        "source_updated_at": START - timedelta(days=90),
    }
    return CanonicalKnowledgeItem.model_validate({**values, **extra})


ARTICLES = [
    article("kb_dns", "See https://docs.example.test/dns for the steps."),
    article("kb_private", "Internal steps.", visibility="internal"),
]


@dataclass
class ReplyBench:
    """One local installation. ``peer`` adds a second one on the same helpdesk."""

    root: Path
    ticket: dict[str, Any] = field(default_factory=reply_ticket)
    faults: tuple[str, ...] = ()
    config: dict[str, Any] = field(default_factory=dict)
    policy: PolicyFile = field(default_factory=policy)
    adapter: Any = None

    def __post_init__(self) -> None:
        self.root.mkdir(exist_ok=True)
        self.now = START
        if self.adapter is None:
            self.adapter = FakeReplyAdapter(
                tickets=[self.ticket], fault_injection=self.faults, test_recipients=["contact_a"]
            )
        if isinstance(self.adapter, FakeReplyAdapter):
            self.adapter.now = self.clock
        self.switch = self.root / "kill_switch.yaml"
        self.switch.write_text(SWITCH_ON, encoding="utf-8")
        self.db = init_db(self.root / "core.db", fs_type_detector=lambda _p: "ext4")
        files: dict[str, Any] = {
            "database": self.root / "replies.db",
            "approver_file": register_approvers(self.root),
        }
        self.replies = RepliesConfig(enabled=True, **files, **self.config)
        auth = AuthContext(tenant_id=TENANT, acl_scopes=("l1",))
        core = CoreSettings(policy=self.policy)
        rules = ReplyRules(auth, core, OrgKillSwitch(self.switch), self.replies)
        knowledge = KnowledgeEngine(self.db)
        knowledge.sync(TENANT, ARTICLES)
        self.gate = ReplyGate(self.adapter, knowledge, rules, self.clock)
        self.store = ReplyStore(self.replies.database)
        self.records = ReplyRecords(self.store, AuditTrailWriter(self.db), TENANT, self.clock)
        self.desk = ReplyDesk(self.gate, self.records, self.replies)
        self.ledger = ExecutionLedger(self.db, clock=self.clock)
        self.sender = ReplySender(self.gate, self.records, self.ledger, self.replies)

    def clock(self) -> datetime:
        return self.now

    def wait(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    def peer(self, name: str) -> ReplyBench:
        return ReplyBench(self.root / name, adapter=self.adapter)

    def propose(self, text: str = TEXT, **cited: Any) -> Any:
        proposal = DraftReplyProposal(text=text, **cited)
        return run(self.desk.prepare("t1", proposal))

    def prepare(self, text: str = TEXT, **cited: Any) -> Draft:
        result = self.propose(text, **cited)
        assert result.draft is not None, result
        return result.draft  # type: ignore[no-any-return]

    def approve(self, draft: Draft, approver: Any = ALICE) -> str:
        review = run(self.sender.review(draft.reply_id))
        return self.sender.approve(review, approver).approval_id

    def send(self, approval_id: str, approver: Any = ALICE) -> Draft:
        return run(self.sender.send(approval_id, approver))

    def check(self, draft: Draft) -> Draft:
        return run(self.sender.check(draft.reply_id))

    @property
    def sent(self) -> list[str]:
        return self.adapter.replies("t1")  # type: ignore[no-any-return]

    def sql(self, statement: str, *params: object) -> None:
        with self.store._connect() as conn:
            conn.execute(statement, params)

    def audit_json(self) -> list[str]:
        conn = self.db.connect()
        try:
            rows = conn.execute("SELECT decision_json FROM audit_trail_decisions ORDER BY seq")
            return [str(r[0]) for r in rows]
        finally:
            conn.close()


SCRIPTED = {"scripted_approver": ScriptedApproverSection(enabled=True)}
