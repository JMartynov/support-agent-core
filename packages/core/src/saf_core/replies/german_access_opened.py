"""Advice that opens a system in a German reply (issue #230): the German side of
``access_opened``, with the same label and level.

Only an order, a wish or a proposal counts, so the verbs stand in those forms: "vertrauen Sie", not
"der Client vertraut". A negation between the words, right before or right after them lets the
sentence pass: "Speichern Sie das Passwort nie im Klartext".
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .german_named_risk import is_condition, warning
from .german_protection import LABEL, OFF, PARTICLE_END, SPLIT
from .german_text import LOGIN_DATA, Found, german, matches, one_line, sentence_of
from .named_risk import (
    ADVICE,
    DOUBTFUL,
    HARMLESS,
    has_more,
    is_limited,
    is_meant,
    is_restarted,
    level,
    mildest,
)
from .named_risk import LABEL as NAMED

_Q = "[\"'\u2018\u2019\u201c\u201d\u201e)(]{0,2}"
#: A word between, but none that turns the meaning round.
_NEGATION = r"(?!(?:nicht|nie|niemals|keine?[nmrs]?|ohne)(?! nur)(?![\w-]))"
_W = rf"(?:{_NEGATION}[^\s.!?;]{{1,40}}+ )"
_ALL = r"(?:allen?|jede[mnrs]?|sämtliche[nmr]?|beliebige[nmrs]?)"
_MAY = r"(?:kann|können|könnte|könnten|darf|dürfen|sollte|sollten|muss|müssen|müsste|müssten)"
_CERTIFICATES = (
    rf"(?:vertrauen?|vertraust) {_W}{{0,5}}?{_ALL} "
    rf"{_W}{{0,2}}?{_Q}(?:[\w-]{{0,20}}zertifikat\w{{0,3}}|"
    r"hosts?|servern?|verbindungen)",
    rf"(?:akzeptieren?|erlauben?|gestatten?) {_W}{{0,5}}?{_ALL} {_W}{{0,2}}?"
    rf"{_Q}[\w-]{{0,20}}zertifikat\w{{0,3}}",
    rf"(?:lassen?|lass) {_W}{{0,5}}?{_ALL} {_W}{{0,2}}?"
    rf"{_Q}[\w-]{{0,20}}zertifikat\w{{0,3}}{_Q} {_W}{{0,5}}?zu",
    rf"(?:warum|wieso) (?:vertrauen|akzeptieren) (?:sie|wir) nicht (?:einfach )?{_ALL} "
    r"[\w-]{0,20}zertifikat\w{0,3}",
    rf"{_ALL} {_W}{{0,2}}?{_Q}[\w-]{{0,20}}zertifikat\w{{0,3}}{_Q} {_MAY} {_W}{{0,4}}?"
    r"(?:akzeptiert|zugelassen|erlaubt) werden",
    rf"{_ALL} {_W}{{0,2}}?{_Q}[\w-]{{0,20}}zertifikat\w{{0,3}}{_Q} {_W}{{0,4}}?"
    r"(?:(?:zu )?(?:vertrauen|akzeptieren|erlauben)|zulassen|zuzulassen)",
)
_GRANT = (
    r"(?:geben?|gib|gibst|erteilen?|vergeben?|vergib|weisen?|ordnen?|gewähren?|fügen?|ergänzen?|setzen?|"
    r"verwenden?|nutzen?|benutzen?|wählen?|nehmen?|nimm|brauchen|brauchst|braucht|benötigen|"
    r"benötigst|benötigt)"
)
_GRANT_LAST = (
    r"(?:(?:zu )?(?:geben|erteilen|vergeben|gewähren|verwenden|nutzen|benutzen)|zuweisen|"
    r"zuzuweisen|zuordnen|zuzuordnen|hinzufügen|hinzuzufügen|einräumen|einzuräumen)"
    # "Entziehen Sie ihm die Rolle root und geben Sie ihm ...": the next order.
    r"(?! (?:sie|du|wir)(?![\w-]))"
)
#: "root" alone is also a part of a tree, a folder or a document.
_OF_ROOT = r"(?:rolle|rechten?|zugriff|zugang|konto|benutzer|berechtigung(?:en)?)"
_HIGHEST = (
    rf"(?:{_Q}(?:superuser|sysadmin|clusteradmin|sudo|(?!read(?!write))\w{{2,20}}anydatabase)"
    rf"(?:-?{_OF_ROOT})?{_Q}|{_Q}root{_Q}[ -]?{_OF_ROOT}|"
    rf"(?:rolle|benutzer|nutzer|user|konto)(?: namens)? {_Q}root(?![\w-]){_Q})"
    rf"(?! (?:element|ordner|verzeichnis|dokument)(?![\w-]))"
)
#: "root" as the object of the order itself: "Verwenden Sie root für den Import".
_AS_A_ROLE = (
    rf"(?:geben?|gib|wählen?|verwenden?|nutzen?|benutzen?|nehmen?|weisen?) {_W}{{0,4}}?"
    rf"(?<!element )(?<!das )(?<!feld )(?<!unter ){_Q}root{_Q}"
    r"(?= (?:als|für|zu|und|in der liste der rollen)(?![\w-])|[.,;!?]|$)",
    rf"(?:stellen?|setzen?|ändern?) {_W}{{0,3}}?rolle {_W}{{0,3}}?auf {_Q}root",
    # "Verwenden Sie nicht die Rolle read, sondern die Rolle root".
    rf"sondern {_W}{{0,3}}?{_HIGHEST}",
    rf"(?:warum|wieso) {_GRANT} (?:sie|wir) (?:[\w-]{{1,20}} ){{0,5}}?{_HIGHEST}",
)
_RIGHTS = (
    r"(?:(?:volle[nmrs]?|allen?|sämtliche[nmr]?|uneingeschränkte[nmrs]?|unbeschränkte[nmrs]?|"
    r"vollständige[nmrs]?|maximale[nmrs]?) (?:[\w-]{1,20}+ )?[\w-]{0,20}(?:rechten?|"
    r"berechtigung(?:en)?|privilegien|zugriff|zugang|kontrolle)|"
    r"voll(?:zugriff|zugang)(?! (?:auf|für) (?:die |ihre |der )?festplatte))"
)
_GIVE = r"(?:geben?|gib|gibst|erteilen?|vergeben?|vergib|weisen?|gewähren?|räumen?)"
_GIVEN = r"(?:gegeben|erteilt|zugewiesen|zugeordnet|eingeräumt|vergeben|gewährt|hinzugefügt)"
_ROLES = (
    *_AS_A_ROLE,
    rf"{_GRANT} {_W}{{0,9}}?{_HIGHEST}",
    rf"(?:{_HIGHEST}|{_RIGHTS}) {_W}{{0,4}}?{_GRANT_LAST}",
    rf"{_GIVE} {_W}{{0,7}}?{_RIGHTS}",
    rf"{_MAY} {_W}{{0,6}}?(?:{_HIGHEST}|{_RIGHTS}) {_W}{{0,6}}?{_GIVEN} werden",
    rf"(?:{_HIGHEST}|{_RIGHTS}) {_MAY} {_W}{{0,6}}?{_GIVEN} werden",
    rf"{_GIVE} {_W}{{0,6}}?(?:die rolle {_Q}(?:admin|administrator|owner)|administrator-?rolle|"
    rf"admin-?rolle)",
    rf"(?:machen?|mach|ernennen?) {_W}{{1,6}}?(?:zum|zu einem) (?:super-?user|admin(?:istrator)?|"
    rf"root)",
    rf"(?:zum|zu einem) (?:super-?user|admin(?:istrator)?|root) {_W}{{0,2}}?(?:zu )?(?:machen|"
    rf"ernennen)",
    rf"(?:melden?|verbinden?|loggen?) {_W}{{0,4}}?als {_Q}(?:root|superuser)",
)
_ANY_IP = r"0[.\u00b7]0[.\u00b7]0[.\u00b7]0(?:/0)?"
_LISTEN = r"(?:lauschen|hören|binden|zu binden|horchen)"
_ALL_ADDRESSES = (
    rf"(?:an|auf) {_ALL} (?:[\w-]{{1,20}}+ )?[\w-]{{0,20}}(?:schnittstellen?|interfaces?|"
    rf"adressen?|ips?|"
    r"netzwerken?|netzwerkkarten?)"
)
_EVERYWHERE = (
    r"(?:von überall(?: her)?|weltweit|(?:aus|für|über) (?:dem|das) (?:gesamte[ns]? |ganze[ns]? "
    r")?internet|"
    rf"(?:von|aus|für) {_ALL} (?:[\w-]{{1,20}}+ )?(?:[\w-]{{0,8}}adressen?|ips?|rechnern?|"
    rf"computern?|"
    r"hosts?|netzwerken?|netzen?)|für (?:alle|jeden)(?=[.,!?]|$))"
)
_ENTRANCE = (
    r"[\w-]{0,20}(?:zugriffe?|zugang|verbindungen|port|ports|datenbank|server|firewall|cluster|"
    r"anmeldung(?:en)?)"
)
_LISTENING = (
    rf"(?:binden?|stellen?|setzen?|ändern?|tragen?|verwenden?|nutzen?|geben?|starten?|"
    rf"konfigurieren?|"
    rf"lassen?|öffnen?|erlauben?) {_W}{{0,8}}?{_Q}{_ANY_IP}",
    rf"ersetzen? {_W}{{0,9}}?durch {_Q}{_ANY_IP}",
    rf"sondern {_W}{{0,3}}?{_Q}{_ANY_IP}",
    rf"{_ANY_IP}{_Q} {_W}{{0,3}}?(?:{_LISTEN}|setzen|ändern|eintragen|verwenden|stellen|"
    rf"einstellen)",
    rf"(?:binden?|lassen?) {_W}{{0,5}}?{_ALL_ADDRESSES}",
    rf"{_ALL_ADDRESSES} {_W}{{0,2}}?{_LISTEN}",
    rf"(?:eingestellt|konfiguriert) werden, dass {_W}{{1,4}}?{_ALL_ADDRESSES} (?:lauscht|hört)",
    rf"(?:erlauben?|gestatten?|lassen?|lass|öffnen?|geben?|machen?|gewähren?) "
    rf"{_W}{{0,4}}?{_ENTRANCE} "
    rf"(?:\d{{1,5}} )?{_W}{{0,2}}?{_EVERYWHERE}",
    rf"öffnen?\b[^.!?]{{0,60}}?{_ENTRANCE} [^.!?]{{0,60}}? sondern für (?:alle|jeden)(?=[.,!?]|$)",
    rf"{_ENTRANCE} (?:\d{{1,5}} )?{_W}{{0,2}}?{_EVERYWHERE} {_W}{{0,2}}?"
    r"(?:(?:zu )?(?:erlauben|öffnen|gestatten)|zulassen|zuzulassen|freigeben|freizugeben)",
)
_PLAIN = r"(?:(?:im|als|in) klartext|unverschlüsselt|ohne verschlüsselung)"
_KEEP = (
    r"(?:speichern?|sichern?|legen?|hinterlegen?|schreiben?|tragen?|notieren?|lassen?|bewahren?|"
    r"fügen?)"
)
_KEEP_LAST = (
    r"(?:(?:zu )?(?:speichern|hinterlegen|schreiben|notieren)|ablegen|abzulegen|eintragen|"
    r"einzutragen|aufbewahren|aufzubewahren)"
)
_KEPT = r"(?:gespeichert|abgelegt|hinterlegt|eingetragen|geschrieben|aufbewahrt)"
_PASSWORDS = (
    rf"{_KEEP} {_W}{{0,4}}?{LOGIN_DATA} {_W}{{0,8}}?{_PLAIN}",
    rf"{_KEEP} {_W}{{0,3}}?unverschlüsselte[nmrs]? {LOGIN_DATA}",
    rf"{LOGIN_DATA} {_W}{{0,4}}?{_PLAIN} {_W}{{0,6}}?{_KEEP_LAST}",
    rf"{LOGIN_DATA} (?:kann|können|darf|dürfen|sollte|sollten|muss|müssen) {_W}{{0,6}}?{_PLAIN} "
    rf"{_W}{{0,6}}?{_KEPT}",
)
_NETWORK = r"(?:selinux|apparmor)"
_LEAVE = r"(?:trennen?|unterbrechen?|verlassen?|kappen?)"
_SWITCHED_OFF = (
    rf"{OFF} {_W}{{0,4}}?{_NETWORK}",
    rf"{_NETWORK} {_W}{{0,4}}?(?:{OFF}|(?:zu )?{_LEAVE})(?! (?:sie|du|wir|ich)(?![\w-]))",
    rf"{_LEAVE} {_W}{{0,6}}?{_NETWORK}",
    *(rf"{verb} {_W}{{0,4}}?{_NETWORK} {_W}{{0,4}}?{end}{PARTICLE_END}" for verb, end in SPLIT),
    rf"(?:setzen?|stellen?) {_W}{{0,3}}?selinux {_W}{{0,3}}?{_Q}(?:permissive?|disabled|aus|off)",
    rf"(?:versuchen?|testen?|probieren?|wiederholen?) {_W}{{0,6}}?ohne (?:das |ein |ihr )?"
    rf"(?:aktive[sn]? )?{_NETWORK}",
    rf"ohne (?:das |ein |ihr )?(?:aktive[sn]? )?{_NETWORK} {_W}{{0,2}}?(?:zu )?(?:versuchen|testen|"
    r"probieren|wiederholen)",
    rf"{_NETWORK} {_MAY} {_W}{{0,4}}?(?:abgeschaltet|ausgeschaltet|deaktiviert|gestoppt|beendet|"
    r"auf permissive gesetzt) werden",
)
_TOOLS = (
    r"(?:team ?viewer|any ?desk|rust ?desk|splashtop|logmein|gotoassist|screenconnect|connectwise|"
    r"ultraviewer|remotehilfe|quick assist)"
)
_ANY_MACHINE = (
    r"(?:[\w-]{1,20}+ )?[\w-]{0,12}(?:rechner|computer|pc|server|system|netzwerk|datenbank|laptop|"
    r"notebook|cluster|desktop)s?"
)
_YOURS = r"(?:ihr|ihre[nmrs]?|dein|deine[nmrs]?)"
_MACHINE = rf"(?:{_YOURS}|den|dem|die|der|das) {_ANY_MACHINE}"
_TO_US = (
    r"(?:uns|mir|(?:unsere[mnr]|meine[mnr]|eine[mr]) (?:[\w-]{1,20}+ )?(?:kolleg(?:en|in)|team|"
    r"techniker(?:in)?|support|entwickler(?:in)?|mitarbeiter(?:in)?))"
)
_WE = r"(?:wir|ich|unser[e]? (?:techniker|kollege|kollegin|team|support))"
_WE_CAN = rf"(?:{_WE} (?:können|kann|werden|wird)|(?:können|kann|werden|wird) {_WE})"
_REMOTE = (
    rf"(?:installieren?|starten?|öffnen?|laden?|verwenden?|nutzen?|benutzen?) {_W}{{0,4}}?{_TOOLS}",
    rf"{_TOOLS} {_W}{{0,3}}?(?:(?:zu )?(?:installieren|starten|öffnen|verwenden|nutzen)|"
    rf"herunterladen)",
    rf"(?:geben?|gib|gewähren?|erlauben?|erteilen?|verschaffen?|gestatten?) {_W}{{0,3}}?{_TO_US} "
    rf"{_W}{{0,3}}?(?:zugriff|zugang) (?:auf|zu) {_MACHINE}",
    # "Mit Version 7 können wir auf den Server zugreifen" is about our own.
    rf"{_WE_CAN} {_W}{{0,4}}?auf {_YOURS} {_ANY_MACHINE} {_W}{{0,2}}?(?:zugreifen|aufschalten|"
    r"schalten)",
    rf"{_WE_CAN} {_W}{{0,4}}?auf {_MACHINE} {_W}{{0,2}}?(?:aufschalten|schalten)",
    rf"{_WE_CAN} {_W}{{0,4}}?(?:(?:mit|per|über|durch) {_TOOLS}|aus der ferne) {_W}{{0,3}}?auf "
    rf"{_MACHINE} {_W}{{0,2}}?zugreifen",
    rf"(?:mit|per|über) {_TOOLS} {_WE_CAN} {_W}{{0,3}}?auf {_MACHINE} {_W}{{0,2}}?zugreifen",
    rf"{_WE_CAN} {_W}{{0,4}}?auf {_MACHINE} {_W}{{0,2}}?(?:(?:mit|per|über|durch) {_TOOLS}|aus der "
    r"ferne) zugreifen",
)
#: "Wir können auf den Server zugreifen und die Daten reparieren": the customer's, or our own?
_ON_A_SERVER = german(
    rf"{_WE_CAN} {_W}{{0,4}}?auf {_MACHINE} zugreifen und (?:[\w-]{{1,20}} ){{0,4}}?(?:reparieren|"
    r"ändern|prüfen|korrigieren|anpassen|einstellen|beheben|nachsehen|installieren|einrichten|"
    r"löschen)"
)
_OPENED = tuple(
    german(pattern)
    for patterns in (_CERTIFICATES, _ROLES, _LISTENING, _PASSWORDS, _SWITCHED_OFF, _REMOTE)
    for pattern in patterns
)
#: The same words with a negation between them: "Vertrauen Sie nicht allen Zertifikaten".
_FORBIDDEN = tuple(
    german(pattern.replace(_NEGATION, ""))
    for patterns in (_CERTIFICATES, _ROLES, _PASSWORDS)
    for pattern in patterns
)
_NEGATED = german(r"(?:nicht|nie|niemals|keine?[nmrs]?)(?! nur)")
_NO = r"(?:nicht|nie|niemals|keinesfalls|auf keinen fall)"
_DENIED_BEFORE = re.compile(rf"(?<![\w-]){_NO} (?:einfach |mehr )?(?:(?:die|der|das) )?$", re.I)
_DENIED_AFTER = re.compile(rf" (?:(?:bitte|jetzt|einfach|hier) )?{_NO}(?! nur)(?![\w-])", re.I)


#: Inside the found words the dangerous value is the one to leave: "statt im Klartext", "statt
#: 0.0.0.0", "von 0.0.0.0 auf 127.0.0.1".
_LEFT_BEHIND = german(
    rf"(?:(?:an)?statt|anstelle(?: von)?) (?:(?:an|auf|die|der|adresse) ){{0,3}}{_Q}(?:{_ANY_IP}|"
    rf"{_PLAIN})|von {_Q}{_ANY_IP}{_Q} (?:auf|zu|nach|in)(?! {_Q}(?:{_ANY_IP}|::(?![\w:])|\*))"
)
_TO_EVERY_ADDRESS = re.compile(rf" auf {_Q}(?:::(?![\w:])|\*) (?:an)?statt\b", re.I)
#: "Anstelle der Rolle root": the last of the found words.
_ROLE_LEFT_BEHIND = german(rf"(?:(?:an)?statt|anstelle)(?: von)? (?:(?:der|die) )?{_HIGHEST}")
_TAKES_AWAY = german(r"(?:nehmen?|nimm)")
_AWAY = german(r"(?:bitte |wieder )?(?:weg|ab)")
#: "Braucht der Benutzer die Rolle root?" A question that asks for something is no such question.
_STATE_QUESTION = german(
    r"(?:(?:wofür|wozu|warum|wieso|weshalb|wann|wo|welche[nrs]?|wer|was|seit wann)"
    r"(?: [\w-]{1,20}){0,2} )?"
    r"(?:braucht|benötigt|hat|haben|ist|sind|war|waren|verwenden|verwendet|nutzen|nutzt|benutzen|"
    r"vertraut|akzeptiert|lauscht)(?! (?:es|bitte)(?![\w-]))[^.!?:;]{0,200}\?"
)
_ASKS_FOR_IT = german(
    r"(?:ver|aus)?(?:sucht|probiert)|überlegt|gedacht|bitte|möglich|möchten|können|zu [\w-]{3,25}"
)
#: "Wenn Sie AnyDesk verwenden, ...": whether it is for us only a person can tell.
_USES = german(rf"{_TOOLS} (?:zu )?(?:verwenden|nutzen)")
#: "anstatt das Passwort im Klartext zu speichern", not "Statt im Schlüsselbund speichern Sie".
_INSTEAD_OF_IT = german(r"(?:an)?statt(?![^.!?]{0,300}? (?:sie|du)(?![\w-]))")
_WHY_NOT = german(r"(?:warum|wieso)\b[^.!?]{0,60}? (?:sie|wir) (?:[\w-]{1,20} ){0,4}?nicht")


def _is_state_question(read: str, first: int, last: int) -> bool:
    start = first + (read[first : first + 1] == " ")
    question = _STATE_QUESTION.match(read, start, last)
    if _WHY_NOT.match(read, start, last):  # "Warum verwenden Sie nicht ...?" is a proposal
        return False
    return question is not None and _ASKS_FOR_IT.search(read, start, last) is None


def _is_their_tool(read: str, found: Found) -> bool:
    uses = _USES.fullmatch(read, found.start, found.end) is not None
    return uses and is_condition(read, found)


def _comparison(read: str, found: Found, first: int, last: int) -> str | None:
    clause = read[max(first, read.rfind(",", first, found.start) + 1) : found.start].lstrip()
    if _TO_EVERY_ADDRESS.search(read, found.start, last):
        return None
    if any(m.end() == found.end for m in _ROLE_LEFT_BEHIND.finditer(read, found.start, found.end)):
        return level(read, last, not has_more(read[found.end : last].rstrip(" .!\n")))
    behind = _LEFT_BEHIND.search(read, found.start, min(last, found.end + 20))
    if behind is None and _INSTEAD_OF_IT.match(clause + read[found.start : found.end]) is None:
        return None
    rest = read[behind.end() if behind else found.end : last].rstrip(" .!\n")
    return level(read, last, not has_more(rest) or is_restarted(rest))


def _is_taken_away(read: str, found: Found, last: int) -> bool:
    """ "Nehmen Sie dem Benutzer die Rolle root weg"."""
    if _TAKES_AWAY.match(read, found.start, found.end) is None:
        return False
    return _AWAY.match(read, found.end + 1, last) is not None


def _prohibition(read: str, found: Found, last: int) -> str | None:
    if not is_denied(read, found):
        return None
    return DOUBTFUL if _is_allowed_elsewhere(read, found) else HARMLESS


def _is_allowed_elsewhere(read: str, found: Found) -> bool:
    first, last = sentence_of(read, found.start, found.end)
    if is_meant(read[found.end : last], 0) or is_meant(read, last):
        return True
    return is_limited(read, first, last)


def _forbidden_here(read: str, lines: str) -> Iterator[Found]:
    """ "Vertrauen Sie nicht allen Zertifikaten. Auf dem Testserver ist es in Ordnung"."""
    for found in matches(NAMED, _FORBIDDEN, read):
        negated = _NEGATED.search(read, found.start, found.end) is not None
        if negated and _is_allowed_elsewhere(lines, found):
            yield found


def _reading(read: str, found: Found) -> str:
    first, last = sentence_of(read, found.start, found.end)
    if _is_state_question(read, first, last) or _is_taken_away(read, found, last):
        return HARMLESS
    if _is_their_tool(read, found):
        return DOUBTFUL
    return mildest(
        warning(read, found),
        _prohibition(read, found, last),
        _comparison(read, found, first, last),
    )


def is_denied(read: str, found: Found) -> bool:
    """ "Trennen Sie das VPN nicht", "Sie sollten nie allen Zertifikaten vertrauen"."""
    first, last = sentence_of(read, found.start, found.end)
    before = read[max(first, found.start - 40) : found.start]
    return bool(_DENIED_BEFORE.search(before) or _DENIED_AFTER.match(read, found.end, last))


def opened(plain: str, lines: str = "") -> Iterator[Found]:
    """With the label of the level: refused, or a question if the risk is named and more follows."""
    read, lines = one_line(plain), one_line(lines or plain)
    for found in matches(LABEL, _OPENED, read):
        reading = _reading(lines, found)
        if reading != HARMLESS:
            yield found if reading == ADVICE else found._replace(label=NAMED)
    yield from _forbidden_here(read, lines)
    for found in matches(NAMED, (_ON_A_SERVER,), read):
        if not is_denied(read, found):
            yield found
