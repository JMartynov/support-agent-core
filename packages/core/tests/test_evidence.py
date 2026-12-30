"""Evidence for the model: masked before it is cut or turned into JSON, and a cut is marked."""

from __future__ import annotations

from pathlib import Path

from core_testkit import Harness, kb, rule_based, ticket
from pydantic import BaseModel
from saf_core.fsm import evidence

PHONE = "+49 30 901820"


class Answer(BaseModel):
    text: str
    more: list[dict[str, str]] = []


def test_a_number_after_a_line_break_is_masked() -> None:
    for result in (
        Answer(text=f"Call me\n{PHONE}"),
        [Answer(text="x", more=[{"a": f"one\n{PHONE}"}])],
        f"Call me\n{PHONE}",
        {"a": [f"\t{PHONE}"]},
    ):
        text = evidence.of_tool("get", result)
        assert "901820" not in text and "[REDACTED:" in text


def test_a_long_answer_says_how_much_is_missing() -> None:
    text = evidence.of_tool("get", "a" * (evidence.TOOL_CHARS + 7))
    assert text.endswith(evidence.CUT.format(n=7))
    assert "CUT HERE" not in evidence.of_tool("get", "a" * evidence.TOOL_CHARS)


def test_a_value_at_the_cut_does_not_show_its_first_half() -> None:
    long = "a " * (evidence.TOOL_CHARS // 2 - 4) + PHONE
    text = evidence.of_tool("get", long)
    assert "+49" not in text and "CUT HERE" in text


def test_other_letters_stay_readable() -> None:
    assert "Größe" in evidence.of_tool("get", [Answer(text="Größe")])


def test_a_long_article_of_the_first_step_is_cut_with_a_mark(tmp_path: Path) -> None:
    body = "The export needs memory. " * 600
    llm = rule_based()
    h = Harness(
        tmp_path,
        [ticket("t_one", "Export needs memory", "The export needs memory.")],
        llm=llm,
        knowledge=[kb("kb_long", "Export needs memory", body)],
    )
    h.run("t_one")
    shown = [call.user_content for call in llm.requests if "kb_long: " in call.user_content]
    assert shown and all("CUT HERE" in text for text in shown)
