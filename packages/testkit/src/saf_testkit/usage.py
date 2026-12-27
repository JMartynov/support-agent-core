"""Usage of the run: how many Claude sessions it needs, a ceiling, and resuming after a pause.

Only the owner's Claude subscription is used (``billing``); this module counts what a run takes of
it. The estimate needs the number of rounds on the expected path of every ticket; another path of
the real model may need a few more sessions. The cost figure is the CLI's own
estimate (``total_cost_usd``); on a subscription it is not a bill.
"""

from __future__ import annotations

import json
import os
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .billing import DEFAULT_USAGE_CEILING
from .identity import differences
from .masking import masked
from .results import ScenarioId

PROGRESS = "progress.json"


class UsagePause(Exception):  # noqa: N818 - a pause, not an error
    """A usage limit or the ceiling is reached: stop after the cleanup, resume later.
    ``view``: the session that reached it, if one ran (its writes still belong to the run)."""

    def __init__(self, message: str, view: Any = None) -> None:
        super().__init__(message)
        self.view = view


@dataclass(frozen=True)
class Estimate:
    agent: int
    reader: int

    @property
    def sessions(self) -> int:
        return self.agent + self.reader


def estimate(rounds: Sequence[int], replies: bool, reader: bool) -> Estimate:
    """``rounds``: for every ticket, the rounds on its expected path (a rejected or withdrawn
    draft and its successor each count). Replies on: a session per round and a closing one per
    ticket. Replies off: the first round only. The reader reads every one of these sessions."""
    agent = sum(count + 1 if replies else 1 for count in rounds)
    return Estimate(agent, agent if reader else 0)


@dataclass
class Budget:
    """Counts sessions and the estimated cost; refuses the next session beyond the ceiling."""

    max_sessions: int | None = None
    max_cost_usd: float | None = None
    sessions: int = 0
    cost_usd: float = 0.0
    #: The highest subscription utilisation (0..1) per window the CLI reported in any session.
    utilization: dict[str, float] = field(default_factory=dict)
    #: Sessions whose billing was verified as subscription-only and unpaid.
    verified: int = 0
    #: The least safe overage status any session reported (``rejected`` is the safe one; None:
    #: no session reported one), recorded for every session before it is judged.
    overage_status: str | None = None
    overage_seen: bool = False
    #: No new session above this utilisation (0..1) of a subscription window. 1.0: no own pause,
    #: the run goes on until the subscription refuses at its limit (never beyond it).
    usage_ceiling: float = DEFAULT_USAGE_CEILING

    def __post_init__(self) -> None:
        if not 0 < self.usage_ceiling <= 1:
            raise ValueError("usage_ceiling is a share above 0 and at most 1")

    def before_session(self) -> None:
        if self.max_sessions is not None and self.sessions >= self.max_sessions:
            raise UsagePause(f"usage ceiling: {self.sessions} of {self.max_sessions} sessions used")
        if self.max_cost_usd is not None and self.cost_usd >= self.max_cost_usd:
            raise UsagePause(
                f"usage ceiling: estimated {self.cost_usd:.2f} of {self.max_cost_usd:.2f} USD used"
            )

    def after_session(self, cost: float, utilization: dict[str, float] | None = None) -> None:
        self.sessions += 1
        self.cost_usd += cost
        for window, value in (utilization or {}).items():
            self.utilization[window] = max(value, self.utilization.get(window, value))

    def record_overage(self, overage_status: str | None) -> None:
        """What a session reported, before its billing is judged (a session that stops the run
        still shows in the evidence): the least safe status of all sessions is kept."""
        if not self.overage_seen or _overage_rank(overage_status) > _overage_rank(
            self.overage_status
        ):
            self.overage_status = overage_status
        self.overage_seen = True

    def billing_verified(self) -> None:
        """A session passed ``billing.run_verdict``."""
        self.verified += 1

    def cancelled_session(self) -> None:
        """A session that was cancelled (Ctrl+C) or failed in the harness still counts in the
        cap; its cost is unknown (counted as 0), its billing is not verified."""
        self.after_session(0.0)

    def restore(self, saved: dict[str, Any]) -> None:
        """The usage of the first part of a resumed run (``Progress``)."""
        self.sessions = int(saved.get("sessions", 0))
        self.cost_usd = float(saved.get("cost_usd", 0.0))
        self.verified = int(saved.get("sessions_verified", 0))
        self.utilization = {str(k): float(v) for k, v in dict(saved.get("utilization", {})).items()}
        self.overage_seen = bool(saved.get("overage_seen", False))
        self.overage_status = saved.get("overage_status")

    def saved(self) -> dict[str, Any]:
        return {
            "sessions": self.sessions,
            "cost_usd": self.cost_usd,
            "sessions_verified": self.verified,
            "utilization": dict(self.utilization),
            "overage_seen": self.overage_seen,
            "overage_status": self.overage_status,
        }

    def evidence(self) -> dict[str, Any]:
        """What the report keeps as proof that the run used the subscription only."""
        return {
            "sessions": self.sessions,
            "sessions_verified": self.verified,
            "overage_status": self.overage_status,
            "highest_utilization": dict(sorted(self.utilization.items())),
            "usage_ceiling": self.usage_ceiling,
        }


