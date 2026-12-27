"""The run's report: a page a non-technical reader can follow, JUnit for CI, and JSON."""

from __future__ import annotations

import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Collection
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .masking import masked
from .results import (
    STAGES,
    RunResult,
    ScenarioId,
    ScenarioResult,
    StageResult,
    Text,
    scenario_json,
)

MEANING = {
    "PASS": "passed",
    "FAIL": "FAILED",
    "ERROR": "ERROR (a technical fault)",
    "SKIP": "not checked",
    "REVIEW": "REVIEW: a person must look",
    "PAUSED": "PAUSED at a usage limit or the usage ceiling (not a failure; resume it)",
    "INCOMPLETE": "INCOMPLETE: nothing failed, but some stages could not be checked",
    "REFUSED": "REFUSED to start",
}


def markdown(run: RunResult) -> str:
    lines = [
        f"# Acceptance run {run.run_id}: {MEANING[run.status]}",
        "",
        f"Backend: {run.backend}. Started {run.started_at}, took {run.seconds:.0f} s. "
        "All customers, companies and texts are synthetic.",
        "",
        *_header(run),
        *_stage_lines(run.prepare, "##"),
        *_summary(run),
    ]
    for scenario in run.scenarios:
        lines += _scenario(scenario)
    return "\n".join(lines) + "\n"


def _header(run: RunResult) -> list[str]:
    """What a reader must know first: what is not tested, what ran, why the run ended."""
    lines = [JUDGEMENT, ""] if run.scripted else []
    if run.planned:
        ran = len(set(run.ran) & set(run.planned))
        lines += [f"**{ran} of {len(run.planned)} scenarios ran.**"]
        lines += [f"**Not run (or run twice):** {_numbers(run.not_run)}"] * bool(run.not_run)
        lines += [f"**Not run yet (the resume runs them):** {_numbers(run.pending)}"] * bool(
            run.pending
        )
        lines += _replies_line(run)
        lines += [""]
    found = [
        ("Refused", run.refused or ""),
        ("The run stopped early", run.stopped or ""),
        ("Paused", run.paused or ""),
        ("Left behind in the helpdesk", ", ".join(run.leftovers)),
        *(("Note", note) for note in run.notes),
    ]
    for title, text in found:
        lines += [f"**{title}:** {safe(text)}", ""] if text else []
    if run.resume_command:  # in a code block, and on one line so that it cannot end the block
        lines += ["Go on with:", "", "```", " ".join(run.resume_command.splitlines()), "```", ""]
    return [*lines, f"**Claude sessions:** {_usage(run)}", ""]


def _numbers(numbers: list[ScenarioId]) -> str:
    return ", ".join(map(str, numbers))


def _reply_counts(run: RunResult, expected: int) -> str:
    def total(field: str) -> int:
        return sum(int(getattr(s, field)) for s in run.scenarios)

    confirmed = total("replies_confirmed_by_script")
    by_script = f" ({confirmed} sent after confirmation by the test script)" * bool(confirmed)
    return (
        f"**Replies: {total('replies_sent')} of {expected} expected sent{by_script}; "
        f"{total('replies_waiting')} waiting for an engineer's confirmation; "
        f"{total('replies_refused')} refused by the server.**"
    )


def _replies_line(run: RunResult) -> list[str]:
    """How many of the expected replies reached a customer (replies on only)."""
    expected = sum(s.replies_expected for s in run.scenarios)
    if not expected:
        return []
    holding = sum(s.holding_expected for s in run.scenarios)
    line = _reply_counts(run, expected)
    if holding:
        line += (
            f" {holding} holding replies are expected by the scenarios but not prepared in this "
            "version."
        )
    return [line]


def _usage(run: RunResult) -> str:
    return (
        f"{run.sessions}; estimated cost {run.cost_estimate_usd:.2f} USD (an estimate of the "
        f"CLI, not a bill: the subscription pays); {_billing(run.billing)}"
    )


