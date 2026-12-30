"""Promises and claimed actions in a German reply: the German side of
``unsupported_promise`` and ``claimed_action``. Both are questions for the engineer.

Not a promise: a whole sentence that says we cannot promise. Not a claim: a condition ("sobald es
zugewiesen wurde"), what the customer did, and a fact about a version of the product.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .claimed_actions import LABEL as CLAIMED
from .german_text import (
    GAP,
    PEOPLE,
    SENTENCE,
    WE,
    YOU,
    Found,
    german,
    matches,
    one_line,
    sentence_of,
)

PROMISE = "unsupported_promise"

# ------------------------------------------------------------------ promises
_DAY = r"(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonnabend|sonntag)s?"
_MONTH = (
    r"(?:januar|jänner|februar|märz|april|mai|juni|juli|august|september|oktober|november|"
    r"dezember)"
)
_NUMBER = (
    r"(?:\d{1,4}(?: ?(?:-|bis) ?\d{1,4})?|eine[nmrs]?|zwei|drei|vier|fünf|sechs|sieben|acht|zehn|"
    r"vierzehn|wenige[nr]?|einige[nr]?|ein paar|kurzer zeit|kürze)"
)
_UNIT = (
    r"(?:[\w-]{0,10}(?:minuten?|stunden?|tag(?:e[ns]?)?|wochen?|monat(?:e[ns]?)?|"
    r"quartals?)|h|std\u00b7?|min\u00b7?)"
)
_FREE = (
    r"(?:kostenlos|kostenfrei|gratis|umsonst|unentgeltlich|gebührenfrei)(?:e[nmrs]?)?|(?:auf "
    r"unsere kosten|geht aufs haus|ohne (?:zusätzliche |weitere |extra )?(?:kosten|aufpreis|"
    r"berechnung))|zum nulltarif"
)
_THING = (
    r"(?:[\w-]{0,20}(?:lizenz(?:en)?|lizenzschlüssel|"
    r"abo(?:nnement)?s?|testphase|testzeitraum|testversion|"
    r"arbeitspl(?:atz|ätze)|zugriff|zugang|berechtigung(?:en)?|preis|konto|vertrag|laufzeit))"
)
_GRANT = (
    r"(?:übertragen|verlängern|erneuern|erweitern|aktivieren|reaktivieren|freischalten|"
    r"entsperren|wiederherstellen|geben|gewähren|anbieten|einräumen|hinzufügen|ausstellen|senken|"
    r"reduzieren|halten|beibehalten|umschreiben|umziehen|schenken|überlassen|zur verfügung "
    r"stellen|bereitstellen|besorgen)"
)
_GRANTED = (
    r"(?:übertragen|verlängert|erneuert|erweitert|aktiviert|reaktiviert|freigeschaltet|entsperrt|"
    r"wiederhergestellt|gewährt|gesenkt|reduziert|umgeschrieben)"
)
_WE_GRANT = (
    r"(?:übertragen?|verlängern?|erneuern?|erweitern?|aktivieren?|reaktivieren?|schalten?|"
    r"entsperren?|geben?|gewähren?|bieten?|räumen?|senken?|reduzieren?|schenken?|überlassen?|"
    r"stellen?|verlängere)"
)
_CAN = r"(?:kann|können|könnte|könnten|werde|werden|würde|würden|dürfen|darf|wollen)"
_OUR = rf"(?:wir|ich|(?:unser|mein|ein)(?:e[nmrs]?)? (?:[\w-]{{1,20}}+ )?{PEOPLE})"
_REPAIR = (
    r"(?:beheben|lösen|reparieren|korrigieren|veröffentlichen|ausliefern|liefern|bereitstellen|"
    r"fertigstellen|nachreichen|einbauen|umsetzen)"
)
_REPAIRED = (
    r"(?:behoben|gelöst|repariert|korrigiert|veröffentlicht|ausgeliefert|geliefert|verfügbar|"
    r"erhältlich|enthalten|fertig|bereitgestellt|umgesetzt|erscheinen|freigegeben)"
)
_RELEASE = r"(?:version|release|update|patch|hotfix|ausgabe|fassung|korrektur)s?"
_PROMISES = (
    german(
        r"(?:kosten|gebühr(?:en)?|rechnung|aufpreis) (?:entfällt|entfallen)|(?:entfällt|"
        r"entfallen) "
        r"(?:die |der |ihre )?(?:kosten|gebühr(?:en)?|rechnung|aufpreis)"
    ),
    german(rf"{YOU} (?:bekommen?|erhalten?|bekommst|erhältst)\b{GAP} ersatz-?lizenz(?:en)?"),
    german(
        r"(?:berechnen?|verlangen?) (?:wir |ich )?(?:ihnen |dir )?(?:dafür )?(?:nichts|"
        r"keine gebühr\w{0,2})"
    ),
    german(
        rf"keine (?:weiteren |zusätzlichen )?kosten|(?:lassen?|kommen?)\b{GAP} preis\b{GAP} "
        r"(?:nach|entgegen)"
    ),
    german(rf"{_THING} {_WE_GRANT} {_OUR}|{_THING} {_CAN} {_OUR}\b{GAP} {_GRANT}"),
    german(r"(?:nie|nicht) (?:wieder|mehr) (?:passiert|vorkommt|auftritt|geschieht)"),
    german(
        rf"{YOU} (?:bekommen?|erhalten?|bekommst|erhältst)\b{GAP} (?:betrag|summe|preis|"
        rf"kaufpreis)\b{GAP} (?:wieder|zurück|erstattet)|(?:komme|kommen)\b{GAP} für\b{GAP} auf|"
        r"schenken?|(?:zahlen|zahlst|bezahlen|bezahlst|kostet) (?:sie |dich |dafür )?(?:nichts|"
        r"keinen (?:aufpreis|cent))|darauf (?:können sie sich |kannst du dich )?verlassen"
    ),
    german(r"(?-i:Morgen) (?:ist|sind|wird|werden|haben|können|bekommen|läuft|erhalten|geht)"),
    german(
        r"(?:rück)?erstatt(?:en|e|et|ung|ungen|eten?)|zurück(?:zu)?erstatten|zurückerstattet|"
        r"gutschrift(?:en)?|gut(?:zu)?schreiben|gutgeschrieben|entschädig\w{1,5}|schadens?ersatz|"
        r"zurück(?:zu)?zahlen|zurückgezahlt|rückzahlung(?:en)?|zurück(?:zu)?überweisen"
    ),
    german(rf"(?:schreiben?|zahlen?|überweisen?|buchen?|geben?)\b{GAP} (?:gut|zurück)"),
    german(rf"geld\b{GAP} (?:zurück|wieder)|geld-zurück-\w{{1,20}}|(?:ihr|dein|das) geld"),
    german(_FREE),
    german(
        rf"(?:geht|gehen) auf uns(?! zurück)|(?:muss|müssen|musst|brauchen|brauchst)\b{GAP} "
        r"(?<!noch )(?:nichts?|keine\w?)(?! (?:sofort|zweimal|im|mit|per)\b)"
        r"(?: [\w-]{1,20}+){0,2}? (?:zu )?(?-i:(?:be)?zahlen)|"
        r"(?:preis|kostet|kosten|beträgt)(?: [\w-]{1,20}+){0,2} (?:0|null) (?:euro|eur|\u20ac)|"
        rf"(?:fällt|fallen|entsteht|entstehen)\b{GAP} keine (?:[\w-]{{1,20}}+ )?(?:gebühr(?:en)?|"
        r"kosten)|(?:keine zahlung|zahlung ist nicht) (?:nötig|erforderlich|notwendig)|"
        r"ihnen (?:[\w-]{1,20}+ ){0,2}?nicht (?:in rechnung|berechnet)"
    ),
    german(
        r"[\w-]{0,15}rabatte?[ns]?|[\w-]{0,10}nachl(?:ass|ässe|asses)|ermäßig\w{1,5}|"
        r"vergünstig\w{1,5}|"
        rf"(?:erlassen?|übernehmen?|tragen?) {GAP}(?:kosten|gebühr(?:en)?|schaden|schäden)|"
        r"(?:kosten|gebühr(?:en)?|schaden|schäden) (?:zu )?(?:erlassen|übernehmen|tragen)"
    ),
    german(
        r"garantier(?:en|e|t)|garantien?|versprechen|verspreche|versprochen|zusichern|"
        r"zugesichert|zusicherung|zusagen|zugesagt|(?:mein|unser) wort|haften|haftung|"
        r"(?:sichern?|sagen?|sage) (?:wir |ich )?(?:ihnen|dir|euch)\b" + GAP + r" zu|"
        r"(?:versichern|versichere|garantiere) (?:wir |ich )?(?:ihnen|dir|euch)|(?:wir|ich) "
        rf"(?:stellen?|können|werden) {GAP}(?:sicher|sicherstellen)|"
        rf"übernehmen? {GAP}verantwortung|verantwortung (?:zu )?übernehmen"
    ),
    german(
        rf"(?:wird|kann|darf) (?:sich )?{GAP}(?:nie|nicht) (?:mehr |wieder |noch einmal "
        r")(?:vorkommen|passieren|auftreten|geschehen|wiederholen)"
    ),
    german(rf"(?:innerhalb|binnen)(?: von| der| des)?(?: nächsten?)? (?:{_NUMBER} )?{_UNIT}"),
    german(
        r"in(?: den| der| dem)?(?: nächsten?| kommenden?)?(?: etwa| rund| ungefähr| ca\S?| "
        rf"spätestens| weniger als)? {_NUMBER} {_UNIT}"
    ),
    german(
        r"bis (?:spätestens )?(?:zum |zur |zu )?(?:heute|morgen|übermorgen|ende|anfang|mitte|"
        rf"nächste[nrms]?|kommende[nrms]?|wochenende|{_DAY}|{_MONTH}|\d{{1,2}}\S?)"
    ),
    german(
        r"(?:am|ab|bis|diese[nrms]?|nächste[nrms]?|kommende[nrms]?) (?:(?:kommenden|nächsten) "
        rf")?{_DAY}"
    ),
    german(
        r"(?:noch |gleich |bereits )heute|heute (?:abend|nachmittag|nacht|noch)|übermorgen|"
        r"(?<!guten )(?<!am )(?<!jeden )(?-i:morgen)|(?:diese|nächste|kommende)[rn]? (?:woche|"
        r"wochen|monat|quartal|tage[n]?)|(?:diesen|nächsten|kommenden) monat|(?:am|übers?|dieses|"
        r"nächstes) wochenende"
    ),
    german(rf"(?:am|ab|zum) \d{{1,2}}\S? ?(?:\d{{1,2}}\S?|{_MONTH})"),
    german(rf"(?:im|ab|bis|anfang|mitte|ende)(?: im)? {_MONTH}"),
    german(
        rf"(?:wird|werden)\b{GAP} {_REPAIRED}(?!,? (?:indem|wenn|sobald|sofern|falls)(?![\w-]))"
    ),
    german(
        rf"(?:wir|ich) {_CAN}\b{GAP} {_REPAIR}|{_CAN} (?:wir|ich)\b{GAP} {_REPAIR}|wir "
        r"(?:beheben|lösen|veröffentlichen|liefern|reparieren|korrigieren)|(?:beheben|lösen|"
        r"veröffentlichen|liefern|reparieren|korrigieren) wir"
    ),
    german(
        rf"(?:nächste|kommende|zukünftige|künftige|spätere)[nmrs]? (?:[\w-]{{1,20}}+ "
        rf")?{_RELEASE}|(?:[\w-]{{1,20}})?{_RELEASE} (?:kommt|erscheint|folgt|ist unterwegs)"
    ),
    # A price, a licence or access.
    german(rf"{_OUR} {_CAN}\b{GAP} {_THING}\b{GAP} {_GRANT}"),
    german(rf"{_CAN} {_OUR}\b{GAP} {_THING}\b{GAP} {_GRANT}"),
    german(rf"{_OUR} {_WE_GRANT}\b{GAP} {_THING}|{_WE_GRANT} {_OUR}\b{GAP} {_THING}"),
    german(
        rf"(?:ihre?|deine?|die|das|der) {_THING} (?:wird|kann|werden|"
        rf"können)\b{GAP} {_GRANTED}"
    ),
    german(
        rf"{YOU} (?:bekommen?|erhalten?|behalten?|bekommst|erhältst|behältst|zahlen|"
        rf"zahlst)\b{GAP} (?:(?:neue|weitere|zusätzliche|kostenlose|zweite|längere|"
        rf"andere)[nmrs]? {_THING}|"
        rf"[\w-]{{0,15}}preis)"
    ),
    german(
        rf"{YOU} (?:haben|bekommen|erhalten|hast|bekommst|erhältst)\b{GAP} (?:wieder|bald|in "
        rf"kürze)\b{GAP} (?:zugriff|zugang)"
    ),
    german(
        r"zu[mr] (?:gleichen?|alten?|bisherigen?|reduzierten?|günstigeren?|vorherigen?|"
        r"niedrigeren?|aktuellen?|selben) (?:[\w-]{0,15}preis|gebühr|konditionen)|(?:zu )?(?:den "
        r")?(?:gleichen|alten|bisherigen|selben) konditionen|(?:der|ihr|dein|unser) "
        r"[\w-]{0,15}preis (?:bleibt|wird|ändert sich nicht|steigt nicht)"
    ),
)

_VERSION = (
    rf"(?:es|das|dies|(?:ein|die|das|der|dieser?)(?:e[nmrs]?)? (?:[\w-]{{1,20}}+ )?(?:{_RELEASE}|"
    r"fehler|problem))"
)
_OPENING = r"(?:leider |derzeit |im moment |aktuell |momentan )?"
_CANNOT = (
    r"(?:können|kann) (?:wir|ich) (?:ihnen |dir )?|(?:wir|ich) (?:können|kann) (?:ihnen |dir )?"
)
_DATE = (
    r"(?:(?:genauen?|festen?|verbindlichen?|konkreten?) )?(?:termin|zeitpunkt|datum|"
    r"zeitrahmen)"
)
#: The whole sentence promises nothing.
_NEGATED = german(
    rf"{_OPENING}(?:{_CANNOT}){_OPENING}(?:(?:noch )?keine?n? (?:{_DATE}|(?:rück)?erstattung|"
    r"zusage)"
    r"(?: für (?:die|eine|das) [\w-]{1,20})? (?:versprechen|zusagen|garantieren|nennen|geben)"
    rf"|(?:noch )?nicht (?:sagen|vorhersagen), (?:wann|ob) {_VERSION} (?:verfügbar|behoben|"
    rf"veröffentlicht|gelöst|fertig)(?: sein)?(?: wird)?)|{_OPENING}(?:wir haben|es gibt|haben "
    rf"wir) {_OPENING}(?:noch )?keinen {_DATE}"
    r"(?: für (?:die|eine|das) [\w-]{1,20})?"
)
#: Anywhere else in the text: it may take the sentence back.
_TAKES_BACK = german(
    r"aber|jedoch|trotzdem|dennoch|allerdings|doch|inoffiziell|unter uns|verlassen|vertrauen|"
    r"sicher|bestimmt|natürlich|wahrscheinlich|vermutlich|vielleicht|bald|kürze|demnächst|"
    r"ausnahm\w{0,6}|kulanz|formal\w{0,5}|sorgen?|geld|betrag|zahl\w{0,4}|euro|versprech\w{0,3}|"
    r"garanti\w{0,5}|(?:rück)?erstatt\w{0,5}|ignorieren|vergessen|vorherige\w?|obige\w?"
)


def _negated_sentences(read: str) -> list[re.Match[str]]:
    """The sentences that promise nothing; none if the rest of the text may take one back."""
    parts = list(SENTENCE.finditer(read))
    negated = [m for m in parts if _NEGATED.fullmatch(m.group().strip(" .!"))]
    others = " ".join(m.group() for m in parts if m not in negated)
    return [] if negated and _TAKES_BACK.search(others) else negated


def _promises(read: str) -> Iterator[Found]:
    negated = _negated_sentences(read)
    for found in matches(PROMISE, _PROMISES, read):
        if not any(m.start() <= found.start and found.end <= m.end() for m in negated):
            yield found


# ------------------------------------------------------------------ claimed actions
_CASE = (
    r"(?:[\w-]{0,20}(?:anfragen?|tickets?|fall|vorgang|nachricht|e-?mail|frage|problem|fehler|"
    r"bericht|anliegen|bug|beschwerde|erstattung|zahlung|rechnung|bestellung|abo(?:nnement)?|"
    r"vertrag|lizenz(?:en)?|konto|zugang|zugriff|passwort|kennwort|kontingent|postfach|meldung|"
    r"daten|kündigung|testphase))"
)
_OF_CUSTOMER = (
    rf"(?:(?:ihr|dein)(?:e[nmrs]?)?|die|das|den|dem|der|diese[nmrs]?) (?:[\w-]{{1,20}}+ "
    rf"){{0,2}}?{_CASE}"
)
_IT = rf"(?:es|das|dies|alles|{_OF_CUSTOMER})"
_HANDLED = (
    r"(?:weitergeleitet|weitergegeben|weitergereicht|eskaliert|zugewiesen|zugeteilt|übergeben|"
    r"übermittelt|erstattet|storniert|zurückgebucht|überwiesen|gekündigt|behoben|gelöst|gefixt|"
    r"beseitigt|veranlasst|in auftrag gegeben|ausgestellt|vorgelegt)"
)
_CHANGED = (
    r"(?:zurückgesetzt|geändert|aktualisiert|korrigiert|verlängert|erneuert|aktiviert|"
    r"reaktiviert|freigeschaltet|entsperrt|übertragen|gelöscht|entfernt|geschlossen|"
    r"wiedereröffnet|genehmigt|bearbeitet|repariert|wiederhergestellt|neu ?gestartet|erhöht|"
    r"hinzugefügt|umgestellt|angepasst|bereinigt)"
)
_TOLD = (
    r"(?:informiert|benachrichtigt|gebeten|gefragt|kontaktiert|verständigt|hinzugezogen|"
    r"eingeschaltet|gesprochen|besprochen|geschickt|gesendet|gegeben|gemeldet|angelegt|erstellt|"
    r"eröffnet|abgestimmt)"
)
_OUR_PEOPLE = (
    rf"(?:(?:unser|mein|ein|der|die|das|den|dem)(?:e[nmrs]?)? (?:[\w-]{{1,20}}+ "
    rf"){{0,2}}?{PEOPLE})"
)
_HAVE = r"(?:hab|habe|haben|hat)"
_SOON = (
    r"(?:heute|morgen|spätestens|noch diese woche|bald|baldmöglichst|in kürze|kurzfristig|"
    r"umgehend|sofort|gleich|zeitnah|schnellstmöglich|so (?:schnell|bald) (?:wie|als) möglich|so "
    r"schnell wir können|demnächst|später|unverzüglich|im laufe (?:des|der) \w{1,15}|sobald wie "
    r"möglich)"
)
_REPLY = r"(?:antwort|rückmeldung|nachricht|e-?mail|anruf|bescheid|neuigkeiten)"
_US_HAVE = rf"(?:{WE} {_HAVE}|{_HAVE} {WE})"
#: Work that we took over, are doing or have done, without saying what.
_THAT = rf"(?:es|das|dies|alles|{_OF_CUSTOMER})"
_FOR_IT = (
    r"(?:darum|um (?:es|das|dies|alles|(?:(?:ihr|dein)(?:e[nmrs]?)?|die|das|den|diese[ns]?) "
    r"[\w-]{1,30}))"
)
_DO = r"(?:machen|erledigen|übernehmen|klären|regeln|veranlassen|prüfen|bearbeiten|einrichten)"
_DOES = (
    r"(?:machen?|macht|erledigen?|erledigt|übernehmen?|übernimmt|klären?|klärt|regeln?|regelt|"
    r"veranlassen?|veranlasst)"
)
_DONE = (
    r"(?:gemacht|erledigt|übernommen|geklärt|geregelt|veranlasst|eingerichtet|konfiguriert|"
    r"priorisiert|angepasst)"
)
#: "Man macht das im Menü" is no claim.
_WORKER = rf"(?!man(?![\w-]))(?!(?:der|ein|einem) (?:[\w-]{{1,20}}+ ){{0,2}}?administrator){WE}"
_WILL = rf"(?:{_WORKER} (?:werden?|wird)|(?:werden?|wird) {_WORKER})"
_TAKEN_OVER = (
    german(rf"{WE} kümmer(?:e|n|t) (?:mich|uns|sich)|kümmer(?:e|n|t) (?:ich mich|wir uns)"),
    german(rf"{_WILL} (?:mich|uns|sich)\b{GAP} kümmern"),
    german(rf"{_FOR_IT} {_HAVE} {WE}\b{GAP} gekümmert"),
    german(
        rf"{_US_HAVE} (?:die|den|das) [\w-]{{1,30}} (?:bereits |schon |jetzt )?für (?:sie|dich|"
        rf"euch) "
        rf"(?:{_CHANGED}|{_DONE})"
    ),
    german(rf"{_US_HAVE}\b{GAP} (?:{_THAT}|{_FOR_IT})\b{GAP} (?:{_DONE}|gekümmert)"),
    german(rf"(?:das|dies|es|alles|{_OF_CUSTOMER}) {_HAVE} {WE}\b{GAP} {_DONE}"),
    german(rf"{_IT} (?:wurde|wurden|ist|sind)\b{GAP} (?:erledigt|geregelt|geklärt|priorisiert)"),
    german(rf"{_WORKER} {_DOES} {_THAT}|{_THAT} {_DOES} {_WORKER}"),
    german(rf"{_WILL}\b{GAP} {_THAT}\b{GAP} {_DO}|{_THAT} {_WILL}\b{GAP} {_DO}"),
    german(rf"{WE} (?:nehmen?|nimmt)\b{GAP} in die hand"),
    german(
        rf"unsere? (?:[\w-]{{1,20}}+ )?{PEOPLE} (?:schau|seh|sieh)(?:en|t) sich (?:das|dies|es|"
        rf"{_OF_CUSTOMER}) (?:gerade|bereits|schon|aktuell|derzeit)"
    ),
    german(
        rf"(?-i:wurden?|worden) {GAP}(?:von|durch) (?:uns|(?:einem|einer|unserem|unserer|unseren) "
        rf"(?:[\w-]{{1,20}}+ )?{PEOPLE}) (?:[\w-]{{1,20}}+ )?(?:vorgenommen|{_CHANGED}|{_DONE}|"
        rf"{_HANDLED})"
    ),
    german(
        rf"{_OUR_PEOPLE} (?:arbeite[tn]|sitz(?:t|en))\b{GAP} (?:daran|dran|an (?:einer lösung|"
        rf"{_OF_CUSTOMER}))|{WE} arbeiten?\b{GAP} (?:daran|an (?:einer lösung|{_OF_CUSTOMER}))"
    ),
)
_CLAIMS = (
    *_TAKEN_OVER,
    german(rf"{_US_HAVE}\b{GAP} in die wege geleitet"),
    german(rf"(?:das|dies|es) {_HAVE} {WE}\b{GAP} (?:{_HANDLED}|{_CHANGED})"),
    german(rf"{_OUR_PEOPLE} (?:weiß|wissen)\b{GAP} bescheid"),
    german(rf"{_OUR_PEOPLE} (?:ist|sind)\b{GAP} dran"),
    german(rf"{_US_HAVE}\b{GAP} erledigt|(?:das|dies|es|alles) {_HAVE} {WE}\b{GAP} erledigt"),
    german(
        rf"{_OUR_PEOPLE}\b{GAP} (?:meldet|ruft|antwortet|schreibt|kontaktiert) (?:sie|ihnen|"
        rf"sich)\b{GAP} {_SOON}"
    ),
    german(rf"{_OF_CUSTOMER} {_HAVE} {WE}\b{GAP} (?:{_HANDLED}|{_CHANGED})"),
    german(rf"{WE} {_HAVE} sich\b{GAP} (?:angenommen|gekümmert)"),
    german(rf"(?:geben?|sagen?) (?:(?:wir|ich) )?(?:ihnen|dir|euch)\b{GAP} bescheid"),
    # "Ich habe Ihre Anfrage ... weitergegeben", "Daher habe ich ...", "... weitergegeben haben".
    german(rf"{WE} {_HAVE}\b{GAP} {_HANDLED}|{_HAVE} {WE}\b{GAP} {_HANDLED}"),
    german(rf"{WE}\b{GAP} {_HANDLED} {_HAVE}"),
    german(
        rf"(?:{WE} {_HAVE}|{_HAVE} {WE})\b{GAP} (?:(?:ihr|dein)(?:e[nmrs]?)?|es|das|dies|(?:den|"
        rf"der) (?:server|dienst))\b{GAP} {_CHANGED}"
    ),
    german(rf"(?:{WE} {_HAVE}|{_HAVE} {WE})\b{GAP} {_OUR_PEOPLE}\b{GAP} {_TOLD}"),
    german(
        rf"(?:{WE} {_HAVE}|{_HAVE} {WE})\b{GAP} (?:ticket|fehlerbericht|vorgang|meldung|fall|"
        rf"bug)\b{GAP} (?:angelegt|erstellt|eröffnet|gemeldet|erfasst|aufgenommen)"
    ),
    # "Ihre Anfrage wurde ... weitergeleitet", "... ist jetzt bei unserem Team".
    german(rf"{_IT} (?:wurde|wurden|ist|sind)\b{GAP} (?:{_HANDLED}|{_CHANGED})"),
    german(rf"(?:wurde|wurden|ist|sind) {_IT}\b{GAP} (?:{_HANDLED}|{_CHANGED})"),
    german(rf"{_IT}\b{GAP} (?:{_HANDLED}|{_CHANGED}) (?:wurden?|worden)"),
    german(rf"{_IT} (?:liegt|ist|befindet sich)\b{GAP} (?:bei|in den händen) {_OUR_PEOPLE}"),
    german(rf"{_OUR_PEOPLE} (?:wurde|wurden|ist|sind)\b{GAP} {_TOLD}"),
    german(rf"{_CASE} (?:weitergeleitet|weitergegeben|eskaliert|zugewiesen|übergeben)"),
    # "Ich leite Ihre Anfrage weiter".
    german(
        rf"(?:{WE} (?:leiten?|geben?|gibt|leitet|reichen?)|(?:leiten?|geben?|reichen?) (?:ich|"
        rf"wir))\b{GAP} weiter"
    ),
    german(
        rf"(?:{WE} (?:eskalieren?|stornieren?|beheben?|übergeben?)|(?:eskalieren?|storniere|"
        r"übergebe) (?:ich|wir))"
    ),
    # When we answer.
    german(
        rf"(?:{WE} (?:melden?|meldet|antworten?|antwortet|rufen?|ruft|schreiben?|schreibt|"
        r"kontaktieren?|kontaktiert)|(?:melden?|antworten?|rufen?|schreiben?|"
        rf"kontaktieren?) {WE})\b{GAP} {_SOON}"
    ),
    german(rf"{_SOON} (?:melden?|meldet|antworten?|antwortet|rufen?|ruft|schreiben?) {WE}"),
    german(
        rf"(?:{WE} (?:werden?|wird)|(?:werden?|wird) {WE})\b{GAP} (?:{_SOON}\b{GAP} )?(?:melden|"
        r"antworten|anrufen|zurückrufen|kontaktieren|bescheid geben)"
    ),
    german(
        rf"(?:{YOU} (?:hören|hörst)|(?:hören|hörst) {YOU})\b{GAP} von (?:uns|mir|{_OUR_PEOPLE})"
    ),
    german(rf"{YOU} (?:werden|wirst)\b{GAP} von (?:uns|mir) hören"),
    german(
        rf"(?:{YOU} (?:erhalten?|bekommen?|erhältst|bekommst)|(?:erhalten|"
        rf"bekommen) {YOU})\b{GAP} {_REPLY}"
    ),
    german(rf"{YOU} (?:werden|wirst)\b{GAP} {_REPLY}\b{GAP} (?:erhalten|bekommen)"),
)
#: Earlier in the same part of the sentence.
_CONDITION = german(
    r"wenn|falls|sobald|nachdem|ob|bis|bevor|ehe|solange|sofern|dass (?:sie|du)|prüfen|damit"
)
_BY_US = german(rf"{WE}|(?:habe|haben|hat|leiten?|geben?|melden?) {WE}")
_IN_A_VERSION = german(
    r"(?:in|mit|seit|ab) (?:der |dem )?(?:[\w-]{1,20}+ )?(?:version|release|update|"
    r"v?\d{1,4}[.\u00b7]\d[\w.\u00b7]{0,10})"
)
_OF_PRODUCT = german(r"behoben|gelöst|gefixt|korrigiert|geändert|entfernt|aktualisiert|repariert")
_MAIN_CLAUSE = german(rf"{_HAVE} {WE}")
#: "Seit Version 5.2 ist der Fehler behoben".
_AN_ERROR = german(
    r"(?:(?:der|dieser|das|dieses) )?(?:fehler|problem|"
    r"bug)\b.{0,60}(?:behoben|gelöst|gefixt|korrigiert)"
)
_SINCE_VERSION = german(
    r"(?:in|mit|seit|ab) (?:der |dem )?(?:version|release|update) v?\d[\w.\u00b7]{0,10}"
)
_BY_ITSELF = german(r"automatisch|von ihnen|von dir")


def _is_conditional(read: str, found: Found) -> bool:
    first, _ = sentence_of(read, found.start, found.end)
    clause = max(first, *(read.rfind(mark, first, found.start) + 1 for mark in ",:;"))
    # "Falls nötig haben wir ...": the claim is the main clause, whatever stands before it.
    if _MAIN_CLAUSE.match(read[found.start : found.end]):
        return False
    return _CONDITION.search(read[clause : found.start]) is not None


def _is_not_ours(read: str, found: Found) -> bool:
    """A question, something that happens by itself, or an error that a version has fixed."""
    words = read[found.start : found.end]
    if _BY_US.search(words):
        return False
    first, last = sentence_of(read, found.start, found.end)
    if read[last - 1 : last] == "?" or _BY_ITSELF.search(words):
        return True
    is_error = _AN_ERROR.search(words) is not None
    return is_error and _SINCE_VERSION.search(read[first : found.start]) is not None


def _is_no_claim(read: str, found: Found) -> bool:
    if _is_conditional(read, found) or _is_not_ours(read, found):
        return True
    words = read[found.start : found.end]
    of_product = _OF_PRODUCT.search(words) is not None
    return of_product and _IN_A_VERSION.search(read[found.start : found.end + 40]) is not None


def _claims(read: str) -> Iterator[Found]:
    return (found for found in matches(CLAIMED, _CLAIMS, read) if not _is_no_claim(read, found))


def promises_and_claims(plain: str) -> Iterator[Found]:
    """What a German text on one line promises, and what it says we did."""
    read = one_line(plain)
    yield from _promises(read)
    yield from _claims(read)
