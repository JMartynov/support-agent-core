"""The Claude sessions of an acceptance run, scripted (fake API on 127.0.0.1) or real.

Both go through ``driver`` with all its billing guards: only the Claude subscription, no API key,
no ``--bare``, the pinned model only, the CLI killed at a usage limit or a possible paid route.
After every session, the second reader's too, its billing is judged before the next one may start:

* paid usage possible, billing not verified, another sign-in: ``ClaudeStop``, the run ends;
* the subscription's limit or the own ceiling reached: ``UsagePause``, the run can go on later.

After either of them this object starts no other session. The real token is read by
``driver.load_token`` and goes only into the CLI's environment; this module never prints, logs or
stores it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, NoReturn, TypeGuard

from . import billing, driver, reader
from .fake_api import Block, FakeApi, Script, running, say
from .models import ToolCall
from .samples import FAKE_TOKEN
from .session_view import SessionView
from .usage import Budget, Progress, UsagePause

Mode = Literal["scripted", "real"]
DEFAULT_MODEL = "claude-opus-5-6"
AGENT_TURNS = 20
READER_TURNS = 3
SESSION_SECONDS = 420.0


class ClaudeStop(Exception):  # noqa: N818 - a stop, reported as such
    """The driver or the billing guard stopped a session for a reason that ends the run (not a
    usage limit). ``view``: that session (its writes still belong to the run)."""

    def __init__(self, message: str, view: SessionView | None = None) -> None:
        super().__init__(message)
        self.view = view


@dataclass(frozen=True)
class Job:
    """One agent session with the MCP server. The other fields are those of ``driver.AgentRun``."""

    name: str
    prompt: str
    config: Path
    server_tools: frozenset[str] | None = None
    server_env: Mapping[str, str] = field(default_factory=dict)
    server_secrets: Mapping[str, str] = field(default_factory=dict, repr=False)
    #: What the scripted Claude does; not used in a real run.
    script: Script | None = None
    system_prompt: str = driver.SYSTEM_PROMPT
    #: The form of the final answer.
    answer_schema: Mapping[str, Any] = field(default_factory=lambda: dict(driver.ANSWER_SCHEMA))


@dataclass(frozen=True)
class _Permit:
    """What ``check()`` has allowed: this token, this budget, at most so many sessions."""

    token: str = field(repr=False)
    budget: Budget
    max_sessions: int

    def covers(self, budget: Budget) -> bool:
        most = budget.max_sessions
        return budget is self.budget and most is not None and most <= self.max_sessions


@dataclass
class Sessions:
    """One session at a time, so that each is judged before the next one starts."""

    work: Path
    mode: Mode = "scripted"
    model: str = DEFAULT_MODEL
    budget: Budget = field(default_factory=Budget)
    #: Saved before and after every session, so that a killed run goes on counting. Required for
    #: a real run.
    progress: Progress | None = None
    _permit: _Permit | None = field(default=None, init=False, repr=False)
    _ended: ClaudeStop | UsagePause | None = field(default=None, init=False, repr=False)
    _busy: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.mode not in ("scripted", "real"):
            raise ValueError(f"unknown mode: {self.mode!r}")

    @property
    def scripted(self) -> bool:
        return self.mode == "scripted"

    def check(self) -> str | None:
        """Why real sessions cannot start (no token, an API key in the environment, no most
        number of sessions), if so. Required before the first real session."""
        self._permit = None
        self._count_all()
        if self.scripted:
            return None
        most = self.budget.max_sessions
        if not _is_count(most):
            return "a real run needs a most number of sessions (Budget.max_sessions)"
        if self.progress is None:
            return "a real run needs a progress file (Sessions.progress)"
        try:
            billing.check_environment(os.environ)
            billing.check_model(self.model)
            token = billing.require_token(driver.load_token(os.environ))
        except billing.BillingGuardError as exc:  # the guard's own message, never the token
            return f"billing guard: {exc}"
        self._permit = _Permit(token, self.budget, most)
        return None

    async def agent(self, job: Job) -> SessionView:
        run: dict[str, Any] = self._base(job.name, job.prompt, AGENT_TURNS) | {
            "config": job.config,
            "server_tools": job.server_tools,
            "server_env": dict(job.server_env),
            "server_secrets": job.server_secrets,
            "system_prompt": job.system_prompt,
            "answer_schema": job.answer_schema,
        }
        return await self._session(run, job.script)

    async def read(
        self, text: reader.ReaderInput, scripted: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """The second reader's form, or ``None`` when it gave none or its session did not
        end well. ``scripted``: what the scripted reader gives (``reader.scripted_form``)."""
        run: dict[str, Any] = self._base("second_reader", text.prompt(), READER_TURNS) | {
            "config": None,
            "server_tools": frozenset(),
            "system_prompt": text.system,
            "answer_schema": text.form,
        }
        trace = (await self._session(run, _fills_in(scripted))).trace
        healthy = trace.result_subtype == "success" and not (trace.is_error or trace.failure)
        return trace.structured_output if healthy else None

    def _base(self, name: str, prompt: str, max_turns: int) -> dict[str, Any]:
        """What every session of the run has in common."""
        return {
            "name": name,
            "prompts": [prompt],
            "cwd": self.work,
            "model": self.model,
            "max_turns": max_turns,
            "timeout_sec": SESSION_SECONDS,
        }

    async def _session(self, spec: dict[str, Any], script: Script | None) -> SessionView:
        self._may_start()
        run = driver.AgentRun(**spec)  # a wrong setting is refused before anything counts
        self._busy = True
        if self.progress is not None:
            self.progress.starting(self.budget)
        try:
            view = await self._serve(run, script)
        except BaseException:  # Ctrl+C or a fault: the session ran (or began) and counts
            self.budget.cancelled_session()
            self._ended = ClaudeStop("a session was cancelled or failed: billing not verified")
            self._save()
            raise
        finally:
            self._busy = False
        self.budget.after_session(view.cost, dict(view.trace.billing.utilization))
        try:
            self._guard(view)
        except (ClaudeStop, UsagePause) as exc:
            self._ended = exc
            raise
        finally:
            self._save()
        return view

    def _save(self) -> None:
        if self.progress is not None:
            self.progress.used(self.budget)

    def _may_start(self) -> None:
        if self._ended is not None:
            raise type(self._ended)(f"no more sessions in this run: {self._ended}")
        if self._busy:
            raise RuntimeError("another session is still running")
        if not self.scripted:
            self._may_be_real()
        self._count_all()
        self.budget.before_session()

    def _count_all(self) -> None:
        """A resumed run goes on counting, also if the caller has not restored the budget."""
        if self.progress is not None and self.progress.sessions > self.budget.sessions:
            self.budget.restore(self.progress.usage)

    def _may_be_real(self) -> None:
        if self._permit is None or self.progress is None:
            raise ClaudeStop("no real session without a successful check()")
        if not self._permit.covers(self.budget):
            raise ClaudeStop("the most number of sessions was changed after check()")

    def _guard(self, view: SessionView) -> None:
        """The driver's own stop, then the verdict on the session's billing (only verified,
        unpaid subscription use goes on), then the own usage ceiling (a pause)."""
        trace = view.trace
        self.budget.record_overage(trace.billing.overage_status)  # evidence before the verdict
        if trace.stop is not None:
            _stop(trace.stop, trace.stop_detail, view)
        verdict = billing.run_verdict(trace.billing)
        if verdict is not None:
            _stop(*verdict, view)
        self.budget.billing_verified()
        ceiling = billing.usage_ceiling_problem(trace.billing, self.budget.usage_ceiling)
        if ceiling is not None:
            raise UsagePause(ceiling, view)

    async def _serve(self, run: driver.AgentRun, script: Script | None) -> SessionView:
        """One session, awaited in the run's own event loop: Ctrl+C cancels it, and the driver
        then kills the CLI and its MCP server before anything else happens."""
        if not self.scripted and self._permit is not None:
            trace = await driver.run_agent(run, self._permit.token, [])
            return SessionView(trace, [full_result(c) for c in trace.tool_calls])
        with running(FakeApi(script=script or say("done"))) as api:
            offline = replace(run, test_api_url=api.url)
            trace = await driver.run_agent(offline, FAKE_TOKEN, [])
        return SessionView(trace, list(api.bodies))


def _is_count(most: object) -> TypeGuard[int]:
    """A whole number from 1: infinity, for example, is no limit."""
    return isinstance(most, int) and not isinstance(most, bool) and most >= 1


def _fills_in(form: Mapping[str, Any]) -> Script:
    def script(number: int, _: dict[str, Any]) -> tuple[list[Block], str]:
        if number > 1:
            return [{"type": "text", "text": "done"}], "end_turn"
        block = {"type": "tool_use", "id": "toolu_form", "name": "StructuredOutput"}
        return [{**block, "input": dict(form)}], "tool_use"

    return script


def _stop(status: str, detail: str, view: SessionView) -> NoReturn:
    """A usage limit pauses the run; any other stop (paid usage possible, billing not
    verified, an authentication source other than the subscription) ends it."""
    if status == "LIMIT_REACHED":
        raise UsagePause(f"the subscription usage limit is reached ({detail})", view)
    raise ClaudeStop(f"{status}: {detail}", view)


def full_result(call: ToolCall) -> str:
    """What a tool gave the model, whole: the parsed result (the trace's text is cut, and a
    secret late in a long result must still be found)."""
    if call.result is not None:
        return json.dumps(call.result, ensure_ascii=False)
    return call.text
