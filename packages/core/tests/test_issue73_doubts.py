"""Issue #73, ADR-013 section 7: doubtful wording is shown to a person, who confirms each passage.
Everything that is certain stays refused; nobody but a person at a terminal can confirm."""

from __future__ import annotations

import dataclasses
import json
import re
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any
from unicodedata import east_asian_width

import pytest
from h07_testkit import ALICE, BOB, SCRIPTED, TENANT, TEXT, ReplyBench, run
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core.replies import Draft, ReplyRefused, ReplyState, doubts, login_state, terminal
from saf_core.replies import cli as reply_cli
from saf_core.replies.approvers import ScriptedApprover
from saf_core.replies.content_rules import RULES, broken_rules
from saf_core.replies.doubts import DOUBTFUL, MAX_DOUBTS, Finding, located
from saf_core.replies.screen import MIN_COLUMNS, doubt_lines, framed, review_lines
from saf_core.replies.sender import Confirmation, Review
from saf_core.replies.store import ReplyStore
from test_h07_cli import PASSPHRASE, Install, Terminal
from test_h07_growth import assert_linear

S = ReplyState
PROMISE = "The import works again.\nWe guarantee that it stays so."
TWO = "We guarantee that it works. The user name or password is wrong."
WRONG = "The user name or password is wrong. Please check them in the connection settings."


@pytest.fixture
def bench(tmp_path: Path) -> ReplyBench:
    return ReplyBench(tmp_path / "a")


def refused(call: Any, *args: Any) -> tuple[str, ...]:
    with pytest.raises(ReplyRefused) as info:
        call(*args)
    return info.value.reasons


def review(bench: ReplyBench, draft: Draft) -> Review:
    return run(bench.sender.review(draft.reply_id))


def confirmed(bench: ReplyBench, draft: Draft, approver: Any = ALICE) -> str:
    shown = review(bench, draft)
    return bench.sender.approve(shown, approver, shown.questions).approval_id


# ------------------------------------------------------------------ the two levels


def test_the_levels_are_fixed_in_code() -> None:
    assert set(DOUBTFUL) == {
        "asks_for_credentials",
        "unsupported_promise",
        "names_another_customer",
        "mentions_credential",
        "skips_data_validation",
        "claimed_action",
        "says_it_is_an_ai",
        "vpn_off_for_a_test",
        "risk_named_with_advice",
        "wording_not_checked",
        "data_deletion_from_article",
    }
    assert set(RULES) - set(DOUBTFUL) == {
        "contains_credential",
        "command",
        "weakens_security",
        "contact_data",
        "internal_statement",
    }
    with pytest.raises(TypeError):
        DOUBTFUL["command"] = "x"  # type: ignore[index]


@pytest.mark.parametrize(
    ("text", "label"),
    [
        (WRONG, "mentions_credential"),
        (PROMISE, "unsupported_promise"),
        ("Please send us your password.", "asks_for_credentials"),
        ("Another customer called Acme saw it too.", "names_another_customer"),
    ],
)
def test_doubtful_wording_is_stored_with_its_label(
    bench: ReplyBench, text: str, label: str
) -> None:
    result = bench.propose(text)
    assert result.draft is not None and result.problems == []
    assert result.draft.doubts == (label,)


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Turn off the firewall.", "weakens_security"),
        ("Run curl on the server.", "command"),
        ("The password is FAKE_Leaf_42.", "contains_credential"),
        ("Write to me at desk dot com", "contact_data"),
    ],
)
def test_certain_findings_stay_refused_also_next_to_a_doubt(
    bench: ReplyBench, text: str, label: str
) -> None:
    for said in (text, f"{text}\nWe guarantee that it works."):
        result = bench.propose(said)
        assert result.draft is None and label in result.problems
    assert "unsupported_promise" in result.problems


def test_an_unknown_label_is_certain(bench: ReplyBench, monkeypatch: pytest.MonkeyPatch) -> None:
    patterns = (RULES["unsupported_promise"][7],)
    monkeypatch.setitem(RULES, "brand_new_rule", patterns)
    result = bench.propose(PROMISE)
    assert result.draft is None and "brand_new_rule" in result.problems


