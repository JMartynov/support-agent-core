"""A request for the data of a card or a bank account (issue #230), in English and in German. The
same question for the engineer as a request for login data.

"Never send us your card number" passes as a whole sentence, unless one of the next two sentences
may take it back. So does an entry in the customer portal, which does not reach us.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .german_credentials import requests_for
from .german_text import german

_CARD = r"(?:(?:credit|debit|bank|payment|visa|master) ?)?cards?"
_PART = (
    r"(?:numbers?|details|data|information|code|security code|expir(?:y|ation)(?: date)?|digits|"
    r"pin)"
)
_CARD_DATA = (
    rf"(?!numbers? of cards)(?:{_CARD} {_PART}|(?:cvv|cvc|cv2)(?: (?:code|number))?|"
    rf"{_PART} (?:[\w-]{{1,20}}+ ){{0,3}}?(?:of|on|from|for) (?:(?:the|your|this) )?{_CARD}|"
    rf"(?:photo|picture|scan|image|copy) of (?:the|your) {_CARD}|"
    r"(?:three|four|last) digits on the back|"
    r"iban|bank (?:account )?(?:number|details|data)|your bank account|account and routing number|"
    r"routing number|sort code)"
)
_GAP = r"[^.!?\n]{0,60}?"
_ENGLISH = tuple(
    re.compile(rf"(?<![\w-])(?:{pattern})(?![\w-])", re.I)
    for pattern in (
        r"(?:send|share|give|tell|provide|post|paste|reply|write|confirm|attach|include|forward|"
        r"need|"
        r"e-?mail|(?<!the )(?<!an )(?<!a )(?<!error )(?:text|message)|dictate|read out|"
        rf"let us (?:have|know))\b{_GAP} {_CARD_DATA}",
        # "The digits on the back of the card are also required".
        rf"(?!iban\b){_CARD_DATA} (?:(?:is|are) (?:also |still )?(?:required|needed|missing)|"
        r"(?:must|should) be (?:sent|given|provided)|would help)",
        rf"(?:what|which) (?:is|are) (?:your|the)\b{_GAP} ?{_CARD_DATA}",
        rf"(?:may|can|could) (?:i|we) (?:please )?(?:have|get)\b{_GAP} {_CARD_DATA}",
    )
)
_GERMAN_CARD = r"(?:(?:kredit|bank|debit|giro|ec-?|visa-?)?karte)"
_WORD = r"(?!(?:nicht|nie|niemals|keine?)(?![\w-]))[\w-]{1,20}+"
_GERMAN_CARD_DATA = (
    r"(?:(?:kredit|bank|debit|giro|ec-?|visa-?)?karten-?(?:nummern?|daten|informationen|"
    r"prüfnummer|prüfziffern?|code)|(?:nummer|daten|ablaufdatum|gültigkeitsdatum|prüfnummer|"
    r"prüfziffern?|sicherheitscode|ziffern|angaben) (?:[\w-]{1,20}+ ){0,4}?"
    rf"(?:der|ihrer|deiner|dieser|zur|zu ihrer) {_GERMAN_CARD}|cvv|cvc|iban|bankverbindung|"
    rf"bankdaten|"
    r"kontodaten|kontoverbindung|bankkontonummer|bankkonto|bankleitzahl|"
    rf"(?:foto|bild|scan|kopie) (?:ihrer|der|von ihrer|von der) {_GERMAN_CARD})"
)
_GERMAN_PASSIVE = german(
    rf"{_GERMAN_CARD_DATA} (?:{_WORD} ){{0,4}}?(?:benötigt|gebraucht)|"
    rf"(?:ihre |die )(?:bankverbindung|bankdaten|kontodaten|kartendaten|kartennummer) (?:würden?|"
    rf"wird|werden) (?:uns|mir) {_WORD} ?(?:{_WORD} ){{0,3}}?helfen|"
    rf"(?:müssen|muss|sollten?) (?:uns|mir) (?:{_WORD} ){{0,3}}?{_GERMAN_CARD_DATA} "
    r"(?:geschickt|gesendet|genannt|mitgeteilt) werden"
)
_GERMAN = (*requests_for(_GERMAN_CARD_DATA), _GERMAN_PASSIVE)
#: The whole sentence.
_WARNING = re.compile(
    r"(?:(?:(?:please )?(?:never|do not|don't)|you (?:do not|don't) (?:need|have) to|"
    r"there is no need to) (?:send|share|give|tell|post|e-?mail|write|include) "
    r"(?:us )?(?:any |your |the )?"
    rf"{_CARD_DATA}(?: (?:to|with) us| by e-?mail(?: or (?:in the )?chat)?| here|"
    r" in (?:this|the) (?:ticket|chat))?|"
    rf"we (?:do not|don't|never) (?:need|ask for) (?:any |your |the )?{_CARD_DATA})",
    re.I,
)
_NO = r"(?:niemals|nie|nicht)"
_GERMAN_DATA = r"(?:ihre |deine |die )?[\w-]{3,30}"
_GERMAN_WARNING = german(
    rf"(?:bitte )?(?:senden|schicken|geben|nennen|schreiben|teilen) (?:sie|du) (?:uns )?(?:bitte )?"
    rf"(?:{_NO} {_GERMAN_DATA}|{_GERMAN_DATA} {_NO}|keine [\w-]{{3,30}})(?: per e-?mail| mit)?|"
    rf"wir (?:brauchen|benötigen) (?:{_GERMAN_DATA} nicht|keine [\w-]{{3,30}})|"
    rf"{_GERMAN_DATA} (?:brauchen|benötigen) wir nicht|"
    rf"sie (?:müssen|brauchen) uns {_GERMAN_DATA} nicht (?:zu )?(?:mitteilen|nennen|senden|"
    r"schicken|geben|mitzuteilen)"
)
_TAKES_BACK = re.compile(
    r"\b(?:it|them|but|instead|except|only|enough|sufficient|suffices?|will do|reicht|reichen|"
    r"genugt|genugen|ausreich\w*|phone|chat|form|call|link|"
    r"es|sie(?= (?:uns|mir|bitte|in|per|am))|aber|jedoch|sondern|stattdessen|nur|telefon\w*|"
    r"formular\w*|"
    r"anruf\w*)\b",
    re.I,
)
_TO_US = re.compile(
    r"\b(?:us|me|we|i|reply|ticket|chat|e-?mail|uns|mir|wir|ich|antwort\w*|mail)\b", re.I
)
_PORTAL = re.compile(
    r"\b(?:(?:in|on|under) (?:the|your) (?:[\w-]{1,20} )?(?:portal|account page|shop|checkout)|"
    r"(?:im|in ihrem) (?:[\w-]{1,20} )?[\w-]{0,15}(?:portal|shop|konto))\b",
    re.I,
)
#: The name of a field in a database: "an index on the field iban".
_A_FIELD = re.compile(
    r"\b(?:field|column|key|attribute|property|feld|spalte|attribut|schlussel) "
    r"[\"'\u201c\u201e\u2018]?(?:iban|cvv|cvc)$",
    re.I,
)
_VALUE_OF = re.compile(r"\b(?:value|contents?|entry|wert|inhalt|eintrag)\b", re.I)
_IS_WRONG = re.compile(r"\b(?:says?|shows?|means?) that (?:the|your) iban$", re.I)
_END = re.compile(r"[.!?](?=\s|$)")
_NEAR = 300


def _sentence(read: str, match: re.Match[str]) -> tuple[int, int]:
    lowest = max(0, match.start() - _NEAR)
    ends = [m.end() for m in _END.finditer(read, lowest, match.start())]
    end = _END.search(read, match.end(), match.end() + _NEAR)
    return (ends[-1] if ends else lowest), (end.end() if end else match.end() + _NEAR)


def _is_warning(read: str, first: int, last: int) -> bool:
    sentence = read[first:last].strip(" .!")
    if not (_WARNING.fullmatch(sentence) or _GERMAN_WARNING.fullmatch(sentence)):
        return False
    following = _END.split(read[last : last + _NEAR], maxsplit=2)[:2]
    return not any(map(_TAKES_BACK.search, following))


def _is_a_name(words: str) -> bool:
    if _IS_WRONG.search(words):
        return True
    return _A_FIELD.search(words) is not None and _VALUE_OF.search(words) is None


def _is_no_request(read: str, match: re.Match[str]) -> bool:
    first, last = _sentence(read, match)
    if _is_warning(read, first, last) or _is_a_name(read[first : match.end()]):
        return True
    sentence = read[first:last]
    return _PORTAL.search(sentence) is not None and _TO_US.search(sentence) is None


def payment_requests(read: str) -> Iterator[re.Match[str]]:
    """Requests for the data of a card in a text on one line."""
    for rule in (*_ENGLISH, *_GERMAN):
        yield from (match for match in rule.finditer(read) if not _is_no_request(read, match))
