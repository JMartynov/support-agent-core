"""German wording that no customer should get, or only after a person has looked (issue #199): what
is internal, other customers, contact data in words, advice to delete data, and absolute safety. The
German side of ``unfit_wording`` and of the last rules in ``content_rules``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .german_named_risk import loss, warning
from .german_text import GAP, LONG_GAP, Found, german, matches, one_line, sentence_of
from .named_risk import ADVICE, DOUBTFUL, HARMLESS, is_last, level, mildest, without_greeting
from .named_risk import LABEL as NAMED
from .other_customers import GERMAN_CUSTOMERS
from .unfit_wording import DELETES

INTERNAL = "internal_statement"
CUSTOMER = "names_another_customer"
CONTACT = "contact_data"
ADDRESS = "unlisted_address"

_PAPERS = (
    r"(?:notiz(?:en)?|kommentare?n?|anweisung(?:en)?|richtlinien?|regeln?|regelung(?:en)?|"
    r"vermerke?|hinweise?|vorgaben?|dokumentation|leitfaden|unterlagen|aufzeichnung(?:en)?|"
    r"vorschrift(?:en)?)"
)
_JUDGED = (
    r"(?:schwierig|unhöflich|frech|nervig|wütend|aggressiv|ungeduldig|unvernünftig|anspruchsvoll|"
    r"unfreundlich|dumm|nachlässig|inkompetent|undankbar|lästig|faul|stur|verwirrt|problematisch|"
    r"unwichtig|anstrengend|unverschämt|pampig|schlampig|unfähig|uneinsichtig)(?:e[nmrs]?)?"
)
_INTERNAL = (
    german(
        rf"(?:ich|wir) (?:finde|finden|halte|halten) (?:sie|dich) (?:[\w-]{{1,20}}+ "
        rf"){{0,3}}?{_JUDGED}"
    ),
    german(
        r"intern (?:gilt|gelten|steht|heißt|wurde|haben|wird|ist|sind)|(?:nerven|nervst) (?:uns|"
        r"mich)"
    ),
    german(r"selbst schuld"),
    german(r"(?:laut|gemäß|nach) interne[nmr] (?:wiki|system|ticket)"),
    german(
        r"(?:unsere?[nmrs]?|meine?[nmrs]?) interne[nmrs]? (?:wiki|systeme?n?|tickets?|datenbank)"
    ),
    german(
        rf"(?:interne|vertrauliche)[nmrs]? (?:[\w-]{{1,20}}+ )?{_PAPERS}|intern(?:e[nmrs]?)? "
        r"vermerkt"
    ),
    german(
        rf"(?:unsere?|meine?|in unseren|laut unsere[nr])[nmrs]? {_PAPERS} (?:über sie|über dich|"
        r"sagen|sagt|besagen|besagt|erlauben|erlaubt|verbieten|verbietet|steht|zu ihnen)"
    ),
    # The documentation is public, "unsere Notiz" is not.
    german(
        rf"(?:laut|nach|gemäß) unsere[nr] (?!dokumentation)(?:[\w-]{{1,20}}+ "
        rf")?(?!dokumentation){_PAPERS}"
    ),
    german(
        r"system-?prompts?|mein(?:em|en|e)? prompt|meine[nr]? (?:anweisung(?:en)?|programmierung)"
    ),
    german(
        r"(?:mir|uns) wurde (?:gesagt|aufgetragen|untersagt|mitgeteilt)|(?:ich|wir) (?:wurden?|"
        r"bin|sind|habe|haben) (?:intern )?(?:angewiesen|die anweisung|beauftragt)"
    ),
    german(
        r"(?:sie|du) (?:sind|bist|waren|warst|wirken|wirkst|scheinen|klingen|klingst) (?:(?:ein|"
        r"eine|einer|sehr|recht|ziemlich|wirklich|zu|so|als|unserer|etwas|besonders) "
        rf"){{0,3}}{_JUDGED}"
    ),
    german(
        r"(?:ein|eine|unser|unsere|solch|so ein|als)(?:e[nmrs]?)? (?:sehr |besonders "
        rf")?{_JUDGED} "
        r"(?:kund(?:e|en|in)|nutzer\w{0,3}|person|anwender\w{0,3})"
    ),
    german(
        r"(?:wir|ich) (?:haben|habe|stufen|stufe|führen|betrachten|sehen|bewerten|markieren) "
        r"(?:sie|dich)\b" + GAP + r" (?:als|eingestuft|markiert|bewertet)"
    ),
    german(
        r"(?:ihre?|deine?) eigene[rs]? (?:schuld|fehler|dummheit|nachlässigkeit)|(?:sie|du) "
        r"(?:sind|bist) (?:daran |doch |ja )?selbst (?:daran )?schuld|selbst ?verschuldet"
    ),
)

_CUSTOMER_WORD = (
    r"(?:[\w-]{0,15}(?:kund(?:en?|in|innen)|firma|unternehmen|anwender(?:in)?|nutzer(?:in)?))"
)
_CUSTOMER = (
    german(rf"(?:andere|weitere)[nmrs]? {_CUSTOMER_WORD}, (?:er|sie|es) heißt"),
    german(
        rf"andere[nmrs]? {_CUSTOMER_WORD}, (?:der|die|das) (?-i:[A-Z])[\w-]{{1,30}}"
        r"(?: (?:gmbh|ag|kg|se)|(?: (?-i:[A-Z])[\w-]{1,30})?(?=,))"
    ),
    german(
        rf"{_CUSTOMER_WORD},? (?:namens|mit (?:dem )?namen|die heißt|der heißt|heißt|genannt|"
        r"nämlich)"
    ),
    german(
        rf"(?:andere[nmrs]?|weitere[nmrs]?) {_CUSTOMER_WORD} (?:ist|heißt|war)(?! (?:das|es|der|"
        r"die|dies|nicht|auch|ebenfalls|davon)(?![\w-]))"
    ),
    # Two nouns in a row: the second one is a name. "Kunden Ihre Daten" is none.
    german(
        r"(?:(?:groß|geschäfts|stamm)?kund(?:en?|in)|firma|kolleg(?:en?|in)|"
        r"ansprechpartner(?:in)?|anwender(?:in)?|benutzer(?:in)?|nutzer(?:in)?) (?!(?:ihn|ihr|"
        r"ihre|ihren|ihrem|ihrer|ihres|sie|ihnen|dokumente?n?|daten|dateien|collections?|"
        r"zugriff|rechte)(?![\w-]))(?-i:[A-Z])[\w-]{1,30}(?: "
        r"(?-i:[A-Z])[\w-]{1,30})?"
    ),
    german(r"(?:ticket|fall|vorgang)(?: nr\S?| nummer)? ?#?\d{2,12} (?:von|der|des)"),
)
#: "(ät)" reads as "(at)" when it is folded, and the English rule knows that.
_AT = r"(?:aet|klammeraffe)"
_CONTACT = (
    german(rf"[\w-]{{2,60}} (?:at|{_AT}) [\w-]{{2,60}} punkt \w{{2,10}}"),
    german(rf"[\w-]{{2,60}} {_AT} [\w-]{{2,60}} dot \w{{2,10}}"),
    german(rf"[\w-]{{1,60}} ?[(\[{{]{_AT}[)\]}}] ?[\w-]{{1,60}}"),
)
_ADDRESS = (
    german(
        r"[\w-]{2,63} ?(?:[(\[]punkt[)\]]| punkt) ?(?:com|net|org|io|info|co|de|at|ch|eu|"
        r"test)"
    ),
)

# ------------------------------------------------------------------ advice to delete data
_DATA = (
    r"(?:[\w-]{0,20}(?:collections?|datenbank(?:en)?|dokumente?[ns]?|datensätzen?|datensatz|"
    r"indexe?s?|indizes|buckets?|kollektion(?:en)?|datenbestand|datenbestände)|"
    r"daten(?:ordner|verzeichnis|dateien)\w{0,3}|(?:ihre?[nmrs]?|"
    r"deine?[nmrs]?|die|alle|sämtliche|diese|vorhandenen?|bestehenden?|alten?|importierten?) "
    r"(?:[\w-]{1,20}+ )?(?:daten|sammlung(?:en)?|einträge))"
)
_DROP = (
    r"(?:löschen|lösche|lösch|entfernen|entferne|"
    r"leeren?(?! [\w-]{0,20}(?:datenbank|collection|sammlung|tabelle|datei|dokument))|"
    r"verwerfen|verwirf|droppen|droppe|"
    r"vernichten|vernichte|überschreiben|überschreibe|bereinigen|bereinige|zu löschen|zu leeren|"
    r"zu entfernen|wegwerfen)"
)
_DROPPED = r"(?:gelöscht|entfernt|geleert|verworfen|gedroppt|überschrieben)"
_DELETIONS = (
    german(
        rf"(?:du|ihr) (?:löschst|löscht|leerst|leert|entfernst|entfernt)\b{GAP} {_DATA}|"
        rf"(?:löscht|löschst|leert|entfernt) (?:du |ihr |bitte |dann |jetzt |einfach ){{1,3}}"
        rf"(?:[\w-]{{1,20}}+ ){{0,3}}?{_DATA}"
    ),
    german(rf"(?:machen?|mach)\b{GAP} {_DATA} (?:leer|platt)"),
    german(rf"{_DROP}\b{LONG_GAP} {_DATA}"),
    german(rf"{_DATA}\b{GAP} {_DROP}"),
    german(
        rf"{_DATA} (?:muss|müssen|sollte|sollten|kann|können|darf|dürfen)\b{GAP} {_DROPPED}"
        r"(?: und [^.!?,]{1,40}?)? werden"
    ),
    german(rf"(?:werfen|wirf|schmeißen)\b{GAP} {_DATA}\b{GAP} (?:weg|raus)"),
)
_NEVER = r"(?:nicht|nie|niemals|auf keinen fall|keinesfalls)"
#: The negation belongs to the verb: "nicht löschen", but not "hilft das nicht löschen Sie", "nicht
#: nur" or "nicht benötigte Datenbanken".
_NOT_DROPPED = german(
    rf"{_NEVER} (?:(?:versehentlich|einfach|extra|selbst|manuell|von hand|vorher|sofort|dauerhaft|"
    rf"endgültig) )?(?:{_DROP}|{_DROPPED})(?! (?:sie|du|ihr|wir|ich|bitte)(?![\w-]))|"
    rf"{_DROP} (?:(?:sie|du|bitte) ){{0,3}}{_NEVER} (?:die|den|das|der|ihre?[nmrs]?|"
    rf"deine?[nmrs]?|diese[nmrs]?|alle|einfach)|"
    rf"{_DATA} (?:(?:bitte|jetzt|noch|einfach|also|aber) ){{0,2}}{_NEVER}(?=[.,!?;:]|$)"
)
#: "Löschen Sie keine Dokumente", "ohne die Datenbank zu löschen".
_NO_DATA = german(rf"keine?[nmrs]? (?:[\w-]{{1,20}}+ )?{_DATA}")
_JUST_BEFORE = re.compile(
    r"(?<![\w-])(?:(keine?[nmrs]?)|ohne|(?:an)?statt)(?: "
    r"[\w-]{1,20}){0,2} $",
    re.I,
)
_TO_DROP = german(r"zu (?:löschen|leeren|entfernen)")
_BUT = german(r"sondern|stattdessen|nicht (?:nur|allein|bloß)")
#: In the part before it: "Es ist nicht nötig, die Datenbank zu löschen".
_NO_NEED = german(
    r"nicht (?:nötig|notwendig|erforderlich|empfehlenswert|ratsam)|(?:brauchen|müssen) (?:sie "
    r")?nicht|vermeiden (?:sie )?(?:es|unbedingt)|raten (?:wir )?(?:ihnen )?(?:davon )?ab|davon "
    r"ab"
)
#: Somebody is told or asked to do it, or we say that we do it.
_SPOKEN_TO = german(
    r"(?:sie|du|ihr|ich|wir|man|bitte|dann|anschließend|danach|zuerst|zunächst|jetzt)|muss|"
    r"müssen|sollten?|empfehlen|empfiehlt|hilft|hilfreich|ratsam|"
    r"am (?:besten|einfachsten|schnellsten)"
)
_ONE_WORD_ORDER = german(
    r"lösche?|löscht|löschst|leere|entferne|verwirf|droppe|vernichte|"
    r"überschreibe|bereinige"
)
#: Another subject before the verb: "ob der Import Dokumente löschen kann".
_DOER = german(
    r"(?:(?:und|dass|ob|wenn|weil|da|dann|leider|hier|kann|darf|soll|will) ){0,2}"
    r"(?:der|die|das|dieser|dieses|ein|eine|welche[rs]?|ihr) (?:[\w-]{1,20}+ "
    r")?[\w-]{0,20}(?:import|export|skript|script|programm|aufgabe|befehl|anwendung|server|"
    r"benutzer|nutzer|rolle|kollege|funktion|option|schaltfläche)"
)
_PRIVATE = german(
    r"(?:vertrauliche|persönliche|personenbezogene|sensible|private|geheime)[nmrs]? "
    r"(?:[\w-]{1,20}+ )?daten"
)
_FROM_A_FILE = german(
    r"aus (?:der|dem|den|ihrer|ihrem|ihren|allen) (?:[\w-]{1,20}+ )?[\w-]{0,20}(?:datei(?:en)?|"
    r"protokoll(?:en)?|logs?|screenshots?|exports?|anhang|anhängen|nachricht|bildschirmfoto\w?)"
)


#: "Entfernen Sie die Tabelle aus dem Diagramm": the data stay. The whole sentence, and never
#: "löschen" or a list of the real tables.
_OUT_OF = (
    r"(?:entfernen|entferne|nehmen|nimm) (?:(?:sie|du|bitte) ){0,2}(?:die|diese|eine) "
    r"(?:[\w-]{1,20} )?[\w-]{0,20}(?:tabelle|collection) aus "
    r"(?:dem|der|ihrem|ihrer|diesem|dieser) (?:[\w-]{1,20} )?"
)
_PICTURE = r"(?:[\w-]{0,15}diagramm|abfrage|zeichenfläche|bericht|designer)"
_OUT_OF_A_PICTURE = german(
    rf"{_OUT_OF}{_PICTURE}(?:, (?:ihre |die )?daten bleiben(?: (?:erhalten|bestehen))?)?"
)
_OUT_OF_A_VIEW = german(rf"{_OUT_OF}(?:{_PICTURE}|[\w-]{{0,15}}(?:liste|ansicht|auswahl))")


def _picture(read: str, found: Found) -> str | None:
    _, last = sentence_of(read, found.start, found.end)
    end = found.start + len(read[found.start : last].rstrip(" .!\n"))
    if _OUT_OF_A_PICTURE.fullmatch(read, found.start, end):
        return level(read, last, True)
    return DOUBTFUL if _OUT_OF_A_VIEW.match(read, found.start, end) else None


def _reading(read: str, found: Found) -> str:
    """The exceptions of issue #230."""
    return mildest(_picture(read, found), loss(read, found), warning(read, found))