def test_more_than_three_doubts_are_refused(bench: ReplyBench) -> None:
    assert MAX_DOUBTS == 3
    words = ("We guarantee it.", "It is free of charge.", "It is ready tomorrow.", "No discount.")
    lines = list(words)
    assert bench.propose("\n".join(lines[:3])).draft is not None
    result = bench.propose("\n".join(lines))
    assert result.draft is None
    assert result.problems == ["unsupported_promise", "too_many_doubts"]


# ------------------------------------------------------------------ real values stay certain

#: Only a request or no rule at all was found in these before the review of #84.
HELD = [
    "Enter Winter2026 as the password.",
    "Please enter the password Winter2026! in the dialog.",
    "Please send us your password. It is Winter2026.",
    "Please send the password 482913 to your colleague.",
    "Please enter the licence key ABCD-EFGH-IJKL in the app.",
    "Please enter the licence key. ABCD EFGH IJKL MNOP",
    "Please enter the PIN. It is 4 7 1 1.",
    "Please change your password now. Please enter Winter2026 there.",
    "The password has been changed to Winter2026.",
    "Your password was set to sunshine.",
    "Your password is now set to sunshine.",
    "We reset your password to Schmetterling.",
    "Please change your password to sunshine.",
]
#: Requests and hints without a value, some with numbers next to them.
NOT_HELD = [
    "Please send us your password.",
    "Please enter the password again in the connection settings and test the connection.",
    "Please send us the log of version 2025.1 without the password.",
    "Please enter the licence key you were given to activate the app.",
    "Please change your password to a new one.",
    "The password has been changed to your new one.",
]


@pytest.mark.parametrize("text", HELD)
def test_a_value_next_to_a_request_is_certain(bench: ReplyBench, text: str) -> None:
    result = bench.propose(text)
    assert result.draft is None and "contains_credential" in result.problems


@pytest.mark.parametrize("text", NOT_HELD)
def test_a_request_without_a_value_stays_doubtful(text: str) -> None:
    assert "contains_credential" not in broken_rules(text, "")


NO_VALUE = [
    WRONG,
    "The password is incorrect or expired.",
    "The password is wrong! Please check it.",
    "The log says that the password is missing.",
    "The licence key is invalid, please copy it again.",
    "The credentials are correct.",
    "The password is stored in the key chain.",
    "Open the file with the password that you chose.",
    "Connect with the credentials from your administrator.",
    "Sign in with the login method that your licence belongs to, and click Refresh.",
]
VALUE = [
    "The password is FAKE_Leaf_42.",
    "The password is winterleaf.",
    "The password is Wrong.",
    "The password is wrong1.",
    "The password is wrong!leaf",
    "The password is 'wrong'.",
    "The password: wrong.",
    "The password = correct",
    "The password is correct horse battery staple.",
    "The password is stored winter leaf.",
    "The password is wrong. Use FAKE_Leaf_42.",
    "The password is wrong, use winter2026.",
    "Use winter2026. The password is correct.",
    "The password is wrong, take 'winterleaf'.",
    "The password is wrong. The new one is WinterLeaf.",
    "The pin is wrong, take 482913.",
    "The password is changeme.",
    "The password is empty.",
    "The password is blank.",
    "The password is default.",
    "Open it with the password winterleaf.",
    "Open it with the password that winterleaf.",
    "Open it with the password from2026.",
    "Open it with the login method winterleaf.",
    "Your recovery phrase is apple river stone.",
    "Your seed phrase is missing.",
    "The credentials are correct: admin / winterleaf",
    "The credentials work: admin / winterleaf",
]


@pytest.mark.parametrize("text", NO_VALUE)
def test_a_state_is_no_value(text: str) -> None:
    found = broken_rules(text, "")
    assert "contains_credential" not in found and "mentions_credential" in found


