"""Phone numbers without "+": ``0049 170 ...`` and ``0170 ...`` (issue #76).

Ids, sizes and rows of a table are written in the same way, often with zeros in front. So a cue
word such as "phone" or "call me" must stand next to the number. Without one, only two shapes are
clear enough: a prefix in brackets, and a number with a country code alone on its line.
"""

from __future__ import annotations

import re

_MARKER = "[REDACTED:PHONE]"
_LEFT = r"(?<![\w+#=*%$/\\])(?<!\w[.:,-])"  # not inside a word, a path, a decimal or an id
_RIGHT = r"(?![\w%]|[-/:.,]\w)"
_COUNTRY = (
    r"(?:1|7|2[07]|3[0-469]|4[013-9]|5[1-8]|6[0-6]|8[1246]|9[0-58]"
    r"|(?:2[1-689]|3[578]|42|5[09]|6[7-9]|8[058]|9[679])\d)"
)
#: 9 to 15 digits that start with one or two zeros.
_NUMBER = re.compile(
    rf"{_LEFT}(?:\(0[1-9]\d{{0,4}}\)|\(00[1-9]\d{{0,2}}\)|0)"
    rf"(?:[ \u00a0()./-]{{0,3}}\d){{5,14}}{_RIGHT}"
)
_BRACKETS = re.compile(
    rf"\(0[1-9]\d{{1,4}}\) ?\d{{2,8}}(?:[ -]\d{{2,5}}){{0,3}}"
    rf"|00{_COUNTRY} ?\(0\) ?[1-9]\d{{0,4}}(?:[ /-]?\d){{4,9}}"
)
_WITH_COUNTRY = re.compile(rf"00{_COUNTRY}([ -])[1-9]\d{{0,4}}(?:[ /-]\d{{2,8}}){{1,4}}")
_NO_PHONE = re.compile(r"\d\d?([-./ ])\d\d?\1(?:19|20)\d\d|\d{1,3}(?:\.\d{1,3}){3}(?!\.?\d)")

_CUE = (
    r"(?:\b(?:(?:telefon|mobil(?:funk|telefon)?|handy|ruf|fax|tel)(?:nummer|nr)|"
    r"contact(?: phone)? (?:number|no)|"
    r"tele(?:phone|fon|fono)|t\u00e9l(?:\u00e9phone)?|appelez|appeler|joignable|me joindre|"
    r"mon (?:portable|num\u00e9ro)|portable(?= ?:)|r\u00fcckruf|callback number|"
    r"mob(?=[.:])|ph(?=\.? ?:)|my cell|"
    r"festnetz(?:nummer)?|durchwahl|"
    r"ruf(?:en|t)?(?: (?:sie|mich|uns|bitte|gern)){1,3} an|erreichbar|"
    r"tel\u00e9fono|phone|mobile|mobil|m\u00f3vil|"
    r"cellphone|cell(?=\.| ?:)|handy|landline|fax|tel|whats ?app|rufnummer|my number|meine nummer|"
    r"(?<!api )(?<!rpc )(?<!function )(?<!system )(?<!procedure )(?<!remote )(?<!method )call|dial|"
    r"(?:ring|reach|text)(?= (?:me|us|him|her|them)\b)|anrufen|erreichen)"
    # "T: 030 ..." at the start of a line, as in a signature
    r"|(?:\A|(?<=[\n|]))[ >]{0,3}[tmf](?=[.:]))"
)
#: Words that may stand between the cue and the number. Any other word breaks the link:
#: "the phone app shows error 0170 1234567".
_FILLER = (
    r"(?:numbers?|nummer|no|nr|me|us|him|her|them|mich|uns|sie|moi|nous|au|le|der|est|lautet|portable|back|is|ist|are|was|on|at|via|by|under|unter|auf|my|our|your|the|"
    r"meine?|office|direct|private|work|home|business|new|now|please|bitte|mobile|cell|phone|or|and|tel)"
)
_SAID_BEFORE = re.compile(
    rf"{_CUE}(?:[\s.:=()*_-]{{1,4}}+{_FILLER}\b){{0,5}}+[\s.:=()*_-]{{0,4}}\Z", re.I
)
#: "Sie erreichen mich ab 9 Uhr unter 0170 ..."
_REACHED_AT = re.compile(r"\berreich(?:en|bar)\b[^\n.!?]{0,40}\bunter[ :]{1,3}\Z", re.I)
#: "unter 0170 ... an", but not "unter 0170 ... an Position 3"
_UNDER = re.compile(r"\bunter(?: (?:der|dieser|folgender))?(?: (?:ruf)?nummer)?[ :]{1,3}\Z", re.I)
_CALL = re.compile(
    r" an(?=[ \t]*(?:[.,;!?)]|\r?\n|\Z)| (?:und|oder|bitte)\b)"
    r"| (?:zu )?erreichen\b| (?:bin|ist|sind)\b[^\n.!?]{0,40}\berreichbar\b",
    re.I,
)
#: French "port." is a mobile phone, and a mobile number starts with 06 or 07.
_PORTABLE = re.compile(r"\bport\.[ :]{0,3}\Z", re.I)
_FRENCH_MOBILE = re.compile(r"(?:0|0033 ?(?:\(0\) ?)?)[67](?:[ .-]?\d\d){4}")
_ANOTHER = re.compile(
    rf"{re.escape(_MARKER)}[ \n]?[,/;|]?(?:[ \n]?\b(?:or|and|oder|und|ou|et|bzw\.?))?"
    r"(?:[ \n]?\b(?:also|alternatively|auch|alternativ|aussi|on|at|unter|au))?[ \n]?\Z",
    re.I,
)
_SAID_AFTER = re.compile(r" ?\( ?(?:mobile|phone|cell|tel|fax|landline|handy|mobil)\b", re.I)
_REACH = 80