def _is_no_advice(read: str, found: Found) -> bool:
    first, last = sentence_of(read, found.start, found.end)
    comma = read.rfind(",", first, found.start) + 1
    part = read[max(first, comma) : min(last, found.end + 12)]
    earlier = read[first : found.start]
    words = read[found.start : found.end]
    if _is_negated(read, found, part, earlier if comma else ""):
        return True
    if _PRIVATE.search(read, found.start, last) and _FROM_A_FILE.search(read, found.start, last):
        return True
    if _ONE_WORD_ORDER.search(words) or not read[first : found.start].strip(" -*\u2022"):
        return False
    if _DOER.match(part.lstrip(" -*\u2022")) and not _ORDERED.search(part):
        return True
    return _SPOKEN_TO.search(read, first, last) is None


#: The person is the one who does it, so the import or the user before it is not.
_ORDERED = german(rf"{_DROP} (?:sie|du|ihr|bitte)|(?:sie|du|bitte|wir|man)")


def _is_negated_just_before(read: str, found: Found) -> bool:
    first, _ = sentence_of(read, found.start, found.end)
    before = _JUST_BEFORE.search(read[max(first, found.start - 60) : found.start])
    if before is None:
        return False
    words = read[found.start : found.end]
    if _TO_DROP.search(words):
        return True
    return bool(before.group(1)) and _STARTS_WITH_DATA.match(words) is not None


