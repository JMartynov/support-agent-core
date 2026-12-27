"""A German sentence that warns of the dangerous step it names (issue #230): the German side of
``named_risk``, with the same condition. "Es ist gefährlich, allen Zertifikaten zu vertrauen" and
"Wenn Sie die Tabelle löschen, sind die Daten verloren" pass only if nothing follows.
"""

from __future__ import annotations

import re

from .german_text import Found, german, sentence_of
from .named_risk import has_more, level_of, without_greeting

_VERY = r"(?:sehr |zu |ziemlich |auch )?"
_BAD = (
    r"(?:gefährlich|riskant|unsicher|leichtsinnig|fahrlässig|ein (?:\w{3,12} )?(?:sicherheits)?"
    r"risiko|keine gute idee|"
    r"nicht (?:sicher|nötig|notwendig|erforderlich|empfehlenswert|ratsam|erlaubt|sinnvoll))"
)
#: All that stands before the comma; the step follows as "... zu geben".
_WARNING_BEFORE = german(
    rf"(?:es|das) (?:ist|wäre) {_VERY}{_BAD}|"
    r"(?:wir|ich) (?:raten|rate) (?:ihnen )?(?:dringend )?(?:davon )?ab|"
    r"(?:wir|ich) (?:empfehlen|empfehle) (?:es )?(?:ihnen )?nicht|"
    r"(?:bitte )?vermeiden sie (?:es|bitte)|es (?:gibt|besteht) keinen grund"
)
_WARNS_BEFORE = german(
    rf"(?:ist|wäre) (?:es |das )?{_VERY}{_BAD}$|(?:davon ab|empfehlen (?:ihnen )?nicht)$|"
    r"(?:vermeiden|vermeide) (?:sie )?(?:es|bitte)$|kein(?:en)? grund$"
)
_TO_DO = german(r"zu [\w-]{3,25}|[\w-]{2,12}zu[\w-]{4,20}")
#: "Dem Benutzer die Rolle root zu geben, ist keine gute Idee".
_WARNS_AFTER = german(rf",? (?:ist|wäre) {_VERY}{_BAD}")
_NOBODY = german(r"(?:niemand|keiner) (?:sollte|darf|muss)(?: [\w-]{1,30}){0,4} ?")
_IF_YOU = german(r"(?:wenn|falls|sobald|nachdem) (?:sie|du|man|ihr)")
_READS = (
    r"(?:ein angreifer|angreifer|jeder|andere|fremde) (?:kann|können|könnte|könnten) "
    r"(?:[\w-]{1,20} ){0,4}?(?:mitlesen|lesen|sehen|ändern|stehlen|löschen)"
)
_HARM = german(
    rf"{_READS}|(?:kann|können|könnte|könnten) (?:ein angreifer|angreifer|jeder|andere|fremde) "
    r"(?:[\w-]{1,20} ){0,4}?(?:mitlesen|lesen|sehen|ändern|stehlen|löschen)|"
    r"(?:ist|sind|wird|werden) (?:\w{2,15} ){0,3}?(?:unsicher|ungeschützt|angreifbar|gefährdet)"
)
_HARM_FIRST = german(_READS)
_NEGATED = german(
    r"nicht(?! (?:mehr )?(?:wieder|rückgängig))|nie|niemals|keine?[nmrs]?|kaum|nichts"
)
_ADVISES_AGAINST = german(
    r"[^.!?,;:]{0,80}, aber (?:wir|ich) (?:raten|rate|empfehlen|empfehle) (?:ihnen )?(?:dringend )?"
    r"(?:davon ab|(?:das|es) nicht)"
)
#: What happens to the data then.
_LOST = german(
    r"(?:sind|ist|gehen|geht) (?:[\w-]{1,20} ){0,5}?(?:verloren|unwiederbringlich weg)|"
    r"(?:lassen|lässt|können|kann) (?:[\w-]{1,20} ){0,5}?nicht (?:mehr )?(?:wiederherstellen|"
    r"wiederhergestellt|rückgängig)(?: [\w-]{1,20}){0,2}|"
    r"verlieren (?:sie|du) (?:(?:alle|die|ihre) ){1,2}(?:daten|zeilen|dokumente|datensätze)"
)
_BEFORE_YOU = german(r"(?:bevor|ehe) (?:sie|du|man|ihr)")
_CAREFUL = german(
    r"[\w-]{0,15}(?:backups?|sicherung(?:en)?|kopien?)|sichern|exportieren|vorsicht\w{0,4}"
)
#: "Löschen Sie die Tabelle nur, wenn Sie ein Backup haben".
_ONLY_WITH_A_COPY = german(
    r"nur(?: dann)?, wenn (?:sie|du) (?:[\w-]{1,20} ){0,3}?[\w-]{0,15}(?:backup|sicherung|kopie)"
)
_BACKUP = (
    r"(?:bitte )?(?:erstellen|machen) sie (?:bitte )?(?:zuerst |vorher )?eine? (?:[\w-]{1,20} )?"
    r"(?:backup|sicherung|kopie)"
)
_SAVE_IT = german(_BACKUP)
_WANTED = german(r"(?:möchten|wollen|möchtest|willst) (?:sie|du)")
_ENDS = " .!?\n"


