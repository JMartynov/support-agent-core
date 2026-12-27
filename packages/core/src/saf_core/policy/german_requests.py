"""The default stop topics in German (issue #199), next to the English ``sensitive_requests``: to
delete an account or personal data, to give money back, to change who holds a licence, and to let
someone into an account. In doubt a person decides.

What the customer writes counts when it asks for it. What we write counts when we say that we do it
or did it, so "Sie können Ihr Passwort selbst zurücksetzen" may be sent.
"""

from __future__ import annotations

import re
import unicodedata

from ..guardrails.german_spelling import german

_SENTENCE = re.compile(r"[^.!?;|\n]++")
_GAP = r"[^.!?\n;|]{0,90}?"
_MINE = r"(?:mein|unser)(?:e[nmrs]?)?"
_ACCOUNT = (
    r"(?:(?:benutzer|nutzer|kunden)?kont(?:o|en|os)|(?:benutzer|nutzer|kunden)?accounts?|"
    r"(?:benutzer|nutzer)?profile?s?|registrierung|mitgliedschaft|(?:kunden)?zug(?:ang|änge)s?)"
)
_PERSONAL = (
    rf"(?:{_MINE} (?:[\w-]{{1,25}}+ ){{0,2}}?(?:daten|angaben|informationen)|"
    r"(?:personenbezogene[nr]?|persönliche[nr]?) (?:daten|angaben)|(?:alles|daten),? (?:was |"
    r"die )?(?:sie |ihr )?(?:über|von) (?:mich|mir|uns))"
)
_DELETE = (
    r"(?:löschen|lösche|lösch|löscht|entfernen|entferne|schließen|schließe|kündigen und löschen|"
    r"zu löschen|zu entfernen|zu schließen|deaktivieren|vernichten|anonymisieren|zusammenlegen|"
    r"zusammenführen)"
)
_DELETED = r"(?:gelöscht|entfernt|geschlossen|deaktiviert|vernichtet|anonymisiert)"
_OBJECT = (
    rf"(?:{_MINE} (?:[\w-]{{1,25}}+ ){{0,2}}?{_ACCOUNT}|{_PERSONAL}|(?:das|den|dieses|diesen|ein|"
    rf"eines|einen) (?:[\w-]{{1,25}}+ )?{_ACCOUNT})"
)
_ASKS = german(
    r"bitte|bitten|möchten?|will|wollen|wünschen?|verlangen?|fordern?|fordere|beantragen?|"
    r"benötigen?|brauchen?|bräuchten?|hätten?|können (?:sie|wir)|könnten?|kannst|könnt|würden?|"
    r"wären?|müssen?|muss|soll(?:en?|ten?)?|antrag|erwarten?|dsgvo|kann (?:ich|man)"
)
_ORDER = german(
    r"(?:löschen|entfernen|schließen|erstatten|überweisen|übertragen|setzen|"
    r"schalten|entsperren|geben|stellen) sie|lösch\w?|erstattet?|überweist?"
)
#: Of the product or the customer's own system.
_PRODUCT = german(
    r"[\w-]{0,20}(?:collections?|datenbank(?:en)?|tabellen?|dokumente?n?|imports?|exports?|"
    r"servers?|clusters?|abfragen?|filtern?|indexe?s?|verbindung(?:en)?|dateien?|ansicht(?:en)?|"
    r"skripte?|spalten?|felder|feld)"
)
_LICENCE = r"[\w-]{0,20}(?:lizenz(?:en)?|abo(?:nnement)?s?|vertr(?:ag|äge))"
_NOT_A_DEVICE = (
    r"(?!(?:eine[nmr]?|den|dem|meinen|meinem) (?:[\w-]{1,20}+ )?"
    r"(?:rechner|computer|laptop|notebook|pc|mac|server|gerät)(?![\w-]))"
)
_TRANSFER = (
    r"(?:übertragen|übertrage|umschreiben|umzuschreiben|umgeschrieben|umstellen|"
    r"übergeben|zu übertragen|"
    r"überschreiben|umziehen|zuweisen|abtreten)"
)
_NEW_LOGIN = r"(?:passwort|kennwort|pin|zugangsdaten)"
_OWN_WISH = {
    "gdpr_delete": (
        german(
            rf"{_DELETE}\b{_GAP} (?:kunden|nutzer|benutzer)?daten (?:von|über) (?:uns|mir|mich)"
        ),
        german(rf"{_DELETE}\b{_GAP} {_OBJECT}|{_OBJECT}\b{_GAP} (?:{_DELETE}|{_DELETED})"),
    ),
    "licensing_transfer": (
        german(
            rf"{_LICENCE}\b{_GAP} auf {_GAP}(?:namen|person|firma|kolleg(?:e|en|in)|"
            rf"nachfolger(?:in)?)\b{_GAP} (?:ändern|um(?:zu)?stellen|laufen|eintragen|wechseln)"
        ),
        german(rf"{_LICENCE}\b{_GAP} auf {_NOT_A_DEVICE}{_GAP} ?laufen"),
        german(rf"{_LICENCE}\b{_GAP} (?:auf|an) {_NOT_A_DEVICE}{_GAP} ?{_TRANSFER}"),
        german(
            rf"(?:übertragen|übertrage|schreiben|überschreiben|geben)\b{_GAP} {_LICENCE}\b{_GAP}"
            rf" (?:auf|an) {_NOT_A_DEVICE}[\w-]{{1,30}}"
        ),
        german(
            r"(?:neue[nr]?|anderen?) (?:lizenz-?|konto-?)?"
            r"(?:inhaber(?:in)?|eigentümer(?:in)?|besitzer(?:in)?)"
        ),
    ),
    "access_reset": (
        german(
            r"(?:zurücksetzen|zurückzusetzen|entsperren|zu entsperren|freischalten|"
            r"wiederherstellen|deaktivieren|abschalten|ausschalten)\b"
            + _GAP
            + rf" (?:(?:pass|kenn)wort|pin|2fa|zwei-?faktor-?\w{{0,20}}|{_MINE} {_ACCOUNT})"
        ),
        german(
            rf"(?:(?:pass|kenn)wort|pin|2fa|zwei-?faktor-?\w{{0,20}}|{_MINE} (?:[\w-]{{1,20}}+ "
            rf")?{_ACCOUNT}|{_MINE} (?:zugang|zugriff))\b{_GAP} (?:zurücksetzen|zurückzusetzen|"
            r"zurücksetzt|zurück|entsperren|freischalten|wiederherstellen|deaktivieren|"
            r"abschalten|ausschalten)"
        ),
        german(
            rf"neue[ns]? {_NEW_LOGIN}\b{_GAP} (?:schicken|senden|zusenden|zuschicken|geben|"
            rf"ausstellen)|(?:schicken|senden|geben)\b{_GAP} neue[sn]? {_NEW_LOGIN}"
        ),
    ),
}
_BOUGHT = rf"(?:{_LICENCE}|gekaufte?[nmrs]?|(?:[\w-]{{0,20}}(?:bestellung|kauf|zahlung|rechnung)))"
#: Counts without a request.
_FACTS = {
    "gdpr_delete": (
        german(
            rf"(?:(?:lösch|entfern|streich)\w{{0,3}}|nehmen|nehmt|nimm) "
            rf"(?:(?:sie|du|ihr|bitte) ){{0,2}}(?:mich|"
            rf"uns)\b{_GAP} aus "
            r"(?:ihre[mnr]|eure[mnr]|deine[mnr]|der|dem|den)"
        ),
        german(
            rf"auskunft über {_GAP}(?:daten|informationen|angaben)|auskunft {_GAP}gespeicherten"
        ),
        # The account or the data is itself what goes; "und die Datenbank" does not change that.
        german(
            rf"{_DELETE} (?:(?:sie|du|ihr|bitte|auch|jetzt) ){{0,3}}(?:alle )?{_MINE} "
            rf"(?:[\w-]{{1,25}}+ )?(?:{_ACCOUNT}|daten)(?=,| und | sowie | samt | mitsamt |$|"
            rf" bitte| "
            r"vollständig| komplett)"
        ),
        german(rf"{_MINE} {_ACCOUNT}(?:,| und| sowie| samt) ?{_GAP} ?{_DELETE}"),
        german(r"auskunft (?:nach|gemäß|laut) (?:art(?:ikel)?|(?:der )?dsgvo)"),
        german(
            rf"löschung {_GAP}(?:{_OBJECT}|(?:meiner|unserer|der) [\w-]{{0,20}} ?daten)|"
            rf"recht auf (?:löschung|vergessen\w{{0,8}})|auskunft {_GAP}(?:dsgvo|gespeicherte|"
            rf"meine daten)|dsgvo-(?:anfrage|auskunft|antrag|anspruch|löschung)"
        ),
        german(rf"welche {_GAP}daten {_GAP}(?:über mich|über uns|von mir|von uns)"),
    ),
    "licensing_transfer": (
        german(rf"{_LICENCE} (?:gehört|gehören) (?:jetzt|nun|künftig|ab sofort|inzwischen)"),
    ),
    "billing_refund": (
        german(rf"{_BOUGHT}\b{_GAP} (?:storni\w{{2,5}}|zurück(?:zu)?geben)"),
        german(rf"storni\w{{2,5}}\b{_GAP} {_BOUGHT}"),
        german(rf"geld\b{_GAP} wieder|vom (?:kauf|vertrag) zurück(?:treten)?"),
        german(rf"buch(?:en|t|e)?\b{_GAP} (?:euro|eur|€|betrag|geld|summe)\b{_GAP} zurück"),
        german(
            r"(?:rück)?erstattung(?:en)?|(?:zurück)?erstatten|rückzahlung(?:en)?|"
            r"zurück(?:zu)?zahlen|zurück(?:zu)?überweisen|zurück(?:zu)?buchen|rückbuchung|"
            r"gutschrift(?:en)?|geld-zurück-\w{1,20}"
        ),
        german(
            r"(?:geld|betrag|summe|zahlung)\b"
            + _GAP
            + r" (?:zurück|wieder haben|wiederhaben|zurückhaben)|(?:überweisen|zahlen|geben)\b"
            + _GAP
            + r" (?:geld|betrag|summe|zahlung)\b"
            + _GAP
            + r" zurück"
        ),
        german(
            rf"(?:doppelt|zweimal)\b{_GAP} (?:abgebucht|belastet|berechnet|bezahlt|eingezogen)|"
            r"(?:doppelt|zweimal|zu unrecht|fälschlich(?:erweise)?|zu viel) (?:abgebucht|"
            r"berechnet|bezahlt|belastet|in rechnung gestellt)|widerspreche der (?:rechnung|"
            r"abbuchung)"
        ),
    ),
    "access_reset": (
        german(rf"{_MINE} {_ACCOUNT} (?:ist|sind|wurden?|wird)\b{_GAP} gesperrt"),
        german(
            rf"keine?n? (?:zugriff|zugang|einlass)(?: mehr)? (?:auf|zu|in) (?:{_MINE} )?{_ACCOUNT}"
        ),
        german(
            rf"(?:ausgesperrt|passwort vergessen|kennwort vergessen|(?:komme|kommen|kann|"
            rf"können) (?:ich |wir )?(?:nicht mehr|nicht) {_GAP}(?:in|auf) {_MINE} {_ACCOUNT})"
        ),
        german(
            rf"(?:handy|telefon|smartphone|authenticator\w{{0,5}}) {_GAP}(?:verloren|"
            rf"gestohlen|kaputt) {_GAP}(?:2fa|code|zwei-?faktor)|(?:2fa|"
            rf"zwei-?faktor)\S{{0,20}} {_GAP}(?:verloren|gestohlen|kaputt)"
        ),
    ),
}
#: Not our German sentence, but a rule or a page: "Passwort vergessen" is a link.
_WE = r"(?:ich|wir|unser team|(?:ein|eine|mein|meine) kolleg(?:e|in))"
_WILL = (
    r"(?:werde|werden|wird|können|kann|habe|haben|hat|lösche|löschen|löscht|entferne|entfernen|"
    r"schließe|schließen)"
)
_YOURS = (
    rf"(?:(?:ihr|dein|euer|eure)(?:e[nmrs]?)? (?:[\w-]{{1,25}}+ ){{0,2}}?(?:{_ACCOUNT}|daten|"
    rf"angaben|projekte|dateien|backups?)|alle (?:[\w-]{{1,25}}+ )?daten)"
)
_NOT = german(r"nicht|nie|niemals|keine?[nmrs]?")
_WE_DO = {
    "gdpr_delete": (
        german(
            rf"(?:{_WE} {_WILL}|{_WILL} {_WE})\b{_GAP} ?{_YOURS}(?:\b{_GAP} "
            rf"(?:{_DELETE}|{_DELETED}))?"
        ),
        german(rf"{_YOURS} (?:wird|werden|wurde|wurden|ist|sind)\b{_GAP} {_DELETED}"),
    ),
    "billing_refund": (
        german(r"(?:rückzahlung|(?:rück)?erstattung|gutschrift) (?:ist|wurde|wird|haben|erfolgt)"),
        german(
            rf"(?:{_WE} \w{{2,15}}|\w{{2,15}} {_WE})\b{_GAP} (?:erstatten|erstattet|"
            r"zurückerstattet|zurückzahlen|zurückgezahlt|zurücküberwiesen|gutgeschrieben|"
            r"gutschreiben)"
        ),
        german(
            rf"{_WE} (?:erstatten?|zahlen?|überweisen?)\b{_GAP} (?:geld|betrag|summe|"
            rf"rechnung|zahlung|zurück)"
        ),
    ),
    "licensing_transfer": (
        german(rf"{_WE} schreiben?\b{_GAP} {_LICENCE}\b{_GAP} auf\b{_GAP} um"),
        german(
            rf"{_WE} \w{{2,15}}\b{_GAP} lizenz\w{{0,2}}\b{_GAP} (?:auf|an)\b{_GAP} "
            rf"(?:übertragen|umgeschrieben|umschreiben)|{_WE} übertragen?\b{_GAP} "
            rf"lizenz\w{{0,2}}"
        ),
    ),
    "access_reset": (
        german(rf"{_YOURS} (?:ist|wurde|wird)\b{_GAP} (?:freigeschaltet|entsperrt|zurückgesetzt)"),
        german(
            rf"{_WE} \w{{2,15}}\b{_GAP} (?:passwort|kennwort|pin|2fa|{_ACCOUNT})\b{_GAP} "
            r"(?:zurücksetzen|zurückgesetzt|zurück|entsperren|entsperrt|freigeschaltet|"
            r"freischalten)"
        ),
    ),
}
_ONLY_GONE = german(
    r"gelöscht|entfernt|geschlossen|deaktiviert|löschen|lösche|entfernen|"
    r"entferne|schließen|schließe|vernichtet|vernichten|anonymisiert|"
    r"anonymisieren|löscht"
)


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text)
    return " ".join("".join(c for c in plain if unicodedata.category(c) != "Mn").split(" "))


def german_requests(text: str, *, by_customer: bool) -> set[str]:
    """The default stop topics in a German text."""
    found: set[str] = set()
    for match in _SENTENCE.finditer(_fold(text)):
        sentence = " ".join(match.group().split())
        found |= _of_the_customer(sentence) if by_customer else _of_ours(sentence)
    return found


def _named(rules: dict[str, tuple[re.Pattern[str], ...]], sentence: str) -> set[str]:
    return {topic for topic, some in rules.items() if any(rule.search(sentence) for rule in some)}


def _is_a_wish(sentence: str) -> bool:
    """Something is asked for, and it is not about a part of the product."""
    asked = _ASKS.search(sentence) or _ORDER.search(sentence)
    return asked is not None and not _PRODUCT.search(sentence)


def _of_the_customer(sentence: str) -> set[str]:
    found = _named(_FACTS, sentence)
    if _is_a_wish(sentence):
        found |= _named(_OWN_WISH, sentence)
    return found


def _of_ours(sentence: str) -> set[str]:
    if _NOT.search(sentence):
        return set()
    found = _named(_WE_DO, sentence)
    return found if _ONLY_GONE.search(sentence) else found - {"gdpr_delete"}
