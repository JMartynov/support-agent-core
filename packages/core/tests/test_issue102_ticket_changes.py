"""A ticket is changed only after a person approved exactly this change."""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
import yaml
from h07_testkit import ALICE, BOB, TENANT, register_approvers, reply_ticket, run
from saf_adapter_sdk import (
    CanonicalDirectory,
    ChangeDisplay,
    FieldChange,
    MetadataPlan,
    NotFoundError,
    WriteTimeoutUnknownOutcome,
)
from saf_adapter_sdk.fake_extras import FakeFullAdapter
from saf_core.changes import ChangeDesk, ChangesConfig, ChangeState, ChangeStore
from saf_core.changes.applier import ChangeApplier
from saf_core.changes.screen import review_lines
from saf_core.changes.store import ChangeRecords, Outcome
from saf_core.llm_router.kill_switch import OrgKillSwitch
from saf_core.models import AuthContext
from saf_core.reliability.audit_trail import AuditTrailWriter
from saf_core.reliability.cli import main as saf_cli
from saf_core.reliability.ledger import ExecutionLedger, LedgerStatus
from saf_core.replies.cli import Console
from saf_core.replies.models import ReplyRefused
from saf_storage_sqlite import init_db

S = ChangeState
NAME = "Sam Example"
FIELDS = ("status_ref", "priority_ref", "group_ref", "assigned_staff_ref")
ON = "tenants:\n  tenant_test:\n    ai_enabled: true\n    ticket_changes_enabled: true\n"
CLOSE = (FieldChange(field="status_ref", old_value="open", new_value="closed"),)
ASSIGN = (FieldChange(field="assigned_staff_ref", old_value=None, new_value="staff_5"),)


class Bench:
    def __init__(self, root: Path, faults: tuple[str, ...] = (), **config: Any) -> None:
        self.root, self.now = root, datetime(2026, 6, 1, 12, tzinfo=UTC)
        self.adapter = FakeFullAdapter(tickets=[reply_ticket()], fault_injection=faults)
        self.adapter.now = self.clock
        self.adapter.list_directory_and_acl = self.directory  # type: ignore[method-assign]
        self.status_name = "Closed"
        self.switch = root / "kill_switch.yaml"
        self.switch.write_text(ON, encoding="utf-8")
        self.db = init_db(root / "core.db", fs_type_detector=lambda _p: "ext4")
        values = {
            "enabled": True,
            "fields": FIELDS,
            "database": root / "changes.db",
            "approver_file": register_approvers(root),
            **config,
        }
        self.config = ChangesConfig.model_validate(values)
        store = ChangeStore(self.config.database)
        self.records = ChangeRecords(store, AuditTrailWriter(self.db), TENANT, self.clock)
        self.ledger = ExecutionLedger(self.db, clock=self.clock)
        auth = AuthContext(tenant_id=TENANT, acl_scopes=("l1",))
        switch = OrgKillSwitch(self.switch)
        self.applier = ChangeApplier(
            self.adapter, auth, switch, self.records, self.ledger, self.config
        )

    def clock(self) -> datetime:
        return self.now

    async def directory(self) -> CanonicalDirectory:
        statuses = [{"ref": "open", "name": "Open"}, {"ref": "closed", "name": self.status_name}]
        return CanonicalDirectory.model_validate({"statuses": statuses})

    def propose(self, changes: tuple[FieldChange, ...] = CLOSE, *warnings: str) -> str:
        version = run(self.adapter.get_ticket_version("t1"))
        desk = ChangeDesk(self.records, self.config)
        return desk.propose("t1", version, changes, warnings).change_id

    def approved(self, changes: tuple[FieldChange, ...] = CLOSE) -> str:
        review = run(self.applier.review(self.propose(changes)))
        return self.applier.approve(review, ALICE).approval_id

    def apply(self, approval_id: str) -> Any:
        return run(self.applier.apply(approval_id, ALICE))

    def value(self, field: str = "status_ref") -> Any:
        return self.adapter._tickets["t1"].raw.get(field)

    def everything_stored(self) -> str:
        files = [p for p in self.root.iterdir() if p.is_file()]
        return "".join(p.read_bytes().decode("latin-1") for p in files)