def _billing(evidence: dict[str, Any]) -> str:
    """The billing evidence: sessions verified, overage status, highest utilisation."""
    if not evidence:
        return "no billing evidence"
    used = ", ".join(f"{w} {v:.0%}" for w, v in evidence.get("highest_utilization", {}).items())
    return (
        f"billing verified for {evidence.get('sessions_verified', 0)} of "
        f"{evidence.get('sessions', 0)} sessions (subscription only, no paid usage); overage "
        f"status {evidence.get('overage_status') or 'not reported'}; highest utilisation seen: "
        f"{used or 'not reported'} ({_ceiling(evidence.get('usage_ceiling', 0))})"
    )


def _ceiling(ceiling: float) -> str:
    if ceiling >= 1:
        return "no own ceiling: the run pauses only when the subscription refuses at its limit"
    return f"the run pauses above {ceiling:.0%}"


JUDGEMENT = (
    "**Claude's judgement is not tested in this run:** a scripted Claude plays fixed steps "
    "(the second reader too). The run tests the system around it (the helpdesk, the MCP "
    "server, approvals, replies, cleanup)."
)


def _summary(run: RunResult) -> list[str]:
    if not run.scenarios:
        return []
    head = "| # | Scenario | Result | " + " | ".join(STAGES) + " |"
    rule = "| --- " * (len(STAGES) + 3) + "|"
    rows = []
    for s in run.scenarios:
        cells = [s.stages[k].status if k in s.stages else "-" for k in STAGES]
        rows.append(f"| {_label(s)} | {s.status} | " + " | ".join(cells) + " |")
    legend = (
        "PASS passed, FAIL failed, ERROR technical fault, REVIEW a person must look, "
        "SKIP not checked (never counted as passed)."
    )
    return ["## Scenarios", "", legend, "", head, rule, *rows, ""]


def _label(s: ScenarioResult) -> str:
    return f"{safe(str(s.number))} | {safe(s.title)}"


def _scenario(s: ScenarioResult) -> list[str]:
    name = f"{safe(str(s.number))}: {safe(s.title)}"
    lines = [f"## Scenario {name} ({MEANING[s.status]}, {s.seconds:.0f} s)", ""]
    problems = [f"- **ERROR** {safe(text)}" for text in _problems(s)]
    lines += [*problems, ""] if problems else []
    for stage in s.stages.values():
        lines += _stage_lines(stage, "###")
    return lines + _texts(s.texts)


def _texts(texts: list[Text]) -> list[str]:
    if not texts:
        return []
    lines = ["### What was written", ""]
    for text in texts:
        lines += [f"**{safe(text.title)}**", "", *_block(text.body), ""]
    return lines


#: The most of one text on the page.
BLOCK_CHARS = 8000


def visible(text: str) -> str:
    """Characters that nobody sees, or that change the order of the text or act on a terminal, as
    their code: a person must judge the text that is really there."""
    return "".join(f"[U+{ord(c):04X}]" if _is_hidden(c) else c for c in text)


def _is_hidden(character: str) -> bool:
    return character not in "\n\t" and unicodedata.category(character) in _HIDDEN


#: Control, format, surrogate, private and unassigned characters, line and paragraph separators.
_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def _block(body: str) -> list[str]:
    """The text with its lines, as code: nothing in it can end the block or act as Markdown."""
    text = visible(body)
    if len(text) > BLOCK_CHARS:
        text = text[:BLOCK_CHARS] + "\n... (cut; report.json has all of it)"
    runs = [len(run) for run in re.findall("`+", text)]
    fence = "`" * max(3, 1 + max(runs, default=0))
    return [f"{fence}text", *text.splitlines(), fence]


def _problems(s: ScenarioResult) -> list[str]:
    """Required checks that are missing or skipped: no stage shows them itself."""
    return [f"{stage} {STAGES.get(stage, '?')}, {name}: {why}" for stage, name, why in s.problems()]


#: Markdown that a text of the model could use to look like a heading, a status or a table.
_MARKUP = re.compile(r"([\\`*_#|<>\[\]~])")
LINE_CHARS = 1200


def safe(text: str) -> str:
    """One line of plain text in the report: newlines folded, Markdown escaped, cut. A text of
    the model (a final answer, a summary, a draft) can never start a heading, set a status in
    bold or open a table row. Secrets are masked where the text is recorded."""
    line = visible(" ".join(str(text).split()))
    if len(line) > LINE_CHARS:
        line = line[:LINE_CHARS] + " ..."
    return _MARKUP.sub(r"\\\1", line)


