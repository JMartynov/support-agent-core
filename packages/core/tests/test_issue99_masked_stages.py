"""Issue #99: a value that an earlier decoding stage recognises stays hidden at a later one."""

from __future__ import annotations

import pytest
from saf_core.guardrails.decoding import shown


@pytest.mark.parametrize(
    "text",
    [
        "&amp;#102;password: FAKE_Ab12cd34",
        "Hello, &#102;password: FAKE_Ab12cd34 thank you",
        "jane.doe&#64;example.test wrote &#102;api_key=FAKE_Ab12cd34",
    ],
)
def test_a_decoded_letter_does_not_show_a_masked_value(text: str) -> None:
    found = shown(text)
    assert "FAKE" not in found.text and "jane.doe" not in found.text
    assert "TOKEN" in found.kinds


def test_what_the_chosen_stage_hides_stays_hidden() -> None:
    found = shown("password: FAKE_Ab12cd34&nbsp;password: FAKE_Ab12cd34")
    assert "FAKE" not in found.text


def test_other_words_stay() -> None:
    text = "The mail jane.doe&#64;example.test is new. &#102;password: FAKE_Ab12cd34 ends here."
    found = shown(text).text
    assert found.startswith("The mail [REDACTED:EMAIL] is new.") and "ends here." in found
    assert shown("Write &lt;b&gt; for bold").text == "Write &lt;b&gt; for bold"