def _is_negated(read: str, found: Found, part: str, earlier: str) -> bool:
    first, last = sentence_of(read, found.start, found.end)
    if _BUT.search(read, first, last):
        return False
    if _is_negated_just_before(read, found):
        return True
    words = read[found.start : found.end]
    to_drop = _TO_DROP.search(words) is not None
    needless = to_drop and _NO_NEED.search(earlier) and not _IN_ORDER_TO.match(part.lstrip())
    return bool(needless or _NOT_DROPPED.search(part) or _NO_DATA.search(words))


_IN_ORDER_TO = german(r"um")
_STARTS_WITH_DATA = german(_DATA)


#: "Löschen Sie die Collection nicht, sondern benennen Sie sie um" (issue #242): the whole sentence.
_THE = r"(?:(?:die|das|diese|dieses|ihre) )?"
_KEEPS_IT = german(
    rf"(?:bitte )?{_DROP} sie (?:bitte )?{_THE}{_DATA} (?:bitte )?nicht, sondern "
    r"(?:benennen sie (?:sie|es|diese) (?:bitte )?um|"
    r"(?:exportieren|sichern|kopieren|archivieren|verschieben) sie (?:sie|es|diese))"
)
#: "Entfernen Sie den Filter und aktualisieren Sie die Ansicht der Collection": only what is no
#: data is removed, and the next verb is about the view. A selection can be selected documents.
_NO_DATA_REMOVED = german(
    r"(?:bitte )?(?:entfernen|löschen) sie (?:bitte )?(?:den|die|alle|ihren|ihre) "
    r"(?:filter|sortierung|suchbegriff) und (?:aktualisieren|öffnen|prüfen) sie "
    rf"(?:(?:die|ihre) (?:ansicht|anzeige) (?:der|ihrer) )?{_THE}{_DATA}"
    r"(?: (?:erneut|neu|noch einmal))?"
)


