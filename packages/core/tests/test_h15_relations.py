"""Issue #57, points 4 and 5: the same incident in other words, and a new question that is none."""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from core_testkit import Harness, rule_based, ticket
from saf_core.dedup.engine import ShadowRow, _incident_group, _Others, fingerprint
from saf_core.guardrails.web_form import is_form, problem_text

FORM = (
    "Name: {who}\nCountry: Freedonia\nCompany: {who} Ltd\nProduct version: {version}\n"
    "Operating system: Linux\nSeverity: High\nDescribe what happened: {text}"
)


def _one(tid: str, subject: str, body: str, minutes: int) -> dict[str, object]:
    extra = {"requester_ref": f"c_{tid}", "organization_ref": f"org_{tid}"}
    return ticket(tid, subject, body, hours=minutes / 60 - 5, **extra)


def _clusters(tmp_path: Path, tickets: list[dict[str, object]]) -> list[str | None]:
    h = Harness(tmp_path, tickets, llm=rule_based())
    h.ingest_all()
    return [h.run(str(t["ticket_id"])).dedup.cluster_id for t in tickets]  # type: ignore[union-attr]


def _duplicate(tmp_path: Path, first: tuple[str, str], second: tuple[str, str]) -> str | None:
    me = {"requester_ref": "c_1", "organization_ref": "org_1"}
    tickets = [{**_one("t1", *first, 0), **me}, {**_one("t2", *second, 90), **me}]
    h = Harness(tmp_path, tickets, llm=rule_based())
    h.ingest_all()
    dedup = h.run("t2").dedup
    assert dedup is not None
    return dedup.probable_duplicate_of


#: A form below the customer's own words; the helpdesk may join its lines.
BLOCK = "\n\nProduct version: {}\nOperating system: {}\nSeverity: {}\nLicence plan: {}"
BLOCKS = [
    BLOCK.format("7.4.1", "Windows Server 2022", "High", "Team"),
    BLOCK.format("7.4.1", "Windows Server 2022 Datacenter Edition", "High", "Team"),
    BLOCK.format("", "", "", "Team"),
]
OWN_WORDS = [
    (
        "Empty list",
        "Since this morning the list of saved reports is empty. I restarted.",
    ),
    ("Owner", "Please tell me who the owner of our contract is, the last one has left."),
    ("Night job", "Every night the exports climb until the machine refuses new clients."),
    ("Dark colours", "Can I choose darker colours for the charts?"),
]


def test_own_words_above_a_longer_form_are_kept() -> None:
    form = (
        "Name: Ada\nCompany: The Very Long Name of Some Company Ltd\nPlan: Team\n"
        "Office: second floor of the old building in the north"
    )
    own = "The export stops at half."
    assert problem_text(f"{own}\n{form}").startswith(own) and not is_form(f"{own}\n{form}")


@pytest.mark.parametrize(
    "first",
    [
        "",
        "New ticket created from the web form",
        "You have received a new support request:",
        "This message was sent via our contact form.",
        "Web form submission",
        "Hello,",
    ],
)
def test_the_introduction_of_a_form_is_not_the_problem(first: str) -> None:
    text = f"{first}\n{FORM.format(who='Ada', version='7.4.1', text='It closes after a click.')}"
    assert is_form(text) and problem_text(text) == "It closes after a click."


@pytest.mark.parametrize("joined", [False, True])
@pytest.mark.parametrize("block", BLOCKS, ids=["short", "long", "empty"])
def test_a_form_below_the_text_makes_no_duplicate(tmp_path: Path, block: str, joined: bool) -> None:
    block = block.replace("\n", " ") if joined else block
    first, *others = ((subject, text + block) for subject, text in OWN_WORDS)
    again = ("List again", "The list of my saved reports is empty again." + block)
    found = []
    for number, second in enumerate([*others, again]):
        folder = tmp_path / str(number)
        folder.mkdir()
        found.append(_duplicate(folder, first, second))
    assert found == [None, None, None, "t1"]


def test_a_form_below_the_text_makes_no_cluster(tmp_path: Path) -> None:
    now = [(subject, text + BLOCKS[0]) for subject, text in OWN_WORDS]
    assert _clusters(tmp_path, [*_past(), *_now(now)])[-4:] == [None] * 4


INCIDENT = [
    (
        "Crash after the update",
        "Since the update to 7.4.1 the program crashes when I open a report.",
    ),
    (
        "New ticket from the web form",
        FORM.format(who="Ada", version="7.4.1", text="It closes itself when I open any report."),
    ),
    (
        "7.4.1 not usable",
        "All of us updated today, every report crashes the program. Please hurry.",
    ),
]