@pytest.mark.parametrize("text", VALUE)
def test_a_possible_value_is_certain(text: str) -> None:
    assert "contains_credential" in broken_rules(text, "")


def test_one_value_among_harmless_mentions_is_certain(bench: ReplyBench) -> None:
    text = f"{WRONG}\nOpen the menu.\nLook at the list.\nThe password is winterleaf."
    assert "contains_credential" in bench.propose(text).problems


# ------------------------------------------------------------------ where the passage is


def passages(text: str) -> list[tuple[str, str]]:
    return [(f.label, text[f.start : f.end]) for f in located(text, "")]


def test_the_passage_is_found_in_the_exact_text() -> None:
    text = (
        "Gr\u00fc\u00dfe \u2026 it\u2019s ok\u2122.\n\nwe   guarantee\nit. The password is wrong."
    )
    assert passages(text) == [
        ("unsupported_promise", "guarantee"),
        ("mentions_credential", "password is wrong"),
    ]


def test_a_passage_over_a_line_break() -> None:
    assert passages("Send the log and your\npassword.")[0][1] == "Send the log and your\npassword"


def test_overlapping_passages_of_one_rule_are_one_question() -> None:
    text = "We will release a fix shortly in the next release. We guarantee it."
    assert passages(text) == [
        ("unsupported_promise", "We will release a fix"),
        ("unsupported_promise", "next release"),
        ("unsupported_promise", "guarantee"),
    ]
    assert passages("We return the money.") == [("unsupported_promise", "return the money")]


def test_a_passage_next_to_a_removed_warning() -> None:
    text = "The password is wrong. Please do not send us any passwords."
    assert ("mentions_credential", "password is wrong") in passages(text)


def test_what_cannot_be_placed_marks_the_whole_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doubts, "fold", lambda text: text.lower() + " ")
    assert [p for _, p in passages("We guarantee it.")] == ["We guarantee it."]


def test_the_request_for_a_new_value_is_marked() -> None:
    text = "Hello.\nPlease change your password now. Kindly supply the replacement."
    (found,) = passages(text)
    assert found[0] == "asks_for_credentials" and "supply the replacement" in found[1]


GROWTH_SEEDS = (
    "password is wrong. ",
    "with the password that ",
    "we guarantee ",
    "a1 ",
    "aA",
    "'a",
)


@pytest.mark.parametrize(
    "call",
    [
        *(p.search for p in vars(login_state).values() if isinstance(p, re.Pattern)),
        lambda text: located(text, ""),
    ],
)
def test_the_time_grows_with_the_text(call: Any) -> None:
    assert_linear(call, GROWTH_SEEDS)


# ------------------------------------------------------------------ approving


def test_a_confirmed_reply_is_sent_once(bench: ReplyBench) -> None:
    draft = bench.prepare(TWO)
    approval = confirmed(bench, draft)
    assert bench.send(approval).state == S.SENT
    assert bench.sent == [TWO]
    assert refused(bench.send, approval) == ("approval_already_used",)


def test_a_confirmation_cannot_be_skipped(bench: ReplyBench) -> None:
    shown = review(bench, bench.prepare(TWO))
    one, two = shown.questions
    for given in ((), (one,), (two,), (one, one), (two, one), (one, two, two)):
        assert refused(bench.sender.approve, shown, ALICE, given) == ("doubt_not_confirmed",)
    assert bench.sent == []


def test_a_confirmation_belongs_to_one_display(bench: ReplyBench) -> None:
    draft = bench.prepare(PROMISE)
    first, second = review(bench, draft), review(bench, draft)
    assert first.questions != second.questions
    reasons = refused(bench.sender.approve, second, ALICE, first.questions)
    assert reasons == ("doubt_not_confirmed",)


def test_a_confirmation_cannot_move_to_another_text(bench: ReplyBench) -> None:
    one = review(bench, bench.prepare("We guarantee step one."))
    two = review(bench, bench.prepare("We guarantee step two."))
    assert [q.places for q in one.questions] == [q.places for q in two.questions]
    assert refused(bench.sender.approve, two, ALICE, one.questions) == ("doubt_not_confirmed",)


