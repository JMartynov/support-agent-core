"""Session limits, and a resume that goes on only with the very same run."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from saf_testkit import billing, usage
from saf_testkit.affected.changes import GitError, files
from saf_testkit.guided import computer
from saf_testkit.guided.smoke import claude_check
from saf_testkit.identity import commit_of, files_hash, run_identity
from saf_testkit.models import Billing
from saf_testkit.results import ScenarioResult, scenario_from, scenario_json

RUN_ID = "accept20261223000000ab12"
SAME: dict[str, Any] = {
    "mode": "real",
    "model": "m",
    "replies": True,
    "scenarios": [12, 13],
    "commits": {"core": "1"},
    "data_sha256": "d",
}


# ------------------------------------------------------------------ budget


def test_the_estimate_counts_rounds_closing_sessions_and_the_reader() -> None:
    assert usage.estimate([2, 1], replies=True, reader=True) == usage.Estimate(5, 5)
    assert usage.estimate([2, 1], replies=True, reader=False).sessions == 5
    assert usage.estimate([2, 1], replies=False, reader=True) == usage.Estimate(2, 2)


def test_no_session_beyond_the_ceiling() -> None:
    budget = usage.Budget(max_sessions=2)
    for _ in range(2):
        budget.before_session()
        budget.after_session(0.3)
    with pytest.raises(usage.UsagePause, match="2 of 2 sessions"):
        budget.before_session()
    with pytest.raises(usage.UsagePause, match="0.60 of 0.50 USD"):
        usage.Budget(max_cost_usd=0.5, cost_usd=0.6).before_session()


@pytest.mark.parametrize("ceiling", [0, -1, 1.01, 80])
def test_a_ceiling_is_a_share_of_the_window(ceiling: float) -> None:
    with pytest.raises(ValueError, match="usage_ceiling"):
        usage.Budget(usage_ceiling=ceiling)


def test_the_ceiling_is_the_guards_default_unless_the_caller_sets_it() -> None:
    assert usage.Budget().usage_ceiling == billing.DEFAULT_USAGE_CEILING
    at = Billing(utilization={"five_hour": 1.0, "seven_day": 0.97})
    assert billing.usage_ceiling_problem(at, usage.Budget(usage_ceiling=1.0).usage_ceiling) is None


def test_the_least_safe_overage_status_is_kept() -> None:
    budget = usage.Budget()
    for status in ("rejected", None, "rejected"):
        budget.record_overage(status)
    assert budget.overage_seen and budget.overage_status is None  # not reported beats rejected
    budget.record_overage("allowed")
    budget.record_overage("rejected")
    assert budget.evidence()["overage_status"] == "allowed"


# ------------------------------------------------------------------ progress and resume


def _paused(path: Path, identity: dict[str, Any]) -> usage.Budget:
    first = usage.Budget(sessions=9, cost_usd=0.9, verified=8, utilization={"five_hour": 0.3})
    first.record_overage("rejected")
    usage.Progress.start(path, RUN_ID, identity).used(first)
    return first


def test_a_resumed_run_goes_on_counting_and_keeps_the_evidence(tmp_path: Path) -> None:
    path = tmp_path / usage.PROGRESS
    first = _paused(path, SAME)
    again = usage.Budget(max_sessions=9)
    again.restore(usage.Progress.resume(path, RUN_ID, SAME).usage)
    assert again.evidence() == first.evidence() and again.cost_usd == 0.9
    with pytest.raises(usage.UsagePause):
        again.before_session()


def test_finished_scenarios_survive_a_pause(tmp_path: Path) -> None:
    path = tmp_path / usage.PROGRESS
    result = ScenarioResult("mail_3", "Example", required={"S1": ["ticket opened"]})
    result.skippable = frozenset({"reader"})
    result.replies_sent = 2
    result.stage("S1").check("ticket opened", True, "3")
    result.stage("S1").tell("Opened.")
    usage.Progress.start(path, RUN_ID, SAME).finished("mail_3", scenario_json(result))
    again = usage.Progress.resume(path, RUN_ID, SAME)
    assert again.is_done("mail_3") and not again.is_done("mail_4")
    assert scenario_from(again.done["mail_3"]) == result


@pytest.mark.parametrize(
    "change",
    [
        {"mode": "scripted"},
        {"model": "x"},
        {"replies": False},
        {"scenarios": [12]},
        {"commits": {"core": "2"}},
        {"data_sha256": "e"},
        {"one more": 1},
        {"one more": None},
    ],
)
def test_another_run_is_not_resumed(change: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / usage.PROGRESS
    _paused(path, SAME)
    with pytest.raises(ValueError, match=f"not the paused run: {next(iter(change))}"):
        usage.Progress.resume(path, RUN_ID, {**SAME, **change})


@pytest.mark.parametrize(
    ("commit", "why"),
    [("unknown", "commit of core is unknown"), ("1+dirty", "core has uncommitted changes")],
)
def test_code_that_cannot_be_compared_is_not_resumed(commit: str, why: str, tmp_path: Path) -> None:
    path = tmp_path / usage.PROGRESS
    identity = {**SAME, "commits": {"core": commit}}
    _paused(path, identity)
    with pytest.raises(ValueError, match=why):
        usage.Progress.resume(path, RUN_ID, identity)


@pytest.mark.parametrize("identity", [{}, {"mode": "real"}, {"commits": {}}])
def test_a_run_without_an_identity_is_not_resumed(identity: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / usage.PROGRESS
    _paused(path, identity)
    with pytest.raises(ValueError, match="which commits"):
        usage.Progress.resume(path, RUN_ID, identity)


def test_the_progress_holds_no_secret(tmp_path: Path) -> None:
    path = tmp_path / usage.PROGRESS
    known = {"FAKE_KEY_1"}
    usage.Progress.start(path, RUN_ID, SAME, known).finished("a", {"texts": ["is FAKE_KEY_1"]})
    again = usage.Progress.resume(path, RUN_ID, SAME, known)
    again.finished("b", {"texts": ["is fake_key_1"]})
    assert "fake_key" not in path.read_text("utf-8").lower()
    assert again.done["a"] == again.done["b"] == {"texts": ["is [masked]"]}


def test_a_session_that_never_ended_counts(tmp_path: Path) -> None:
    path = tmp_path / usage.PROGRESS
    usage.Progress.start(path, RUN_ID, SAME).starting(usage.Budget(sessions=2, verified=2))
    again = usage.Budget()
    again.restore(usage.Progress.resume(path, RUN_ID, SAME).usage)
    assert (again.sessions, again.verified) == (3, 2)
    assert [p.name for p in tmp_path.iterdir()] == [usage.PROGRESS]


def test_a_folder_belongs_to_one_run(tmp_path: Path) -> None:
    path = tmp_path / usage.PROGRESS
    with pytest.raises(ValueError, match="nothing to resume"):
        usage.Progress.resume(path, RUN_ID, SAME)
    _paused(path, SAME)
    with pytest.raises(ValueError, match="belongs to run"):
        usage.Progress.start(path, "accept20261223000000ff99", SAME)
    with pytest.raises(ValueError, match="unknown run"):
        usage.Progress.resume(path, "accept20261223000000ff99", SAME)


# ------------------------------------------------------------------ identity


def _git(folder: Path, *args: str) -> None:
    who = ["-c", "user.name=Test", "-c", "user.email=test@example.test"]
    command = ["git", "-C", str(folder), *who, *args]
    subprocess.run(command, check=True, capture_output=True)  # noqa: S603 - fixed commands


def test_the_identity_names_the_commit_and_uncommitted_changes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.txt").write_text("1", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "--no-gpg-sign", "-m", "first")
    clean = commit_of(repo)
    assert len(clean) == 40
    (repo / "new.txt").write_text("1", encoding="utf-8")
    assert commit_of(repo) == clean + "+dirty"  # a new file can change a run as well
    (repo / "new.txt").unlink()
    (repo / "a.txt").write_text("2", encoding="utf-8")
    identity = run_identity({"mode": "real"}, {"core": repo}, "d")
    assert identity == {"mode": "real", "commits": {"core": clean + "+dirty"}, "data_sha256": "d"}
    assert usage.dirty_commits(identity) == ["core"]
    missing = run_identity({}, {"core": tmp_path / "missing"}, "d")
    assert usage.unknown_commits(missing) == ["core"]
    with pytest.raises(ValueError, match="commits"):
        run_identity({"commits": {}}, {}, "d")


def test_the_hash_follows_names_and_contents_but_not_the_place(tmp_path: Path) -> None:
    def data(root: Path, name: str = "a.yaml", text: str = "x") -> str:
        (root / "data" / "__pycache__").mkdir(parents=True)
        (root / "data" / name).write_text(text, encoding="utf-8")
        (root / "data" / "__pycache__" / "x.pyc").write_text(str(root), encoding="utf-8")
        return files_hash([root / "data"], root)

    first = data(tmp_path / "1")
    assert data(tmp_path / "2") == first
    assert data(tmp_path / "3", name="b.yaml") != first
    assert data(tmp_path / "4", text="y") != first
    assert data(tmp_path / "5", name="a", text="bX") != data(tmp_path / "6", name="ab", text="X")


def test_the_state_is_unknown_when_git_cannot_tell(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def git(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        failed = "status" in command
        return subprocess.CompletedProcess(command, int(failed), "" if failed else "abc")

    monkeypatch.setattr(subprocess, "run", git)
    assert commit_of(tmp_path) == "unknown"


def test_a_program_in_the_current_folder_is_never_started(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in ("git", "claude", "powershell", "pbcopy", "xclip"):
        for ending in ("", ".exe"):
            (tmp_path / f"{name}{ending}").touch(0o755)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.chdir(tmp_path)
    started: list[Any] = []
    for name in ("run", "Popen"):
        monkeypatch.setattr(subprocess, name, lambda *a, **_: started.append(a))
    assert commit_of(tmp_path) == "unknown"
    with pytest.raises(GitError):
        files(tmp_path)
    assert computer.copy("text") is False
    assert computer.open_claude(tmp_path) is False
    assert not claude_check().ok
    assert started == []