def _past(version: str = "7.3.0") -> list[dict[str, object]]:
    """Enough other tickets to know which words are usual."""
    return [
        _one(f"old{i}", f"Topic{i}", f"{version} shows subject{i} wrongly.", -600 * (i + 1))
        for i in range(12)
    ]


def _now(texts: Sequence[tuple[str, str]]) -> list[dict[str, object]]:
    return [_one(f"t{i}", s, b, i * 20) for i, (s, b) in enumerate(texts)]


def test_the_same_incident_in_other_words_is_one_cluster(tmp_path: Path) -> None:
    found = _clusters(tmp_path, [*_past(), *_now(INCIDENT)])[-3:]
    assert None not in found and len(set(found)) == 1


def test_without_other_tickets_a_common_version_is_no_incident(tmp_path: Path) -> None:
    """On a new installation nobody knows yet which words are usual."""
    assert _clusters(tmp_path, _now(INCIDENT)) == [None] * 3


@pytest.mark.parametrize("past", [False, True])
def test_a_common_error_code_needs_only_one_common_word(tmp_path: Path, past: bool) -> None:
    texts = [
        ("E-1042 no1", "The printer list hangs."),
        ("E-1042 no2", "No printer found."),
        ("Where did my printer go?", "It says E-1042."),
    ]
    found = _clusters(tmp_path, [*(_past() if past else []), *_now(texts)])[-3:]
    assert None not in found and len(set(found)) == 1


def test_different_problems_after_the_same_update_are_no_cluster(tmp_path: Path) -> None:
    texts = [
        ("Printer missing", "Version 7.4.1 does not list my printer."),
        ("Licence question", "How many seats does our plan have? We use 7.4.1."),
        ("Dark mode", "The colours of the toolbar look wrong in 7.4.1."),
    ]
    tickets = [_one(f"t{i}", s, b, i * 20) for i, (s, b) in enumerate(texts)]
    assert _clusters(tmp_path, tickets) == [None] * 3


@pytest.mark.parametrize("form", [FORM, FORM.replace("\n", " ")], ids=["lines", "joined"])
def test_forms_with_the_same_labels_are_no_cluster(tmp_path: Path, form: str) -> None:
    texts = ["The printer is not listed.", "Where can I change the colours?", "Seats are missing."]
    tickets = [
        _one(f"t{i}", "Web form", form.format(who=f"Person{i}", version=f"7.{i}.0", text=t), i * 20)
        for i, t in enumerate(texts)
    ]
    assert _clusters(tmp_path, tickets) == [None] * 3


def test_words_of_every_ticket_are_no_incident(tmp_path: Path) -> None:
    """The usual version and the usual words of a product do not make a cluster."""
    past = [
        _one(
            f"old{i}", f"Topic{i}", f"Acme Reporter 7.4.1 shows subject{i} wrongly.", -600 * (i + 1)
        )
        for i in range(12)
    ]
    now = [
        _one(f"t{i}", f"Matter{i}", f"Acme Reporter 7.4.1 shows thing{i} wrongly.", i * 20)
        for i in range(3)
    ]
    assert _clusters(tmp_path, [*past, *now])[-3:] == [None] * 3


@pytest.mark.parametrize("version", ["7.3.0", "7.4.1"], ids=["usual", "new"])
def test_one_common_word_is_not_enough_next_to_a_version(tmp_path: Path, version: str) -> None:
    """After a release many customers name the new version and one common part of the product."""
    texts = ["The printer list hangs.", "No printer found.", "Where did my printer go?"]
    now = _now([(f"New {version} no{i}", t) for i, t in enumerate(texts)])
    assert _clusters(tmp_path, [*_past(), *now])[-3:] == [None] * 3


TECHNICAL = [
    "UTF-8", "SCRAM-SHA-256", "SHA-256", "ISO-8859-1", "TLS-1.2", "X-509", "AES-256-GCM",
    "WINDOWS-1252",     "ECDHE-RSA-AES128-GCM-SHA256", "ISO-IEC-27001",
]  # fmt: skip


@pytest.mark.parametrize("name", TECHNICAL)
def test_a_technical_name_is_no_error_code(name: str) -> None:
    assert not [e for e in fingerprint("", f"We use {name} here.") if e[0] == "#"]


@pytest.mark.parametrize("code", ["E-1042", "ERR_TIMEOUT", "ERR_SSL_PROTOCOL", "ABC-77"])
def test_an_error_code_stays_one(code: str) -> None:
    assert [e for e in fingerprint("", f"It says {code} here.") if e[0] == "#"]