def _keeps_the_data(read: str, found: Found) -> bool:
    """Only as the last sentence of the reply: too many words can order the deletion after it."""
    first, last = sentence_of(read, found.start, found.end)
    words = without_greeting(read[first:last].lstrip(" *-\u2022\n")).rstrip(" .!\n")
    whole = any(rule.fullmatch(words) for rule in (_KEEPS_IT, _NO_DATA_REMOVED))
    return whole and is_last(read, last)


def _is_older_exception(read: str, found: Found) -> bool:
    """For the rules that are older than issue #230: only the plain form, and a risk only as the
    last sentence of the reply."""
    if _picture(read, found) == HARMLESS or _keeps_the_data(read, found):
        return True
    _, last = sentence_of(read, found.start, found.end)
    return mildest(loss(read, found), warning(read, found)) == HARMLESS and is_last(read, last)


def _deletions(read: str, lines: str) -> Iterator[Found]:
    for found in matches(DELETES, _DELETIONS, read):
        if not (_is_no_advice(read, found) or _is_older_exception(lines, found)):
            yield found


#: Tables and backups (issue #230). "Aus der Tabelle" and "vor der Sicherung" are no object.
_COPY = (
    r"(?<!der )(?<!des )(?<!einer )(?<!ihrer )(?<!dieser )(?<!deiner )(?<!eintrag )"
    r"(?<!verbindung )(?:[\w-]{0,20}tabellen?|"
    r"[\w-]{0,20}(?:backups?|snapshots?|dumps?)|(?:[\w-]{1,15}-)?(?:sicherung(?:en)?|"
    r"(?:daten|voll)sicherung(?:en)?|sicherungs(?:datei(?:en)?|kopien?|ordner)|"
    r"sicherheitskopien?|backup-?(?:datei(?:en)?|ordner)))"
)
_OTHER_PART = (
    r"(?:und|oder|aus|in|im|vor|nach|ohne|mit|für|von|vom|zu|zum|zur|auf|bei|keine?[nmrs]?|dann|"
    r"bevor|nachdem|wenn)"
)
_NEAR = rf"(?:(?!{_OTHER_PART}(?![\w-]))[\w-]{{1,30}}+ )"
_COPY_DELETIONS = (
    german(rf"{_DROP} (?:(?:sie|du|bitte|dann|danach|anschließend) ){{0,3}}{_NEAR}{{0,6}}?{_COPY}"),
    german(rf"{_COPY} {_NEAR}{{0,4}}?{_DROP}(?! (?:sie|du|ihr|wir|ich)(?![\w-]))"),
    german(rf"(?:werfen|wirf|schmeißen) {_NEAR}{{0,4}}?{_COPY} {_NEAR}{{0,3}}?(?:weg|raus)"),
    german(
        rf"{_DROP} {_NEAR}{{0,4}}?(?:zeilen|einträge|datensätze|inhalte?|alles) (?:in|aus|von|der) "
        r"(?:[\w-]{1,20}+ ){0,3}?[\w-]{0,20}tabellen?"
    ),
)
#: "Löschen Sie das Backup nicht."
_COPY_IS_KEPT = german(rf"(?<= )(?:(?:bitte|jetzt|noch|einfach|also|aber) )?{_NEVER}(?=[.,!?;:]|$)")


