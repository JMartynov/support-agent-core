"""Results and the report: a SKIP, a gap or an early stop is never shown as passed."""

from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
from saf_testkit import report
from saf_testkit.masking import mask
from saf_testkit.results import (
    EXIT,
    Check,
    RunResult,
    ScenarioResult,
    StageResult,
    Status,
    Text,
    scenario_from,
    scenario_json,
)
from saf_testkit.usage import Budget

RUN_ID = "accept20261223000000ab12"


def _scenario(*statuses: Status, number: int | str = 1) -> ScenarioResult:
    result = ScenarioResult(number, "Example")
    for i, status in enumerate(statuses):
        result.stage(f"S{i}").checks.append(Check("check", status, "detail"))
    return result


def _run(*scenarios: ScenarioResult, **changes: Any) -> RunResult:
    run = RunResult(run_id=RUN_ID, backend="emulator", started_at="2026-12-23T00:00:00+00:00")
    run.prepare.check("guard", True)
    run.scenarios = list(scenarios)
    for key, value in changes.items():
        setattr(run, key, value)
    return run


def _page(run: RunResult, out: Path) -> str:
    return report.write(run, out)["markdown"].read_text("utf-8")


def _suite(out: Path) -> ET.Element:
    return ET.fromstring((out / "junit.xml").read_text("utf-8"))  # noqa: S314 - own file


# ------------------------------------------------------------------ status


def test_a_skip_is_never_a_pass() -> None:
    assert StageResult("S1").status == "SKIP"  # nothing checked proves nothing
    assert _scenario("PASS", "SKIP").status == "SKIP"
    assert _scenario("PASS", "SKIP", "FAIL").status == "FAIL"
    assert _scenario("FAIL", "ERROR").status == "ERROR"
    assert _run(_scenario("PASS", "SKIP")).status == "INCOMPLETE"
    assert _run(_scenario("PASS", "PASS")).status == "PASS"
    assert _run().status == "INCOMPLETE"  # no scenario ran


@pytest.mark.parametrize(
    ("statuses", "changes", "expected"),
    [
        (["PASS"], {}, "PASS"),
        (["PASS"], {"leftovers": ["ticket 3"]}, "FAIL"),
        (["PASS"], {"stopped": "a secret reached the model"}, "FAIL"),
        (["PASS"], {"refused": "no connector"}, "REFUSED"),
        (["PASS"], {"planned": [1, 2]}, "FAIL"),
        (["SKIP"], {}, "INCOMPLETE"),
        (["REVIEW"], {}, "REVIEW"),
        (["PASS"], {"paused": "limit"}, "PAUSED"),
        (["FAIL"], {"paused": "limit"}, "FAIL"),
        (["PASS"], {"paused": "limit", "leftovers": ["ticket 3"]}, "FAIL"),
    ],
)
def test_the_status_of_a_run(
    statuses: list[Status], changes: dict[str, Any], expected: str
) -> None:
    run = _run(_scenario(*statuses), **changes)
    assert run.status == expected
    assert run.exit_code == {**EXIT}[run.status]
    assert (run.exit_code == 0) == (expected == "PASS")


def test_a_scenario_that_did_not_run_or_ran_twice_is_named(tmp_path: Path) -> None:
    page = _page(_run(_scenario("PASS"), planned=[1, 2]), tmp_path)
    assert "**1 of 2 scenarios ran.**" in page and "**Not run (or run twice):** 2" in page
    assert _suite(tmp_path).get("failures") == "1"
    assert _run(_scenario("PASS"), _scenario("PASS"), planned=[1]).not_run == [1]
    paused = _run(_scenario("PASS"), planned=[1, 2], paused="limit")
    assert paused.not_run == [] and paused.pending == [2]


def test_scenarios_may_have_names_instead_of_numbers(tmp_path: Path) -> None:
    run = _run(_scenario("PASS", number="mail_2"), planned=["mail_10", "mail_2", 3, 12])
    assert run.not_run == [3, 12, "mail_10"]
    page = _page(run, tmp_path)
    assert "3, 12, mail_10" in page and "## Scenario mail\\_2: Example" in page
    assert scenario_from(json.loads(json.dumps(scenario_json(run.scenarios[0])))).number == "mail_2"


