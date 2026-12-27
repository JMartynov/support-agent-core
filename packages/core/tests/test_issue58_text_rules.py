"""Issue #58: a slow tenant pattern cannot block a ticket; the ticket goes to a person."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
import yaml
from core_testkit import Harness, When, entry, rule_based, settings, ticket
from saf_adapter_sdk import AdapterConfigError
from saf_core.config import PolicyFile, SafConfig, load_core_settings
from saf_core.guardrails import text_rules
from saf_core.guardrails.rule_check import rule_problem
from saf_core.guardrails.sla_math import SlaRules, extract_facts, missing_fields
from saf_core.guardrails.text_rules import TEXT_RULE_LIMIT, scan
from saf_core.policy.engine import PolicyInput, PolicyRules, decide
from saf_core.policy.topics import detect_stop_topics, guess_topic, topic_scores

#: Exponential, and accepted at load: overlapping alternatives cannot be told from harmless ones.
SLOW = r"(?:a|aa)+!"
HOSTILE = "a" * 60 + " MARKER_TEXT"


@pytest.fixture(autouse=True)
def _fresh_scanner(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A scanner per test, with a short limit (the helper is started before it counts)."""
    scanner = text_rules._Scanner()
    monkeypatch.setattr(text_rules, "_SCANNER", scanner)
    monkeypatch.setattr(text_rules, "TIME_LIMIT_SEC", 1.0)
    yield
    scanner.close()


def _helper() -> subprocess.Popen[str]:
    process = text_rules._SCANNER._helper.process
    assert process is not None
    return process


# ------------------------------------------------------------------ the scanner


def test_results_equal_a_plain_search() -> None:
    text = "Line one\nERROR 12 caf\u00e9 \U0001f600 end \ud800"
    result = scan(text, [r"error \d+", r"\u00e9 .", r"missing", r"end .", r"^line"])
    assert result.matches == ("ERROR 12", "\u00e9 \U0001f600", None, "end \ud800", "Line")
    assert result.complete


def test_a_slow_pattern_is_stopped_and_the_next_text_is_served() -> None:
    scan("warm up", ["x"])
    helper = _helper()
    begin = time.monotonic()
    result = scan(HOSTILE, ["marker", SLOW, "text"])
    assert time.monotonic() - begin < 10  # without a limit: longer than the age of the universe
    assert result.matches == ("MARKER", None, None) and not result.complete
    assert helper.poll() is not None, "the stuck process must be gone"
    assert scan("another marker", ["marker", SLOW]) == text_rules.Scan(("marker", None), True)


def test_a_slow_text_costs_its_time_only_once() -> None:
    assert not scan(HOSTILE, [SLOW]).complete
    begin = time.monotonic()
    assert not scan(HOSTILE, [SLOW]).complete
    assert time.monotonic() - begin < 0.5


def test_a_long_text_is_not_searched() -> None:
    text = "a" * (text_rules.MAX_CHARS + 1)
    assert scan(text, ["a"]) == text_rules.Scan((None,), False)
    assert scan(text, ["a"], trusted={"a"}) == text_rules.Scan(("a",), True)


@pytest.mark.parametrize("python", ["/no/such/python", None])
def test_without_a_helper_the_scan_is_incomplete(
    monkeypatch: pytest.MonkeyPatch, python: str | None
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(sys, "_base_executable", python, raising=False)
        patch.setattr(sys, "executable", python)
        assert scan("some text", ["some"]) == text_rules.Scan((None,), False)
    # not remembered for the text, which was not the cause; the next start is tried after a while
    assert text_rules._SCANNER._helper.no_start_before > time.monotonic()
    assert scan("some text", ["some"]) == text_rules.Scan((None,), False)
    text_rules._SCANNER._helper.no_start_before = 0.0
    assert scan("some text", ["some"]).complete


@pytest.mark.parametrize(
    "lines",
    [
        [],
        ["Some Host 1.0"],
        ["Some Host 1.0", "null"],
        ["ready", "null"],
        ["\u00ff"],
        ['"ready"', "no json"],
        ['"ready"', "[1]"],
        ['"ready"', "{}"],
    ],
    ids=["silent", "banner", "banner, answer", "word", "no text", "no json", "[1]", "{}"],
)
def test_a_helper_that_is_not_ours_fails_closed(
    monkeypatch: pytest.MonkeyPatch, lines: list[str]
) -> None:
    output = "".join(line + "\n" for line in lines).encode("latin-1")
    worker = f"import sys; sys.stdout.buffer.write({output!r}); sys.stdout.flush(); input()"
    monkeypatch.setattr(text_rules, "_WORKER", worker)
    monkeypatch.setattr(text_rules, "START_LIMIT_SEC", 3.0)
    begin = time.monotonic()
    assert scan("some text", ["some"]) == text_rules.Scan((None,), False)
    assert time.monotonic() - begin < 15


def test_a_failed_start_is_waited_for_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(text_rules, "_WORKER", "import time; time.sleep(60)")
    monkeypatch.setattr(text_rules, "START_LIMIT_SEC", 1.0)
    assert not scan("text 0", ["text"]).complete
    begin = time.monotonic()
    assert not any(scan(f"text {n}", ["text"]).complete for n in range(1, 20))
    assert time.monotonic() - begin < 1.0


def test_a_helper_that_does_not_read_cannot_block_the_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = "print('\\x22ready\\x22', flush=True); import time; time.sleep(60)"
    monkeypatch.setattr(text_rules, "_WORKER", worker)
    begin = time.monotonic()
    assert not scan("a" * text_rules.MAX_CHARS, ["b"]).complete  # more than a pipe holds
    assert time.monotonic() - begin < 15


def test_scans_from_several_threads_do_not_mix_their_answers() -> None:
    def ask(n: int) -> bool:
        text = f"start{n} " + "x" * (n % 7) + f" end{n}"
        result = scan(text, [rf"start{n}", rf"end{n}", "absent"])
        return result == text_rules.Scan((f"start{n}", f"end{n}", None), True)

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(ask, range(200)))


