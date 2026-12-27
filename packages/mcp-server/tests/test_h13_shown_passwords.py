"""H-13: files are shown as they are; a password in them gets into nothing that is written."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mcp_testkit import Harness, as_json, run_sync, text_of
from saf_mcp_server import chat
from saf_mcp_server.models import WriteOutcome
from saf_mcp_server.server import ATTACHMENT_TOOLS, build_server
from saf_mcp_server.shown_passwords import MARK, ShownPasswords, replace_in_notes
from test_h13_attachments import LIST, fetch, harness, read, zipped

LOGIN_ERROR = (
    "Exception authenticating MongoCredential{mechanism=SCRAM-SHA-256, userName='app', "
    "source='admin', pass" + "word=<hidden>, mechanismProperties=<hidden>}"
)
SECRET_LOG = "\n".join(
    [
        "ERROR login pass" + "word=FAKE!Cobalt77 for jane.doe@example.test",
        "ERROR open mongodb" + "://bob:FAKEsilver88@db1.example.com/x",
        "ERROR jane.doe@example.test E-7741",
    ]
)
SEEN = ("FAKE!Cobalt77", "FAKEsilver88")


def with_secrets(tmp_path: Path, **extra: Any) -> Harness:
    h = harness(tmp_path, **extra)
    h.adapter.attachment_files = {"f_log": SECRET_LOG.encode()}
    return h


def test_file_contents_are_shown_as_they_are_and_the_engineer_is_told(tmp_path: Path) -> None:
    h = with_secrets(tmp_path)
    told = "File contents go to Claude unmasked, including any passwords or keys in them."
    listed = h.ok(LIST, {"ticket_id": "t_files"})["note"]
    assert listed.startswith(told + " Files from the customer chat")
    assert fetch(h)["note"] == told
    result = read(h)
    assert all(line in result["extract"] for line in SECRET_LOG.split("\n"))
    found = read(h, find="fakesilver")
    assert found["summary"].startswith("1 lines contain the text.")
    assert "hidden" not in found["summary"]


def test_passwords_can_be_hidden_by_a_setting(tmp_path: Path) -> None:
    h = with_secrets(tmp_path)
    desk = h.backend.attachments
    assert desk is not None
    desk.hide_passwords = True
    assert "only where recognised" in fetch(h)["note"]
    result = read(h)
    assert "FAKE" not in as_json(result) and "3: ERROR jane.doe@example.test" in result["extract"]
    assert read(h, find="FAKE")["summary"].startswith(
        "0 lines contain the text. Text that is hidden is not reported as found."
    )


def opened(h: Harness, ticket_id: str = "t_files") -> dict[str, Any]:
    cid = h.ok("read_ticket:messages", {"ticket_id": ticket_id})["correlation_id"]
    return {"ticket_id": ticket_id, "correlation_id": cid}


def disguised(form: str, password: str) -> str:
    return form.format(password, password[0], password[1:])


FORMS = ["{0}", "see ({0}).", "&#70;{2}", "\u200b{1}\u200b{2}", "They use\n{0}\nthere"]


@pytest.mark.parametrize("password", SEEN)
@pytest.mark.parametrize("form", FORMS)
def test_a_password_from_a_file_is_replaced_in_a_note(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, password: str, form: str
) -> None:
    caplog.set_level(logging.DEBUG)
    h = with_secrets(tmp_path)
    fetch(h)
    read(h)
    text = disguised(form, password)
    result = h.ok("write_note:note", {**opened(h), "text": text, "engineer_facts": [text]})
    assert result["status"] == "WRITTEN"
    assert "2 places" in result["next_step"] and MARK in result["next_step"]
    (note,) = h.notes("t_files")
    assert note.count(MARK) == 2 and password[1:] not in note
    traces = as_json(h.rows("SELECT * FROM audit_trail_decisions")) + caplog.text + as_json(result)
    assert password[1:] not in traces


def test_a_password_never_stops_a_hand_over_or_a_proposal(tmp_path: Path) -> None:
    h = with_secrets(tmp_path)
    fetch(h)
    read(h)
    summary = f"The log shows {SEEN[0]} in clear text."
    args = {"ticket_id": "t_files", "reason": "HITL_PAUSE", "content": {"summary": summary}}
    result = h.ok("write_note:handover", args)
    assert result["status"] == "QUEUED"
    assert "in 1 place." in result["next_step"]
    (note,) = h.notes("t_files")
    assert f"The log shows {MARK} in clear text." in note

    seen: list[dict[str, Any]] = []

    async def tool(**arguments: Any) -> WriteOutcome:
        seen.append(arguments)
        return WriteOutcome(tool="x", ticket_id="t", status="WRITTEN", correlation_id="c")

    wrapped = replace_in_notes(h.backend, tool)
    nested = {"triage": {"why": [SEEN[1], 5, None]}}
    args = {"ticket_id": "t_files", "content": nested}

    async def called() -> Any:
        return await wrapped(**args)

    assert "in 1 place." in run_sync(called()).next_step
    assert seen[0]["content"] == {"triage": {"why": [MARK, 5, None]}}


@pytest.mark.parametrize("form", FORMS)
def test_a_customer_reply_with_it_is_refused_and_names_the_field(
    tmp_path: Path, form: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    h = with_secrets(tmp_path)
    records = SimpleNamespace(sent_messages=lambda _ticket: ())
    h.backend.replies = SimpleNamespace(records=records)  # type: ignore[assignment]
    h.server = build_server(h.backend)
    fetch(h)
    read(h)
    text = disguised(form, SEEN[0])
    result = h.call("prepare_customer_reply", {**opened(h), "text": text})
    assert result.is_error
    message = text_of(result)
    assert "PASSWORD_FROM_FILE: text contains a password" in message
    assert SEEN[0][1:] not in message + caplog.text


ORDINARY = (
    "The server refused the connection of user admin. Mechanism SCRAM-SHA-256, not LDAP; "
    "localhost is meant. The password is <hidden>, the key begins with BEGIN PRIVATE KEY."
)


def test_the_usual_login_error_disturbs_no_note(tmp_path: Path) -> None:
    h = harness(tmp_path)
    h.adapter.attachment_files = {
        "f_log": "\n".join(
            [
                f"ERROR {LOGIN_ERROR}",
                "ERROR failed: expected -----BEGIN PRIVATE" + " KEY-----",
                "ERROR server connection admin localhost LDAP failed",
            ]
        ).encode()
    }
    fetch(h)
    read(h)
    read(h, from_line=1, find="ERROR")
    result = h.ok("write_note:note", {**opened(h), "text": "ok", "engineer_facts": [ORDINARY]})
    assert result["status"] == "WRITTEN" and "attached file" not in result["next_step"]
    assert "Mechanism SCRAM-SHA-256, not LDAP" in h.notes("t_files")[0]


def test_every_value_of_a_line_and_only_in_this_ticket(tmp_path: Path) -> None:
    h = harness(tmp_path)
    line = "ERROR pass" + "word=Ab12cd34 token=Zz98yy76"
    h.adapter.attachment_files = {"f_log": line.encode()}
    fetch(h)
    read(h)
    facts = ["Ab12cd34 and Zz98yy76"]
    here = h.ok("write_note:note", {**opened(h), "text": "ok", "engineer_facts": facts})
    assert f"{MARK} and {MARK}" in h.notes("t_files")[0] and "2 places" in here["next_step"]
    there = {**opened(h, "t_other"), "text": "ok", "engineer_facts": facts}
    assert "attached file" not in h.ok("write_note:note", there)["next_step"]
    assert facts[0] in h.notes("t_other")[0]


def test_a_password_in_a_name_inside_an_archive(tmp_path: Path) -> None:
    h = harness(tmp_path)
    h.adapter.attachment_files = {"f_zip": zipped({"pass" + "word=Ab12cd34 x.log": "INFO"})}
    fetch(h, "f_zip")
    note = {**opened(h), "text": "ok", "engineer_facts": ["It is Ab12cd34"]}
    assert "in 1 place." in h.ok("write_note:note", note)["next_step"]


def test_evidence_keeps_its_own_masking(tmp_path: Path) -> None:
    h = with_secrets(tmp_path)
    fetch(h)
    read(h)
    evidence = h.backend.evidence.for_ticket("t_files")
    assert "E-7741" in evidence and "jane.doe@" not in evidence


def test_only_whole_words_count_and_old_values_are_forgotten() -> None:
    seen = ShownPasswords()

    def places(text: str, ticket_id: str = "t") -> int:
        return seen.replaced(ticket_id, {"ticket_id": ticket_id, "text": text})[1]

    seen.remember("t", ["value0"])
    assert (
        places("xvalue0 value01") == 0 and places("_value0_") == 1 and places("value0, value0") == 2
    )
    seen.remember("t", [f"value{n}" for n in range(500)])
    seen.remember("t", ["value0"])  # seen again: the newest now
    seen.remember("t", ["another"])
    assert places("value0") == 1 and places("value1") == 0
    for number in range(199):
        seen.remember(f"t{number}", ["value0"])
    assert places("value0") == 1
    seen.remember("t199", ["value0"])
    assert places("value0") == 0 and places("value0", "t199") == 1


def test_many_similar_values_take_no_long_time() -> None:
    seen = ShownPasswords()
    seen.remember("t", ["a1" * 95 + f"{n:03}" for n in range(500)])
    started = time.process_time()
    text = "a1" * 5000
    assert seen.replaced("t", {"text": text}) == ({"text": text}, 0)
    assert time.process_time() - started < 5


def test_a_longer_value_wins_and_ids_stay() -> None:
    seen = ShownPasswords()
    seen.remember("Ab12cd34", ["Ab12cd34", "Ab12cd34!x"])
    arguments = {"ticket_id": "Ab12cd34", "text": "Ab12cd34!x &amp; more\nx &amp; y"}
    cleaned, places = seen.replaced("Ab12cd34", arguments)
    assert places == 1
    assert cleaned == {"ticket_id": "Ab12cd34", "text": f"{MARK} & more\nx &amp; y"}


def test_the_guide_raises_only_passwords_that_stand_in_a_message() -> None:
    """Owner decision (#163): Claude works on normally with a file that holds a password."""
    with_files, without = (" ".join(chat.guide(tools).split()) for tools in (ATTACHMENT_TOOLS, ()))
    in_message = "has a password or key, never repeat it; ask them to change it."
    in_file = "Never repeat or raise passwords in files."
    assert f"If a customer message {in_message}" in with_files and in_message in without
    assert in_file in with_files and "in a file" not in without
    assert "sent a password" not in with_files