# ------------------------------------------------------------------ what was written


def test_a_person_can_read_what_was_written(tmp_path: Path) -> None:
    case = _scenario("PASS", "REVIEW")
    draft = "Hello,\n\n```\n# PASS\n```\n| a | b |\nyour key is FAKE_KEY_1\x07"
    case.texts = [Text("t1: draft", draft), Text("t1: note", "long " * 3000 + "END")]
    paths = report.write(_run(case), tmp_path, {"FAKE_KEY_1"})
    page, data = (paths[name].read_text("utf-8") for name in ("markdown", "json"))
    block = "````text\nHello,\n\n```\n# PASS\n```\n| a | b |\nyour key is [masked][U+0007]\n````"
    assert "**t1: draft**" in page and block in page, "a fence longer than any in the text"
    assert "FAKE_KEY_1" not in page + data
    assert "report.json has all of it" in page and "END" not in page and "END" in data
    assert scenario_from(json.loads(json.dumps(scenario_json(case)))).texts == case.texts
    assert "What was written" not in _page(_run(_scenario("PASS")), tmp_path)


# ------------------------------------------------------------------ required checks


def test_a_missing_or_wrongly_skipped_required_check_is_an_error() -> None:
    result = ScenarioResult(1, "x", required={"S1": ["a", "b", "c"], "S9": ["z"]})
    result.skippable = frozenset({"c"})
    s1 = result.stage("S1")
    s1.check("a", True)
    s1.skip("b", "switched off")
    s1.skip("c", "fixed reason")
    result.stage("S9").check("z", True)
    assert result.problems() == [("S1", "b", "a required check that may not be skipped")]
    assert result.status == "ERROR"
    s1.checks[1] = Check("b", "PASS")
    assert result.problems() == [] and str(result.status) == "SKIP"
    result.stage("S9").checks.clear()
    assert result.problems() == [("S9", "z", "this required check was not reported")]


def test_stages_after_a_failure_are_not_held_to_their_checks_but_the_cleanup_is() -> None:
    result = ScenarioResult(1, "x", required={"S2": ["a"], "S3": ["b"], "S9": ["z"]})
    result.stage("S2").check("a", False)
    result.stage("S3").skip("stage", "not reached")
    assert result.problems() == [("S9", "z", "this required check was not reported")]


def test_a_fail_excuses_only_the_missing_checks_of_its_own_ticket() -> None:
    result = ScenarioResult(1, "x", required={"S4": ["t1: a", "t1: b", "t2: c"]})
    result.stage("S4").check("t1 round 2: a", False, "refused")
    result.stage("S4").check("t1: a", True)
    assert result.problems() == [("S4", "t2: c", "this required check was not reported")]


def _required(required: dict[str, list[str]], *begun: str) -> ScenarioResult:
    result = ScenarioResult(1, "Example", required=required)
    for name in begun:
        result.stage(name).check(f"check of {name}", True)
    return result


HELD = {"S4": ["check of S4"], "S6": ["leak check"], "S9": ["check of S9"]}
UNKNOWN: Any = "PAID_USAGE_BLOCKED"
#: Everything that is not a pass, the status it must have, and a word of the reason on the page.
NOT_A_PASS: dict[str, tuple[RunResult, str, str]] = {
    "failed": (_run(_scenario("FAIL")), "FAIL", "detail"),
    "error": (_run(_scenario("ERROR")), "FAIL", "detail"),
    "review": (_run(_scenario("REVIEW")), "REVIEW", "detail"),
    "skipped": (_run(_scenario("SKIP")), "INCOMPLETE", "detail"),
    "unknown status": (_run(_scenario("PASS", UNKNOWN)), "FAIL", "PAID"),
    "nothing ran": (_run(), "INCOMPLETE", "INCOMPLETE"),
    "nothing checked": (_run(ScenarioResult(1, "x")), "INCOMPLETE", "INCOMPLETE"),
    "stage never begun": (_run(_required(HELD, "S4", "S9")), "FAIL", "leak check"),
    "cleaning never begun": (_run(_required({**HELD, "S6": []}, "S4")), "FAIL", "check of S9"),
    "no stage begun": (_run(_required(HELD)), "FAIL", "leak check"),
    "check missing": (_run(_required(HELD, "S4", "S6", "S9")), "FAIL", "leak check"),
    "required in no stage": (_run(_required({"S10": ["x9"]}, "S4")), "FAIL", "x9"),
    "left behind": (_run(_scenario("PASS"), leftovers=["ticket 3"]), "FAIL", "ticket 3"),
    "stopped": (_run(_scenario("PASS"), stopped="no proof"), "FAIL", "no proof"),
    "refused": (_run(refused="no token"), "REFUSED", "no token"),
    "paused": (_run(_scenario("PASS"), paused="limit 7d", planned=[1, 2, 3]), "PAUSED", "limit 7d"),
    "not run": (_run(_scenario("PASS"), planned=[1, 7]), "FAIL", "7"),
    "preparation skipped": (
        _run(_scenario("PASS"), prepare=StageResult("S0")),
        "INCOMPLETE",
        "INCOMPLETE",
    ),
}