@pytest.mark.parametrize(("others", "expected"), [("E-1042", None), ("E-7", "t1")])
def test_a_code_in_many_tickets_is_no_repeat(
    tmp_path: Path, others: str, expected: str | None
) -> None:
    past = [
        _one(f"old{i}", f"Topic{i}", f"{others} shows subject{i}.", -600 * (i + 1))
        for i in range(12)
    ]
    me = {"requester_ref": "c_1", "organization_ref": "org_1"}
    first = {**_one("t1", "Export stops", "The export stops with E-1042.", 0), **me}
    second = {**_one("t2", "Colours", "Now the toolbar shows E-1042.", 90), **me}
    h = Harness(tmp_path, [*past, first, second], llm=rule_based())
    h.ingest_all()
    dedup = h.run("t2").dedup
    assert dedup is not None and dedup.probable_duplicate_of == expected


@pytest.mark.parametrize(
    "text",
    [
        "I got no answer yet.",
        "There was no response from you.",
        "I have not had a reply to my request.",
        "Nobody answered.",
        "You never replied.",
    ],
)
def test_an_unanswered_request_is_a_follow_up(text: str) -> None:
    assert "~followup" in fingerprint("", text)


@pytest.mark.parametrize(
    "text",
    [
        "The shell gives no response when I open a collection.",
        "The server never answered the ping.",
        "Still no response from the server.",
        "The query returns no reply.",
    ],
)
def test_a_program_without_a_response_is_no_follow_up(text: str) -> None:
    assert "~followup" not in fingerprint("", text)


def test_a_long_chain_of_tickets_is_compared_quickly() -> None:
    """2,000 tickets that each resemble the next one took 18 seconds."""
    start = datetime(2026, 1, 1, tzinfo=UTC)
    near = [
        ShadowRow(
            ticket_id=f"t{i:04}",
            created_at=start + timedelta(seconds=i),
            contact=f"c{i}",
            company=f"o{i}",
            text_hash=f"h{i}",
            keywords=frozenset({f"w{i}", f"w{i + 1}", f"#e{i // 2}", f"#f{(i + 1) // 2}"}),
            cluster_id=None,
        )
        for i in range(2000)
    ]
    begin = time.perf_counter()
    group = _incident_group(near[0], near, _Others([]))
    assert len(group) == 300 and time.perf_counter() - begin < 5


def test_a_common_licence_reference_is_no_incident(tmp_path: Path) -> None:
    texts = [
        "LIC-2041 printer list hangs",
        "LIC-2041 colours of the printer list look wrong",
        "LIC-2041 seats missing, printer list empty",
    ]
    tickets = [_one(f"t{i}", t, t, i * 20) for i, t in enumerate(texts)]
    assert _clusters(tmp_path, tickets) == [None] * 3


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (
            ("Export stops", "The export stops at 80 percent."),
            ("Export", "The export stops again."),
        ),
        (
            ("Printer not listed", "The printer is not listed in the dialog."),
            ("Any news?", "I wrote already today. The printer is needed for a deadline."),
        ),
        (("Crash", "The program crashes on start."), ("Crash", "Still crashing at startup.")),
        (
            ("Export stops", "The export stops with E-1042."),
            ("New problem", "Now the toolbar shows E-1042."),
        ),
        (
            ("Printer not listed", "The printer is not listed."),
            ("New request", "This is a new request about the printer because nobody answered."),
        ),
        (("Report empty", "The report is empty."), ("Report empty", "The report is empty.")),
        (
            ("Login loop", "Login returns to the start page."),
            ("Login loop", "It happens on Linux."),
        ),
    ],
)
def test_a_repeated_problem_is_a_probable_duplicate(
    tmp_path: Path, first: tuple[str, str], second: tuple[str, str]
) -> None:
    assert _duplicate(tmp_path, first, second) == "t1"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (
            (
                "Report printing",
                "The printer window opens behind the report and hides the toolbar.",
            ),
            (
                "Compare files",
                "How do I compare two folders? A colleague showed me the window once.",
            ),
        ),
        (
            ("Export stops", "The export stops at 80 percent."),
            ("Me again", "I have another question, not about the export: where is the toolbar?"),
        ),
        (
            ("Export stops", "The export stops at 80 percent."),
            ("Another question", "The export stops the toolbar, how so?"),
        ),
        (
            (
                "Printing",
                "The report printer window opens behind the toolbar and hides every menu entry.",
            ),
            (
                "Folders",
                "Comparing folders shows wrong dates while the report toolbar works as before.",
            ),
        ),
        (
            (
                "Web form",
                FORM.format(who="Ada", version="7.4.1", text="The printer is not listed."),
            ),
            ("Web form", FORM.format(who="Ada", version="7.4.1", text="How can I add two seats?")),
        ),
    ],
)
def test_a_new_question_is_no_duplicate(
    tmp_path: Path, first: tuple[str, str], second: tuple[str, str]
) -> None:
    assert _duplicate(tmp_path, first, second) is None
