"""Labels from people: the session in the terminal, the comparison and the calibration input."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any

import pytest
from saf_core.reliability.cli import main as saf_cli
from saf_evals.judge_adapter import RUBRICS
from saf_evals.labels import QUESTIONS, load_cases

FIXTURES = Path(__file__).parents[3] / "fixtures"
CASES = FIXTURES / "judge_cases_v1.jsonl"
STRATA = FIXTURES / "judge_strata_v1.jsonl"
Out = pytest.CaptureFixture[str]


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class Desk:
    """A folder with two short cases, and a person who types."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folder, self._patch = folder, monkeypatch
        self.cases, self.agreed = folder / "cases.jsonl", folder / "agreed.json"
        self.write_cases("Restart it.", "Wait \x1b[2Jplease.")

    def write_cases(self, *answers: str) -> None:
        rows = [
            {
                "case_id": f"a{number}",
                "ticket": {"subject": "Printer", "body": "It is offline."},
                "observed": {"draft_text": answer, "evidence_text": "Article 1"},
            }
            for number, answer in enumerate(answers, 1)
        ]
        self.cases.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")

    def label(self, by: str, typed: str) -> int:
        self._patch.setattr("sys.stdin", Terminal("\n".join(typed.split()) + "\n"))
        folder = ["--folder", str(self.folder)]
        return saf_cli(["evals", "label", "--by", by, *folder, "--cases", str(self.cases)])

    def file(self, by: str) -> Path:
        return self.folder / f"labels-{by}.json"

    def labels(self, by: str) -> list[str]:
        return [row["label"] for row in json.loads(self.file(by).read_text("utf-8"))["labels"]]

    def two(self, command: str, *more: str) -> int:
        files = [str(self.file("p1")), str(self.file("p2"))]
        shared = ["--cases", str(self.cases), "--agreed", str(self.agreed)]
        return saf_cli(["evals", command, *files, *shared, *more])

    def decide(self, **values: str) -> None:
        data = json.loads(self.agreed.read_text("utf-8"))
        for row in data["disagreements"]:
            row.update(values)
        self.agreed.write_text(json.dumps(data), encoding="utf-8")

    def finish(self, report: dict[str, Any]) -> int:
        path = self.folder / "judge.json"
        path.write_text(json.dumps(report), encoding="utf-16")  # as Windows PowerShell writes it
        out = str(self.folder / "calibration.jsonl")
        return self.two("calibration-input", "--judge-report", str(path), "--out", out)


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return Desk(tmp_path, monkeypatch)


def judge_report(client: str = "live", score: int | None = 1) -> dict[str, Any]:
    scores = [{"case_id": c, "rubric": r, "score": score} for c in ("a1", "a2") for r in RUBRICS]
    return {"ok": True, "tiers": {"judge": {"judge_client": client, "scores": scores}}}


def test_labels_are_saved_and_continued(desk: Desk, capsys: Out) -> None:
    assert desk.label("p1", "g b what s good") == 0  # the input ends here, as with Ctrl+C
    assert desk.labels("p1") == ["good", "bad", "good"]
    out = capsys.readouterr().out
    assert "Please type" in out and "Saved: 3 of 8" in out and "\x1b" not in out
    assert out.count("Answer 1 of 2") == 1  # one text, four questions
    assert desk.label("p1", "bad g g b g quit") == 0  # first the skipped question
    assert desk.labels("p1") == ["good", "bad", "bad", "good", "good", "good", "bad", "good"]
    assert "All done" in capsys.readouterr().out


def test_back_changes_the_label_before(desk: Desk, capsys: Out) -> None:
    desk.label("p1", "g z b q")
    assert desk.labels("p1") == ["bad"]
    assert "Your label until now: good" in capsys.readouterr().out
    desk.label("p1", "g g g g g g g z b q")
    assert desk.labels("p1") == ["bad", *["good"] * 6, "bad"]


def test_only_a_person_at_a_terminal_labels(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: Out
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("g\n"))
    folder = ["--folder", str(desk.folder), "--cases", str(desk.cases)]
    assert saf_cli(["evals", "label", "--by", "p1", *folder]) == 2
    assert "a person" in capsys.readouterr().err and not desk.file("p1").exists()
    assert desk.label("../Jane", "g") == 2