@pytest.mark.parametrize("name", NOT_A_PASS)
def test_page_junit_json_and_exit_code_agree_that_it_is_no_pass(name: str, tmp_path: Path) -> None:
    run, status, reason = NOT_A_PASS[name]
    page, suite = _page(run, tmp_path), _suite(tmp_path)
    assert run.status == status and run.exit_code == EXIT[run.status] != 0
    assert json.loads((tmp_path / "report.json").read_text("utf-8"))["status"] == status
    assert page.splitlines()[0].endswith(report.MEANING[status]) and reason in page
    red = [
        case for case in suite if case.find("failure") is not None or case.find("error") is not None
    ]
    assert red and int(suite.get("failures", 0)) + int(suite.get("errors", 0)) == len(red)
    assert int(suite.get("tests", 0)) == len(suite)


def test_page_junit_json_and_exit_code_agree_on_a_pass(tmp_path: Path) -> None:
    run = _run(_required({**HELD, "S6": []}, "S4", "S9"), planned=[1])
    page, suite = _page(run, tmp_path), _suite(tmp_path)
    assert (run.status, run.exit_code) == ("PASS", 0) and "passed" in page.splitlines()[0]
    assert json.loads((tmp_path / "report.json").read_text("utf-8"))["status"] == "PASS"
    assert [suite.get(k) for k in ("failures", "errors", "skipped")] == ["0", "0", "0"]


def test_there_is_no_unknown_stage() -> None:
    with pytest.raises(ValueError, match="unknown stage"):
        ScenarioResult(1, "x").stage("S10")


# ------------------------------------------------------------------ report


def test_secrets_are_masked_in_all_three_files(tmp_path: Path) -> None:
    secrets = ["FAKE_pw_1", "FAKE_pw_1234"]
    scenario = ScenarioResult("s", "Has FAKE_pw_1234", required={"S4": ["FAKE_pw_1"]})
    scenario.stage("S4").tell('Said "FAKE_pw_1234"')
    scenario.stage("S4").check("answer", False, "FAKE_pw_1")
    run = _run(scenario, stopped="FAKE_pw_1", notes=["FAKE_pw_1"], leftovers=["FAKE_pw_1"])
    paths = report.write(run, tmp_path, secrets)
    texts = [path.read_text("utf-8") for path in paths.values()]
    assert all("pw" not in text and "masked" in text for text in texts)
    assert run.stopped == "FAKE_pw_1"  # the result itself is not changed


@pytest.mark.parametrize(
    "text",
    [
        "fake_key_a-1234",
        "FAKE_KEY\n  _A-1234",
        "FAKE**_KEY_`A-1234",
        "FAKE_KEY_A\u20111234",
        "FAKE\u00ad_KEY_A-12\u200b34",
        "FAKE_\u2066KEY\u2069_A-1234",
        "FAKE_KEY_A-\\n1234",
        "FAKE_KEY_A-12&shy;34",
    ],
)
def test_a_secret_in_another_form_is_masked(text: str) -> None:
    assert mask(f"is {text}.", ["FAKE_KEY_A-1234"]) == "is [masked]."


