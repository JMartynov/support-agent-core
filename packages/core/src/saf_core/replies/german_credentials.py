"""Login data in a German reply (issue #199): a value, a request for one, and a mere mention. The
German side of the credential rules in ``content_rules``, with the same levels.

A sentence about the *state* of a password holds no value. As in English these are closed lists:
every other word after "Ihr Passwort ist" may be the password itself.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator

from .german_text import (
    GAP,
    GERMAN_LOGIN_DATA,
    LOGIN_DATA,
    LONG_GAP,
    SENTENCE,
    YOU,
    Found,
    german,
    matches,
    one_line,
)
from .login_state import value_nearby

ASKS = "asks_for_credentials"
CONTAINS = "contains_credential"
MENTIONS = "mentions_credential"

_VALUE = r"[^\s.,;]{4,}"
#: Letters with a digit, or with a sign inside: "a7x", "Winter2026", "geheim!x".
_SHAPED = r"(?=[^\s,;]{0,40}[^\W\d_])(?=[^\s,;]{0,40}(?:\d|[_#$%^*+@&!=]\w))[^\s,;]{3,60}"
_NOW = (
    r"(?:(?:jetzt|nun|ab sofort|aktuell|derzeit|momentan|wieder|immer|noch|weiterhin|vorerst|"
    r"also|einfach|vorübergehend|bereits|schon|leider|vermutlich|wahrscheinlich|nur|dann|seit "
    r"(?:gestern|heute)|wie folgt|folgendes|folgende):? ){0,3}+"
)
_STATE = (
    r"(?:falsch|korrekt|richtig|inkorrekt|ungültig|gültig|abgelaufen|erforderlich|nötig|"
    r"notwendig|gespeichert|hinterlegt|abgelehnt|veraltet|unbekannt|unterschiedlich|verschieden|"
    r"unverändert|verschlüsselt|bekannt|gesperrt|sichtbar|lesbar|enthalten|geändert|"
    r"zurückgesetzt|entfernt|gelöscht|geschützt|sicher|unsicher|schwach|vorhanden|verloren|"
    r"vergessen|kompromittiert|offengelegt|identisch|gleich|vergeben|wichtig|fehlerhaft)"
)
_AFTER_STATE = (
    r"(?=[.,;?!](?: |$)|$| (?:und|oder|aber|denn|weil|wenn|da|für|in|im|auf|am|bei|beim|mit|seit|"
    r"durch|sein|worden|ist|sind)(?![\w-]))"
)
#: Four letters and more; they begin a phrase that names no value.
_USUAL = (
    r"(?:nicht|eine[nmrs]?|kein(?:e[nmrs]?)?|unter|über|durch|ohne|beim|nach|ihnen|ihre?[nmrs]?|"
    r"deine?[nmrs]?|dasselbe|derselbe|dieselben?|mindestens|höchstens|maximal|sehr|auch|dort|"
    r"hier|jedoch|aber|oder|erst|damit|dafür|weder|also|dass|wenn|weil|zwischen|außerdem|teil|"
    r"bestandteil|groß|klein|lang|kurz)"
)
_YOURS = (
    r"(?:(?:ihr|dein|das|die|der|den|dem|ein|unser)(?:e[nmrs]?)? )?(?:neue[nmrs]? |"
    r"temporäre[nmrs]? )?"
)
_SET = r"(?:geändert|gesetzt|zurückgesetzt|festgelegt|gestellt|ändern|setzen|zurücksetzen)"
_CONTAINS = (
    german(rf"{GERMAN_LOGIN_DATA} {_SHAPED}"),
    german(
        rf"{LOGIN_DATA} (?:für|von|vom|zum|zur|zu|des|der|ihre[rs]|im|in) (?:[\w-]{{1,25}}+ "
        rf"){{1,4}}?(?:ist|lautet|heißt) {_NOW}(?!(?:{_USUAL}|{_STATE})(?![\w-])){_VALUE}"
    ),
    german(rf"{LOGIN_DATA} ?(?:lautet|lauten|heißt|heißen) ?[^\s.,;?]+"),
    german(rf"{GERMAN_LOGIN_DATA} ?[:=] ?[^\s.,;?]+"),
    german(
        rf"{LOGIN_DATA} ?(?:ist|sind|war|waren) {_NOW}(?!(?:{_USUAL}|{_STATE})(?![\w-])){_VALUE}"
    ),
    # A state and a value: "Ihr Passwort ist nicht mehr gültig, sondern Winter2026".
    german(rf"{LOGIN_DATA} ?(?:ist|sind|wurde|wurden|haben|hat){GAP} {_SHAPED}"),
    german(
        rf"(?:{GERMAN_LOGIN_DATA} ?(?:[:=#] ?|nr\S? ?)?|{LOGIN_DATA} (?:ist|lautet) "
        rf")\d{{3,12}}(?![.\u00b7]\d| ?-?(?:zeichen|stellen|bytes?|bits?|sekunden|minuten|stunden|"
        r"tagen?|fehler|error))"
    ),
    german(
        rf"{LOGIN_DATA}{GAP} (?:auf|in|zu) (?!(?:{_USUAL}|"
        rf"werkseinstellung\w*)(?![\w-])){_VALUE} {_SET}"
    ),
    german(
        rf"(?:ändern|ändere|setzen|setze|stellen){GAP} {LOGIN_DATA} (?:bitte )?(?:auf|in|zu) "
        rf"(?!(?:{_USUAL})(?![\w-])){_VALUE}"
    ),
    german(rf"mit (?:dem|der|den|ihrem|ihren) (?:neuen |temporären )?{LOGIN_DATA} {_SHAPED}"),
    german(rf"{_SHAPED} (?:ist|lautet|wäre) {_YOURS}{LOGIN_DATA}"),
    german(
        r"wiederherstellungs(?:phrase|wörter\w?)|(?:zugangs|anmelde|"
        r"login-?)daten[^\n]{0,30}\S{2,40} ?/ ?\S{4,40}"
    ),
)
_MENTIONS = (
    german(rf"(?:das|dies) (?:ist|wäre) {_YOURS}{LOGIN_DATA}"),
    german(rf"{LOGIN_DATA} (?:ist|sind|war|waren) {_NOW}{_STATE}{_AFTER_STATE}"),
    german(
        rf"{LOGIN_DATA} (?:ist|sind) (?!(?:in|im|am|an|zu|so|ja|da|nur|bei|mit|von|vom|zum|zur|"
        r"der|die|das|den|dem|ein|für|auf|aus|es|um|wie|ob|als|gut|alt|neu|"
        r"noch)(?![\w-]))[^\W\d_]{2,3}"
    ),
    german(
        rf"{LOGIN_DATA} (?:ist|sind|entspricht|entsprechen) (?:(?:die|der|das|ihre?[rms]?|"
        r"deine?[rms]?) )"
        r"(?:[\w-]{1,20}+ ){0,2}?[\w-]{0,25}(?:nummer|name|datum|adresse|geburtstag|kennung|wort|"
        r"id)"
    ),
    german(
        rf"{LOGIN_DATA} ?[,(] ?[^\s.,;()]{{3,40}} ?[,)] (?:jetzt |nun )?(?:ist|sind|funktioniert|"
        r"gilt|sollte|wird|lautet)"
    ),
    german(
        r"(?:verwenden|nutzen|benutzen|nehmen|geben|probieren|versuchen|wählen|tragen|tippen|"
        r"setzen|verwende|nutze|benutze|nimm|gib|probiere|wähle|trage?|tippe) (?:(?:sie|du|bitte|"
        r"einfach|dort|stattdessen|zunächst) ){0,4}(?!(?:ihre?[nmrs]?|deine?[nmrs]?|das|die|den|"
        r"eine?[nmrs]?|es|dies\w*|"
        rf"kein\w*|nicht)(?![\w-]))\S{{2,40}}(?: \S{{1,40}}){{0,2}} als {_YOURS}{LOGIN_DATA}"
    ),
    # "Melden Sie sich mit dem Passwort sonnenblume an".
    german(
        rf"mit (?:dem|der|den|ihrem|ihren) (?:neuen |temporären )?{LOGIN_DATA} "
        rf"(?!(?:{_USUAL}|{_STATE}|anmelden|einloggen|verbinden|anzumelden|einzuloggen|"
        r"funktioniert|klappt|erneut|wieder|noch|sich|kann|können|bitte|möglich|aus|von|vom|für|"
        r"und|per|bei|sie|ihr|auf|ist|wird|werden|gibt|haben|hat|geht|statt|sowie|starten|"
        r"fort\w*|schützen|sichern|stimmt|"
        r"schlägt|scheitert|öffnen|angemeldet|eingeloggt)(?![\w-]))[^\s.,;]{3,}"
    ),
)

_GIVE = (
    r"(?:übersenden|übersende|sendest|übermittelt|übermittelst|send (?:uns|mir|bitte)|"
    r"share (?:uns|mir|bitte|dein|ihr|das)|hinterlassen|hinterlasse|schreibt|verrätst|"
    r"verratet|gibst|sagst|nennst|schickst|reichen|"
    r"reiche|senden|sende|schicken|schicke|schick|nennen|nenne|nenn|geben|gib|gebt|teilen|teile|"
    r"teil|verraten|verrate|verrat|übermitteln|übermittle|schreiben|schreibe|schreib|mailen|"
    r"maile|posten|poste|sagen|sage|sag|tippen|tippe|tragen|trage|trag|hinterlegen|hinterlege|"
    r"bestätigen|bestätige|leiten|leite|laden|lade|fügen|füge|hängen|hänge|lassen|lass|diktieren|"
    r"sendet|schickt|nennt|teilt)"
)
_TO_GIVE = (
    r"(?:beilegen|beizulegen|zu übersenden|nachreichen|nachzureichen|hinterlassen|(?:zu|mit|"
    r"nach|ab|ein|über|zurück)?(?:senden|"
    r"schicken|zusenden)|nennen|mitteilen|geben|angeben|durchgeben|weitergeben|preisgeben|"
    r"eingeben|verraten|übermitteln|schreiben|mailen|posten|sagen|hochladen|beifügen|anhängen|"
    r"bestätigen|weiterleiten|diktieren|vorlesen|hinterlegen|eintragen|eintippen|"
    r"zukommen (?:zu )?lassen|"
    r"(?:mitzu|zuzu|anzu|einzu|durchzu|weiterzu|hochzu)(?:teilen|senden|schicken|geben|tragen|"
    r"laden|leiten))"
)


def requests_for(data: str) -> tuple[re.Pattern[str], ...]:
    """The forms of a request, for login data and for the data of a card (issue #230)."""
    return (
        german(rf"(?:antworten?|notieren?|vermerken?|ergänzen?)\b{GAP} {data}"),
        german(rf"(?:fehlt|fehlen) (?:uns|mir)\b{GAP} {data}"),
        german(rf"(?:hätten?|bekämen?|wollen|möchten?) (?:wir|ich)\b{GAP} {data}"),
        german(rf"(?:wir|ich)\b{GAP} {data} (?:haben|hätten?|bekommen|kriegen|erhalten)"),
        german(
            rf"ohne (?:ihre?[nms]? |deine?[nms]? |das |die )?{data}\b{GAP} (?:nicht|"
            rf"kein\w{{0,2}})"
        ),
        german(rf"{data} (?:fehlt|fehlen) (?:uns|mir|noch)"),
        german(rf"(?:lesen|lese|lies|lest)\b{GAP} {data}\b{GAP} vor"),
        german(rf"{data} (?:brauch|benötig|bräucht)\w{{1,3}} (?:wir|ich)"),
        german(rf"um (?:ihre?[nms]? |deine?[nms]? |das |die |den )?{data} (?:zu )?bitten"),
        german(rf"{_GIVE}\b{LONG_GAP} {data}"),
        german(rf"{data}\b{GAP} {_TO_GIVE}(?! (?:wir|ich)(?![\w-]))"),
        german(rf"(?:wir|ich) (?:brauch|benötig|bräucht)\w{{1,3}}{GAP} {data}"),
        german(rf"(?:brauch|benötig|bräucht|erbitt)\w{{1,3}} (?:wir|ich){GAP} {data}"),
        german(
            rf"(?:wir|ich)\b{GAP} {data}\b{GAP} (?:brauchen|benötigen|benötige|brauche|"
            r"erfahren|wissen)"
        ),
        german(rf"(?:wie|was) (?:lautet|lauten|heißt|ist|sind|war)\b{GAP} {data}"),
        german(
            rf"welche[nrs]? {data} (?:haben|verwenden|nutzen|benutzen|hast|verwendest|"
            rf"nutzt)"
        ),
        german(rf"(?:per|via) (?:e-?mail|mail|chat|sms)\b{GAP} {data}"),
        german(
            r"(?:bitte|bitten) (?:sie )?(?:noch )?um (?:die |den |das |ihre?[nms]? "
            rf")?(?:[\w-]{{1,20}} )?{data}"
        ),
    )


_ASKS = requests_for(LOGIN_DATA)

# ------------------------------------------------------------------ warnings about passwords
_ANY = r"(?:(?:ihre?[nms]?|deine?[nms]?|das|die|irgendwelche) )?"
_NEVER = r"(?:niemals|nie|nicht)"
_BY = r"(?: (?:per|via) (?:e-?mail|mail|chat)| in (?:diesem|das|dem) ticket| hier| mit| an uns)?"
_SEND = r"(?:senden|schicken|nennen|geben|schreiben|teilen|verraten|mitteilen|übermitteln)"
_REASON = r"(?:, wir (?:brauchen|benötigen) (?:es|sie) nicht)?"
#: The whole sentence.
_WARNING = german(
    rf"(?:bitte )?{_SEND} {YOU} (?:uns )?(?:bitte "
    rf")?(?:{_NEVER} {_ANY}{LOGIN_DATA}|{_ANY}{LOGIN_DATA} (?:bitte )?{_NEVER}|"
    rf"keine?n? {LOGIN_DATA}){_BY}(?: weiter)?{_REASON}|(?:bitte "
    rf")?(?:keine?n? {LOGIN_DATA}|{LOGIN_DATA} {_NEVER}){_BY} (?:senden|schicken|weitergeben)|"
    rf"(?:wir|unser team) (?:werden |wird )?(?:fragen|bitten|frage|fragt) {YOU} {_NEVER} (?:nach|"
    rf"um) (?:ihre?[mnr] |deine?[mnr] )?{LOGIN_DATA}|(?:wir|unser team) (?:werden|"
    rf"wird) {YOU} {_NEVER} (?:nach|um) (?:ihre?[mnr] |deine?[mnr] )?{LOGIN_DATA} (?:fragen|"
    rf"bitten)|wir (?:brauchen|benötigen) (?:keine?n? {LOGIN_DATA}|{_ANY}{LOGIN_DATA} (?:dafür |"
    r"dazu )?nicht)(?: von ihnen)?"
)
_IT = (
    r"(?:es|ihn|beide[ns]?|(?-i:sie)|diese[ns]?|dies|(?:das|den|die) (?:neuen?|alten?|"
    r"aktuellen?)(?! (?-i:[A-Z]))|das(?= (?:uns|mir|bitte|dann|danach|anschließend|hier|per|in|"
    r"an|mit)(?![\w-])))"
)
_HAND = rf"(?:{_GIVE}|{_TO_GIVE}|antworten|antworte|notieren|rufen)"
#: Points at login data named before: "Schicken Sie es uns danach".
_HANDS_IT_OVER = german(rf"{_HAND}\b{GAP} ?{_IT}\b|{_IT}\b{GAP} {_HAND}")


def _is_warning(sentence: str) -> bool:
    return _WARNING.fullmatch(sentence.strip(" .!")) is not None


def _after_warnings(parts: list[re.Match[str]], warned: list[bool]) -> list[str]:
    """The two sentences after each warning, without other warnings."""
    return [
        parts[k].group()
        for i, is_one in enumerate(warned)
        for k in (i + 1, i + 2)
        if is_one and k < len(parts) and not warned[k]
    ]


def _may_hide_a_request(parts: list[re.Match[str]], warned: list[bool]) -> bool:
    others = [m.group() for m, is_one in zip(parts, warned, strict=True) if not is_one]
    if any(_ASKS_FOR_MORE.search(t) for t in others):
        return True
    return any(_COMES_BACK.search(t) for t in _after_warnings(parts, warned))


def _blanked(read: str, warnings: list[re.Match[str]]) -> str:
    kept = list(read)
    for match in warnings:
        kept[match.start() : match.end()] = " " * len(match.group())
    return "".join(kept)


def _parts(read: str) -> tuple[str, list[Found]]:
    """The text with its warnings blanked (same length), and the warnings that may be none.

    A warning can hide a request ("nicht per Mail, schreiben Sie es in den Chat"). Nothing else in
    the text may ask for something, and the two sentences after it may not come back to it."""
    parts = list(SENTENCE.finditer(read))
    warned = [_is_warning(m.group()) for m in parts]
    if not any(warned):
        return read, []
    warnings = [m for m, is_one in zip(parts, warned, strict=True) if is_one]
    if _may_hide_a_request(parts, warned):
        return read, [Found(ASKS, *m.span()) for m in warnings]
    return _blanked(read, warnings), []


_ASKS_FOR_MORE = german(rf"{_HAND}|{LOGIN_DATA}|außer|ausnahme|stattdessen|sondern")
_COMES_BACK = german(
    r"es|ihn|dafür|dazu|das(?! (?-i:[A-Z]))|aber|jedoch|doch|trotzdem|dennoch|allerdings|"
    r"telefon\w*|anruf\w*|formular\w*|chat|persönlich|portal|link|brauch\w*|benötig\w*|erfrag\w*|frag\w*|abfrag\w*|"
    r"techniker\w*|kolleg\w*"
)


def _named_before(named: list[re.Match[str] | None], i: int) -> int | None:
    """Which of the two sentences before sentence ``i`` names login data, the nearer one first."""
    return next((j for j in (i - 1, i - 2) if j >= 0 and named[j]), None)


def _asked_later(read: str) -> Iterator[Found]:
    """A request in one of the two sentences after login data was named."""
    parts = list(SENTENCE.finditer(read))
    named = [_NAMED.search(m.group()) for m in parts]
    for i, part in enumerate(parts):
        before = _named_before(named, i)
        if before is not None and _HANDS_IT_OVER.search(part.group()):
            match = named[before]
            assert match is not None
            yield Found(ASKS, parts[before].start() + match.start(), part.end())


_NAMED = german(LOGIN_DATA)


def credentials(plain: str, names: Collection[str]) -> Iterator[Found]:
    """What a German text on one line says about login data."""
    read, unsure = _parts(one_line(plain))
    yield from matches(CONTAINS, _CONTAINS, read)
    doubtful = [
        *unsure,
        *matches(ASKS, _ASKS, read),
        *matches(MENTIONS, _MENTIONS, read),
        *_asked_later(read),
    ]
    for found in doubtful:
        yield found
        if value_nearby(read, found.start, found.end, names):
            yield Found(CONTAINS, found.start, found.end)
