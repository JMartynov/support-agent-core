"""Sessions of a run: billing judged after each, and no session after a stop.

Nothing calls a real model. The guard tests replace the driver; the last ones start the real CLI
against the fake API on 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fake_helpdesk import install, needs_cli
from saf_testkit import driver, reader, sessions
from saf_testkit.billing import OFFICIAL_BASE_URL, TOKEN_VAR
from saf_testkit.fake_api import OVERAGE_ALLOWED, SAFE_HEADERS, FakeApi
from saf_testkit.models import AgentTrace, Billing, ToolCall
from saf_testkit.samples import FAKE_TOKEN
from saf_testkit.session_view import SessionView
from saf_testkit.sessions import ClaudeStop, Job, Sessions
from saf_testkit.usage import PROGRESS, Budget, Progress, UsagePause

SAFE = Billing(
    events=1,
    status="allowed",
    overage_status="rejected",
    utilization={"five_hour": 0.1, "seven_day": 0.4},
)
INPUT = reader.ReaderInput("Sign-in", "It fails.", (), "Please try again.")


class Driver:
    """Stands in for ``driver.run_agent``: gives one trace and keeps what it was asked."""

    def __init__(self, **trace: Any) -> None:
        self.trace = AgentTrace(
            **{
                "agent": "a",
                "billing": SAFE,
                "cost_estimate_usd": 0.1,
                "result_subtype": "success",
                **trace,
            }
        )
        self.runs: list[tuple[driver.AgentRun, str]] = []

    async def run_agent(self, run: driver.AgentRun, token: str, _: list[Any]) -> AgentTrace:
        self.runs.append((run, token))
        return self.trace


def _with(monkeypatch: pytest.MonkeyPatch, **trace: Any) -> Driver:
    fake = Driver(**trace)
    monkeypatch.setattr(driver, "run_agent", fake.run_agent)
    return fake


def _progress(folder: Path) -> Progress:
    return Progress.start(folder / PROGRESS, "run1", {"commits": {"core": "1"}})


def _job(tmp_path: Path) -> Job:
    return Job("first", "Work on ticket 1.", tmp_path / "saf.yaml")


@pytest.fixture
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Only a synthetic token, whatever the developer's own environment holds."""
    import os

    for name in list(os.environ):
        if name.upper().startswith(("ANTHROPIC_", "CLAUDE_CODE_")):
            monkeypatch.delenv(name)
    monkeypatch.setattr(driver, "load_token", lambda _: FAKE_TOKEN)
    return monkeypatch


# ------------------------------------------------------------------ after a session


def _billing(**changes: Any) -> Billing:
    return SAFE.model_copy(update=changes)


@pytest.mark.parametrize(
    ("trace", "why"),
    [
        ({"billing": _billing(overage_status="allowed")}, "PAID_USAGE_BLOCKED"),
        ({"billing": _billing(using_overage=True)}, "PAID_USAGE_BLOCKED"),
        ({"billing": _billing(overage_unconfirmed=True)}, "PAID_USAGE_BLOCKED"),
        ({"billing": Billing()}, "BILLING_NOT_VERIFIED"),
        ({"billing": _billing(utilization={"five_hour": 0.1})}, "BILLING_NOT_VERIFIED"),
        ({"stop": "AUTH_SOURCE", "stop_detail": "another sign-in"}, "AUTH_SOURCE"),
        ({"stop": "ERROR", "stop_detail": "the server is missing"}, "ERROR"),
    ],
)
def test_possible_paid_use_or_no_proof_ends_the_run(
    trace: dict[str, Any], why: str, monkeypatch: Any, tmp_path: Path
) -> None:
    fake = _with(monkeypatch, **trace)
    for of_the_reader in (False, True):
        fake.runs.clear()
        claude = Sessions(tmp_path)
        with pytest.raises(ClaudeStop, match=why) as stopped:
            asyncio.run(_one(claude, tmp_path, of_the_reader))
        assert stopped.value.view is not None and stopped.value.view.trace is fake.trace
        assert claude.budget.sessions == 1 and claude.budget.verified == 0
        with pytest.raises(ClaudeStop, match="no more sessions"):  # even if the caller goes on
            asyncio.run(_one(claude, tmp_path, of_the_reader))
        assert len(fake.runs) == 1