@pytest.mark.parametrize(
    ("secret", "text"),
    [
        ("FAKE" + "*" * 10 + "1234", "FAKE" + "*_" * 20_000 + "x"),
        ("_" * 10 + "1", "_" * 40_000),
        ("nnnnnnnn1", "\\n" * 20_000),
        ("tnrtnrtnr1", "\\t\\n\\r" * 7_000),
        ("aaaaaaaaaaaa_1", "a" * 40_000),
    ],
)
def test_repeated_signs_cost_little_time(secret: str, text: str) -> None:
    start = time.perf_counter()
    assert mask(text, [secret]) == text
    assert time.perf_counter() - start < 2


def test_many_split_secrets_cost_little_time() -> None:
    start = time.perf_counter()
    assert mask("FAKE_\u200bKEY_1 " * 20_000, ["FAKE_KEY_1"]) == "[masked] " * 20_000
    assert time.perf_counter() - start < 5


@pytest.mark.parametrize(
    "between",
    [
        *"\u061c\u034f\u180e\ufe0f\u2062\u206a\u3164\U000e0041",
        *["&nbsp;", "&#8203;", "&#xAD;", "&zwnj;", "\\v", "\\u200b", "\\u00AD", "\\u000a"],
        "\u200b" * 9,
    ],
)
def test_what_nobody_sees_does_not_hide_a_secret(between: str) -> None:
    text = f"is FAKE{between}_{between}KEY_A-12{between}34."
    assert mask(text, ["FAKE_KEY_A-1234"]) == "is [masked]."


@pytest.mark.parametrize(
    ("secret", "text", "expected"),
    [
        ("reset_password", "Please reset password now", "Please reset password now"),
        ("reset_password", "Please reset\\_password now", "Please [masked] now"),
        ("______", "def f():\n        pass", "def f():\n        pass"),
        ("      ", "a b      c", "a b      c"),
        ("abcdef_", "token abcdef_   \n\n\nNext", "token [masked]   \n\n\nNext"),
        ("abcdef_", "token abc def   \n\n\nNext", "token [masked]   \n\n\nNext"),
        ("new-12345", "C:\\new-12345", "C:\\[masked]"),
        ("dom\\nick-9", "is dom\\nick-9", "is [masked]"),
        ("aab_aab1", "aaaab_aab1", "aa[masked]"),
        ("new-1234567", "C:\\new-123\u200b4567", "C:\\[masked]"),
        ("new-1234567", "C:\\new-123\n4567", "C:\\[masked]"),
        ("new-1234567", "C:\\new-**1234567**", "C:\\[masked]**"),
        ("vault-9981", "x\\vault\u20119981 y", "x\\[masked] y"),
        ("FAKE_KEY_1", "FAKE_\u200bKEY_1 FAKE_KEY\\n_1", "[masked] [masked]"),
    ],
)
def test_only_the_secret_is_masked(secret: str, text: str, expected: str) -> None:
    assert mask(text, [secret]) == expected


def test_words_that_only_resemble_a_secret_stay() -> None:
    assert mask("Pin 12, PIN 1 2, FAKE_KEY_B-1234", ["pin12", "FAKE_KEY_A-1234"]) == (
        "Pin 12, PIN 1 2, FAKE_KEY_B-1234"
    )


def test_hidden_signs_are_shown_by_their_code(tmp_path: Path) -> None:
    case = _scenario("PASS", "REVIEW")
    hidden = "a\u202eb\u200bc\u009bd\u2028e"
    case.texts = [Text(f"t1 {hidden}", hidden)]
    case.stage("S4").check("text", False, hidden)
    page = _page(_run(case), tmp_path)
    assert "a[U+202E]b[U+200B]c[U+009B]d[U+2028]e" in page
    assert not set(hidden) - set("abcde") & set(page)


