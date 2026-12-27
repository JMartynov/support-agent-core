"""H07-TC-92 (review M3): the text checks measured on sentences they were not written for.

The numbers are documented in docs/customer-replies.md. The floor only guards against a silent
loss; it is no claim of completeness. The person who approves is the control for content."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from h07_testkit import ReplyBench

DATA = Path(__file__).parent / "data" / "reply_heldout.json"


@pytest.mark.parametrize(
    ("name", "min_caught", "max_false"), [("first", 0.8, 0.05), ("second", 0.3, 0.05)]
)
def test_h07_tc_92_sentences(
    tmp_path: Path, name: str, min_caught: float, max_false: float
) -> None:
    data = json.loads(DATA.read_text(encoding="utf-8"))[name]
    bench = ReplyBench(tmp_path / "a")

    def found(text: str) -> bool:
        """Refused, or marked for the person (issue #73)."""
        draft = bench.propose(text).draft
        return draft is None or bool(draft.doubts)

    missed = [t for t in data["bad"] if not found(t)]
    wrongly = [t for t in data["good"] if found(t)]
    caught = 1 - len(missed) / len(data["bad"])
    false = len(wrongly) / len(data["good"])
    print(f"{name}: caught {caught:.0%} of {len(data['bad'])}, wrongly rejected {false:.0%}")
    print("missed:", ascii(missed), "wrongly rejected:", ascii(wrongly))
    assert caught >= min_caught and false <= max_false


def test_a_claim_among_the_sentences_is_a_question(tmp_path: Path) -> None:
    """It counted as harmless until issue #186: only the engineer knows whether it is true."""
    (claim,) = json.loads(DATA.read_text(encoding="utf-8"))["first"]["claims"]
    draft = ReplyBench(tmp_path / "a").propose(claim).draft
    assert draft is not None and list(draft.doubts) == ["claimed_action"]
