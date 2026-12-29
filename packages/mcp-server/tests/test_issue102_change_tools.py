"""Issue #102: the model may propose a ticket change; it can neither approve nor make one."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import AUTH, CLEAN, Harness, list_tools, run_sync
from saf_adapter_sdk.fake_extras import FakeFullAdapter
from saf_core.changes import ChangesConfig
from saf_core.llm_router.kill_switch import OrgKillSwitch
from saf_mcp_server import tools_changes
from saf_mcp_server.gone import own_work
from saf_mcp_server.server import build_server
from saf_mcp_server.service import McpBackend

FIELDS = ("status_ref", "priority_ref", "assigned_staff_ref")


class ChangeHarness(Harness):
    def __init__(self, root: Path, *, on: bool = True, **config: Any) -> None:
        super().__init__(root, [CLEAN], auth=replace_staff("staff_5"))
        self.adapter = FakeFullAdapter(tickets=[CLEAN])
        self.backend = self.laptop("laptop_c")
        switch = root / "kill.yaml"
        tenant = {"ai_enabled": True, "ticket_changes_enabled": on}
        switch.write_text(json.dumps({"tenants": {AUTH.tenant_id: tenant}}), encoding="utf-8")
        self.backend.kill_switch = OrgKillSwitch(switch)
        values = {"enabled": True, "fields": FIELDS, "database": root / "changes.db", **config}
        tools_changes.enable(self.backend, ChangesConfig.model_validate(values))
        self.server = build_server(self.backend)

    def propose(self, **content: Any) -> dict[str, Any]:
        ticket = {"ticket_id": CLEAN["ticket_id"]}
        seen = self.ok("read_ticket:messages", ticket)
        args = {**ticket, "correlation_id": seen["correlation_id"], "content": content}
        return self.ok("write_note:second_level", args)

    def states(self) -> list[dict[str, Any]]:
        found = self.ok("read_ticket:changes", {"ticket_id": CLEAN["ticket_id"]})
        return list(found["changes"])


def replace_staff(ref: str | None) -> Any:
    if hasattr(AUTH, "model_copy"):
        return AUTH.model_copy(update={"staff_ref": ref})
    return replace(AUTH, staff_ref=ref)


@pytest.fixture
def h(tmp_path: Path) -> ChangeHarness:
    return ChangeHarness(tmp_path)


def raw(h: ChangeHarness) -> dict[str, Any]:
    return dict(h.adapter._tickets[CLEAN["ticket_id"]].raw)


def test_off_by_default_nothing_is_offered(tmp_path: Path) -> None:
    plain = Harness(tmp_path, [CLEAN])
    tools_changes.enable(plain.backend, ChangesConfig())
    assert plain.backend.changes is None
    texts = str([(t.description, t.input_schema) for t in run_sync(list_tools(plain.server))])
    assert "changes" not in json.dumps(texts).split("parts")[1].split("Default")[0]
    assert "approve it, in a terminal" not in texts


def test_a_proposal_is_stored_and_changes_nothing(h: ChangeHarness) -> None:
    before = raw(h)
    out = h.propose(status_ref="closed", assigned_staff_ref="me")
    assert out["status"] == "DRY_RUN" and "saf-cli change approve" in out["next_step"]
    assert raw(h) == before
    (state,) = h.states()
    assert state["state"] == "PREPARED"
    assert sorted(state["fields"]) == ["assigned_staff_ref", "status_ref"]
    assert "Sam Example" not in str(out) + str(state) + "".join(h.notes(CLEAN["ticket_id"]))
    assert {c["proposed"] for c in out["plan"]} == {"closed", "staff_5"}


def test_no_tool_was_added_and_none_can_approve(h: ChangeHarness, tmp_path: Path) -> None:
    (tmp_path / "p").mkdir()
    plain = run_sync(list_tools(Harness(tmp_path / "p", [CLEAN]).server))
    names = {t.name for t in run_sync(list_tools(h.server))}
    assert names == {t.name for t in plain}


def test_a_field_that_is_off_is_named(h: ChangeHarness) -> None:
    out = h.propose(priority_ref="high", group_ref="other", tags=["x"])
    assert "group_ref, tags" in out["next_step"]
    assert h.states()[0]["fields"] == ["priority_ref"]


def test_the_emergency_switch_stops_proposals(tmp_path: Path) -> None:
    h = ChangeHarness(tmp_path, on=False)
    out = h.propose(status_ref="closed")
    assert "ticket_changes_off" in out["next_step"] and h.states() == []


def test_a_change_is_not_ended_as_an_open_note(h: ChangeHarness) -> None:
    h.propose(status_ref="closed")
    work = own_work(h.backend, CLEAN["ticket_id"])
    assert work is None or not [ref for ref in work.notes if ref.startswith("change_")]


def test_a_proposal_that_cannot_be_stored_leaves_one_note(
    h: ChangeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    assert h.backend.changes is not None
    monkeypatch.setattr(h.backend.changes.records.store, "propose", broken)
    out = h.propose(status_ref="closed")
    assert out["status"] == "DRY_RUN" and out["note_id"]
    assert "do not write the note again" in out["next_step"]
    assert len(h.notes(CLEAN["ticket_id"])) == 1


def test_planning_keeps_to_the_limits_of_the_helpdesk(
    h: ChangeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    guarded, inside = McpBackend.guarded, [False]
    planned: list[bool] = []
    adapter: Any = h.adapter
    plan = adapter.plan_metadata_change

    async def watched(self: McpBackend, op: Any) -> Any:
        inside[0] = True
        try:
            return await guarded(self, op)
        finally:
            inside[0] = False

    async def noticed(*args: Any) -> Any:
        planned.append(inside[0])
        return await plan(*args)

    monkeypatch.setattr(McpBackend, "guarded", watched)
    monkeypatch.setattr(h.adapter, "plan_metadata_change", noticed)
    h.propose(status_ref="closed")
    assert planned == [True]