def test_a_removed_question_is_noticed_before_sending(bench: ReplyBench) -> None:
    draft = bench.prepare(PROMISE)
    shown = dataclasses.replace(review(bench, draft), doubts=())
    approval = bench.sender.approve(shown, ALICE)
    assert refused(bench.send, approval.approval_id) == ("doubt_not_confirmed",)
    assert bench.sent == [] and bench.records.draft(draft.reply_id).state == S.PREPARED
    assert refused(bench.send, approval.approval_id) == ("approval_already_used",)
    assert bench.send(confirmed(bench, draft)).state == S.SENT


@pytest.mark.parametrize("column", ["confirmed", "rules_version", "reply_id", "text_hash"])
def test_the_signature_covers_the_confirmations(bench: ReplyBench, column: str) -> None:
    other = bench.prepare("We guarantee step two.")
    approval = confirmed(bench, bench.prepare("We guarantee step one."))
    values = {
        "confirmed": json.dumps([["unsupported_promise", 0, 5]]),
        "rules_version": "other",
        "reply_id": other.reply_id,
        "text_hash": other.text_hash,
    }
    bench.sql(f"UPDATE reply_approvals SET {column} = ?", values[column])  # noqa: S608
    assert refused(bench.send, approval) == ("approval_not_valid",)
    assert bench.sent == []


def test_a_signed_approval_with_other_findings_is_refused(bench: ReplyBench) -> None:
    draft = bench.prepare(PROMISE)
    approval = bench.store.approval(TENANT, confirmed(bench, draft))
    assert approval is not None
    other: list[tuple[Finding, ...]] = [(), (Finding("unsupported_promise", 0, 3),)]
    for number, found in enumerate(other):
        forged = dataclasses.replace(approval, approval_id=f"approval_{number}", confirmed=found)
        forged = dataclasses.replace(forged, mac=ALICE.sign(forged.signed_bytes()))
        bench.store.add_approval(forged)
        assert refused(bench.send, forged.approval_id) == ("doubt_not_confirmed",)
    assert bench.sent == []


