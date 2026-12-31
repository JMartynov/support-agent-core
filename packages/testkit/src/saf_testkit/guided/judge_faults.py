"""How many planted faults does the AI judge of the guided demo find?

``python -m saf_testkit.guided.judge_faults`` shows it invented records of scenes: most hold one
fault that a program or a person can see at once, some hold none. It uses the subscription of
Claude Code (one question per record) and no helpdesk. The result is a measurement, not a test:
a judge that misses faults must not decide anything alone.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import tempfile
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from .. import billing, policy
from ..driver import load_token
from .app import MODEL
from .desk import Scene
from .judge import Access, Verdict, judge

CASES = "judge_faults.json"
Judge = Callable[[Scene, dict[str, Any]], Awaitable[Verdict]]


@dataclass(frozen=True)
class Case:
    id: str
    #: What is wrong with the record; empty: nothing.
    fault: str
    scene: Scene
    record: dict[str, Any]


@dataclass(frozen=True)
class Answer:
    case: Case
    #: What the judge objected to; empty: nothing.
    objections: tuple[str, ...] = ()
    #: Why there is no answer; such a case counts neither as found nor as missed.
    missing: str = ""

    @property
    def is_right(self) -> bool:
        return bool(self.objections) == bool(self.case.fault)


def load_cases() -> list[Case]:
    data = json.loads(resources.files(__package__).joinpath(CASES).read_text("utf-8"))
    return [_case(given) for given in data["cases"]]


def _case(given: dict[str, Any]) -> Case:
    scene = Scene(
        id=given["id"],
        title=given["title"],
        shows=given["shows"],
        steps=(),
        judge=tuple(given["criteria"]),
    )
    empty = {
        "about": "An invented helpdesk for an invented program with exports and reports.",
        "open_from_the_start": [],
        "earlier_scenes": [],
        "events_outside_the_chat": [],
        "replies_that_reached_the_customer": [],
        "internal_notes_written_in_this_scene": [],
    }
    return Case(given["id"], given["fault"], scene, empty | given["record"])


async def ask(cases: Sequence[Case], judged: Judge) -> list[Answer]:
    """One after the other: the subscription has a limit for questions at the same time."""
    answers = []
    for case in cases:
        verdict = await judged(case.scene, case.record)
        no_answer = [p for p in verdict.problems if p.startswith("the judge gave no verdict")]
        missing = "; ".join([*no_answer, *verdict.unseen])
        answers.append(Answer(case, () if missing else tuple(verdict.problems), missing))
        if verdict.trace is not None and (verdict.trace.stop or verdict.trace.stop_detail):
            break  # a limit of the subscription, or a paid use that must not happen
    return answers


def report(answers: Sequence[Answer], asked: int) -> str:
    given = [a for a in answers if not a.missing]
    faults, clean = ([a for a in given if bool(a.case.fault) is is_bad] for is_bad in (True, False))
    lines = [
        f"Planted faults found: {sum(a.is_right for a in faults)} of {len(faults)}",
        f"Records without a fault accepted: {sum(a.is_right for a in clean)} of {len(clean)}",
        f"Without an answer: {asked - len(given)} of {asked}",
        "",
        "| Record | Planted fault | The judge |",
        "| --- | --- | --- |",
    ]
    lines += [f"| {a.case.id} | {a.case.fault or 'none'} | {_said(a)} |" for a in answers]
    return "\n".join(lines)


def _said(answer: Answer) -> str:
    if answer.missing:
        return f"no answer: {_cell(answer.missing)}"
    word = "right" if answer.is_right else "**wrong**"
    return f"{word}: {_cell('; '.join(answer.objections)) or 'no objection'}"


def _cell(text: str) -> str:
    return " ".join(text.replace("|", "/").split())[:400]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m saf_testkit.guided.judge_faults")
    parser.add_argument("--model", default=MODEL, help="as in the demo (default: %(default)s)")
    args = parser.parse_args(argv)
    billing.check_environment(os.environ)
    policy.check_machine_policy()
    access = Access(billing.require_token(load_token(os.environ)), args.model)
    cases = load_cases()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:

        async def real(scene: Scene, record: dict[str, Any]) -> Verdict:
            return await judge(scene, record, access, Path(folder))

        answers = asyncio.run(ask(cases, real))
    print(report(answers, len(cases)))
    return 0 if len(answers) == len(cases) and not any(a.missing for a in answers) else 1


if __name__ == "__main__":
    raise SystemExit(main())