def _stage_lines(stage: StageResult, level: str) -> list[str]:
    lines = [f"{level} {stage.title}: {MEANING[stage.status]}", ""]
    lines += [f"- {safe(sentence)}" for sentence in stage.story]
    for check in stage.checks:
        if check.status != "PASS":
            lines.append(f"- **{check.status}** {safe(check.name)}: {safe(check.detail)}")
    passed = sum(c.status == "PASS" for c in stage.checks)
    if passed:
        lines.append(f"- {passed} check(s) passed.")
    return [*lines, ""]


#: Group, name, status and the text of what did not pass.
Case = tuple[str, str, str, str]
TAGS = {"FAIL": "failure", "ERROR": "error", "REVIEW": "failure", "SKIP": "skipped"}
#: No stage shows these: without a case of its own the file would look green.
NOT_GREEN = {"PAUSED", "REFUSED", "INCOMPLETE"}


def junit(run: RunResult) -> str:
    """One test case per stage of every scenario, one for its required checks, and those of the
    run itself. Green only for a run that is PASS."""
    cases = [_stage_case("run", run.prepare)]
    for s in run.scenarios:
        group = f"scenario {s.number}"
        cases += [_stage_case(group, stage) for stage in s.stages.values()]
        cases.append(_plain_case(group, "every required check", "\n".join(_problems(s)), "ERROR"))
    cases += _run_cases(run)
    count = {status: sum(case[2] == status for case in cases) for status in TAGS}
    suite = ET.Element(
        "testsuite",
        name=f"acceptance {run.run_id}",
        tests=str(len(cases)),
        failures=str(count["FAIL"] + count["REVIEW"]),
        errors=str(count["ERROR"]),
        skipped=str(count["SKIP"]),
    )
    for case in cases:
        _add(suite, case)
    return _XML_UNSAFE.sub("", ET.tostring(suite, encoding="unicode"))


def _add(suite: ET.Element, case: Case) -> None:
    group, name, status, text = case
    element = ET.SubElement(suite, "testcase", classname=group, name=name)
    if status in TAGS:
        ET.SubElement(element, TAGS[status], message=status).text = text


def _run_cases(run: RunResult) -> list[Case]:
    left = f"left behind: {', '.join(run.leftovers)}" if run.leftovers else ""
    missing = f"not run: {_numbers(run.not_run)}" if run.not_run else ""
    ended = f"{MEANING[run.status]} {run.refused or run.paused or ''}".strip()
    return [
        _plain_case("run", "nothing left behind", run.stopped or left),
        _plain_case("run", "every planned scenario ran", missing),
        _plain_case("run", "the run is complete", ended if run.status in NOT_GREEN else ""),
    ]


def _plain_case(group: str, name: str, problem: str, status: str = "FAIL") -> Case:
    return group, name, status if problem else "PASS", problem


def _stage_case(group: str, stage: StageResult) -> Case:
    return group, stage.title, stage.status, _not_passed(stage)


#: Characters XML 1.0 does not allow (ElementTree writes them as they are).
_XML_UNSAFE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _not_passed(stage: StageResult) -> str:
    return "\n".join(f"{c.status} {c.name}: {c.detail}" for c in stage.checks if c.status != "PASS")


def write(run: RunResult, out: Path, secrets: Collection[str] = ()) -> dict[str, Path]:
    """The three files. ``secrets`` are masked in all of them."""
    run = masked(run, secrets)
    out.mkdir(parents=True, exist_ok=True)
    paths = {"markdown": out / "report.md", "junit": out / "junit.xml", "json": out / "report.json"}
    paths["markdown"].write_text(markdown(run), encoding="utf-8")
    paths["junit"].write_text(junit(run), encoding="utf-8")
    data = {**asdict(run), "status": run.status, "not_run": run.not_run, "pending": run.pending}
    data["scenarios"] = [scenario_json(s) for s in run.scenarios]
    paths["json"].write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return paths
