"""Labels of a web form inside a ticket text (issue #57, points 3 to 5).

A form arrives as "Label: value" lines; some helpdesks join the lines with spaces. Its labels are
the same in every ticket, so they say nothing about the problem: they must not fill the knowledge
query or make two tickets look alike. A form can also stand below the customer's own words.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

_LABEL_LINE = re.compile(r"^[ \t]{0,8}([^\W\d][^:\n]{0,60}):(?=[ \t\r]|$)", re.M)
#: The same in joined lines: a capitalised word, more words in lower case, a colon.
_LABEL_INLINE = re.compile(
    r"(?<![\w-])([A-Z][\w-]{0,30}+(?:,?[ ][a-z\d][\w-]{0,30}+){0,5}):(?=\s|$)"
)
#: Fewer different labels are ordinary text, such as "Error: connection refused".
_MIN_LINES, _MIN_INLINE = 3, 5
_MAX_LABEL_WORDS = 7
_MAX_PLAIN_VALUE = 3
#: Below the customer's own words such a value is no description of the problem either: "Windows
#: Server 2022 Datacenter Edition".
_MAX_VALUE_BELOW = 7
#: The usual first line of a form, or only a greeting. Another one counts as the customer's words.
_THE_FORM = r"(?:(?:a|the|our|your|web|website|contact|support|customer|request|online) ){0,3}form"
_MESSAGE = r"(?:ticket|request|message|submission|enquiry|inquiry|case|entry)"
_INTRODUCTION = re.compile(
    rf"(?:(?:you have |you've )?(?:received |got )?(?:an? )?(?:new|incoming) (?:\w{{1,20}} ){{0,2}}"
    rf"{_MESSAGE}(?: (?:(?:was |has been )?(?:created|sent|submitted|received) )?"
    rf"(?:from|via|through|by|on|using) [^.!?]{{1,60}})?|"
    rf"(?:this |the following )?{_MESSAGE} (?:(?:was|has been) )?"
    rf"(?:created|sent|submitted|received) (?:from|via|through|by|using) {_THE_FORM}|"
    rf"{_THE_FORM}(?: (?:submission|entry|details|data|request))?|"
    r"(?:hi|hello|dear|good (?:morning|day|afternoon|evening))(?: (?:support )?[\w.]{1,30})?"
    r")? ?[.:!,]?",
    re.I,
)


def _is_label(words: str) -> bool:
    """A few words, and no name of an error in a log ("ConnectException: timed out")."""
    error = words.lower().endswith(("error", "exception"))
    return not error and len(words.split()) <= _MAX_LABEL_WORDS


def _labels(text: str, pattern: re.Pattern[str], minimum: int) -> list[re.Match[str]]:
    found = [m for m in pattern.finditer(text) if _is_label(m.group(1))]
    return found if len({m.group(1).lower() for m in found}) >= minimum else []


def _form(text: str) -> list[re.Match[str]]:
    """The labels of a form in the text; empty when the text is not a form."""
    lines = _labels(text, _LABEL_LINE, _MIN_LINES)
    return lines or _labels(text, _LABEL_INLINE, _MIN_INLINE)


def _end_block(text: str) -> list[re.Match[str]]:
    """The labels of a short form at the end of a text: no value describes a problem."""
    found = [m for m in _LABEL_INLINE.finditer(text) if _is_label(m.group(1))]
    block: list[re.Match[str]] = []
    end = len(text)
    for label in reversed(found):
        if len(text[label.end() : end].split()) > _MAX_VALUE_BELOW:
            break
        block.insert(0, label)
        end = label.start()
    return block if len({m.group(1).lower() for m in block}) >= _MIN_LINES else []


def _values(text: str, labels: list[re.Match[str]]) -> Iterator[str]:
    starts = [label.start() for label in labels]
    for label, end in zip(labels, [*starts[1:], len(text)], strict=False):
        yield text[label.end() : end].strip()


def _long_values(text: str, labels: list[re.Match[str]], most: int = _MAX_PLAIN_VALUE) -> list[str]:
    return [v for v in _values(text, labels) if len(v.split()) > most]


def _own_words(text: str, labels: list[re.Match[str]]) -> str:
    """What the customer wrote above the labels, unless it is the form's own introduction."""
    own = text[: labels[0].start()].strip() if labels else text
    return "" if _INTRODUCTION.fullmatch(" ".join(own.split())) else own


def is_form(text: str) -> bool:
    """Whether the text is nothing but a form."""
    return not _own_words(text, _form(text) or _end_block(text))


def problem_text(text: str) -> str:
    """What a form says about the problem: its values of more than three words. The short ones
    (name, country, plan, "Linux") describe the customer and repeat in every form they send.
    The customer's own words above the labels count as well. A text that is no form, or that says
    nothing else, comes back whole."""
    labels = _form(text) or _end_block(text)
    if not labels:
        return text
    if own := _own_words(text, labels):
        values = _long_values(text, labels)
        if len(own.split()) > sum(len(v.split()) for v in values):  # else the form has the problem
            values = _long_values(text, labels, _MAX_VALUE_BELOW)
        return "\n".join([own, *values])
    return "\n".join(_long_values(text, labels)) or text


def without_labels(text: str) -> str:
    """The text without the labels of a form."""
    labels = _form(text)
    if not labels:
        return text
    return "\n".join([text[: labels[0].start()], *_values(text, labels)])