async def _one(claude: Sessions, folder: Path, of_the_reader: bool) -> None:
    await (claude.read(INPUT, {}) if of_the_reader else claude.agent(_job(folder)))


@pytest.mark.parametrize(
    ("trace", "why"),
    [
        ({"billing": _billing(status="rejected")}, "limit is reached"),
        ({"stop": "LIMIT_REACHED", "stop_detail": "five_hour"}, "limit is reached"),
        ({"billing": _billing(utilization={"five_hour": 0.81, "seven_day": 0.1})}, "ceiling 0.80"),
    ],
)
def test_a_limit_pauses_the_run(
    trace: dict[str, Any], why: str, monkeypatch: Any, tmp_path: Path
) -> None:
    fake, claude = _with(monkeypatch, **trace), Sessions(tmp_path)
    for expected in (why, "no more sessions"):
        with pytest.raises(UsagePause, match=expected):
            asyncio.run(claude.agent(_job(tmp_path)))
    assert len(fake.runs) == 1


def test_paid_use_beats_a_limit(monkeypatch: Any, tmp_path: Path) -> None:
    _with(monkeypatch, billing=_billing(status="rejected", overage_status="allowed"))
    claude = Sessions(tmp_path)
    with pytest.raises(ClaudeStop, match="PAID_USAGE_BLOCKED"):
        asyncio.run(claude.agent(_job(tmp_path)))
    assert claude.budget.evidence()["overage_status"] == "allowed"


def test_with_a_ceiling_of_one_only_the_subscription_pauses(
    monkeypatch: Any, tmp_path: Path
) -> None:
    _with(monkeypatch, billing=_billing(utilization={"five_hour": 1.0, "seven_day": 0.97}))
    claude = Sessions(tmp_path, budget=Budget(usage_ceiling=1.0))
    asyncio.run(claude.agent(_job(tmp_path)))
    assert claude.budget.evidence()["sessions_verified"] == 1


def test_no_session_beyond_the_number_allowed(monkeypatch: Any, tmp_path: Path) -> None:
    fake, claude = _with(monkeypatch), Sessions(tmp_path, budget=Budget(max_sessions=1))
    asyncio.run(claude.agent(_job(tmp_path)))
    with pytest.raises(UsagePause, match="1 of 1"):
        asyncio.run(claude.read(INPUT, {}))
    assert len(fake.runs) == 1


@pytest.mark.parametrize("fault", [asyncio.CancelledError, RuntimeError])
def test_no_session_after_one_that_was_never_judged(
    fault: type[BaseException], monkeypatch: Any, tmp_path: Path
) -> None:
    async def broken(*_: Any) -> AgentTrace:
        raise fault

    monkeypatch.setattr(driver, "run_agent", broken)
    claude = Sessions(tmp_path, progress=_progress(tmp_path))
    with pytest.raises(fault):
        asyncio.run(claude.agent(_job(tmp_path)))
    assert (claude.budget.sessions, claude.budget.verified) == (1, 0)
    fake = _with(monkeypatch)
    with pytest.raises(ClaudeStop, match="not verified"):
        asyncio.run(claude.agent(_job(tmp_path)))
    assert fake.runs == [] and claude.progress is not None and claude.progress.sessions == 1


def test_the_usage_is_saved_before_and_after_every_session(
    monkeypatch: Any, tmp_path: Path
) -> None:
    progress, fake = _progress(tmp_path), Driver()

    def saved() -> tuple[int, int]:
        usage = json.loads(progress.path.read_text("utf-8"))["usage"]
        return usage["sessions"], usage["sessions_verified"]

    async def looks(*args: Any) -> AgentTrace:
        during.append(saved())
        return await fake.run_agent(*args)

    during: list[tuple[int, int]] = []
    monkeypatch.setattr(driver, "run_agent", looks)
    claude = Sessions(tmp_path, progress=progress)
    asyncio.run(claude.agent(_job(tmp_path)))
    asyncio.run(claude.read(INPUT, {}))
    assert during == [(1, 0), (2, 1)] and saved() == (2, 2)
    fake.trace = fake.trace.model_copy(update={"billing": Billing()})
    with pytest.raises(ClaudeStop):
        asyncio.run(claude.agent(_job(tmp_path)))
    assert saved() == (3, 2)


