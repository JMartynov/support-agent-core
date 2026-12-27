"""H-13: the step that hides passwords and keys in a customer's file. Everything else is shown."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from h13_testkit import report, saved, small
from saf_core.attachments import AttachmentRefused, Query, Tools, read_report
from saf_core.attachments.hiding import HIDDEN_KEY, Hiding, visible

PASS = "pass" + "word"
MONGO = "mongodb" + "://"
DASHES = "-" * 5
LABEL = "RSA PRIVATE" + " KEY"
BEGIN = f"{DASHES}BEGIN {LABEL}{DASHES}"
END = f"{DASHES}END {LABEL}{DASHES}"

SECRETS = [
    "open postgres" + "://bob:FAKE!1@db.example.com:5432/x",
    f"{MONGO}bob:FAKE/1@x@h1.example.com:27017,h2:27018/db",
    "mongodb%3A%2F%2Fbob%3AFAKE_1%40h1",
    PASS + '="FAKE one two" x',
    '{"' + PASS + '" : "FAKE_1"}',
    r"{\"" + PASS + r"\":\"FAKE_1\"}",
    f"<{PASS}>FAKE_1</{PASS}>",
    f'<add key="{PASS}" value="FAKE_1"/>',
    PASS + "%3DFAKE_1",
    "Passwort: FAKE_1",
    "Kennwort lautet FAKE_1",
    "pass=FAKE_1",
    "db.pwd = FAKE_1",
    "dbPass: FAKE_1",
    "client_" + "secret: FAKE_1",
    "api key = FAKE_1",
    "x-api-key: FAKE_1",
    "Authorization: Basic FAKE1",
    "Set-Cookie: sid=FAKE_1",
    "GET /x?a=1&sig=FAKE_1",
    "accessToken=FAKE_1",
    "tool --user bob:FAKE_1 http://h",
    "tool -u bob -p FAKE_1",
]


@pytest.mark.parametrize("line", SECRETS)
def test_passwords_are_hidden(line: str) -> None:
    assert "FAKE" not in Hiding()(line)


@pytest.mark.parametrize(
    "line",
    [
        "10:12 ERROR code:10061 status:200 at com.example.app.Client.open(Client.java:123)",
        "Unexpected token: } in JSON at position 17",
        "connected to db1.example.com:27017 as user=bob.smith from 203.0.113.17",
        r"C:\Users\Bob Smith\app.log and /home/bsmith/.app",
        "mail jane.doe@example.test now",
        MONGO + "db3.example.com,db1.example.com/x",
        "12 tests passed, keyboard and monkey, compass, passing through",
        "ERROR " + PASS + " authentication failed for user bob",
        "Authentication failed, not authorized on db1",
        "primary key: 7, foreign key: 8",
        "signature verification of file.zip done",
    ],
)
def test_everything_else_stays(line: str) -> None:
    assert Hiding()(line) == line


def test_nothing_is_hidden_by_default(tmp_path: Path) -> None:
    text = "\n".join([*SECRETS, PASS + "=FAKE_1234", BEGIN, "MIIBFAKE", END])
    stored = asyncio.run(saved(tmp_path, text))
    result = read_report(stored, Query(from_line=2), Tools())
    assert [f.text for f in result.lines] == text.split("\n")[1:]
    assert result.coverage.everything
    assert result.passwords == ("FAKE_1234",)  # see test_h13_passwords
    assert report(stored, Query(from_line=2)).passwords == ()  # nothing was shown
    assert read_report(stored, Query(find="FAKE"), Tools()).matches > 20


def test_a_login_password_ends_at_the_last_at_sign() -> None:
    assert Hiding()(f"{MONGO}bob:p@FAKE_1@h1/x").endswith("[REDACTED:LOGIN]@h1/x")


def test_a_password_on_the_next_line() -> None:
    hiding = Hiding()
    lines = [PASS + ":", "", "FAKE_1", "next FAKE_2"]
    assert [("FAKE" in hiding(line)) for line in lines] == [False, False, False, True]


@pytest.mark.parametrize(
    "between", ["\x1b[31m", "\u200b", "\u00ad", "\b", "\u2060", "\ufe0f", "\x1b]0;t\x1b\\"]
)
def test_hidden_characters_do_not_switch_the_step_off(tmp_path: Path, between: str) -> None:
    line = f"pass{between}word{between}=FAKE_1"
    stored = asyncio.run(saved(tmp_path, f"INFO start of a longer log\n{line}"))
    shown = report(stored, Query(from_line=2)).lines[0].text
    assert shown.startswith(PASS) and "FAKE" not in shown
    assert report(stored, Query(find=PASS)).matches == 1
    begin = BEGIN.replace("PRIVATE", f"PRI{between}VATE")
    stored = asyncio.run(saved(tmp_path, f"INFO start of a longer log\n{begin}\nMIIBFAKE"))
    assert "FAKE" not in report(stored, Query(from_line=1)).lines[-1].text


def test_visible_text() -> None:
    assert visible("a\tb\r") == "a b"
    assert visible("a\rb\u00a0c") == "a b c"
    assert visible("\u00fc \u4e2d \U0001f600") == "\u00fc \u4e2d \U0001f600"


@pytest.mark.parametrize("encoding", ["utf-32", "utf-32-le", "utf-32-be"])
def test_utf_32_is_refused(tmp_path: Path, encoding: str) -> None:
    text = "INFO x" if encoding == "utf-32" else "\ufeffINFO x"
    with pytest.raises(AttachmentRefused) as caught:
        asyncio.run(saved(tmp_path, text.encode(encoding)))
    assert caught.value.reason == "encoding_not_supported"


# ------------------------------------------------------------------ private keys


def test_a_private_key_is_never_shown_wherever_reading_starts(tmp_path: Path) -> None:
    body = ["Proc-Type: 4,ENCRYPTED", "", "MIIB" + "a" * 60, "x" * 10]
    stored = asyncio.run(saved(tmp_path, "\n".join(["before", BEGIN, *body, END, "after"])))
    for query in (Query(find="MIIB"), Query(find="Proc-Type")):
        assert report(stored, query).lines == ()
    piece = report(stored, Query(from_line=3))
    assert [f.text for f in piece.lines] == [HIDDEN_KEY] * 5 + ["after"]
    assert piece.coverage.hidden_lines == 6 and not piece.coverage.everything
    open_ = report(stored, Query(find="MIIB"), hide_passwords=False)
    assert open_.matches == 1 and open_.coverage.everything


def test_a_putty_key() -> None:
    hiding = Hiding()
    lines = ["Private-Lines: 2", "FAKE" + "a" * 60, "FAKE" + "b" * 20, "Private-MAC: 12"]
    assert [hiding(line) for line in lines] == [HIDDEN_KEY] * 3 + [lines[-1]]


def test_a_key_that_begins_in_the_cut_part_of_a_line(tmp_path: Path) -> None:
    for fill in range(0, 60, 7):
        text = f"{'a ' * 400}{'b' * fill}{BEGIN}\nMIIBFAKE\n{END}\nafter"
        stored = asyncio.run(saved(tmp_path, text))
        found = report(stored, Query(from_line=2), limits=small(line_chars=100))
        assert [f.text for f in found.lines] == [HIDDEN_KEY, HIDDEN_KEY, "after"]
    for before in (5, 20):  # the marker lies across two pieces of the file
        start = "a " * ((65_536 - before) // 2)
        stored = asyncio.run(saved(tmp_path, f"{start}{BEGIN}\nMIIBFAKE\n{END}\nafter"))
        found = report(stored, Query(from_line=2))
        assert [f.text for f in found.lines] == [HIDDEN_KEY, HIDDEN_KEY, "after"]
    plain = report(stored, Query(from_line=1), limits=small(line_chars=100), hide_passwords=False)
    assert "PRIVATE" not in plain.lines[0].text  # nothing is added to what the customer wrote


def test_a_log_that_only_mentions_a_key_is_not_hidden_to_its_end() -> None:
    hiding = Hiding()
    lines = [f"expected {BEGIN}", *["INFO tick 1"] * 400]
    assert [hiding(line) for line in lines].count(HIDDEN_KEY) == 251
