"""Whether what steers Claude was played with a real model as it is now.

Every acceptance run leaves a small file next to its report: a hash of the skills, tool texts, rules
and prompts, the model, the result, and the hash of the report. A run counts only if it passed as a
whole tour and nothing of this has changed since. The files are local and can be edited: they point
to the evidence, they do not prove it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path

from ..identity import commit_of, files_hash

CORE = Path(__file__).resolve().parents[5]
#: Skills, tool texts, and the rules for tickets and replies.
STEERS = (
    CORE / "skills",
    CORE / "packages" / "mcp-server" / "src" / "saf_mcp_server",
    *(CORE / "packages" / "core" / "src" / "saf_core" / n for n in ("guardrails", "policy")),
    CORE / "packages" / "core" / "src" / "saf_core" / "replies",
)
ENDING = ".run.json"
NOT_CHECKED = "NOT CHECKED WITH A REAL MODEL"


@dataclass(frozen=True)
class RealRun:
    system: str
    date: str
    model: str
    #: Of the core and of the desk's own files, as they were during the whole run.
    steering_sha256: str
    core_commit: str
    #: The whole tour was asked for, not single scenes or another set of tickets.
    whole: bool
    exit_code: int
    report: str
    report_sha256: str


def steering_hash(own: Iterable[Path]) -> str:
    """``own``: prompts, rules and settings of the desk."""
    parts = [files_hash([path], path.parent) for path in (*STEERS, *own)]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def write(run: RealRun, report: Path) -> None:
    report.with_suffix(ENDING).write_text(json.dumps(asdict(run), indent=1), encoding="utf-8")


def of_report(report: Path) -> dict[str, str]:
    return {
        "date": f"{datetime.now():%Y-%m-%d %H:%M}",
        "core_commit": commit_of(CORE),
        "report": report.name,
        "report_sha256": hashlib.sha256(report.read_bytes()).hexdigest(),
    }


def _stored(folder: Path) -> Iterator[RealRun]:
    """The newest first. A file that cannot be read, or whose report is gone or changed, is none."""
    names = {field.name for field in fields(RealRun)}
    for path in sorted(folder.glob(f"*{ENDING}"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or set(data) != names:
                continue
            report = (folder / Path(data["report"]).name).read_bytes()
        except (OSError, ValueError, TypeError):
            continue
        if hashlib.sha256(report).hexdigest() == data["report_sha256"]:
            yield RealRun(**data)


def checked(system: str, model: str, steering: str, folder: Path) -> tuple[bool, str]:
    """Whether a passed run has the present state, and a line for the person."""
    same = [
        run
        for run in _stored(folder)
        if (run.system, run.model, run.steering_sha256) == (system, model, steering)
    ]
    for run in same:
        if run.whole is True and run.exit_code == 0:
            return True, f"Checked with a real model ({model}) on {run.date}: {run.report}"
    if not same:
        why = "no run has the present skills, tool texts, rules and prompts"
    elif same[0].whole is not True:
        why = f"{same[0].report} played only a part"
    else:
        why = f"{same[0].report} ended with code {same[0].exit_code}, not as passed"
    return False, f"{NOT_CHECKED} ({model}): {why}."
