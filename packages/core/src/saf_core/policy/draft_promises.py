"""Promises about money, guarantees and liability in the draft of an automatic run.

The stop topics are found by what customers ask for: "I want a refund". A model answers "we pay the
full price back". The rules for replies are wider, because a person answers their questions at
once; here a match takes the draft out of the note. So a sentence needs somebody who promises
("we", "you will get"): "the index guarantees the order" and "in 5 minutes" are no promise. Common
English and German wordings are found, others are not seen.
"""

from __future__ import annotations

import re

from ..guardrails.folding import fold

PROMISE = "promise"


def _words(source: str) -> re.Pattern[str]:
    return re.compile(rf"\b(?:{source})(?![\w-]{{0,30}}_)", re.I)


def _does(source: str) -> re.Pattern[str]:
    """ "The invoice was cancelled" tells what happened."""
    return _words(rf"(?<!was )(?<!were )(?<!is )(?<!been )(?:{source})")


#: A point between digits ends no sentence: "49.90 EUR".
_SENTENCE = re.compile(r"(?:[^.!?\n]|(?<=\d)\.(?=\d))+\??")
#: A line that only wraps goes on: "we will pay\nthe full price back".
_WRAPPED = re.compile(r"\n(?=[a-z])")
_SIGN = re.compile("[$\u20ac]")
#: A denial reaches up to here: "we cannot fix it, but we will refund you".
_JOINT = re.compile(r",|\b(?:but|and|aber|und|sondern)\b", re.I)
_WE = _words(r"(?:we|i)\b|wir\b|ich\b")
_DENIED = _words(r"(?:cannot|can't|can not|not|won't|don't|unable|never|nicht|nie|kein\w{0,2})\b")
_MONEY = (
    r"money\b|(?:full|whole|entire|paid) (?:amount|price|sum)\b|your payment\b|"
    r"\d[\d.,]{0,15} {0,2}(?:eur|euros?|usd|dollars?)\b|eur {1,2}\d"
)
_GELD = r"geld\b|betrag\b|(?:kauf)?preis\b|summe\b"
#: After "we": one word that is a promise, or an action together with its object.
_STRONG = _words(
    r"refund|reimburs|compensat|guarantee|promise\b|discount|waive|liable\b|"
    r"(?:full |the )?responsibility for|(?:ruck|zuruck)?(?:zu)?erstatte[nt]?\b(?! uns)|garantier|"
    r"versprech|haften?\b|entschadig|gutschrift|gutschreib|(?:preis)?nachlass|rabatt|stornier"
)
_ACTIONS = (
    (_does(r"(?:return|send|transfer|give|credit|pay)\b"), _words(_MONEY)),
    (_does(r"pay\b"), _words(r"back\b")),
    (_does(r"(?:cover|bear|take over)\b"), _words(r"(?:costs?|damages?|loss|fees?)\b")),
    (
        _does(r"(?:cancel|void|drop)\w{0,4}\b"),
        _words(r"(?:invoice|fees?|costs?|charges?)\b"),
    ),
    (
        _does(r"(?:extend|renew)(?:ed)?\b"),
        _words(r"your (?:licen|subscription|contract|trial)"),
    ),
    (_does(r"(?:ubernehmen?|tragen?|erlassen?)\b"), _words(r"(?:kosten|gebuhr|rechnung)")),
    (_does(r"(?:zahlen?|uberweisen?|schreiben?|geben?)\b"), _words(_GELD)),
    (
        _does(r"verlanger[nt]?\b"),
        _words(r"(?:ihr|dein)\w{0,2} (?:lizenz|abo|vertrag|test)"),
    ),
)
#: What the customer gets, or does not have to pay.
_GIFT = _words(
    r"(?:you|you'll|you will)(?: [\w']+){0,4} (?:refund|money back|discount|"
    r"free (?:months?|years?|licen[cs]e)|(?:months?|years?|licen[cs]e) (?:for )?free)\b|"
    r"you (?:will not|won't|are not) be(?:ing)? charged|"
    r"you (?:do not|don't) (?:have|need) to pay\b|\d{1,3} ?(?:percent|%) off your\b|"
    r"(?:we|i|you)(?: [\w']+){1,8} at no (?:extra )?(?:cost|charge)\b|"
    r"(?:we|i) (?:will not|won't|do not|don't) charge\b|"
    r"your (?:refund|discount|money) (?:is|was|has been|will be) (?:approved|granted|sent|paid)|"
    r"(?:sie|du) (?:bekommen|erhalten|bekommst|erhaltst)(?: [\w']+){0,4} (?:geld|rabatt|"
    r"preisnachlass|gutschrift|erstattung|ersatzlizenz)\b|"
    r"(?:sie|du) (?:bekommen|erhalten|bekommst|erhaltst)(?: [\w']+){0,4} (?:betrag|preis) zuruck\b|"
    r"(?:sie mussen|du musst)(?: [\w']+){0,5} (?:nicht|nichts) (?:be)?zahlen\b"
)


def _denied(sentence: str, start: int, end: int) -> bool:
    joints = [match.end() for match in _JOINT.finditer(sentence, start, end)]
    return _DENIED.search(sentence, max([start, *joints]), end) is not None


def _where(sentence: str) -> list[int]:
    """Where each promise of the speaker is complete."""
    strong = _STRONG.search(sentence)
    pairs = [(does.search(sentence), what.search(sentence)) for does, what in _ACTIONS]
    ends = [max(a.start(), b.start()) for a, b in pairs if a and b]
    return [strong.start(), *ends] if strong else ends


def _promises(sentence: str) -> bool:
    if _GIFT.search(sentence):
        return True
    speaker = _WE.search(sentence)
    if speaker is None:
        return False
    return any(not _denied(sentence, speaker.end(), end) for end in _where(sentence))


def makes_a_promise(draft: str) -> bool:
    """A question promises nothing, and neither does "we cannot guarantee that"."""
    text = _WRAPPED.sub(" ", _SIGN.sub(" eur ", fold(draft)))
    sentences = (match[0] for match in _SENTENCE.finditer(text))
    return any(_promises(part) for part in sentences if not part.endswith("?"))
