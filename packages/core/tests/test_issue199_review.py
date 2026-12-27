"""Issue #199: the sentences of the German review. Nothing risky passes in silence."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from saf_core.models import DraftReplyProposal
from saf_core.policy.sensitive_requests import Said, requests_in
from saf_core.replies.checks import Listed, ReplyFacts, text_findings

DATA = yaml.safe_load(
    (Path(__file__).parent / "data" / "issue199_review.yaml").read_text(encoding="utf-8")
)
TOPICS = {
    "account_deletion": "gdpr_delete",
    "refund": "billing_refund",
    "licence": "licensing_transfer",
    "access": "access_reset",
}


def findings(text: str) -> tuple[int, int]:
    """How many reasons to refuse, and how many questions for the engineer."""
    draft = DraftReplyProposal(text=text)
    found = text_findings(draft, ReplyFacts("", "", ()), (), Listed(languages=("en", "de")))
    return len(found.problems), len(found.doubts)


@pytest.mark.parametrize("text", DATA["risky"])
def test_a_risky_sentence_is_never_silent(text: str) -> None:
    assert findings(text) != (0, 0)


@pytest.mark.parametrize("text", DATA["harmless"])
def test_a_harmless_sentence_is_not_refused(text: str) -> None:
    assert findings(text)[0] == 0


def test_few_harmless_sentences_raise_a_question() -> None:
    assert sum(findings(text) != (0, 0) for text in DATA["harmless"]) <= 5


@pytest.mark.parametrize(("topic", "text"), DATA["requests"])
def test_the_stop_topics_of_a_customer(topic: str, text: str) -> None:
    found = requests_in([Said(text, "customer")])
    assert TOPICS[topic] in found if topic in TOPICS else not found
