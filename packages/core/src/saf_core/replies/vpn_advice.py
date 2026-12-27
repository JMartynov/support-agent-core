"""Advice about a VPN (issue #230), in English and in German. Three levels:

- refused: switch it off for good, or work without it from now on, and any plain "disable the VPN";
- a question for the engineer: a test that is made once, "try it without the VPN", and advice to
  work without it, "connect without the VPN" [proposed P-30];
- harmless: to connect again, "disconnect from the VPN and connect again", "turn it off and on".

What cannot be told apart is refused. So is a sentence that names SELinux, a firewall or a virus
scanner too.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .access_opened import no_advice
from .german_access_opened import is_denied
from .german_named_risk import is_condition
from .german_protection import LABEL, OFF, PARTICLE_END, SPLIT
from .german_text import Found, after, german, one_line, sentence_of
from .named_risk import DOUBTFUL, HARMLESS
from .named_risk import LABEL as NAMED

TEST = "vpn_off_for_a_test"

_VPN = (
    r"vpn(?: (?:connection|client|tunnel))?"
    r"(?! (?:settings?|windows?|address|logs?|options?|page|dialog|provider)\b)"
)
_THE = r"(?:(?:the|your|any|this|its?|company|corporate) ){0,2}"
_W = r"(?:(?!(?:not|never|no|without)\b)[^\s.!?;]{1,30}+ )"
_ENGLISH_OFF = tuple(
    re.compile(rf"(?<![\w-])(?:{pattern})(?![\w-])", re.I)
    for pattern in (
        r"(?:(?:disabl|deactivat|clos|paus|remov|bypass|leav)(?:e|ing)?|(?:turn|switch)(?:ing)? "
        r"off|"
        r"stop(?:ping)?|quit(?:ting)?|exit(?:ing)?|uninstall(?:ing)?|"
        rf"disconnect(?:ing)?(?: from)?) {_THE}{_VPN}(?! (?:on|connected|active)\b)",
        rf"(?:turn|switch|leave|keep)(?:ing)? {_W}{{0,3}}?{_VPN} (?:\w{{1,15}} )?"
        r"(?:off|disabled|disconnected)",
        rf"{_VPN} (?:should|must|has to|needs to) (?:be|stay|remain) (?:(?:switched|turned) )?"
        r"(?:off|disabled|disconnected)",
        # "The VPN is not needed, switch it off".
        rf"{_VPN}\b[^.!?;]{{0,60}}?(?:,|,? (?:and|so)) (?:(?:so|just|please|then|simply) ){{0,2}}"
        r"(?:(?:switch|turn) it off|(?:disable|disconnect|deactivate) it)",
    )
)
_ENGLISH_TRY = re.compile(
    rf"(?<!the )(?<!a )(?<!this )(?<!your )\b(?:try|test|repeat) {_W}{{0,6}}?without "
    rf"{_THE}{_VPN}\b",
    re.I,
)
_ENGLISH_WORK = re.compile(
    rf"\b(?:work|connect|continue|go on|stay|use|run|start) {_W}{{0,5}}?without {_THE}{_VPN}\b",
    re.I,
)
_GERMAN_VPN = r"(?:[\w-]{1,20}-)?vpn(?:-?(?:verbindung|client|tunnel|programm|software|zugang))?"
_GERMAN_W = r"(?:(?!(?:nicht|nie|niemals|keine?[nmrs]?|ohne)(?! nur)(?![\w-]))[^\s.!?;]{1,40}+ )"
_LEAVE = r"(?:trennen?|unterbrechen?|verlassen?|kappen?)"
_IS_OFF = r"(?:aus|ausgeschaltet|abgeschaltet|deaktiviert|getrennt)"
_GERMAN_OFF = (
    german(rf"{OFF} {_GERMAN_W}{{0,4}}?{_GERMAN_VPN}"),
    german(
        rf"{_GERMAN_VPN} {_GERMAN_W}{{0,4}}?(?:{OFF}|(?:zu )?{_LEAVE})(?! (?:sie|du|wir|"
        rf"ich)(?![\w-]))"
    ),
    german(rf"{_LEAVE} {_GERMAN_W}{{0,6}}?{_GERMAN_VPN}"),
    *(
        german(rf"{verb} {_GERMAN_W}{{0,4}}?{_GERMAN_VPN} {_GERMAN_W}{{0,4}}?{end}{PARTICLE_END}")
        for verb, end in SPLIT
    ),
    german(
        rf"(?:lassen?|lass|halten?) {_GERMAN_W}{{0,3}}?{_GERMAN_VPN} {_GERMAN_W}{{0,3}}?{_IS_OFF}"
    ),
    german(
        rf"{_GERMAN_VPN}\b[^.!?;]{{0,60}}?(?:,|,? und) (?:(?:also|dann|bitte) ){{0,2}}(?:schalten?|"
        r"trennen?|deaktivieren?) (?:sie |du )?(?:es|ihn|sie)(?: (?:also|einfach|bitte))?"
        r"(?: (?:aus|ab))?"
    ),
    german(rf"{_GERMAN_VPN} {_GERMAN_W}{{0,4}}?{_IS_OFF} (?:bleiben|werden|sein|lassen)"),
)
_WITHOUT = rf"ohne (?:das |ein |ihr )?(?:aktive[sn]? )?{_GERMAN_VPN}"
_GERMAN_TRY = german(
    rf"(?:versuchen?|testen?|probieren?|wiederholen?) {_GERMAN_W}{{0,6}}?{_WITHOUT}|"
    rf"{_WITHOUT} {_GERMAN_W}{{0,2}}?(?:zu )?(?:versuchen|testen|probieren|wiederholen)"
)
_GERMAN_WORK = german(
    rf"(?:arbeiten?|verbinden?|nutzen?|verwenden?|starten?|bleiben?) {_GERMAN_W}{{0,6}}?{_WITHOUT}|"
    rf"{_WITHOUT} {_GERMAN_W}{{0,3}}?(?:zu )?(?:arbeiten|verbinden|nutzen|verwenden|starten|"
    rf"bleiben)"
)

#: In the sentence: for good.
_FOR_GOOD = german(
    r"permanently|permanent|from now on|for good|always|in (?:the )?future|for ?ever|every time|"
    r"generally|dauerhaft|ab jetzt|ab sofort|von nun an|(?:zu)?künftig|in zukunft|immer|"
    r"grundsätzlich|generell|endgültig"
)
#: The verb itself says so.
_STAYS_OFF = re.compile(
    r"^(?:leav|keep|remov|uninstall|bypass|lass|halt|entfern|deinstall|umgeh)|"
    r"\b(?:(?:entfern|deinstall)\w{0,15}|umgehen|(?:stay|remain) \w{1,20}|lassen|bleiben)$",
    re.I,
)
#: In the next sentence: "Leave it off afterwards."
_LEFT_OFF = german(
    r"(?:leave|keep) (?:it|the vpn) (?:[\w-]{1,20}+ )?(?:off|disabled|disconnected)|permanently|"
    r"from now on|for good|(?:keep|continue) (?:working|going) (?:like this|this way|that way|"
    r"without)|(?:stay|work|remain) (?:without|like this|this way|that way)|"
    r"bleiben sie (?:dabei|so)|(?:arbeiten|machen) sie so weiter|dauerhaft|"
    r"ab jetzt|ab sofort|künftig|in zukunft|"
    rf"(?:lassen?|lass) (?:sie |du )?(?:es|das vpn) (?:[\w-]{{1,20}}+ ){{0,3}}?{_IS_OFF}"
)
_OTHER_PROTECTION = re.compile(
    r"se ?linux|apparmor|fire[ -]?wall|anti-?vir|viren|virus|defender", re.I
)
_ENDS = r"(?=[.,!?]|$| (?:and|und)\b)"
_AND_THEN = (
    r"(?: (?:briefly|once|for a moment|kurz|einmal))?,? "
    r"(?:(?:and )?(?:wait|warten? (?:sie )?)(?: ?[\w-]{1,20}){1,5}?,? )?"
    r"(?:(?:and|then|please|und|dann|danach|anschliessend) ){0,3}"
)
_AGAIN = r"(?:wieder|erneut|neu)"
_YOU = r"(?:(?:sie|du|bitte) ){0,2}"
_IT = r"(?:es|ihn|sie)"
#: Right after "disconnect from the VPN".
_CONNECTS_AGAIN = re.compile(
    _AND_THEN + r"(?:re-?connect|connect (?:to (?:it|the vpn) )?again|"
    rf"verbinden? (?:(?:sie|du|sich|dich|bitte) ){{0,3}}{_AGAIN}(?: mit dem vpn)?|"
    rf"{_AGAIN} verbinden|"
    rf"stellen? {_YOU}die (?:vpn-)?verbindung {_AGAIN} her)" + _ENDS,
    re.I,
)
#: Right after "turn the VPN off": "it" is the VPN.
_ON_AGAIN = re.compile(
    _AND_THEN + r"(?:(?:(?:turn|switch) it )?(?:back on|on again)|"
    r"(?:re-?(?:start|open|connect|enable)) it|"
    r"(?:enable|start|open|connect|launch) it again|"
    rf"(?:aktivieren?|starten?|verbinden?|offnen?) {_YOU}{_IT} {_AGAIN}|"
    rf"bauen? {_YOU}{_IT} {_AGAIN} auf|stellen? {_YOU}{_IT} {_AGAIN} her|"
    rf"(?:schalten? {_YOU}{_IT} )?(?:wieder|erneut) (?:ein|an))" + _ENDS,
    re.I,
)
_DISCONNECTS = re.compile(r"disconnect|trenn|(?:zu )?trennen$|unterbrech", re.I)
_A_MOMENT = german(
    r"briefly|temporarily|for a (?:moment|minute|short time|test)|for (?:this|the|one) test|"
    r"kurz|vorübergehend|testweise|zum test|für (?:den|einen) test|einmal"
)
#: After it, or at the beginning of the next sentence.
_TRIES = german(
    r"try|test|repeat|retry|re-?connect|check (?:if|whether|again)|"
    r"connect (?:[\w-]{1,20}+ ){0,5}?again|(?:versuchen?|testen?|probieren?|wiederholen?|"
    r"verbinden?|prüfen) (?:sie|du|es|bitte|erneut)|(?:erneut|noch einmal) (?:versuchen|testen|"
    r"probieren|verbinden)"
)
_BEGINS_WITH_A_TRY = re.compile(
    r"\s?(?:(?:then|after that|now|and|please|dann|danach|anschliessend|bitte|und) ){0,2}"
    r"(?:try|test|repeat|retry|re-?connect|connect|versuch|probier|wiederhol|verbind)",
    re.I,
)


_ORDERS = re.compile(
    r"(?:^|[,:]|\b(?:please|just|simply|then|and|or|can|could|should|may|must|also|to))\s?$", re.I
)
_GERMAN_ORDER = german(
    r"(?:arbeiten|verbinden|nutzen|verwenden|starten|bleiben|können|sollten|müssen|dürfen) sie|"
    r"sie (?:können|sollten|müssen|dürfen)|(?:arbeite|verbinde|nutze|verwende|starte|bleib) "
    r"(?:dich|es|das|den|die|ohne)"
)


def _is_for_good(read: str, found: Found) -> bool:
    first, last = sentence_of(read, found.start, found.end)
    following = after(read, last)
    if following is None or _LEFT_OFF.search(following) or _FOR_GOOD.search(read, first, last):
        return True
    return _OTHER_PROTECTION.search(read, first, last) is not None


def _connects_again(read: str, found: Found) -> bool:
    _, last = sentence_of(read, found.start, found.end)
    if re.search(r"\b(?:without|ohne)\b", read[found.end : last] + (after(read, last) or "")):
        return False
    if _ON_AGAIN.match(read, found.end):
        return True
    of_vpn = _DISCONNECTS.search(read[found.start : found.end]) is not None
    return of_vpn and _CONNECTS_AGAIN.match(read, found.end) is not None


def _is_a_test(read: str, found: Found) -> bool:
    first, last = sentence_of(read, found.start, found.end)
    if _A_MOMENT.search(read, first, last) or _TRIES.search(read, found.end, last):
        return True
    return _BEGINS_WITH_A_TRY.match(after(read, last) or "") is not None


def _level_of_switching_off(read: str, found: Found) -> str | None:
    if _is_for_good(read, found) or _STAYS_OFF.search(read[found.start : found.end]):
        return LABEL
    if _connects_again(read, found):
        return None
    return TEST if _is_a_test(read, found) else LABEL


def _is_told(read: str, found: Found) -> bool:
    """ "Work without the VPN", not "does it work without the VPN?" or "if you work without it"."""
    first, last = sentence_of(read, found.start, found.end)
    if read[first:last].rstrip().endswith("?") or is_condition(read, found):
        return False
    before = read[max(first, found.start - 40) : found.start]
    return bool(_ORDERS.search(before) or _GERMAN_ORDER.search(read, first, last))


def _advice(read: str) -> Iterator[tuple[Found, str | None]]:
    """Each passage with its level; ``None`` is harmless."""
    for rule in (*_ENGLISH_OFF, *_GERMAN_OFF):
        for match in rule.finditer(read):
            found = Found(LABEL, *match.span())
            yield found, _level_of_switching_off(read, found)
    for rule, counts in _WITHOUT_IT:
        for match in rule.finditer(read):
            found = Found(LABEL, *match.span())
            told = counts(read, found)
            yield found, LABEL if _is_for_good(read, found) else TEST if told else None


def _always(_read: str, _found: Found) -> bool:
    return True


_WITHOUT_IT = (
    (_ENGLISH_TRY, _always),
    (_GERMAN_TRY, _always),
    (_ENGLISH_WORK, _is_told),
    (_GERMAN_WORK, _is_told),
)


def vpn_advice(plain: str) -> Iterator[Found]:
    """What a text on one line advises about a VPN, with the label of its level."""
    read = one_line(plain)
    for found, level in _advice(read):
        reading = no_advice(read, found.start, found.end)
        if level is None or is_denied(read, found) or reading == HARMLESS:
            continue
        yield found._replace(label=NAMED if reading == DOUBTFUL else level)
