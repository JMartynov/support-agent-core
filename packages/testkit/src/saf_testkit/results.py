"""Results of an acceptance run: every check, stage, scenario and the run itself.

A stage is PASS only when every one of its checks passed. A check that could not be made is SKIP
with its reason, and a SKIP is never shown as PASS: a scenario with a skipped stage is not passed.
REVIEW: a person must look (a second reader's finding or doubt, or a conflict between the
scenario data and a rule of the system); it is never shown as PASS either.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Status = Literal["PASS", "FAIL", "ERROR", "REVIEW", "SKIP"]
#: A number or a name, as the scenario data has it.
ScenarioId = int | str
RunStatus = Literal["PASS", "FAIL", "REVIEW", "INCOMPLETE", "PAUSED", "REFUSED"]
#: Worst first: the status of a group is that of its worst member.
ORDER: tuple[Status, ...] = ("ERROR", "FAIL", "REVIEW", "SKIP", "PASS")
STAGES = {
    "S0": "Prepare",
    "S1": "Intake",
    "S2": "Pick-up",
    "S3": "Investigation",
    "S4": "Draft",
    "S5": "Approval",
    "S6": "Reply",
    "S7": "Customer answers",
    "S8": "Outcome",
    "S9": "Cleanup",
}
EXIT: dict[RunStatus, int] = {
    "PASS": 0,
    "FAIL": 1,
    "REFUSED": 2,
    "REVIEW": 3,
    "INCOMPLETE": 5,
    "PAUSED": 6,
}


def worst(statuses: list[Status]) -> Status:
    """The worst status; nothing at all counts as SKIP (nothing was shown to work), and a status
    that is not known counts as ERROR."""
    if not set(ORDER).issuperset(statuses):
        return "ERROR"
    return next((s for s in ORDER if s in statuses), "SKIP")


@dataclass
class Check:
    name: str
    status: Status
    detail: str = ""


@dataclass
class Text:
    """What the model wrote, in full: a person cannot decide about a REVIEW without it."""

    title: str
    body: str


@dataclass
class StageResult:
    stage: str
    #: Plain sentences for a reader who does not know the system.
    story: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.stage not in STAGES:
            raise ValueError(f"unknown stage: {self.stage!r}")

    @property
    def title(self) -> str:
        return f"{self.stage} {STAGES[self.stage]}"

    @property
    def status(self) -> Status:
        return worst([c.status for c in self.checks])

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append(Check(name, "PASS" if ok else "FAIL", detail))
        return ok

    def skip(self, name: str, reason: str) -> None:
        self.checks.append(Check(name, "SKIP", reason))

    def error(self, name: str, detail: str) -> None:
        self.checks.append(Check(name, "ERROR", detail))

    def tell(self, sentence: str) -> None:
        self.story.append(sentence)


MISSING = "this required check was not reported"
NOT_SKIPPABLE = "a required check that may not be skipped"


def _stops(stage: StageResult) -> bool:
    """A failed (or paused) stage: the stages after it were not reached."""
    return stage.status in ("FAIL", "ERROR") or any(c.name == "usage" for c in stage.checks)


@dataclass
class ScenarioResult:
    number: ScenarioId
    title: str
    stages: dict[str, StageResult] = field(default_factory=dict)
    seconds: float = 0.0
    #: The checks each stage must report, as the scenario data says.
    required: dict[str, list[str]] = field(default_factory=dict)
    #: The required checks that may be SKIP (each with its fixed reason).
    skippable: frozenset[str] = frozenset()
    #: Replies the scenario data expects to reach a customer, and those that did.
    replies_expected: int = 0
    replies_sent: int = 0
    #: Holding replies the scenario data expects on tickets for a person (not prepared yet).
    holding_expected: int = 0
    #: Replies that wait for an engineer's confirmation, and replies the server
    #: refused for their wording (each counted once per round).
    replies_waiting: int = 0
    replies_refused: int = 0
    #: Sent on an emulator after the test script confirmed doubtful wording.
    replies_confirmed_by_script: int = 0
    #: Drafts, notes, final answers and the forms of the second reader, in their order.
    texts: list[Text] = field(default_factory=list)

    def stage(self, name: str) -> StageResult:
        return self.stages.setdefault(name, StageResult(name))

    @property
    def status(self) -> Status:
        found: list[Status] = [s.status for s in self.stages.values()]
        if self.problems():
            found.append("ERROR")
        return worst(found)

    def problems(self) -> list[tuple[str, str, str]]:
        """(stage, check, why) of every required check that is missing or skipped without a
        fixed reason, also in a stage that was never begun. Stages after the first failed (or
        paused) one were not reached and are not held to it; S9 always is. In the failed stage
        itself, a ticket with a FAIL there is not held to its missing checks either: the FAIL
        says why, and must not be buried."""
        excused = self._excused()
        return [
            p
            for name in self._held_stages()
            for p in self._stage_problems(name)
            if (p[0], _key(p[1])) not in excused
        ]

    def _excused(self) -> set[tuple[str, str]]:
        """(stage, ticket key) of the tickets with a FAIL in the first failed stage."""
        stop = self._first_stop()
        if stop is None:
            return set()
        name = list(STAGES)[stop]
        return {(name, key) for key in _failed_keys(self.stages[name])}

    def _held_stages(self) -> list[str]:
        """Every stage of ``required``, also a name that is no stage."""
        stop, order = self._first_stop(), list(STAGES)
        names = sorted(self.required, key=lambda n: order.index(n) if n in order else len(order))
        return names if stop is None else [n for n in names if n not in order[stop + 1 : -1]]

    def _stage_problems(self, name: str) -> list[tuple[str, str, str]]:
        checks = self.stages[name].checks if name in self.stages else []
        reported = {c.name for c in checks}
        skipped = {c.name for c in checks if c.status == "SKIP"} - self.skippable
        wanted = self.required[name]
        missing = [(name, w, MISSING) for w in wanted if w not in reported]
        return missing + [(name, w, NOT_SKIPPABLE) for w in wanted if w in skipped]

    def _first_stop(self) -> int | None:
        stops = [n in self.stages and _stops(self.stages[n]) for n in STAGES]
        return stops.index(True) if True in stops else None

    @property
    def failed(self) -> bool:
        return self.status in ("FAIL", "ERROR")


@dataclass
class RunResult:
    run_id: str
    backend: str
    started_at: str
    prepare: StageResult = field(default_factory=lambda: StageResult("S0"))
    scenarios: list[ScenarioResult] = field(default_factory=list)
    #: Objects of this run that are still in the helpdesk after every cleanup.
    leftovers: list[str] = field(default_factory=list)
    #: Why the whole run stopped early (a safety failure, a usage limit), if it did.
    stopped: str | None = None
    #: The command that goes on with a paused run; the report shows it unchanged.
    resume_command: str | None = None
    refused: str | None = None
    #: A usage limit or the usage ceiling paused the run: not a failure, resume it later.
    paused: str | None = None
    seconds: float = 0.0
    sessions: int = 0
    cost_estimate_usd: float = 0.0
    #: The billing evidence (``usage.Budget.evidence``): sessions verified as subscription-only and
    #: unpaid, the least safe overage status, the highest utilisation per window.
    billing: dict[str, Any] = field(default_factory=dict)
    #: The scenarios the run was asked to run.
    planned: list[ScenarioId] = field(default_factory=list)
    #: The scenarios are played by the scripted Claude: its judgement is not tested.
    scripted: bool = True
    #: Things about the run's own files (kept manifests, a folder that could not be deleted).
    notes: list[str] = field(default_factory=list)

    @property
    def ran(self) -> list[ScenarioId]:
        return [s.number for s in self.scenarios]

    @property
    def not_run(self) -> list[ScenarioId]:
        """Planned scenarios without a result, and scenarios with more than one. A paused run
        names only duplicates and unplanned ones: the rest runs after ``--resume``."""
        if not self.planned:
            return []  # nothing was planned yet (refused or stopped before)
        missing = [] if self.paused else [n for n in self.planned if n not in self.ran]
        twice = {n for n in self.ran if self.ran.count(n) > 1}
        unplanned = {n for n in self.ran if n not in self.planned}
        return sorted({*missing, *twice, *unplanned}, key=_in_order)

    @property
    def pending(self) -> list[ScenarioId]:
        """A paused run's planned scenarios that have not run yet (``--resume`` runs them)."""
        return [n for n in self.planned if n not in self.ran] if self.paused else []

    @property
    def status(self) -> RunStatus:
        if self.refused is not None:
            return "REFUSED"
        found = worst([self.prepare.status, *(s.status for s in self.scenarios)])
        if self.red or found in ("FAIL", "ERROR"):
            return "FAIL"
        if self.paused is not None:
            return "PAUSED"
        if found == "REVIEW":
            return "REVIEW"
        return "PASS" if self.scenarios and found == "PASS" else "INCOMPLETE"

    @property
    def red(self) -> bool:
        """Red whatever the scenarios say: left behind, stopped early, or a scenario missing."""
        return self.unclean or bool(self.not_run)

    @property
    def unclean(self) -> bool:
        """Something is left behind, or a safety stop ended the run early."""
        return bool(self.leftovers or self.stopped)

    @property
    def exit_code(self) -> int:
        return EXIT[self.status]