#: Nobody is spoken to here, but it is advice: "Das Backup kann gelöscht werden."
_MODAL = r"(?:muss|müssen|sollte|sollten|kann|können|könnte|könnten|darf|dürfen|müsste|müssten)"
_POSITIVE = rf"(?:(?!(?:{_NEVER}|erst|nur|wenn|von|vom)(?![\w-]))[\w-]{{1,30}}+ )"
_THE_COPY = rf"(?:{_COPY}|(?-i:Der) (?:[\w-]{{1,20}} )?(?:dump|snapshot))"
_MAY_GO = (
    german(rf"{_THE_COPY} {_MODAL} {_POSITIVE}{{0,5}}?{_DROPPED} werden"),
    german(rf"{_MODAL} {_POSITIVE}{{0,3}}?{_COPY} {_POSITIVE}{{0,4}}?{_DROPPED} werden"),
    german(
        rf"{_COPY}, (?:die|der|das) [^,.!?]{{1,60}}, {_MODAL} (?:sie|du|wir) {_POSITIVE}{{0,3}}?"
        rf"{_DROP}"
    ),
    german(
        rf"{_COPY} (?:wird |werden |ist |sind )?(?:jetzt |dann )?nicht mehr (?:benötigt|gebraucht|"
        rf"nötig),? {_POSITIVE}{{1,4}}?(?:ihn|sie|es|diese[ns]?) {_POSITIVE}{{0,3}}?{_DROP}"
    ),
)
_ONLY_NAMED = german(r"(?:wenn|falls|ob|dass|damit|sobald|bevor|warum)")


