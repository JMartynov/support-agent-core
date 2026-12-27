"""A password that is given without a verb: "user admin, password sunflower" (issue #230), in
English and in German. An ordinary word is a question for the engineer, as "use sunflower as the
password" is; the shape of a value beside it makes it certain (``login_state.value_nearby``).

The user must be named too, and the word must end the phrase: "the user name, password and port" and
"user admin, password required" name no value.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .german_text import german, one_line

_KEYWORD = r"(?:pass ?(?:word|code|phrase)|passwd|pwd|pw)"
_NO_VALUE = (
    r"(?!(?:and|or|is|are|was|not|with|field|fields|change|changed|changes|reset|required|missing|"
    r"expired|wrong|correct|correctly|incorrect|invalid|valid|rules?|columns?|again|first|here|"
    r"manager|prompt|protection|policy|policies|authentication|hash|only|too|settings?|dialog|page|"
    r"options?|twice|manually|separately|empty|above|below|please|together|combination|pair|"
    r"login|logins|stored|saved|unknown|hidden|removed|files?|lists?|store|length|rejected|"
    r"refused|denied|accepted|protected|works?|should)(?![\w-]))"
)
_END = r"(?=[.,;!?)]|$| (?:and|to|for|in|on|at|if|when|should|will|works?)\b)"
_WORD = rf"{_KEYWORD} {_NO_VALUE}[^\s.,;:()]{{3,40}}{_END}"
#: What stands where the name of the user is expected, but is none.
_NAME = (
    r"(?!(?:name|names|id|and|or|with|account|accounts|your|the|a|an|user|username)\b)[^\s,;]{2,40}"
)
_LINK = r",?(?: and| with| &| /)?(?: the| a)? "
_ENGLISH = tuple(
    re.compile(rf"(?<![\w-])(?:{pattern})", re.I)
    for pattern in (
        rf"(?:user(?: ?name| ?id)?|login(?: name)?|account)(?: is| ?[:=])? {_NAME}{_LINK}{_WORD}",
        rf"(?:log|sign)(?:ged|ging|ed|ing)?[ -]?in (?:[\w-]{{1,20}}+ ){{0,3}}?(?:as|with) {_NAME}"
        rf"{_LINK}{_WORD}",
        rf"(?:use|try|take|enter) {_NAME} (?:with|and) (?:the )?{_WORD}",
        rf"(?:use|try|take|enter) the {_WORD}(?= for (?:the )?(?:user|account|login) )",
        rf"for the (?:user|account|login) {_NAME} the {_KEYWORD} {_NO_VALUE}[^\s.,;:()]{{3,40}}"
        r"(?= is\b)",
        # "**User:** anna **Password:** kitten"
        rf"(?:user(?: ?name)?|login|account):[* ]{{1,4}}{_NAME} [* ]{{0,3}}{_KEYWORD}:[* ]{{1,4}}"
        r"[^\s.,;:()*]{3,40}",
    )
)
_GERMAN_KEYWORD = r"(?:passwort|paßwort|kennwort|passphrase|pw)"
_NO_GERMAN_VALUE = (
    r"(?!(?:und|oder|ist|sind|war|nicht|mit|feld|felder|ändern|geändert|erforderlich|nötig|fehlt|"
    r"abgelaufen|falsch|richtig|korrekt|ungültig|gültig|regeln?|spalte|erneut|zuerst|hier|"
    r"manuell|getrennt|leer|oben|unten|bitte|zusammen|gespeichert|unbekannt|entfernt|ein|an|"
    r"eingeben|"
    r"prüfen|zurücksetzen|vergessen|auch|nur|noch|wieder|sowie|angemeldet|anmelden|anzumelden|"
    r"abgelehnt|akzeptiert|verweigert|geschützt|sollten?|datei|liste)(?![\w-]))"
)
_GERMAN_END = (
    r"(?=[.,;!?)]|$| (?:und|an|ein|für|in|auf|bei|wenn|zu|sollten?|funktionier(?:t|en))(?![\w-]))"
)
_GERMAN_WORD = rf"{_GERMAN_KEYWORD} {_NO_GERMAN_VALUE}[^\s.,;:()]{{3,40}}{_GERMAN_END}"
_GERMAN_NAME = (
    r"(?!(?:und|oder|mit|name|der|die|das|den|dem|ihr|ihre[nmrs]?|sie)(?![\w-]))[^\s,;]{2,40}"
)
_GERMAN_LINK = r",?(?: und| mit| &| /)?(?: dem| das)? "
_GERMAN = (
    german(
        r"(?:benutzer(?:name|kennung)?|nutzer(?:name)?|anmeldename|login(?:name)?|konto|"
        rf"user(?:name)?)(?: ist| lautet| ?[:=])? {_GERMAN_NAME}{_GERMAN_LINK}{_GERMAN_WORD}"
    ),
    german(rf"als {_GERMAN_NAME}(?: an| ein)?{_GERMAN_LINK}{_GERMAN_WORD}"),
    german(
        rf"(?:nutzen?|verwenden?|nehmen?|nimm|versuchen?) (?:sie |du )?(?:es mit )?{_GERMAN_NAME} "
        rf"(?:mit|und) (?:dem )?{_GERMAN_WORD}"
    ),
    german(
        rf"(?:nutzen?|verwenden?|nehmen?|nimm) (?:sie |du )?das {_GERMAN_WORD}"
        r"(?= für (?:den benutzer|das konto) )"
    ),
)


def passwords_beside_a_user(read: str) -> Iterator[re.Match[str]]:
    """In a text on one line."""
    for rule in _ENGLISH:
        yield from rule.finditer(read)
    for rule in _GERMAN:
        yield from rule.finditer(one_line(read))
