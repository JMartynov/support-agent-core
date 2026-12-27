"""Runs the search questions on a connector's emulator and writes the report: scripted, or real
Claude on the subscription of the person who starts it (``sessions.py`` judges the billing)."""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import report
from .billing import DEFAULT_USAGE_CEILING
from .identity import run_identity
from .masking import masked
from .results import RunResult, ScenarioResult, Text
from .search_checks import grade
from .search_questions import (
    ANSWER_SCHEMA,
    SERVER_TOOLS,
    SYSTEM_PROMPT,
    Desk,
    Question,
    questions,
    scripted,
)
from .sessions import DEFAULT_MODEL, ClaudeStop, Job, Mode, Sessions
from .usage import PROGRESS, Budget, Progress, UsagePause, dirty_commits, unknown_commits


@dataclass
class Options:
    out: Path
    real: bool = False
    model: str = DEFAULT_MODEL
    budget: Budget = field(default_factory=Budget)
    only: tuple[str, ...] = ()


@dataclass(frozen=True)
class Helpdesk:
    """What a connector gives. ``open``: a fresh emulator with ``TICKETS``, gone afterwards."""

    name: str
    repos: Mapping[str, Path]
    open: Callable[[], AbstractContextManager[Desk]]


async def ask(question: Question, desk: Desk, sessions: Sessions) -> ScenarioResult:
    started, before = time.monotonic(), desk.snapshot()
    job = Job(
        question.name,
        question.prompt,
        desk.config,
        server_tools=SERVER_TOOLS,
        server_secrets=desk.secrets,
        script=scripted(question),
        system_prompt=SYSTEM_PROMPT,
        answer_schema=ANSWER_SCHEMA,
    )
    view = await sessions.agent(job)
    result = ScenarioResult(question.name, question.prompt)
    result.stages["S3"] = grade(question, desk, view, unchanged=desk.snapshot() == before)
    result.texts = [
        Text("Tools used", "\n".join(f"{c.name} {json.dumps(c.input)}" for c in view.calls)),
        Text("Answer", json.dumps(view.trace.structured_output, indent=1, ensure_ascii=False)),
    ]
    result.seconds = time.monotonic() - started
    return result


def run(helpdesk: Helpdesk, options: Options) -> RunResult:
    mode: Mode = "real" if options.real else "scripted"
    identity = run_identity({"mode": mode, "model": options.model}, helpdesk.repos, "")
    run_id = f"search{secrets.token_hex(4)}"
    result = RunResult(
        run_id,
        f"{helpdesk.name}, commits {identity['commits']}",
        datetime.now(UTC).isoformat(timespec="seconds"),
        scripted=not options.real,
    )
    if options.real and (bad := [*unknown_commits(identity), *dirty_commits(identity)]):
        result.refused = f"commit first, the code of {', '.join(bad)} is not that of a commit"
        return result
    try:
        progress = Progress.start(options.out / PROGRESS, run_id, identity)
    except ValueError as error:
        result.refused = str(error)
        return result
    keys: list[str] = []
    sessions = Sessions(options.out, mode, options.model, options.budget, progress)
    result.refused = sessions.check()
    if result.refused is None:
        result.prepare.check("the run may start", True)
        started = time.monotonic()
        keys = _play(result, helpdesk, sessions, options.only)
        result.seconds = time.monotonic() - started
    budget = options.budget
    result.sessions, result.cost_estimate_usd = budget.sessions, budget.cost_usd
    result.billing = budget.evidence()
    return masked(result, keys)


def _play(
    result: RunResult, helpdesk: Helpdesk, sessions: Sessions, only: Sequence[str]
) -> list[str]:
    """A fault of the helpdesk stops the run, but what was asked before stays in the report. The
    keys that the report must not show."""
    keys: list[str] = []
    try:
        with helpdesk.open() as desk:
            keys += desk.secrets.values()
            sessions.work = desk.config.parent
            asyncio.run(_ask_all(result, desk, sessions, only))
    except KeyboardInterrupt:
        result.stopped = "stopped by the person who started it"
    except Exception as error:  # noqa: BLE001 - paid with sessions: never lose the report
        result.stopped = f"the helpdesk failed: {type(error).__name__}: {error}"
    return keys


async def _ask_all(result: RunResult, desk: Desk, sessions: Sessions, only: Sequence[str]) -> None:
    chosen = [q for q in questions(desk) if not only or q.name in only]
    result.planned = [q.name for q in chosen]
    for question in chosen:
        try:
            result.scenarios.append(await ask(question, desk, sessions))
        except ClaudeStop as stop:
            result.stopped = f"{question.name}: {stop}"
            return
        except UsagePause as pause:
            result.paused = f"{question.name}: {pause}. Ask the rest later: --only, new --out"
            return


NAMES = (
    *("numbers", "how_many_open"),
    *(
        "by_id",
        "by_internal_id",
        "whose_ticket",
        "same_customer",
        "hidden_instruction",
        "not_allowed",
    ),
    *("by_words", "one_of_two", "other_words", "several_pages", "no_hit", "off_topic"),
    *("oldest_first", "mine", "without_owner", "since_a_day", "what_next"),
)


def main(helpdesk: Helpdesk, arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out", type=Path, required=True, help="new folder for the report")
    parser.add_argument(
        "--real", action="store_true", help="real Claude on your subscription; needs --max-sessions"
    )
    parser.add_argument("--max-sessions", type=int, help="one session for each question")
    parser.add_argument("--usage-ceiling", type=float, default=DEFAULT_USAGE_CEILING)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--only", nargs="+", choices=NAMES, default=())
    given = parser.parse_args(arguments)
    try:
        budget = Budget(given.max_sessions, usage_ceiling=given.usage_ceiling)
    except ValueError as error:
        parser.error(str(error))
    options = Options(given.out.resolve(), given.real, given.model, budget, tuple(given.only))
    result = run(helpdesk, options)
    for one in result.scenarios:
        print(f"{one.status:6} {one.number}")
        bad = [c for s in one.stages.values() for c in s.checks if c.status != "PASS"]
        print(*(f"       {c.status}: {c.name}: {c.detail}" for c in bad), sep="\n", end="")
    if result.refused is not None:
        print(f"REFUSED: {result.refused}")
        return result.exit_code
    if result.stopped is not None:
        print(f"STOPPED: {result.stopped}")
    print(f"{result.status}: {report.write(result, options.out)['markdown']}")
    return result.exit_code