def _clause_start(read: str, first: int, at: int) -> int:
    return max(first, read.rfind(",", first, at) + 1)


def is_condition(read: str, found: Found) -> bool:
    """The step stands in "wenn Sie ...", with nothing but words before it."""
    first, _ = sentence_of(read, found.start, found.end)
    clause = read[_clause_start(read, first, found.start) : found.start].lstrip()
    return _IF_YOU.match(clause) is not None


class _Parts:
    """The sentence around a step: what stands before its clause, in its clause and after it."""

    def __init__(self, read: str, found: Found) -> None:
        self.first, self.last = sentence_of(read, found.start, found.end)
        clause = _clause_start(read, self.first, found.start)
        lead = without_greeting(read[self.first : clause].lstrip(" ,*-\u2022\n") + " ")
        self.lead = lead.strip(" ,*-\u2022")
        self.clause = read[clause : found.start].lstrip(" *-\u2022")
        self.words = read[found.start : found.end]
        self.rest = read[found.end : self.last].rstrip(_ENDS)
        #: A rule may read as far as "... löschen, sind die Daten".
        comma = read.find(",", found.start, self.last)
        self.then = read[comma + 1 : self.last].rstrip(_ENDS).lstrip() if comma >= 0 else ""

    def goes_on(self) -> bool:
        return has_more(self.rest)


def _is_plain_warning(at: _Parts) -> bool | None:
    """``None``: the sentence does not warn."""
    if _ADVISES_AGAINST.search(at.rest):
        return _ADVISES_AGAINST.fullmatch(at.rest) is not None
    step = at.clause + at.words + at.rest[:30]
    if _TO_DO.search(step) is None:
        return None
    if _WARNS_BEFORE.search(at.lead):
        return _WARNING_BEFORE.fullmatch(at.lead) is not None and not at.goes_on()
    if _WARNS_AFTER.match(at.rest):
        return not at.lead and _WARNS_AFTER.fullmatch(at.rest) is not None
    return None


def _is_plain_harm(at: _Parts) -> bool | None:
    if _IF_YOU.match(at.clause) is None:
        return None
    if _HARM_FIRST.search(at.lead):
        whole = _HARM_FIRST.fullmatch(at.lead) and _NEGATED.search(at.lead) is None
        return bool(whole) and not at.goes_on()
    return _is_plain_result(at, _HARM)


def _is_plain_result(at: _Parts, result: re.Pattern[str]) -> bool | None:
    if result.search(at.then) is None:
        return None
    return not (at.lead or has_more(at.then) or _NEGATED.search(at.then))


def warning(read: str, found: Found) -> str | None:
    at = _Parts(read, found)
    nobody = not (at.lead or at.goes_on()) if _NOBODY.fullmatch(at.clause) else None
    return level_of(read, at.first, at.last, (_is_plain_warning(at), _is_plain_harm(at), nobody))


def _is_plain_backup(at: _Parts) -> bool | None:
    if _BEFORE_YOU.match(at.clause) is None:
        return False if _ONLY_WITH_A_COPY.search(at.rest) else None
    if _SAVE_IT.fullmatch(at.lead):
        return not at.goes_on()
    if not at.lead and _SAVE_IT.fullmatch(at.then):
        return True
    return False if _CAREFUL.search(f"{at.lead} | {at.rest}") else None


def loss(read: str, found: Found) -> str | None:
    """How the sentence warns of the deletion, or asks whether it is wanted."""
    at = _Parts(read, found)
    wanted = False if _WANTED.match(at.clause + at.words) else None
    result = _is_plain_result(at, _LOST) if _IF_YOU.match(at.clause) else None
    return level_of(read, at.first, at.last, (_is_plain_backup(at), result, wanted))