def test_two_sessions_never_run_at_the_same_time(monkeypatch: Any, tmp_path: Path) -> None:
    fake = Driver()

    async def slow(*args: Any) -> AgentTrace:
        await asyncio.sleep(0.05)
        return await fake.run_agent(*args)

    monkeypatch.setattr(driver, "run_agent", slow)
    claude = Sessions(tmp_path)

    async def both() -> list[Any]:
        jobs = [claude.agent(_job(tmp_path)) for _ in range(2)]
        return await asyncio.gather(*jobs, return_exceptions=True)

    first, second = asyncio.run(both())
    assert isinstance(first, SessionView) and isinstance(second, RuntimeError)
    assert len(fake.runs) == claude.budget.sessions == 1


# ------------------------------------------------------------------ before a real session


@pytest.mark.parametrize(
    "name",
    ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK"],
)
def test_a_real_run_refuses_another_route_to_the_model(
    name: str, clean_environment: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clean_environment.setenv(name, "FAKE_value")
    refusal = Sessions(
        tmp_path, "real", budget=Budget(max_sessions=1), progress=_progress(tmp_path)
    ).check()
    assert refusal is not None and name in refusal and "FAKE_value" not in refusal


@pytest.mark.parametrize("token", [None, "", "sk-ant-" + "api03-FAKE_key", "FAKE_other"])
def test_a_real_run_needs_the_subscription_token(
    token: str | None, clean_environment: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clean_environment.setattr(driver, "load_token", lambda _: token)
    refusal = Sessions(
        tmp_path, "real", budget=Budget(max_sessions=1), progress=_progress(tmp_path)
    ).check()
    assert refusal is not None and TOKEN_VAR in refusal and "FAKE_" not in refusal


def test_a_real_run_needs_a_pinned_model_and_a_number_of_sessions(
    clean_environment: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    alias = Sessions(tmp_path, "real", "opus", Budget(max_sessions=1), _progress(tmp_path))
    assert "billing guard" in str(alias.check())
    assert "max_sessions" in str(Sessions(tmp_path, "real").check())
    unsaved = Sessions(tmp_path, "real", budget=Budget(max_sessions=1))
    assert "progress" in str(unsaved.check())
    with pytest.raises(ValueError, match="unknown mode"):
        Sessions(tmp_path, "Real")  # type: ignore[arg-type]


def test_a_real_session_needs_a_successful_check(
    clean_environment: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _with(clean_environment)
    claude = Sessions(tmp_path, "real", budget=Budget(max_sessions=1), progress=_progress(tmp_path))
    with pytest.raises(ClaudeStop, match="check"):
        asyncio.run(claude.agent(_job(tmp_path)))
    assert fake.runs == [] and claude.budget.sessions == 0
    clean_environment.setenv("ANTHROPIC_BASE_URL", OFFICIAL_BASE_URL)
    assert claude.check() is None and FAKE_TOKEN not in repr(claude)
    asyncio.run(claude.agent(_job(tmp_path)))
    ((run, token),) = fake.runs
    assert token == FAKE_TOKEN and run.test_api_url is None


@pytest.mark.parametrize("most", [float("inf"), 0, -1, True, 2.5])
def test_the_maximum_is_a_whole_number(
    most: Any, clean_environment: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    claude = Sessions(tmp_path, "real", budget=Budget(most), progress=_progress(tmp_path))
    assert "max_sessions" in str(claude.check())


@pytest.mark.parametrize("mode", ["scripted", "real"])
def test_a_resumed_run_counts_what_was_used_without_help_of_the_caller(
    mode: Any, clean_environment: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake, identity = _with(clean_environment), {"commits": {"core": "1"}}
    first = Sessions(tmp_path, budget=Budget(1), progress=_progress(tmp_path))
    asyncio.run(first.agent(_job(tmp_path)))
    again = Progress.resume(tmp_path / PROGRESS, "run1", identity)
    claude = Sessions(tmp_path, mode, budget=Budget(1), progress=again)
    assert claude.check() is None and claude.budget.evidence() == first.budget.evidence()
    with pytest.raises(UsagePause, match="1 of 1"):
        asyncio.run(claude.agent(_job(tmp_path)))
    assert len(fake.runs) == 1


@pytest.mark.parametrize("change", ["removed", "raised", "another budget"])
def test_the_maximum_cannot_be_changed_after_the_check(
    change: str, clean_environment: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _with(clean_environment)
    claude = Sessions(tmp_path, "real", budget=Budget(max_sessions=2), progress=_progress(tmp_path))
    assert claude.check() is None
    if change == "another budget":
        claude.budget = Budget(max_sessions=2)
    else:
        claude.budget.max_sessions = None if change == "removed" else 3
    with pytest.raises(ClaudeStop, match="changed after check"):
        asyncio.run(claude.agent(_job(tmp_path)))
    assert fake.runs == []


def test_a_failed_second_check_ends_the_permission(
    clean_environment: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _with(clean_environment)
    claude = Sessions(tmp_path, "real", budget=Budget(max_sessions=2), progress=_progress(tmp_path))
    assert claude.check() is None
    clean_environment.setenv("ANTHROPIC_API_KEY", "FAKE_value")
    assert claude.check() is not None
    with pytest.raises(ClaudeStop, match="check"):
        asyncio.run(claude.agent(_job(tmp_path)))
    assert fake.runs == []


@pytest.mark.parametrize(
    "ending",
    [
        {"result_subtype": "error_max_turns", "is_error": True},
        {"failure": "timeout"},
        {"result_subtype": None},
    ],
)
def test_the_form_of_a_broken_session_does_not_count(
    ending: dict[str, Any], monkeypatch: Any, tmp_path: Path
) -> None:
    _with(monkeypatch, structured_output={"verdict": "ok"}, **ending)
    assert asyncio.run(Sessions(tmp_path).read(INPUT, {})) is None


def test_a_scripted_session_never_uses_the_real_token(
    clean_environment: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _with(clean_environment)
    clean_environment.setattr(driver, "load_token", lambda _: pytest.fail("token read"))
    claude = Sessions(tmp_path)
    assert claude.check() is None
    asyncio.run(claude.agent(_job(tmp_path)))
    ((run, token),) = fake.runs
    assert token == FAKE_TOKEN and str(run.test_api_url).startswith("http://127.0.0.1:")


def test_the_job_reaches_the_session_and_its_secrets_are_not_shown(
    monkeypatch: Any, tmp_path: Path
) -> None:
    fake = _with(monkeypatch)
    tools = frozenset({"read_ticket"})
    job = Job(
        "chat",
        "Hello.",
        tmp_path / "saf.yaml",
        server_tools=tools,
        server_env={"MODE": "test"},
        server_secrets={"KEY": "FAKE_key"},
    )
    asyncio.run(Sessions(tmp_path).agent(job))
    run = fake.runs[0][0]
    assert (run.server_tools, run.prompts) == (tools, ["Hello."])
    assert run.server_env == {"MODE": "test"} and run.server_secrets == {"KEY": "FAKE_key"}
    assert "FAKE_key" not in repr(job) + repr(run)


def test_the_second_reader_has_no_tool_and_no_server(monkeypatch: Any, tmp_path: Path) -> None:
    fake = _with(monkeypatch, structured_output={"verdict": "ok"})
    assert asyncio.run(Sessions(tmp_path).read(INPUT, {})) == {"verdict": "ok"}
    run = fake.runs[0][0]
    assert run.config is None and run.server_tools == frozenset() and not run.has_server
    assert run.system_prompt == reader.SYSTEM and run.answer_schema == reader.FORM
    asked = replace(INPUT, questions=("Says A.",))
    asyncio.run(Sessions(tmp_path).read(asked, {}))
    run = fake.runs[1][0]
    assert run.system_prompt == asked.system and run.answer_schema == asked.form


# ------------------------------------------------------------------ what a session did


def test_a_long_tool_result_is_kept_whole() -> None:
    late = ToolCall(id="1", name="x", result={"text": "a" * 5000 + "FAKE_late"}, text="cut")
    assert "FAKE_late" in sessions.full_result(late)
    assert sessions.full_result(ToolCall(id="2", name="x", text="plain")) == "plain"


def _call(name: str, args: dict[str, Any], result: dict[str, Any], **more: Any) -> ToolCall:
    return ToolCall(id=name, name=name, input=args, result=result, **more)


FOUND = {"results": [{"kb_id": "kb1"}, {"kb_id": "kb1"}]}
REPLY = _call(
    "prepare_customer_reply",
    {"text": "Reply."},
    {"status": "PREPARED", "reply": {"reply_id": "r1"}},
)
NEW = [
    _call(
        "read_ticket", {"ticket_id": "7"}, {"messages": {"events": []}, "stage": {"stage": "new"}}
    ),
    _call("search_knowledge", {"query": "x"}, FOUND),
    _call("read_ticket", {"ticket_id": "8", "page": 1}, {"history": {"events": []}}),
    _call("read_ticket", {"ticket_id": "7", "parts": ["times"]}, {"error": "x"}, is_error=True),
    _call(
        "write_note",
        {"kind": "draft", "content": {"draft": {"text": "Draft."}}},
        {"status": "WRITTEN", "note_id": "n1"},
    ),
    REPLY,
    _call("write_note", {"kind": "handover", "content": "not json"}, {"status": "REJECTED"}),
]
#: The same session, recorded before the steps were grouped into tools.
OLD = [
    _call("open_ticket_chat", {"ticket_id": "7"}, {"stage": "new"}),
    _call("search_verified_knowledge", {"query": "x"}, FOUND),
    _call("get_ticket_full_history", {"ticket_id": "8"}, {"events": []}),
    _call("calculate_sla_and_rules", {"ticket_id": "7"}, {"error": "x"}, is_error=True),
    _call(
        "propose_and_record_internal_note",
        {"proposal_json": '{"draft": {"text": "Draft."}}'},
        {"status": "WRITTEN", "note_id": "n1"},
    ),
    REPLY,
    _call("queue_for_human_approval", {"draft_bundle": "not json"}, {"status": "REJECTED"}),
]


@pytest.mark.parametrize("calls", [NEW, OLD])
def test_the_view_reads_writes_and_evidence_from_the_trace(calls: list[ToolCall]) -> None:
    view = SessionView(AgentTrace(agent="a", tool_calls=calls))
    assert [(w.tool, w.status, w.stored, w.text) for w in view.writes] == [
        ("write_note:draft", "WRITTEN", True, "Draft."),
        ("prepare_customer_reply", "PREPARED", True, "Reply."),
        ("write_note:handover", "REJECTED", False, ""),
    ]
    assert view.writes[0].note_id == "n1" and view.reply_id == "r1" and view.text == "Reply."
    assert view.found_kb("7") == ["kb1"] and view.chat_stage == "new" and view.cost == 0.0
    assert {"read_ticket:history", "read_ticket:times"} <= set(view.used)
    used = {c.name for c in view.succeeded("7")}
    assert "read_ticket:stage" in used
    assert not {"read_ticket:history", "read_ticket:times"} & used


# ------------------------------------------------------------------ with the real CLI


@needs_cli
def test_agent_and_reader_run_offline_with_verified_billing(tmp_path: Path) -> None:
    helpdesk = install(tmp_path / "helpdesk")
    claude = Sessions(tmp_path)
    job = Job("first", "Go.", helpdesk.config("first"), server_env=helpdesk.server_env)

    async def both() -> tuple[SessionView, dict[str, Any] | None]:
        return await claude.agent(job), await claude.read(INPUT, reader.scripted_form([], []))

    view, form = asyncio.run(both())
    assert view.model_saw and view.trace.failure is None
    assert reader.verdict_check("t1", form, INPUT, scripted=False).status == "PASS"
    assert claude.budget.evidence()["sessions_verified"] == claude.budget.sessions == 2


LIMIT = {**SAFE_HEADERS, "anthropic-ratelimit-unified-status": "rejected"}


@needs_cli
@pytest.mark.parametrize(("headers", "stop"), [(OVERAGE_ALLOWED, ClaudeStop), (LIMIT, UsagePause)])
def test_the_subscriptions_headers_stop_the_second_reader(
    headers: dict[str, str], stop: type[Exception], monkeypatch: Any, tmp_path: Path
) -> None:
    def api(script: Any) -> FakeApi:
        return FakeApi(script=script, headers=dict(headers))

    monkeypatch.setattr(sessions, "FakeApi", api)
    claude = Sessions(tmp_path)
    with pytest.raises(stop):
        asyncio.run(claude.read(INPUT, reader.scripted_form([], [])))
    assert claude.budget.sessions == 1 and claude.budget.verified == 0