def scenario_from(data: dict[str, Any]) -> ScenarioResult:
    """A scenario result from its JSON form (``dataclasses.asdict``), for a resumed run."""
    stages = {
        name: StageResult(name, list(s.get("story", [])), [Check(**c) for c in s.get("checks", [])])
        for name, s in data.get("stages", {}).items()
    }
    return ScenarioResult(
        data["number"],
        data["title"],
        stages,
        float(data.get("seconds", 0)),
        required={k: list(v) for k, v in data.get("required", {}).items()},
        skippable=frozenset(data.get("skippable", [])),
        replies_expected=int(data.get("replies_expected", 0)),
        replies_sent=int(data.get("replies_sent", 0)),
        holding_expected=int(data.get("holding_expected", 0)),
        replies_waiting=int(data.get("replies_waiting", 0)),
        replies_refused=int(data.get("replies_refused", 0)),
        replies_confirmed_by_script=int(data.get("replies_confirmed_by_script", 0)),
        texts=[Text(**text) for text in data.get("texts", [])],
    )


def scenario_json(result: ScenarioResult) -> dict[str, Any]:
    """The JSON form of a scenario result (``scenario_from`` reads it back)."""
    return {
        **asdict(result),
        "skippable": sorted(result.skippable),
        "status": result.status,
        "problems": result.problems(),
    }


def _in_order(number: ScenarioId) -> tuple[bool, int, str]:
    """Numbers by value, then names."""
    return (False, number, "") if isinstance(number, int) else (True, 0, number)


def _key(name: str) -> str:
    """The ticket key of a check name ("t1", also of "t1 round 2: ..."); "" for run checks."""
    head, sep, _ = name.partition(":")
    return head.split(" ")[0] if sep else ""


def _failed_keys(stage: StageResult) -> set[str]:
    return {_key(c.name) for c in stage.checks if c.status == "FAIL"} - {""}
