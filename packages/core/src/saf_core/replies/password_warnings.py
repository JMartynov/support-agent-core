"""Harmless sentences about passwords the reply rules must not refuse (issue #64): "do not send us
any passwords", "we never need them", "send the file again with the password removed".

A closed list. A warning can also hide a request ("not by email, use the chat"), so the sentences
are let through only when everything from the first sentence about login data on has a known form,
and nothing before it points ahead to the values. A false refusal costs a new wording.
"""

from __future__ import annotations

import re

from .allowed_wording import (
    NAMES_LOGIN_DATA,
    REQUESTS,
    SENTENCE,
    SPOKEN,
    after_explanation,
    is_ending,
    is_method_question,
)

_GREETING = r"(?:(?:hello|hi|dear)(?: [^\W\d_]{1,20})?, )?"
#: What stands before the known form stays in the text for the other checks.
_KEPT_GREETING = rf"(?P<kept>{_GREETING})"
_NO_NEED = r"we (?:never|do not|don't) need"
_WARNING = re.compile(
    rf"{_KEPT_GREETING}(?:"
    r"(?:please )?(?:do not|don't|never) (?:send|share|post|give|include)(?: us)? "
    r"(?:any |your )?passwords?(?: with us| to us)?"
    r"(?: for (?:the|your) (?:old |new )?(?:mailbox|account|database))?"
    rf"(?:, {_NO_NEED} (?:them|it))?"
    rf"|(?:{_NO_NEED}|we (?:will )?never ask for) (?:any |your )?passwords?"
    r"(?: and (?:we )?have not used the (?:connection )?string(?: to connect)?)?"
    r")[.!]",
    re.I,
)
_THING = r"(?:(?:connection )?string|(?:log |config(?:uration)? )?file|log|screenshot)"
#: "Send the file again with the password removed", and at most what we do next or a question about
#: the network.
_REDACTED = re.compile(
    rf"{_KEPT_GREETING}"
    r"(?:(?:after that|afterwards|then|once the password (?:is|has been) changed),? )?"
    r"(?:please |you can |feel free to )?(?:send|share|attach) (?:us )?"
    rf"(?:the|your) {_THING}(?: again)? "
    r"(?:with the password (?:removed|taken out)|without the password)"
    r"(?:,? and (?:we(?:'ll| will) (?:look at|check) the [^\W\d_]{1,20}"
    r"|tell us whether you (?:are on|use|are behind) an? (?:vpn|proxy|firewall)"
    r"(?: and whether [^\W\d_]{1,20} shows the same (?:error|message|timeout))?))?[.!]",
    re.I,
)
_OF_USER = r"(?: (?:of|for) (?:the|that|your) (?:database )?(?:user|account))?"
_VISIBLE = r"(?:in (?:plain|clear) text)"
_OPENING = (
    r"(?:before we (?:get|come) to the (?:error|timeout|problem|question|crash|export|import)|"
    r"first of all|one thing first)"
)
#: What may be said about a password that the customer sent by mistake.
_LEAKED = re.compile(
    rf"(?P<kept>{_GREETING}(?:{_OPENING}: )?)your (?:message|e-?mail|file) "
    r"(?:contains|contained|shows|showed) "
    rf"(?:the|your) password{_OF_USER} {_VISIBLE}\.",
    re.I,
)
_CHANGE = re.compile(
    rf"{_GREETING}(?:please )?change (?:the|that|your) password{_OF_USER}"
    r"(?: (?:now|right away|immediately|as soon as possible))?"
    rf"(?:: the (?:string|message|file|log) you sent contains it {_VISIBLE}"
    r"|, as it should be treated as exposed)?\.",
    re.I,
)
_CHANGES = re.compile(r"\bchang\w{1,3} (?:the|that|your) password\b", re.I)
_POINTS_AHEAD = re.compile(
    r"\b(?:them|th[eo]se|both|ones|which|each|either|everything|all of|following)\b", re.I
)
_EXCEPTION = re.compile(
    r"\b(?:yours|exceptions?|except|ignore|disregard|(?:not|n't) apply|unlike|belongs? in)\b", re.I
)
_HANDS_OVER = re.compile(
    r"\b(?:send|give|hand|write|tell|post|put|add|share|enter|reply)\b[^.!?]{0,60}\b(?:it|one)\b",
    re.I,
)


#: Words that English does not share with its neighbours; a rough test, as the word lists here know
#: English only.
_ENGLISH = re.compile(
    r"\b(?:the|this|that|these|those|you|your|we|our|with|from|have|has|are|not|and|of|it|thanks|"
    r"i'm|hello|please|sorry)\b",
    re.I,
)
_WORD = re.compile(r"[^\W\d_]+")
#: One word in this many must be a common English word.
_ENGLISH_SHARE = 8


def _is_english(text: str) -> bool:
    return len(_ENGLISH.findall(text)) * _ENGLISH_SHARE >= len(_WORD.findall(text))


def _is_warning(sentence: str) -> bool:
    return any(form.fullmatch(sentence) for form in (_WARNING, _REDACTED))


def _is_harmless(text: str) -> bool:
    doubtful = (NAMES_LOGIN_DATA, SPOKEN, REQUESTS, _POINTS_AHEAD, _HANDS_OVER, _EXCEPTION)
    return _is_english(text) and not any(p.search(text) for p in doubtful)


def _without_known_form(sentence: str) -> str:
    """What is left of a sentence without the warning or the notice of a leaked password."""
    matches = (form.fullmatch(sentence) for form in (_WARNING, _REDACTED, _LEAKED))
    return next((match["kept"].strip() for match in matches if match), sentence)


def _is_known(sentence: str) -> bool:
    """A sentence about login data that asks for nothing."""
    forms = (_WARNING, _REDACTED, _LEAKED, _CHANGE)
    return any(form.fullmatch(sentence) for form in forms) or is_method_question(sentence)


def _only_known_forms(text: str, start: int) -> bool:
    """Whether the text holds only known sentences and a signature from ``start`` on."""
    while not is_ending(text, start):
        match = SENTENCE.match(text, start)
        if not match or not _is_known(match.group(0).strip()):
            return False
        start = match.end()
        if is_method_question(match.group(0).strip()):
            start = after_explanation(text, start)
    return True


def request_for_the_new_value(plain: str) -> str:
    """A request after "change your password" may ask for the new one without naming it. Returns
    the words from the change to the last such request, or an empty text."""
    match = _CHANGES.search(plain)
    if not match:
        return ""
    later = [(m.end(), m.group(0).strip()) for m in SENTENCE.finditer(plain, match.end())]
    ends = [end for end, text in later if REQUESTS.search(text) and not _is_known(text)]
    return plain[match.start() : ends[-1]] if ends else ""


def without_password_warnings(plain: str) -> str:
    """The text (on one line) without its warnings, or unchanged when anything is doubtful.
    From the first known sentence on, nothing else may follow."""
    sentences = list(SENTENCE.finditer(plain))
    texts = [m.group(0).strip() for m in sentences]
    if not any(map(_is_warning, texts)):
        return plain
    first = next(i for i, text in enumerate(texts) if _is_known(text))
    if not all(map(_is_harmless, texts[:first])):
        return plain
    if not _only_known_forms(plain, sentences[first].start()):
        return plain
    return " ".join(filter(None, map(_without_known_form, texts)))
