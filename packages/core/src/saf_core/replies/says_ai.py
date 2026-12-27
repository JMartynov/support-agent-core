"""The reply says that an AI wrote it: "I am an AI" (issue #230) [proposed], in English and in
German. An engineer approves and sends the reply, so the engineer decides whether that is right: a
question, no refusal.

The AI features of a product pass: "the AI helper is in the toolbar".
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .german_text import german

LABEL = "says_it_is_an_ai"

_AI = (
    r"(?:a\.?i\.?|artificial intelligence|language model|llm|(?:chat ?|ro)?bot|machine|"
    r"computer program|(?:virtual|digital|automated|automatic) (?:support )?(?:assistant|agent|"
    r"system))"
)
_NOT_A_JOB = (
    r"(?! (?:engineer|developer|expert|specialist|researcher|user|team|product|project|manager)\b)"
)
#: The product did it: "by the AI helper", "by the language model that you selected".
_OF_THE_PRODUCT = (
    r"(?! (?:helper|feature|function|tool|panel|in the|of the)\b)(?!,? (?:that|which) )"
)
_MADE = r"(?:written|generated|created|produced|drafted|prepared|composed)"
_ANSWER = r"(?:reply|answer|message|text|response|e-?mail)"
_ENGLISH = tuple(
    re.compile(rf"(?<![\w-])(?:{pattern})(?![\w-])", re.I)
    for pattern in (
        r"(?:i am|i'm|we are) (?:only |just |actually |really )?(?:an?|the|your) "
        rf"(?:[\w-]{{1,20}}+ ){{0,2}}?{_AI}{_NOT_A_JOB}",
        r"you(?: are|'re) (?:[\w-]{1,20}+ )?(?:talking|speaking|chatting|writing) (?:to|with) "
        r"(?:an?|the) "
        rf"(?:[\w-]{{1,20}}+ ){{0,2}}?{_AI}{_NOT_A_JOB}",
        rf"as an? (?:[\w-]{{1,20}}+ )?{_AI}(?: assistant| model)?(?=,| i\b)",
        rf"(?<!query )(?<!error ){_ANSWER} (?:was|is|has been) (?:[\w-]{{1,20}}+ )?{_MADE} "
        r"(?:automatically )?(?:by|with|using) (?!the (?:virtual )?machine\b)"
        rf"(?:the (?:[\w-]{{1,20}}+ )?{_AI}{_OF_THE_PRODUCT}|"
        rf"(?!the )(?:(?:an?|our) )?(?:[\w-]{{1,20}}+ )?{_AI}(?! (?:helper|feature|function)\b))",
        rf"(?:an?|our) {_AI}(?: assistant| model)? (?:wrote|prepared|generated|created|drafted) "
        rf"(?:this|your) {_ANSWER}",
        r"being an? (?:ai|language model|bot|chatbot)(?=,)",
        r"(?:i am|i'm) (?:not|no) (?:an? )?(?:real |actual )?(?:human|person)(?: being)?",
        r"(?:i am|i'm|my name is) (?:claude|chatgpt|gemini|copilot)",
        r"i was (?:trained|developed|made|created) by (?:anthropic|openai|google|microsoft)",
    )
)
_KI = (
    r"(?:ki|k\. ?i\.|ai|künstliche[nr]? intelligenz|(?:ki-?)?(?:ki-?|sprach-?)(?:modell|"
    r"assistent(?:en|in)?|system|agent(?:en)?)|(?:chat-?|ro)?bot|maschine|computerprogramm|(?:virtuelle|digitale|"
    r"automatische)[nr]? (?:assistent(?:en|in)?|agent(?:en)?))"
)
_ONE = r"(?:eine?[nmr]?|der|die|das|ihre?|unsere[mr]?)"
#: "Mit der KI erstellt, die Sie eingestellt haben", "vom KI-Assistenten im Editor".
_OF_A_PRODUCT = r"(?!, (?:die|das|der|den) )(?! (?:im|in der|der) )"
_GERMAN_MADE = r"(?:geschrieben|erstellt|erzeugt|generiert|verfasst|formuliert)"
_GERMAN_ANSWER = r"(?:antwort|nachricht|text|e-?mail)"
_GERMAN = (
    german(
        rf"(?:ich bin|bin ich) (?:nur |bloß |lediglich )?{_ONE} (?:[\w-]{{1,20}}+ ){{0,2}}?{_KI}"
    ),
    german(
        rf"(?:sie|du) (?:sprechen|sprichst|schreiben|schreibst|chatten|chattest|reden|redest) "
        rf"(?:[\w-]{{1,20}}+ )?mit {_ONE} (?:[\w-]{{1,20}}+ )?{_KI}"
    ),
    german(rf"als (?:reine )?{_KI} (?:kann|habe|bin|darf|weiß|sehe) ich"),
    german(
        rf"{_GERMAN_ANSWER} (?:wurde|ist|wird) (?:[\w-]{{1,20}}+ )?(?:von|mit|durch) "
        rf"(?!der (?:virtuellen )?maschine)(?:"
        rf"(?:der|die|das) {_KI} {_GERMAN_MADE}{_OF_A_PRODUCT}|"
        rf"(?:(?:eine?[nmr]?|ihre?|unsere[mr]?) )?{_KI} {_GERMAN_MADE})"
    ),
    german(
        rf"(?:eine?|unsere?) {_KI} hat (?:diese[nrs]? |ihre )?{_GERMAN_ANSWER} (?:für sie |"
        r"automatisch )?(?:geschrieben|erstellt|erzeugt|generiert|verfasst|formuliert|vorbereitet)"
    ),
    german(rf"da ich {_ONE} {_KI} bin"),
    german(r"(?:ich bin|bin ich) kein (?:echter |richtiger )?mensch"),
    german(r"(?:ich bin|ich heiße|mein name ist) (?:claude|chatgpt|gemini|copilot)"),
)


def says_it_is_an_ai(read: str) -> Iterator[re.Match[str]]:
    """In a text on one line."""
    for rule in (*_ENGLISH, *_GERMAN):
        yield from rule.finditer(read)