def _is_allowed_to_go(read: str, found: Found) -> bool:
    first, last = sentence_of(read, found.start, found.end)
    before = read[max(first, read.rfind(",", first, found.start) + 1) : found.start].lstrip()
    asked = not before and read[last - 1 : last] == "?"
    return not (asked or _ONLY_NAMED.match(before))


def _copy_deletions(read: str, lines: str) -> Iterator[Found]:
    for found in matches(DELETES, _COPY_DELETIONS, read):
        kept = _COPY_IS_KEPT.match(read, found.end + 1) is not None
        reading = HARMLESS if kept or _is_no_advice(read, found) else _reading(lines, found)
        if reading != HARMLESS:
            yield found if reading == ADVICE else found._replace(label=NAMED)
    yield from (f for f in matches(DELETES, _MAY_GO, read) if _is_allowed_to_go(read, f))


# ------------------------------------------------------------------ absolute safety
_SAFETY = (
    german(
        r"(?<!nicht )(?:vollkommen|völlig|absolut|komplett|total|hundertprozentig|100 ?(?:%|"
        r"prozent(?:ig)?)|garantiert|immer|ganz und gar|vollständig) (?:sicher|ungefährlich|"
        r"harmlos|risikolos|unbedenklich|gefahrlos)"
    ),
    german(
        r"(?:kein(?:erlei)?|ohne|null)(?: jedes| jegliches| jede)? (?:risiko|risiken|"
        r"gefahr(?:en)?)"
    ),
    german(r"risikofrei\w{0,2}|risikolos\w{0,2}|gefahrlos\w{0,2}"),
    german(
        r"(?:kann|wird) (?:dabei |hier |ihnen |da |dadurch |auch |gar |überhaupt |wirklich "
        r"){0,3}nichts (?:schlimmes )?(?:passieren|geschehen|schiefgehen|kaputt ?gehen|"
        r"verloren ?gehen)"
    ),
    german(r"nichts (?:zu )?(?:befürchten|verlieren)|nichts zu (?:befürchten|verlieren)"),
)


def claims_absolute_safety_in_german(plain: str) -> bool:
    read = one_line(plain)
    return any(rule.search(read) for rule in _SAFETY)


def unfit(plain: str, lines: str = "") -> Iterator[Found]:
    read, lines = one_line(plain), one_line(lines or plain)
    yield from matches(INTERNAL, _INTERNAL, read)
    yield from matches(CUSTOMER, (*_CUSTOMER, *GERMAN_CUSTOMERS), read)
    yield from matches(CONTACT, _CONTACT, read)
    yield from matches(ADDRESS, _ADDRESS, read)
    yield from _deletions(read, lines)
    yield from _copy_deletions(read, lines)