@pytest.fixture
def b(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


def refused(call: Any) -> tuple[str, ...]:
    with pytest.raises(ReplyRefused) as caught:
        call()
    return caught.value.reasons


def test_an_approved_change_is_made_once(b: Bench) -> None:
    approval = b.approved()
    assert b.value() == "open" and b.adapter.post_calls == 0
    assert b.apply(approval).state == S.APPLIED
    assert b.value() == "closed" and b.adapter.post_calls == 1
    assert refused(lambda: b.apply(approval)) == ("approval_already_used",)
    assert b.adapter.post_calls == 1


def test_the_name_is_on_the_screen_only(b: Bench, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    review = run(b.applier.review(b.propose(ASSIGN, "stop_topic:legal")))
    text = "\n".join(review_lines(review))
    assert NAME in text and "staff_5" in text and "stop_topic:legal" in text
    assert "TEST system" in text
    assert b.apply(b.applier.approve(review, ALICE).approval_id).state == S.APPLIED
    assert b.value("assigned_staff_ref") == "staff_5"
    assert NAME not in repr(review) + caplog.text + b.everything_stored()


def test_a_person_without_a_name_is_not_assigned(b: Bench) -> None:
    b.adapter.staff_names = {}  # type: ignore[misc]
    change = b.propose(ASSIGN)
    assert refused(lambda: run(b.applier.review(change))) == ("person_without_a_name",)


def test_off_by_default(b: Bench) -> None:
    assert ChangesConfig().enabled is False and ChangesConfig().fields == ()
    change = b.propose()
    b.switch.write_text(ON.replace("ticket_changes_enabled: true", ""), encoding="utf-8")
    assert refused(lambda: run(b.applier.review(change))) == ("ticket_changes_off",)


def test_the_switch_counts_until_the_last_moment(b: Bench) -> None:
    approval = b.approved()
    b.switch.write_text("default:\n  ai_enabled: false\n", encoding="utf-8")
    assert refused(lambda: b.apply(approval)) == ("ticket_changes_off",)
    assert b.value() == "open"


def test_a_field_outside_the_list_is_refused(tmp_path: Path) -> None:
    b = Bench(tmp_path, fields=("priority_ref",))
    change = b.propose()
    assert refused(lambda: run(b.applier.review(change))) == ("field_not_enabled:status_ref",)


@pytest.mark.parametrize("when", ["before_review", "after_approval"])
def test_a_changed_ticket_ends_the_proposal(b: Bench, when: str) -> None:
    if when == "before_review":
        change = b.propose()
        b.adapter.add_customer_message("t1", "wait")
        reasons = refused(lambda: run(b.applier.review(change)))
    else:
        approval = b.approved()
        b.adapter.add_customer_message("t1", "wait")
        reasons = refused(lambda: b.apply(approval))
    assert reasons == ("ticket_version_changed",)
    assert b.records.drafts()[0].state == S.CANCELLED and b.value() == "open"


def test_times(b: Bench) -> None:
    review = run(b.applier.review(b.propose()))
    b.now += timedelta(minutes=16)
    assert refused(lambda: b.applier.approve(review, ALICE)) == ("review_expired",)
    approval = b.approved()
    b.now += timedelta(minutes=2)
    assert refused(lambda: b.apply(approval)) == ("approval_expired",)
    change = b.propose()
    b.now += timedelta(hours=5)
    assert refused(lambda: run(b.applier.review(change)))[1] == "state:EXPIRED"


def test_the_signature_covers_the_change_and_the_person(b: Bench) -> None:
    approval_id = b.approved()
    assert refused(lambda: run(b.applier.apply(approval_id, BOB))) == ("approval_not_valid",)
    approval = b.records.store.approval(TENANT, approval_id)
    assert approval is not None
    forged = approval.changes.replace("closed", "deleted")
    b.records.store.add_approval(replace(approval, approval_id="a2", changes=forged))
    assert refused(lambda: b.apply("a2")) == ("approval_not_valid",)
    assert b.adapter.post_calls == 0


def test_only_test_systems_unless_switched_off(tmp_path: Path) -> None:
    b = Bench(tmp_path)
    approval = b.approved()
    b.adapter.changes_are_test = False
    assert refused(lambda: b.apply(approval)) == ("not_a_test_target",)
    review = run(b.applier.review(b.propose()))
    assert "LIVE HELPDESK" in "\n".join(review_lines(review))
    assert refused(lambda: b.applier.approve(review, ALICE)) == ("not_a_test_target",)


def test_a_lost_answer_is_looked_up_and_not_repeated(tmp_path: Path) -> None:
    b = Bench(tmp_path, faults=("change_timeout_after_commit",))
    assert b.apply(b.approved()).state == S.APPLIED
    assert b.adapter.post_calls == 1


def test_a_change_that_is_not_seen_needs_a_person(b: Bench) -> None:
    async def lost(request: Any, _still_allowed: Any) -> Any:
        b.adapter.post_calls += 1
        raise WriteTimeoutUnknownOutcome(request.correlation_id)

    approval = b.approved()
    b.adapter.apply_metadata_change = lost  # type: ignore[method-assign, assignment]
    change = b.apply(approval)
    assert change.state == S.UNKNOWN
    with pytest.raises(ReplyRefused, match="another_change_unsettled"):
        b.propose(ASSIGN)
    b.now += timedelta(hours=1)
    assert run(b.applier.check(change.change_id)).state == S.AMBIGUOUS
    assert b.adapter.post_calls == 1
    done = b.applier.resolve(change.change_id, ALICE, applied=False)
    assert done.state == S.NOT_APPLIED


def test_a_refusal_of_the_helpdesk_changes_nothing(b: Bench) -> None:
    approval = b.approved()

    async def describe(*_: Any) -> ChangeDisplay:
        b.adapter.apply_fields = frozenset({"priority_ref"})
        return ChangeDisplay(is_test_target=True, system_id="fake_1")

    b.adapter.describe_metadata_change = describe  # type: ignore[method-assign, assignment]
    assert refused(lambda: b.apply(approval)) == ("field_not_enabled:status_ref",)
    assert b.value() == "open" and b.records.drafts()[0].state == S.PREPARED


def test_no_audit_record_no_change(b: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    approval = b.approved()

    def broken(*_: Any, **__: Any) -> None:
        raise OSError("disk")

    monkeypatch.setattr(b.records, "record", broken)
    with pytest.raises(OSError, match="disk"):
        b.apply(approval)
    assert b.value() == "open" and b.adapter.post_calls == 0


def test_an_interrupted_process_changes_nothing_later(b: Bench) -> None:
    approval_id = b.approved()
    approval = b.records.store.approval(TENANT, approval_id)
    assert approval is not None
    b.records.store.consume(approval, b.now)
    b.now += timedelta(hours=1)
    assert run(b.applier.check(approval.change_id)).state == S.NOT_APPLIED


def test_a_new_proposal_replaces_the_waiting_one(b: Bench) -> None:
    first, again, second = b.propose(), b.propose(), b.propose(ASSIGN)
    assert first == again != second
    assert {d.change_id: d.state for d in b.records.drafts()} == {
        first: S.CANCELLED,
        second: S.PREPARED,
    }


# ---------------------------------------------------------------------- command
class Person:
    def __init__(self, *answers: str, interactive: bool = True, columns: int = 80) -> None:
        self.answers, self.lines = list(answers), []  # type: ignore[var-annotated]
        self.console = Console(
            interactive=lambda: interactive,
            passphrase=lambda _: self.answers.pop(0),
            write=self.lines.append,
            ask=lambda _: "",
            columns=lambda: columns,
        )


PASS = "FAKE correct horse battery"  # noqa: S105 - test value


def install(b: Bench, monkeypatch: pytest.MonkeyPatch, **section: Any) -> list[str]:
    path = b.root / "saf.yaml"
    values = {"enabled": True, "fields": list(FIELDS), "database": "changes.db", **section}
    config = {
        "adapter": {"plugin": "fake"},
        "core": {"kill_switch_file": "kill_switch.yaml"},
        "mcp": {"tenant_id": TENANT, "acl_scopes": ["l1"], "database": "core.db"},
        "ticket_changes": values,
    }
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    monkeypatch.setattr("saf_core.changes.cli.load_configured_adapter", lambda _: b.adapter)
    b.now = datetime.now(UTC)
    return ["--config", str(path)]


def command(monkeypatch: pytest.MonkeyPatch, person: Person, *args: str) -> int:
    monkeypatch.setattr("saf_core.changes.cli.Console", lambda: person.console)
    return saf_cli(["change", *args])


def test_the_command(b: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    config = install(b, monkeypatch)
    alice = ("--approver", "staff_alice", *config)
    assert command(monkeypatch, Person(PASS, PASS), "register", *alice) == 0
    change = ("--change-id", b.propose(ASSIGN))
    assert command(monkeypatch, Person(interactive=False), "approve", *change, *alice) == 1
    assert command(monkeypatch, Person(columns=60), "approve", *change, *alice) == 1
    assert command(monkeypatch, Person("wrong passphrase"), "approve", *change, *alice) == 1
    assert command(monkeypatch, Person(""), "approve", *change, *alice) == 1
    assert b.adapter.post_calls == 0
    person = Person(PASS)
    assert command(monkeypatch, person, "approve", *change, *alice) == 0
    assert NAME in "\n".join(person.lines) and NAME not in person.lines[-1]
    assert json.loads(person.lines[-1])["state"] == "APPLIED"
    listing = Person()
    assert command(monkeypatch, listing, "list", *config) == 0
    assert NAME not in listing.lines[0] and "staff_5" not in listing.lines[0]
    assert NAME not in b.everything_stored()


def test_what_the_command_does_while_the_feature_is_off(
    b: Bench, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An open outcome can still be settled; nothing can be approved."""
    config = install(b, monkeypatch)
    alice = ("--approver", "staff_alice", *config)
    assert command(monkeypatch, Person(PASS, PASS), "register", *alice) == 0
    waiting = b.propose()
    b.records.store.settle(b.records.draft(waiting), Outcome(S.AMBIGUOUS), {S.PREPARED}, b.now)
    install(b, monkeypatch, enabled=False)
    b.switch.write_text("default:\n  ai_enabled: false\n", encoding="utf-8")
    where = ("--change-id", waiting)
    assert command(monkeypatch, Person(), "approve", *where, *alice) == 1
    assert "ticket_changes_not_configured" in capsys.readouterr().err
    assert command(monkeypatch, Person(), "check", *where, *config) == 1  # nothing was sent
    done = ("resolve", *where, "--outcome", "applied", *alice)
    key = b.applier._key(b.records.draft(waiting))
    b.ledger.acquire(key, "x", waiting)
    b.ledger.transition(key, LedgerStatus.AMBIGUOUS, {LedgerStatus.PENDING})
    assert command(monkeypatch, Person(PASS), *done) == 0
    assert b.records.draft(waiting).state == S.APPLIED


def test_settings_that_change_before_the_passphrase_count(
    b: Bench, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = install(b, monkeypatch)
    alice = ("--approver", "staff_alice", *config)
    assert command(monkeypatch, Person(PASS, PASS), "register", *alice) == 0
    person = Person()

    def passphrase(_: str) -> str:
        install(b, monkeypatch, enabled=False)
        return PASS

    person.console = replace(person.console, passphrase=passphrase)
    assert command(monkeypatch, person, "approve", "--change-id", b.propose(), *alice) == 1
    assert "settings_changed" in capsys.readouterr().err
    assert b.value() == "open" and b.adapter.post_calls == 0


# ------------------------------------------------------------- findings of the security review
def test_the_switch_stops_a_change_inside_the_connector(b: Bench) -> None:
    approval = b.approved()
    check = b.adapter._require_in_time

    def slow(request: Any) -> None:  # the switch is used while the connector still looks
        check(request)
        b.switch.write_text("default:\n  ai_enabled: false\n", encoding="utf-8")

    b.adapter._require_in_time = slow  # type: ignore[method-assign]
    assert refused(lambda: b.apply(approval)) == ("ticket_changes_off",)
    assert b.value() == "open" and b.adapter.post_calls == 0


def test_a_name_cannot_pretend_to_be_another_id(b: Bench) -> None:
    false_name = "Sam Example (id staff_1)" + " x" * 200
    b.adapter.staff_names = {"staff_5": false_name}  # type: ignore[misc]
    lines = review_lines(run(b.applier.review(b.propose(ASSIGN))))
    first = next(i for i, line in enumerate(lines) if line.startswith("NEW"))
    assert lines[first] == "NEW id    1 | staff_5"
    assert sum(line.startswith("NEW name") for line in lines) == 3  # 100 characters and "cut"
    assert f"NEW name (cut, {len(false_name)} characters)" in lines


def test_the_screen_says_that_a_ticket_is_closed(b: Bench) -> None:
    lines = review_lines(run(b.applier.review(b.propose())))
    assert "This closes the ticket." in lines
    assert "NOW state: open" in lines and "NEW state: closed" in lines
    assert "This closes" not in str(review_lines(run(b.applier.review(b.propose(ASSIGN)))))


def test_a_status_without_a_name_is_refused(b: Bench) -> None:
    b.status_name = " "
    change = b.propose()
    assert refused(lambda: run(b.applier.review(change))) == ("status_without_a_name",)


def test_the_approval_is_for_one_installation(b: Bench) -> None:
    approval = b.approved()
    b.adapter.system_id = "fake_2"
    assert refused(lambda: b.apply(approval)) == ("target_changed",)
    b.adapter.system_id = ""
    change = b.propose()
    assert refused(lambda: run(b.applier.review(change))) == ("system_unknown",)
    assert b.value() == "open"


def test_the_signature_covers_the_installation(b: Bench) -> None:
    approval = b.records.store.approval(TENANT, b.approved())
    assert approval is not None
    other = replace(approval, approval_id="a2", system_id="fake_2")
    b.records.store.add_approval(other)
    assert other.signed_bytes() != replace(approval, approval_id="a2").signed_bytes()
    assert refused(lambda: b.apply("a2")) == ("approval_not_valid",)


def test_a_database_from_before_the_installation_was_signed(b: Bench) -> None:
    path = b.records.store.path
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("ALTER TABLE change_approvals DROP COLUMN system_id")
    b.records.store = ChangeStore(path)
    assert b.apply(b.approved()).state == S.APPLIED


@pytest.mark.parametrize("is_there", [True, False])
def test_only_a_missing_ticket_ends_the_proposal(
    b: Bench, is_there: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    change = b.propose()

    async def missing(*_: object) -> Any:
        raise NotFoundError("thread")

    monkeypatch.setattr("saf_core.gone.asyncio.sleep", AsyncMock())
    monkeypatch.setattr(b.adapter, "get_ticket_bundle", missing)
    if not is_there:
        monkeypatch.setattr(b.adapter, "get_ticket_version", missing)
    with pytest.raises(NotFoundError):
        run(b.applier.review(change))
    assert b.records.draft(change).state == (S.PREPARED if is_there else S.CANCELLED)


def test_a_refused_plan_is_no_proof_of_a_change(b: Bench) -> None:
    draft = b.records.draft(b.propose())

    async def plan(ticket_id: str, _patch: Any) -> MetadataPlan:
        return MetadataPlan(ticket_id=ticket_id, version_token="v", refused=("locked",))  # noqa: S106

    b.adapter.plan_metadata_change = plan  # type: ignore[method-assign, assignment]
    assert run(b.applier.is_done(draft)) is False


def test_an_approval_with_an_unknown_field_changes_nothing(b: Bench) -> None:
    """A newer program may have limited it."""
    approval = b.approved()
    with b.records.store._transaction() as conn:
        conn.execute("ALTER TABLE change_approvals ADD COLUMN only_queue TEXT")
    assert refused(lambda: b.apply(approval)) == ("approval_from_newer_version",)
    assert b.value() == "open" and b.adapter.post_calls == 0