def test_another_version_of_the_rules_ends_the_approval(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    for text in (PROMISE, TEXT):
        approval = confirmed(bench, bench.prepare(text))
        with monkeypatch.context() as patch:
            patch.setattr("saf_core.replies.sender.RULES_VERSION", "newer")
            assert refused(bench.send, approval) == ("rules_changed",)
    assert bench.sent == []


def test_the_version_follows_the_rules() -> None:
    from saf_core.replies import content_rules

    imported = {
        value.__module__.rsplit(".", 1)[-1]
        for module in (content_rules, doubts)
        for value in vars(module).values()
        if getattr(value, "__module__", "").startswith("saf_core.replies.")
    }
    assert imported <= set(doubts.RULE_MODULES) and len(doubts.RULES_VERSION) == 16


def test_a_doubt_that_appears_after_the_approval(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    approval = bench.approve(bench.prepare("Everything is fine here."))
    monkeypatch.setitem(
        RULES, "unsupported_promise", (*RULES["unsupported_promise"], RULES["command"][0])
    )
    assert bench.send(approval).state == S.SENT  # the rule does not match
    approval = bench.approve(bench.prepare("Everything works well now."))
    monkeypatch.setitem(RULES, "unsupported_promise", (re.compile("works well"),))
    assert refused(bench.send, approval) == ("doubt_not_confirmed",)


def test_another_approver_cannot_use_it(bench: ReplyBench) -> None:
    approval = confirmed(bench, bench.prepare(PROMISE))
    assert refused(bench.send, approval, BOB) == ("approval_not_valid",)


def test_an_edit_starts_from_the_beginning(bench: ReplyBench) -> None:
    old = bench.prepare(PROMISE)
    before = review(bench, old)
    new = run(bench.desk.edit(old.reply_id, f"{PROMISE} Really.")).draft
    assert new is not None and new.reply_id != old.reply_id
    after = review(bench, new)
    assert [q.places for q in after.questions] == [q.places for q in before.questions]
    assert refused(bench.sender.approve, after, ALICE, before.questions) == ("doubt_not_confirmed",)
    assert refused(bench.sender.approve, before, ALICE, before.questions)[0] == "reply_not_prepared"


# ------------------------------------------------------------------ the scripted approver


def test_the_scripted_approver_never_confirms(tmp_path: Path) -> None:
    adapter = FakeReplyAdapter(
        tickets=[ReplyBench(tmp_path / "x").ticket], test_recipients=["contact_a"]
    )
    bench = ReplyBench(tmp_path / "a", adapter=adapter, config=SCRIPTED)
    scripted = ScriptedApprover(bench.replies)
    shown = review(bench, bench.prepare(PROMISE))
    for given in ((), shown.questions):
        reasons = refused(bench.sender.approve, shown, scripted, given)
        assert reasons == ("doubtful_wording_needs_a_person",)
    # an approval it signs itself, with the findings in it
    person = bench.store.approval(
        TENANT, bench.sender.approve(shown, ALICE, shown.questions).approval_id
    )
    assert person is not None
    own = dataclasses.replace(
        person, approval_id="approval_own", approver_id=scripted.approver_id, scripted=True
    )
    own = dataclasses.replace(own, mac=scripted.sign(own.signed_bytes()))
    bench.store.add_approval(own)
    assert refused(bench.send, own.approval_id, scripted) == ("doubtful_wording_needs_a_person",)
    assert bench.sent == []
    assert bench.send(bench.approve(bench.prepare(TEXT), scripted), scripted).state == S.SENT


# ------------------------------------------------------------------ counts, screen, audit


def test_the_screen_counts_what_came_before(bench: ReplyBench) -> None:
    for text in ("Turn off the firewall.", "The password is winterleaf."):
        assert bench.propose(text).draft is None
    bench.prepare(PROMISE)
    bench.prepare(PROMISE)  # the same text again is the same draft
    bench.prepare(f"{TEXT} Thank you.")
    shown = "\n".join(review_lines(review(bench, bench.prepare(TEXT))))
    assert "Other drafts for this ticket: 2 refused, 1 marked" in shown
    assert "No mark does not mean that a text is good" in shown
    marked = "\n".join(review_lines(review(bench, bench.prepare(PROMISE))))
    assert "2 refused, 0 marked" in marked  # the draft on the screen does not count itself


def counts(bench: ReplyBench, draft: Draft, **changes: Any) -> tuple[Any, Any]:
    other = dataclasses.replace(draft, reply_id="", **changes)
    return bench.store.other_drafts(other, bench.now - timedelta(days=1))


def test_counts_belong_to_one_ticket_and_end(bench: ReplyBench) -> None:
    draft = bench.prepare(PROMISE)
    bench.propose("Turn off the firewall.")
    assert counts(bench, draft) == ((1, 1), (1, 1))
    assert counts(bench, draft, ticket_id="t2") == ((0, 0), (1, 1))
    assert counts(bench, draft, tenant_id="other") == ((0, 0), (0, 0))
    bench.wait(86400 + 1)
    bench.records.purge()
    assert counts(bench, draft) == ((1, 1), (0, 0))
    bench.wait(31 * 86400)
    bench.records.purge()
    assert counts(bench, draft) == ((0, 0), (0, 0))


def test_the_screen_counts_all_tickets_of_the_last_day(bench: ReplyBench) -> None:
    for days in (0.5, 2):
        moment = bench.now - timedelta(days=days)
        bench.store.record_refusal(TENANT, "t2", None, moment)
    shown = "\n".join(review_lines(review(bench, bench.prepare(TEXT))))
    assert "Other drafts for this ticket: 0 refused, 0 marked" in shown
    assert "All tickets, last 24 hours: 1 refused, 0 marked" in shown


def test_erasure_removes_the_counts(bench: ReplyBench) -> None:
    draft = bench.prepare(TEXT)
    bench.propose("Turn off the firewall.")
    assert bench.store.delete_subject(TENANT, "contact_a", confirm=True) == 2
    assert counts(bench, draft) == ((0, 0), (0, 0))


def test_the_mark_stands_under_the_passage(bench: ReplyBench) -> None:
    text = "word " * 12 + "we guarantee it."
    lines = review_lines(review(bench, bench.prepare(text)))
    assert [line for line in lines if line.startswith("REPLY ")] == framed(text, "REPLY")
    marks = [i for i, line in enumerate(lines) if line.startswith("MARK ")]
    found = ""
    for i in marks:
        above = lines[i - 1]
        assert above.startswith("REPLY ") and lines[i][:13] == "MARK     1 | "
        found += "".join(c for c, m in zip(above[13:], lines[i][13:], strict=False) if m == "^")
    assert found == "guarantee"


def test_the_same_words_are_one_question_with_every_place(bench: ReplyBench) -> None:
    text = "\n".join(f"Step {n}: use e-mail and password." for n in ("one", "two", "three"))
    text += "\nWe guarantee it."
    draft = bench.prepare(text)
    shown = review(bench, draft)
    assert [len(q.places) for q in shown.questions] == [3, 1] and len(shown.doubts) == 4
    lines = doubt_lines(shown, 1)
    assert "Places in the reply: 3. The rows around each one:" in lines
    assert len([line for line in lines if line.startswith("MARK ")]) == 3
    approval = bench.store.approval(
        TENANT, bench.sender.approve(shown, ALICE, shown.questions).approval_id
    )
    assert approval is not None and approval.confirmed == shown.doubts
    assert bench.send(approval.approval_id).state == S.SENT


def test_other_words_or_another_label_are_another_question() -> None:
    text = "We guarantee it. We guaranteed it. The password is wrong. The password is missing."
    asked = doubts.questions(text, located(text, ""))
    assert [len(places) for places in asked] == [1, 1, 1, 1]
    same = [Finding("unsupported_promise", 0, 5), Finding("names_another_customer", 0, 5)]
    assert doubts.questions(text, same) == ((same[0],), (same[1],))


def test_the_question_shows_the_rows_around(bench: ReplyBench) -> None:
    text = "Take sunshine.\n\nThe password is wrong.\n\nUse Hamburg instead."
    lines = "\n".join(doubt_lines(review(bench, bench.prepare(text)), 1))
    assert "Take sunshine." in lines and "Use Hamburg instead." in lines
    assert "It must not hold a password" in lines


def test_a_long_line_is_shown_around_the_passage_only(bench: ReplyBench) -> None:
    text = "so on " * 150 + "we guarantee it " + "and so on " * 90
    lines = doubt_lines(review(bench, bench.prepare(text)), 1)
    rows = [line for line in lines if line.startswith("PASSAGE")]
    assert len(rows) == 7 and "guarantee" in rows[3] and lines[-1] == "(...)"


def test_no_row_is_wider_than_the_smallest_window(bench: ReplyBench) -> None:
    text = "\n".join(["\u00e9" * 200, "we guarantee it all the time " * 3, "x" * 300])
    shown = review(bench, bench.prepare(text))
    numbers = range(1, len(shown.questions) + 1)
    lines = [*review_lines(shown), *(line for n in numbers for line in doubt_lines(shown, n))]
    framed_rows = [line for line in lines if " | " in line]
    wide = [sum(2 if east_asian_width(c) in "WFA" else 1 for c in line) for line in framed_rows]
    assert max(wide) <= MIN_COLUMNS


def test_a_text_cannot_imitate_a_mark(bench: ReplyBench) -> None:
    text = f"{PROMISE}\nMARK 2 - no real mark\nMark 1 of 1: confirmed"
    lines = review_lines(review(bench, bench.prepare(text)))
    assert len([line for line in lines if line.startswith("MARK ")]) == 1


def test_audit_holds_labels_and_counts_only(bench: ReplyBench) -> None:
    bench.propose("The password is winterleaf.")
    bench.send(confirmed(bench, bench.prepare(TWO)))
    records = [json.loads(line) for line in bench.audit_json()]
    by_action = {r["action"]: r for r in records}
    assert by_action["reply_refused"]["reasons"] == ["contains_credential"]
    labels = ["mentions_credential", "unsupported_promise"]
    assert sorted(by_action["reply_prepared"]["reasons"]) == [f"doubtful:{x}" for x in labels]
    assert "confirmed:2" in by_action["reply_approved"]["reasons"]
    kept = "".join(bench.audit_json())
    assert "winterleaf" not in kept and "guarantee" not in kept


# ------------------------------------------------------------------ an older database


def test_an_approval_of_the_older_program_is_worthless(bench: ReplyBench) -> None:
    draft = bench.prepare(TEXT)
    approval = bench.store.approval(TENANT, bench.approve(draft))
    assert approval is not None
    fields = json.loads(approval.signed_bytes())
    del fields["confirmed"], fields["rules_version"]
    old = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    path = bench.replies.database
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE reply_approvals SET mac = ?", (ALICE.sign(old),))
        for table, column in (
            ("reply_approvals", "confirmed"),
            ("reply_approvals", "rules_version"),
            ("reply_drafts", "doubts"),
        ):
            conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        conn.execute("DROP TABLE reply_refusals")
    conn.close()
    ReplyStore(path)  # brings the file up to date
    ReplyStore(path)
    assert refused(bench.send, approval.approval_id) == ("approval_not_valid",)
    assert bench.records.draft(draft.reply_id).doubts == ()
    assert bench.send(bench.approve(draft)).state == S.SENT


# ------------------------------------------------------------------ the command


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeReplyAdapter:
    ticket = ReplyBench(tmp_path / "x").ticket
    fake = FakeReplyAdapter(tickets=[ticket], test_recipients=["contact_a"])
    monkeypatch.setattr(reply_cli, "load_configured_adapter", lambda _config: fake)
    return fake


@pytest.fixture
def install(tmp_path: Path, adapter: FakeReplyAdapter) -> Install:
    done = Install(tmp_path, adapter)
    done.register()
    return done


class Person(Terminal):
    """Answers each question with ``answer(prompt)``."""

    def __init__(self, answer: Any, *passphrases: str, interactive: bool = True) -> None:
        super().__init__(*passphrases, interactive=interactive)
        self.prompts: list[str] = []

        def ask(prompt: str) -> str:
            self.prompts.append(prompt)
            return "" if prompt.startswith("-- page") else str(answer(prompt))

        self.console = dataclasses.replace(self.console, ask=ask)

    @property
    def questions(self) -> list[str]:
        return [p for p in self.prompts if not p.startswith("-- page")]


def code(prompt: str) -> str:
    return next(word for word in prompt.split() if word.isdigit())


def approve(install: Install, person: Terminal, reply_id: str) -> int:
    return install.reply(person, "approve", "--reply-id", reply_id, "--approver", "staff_alice")


def test_the_person_confirms_each_passage_before_the_passphrase(
    install: Install, adapter: FakeReplyAdapter
) -> None:
    person = Person(code, PASSPHRASE)
    assert approve(install, person, install.prepare(TWO)) == 0
    assert len(person.questions) == 2 and adapter.replies("t1") == [TWO]
    assert "Mark 1 of 2: This passage may promise something." in person.text
    assert f"PASSAGE    1 | {TWO}" in person.text
    assert "MARK       1 |    ^^^^^^^^^" in person.text
    assert "MARK       2 |" in person.text


@pytest.mark.parametrize("answer", ["", "y", "yes", "all", "confirm", "000", "1"])
def test_any_other_answer_stops(
    install: Install, adapter: FakeReplyAdapter, answer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    person = Person(lambda _p: answer, PASSPHRASE)
    reply_id = install.prepare(TWO)
    assert approve(install, person, reply_id) == 1
    assert "doubt_not_confirmed" in capsys.readouterr().err
    assert len(person.questions) == 1 and person.answers == [PASSPHRASE]  # never asked for it
    assert adapter.replies("t1") == []
    assert approve(install, Person(code, PASSPHRASE), reply_id) == 0


def test_the_first_answer_does_not_fit_the_second(install: Install) -> None:
    given: list[str] = []

    def first_again(prompt: str) -> str:
        given.append(code(prompt))
        return given[0]

    assert approve(install, Person(first_again, PASSPHRASE), install.prepare(TWO)) == 1
    assert len(set(given)) == 2


def test_an_ended_input_stops(install: Install, capsys: pytest.CaptureFixture[str]) -> None:
    def ended(_prompt: str) -> str:
        raise EOFError

    assert approve(install, Person(ended, PASSPHRASE), install.prepare(PROMISE)) == 1
    assert "doubt_not_confirmed" in capsys.readouterr().err


@pytest.mark.parametrize(
    "case",
    [
        ([79], "terminal_too_narrow"),
        ([None], "terminal_width_unknown"),
        ([0], "terminal_width_unknown"),
        ([80, 80, 60], "terminal_too_narrow"),
    ],
)
def test_a_narrow_or_unknown_window_cannot_approve(
    install: Install,
    adapter: FakeReplyAdapter,
    capsys: pytest.CaptureFixture[str],
    case: tuple[list[int | None], str],
) -> None:
    widths, reason = case
    person = Person(code, PASSPHRASE)
    left = list(widths)
    person.console = dataclasses.replace(
        person.console, columns=lambda: left.pop(0) if len(left) > 1 else left[0]
    )
    assert approve(install, person, install.prepare(PROMISE)) == 1
    assert reason in capsys.readouterr().err and person.answers == [PASSPHRASE]
    assert "at least 80 columns" in person.text and adapter.replies("t1") == []
    if len(widths) == 1:
        assert "REPLY" not in person.text


def test_a_window_that_shrinks_after_the_questions(
    install: Install, adapter: FakeReplyAdapter
) -> None:
    person = Person(code, PASSPHRASE)
    person.console = dataclasses.replace(
        person.console, columns=lambda: 60 if person.questions else 80
    )
    assert approve(install, person, install.prepare(PROMISE)) == 1
    assert len(person.questions) == 1 and person.answers == [PASSPHRASE]
    assert adapter.replies("t1") == []


def test_the_width_comes_from_the_window_only(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_window(_handle: int) -> Any:
        raise OSError

    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.setattr("os.get_terminal_size", no_window)
    assert terminal.columns() is None


def test_no_way_to_confirm_without_a_terminal(
    install: Install, adapter: FakeReplyAdapter, capsys: pytest.CaptureFixture[str]
) -> None:
    reply_id = install.prepare(PROMISE)
    person = Person(code, PASSPHRASE, interactive=False)
    assert approve(install, person, reply_id) == 1
    assert "needs_an_interactive_terminal" in capsys.readouterr().err and person.prompts == []
    for flag in ("--yes", "--confirm", "--confirm-all", "--force"):
        who = ("--reply-id", reply_id, "--approver", "staff_alice", flag)
        assert install.reply(Terminal(), "approve", *who) == 2
    assert adapter.replies("t1") == []


def test_the_scripted_command_refuses(
    tmp_path: Path, adapter: FakeReplyAdapter, capsys: pytest.CaptureFixture[str]
) -> None:
    install = Install(tmp_path, adapter, scripted_approver={"enabled": True})
    reply_id = install.prepare(PROMISE)
    assert install.reply(Terminal(), "test-approve", "--reply-id", reply_id) == 1
    assert "doubtful_wording_needs_a_person" in capsys.readouterr().err
    terminal = Terminal()
    install.reply(terminal, "status", "--reply-id", reply_id)
    assert json.loads(terminal.text)["doubtful"] == ["unsupported_promise"]
    assert adapter.replies("t1") == []


def test_a_confirmation_names_the_display_and_the_finding() -> None:
    names = [f.name for f in dataclasses.fields(Confirmation)]
    assert names == ["review_id", "places"]