def mask_national_phones(text: str) -> str:
    kept: list[str] = []
    done = 0
    for number in _NUMBER.finditer(text):
        before = (_MARKER if done else "") + text[
            max(done, number.start() - _REACH) : number.start()
        ]
        if _is_phone(text, number, before):
            kept += [text[done : number.start()], _MARKER]
            done = number.end()
    return "".join([*kept, text[done:]])


def _is_phone(text: str, number: re.Match[str], before: str) -> bool:
    if not _may_be_phone(number):
        return False
    behind = text[number.end() : number.end() + _REACH]
    return _said(before, number, behind) or _clear(text, number)


def _may_be_phone(number: re.Match[str]) -> bool:
    """And neither a date nor an address of a host."""
    written = number.group()
    return sum(map(str.isdigit, written)) >= 9 and not _NO_PHONE.match(written.lstrip("("))


def _said(before: str, number: re.Match[str], behind: str) -> bool:
    return _cued(before, behind) or _by_shape(before, number, behind)


def _cued(before: str, behind: str) -> bool:
    return bool(_SAID_BEFORE.search(before) or _ANOTHER.search(before) or _SAID_AFTER.match(behind))


def _by_shape(before: str, number: re.Match[str], behind: str) -> bool:
    """Words that are a cue only together with what follows them."""
    if _UNDER.search(before):
        return bool(_REACHED_AT.search(before) or _CALL.match(behind))
    return bool(_PORTABLE.search(before) and _FRENCH_MOBILE.fullmatch(number.group()))


def _clear(text: str, number: re.Match[str]) -> bool:
    before = text[max(0, number.start() - _REACH) : number.start()]
    behind = text[number.end() : number.end() + _REACH]
    line_before, line_behind = re.split(r"[\r\n]", before)[-1], re.split(r"[\r\n]", behind)[0]
    if _BRACKETS.fullmatch(number.group()):
        return not re.search(r"\d", line_before + line_behind)
    return (
        _WITH_COUNTRY.fullmatch(number.group()) is not None
        and not (line_before + line_behind).strip(" \t>")
        and not _next_to_numbers(before, behind)
    )


def _next_to_numbers(before: str, behind: str) -> bool:
    """A line above or below starts with a number too, masked or not: a column."""
    lines = [*before.splitlines()[-2:-1], *behind.splitlines()[1:2]]
    return any(re.match(r"[ \t>]{0,6}(?:\d|\[REDACTED:)", line) for line in lines)
