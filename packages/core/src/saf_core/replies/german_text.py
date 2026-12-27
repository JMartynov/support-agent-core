"""What the German wording rules share (issue #199): spellings, sentence parts and login data.

The rules read folded text, in which "ä" is "a", and people also write "ae" and "ss". A pattern is
written with its umlauts and "ß"; ``german`` makes it match every spelling.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from typing import NamedTuple

from ..guardrails.german_spelling import german

__all__ = [
    "GAP",
    "GERMAN_LOGIN_DATA",
    "LOGIN_DATA",
    "LONG_GAP",
    "PEOPLE",
    "SENTENCE",
    "WE",
    "YOU",
    "Found",
]
__all__ += ["after", "german", "matches", "one_line", "sentence_of"]


class Found(NamedTuple):
    """A rule and where in the text (on one line) it found something."""

    label: str
    start: int
    end: int


#: A full stop that ends no sentence: "z. B.", "ca.", "5. März", "Nr. 4".
_NO_END = re.compile(
    r"\b(?:z\. ?b|d\. ?h|u\. ?a|o\. ?ae?|i\. ?d\. ?r|bzw|ca|ggf|evtl|inkl|exkl|max|min|std|nr|usw|"
    r"etc|vgl|tel|\d{1,2}\. ?\d{1,2}|\d{1,2}(?=\. (?:jan|feb|ma|apr|jun|jul|aug|sep|okt|nov|"
    r"dez)))\.",
    re.I,
)


#: "8.0", "db.example", and a mark inside a quotation: "im Fenster „Netzwerk.“ die Firewall".
_INSIDE = re.compile(
    r"[.!?](?=[^\s.!?\"'\u2018-\u201f\u00bb)\]]|[\"'\u2018-\u201f\u00bb)\]]{1,2} (?-i:[a-z]))"
)
#: A word split at the end of a line, but not "Import- und Export".
_SPLIT_WORD = re.compile(r"(?<=\w)- (?!(?:und|oder|bzw|sowie|and|or)\b)([a-z]\w{0,30})")


def one_line(plain: str) -> str:
    """The text with the same length, without full stops that end no sentence, and with a word that
    was split at a line end in one piece."""
    read = _NO_END.sub(lambda m: m.group().replace(".", "\u00b7"), plain)
    read = _INSIDE.sub("\u00b7", read)
    return _SPLIT_WORD.sub(lambda m: f"{m.group(1)}  ", read)


#: Anything up to the end of the sentence. German sentences put the verb last.
GAP = r"[^.!?\n]{0,90}?"
#: Between a verb and what it is about, with a clause in between.
LONG_GAP = r"[^.!?\n]{0,240}?"
#: The same with at least a word boundary at both ends.
SPAN = rf"\b{GAP}\b"
SENTENCE = re.compile(r"[^.!?]+[.!?]*")
PEOPLE = (
    r"(?:kolleg(?:e|en|in|innen)|teams?|[\w-]{0,20}team|[\w-]{0,20}abteilung(?:en)?|technikern?|"
    r"entwickler[ns]?|entwicklerin(?:nen)?|entwicklung|technik|ingenieuren?|spezialist(?:en|in)?|"
    r"expert(?:en?|in)|vorgesetzten?|administrator(?:en)?|second[ -]level|support|buchhaltung|"
    r"vertrieb|lieferanten?)"
)
#: "Wir", "eine Kollegin", "unser Netzwerkteam".
WE = (
    rf"(?:ich|wir|jemand|man|(?:unser|mein|ein|der|die|das)(?:e[nmrs]?)? (?:[\w-]{{1,20}}+ "
    rf"){{0,2}}?{PEOPLE})"
)
YOU = r"(?:sie|du|ihr)"
_WORDS = r"(?:(?:paß|kenn)w(?:ort(?:e?s)?|örtern?))"
#: Words that only German has; "PIN: 471" and "token 401" are for the English rules.
GERMAN_LOGIN_DATA = (
    rf"(?:(?:[\w-]{{1,45}})?(?:{_WORDS}|zugangsdaten|anmeldedaten|login[- ]?daten|"
    r"(?:login|anmelde|zugangs)[- ]?informationen)|(?:(?:zugangs|"
    r"zugriffs|bestätigungs|sicherheits|einmal|verifizierungs|verifikations|aktivierungs|"
    r"freischalt|wiederherstellungs|anmelde)-?|(?:2fa|mfa|pin|login|sms)[ -])codes?|(?:api|"
    r"zugriffs|zugangs|lizenz|sicherheits|wiederherstellungs)[ -]?schlüsseln?|(?:private[nrs]?|"
    r"geheime[nrs]?) schlüsseln?)"
)
#: Not a bare "Login": in German that is the act of signing in.
LOGIN_DATA = (
    rf"(?:{GERMAN_LOGIN_DATA}|(?:[\w-]{{1,20}}-)?(?:passphrasen?|pins?|tans?|tokens?|secrets?|"
    r"passcodes?)|(?:[\w-]{1,20}-)?(?:passwords?|pw)|credentials|api[- ]?keys?)"
)


def matches(label: str, rules: Collection[re.Pattern[str]], read: str) -> Iterator[Found]:
    for rule in rules:
        for match in rule.finditer(read):
            yield Found(label, *match.span())


#: No more of an endless sentence is read around a finding: the time must grow with the text only.
_NEAR = 400
#: A line break is left only where it ends a sentence, see ``line_ends``.
_ENDS = ".!?\n"


def sentence_of(read: str, start: int, end: int) -> tuple[int, int]:
    """Where the sentence with ``read[start:end]`` begins and ends (its mark included)."""
    lowest, highest = max(0, start - _NEAR), min(len(read), end + _NEAR)
    first = max((read.rfind(mark, lowest, start) for mark in _ENDS), default=-1)
    ends = [i for i in (read.find(mark, end, highest) for mark in _ENDS) if i >= 0]
    return max(lowest, first + 1), min(ends) + 1 if ends else highest


def after(read: str, last: int) -> str | None:
    """The sentence that begins at ``last``; None if its end is too far away to be read."""
    match = SENTENCE.match(read, last, last + _NEAR)
    if match is None:
        return ""
    return None if match.end() == last + _NEAR else match.group()