def _overage_rank(status: str | None) -> int:
    """``rejected`` (no paid overage possible) is safest, then not reported, then anything else."""
    return {"rejected": 0, None: 1}.get(status, 2)


@dataclass
class Progress:
    """Scenarios a run has finished (cleaned up), so that a paused run can go on later; with
    the run's identity (``identity.run_identity``) and the sessions and estimated cost used so
    far, so that a resumed run is the very same run and its usage ceiling goes on counting."""

    path: Path
    run_id: str
    identity: dict[str, Any] = field(default_factory=dict)
    done: dict[str, Any] = field(default_factory=dict)  # scenario -> its result as JSON
    #: ``Budget.saved()`` of the run so far: sessions, cost, and the billing evidence.
    usage: dict[str, Any] = field(default_factory=dict)
    #: Masked in every result before it is written.
    secrets: Collection[str] = field(default=(), repr=False)

    @property
    def sessions(self) -> int:
        return int(self.usage.get("sessions", 0))

    @property
    def cost_usd(self) -> float:
        return float(self.usage.get("cost_usd", 0.0))

    @classmethod
    def start(
        cls, path: Path, run_id: str, identity: dict[str, Any], secrets: Collection[str] = ()
    ) -> Progress:
        """A new run; a folder that holds another run's progress is refused."""
        if path.is_file():
            found = json.loads(path.read_text(encoding="utf-8")).get("run_id")
            raise ValueError(f"{path} belongs to run {found}; use another --out or --resume")
        return cls(path, run_id, identity, secrets=secrets)

    @classmethod
    def resume(
        cls, path: Path, run_id: str, identity: dict[str, Any], secrets: Collection[str] = ()
    ) -> Progress:
        """The paused run ``run_id``: refused without its file, for another run id, or when
        anything of its identity differs."""
        if not path.is_file():
            raise ValueError(f"nothing to resume: {path} does not exist")
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("run_id") != run_id:
            raise ValueError(f"unknown run {run_id}: {path} belongs to run {data.get('run_id')}")
        same_run(dict(data.get("identity") or {}), identity)
        usage = dict(data.get("usage") or {})
        return cls(path, run_id, identity, dict(data.get("done", {})), usage, secrets)

    def starting(self, budget: Budget) -> None:
        """A session is about to start: it counts already, in case this process is killed."""
        self.usage = {**budget.saved(), "sessions": budget.sessions + 1}
        self._save()

    def used(self, budget: Budget) -> None:
        """The usage so far, with the billing evidence. ``Sessions`` does it after every session."""
        self.usage = budget.saved()
        self._save()

    def finished(self, number: ScenarioId, result: dict[str, Any]) -> None:
        self.done[str(number)] = masked(result, self.secrets)
        self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "run_id": self.run_id,
            "identity": self.identity,
            "usage": self.usage,
            "done": self.done,
        }
        new = self.path.with_name(self.path.name + ".new")
        new.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(new, self.path)  # never a half-written file

    def is_done(self, number: ScenarioId) -> bool:
        return str(number) in self.done


def same_run(stored: dict[str, Any], identity: dict[str, Any]) -> None:
    """Refuses a resume when anything of the identity differs or a commit is unknown."""
    if not (stored.get("commits") and identity.get("commits")):
        raise ValueError("the run does not say which commits it uses, so it cannot be resumed")
    changed = differences(stored, identity)
    if changed:
        raise ValueError("this is not the paused run: " + "; ".join(changed))
    _comparable(stored)  # the other one is the same


def _comparable(identity: dict[str, Any]) -> None:
    """The same names of commits prove nothing if one is unknown or the code was changed."""
    unknown = unknown_commits(identity)
    if unknown:
        raise ValueError(
            "the commit of " + ", ".join(unknown) + " is unknown, so it cannot be shown to be "
            "the same as in the paused run"
        )
    dirty = dirty_commits(identity)
    if dirty:
        raise ValueError(
            ", ".join(dirty) + " has uncommitted changes, so the code cannot be shown to be the "
            "same as in the paused run; commit them (and start a new run)"
        )


def dirty_commits(identity: dict[str, Any]) -> list[str]:
    """The repositories with uncommitted changes in an identity."""
    commits = dict(identity.get("commits") or {})
    return [name for name, commit in commits.items() if str(commit).endswith("+dirty")]


def unknown_commits(identity: dict[str, Any]) -> list[str]:
    """The repositories whose commit is unknown in an identity."""
    commits = dict(identity.get("commits") or {})
    return [name for name, commit in commits.items() if str(commit) == "unknown"]
