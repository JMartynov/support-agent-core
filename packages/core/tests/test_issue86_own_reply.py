"""Issue #86: an approved reply that this installation sent does not start another run."""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from core_testkit import Harness, rule_based, ticket
from h07_testkit import START, TENANT, TEXT, ReplyBench, policy, reply_ticket, run
from saf_adapter_sdk import CanonicalTicketBundle
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core import AgentRunner, AuthContext, CoreSettings, RunOutcome, TicketEvent
from saf_core.replies import ReplyState

AUTH = AuthContext(tenant_id=TENANT, acl_scopes=("l1",))


class _Helpdesk(FakeReplyAdapter):
    """As the real adapters: a sent reply is an ordinary message of the staff, and the timeline
    has other ids than the replies."""

    knows_replies = True

    def _append(self, t: Any, kind: str, body: str, **extra: Any) -> str:
        extra.pop("is_agent_action", None)
        return super()._append(t, kind, body, **extra)

    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        bundle = await super().get_ticket_bundle(ticket_id)
        entries = [
            e.model_copy(
                update={
                    "entry_id": f"timeline:{e.entry_id}",
                    "message_ref": e.message_ref if self.knows_replies else None,
                }
            )
            for e in bundle.entries
        ]
        return bundle.model_copy(update={"entries": entries})


class Office:
    """The loop for unattended runs and the desk for replies, with one database."""

    def __init__(self, root: Path, *faults: str) -> None:
        self.helpdesk = _Helpdesk(
            tickets=[reply_ticket()], fault_injection=faults, test_recipients=["contact_a"]
        )
        self.bench = ReplyBench(root / "desk", adapter=self.helpdesk)
        self.runner = self.new_runner(self.bench)
        self.events = 0

    def new_runner(self, bench: ReplyBench) -> AgentRunner:
        return AgentRunner(self.helpdesk, bench.db, CoreSettings(policy=policy()), None)

    def change(self, runner: AgentRunner | None = None) -> RunOutcome:
        self.events += 1
        event = TicketEvent(event_id=f"ev{self.events}", ticket_id="t1")
        return run((runner or self.runner).run(event, AUTH, START))

    def reply(self) -> Any:
        return self.bench.send(self.bench.approve(self.bench.prepare()))

    @property
    def notes(self) -> int:
        return self.helpdesk.post_calls


def skipped(out: RunOutcome) -> bool:
    return "skipped_echo" in out.flags


@pytest.fixture
def office(tmp_path: Path) -> Office:
    office = Office(tmp_path)
    assert office.change().outcome == "SUCCEEDED" and office.notes == 1
    return office


def test_the_own_reply_starts_no_run_and_no_note(office: Office) -> None:
    assert office.reply().state == ReplyState.SENT
    out = office.change()
    assert skipped(out) and out.already_existed and office.notes == 1
    assert skipped(office.change()) and office.notes == 1


def test_several_own_replies_in_a_row(office: Office) -> None:
    office.reply()
    office.bench.wait(60)
    draft = office.bench.prepare("Hello,\n\nplease also restart the program.\n\nBest regards")
    office.bench.send(office.bench.approve(draft))
    assert len(office.bench.sent) == 2
    assert skipped(office.change()) and office.notes == 1


def test_the_same_text_of_a_colleague_starts_a_run(office: Office) -> None:
    office.reply()
    office.change()
    ticket = office.helpdesk._ticket("t1")
    office.helpdesk._append(ticket, "staff", TEXT, author_ref="staff_2")
    out = office.change()
    assert not skipped(out) and not out.already_existed and office.notes == 2


def test_the_answer_of_the_customer_starts_a_run(office: Office) -> None:
    office.reply()
    office.helpdesk.add_customer_message("t1", "It still fails.")
    out = office.change()
    assert not skipped(out) and not out.already_existed and office.notes == 2


def test_a_message_that_crossed_the_reply_is_not_lost(tmp_path: Path) -> None:
    office = Office(tmp_path, "reply_crossed")
    office.change()
    office.reply()
    kinds = [e.kind for e in run(office.helpdesk.get_ticket_bundle("t1")).entries]
    assert kinds == ["client", "internal_note", "client", "staff"]
    out = office.change()
    assert not skipped(out) and not out.already_existed and office.notes == 2
    assert skipped(office.change()) and office.notes == 2


def test_a_change_by_a_colleague_starts_a_run_but_no_second_note(office: Office) -> None:
    office.reply()
    sent = run(office.helpdesk.get_ticket_bundle("t1")).entries[-1]
    change = {
        "event_type": "status_change",
        "field": "status",
        "old_value": "open",
        "new_value": "waiting",
    }
    at = sent.created_at + timedelta(seconds=1)
    office.helpdesk._ticket("t1").raw["audit"] = [
        {"event_id": "a1", "ticket_id": "t1", **change, "actor_ref": "staff_2", "occurred_at": at}
    ]
    out = office.change()
    assert not skipped(out) and out.already_existed and office.notes == 1


def test_a_reply_before_the_first_run_does_not_hide_the_question(tmp_path: Path) -> None:
    office = Office(tmp_path)
    office.reply()
    assert not skipped(office.change()) and office.notes == 1
    assert skipped(office.change()) and office.notes == 1


def test_an_unknown_outcome_counts_only_after_it_is_settled(tmp_path: Path) -> None:
    office = Office(tmp_path, "reply_timeout_after_commit")
    office.change()
    draft = office.bench.prepare()
    office.bench.send(office.bench.approve(draft))
    conn = office.bench.db.connect()
    conn.execute(
        "UPDATE execution_ledger SET status = 'AMBIGUOUS' WHERE correlation_id LIKE 'reply%'"
    )
    conn.close()
    assert not skipped(office.change()) and office.notes == 2


def test_another_database_does_not_know_the_reply(office: Office, tmp_path: Path) -> None:
    office.reply()
    other = office.new_runner(office.bench.peer("other"))
    assert not office.change(other).already_existed and office.notes == 2


def test_a_step_that_is_no_reply_does_not_count(office: Office) -> None:
    """Ids of notes and messages can be equal in some helpdesks."""
    office.reply()
    conn = office.bench.db.connect()
    conn.execute(
        "UPDATE execution_ledger SET correlation_id = 'saf-1' WHERE correlation_id LIKE 'reply%'"
    )
    conn.close()
    assert not office.change().already_existed and office.notes == 2


def test_an_adapter_without_the_reference_works_as_before(office: Office) -> None:
    office.helpdesk.knows_replies = False
    office.reply()
    assert not office.change().already_existed and office.notes == 2


def test_the_reference_of_a_message_reaches_no_model_and_no_record(tmp_path: Path) -> None:
    """It only links a message to the ledger; as evidence it could prove a number in a draft."""
    raw = ticket("t1", "Cannot connect", "Connecting with an SRV string fails.")
    raw["entries"][0]["message_ref"] = "REF-4711"
    llm = rule_based()
    h = Harness(tmp_path, [raw], llm)
    assert h.bundle("t1").entries[0].message_ref == "REF-4711"
    h.run("t1")
    prompts = [str(r) for r in llm.requests]
    assert prompts and not [p for p in prompts if "REF-4711" in p or "message_ref" in p]
    with sqlite3.connect(h.db.path) as conn:
        assert "REF-4711" not in "\n".join(conn.iterdump())
    assert "REF-4711" not in str(h.notes("t1"))
