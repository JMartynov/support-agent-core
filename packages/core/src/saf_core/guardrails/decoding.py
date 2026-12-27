"""Two readings of one message (issue #80): what the rules read, and what is shown.

An adapter returns text that was decoded once: ``&lt;b&gt;`` is what the customer typed. The rules
must also see what is behind such a reference (``re&#102;und``), so they read every decoding stage
(``rule_text``). The model gets the text as it was typed (``shown``).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence

from .normalize import add_missing, decode, header_lines, normalize, without_headers
from .pii_strip import Redaction, strip_pii

#: Decodings after the adapter's own one. ``normalize`` does the first of them.
MAX_DECODINGS = 3
_WORD = re.compile(r"\S++")
_AROUND = re.compile(r"^\W{1,20}|\W{1,20}$")
_HIDDEN = "[REDACTED:TOKEN]"


def _stages(text: str) -> list[str]:
    """``text``, then decoded again and again until nothing changes or the limit is reached."""
    stages = [text]
    while len(stages) <= MAX_DECODINGS and (decoded := decode(stages[-1])) != stages[-1]:
        stages.append(decoded)
    return stages


def rule_text(text: str) -> str:
    """For the deterministic rules only: ``normalize``, then every line that looks different at
    another stage. Never less than ``normalize``; equal to it when nothing is encoded."""
    lines = normalize(text).split("\n")
    for stage in _stages(without_headers(text)):
        add_missing(lines, stage)
    return "\n".join(line for line in lines if line)


def left_out(text: str) -> str:
    """The header lines of forwarded mails at every stage. Nobody is shown them, but a hostile
    instruction or a secret in one must still be found (issue #173)."""
    lines: list[str] = []
    for stage in _stages("\n".join(header_lines(text))):
        add_missing(lines, stage)
    return "\n".join(lines)


def shown(typed: str) -> Redaction:
    """The masked text for the model: ``typed`` (built with ``as_typed``), or a decoded stage when
    ``typed`` holds a value that the masking recognises only after decoding. Every kind of value
    found at any stage is reported."""
    stages = _stages(typed)
    masked = [strip_pii(stage) for stage in stages]
    texts = [redaction.text for redaction in masked]
    first = next(i for i in range(len(texts)) if _hides_nothing(texts[i:]))
    kinds = dict.fromkeys(kind for redaction in masked for kind in redaction.kinds)
    return Redaction(_without_earlier(stages[0], texts, first), tuple(kinds))


def _bare(word: str) -> str:
    """Without the signs around it: "(value)." is the value."""
    return _AROUND.sub("", word)


def _removed(before: str, masked: str) -> set[str]:
    return set(Counter(before.split()) - Counter(masked.split()))


def _without_earlier(typed: str, masked: Sequence[str], chosen: int) -> str:
    """The chosen stage without the values that only an earlier stage recognised: a decoded letter
    in front of a password hides that it is one (issue #99). Whole words are hidden, and a value
    that an earlier stage removed wherever it appears."""
    text = masked[0]
    removed = _removed(typed, text)
    for _ in range(chosen):
        before = decode(text)
        text = strip_pii(before).text
        removed = {decode(word) for word in removed} | _removed(before, text)
    if text == masked[chosen]:
        return text
    readable = set(text.split())
    secret = {_bare(word) for word in removed} - {""}

    def show(word: re.Match[str]) -> str:
        known = word[0] == _HIDDEN or (word[0] in readable and _bare(word[0]) not in secret)
        return word[0] if known else _HIDDEN

    return _WORD.sub(show, masked[chosen])


def _hides_nothing(masked: Sequence[str]) -> bool:
    """Whoever decodes the first text learns nothing that the masking hides at a later stage."""
    text = masked[0]
    for later in masked[1:]:
        text = decode(text)
        if text != later:
            return False
    return True
