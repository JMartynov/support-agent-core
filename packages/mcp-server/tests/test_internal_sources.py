"""Internal sources: one tool, only where configured, and never in a customer reply."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from mcp_testkit import list_tools, run_sync, text_of
from saf_adapter_sdk import AdapterConfigError
from saf_adapter_sdk.sources import SourceAnswer, SourceError
from saf_core.config import load_config
from saf_mcp_server import tools_sources
from saf_mcp_server.auth import McpConfigError, load_mcp_section
from saf_mcp_server.server import build_server
from saf_mcp_server.tools_sources import PART_CHARS, SourceDesk
from test_h13_attachments import fetch, harness
from test_h16_ticket_search import SearchHarness

TOOL = "ask_internal_source"
INSIDE = (
    "The valve opens in ValveController.java line 88, fixed by commit ab12cd34 of the pump team."
)


class Handbook:
    description = "The handbook of the pumps."

    def __init__(self, answer: str = INSIDE) -> None:
        self.answer = answer
        self.calls: list[tuple[str, ...]] = []

    def ask(self, question: str) -> SourceAnswer:
        self.calls.append((question,))
        if question == "broken":
            raise SourceError("the handbook is closed")
        if question == "crash":
            raise ValueError("C:/private/handbook.db")
        return SourceAnswer(self.answer)


class LogBook(Handbook):
    def research_file(self, path: Path, name: str, question: str) -> SourceAnswer:
        self.calls.append((name, path.read_text(encoding="utf-8")[:5], question))
        return SourceAnswer(self.answer, from_file="valve 7731-X is stuck since nine o'clock today")


def searching(tmp_path: Path, source: Any) -> SearchHarness:
    h = SearchHarness(tmp_path)
    h.backend.sources = SourceDesk({"handbook": source})
    h.with_replies()
    return h


def asked(**args: Any) -> dict[str, Any]:
    return {"source": "handbook", "question": "valve", "ticket_id": "t101", **args}


# ------------------------------------------------------------------ switch


def test_without_a_source_nothing_tells_that_there_could_be_one(tmp_path: Path) -> None:
    h = SearchHarness(tmp_path)
    tools = run_sync(list_tools(h.server))
    assert TOOL not in {t.name for t in tools}
    assert "internal source" not in str([t.model_dump() for t in tools]).lower()


def test_one_tool_for_all_sources(tmp_path: Path) -> None:
    h = SearchHarness(tmp_path)
    h.backend.sources = SourceDesk({"handbook": Handbook(), "logbook": LogBook()})
    before = len(run_sync(list_tools(h.server)))
    tools = {t.name: t for t in run_sync(list_tools(build_server(h.backend)))}
    assert len(tools) == before + 1
    assert tools[TOOL].annotations.read_only_hint is True
    text = tools[TOOL].description
    assert "handbook: The handbook of the pumps.\n" in text
    assert "logbook: The handbook of the pumps. Can examine a ticket's file." in text


def configured(tmp_path: Path, sources: Any) -> Any:
    path = tmp_path / "saf.yaml"
    raw = {"adapter": {"plugin": "x"}, "mcp": {"tenant_id": "t", "sources": sources}}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return load_mcp_section(load_config(path)).sources


def test_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sections = configured(tmp_path, {"handbook": {"plugin": "book", "folder": "x"}})
    given: list[Mapping[str, Any]] = []

    def load(plugin: str, config: Mapping[str, Any]) -> Handbook:
        given.append({"plugin": plugin, **config})
        return Handbook()

    monkeypatch.setattr(tools_sources, "load_source", load)
    h = SearchHarness(tmp_path)
    tools_sources.enable(h.backend, sections)
    assert h.backend.sources is not None and given == [{"plugin": "book", "folder": "x"}]
    refused: list[dict[str, Any]] = [{"Hand Book": {"plugin": "book"}}, {"handbook": {}}]
    for wrong in refused:
        with pytest.raises(McpConfigError):
            configured(tmp_path, wrong)


def test_a_missing_plugin_stops_the_start(tmp_path: Path) -> None:
    sections = configured(tmp_path, {"handbook": {"plugin": "not_there"}})
    with pytest.raises(AdapterConfigError, match="not_there.*not installed"):
        tools_sources.enable(SearchHarness(tmp_path).backend, sections)


# ------------------------------------------------------------------ answers


def test_a_long_answer_comes_in_parts_and_is_searched_once(tmp_path: Path) -> None:
    source = Handbook("".join(f"line {n} of the handbook\n" for n in range(400)))
    h = searching(tmp_path, source)
    first = h.ok(TOOL, asked())
    assert (last := first["parts"]) > 1 and "line 0 " in first["internal"]
    assert "line 399 " in h.ok(TOOL, asked(part=last))["internal"]
    assert source.calls == [("valve",)]
    assert f"has {last} parts" in h.error(TOOL, **asked(part=last + 1))
    assert len(first["internal"]) < PART_CHARS + 100


def test_refusals_tell_no_details(tmp_path: Path) -> None:
    h = searching(tmp_path, Handbook())
    assert "no source with this name" in h.error(TOOL, **asked(source="other"))
    assert "the handbook is closed" in h.error(TOOL, **asked(question="broken"))
    crash = h.error(TOOL, **asked(question="crash"))
    assert "INTERNAL_ERROR" in crash and "private" not in crash
    assert "cannot examine files" in h.error(TOOL, **asked(file_id="f_1"))
    assert "NOT_FOUND" in h.error(TOOL, **asked(ticket_id="t900"))  # another team's ticket


def test_a_file_is_examined_only_after_the_download(tmp_path: Path) -> None:
    h = harness(tmp_path)
    source = LogBook()
    h.backend.sources = SourceDesk({"handbook": source})
    h.server = build_server(h.backend)
    args = asked(ticket_id="t_files", file_id="f_log")
    assert "NOT_DOWNLOADED" in text_of(h.call(TOOL, args))
    fetch(h)
    answer = h.ok(TOOL, args)
    assert "7731-X" in answer["extract"] and "ValveController" in answer["internal"]
    assert len(source.calls) == 1 and source.calls[0][2] == "valve"
    rows = h.rows("SELECT * FROM audit_trail_decisions")
    assert "internal_source_asked" in str(rows)
    assert "ValveController" not in str(rows) and "7731-X" not in str(rows)


def test_text_that_takes_more_room_comes_in_smaller_parts(tmp_path: Path) -> None:
    text = "".join(f"{n} клапан <a> && <b>\n" for n in range(200)) + "\U0001f600" * 3000
    h = searching(tmp_path, Handbook(text))
    parts = h.ok(TOOL, asked())["parts"]
    shown = [h.ok(TOOL, asked(part=n))["internal"] for n in range(1, parts + 1)]
    assert sum(part.count("клапан") for part in shown) == 200
    assert sum(part.count("\U0001f600") for part in shown) == 3000


def with_log(tmp_path: Path, source: Handbook) -> Any:
    h = harness(tmp_path)
    h.backend.sources = SourceDesk({"handbook": source})
    h.server = build_server(h.backend)
    fetch(h)
    return h


def test_a_ticket_that_was_not_opened_is_no_work_of_the_engineer(tmp_path: Path) -> None:
    """Else its next read says "deleted or moved" and so tells that something was there."""
    h = searching(tmp_path, Handbook())
    h.backend.auth = h.backend.auth.model_copy(update={"staff_ref": "staff_1"})
    answers = [h.error(TOOL, **asked(ticket_id="t900")) for _ in range(2)]
    assert answers[0] == answers[1] and "no longer" not in answers[1]
    kinds = h.rows("SELECT decision_type FROM audit_trail_decisions")
    assert {row["decision_type"] for row in kinds} == {"ticket_access"}


def test_every_attempt_is_recorded(tmp_path: Path) -> None:
    h = with_log(tmp_path, LogBook())
    args = asked(ticket_id="t_files")
    for question in ("valve", "broken", "crash"):
        h.call(TOOL, {**args, "question": question})
    h.ok(TOOL, {**args, "file_id": "f_log"})
    rows = [json.loads(r["decision_json"]) for r in h.rows("SELECT * FROM audit_trail_decisions")]
    mine = [(r["status"], r.get("attachment_id")) for r in rows if r["tool"] == TOOL]
    assert mine == [("answered", None), ("failed", None), ("failed", None), ("answered", "f_log")]


class Leaky(LogBook):
    def research_file(self, path: Path, name: str, question: str) -> SourceAnswer:
        line = "user=heron password=FAKE_Zq81kLm9"
        return SourceAnswer(f"seen: {line}", from_file=line)


@pytest.mark.parametrize("hide", [True, False])
def test_passwords_in_a_file_follow_the_same_rules(tmp_path: Path, hide: bool) -> None:
    h = with_log(tmp_path, Leaky())
    h.backend.attachments.hide_passwords = hide
    answer = h.ok(TOOL, asked(ticket_id="t_files", file_id="f_log"))
    assert ("FAKE_Zq81kLm9" in f"{answer['internal']}{answer['extract']}") is not hide
    seen = h.backend.attachments.shown_passwords
    _, places = seen.replaced("t_files", {"text": "it is FAKE_Zq81kLm9"})
    assert places == (0 if hide else 1)


def test_the_second_part_needs_the_file_too(tmp_path: Path) -> None:
    h = with_log(tmp_path, LogBook("a line of the handbook\n" * 500))
    args = asked(ticket_id="t_files", file_id="f_log")
    assert h.ok(TOOL, args)["parts"] > 1
    h.backend.attachments.store.delete_all()
    assert "NOT_DOWNLOADED" in text_of(h.call(TOOL, {**args, "part": 2}))


def test_the_kill_switch_counts_after_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = searching(tmp_path, Handbook())
    answers = iter([True])
    monkeypatch.setattr(type(h.backend), "ai_enabled", lambda _: next(answers, False))
    assert "AI_SWITCHED_OFF" in h.error(TOOL, **asked())


# ------------------------------------------------------------------ replies and notes


@pytest.mark.parametrize(
    "text",
    [
        "Hello, the valve opens in ValveController.java line 88.",
        "Hello, this was fixed by commit ab12cd34.",
        "Hello, it was fixed by commit something of the pump team.",
    ],
)
def test_a_reply_with_internal_text_is_refused(tmp_path: Path, text: str) -> None:
    h = searching(
        tmp_path, Handbook(f"{INSIDE} It was fixed by commit something of the pump team.")
    )
    h.ok(TOOL, asked())
    result = h.prepare("t101", text)
    assert result["status"] == "REJECTED"
    assert result["reasons"] == ["text_from_an_internal_source"]
    assert "plain words" in result["next_step"]


def test_a_reply_in_plain_words_is_not_refused_for_that(tmp_path: Path) -> None:
    h = searching(tmp_path, LogBook())
    h.ok(TOOL, asked())
    result = h.prepare("t101", "Hello, please close and open the window again.")
    assert "text_from_an_internal_source" not in result["reasons"]


def test_a_note_may_rest_on_an_internal_source(tmp_path: Path) -> None:
    h = searching(tmp_path, Handbook())
    assert "ValveController" not in h.backend.evidence.for_note("t101")
    h.ok(TOOL, asked())
    assert "ValveController" in h.backend.evidence.for_note("t101")
    assert "ValveController" not in h.backend.evidence.for_ticket("t101")


def test_the_customers_own_log_may_be_quoted(tmp_path: Path) -> None:
    long = "the red pump of hall nine reported pressure 4711-B before it stopped for good today"

    class Quoting(LogBook):
        def research_file(self, path: Path, name: str, question: str) -> SourceAnswer:
            return SourceAnswer(f"{INSIDE} {long}", from_file=f"{'x' * 9000}\n{long}")

    h = with_log(tmp_path, Quoting())
    h.ok(TOOL, asked(ticket_id="t_files", file_id="f_log"))
    memory = h.backend.other_tickets
    assert memory.problem(f"We saw that {long}.", "t_files", "") is None
    assert memory.problem(f"We saw that {long}.", "t_other", "") is not None
    assert memory.problem(INSIDE, "t_files", "") == "text_from_an_internal_source"