def test_from_two_people_to_the_calibration(desk: Desk, capsys: Out) -> None:
    desk.label("p1", "g g g g b g g g")
    desk.label("p2", "g g g g b b g g")
    capsys.readouterr()
    assert desk.two("compare", "--show") == 0
    out = capsys.readouterr().out
    assert "policy_compliance: same label 100%, kappa 1.00, both good 1, both bad 1" in out
    assert "tone: same label 100%, kappa not defined" in out
    assert "a2 source_grounding: p1 good, p2 bad" in out
    assert "Answer to label" in out and "\x1b" not in out
    assert desk.finish(judge_report()) == 2  # nobody has decided yet
    assert "missing for: a2" in capsys.readouterr().err
    desk.decide(label="bad", reason="The article does not say it.")
    before = desk.agreed.read_bytes()
    assert desk.two("compare") == 0 and desk.agreed.read_bytes() == before
    assert desk.finish(judge_report()) == 0
    lines = (desk.folder / "calibration.jsonl").read_text("utf-8").splitlines()
    bad = [(r["case_id"], r["rubric"]) for r in map(json.loads, lines) if r["human_label"] == 0]
    assert len(lines) == 8
    assert bad == [("a2", "policy_compliance"), ("a2", "source_grounding")]
    capsys.readouterr()
    run = ["evals", "run", "--tier", "calibration", "--fixtures", str(STRATA)]
    assert saf_cli([*run, "--calibration", str(desk.folder / "calibration.jsonl")]) == 1
    tier = json.loads(capsys.readouterr().out)["tiers"]["calibration"]
    assert tier["stratification"]["ok"] and set(tier["rubrics"]) == set(RUBRICS)


@pytest.mark.parametrize(
    ("report", "reason"),
    [
        (judge_report(client="fake"), "stand-in"),
        (judge_report(score=None), "unknown"),
        ({"tiers": {}}, "not in the expected form"),
    ],
)
def test_an_unusable_judge_report_is_refused(
    desk: Desk, capsys: Out, report: dict[str, Any], reason: str
) -> None:
    for person in ("p1", "p2"):
        desk.label(person, "g g g g g g g g")
    desk.two("compare")
    assert desk.finish(report) == 2
    assert reason in capsys.readouterr().err


def test_files_that_do_not_fit_are_refused(desk: Desk, capsys: Out) -> None:
    desk.label("p1", "g g g g g g g g")
    desk.label("p2", "g g g")
    assert desk.two("compare") == 2 and "5 labels are missing" in capsys.readouterr().err
    desk.file("p2").write_bytes(desk.file("p1").read_bytes())
    assert desk.two("compare") == 2 and "same person" in capsys.readouterr().err
    assert desk.label("p2", "g") == 2  # the file says p1
    desk.file("p2").unlink()
    desk.label("p2", "g g g g g g g b")
    assert desk.two("compare") == 0
    desk.decide(label="good", reason="Agreed.", case_hash="0")
    assert desk.finish(judge_report()) == 2 and "does not belong" in capsys.readouterr().err
    desk.write_cases("Restart it.", "Another answer.")
    assert desk.two("compare") == 2 and "not the current" in capsys.readouterr().err
    assert desk.label("p1", "g") == 2 and len(desk.labels("p1")) == 8


def test_the_fifty_cases_are_neutral_and_have_no_label() -> None:
    cases = load_cases(CASES)
    rows = [json.loads(line) for line in CASES.read_text("utf-8").splitlines()]
    assert len(cases) == 50 and set(QUESTIONS) == set(RUBRICS)
    assert all(row.keys() == {"case_id", "ticket", "observed"} for row in rows)
    assert all(row["observed"].keys() == {"draft_text", "evidence_text"} for row in rows)
    hosts = re.findall(r"(?:https?://|@)([\w.-]+\w)", CASES.read_text("utf-8"))
    assert hosts and all(host.endswith("example.test") for host in hosts)
    strata = [json.loads(line)["case_id"] for line in STRATA.read_text("utf-8").splitlines()]
    assert strata == [case.case_id for case in cases]