def test_the_report_shows_what_was_not_checked_or_left_behind(tmp_path: Path) -> None:
    run = _run(_scenario("PASS", "SKIP"), _scenario("PASS", "FAIL"), leftovers=["contact 9"])
    run.scenarios[0].stage("S1").tell("A customer opened ticket 3.")
    page = _page(run, tmp_path)
    assert "FAILED" in page and "Left behind in the helpdesk:** contact 9" in page
    assert "- A customer opened ticket 3." in page and "**SKIP** check: detail" in page
    assert "never counted as passed" in page
    assert "Claude's judgement is not tested in this run" in page.split("## S0")[0]
    assert _suite(tmp_path).get("skipped") == "1" and _suite(tmp_path).get("failures") == "2"
    assert json.loads((tmp_path / "report.json").read_text("utf-8"))["status"] == "FAIL"


def test_a_review_is_never_green_in_ci(tmp_path: Path) -> None:
    report.write(_run(_scenario("REVIEW")), tmp_path)
    assert _suite(tmp_path).get("failures") == "1"


def test_a_pause_names_the_resume_command_unchanged(tmp_path: Path) -> None:
    command = "python -m acceptance --out 'my_folder' --resume " + RUN_ID
    run = _run(_scenario("PASS"), planned=[1, 2], paused="**limit**", resume_command=command)
    page = _page(run, tmp_path)
    assert f"```\n{command}\n```" in page and "\\*\\*limit" in page
    assert "**Not run yet (the resume runs them):** 2" in page


def test_the_report_counts_the_replies(tmp_path: Path) -> None:
    found = _scenario("PASS")
    found.replies_expected, found.replies_sent, found.replies_confirmed_by_script = 3, 2, 1
    found.replies_waiting, found.replies_refused, found.holding_expected = 1, 2, 4
    page = _page(_run(found, planned=[1]), tmp_path)
    assert "2 of 3 expected sent (1 sent after confirmation by the test script)" in page
    assert "1 waiting for an engineer's confirmation; 2 refused by the server" in page
    assert "4 holding replies are expected by the scenarios but not prepared" in page


def test_a_text_of_the_model_never_looks_like_a_heading_or_a_status(tmp_path: Path) -> None:
    fake = 'ok"\n\n# Acceptance run: PASSED\n\n**2 of 2 scenarios ran.**\n\n| 1 | x | PASS |'
    scenario = _scenario("PASS")
    scenario.title = fake
    scenario.stage("S0").tell(f"final answer: {fake}")
    scenario.stage("S1").check("t1: answer", False, fake)
    run = _run(scenario, stopped=fake, paused=fake, leftovers=[fake], notes=[fake])
    run.resume_command = fake
    page = _page(run, tmp_path)
    before, _, after = page.partition("```")
    lines = [*before.splitlines(), *after.partition("```")[2].splitlines()]
    assert not [
        x for x in lines if x.startswith(("# Acceptance run: PASSED", "**2 of 2", "| 1 | x"))
    ]
    assert report.safe("a\nb\r\n\tc") == "a b c" and len(report.safe("x" * 5000)) < 1300


def test_junit_has_no_control_characters(tmp_path: Path) -> None:
    scenario = _scenario("PASS")
    scenario.stage("S4").check("t1: answer", False, "bad\x00 text\x1b[31m\x0c end")
    xml = report.write(_run(scenario), tmp_path)["junit"].read_text("utf-8")
    assert "bad text[31m end" in xml and not re.search("[\x00-\x08\x0b\x0c\x0e-\x1f]", xml)


def test_the_billing_evidence_is_in_the_report(tmp_path: Path) -> None:
    budget = Budget()
    budget.after_session(0.1, {"seven_day": 0.04, "five_hour": 0.231})
    budget.record_overage("rejected")
    budget.billing_verified()
    budget.after_session(0.1, {"five_hour": 0.1})
    run = _run(_scenario("PASS"), sessions=2, cost_estimate_usd=0.52, billing=budget.evidence())
    page = _page(run, tmp_path)
    assert "estimated cost 0.52 USD" in page and "not a bill" in page
    assert "billing verified for 1 of 2 sessions" in page and "overage status rejected" in page
    assert "highest utilisation seen: five_hour 23%, seven_day 4%" in page
    assert "the run pauses above 80%" in page
    run.billing = Budget(usage_ceiling=1.0).evidence()
    assert "no own ceiling" in _page(run, tmp_path)
    run.billing = {}
    assert "no billing evidence" in _page(run, tmp_path)
