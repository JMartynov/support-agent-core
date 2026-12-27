"""Owner decision of 2026-12-27, "test portal only" (ADR-013): in an unattended test the scripted
approver may confirm ``skips_data_validation`` on a test account, if an article supports it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ALICE, ARTICLES, TENANT, ReplyBench, article, run
from pydantic import ValidationError
from saf_adapter_sdk import AdapterConfigError, ConnectionFacts
from saf_core.config import SafConfig
from saf_core.replies import RepliesConfig, ReplyState
from saf_core.replies.approvers import ScriptedApprover
from saf_core.replies.config import ScriptedApproverSection, load_replies_config
from saf_core.replies.data_validation import LABEL
from saf_core.replies.supported_skips import only_supported_skips
from saf_testkit.guided import store
from test_issue73_doubts import PROMISE, refused, review

SETTING = "confirm_data_validation_on_test_account"
ON = {"enabled": True, SETTING: True}
ONLY_A_PERSON = ("doubtful_wording_needs_a_person",)
CSV = "The CSV import can bypass document validation."
#: The same finding without an article: the rules show it to a person as well.
BARE = "Please bypass document validation."
SOURCE = article("kb_csv", CSV)


def bench_with(tmp_path: Path, **scripted: Any) -> tuple[ReplyBench, ScriptedApprover]:
    section = ScriptedApproverSection(**{**ON, **scripted})
    bench = ReplyBench(tmp_path / "a", config={"scripted_approver": section})
    bench.gate.knowledge.sync(
        TENANT, [*ARTICLES, SOURCE, article("kb_hidden", CSV, visibility="internal")]
    )
    bench.adapter.connection = ConnectionFacts(emulator=False, address="203.0.113.7")
    return bench, ScriptedApprover(bench.replies)


def approve(bench: ReplyBench, scripted: ScriptedApprover, text: str, *cited: str) -> str:
    shown = review(bench, bench.prepare(text, cited_kb_ids=list(cited)))
    return bench.sender.approve(shown, scripted, shown.questions).approval_id


def test_the_script_confirms_what_a_public_article_supports(tmp_path: Path) -> None:
    bench, scripted = bench_with(tmp_path)
    text = f"Only the CSV import can bypass document validation.\n\n{CSV}"
    assert bench.send(approve(bench, scripted, text, "kb_csv"), scripted).state == ReplyState.SENT
    [row] = [r for r in bench.audit_json() if "reply_sending" in r]
    assert "confirmed_by_test_script:" in row and "doubtful:skips_data_validation" in row
    assert '"confirmed:' not in row and "scripted_test" in row


@pytest.mark.parametrize(
    ("text", "cited"),
    [
        (BARE, ()),
        (BARE, ("kb_csv",)),
        (f"{CSV} Then restart.\n\n{BARE}", ("kb_csv",)),
        (PROMISE, ("kb_csv",)),
        (f"{CSV}\n\n{PROMISE}", ("kb_csv",)),
        # The opposite of the article
        ("The CSV import cannot bypass document validation.", ("kb_csv",)),
        ("The CSV import does not bypass document validation.", ("kb_csv",)),
        (f"{CSV} This is not true.", ("kb_csv",)),
        (f"{CSV} However, that is not the case in the version that you use now.", ("kb_csv",)),
        (f"{CSV} This is false.", ("kb_csv",)),
        (f"The following was removed. {CSV}", ("kb_csv",)),
        # Which import? The article speaks of one kind only
        ("You use the JSON import. The import can bypass document validation.", ("kb_csv",)),
        ("JSON import is what you use. Your import can bypass document validation.", ("kb_csv",)),
        (
            "A JSON file is what you have. The file import can bypass document validation.",
            ("kb_csv",),
        ),
        # An order is more than the possibility that the article names
        ("Please bypass document validation when you import.", ("kb_csv",)),
        ("Use the CSV import. Bypass document validation.", ("kb_csv",)),
    ],
)
def test_every_other_doubt_needs_a_person(
    tmp_path: Path, text: str, cited: tuple[str, ...]
) -> None:
    bench, scripted = bench_with(tmp_path)
    assert refused(approve, bench, scripted, text, *cited) == ONLY_A_PERSON
    assert bench.sent == []


@pytest.mark.parametrize(
    "two_kinds",
    [
        "Unlike the JSON import, the CSV import can bypass document validation.",
        "The CSV import can bypass document validation, while the JSON import always applies it.",
        "The JSON import follows the rules and the CSV import can bypass document validation.",
    ],
)
@pytest.mark.parametrize("kind", ["JSON", "CSV"])
def test_an_article_sentence_about_two_kinds_is_left_to_a_person(two_kinds: str, kind: str) -> None:
    text = f"The {kind} import can bypass document validation."
    skip = (LABEL, text.index("bypass"), len(text) - 1)
    assert not only_supported_skips(text, [skip], two_kinds)
    assert only_supported_skips(text, [skip], text)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Turn off certificate validation.", "weakens_security"),
        ("The password is Winter2026.", "contains_credential"),
        ("Please run: sudo rm -rf /opt/acme", "command"),
        ("\n".join(f"We guarantee that part {n} works." for n in range(4)), "too_many_doubts"),
    ],
)
def test_what_is_certain_stays_refused(tmp_path: Path, text: str, reason: str) -> None:
    bench, _ = bench_with(tmp_path)
    result = bench.propose(f"{CSV}\n\n{text}", cited_kb_ids=["kb_csv"])
    assert result.draft is None and reason in result.problems


def test_an_internal_article_is_no_support(tmp_path: Path) -> None:
    bench, _ = bench_with(tmp_path)
    result = bench.propose(CSV, cited_kb_ids=["kb_hidden"])
    assert result.draft is None


def test_off_by_default(tmp_path: Path) -> None:
    assert getattr(ScriptedApproverSection(enabled=True), SETTING) is False
    bench, scripted = bench_with(tmp_path, **{SETTING: False})
    assert refused(approve, bench, scripted, CSV, "kb_csv") == ONLY_A_PERSON


BSON = (
    "JSON import always follows the validator (schema rules) of the target collection. Only BSON "
    "import can bypass document validation. Convert the data to BSON first."
)


@pytest.mark.parametrize(
    "text",
    [
        "3. Convert the data to BSON and import it in that format. Only a BSON import can bypass "
        "the document validation. Please note that documents that do not meet the rules can then "
        "end up in the collection.",
        "3. Convert the data to BSON first and use the BSON import. Only the BSON import can "
        "bypass document validation.",
    ],
)
def test_the_wording_of_the_portal_run_is_confirmed(tmp_path: Path, text: str) -> None:
    bench, scripted = bench_with(tmp_path)
    bench.gate.knowledge.sync(TENANT, [*ARTICLES, article("kb_bson", BSON)])
    approval = approve(bench, scripted, text, "kb_bson")
    assert bench.send(approval, scripted).state == ReplyState.SENT


def test_the_opposite_of_the_article_is_also_refused_when_sending(tmp_path: Path) -> None:
    """Approved on the emulator, where any wording is allowed; then it is no emulator any more."""
    bench, scripted = bench_with(tmp_path, confirm_doubtful_on_emulator=True)
    helpdesk = bench.adapter.connection
    bench.adapter.connection = ConnectionFacts(emulator=True, address="127.0.0.1")
    text = "The CSV import cannot bypass document validation."
    approval = approve(bench, scripted, text, "kb_csv")
    bench.adapter.connection = helpdesk
    assert refused(bench.send, approval, scripted) == ONLY_A_PERSON
    assert bench.sent == []


def test_the_demo_reads_the_confirmation_from_the_real_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench, scripted = bench_with(tmp_path)
    draft = bench.send(approve(bench, scripted, CSV, "kb_csv"), scripted)
    monkeypatch.setattr(store, "STORE", bench.replies.database.name)
    state = bench.replies.database.parent
    assert store.confirmed_by_script(state, draft.reply_id) == ["skips_data_validation"]
    assert store.confirmed_by_script(state, "another") == []


def test_only_a_test_account_with_a_reason(tmp_path: Path) -> None:
    bench, scripted = bench_with(tmp_path)
    context = run(bench.adapter.get_reply_context("t1"))
    assert scripted.may_confirm(context, True) and not scripted.may_confirm(context)
    for change in ({"is_test_target": False}, {"test_target_basis": None}):
        assert not scripted.may_confirm(context.model_copy(update=change), True)
    copied = bench.replies.model_copy(update={"test_targets_only": False})
    assert not ScriptedApprover(copied).may_confirm(context, True)


def test_the_article_is_read_again_when_sending(tmp_path: Path) -> None:
    bench, scripted = bench_with(tmp_path)
    approval = approve(bench, scripted, CSV, "kb_csv")
    bench.gate.knowledge.sync(TENANT, [*ARTICLES, article("kb_csv", "The CSV import is fast.")])
    assert refused(bench.send, approval, scripted)
    assert bench.sent == []


def test_a_person_cannot_approve_while_it_is_on(tmp_path: Path) -> None:
    """So it is of no use in an installation, or a demo, where persons approve."""
    bench, _ = bench_with(tmp_path)
    shown = review(bench, bench.prepare(CSV, cited_kb_ids=["kb_csv"]))
    assert refused(bench.sender.approve, shown, ALICE, shown.questions) == ("unattended_test_only",)


def test_the_configuration_refuses_it_without_the_script_or_for_customers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    section = {"enabled": True, "scripted_approver": {SETTING: True}}
    config = SafConfig.model_validate({"customer_replies": section})
    with pytest.raises(AdapterConfigError, match=SETTING):
        load_replies_config(config)
    for value in ("true", 1):
        with pytest.raises(ValidationError):
            ScriptedApproverSection.model_validate({"enabled": True, SETTING: value})
    # Also after a later decision for real customers.
    monkeypatch.setattr("saf_core.replies.config.LIVE_CUSTOMERS_APPROVED", True)
    with pytest.raises(ValidationError, match="needs test_targets_only"):
        RepliesConfig.model_validate({"test_targets_only": False, "scripted_approver": ON})
    assert json.loads(RepliesConfig().model_dump_json())["scripted_approver"][SETTING] is False