def test_a_helper_that_died_is_replaced() -> None:
    scan("one", ["one"])
    _helper().kill()
    _helper().wait()
    assert scan("two", ["two"]) == text_rules.Scan(("two",), True)


def test_an_interrupted_scan_leaves_no_answers_behind(monkeypatch: pytest.MonkeyPatch) -> None:
    scan("warm up", ["x"])
    helper = text_rules._SCANNER._helper
    with monkeypatch.context() as patch:
        patch.setattr(helper, "_answer", lambda _deadline: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            scan("first", ["first"])
    assert scan("second", ["second", "first"]).matches == ("second", None)


def test_the_helper_ends_by_itself_when_its_parent_cannot_stop_it() -> None:
    """A killed parent never sends the kill: the helper's own watchdog ends a stuck search."""
    job = json.dumps({"text": HOSTILE, "patterns": [SLOW], "limit": 1})
    command = [sys.executable, "-I", "-S", "-c", text_rules._WORKER]
    done = subprocess.run(  # noqa: S603 - the scanner's own fixed command
        command, input=job + "\n", capture_output=True, encoding="ascii", timeout=60, check=False
    )
    assert done.returncode != 0 and done.stdout.split() == ['"ready"']
    assert "MARKER_TEXT" not in done.stderr


def test_the_helper_gets_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_API_TOKEN", "FAKE_value")
    seen: dict[str, Any] = {}
    real = subprocess.Popen

    def popen(command: list[str], **options: Any) -> subprocess.Popen[str]:
        seen.update(options, command=command)
        return real(command, **options)  # noqa: S603 - the scanner's own fixed command

    monkeypatch.setattr(subprocess, "Popen", popen)
    assert scan("private words", ["words"]).complete
    assert set(seen["env"]) <= set(text_rules._ENV)
    assert "private" not in " ".join(seen["command"])


def test_no_text_is_kept_or_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        assert not scan(HOSTILE, [SLOW]).complete
    assert "text rules incomplete" in caplog.text
    assert "MARKER_TEXT" not in caplog.text and SLOW not in caplog.text
    assert "MARKER_TEXT" not in repr(text_rules._SCANNER._known)


def test_remembered_texts_are_bounded() -> None:
    for n in range(text_rules._CACHED_TEXTS + 5):
        scan(f"text {n}", ["text"])
    assert len(text_rules._SCANNER._known) == text_rules._CACHED_TEXTS


# ------------------------------------------------------------------ fail closed


def test_stop_topics_report_an_unchecked_text() -> None:
    keywords = {"billing_refund": ["marker"], "general": [SLOW]}
    assert detect_stop_topics("a marker", keywords, ["billing_refund"]) == ("billing_refund",)
    found = detect_stop_topics(HOSTILE, keywords, ["billing_refund"])
    assert found == ("billing_refund", TEXT_RULE_LIMIT), "a known hit stays, the rest is unknown"
    assert guess_topic(HOSTILE, keywords) == "billing_refund"
    assert topic_scores(HOSTILE, keywords) == {"billing_refund": 1}


def test_policy_sends_an_unchecked_text_to_a_person() -> None:
    rules = PolicyRules(topic_risk={"general": "LOW"}, stop_topics=frozenset())
    decision = decide(PolicyInput("general", (TEXT_RULE_LIMIT,)), rules)
    assert (decision.action, decision.risk_level) == ("HITL_PAUSE", "HIGH")
    assert decision.reasons == [TEXT_RULE_LIMIT]


def test_an_unchecked_field_counts_as_missing() -> None:
    rules = SlaRules(field_patterns={"slow": SLOW}, mandatory_fields={"general": ["slow", "none"]})
    assert missing_fields(HOSTILE, "general", rules) == ["slow", "none"]
    assert missing_fields("aa!", "general", rules) == ["none"]
    assert extract_facts(HOSTILE, rules) == []


@pytest.mark.parametrize(
    "policy",
    [
        {"topic_keywords": {"general": ["marker_text", SLOW]}},
        {"field_patterns": {"slow": SLOW}},
        {"wait_markers": [SLOW]},
    ],
    ids=["topic", "field", "wait marker"],
)
def test_run_with_a_slow_pattern_ends_with_a_person(tmp_path: Path, policy: dict[str, Any]) -> None:
    tickets = [ticket("t1", "Question", HOSTILE), ticket("t2", "Question", "marker_text ok")]
    harness = Harness(tmp_path, tickets, rule_based(), core=settings(policy=policy))
    begin = time.monotonic()
    outcome = harness.run("t1")
    assert time.monotonic() - begin < 30
    assert outcome.outcome == "SUCCEEDED" and outcome.decision is not None
    assert outcome.decision.action == "HITL_PAUSE"
    assert TEXT_RULE_LIMIT in outcome.decision.reasons
    (note,) = harness.notes("t1")
    assert TEXT_RULE_LIMIT in note and "MARKER_TEXT" not in note
    (row,) = harness.rows("SELECT decision_json FROM audit_trail_decisions")
    assert TEXT_RULE_LIMIT in row["decision_json"] and "MARKER_TEXT" not in row["decision_json"]
    calm = harness.run("t2").decision
    assert calm is not None and calm.action == "AUTO_INTERNAL_NOTE", "other tickets are unaffected"


@pytest.mark.parametrize("policy", [{"field_patterns": {"slow": SLOW}}, {"wait_markers": [SLOW]}])
def test_run_with_a_slow_pattern_on_a_staff_message_ends_with_a_person(
    tmp_path: Path, policy: dict[str, Any]
) -> None:
    """Facts come from the whole thread, so the staff part must have been checked too."""
    staff = [entry("t1_e1", "staff", HOSTILE, When(-1, "staff_1"))]
    tickets = [ticket("t1", "Question", "How does it work?", entries=staff)]
    decision = Harness(tmp_path, tickets, rule_based(), settings(policy=policy)).run("t1").decision
    assert decision is not None and TEXT_RULE_LIMIT in decision.reasons


def test_run_with_the_former_default_attack_is_fast(tmp_path: Path) -> None:
    """The reported case: about 6,400 characters took 78 seconds in one default pattern."""
    body = "version-" * 400 + "1" * 3200
    harness = Harness(tmp_path, [ticket("t1", "Question", body)], rule_based())
    begin = time.monotonic()
    assert harness.run("t1").outcome == "SUCCEEDED"
    assert time.monotonic() - begin < 15


# ------------------------------------------------------------------ load-time check


@pytest.mark.parametrize(
    "pattern",
    [
        *("(a+)+", "(a*)*$", r"(\w+\s*)*x", r"(?:(?:a|b+))+c", "(?:x|(a+)?)*y", "(?=(a+)+b)"),
        *("(a+?)+?b", "(?:(a+)+)?b", "x(?:y(?>(a+)+))?", "((?:a+){1,3})+b"),
    ],
)
def test_nested_unbounded_repeats_are_refused(pattern: str) -> None:
    problem = rule_problem(pattern)
    assert problem is not None and "nested unbounded repeat" in problem


@pytest.mark.parametrize(
    "pattern",
    [
        *(r"(?:\w+\s+)*x", r"(\b\w+\b)+", "(?:[A-Z]+ )*K", "(?:a++)+b", "(a+){0,3}", "(a{1,5})+"),
        *("(?:-[A-Z]+)*", "((a+)b)+", "", r"(x)?(?(1)a+|b)", r"\d+(?:\.\d+)*"),
    ],
)
def test_harmless_patterns_are_accepted(pattern: str) -> None:
    assert rule_problem(pattern) is None


@pytest.mark.parametrize(
    ("policy", "setting"),
    [
        ({"topic_keywords": {"general": ["fine", "(a+)+"]}}, "topic_keywords.general[1]"),
        ({"field_patterns": {"os": "(unclosed"}}, "field_patterns.os"),
        ({"wait_markers": [r"(\w+\s*)*x"]}, "wait_markers[0]"),
    ],
)
def test_refused_patterns_stop_the_start_and_name_the_setting(
    tmp_path: Path, policy: dict[str, Any], setting: str
) -> None:
    (tmp_path / "policy.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    config = SafConfig(core={"policy_files": ["policy.yaml"]}, base_dir=tmp_path)
    with pytest.raises(AdapterConfigError) as error:
        load_core_settings(config)
    assert setting in str(error.value)


def test_the_core_defaults_pass_the_check() -> None:
    assert PolicyFile().field_patterns == {}
    assert all(rule_problem(p) is None for p in SlaRules().field_patterns.values())
