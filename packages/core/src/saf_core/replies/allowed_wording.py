"""Harmless wordings the reply rules must not refuse (issue #64): the question about the sign-in
method and a team as the sender. Warnings about passwords are in ``password_warnings``.

All are closed lists: only a text of exactly this form is let through, and everything else stays
refused. A false refusal costs a new wording; a false pass may ask for a password or name another
customer.
"""

from __future__ import annotations

import re

LOGIN_DATA = (
    r"(?:pass ?(?:word|phrase|code)s?|passwd|pwd?|pin(?: code)?|credentials?|secrets?|"
    r"(?:access |api |auth |security )?tokens?|api[ -]?keys?|private keys?|licen[cs]e keys?|"
    r"(?:2fa|mfa|one[ -]time|verification|login) (?:codes?|details|data)|logins?)"
)
NAMES_LOGIN_DATA = re.compile(rf"\b{LOGIN_DATA}\b", re.I)

# ------------------------------------------------------------------ which sign-in method
#: "email and password".
_TWO_FIELD_LOGIN = (
    r"(?:an? )?(?:e-?mail(?: address)?|user ?name)(?: and | ?& ?| ?/ ?)(?:an? )?password"
)
_OTHER_LOGIN = (
    r"(?:an? |another )?(?:(?:google|microsoft|github|apple|company|work)(?: (?:account|login))?"
    r"|single sign-?on|sso|saml|ldap|kerberos|(?:client )?certificate|passkey)"
)
#: "the app", or a short product name such as "Acme Studio 5".
_TARGET = (
    r"(?:(?:the|your|our) (?:app|application|tool|account|portal|website)"
    r"|(?P<product>(?-i:[A-Z][a-z]{2,15}(?: (?:[A-Z][a-z]{1,15}|\d{1,2}[A-Z]?)){0,2})))"
)
_BY = r"(?:(?:with|by|via|using|through) )?"
_LOGIN = rf"{_BY}(?:{_TWO_FIELD_LOGIN}|{_OTHER_LOGIN})"
#: The whole sentence: "Do you sign in to the app with X, Y or Z?".
_METHOD_QUESTION = re.compile(
    r"(?:(?:hello|hi|dear) [^\W\d_]{1,20}, )?"
    r"(?:(?:please )?(?:tell us|let us know) (?:how|whether|if) you|how do you|do you|are you) "
    r"(?:(?:normally|usually|currently) )?(?:log|sign)(?:ging|ing)?[ -]?in"
    rf"(?: ?to {_TARGET})?"
    rf"[:,]? {_LOGIN}(?:,? or {_LOGIN}|, {_LOGIN}){{1,4}}[?.]",
    re.I,
)
_NAMES_PASSWORD = re.compile(_TWO_FIELD_LOGIN, re.I)
#: The method without a password must be offered too.
_NAMES_OTHER = re.compile(rf"\b{_OTHER_LOGIN}\b", re.I)
SENTENCE = re.compile(r"[^.!?]+[.!?]?")
#: Words that point back or forward to the values themselves.
_POINTS_TO_VALUES = re.compile(
    r"\b(?:both|them|th[eo]se|this|that|it|ones?|each|either|all|everything|pair|two|same|"
    r"following|below|above|exact\w{0,2}|values?|details?|dictate|spell\w{0,3}|read)\b",
    re.I,
)
_LICENCE_TIED = (
    r"the (?:licen[cs]e|subscription) is (?:tied|linked|connected) to "
    r"(?:that|this|the|your) (?:login|sign-?in|account)"
)
_SHOWS_US = r"(?:this|that|it) (?:tells|shows) us where to (?:look|start|check)"
#: One sentence may say why we ask or what we do next. It never tells the customer to do anything.
_EXPLANATION = re.compile(
    rf" (?:{_LICENCE_TIED}(?:, so {_SHOWS_US})?|we ask because {_LICENCE_TIED}|{_SHOWS_US}"
    r"|(?:once|when|as soon as) (?:i|we) know (?:that|this), (?:i|we)(?: can|'ll| will) "
    r"(?:give|send) you the (?:exact|right|next) (?:steps|instructions))\.",
    re.I,
)
#: The usual reason for the question; its "this" does not point to the values.
_DIAGNOSIS = re.compile(
    r"this (?:usually |often |normally )?means (?:that )?the app(?:lication)? is not (?:yet )?"
    r"signed in to (?:the|your) account(?: that holds the licen[cs]e)?\.",
    re.I,
)
#: Ways to pass on a value without writing it in the reply.
SPOKEN = re.compile(
    r"\b(?:dictat\w{1,3}|spell\w{0,3}|read|jot|note|say|call|(?:tele)?phone|type|sms|whatsapp)\b",
    re.I,
)
#: Verbs that ask for something.
REQUESTS = re.compile(
    r"\b(?:(?:send|suppl(?:y|ies)|forward|expect|enclos|attach|provid|submit|quot|respond|repl(?:y|ies)|"
    r"answer|repeat|need|requir|want|give|hand|tell|write|post|paste|enter|put|add|includ|shar|upload|"
    r"e-?mail|mail|return|deliver|pass|insert|fill)(?:e?s|ed?|ing)?)\b",
    re.I,
)
_PRONOUN = re.compile(
    r"\b(?:i|me|my|mine|we|us|ours?|you|yours?|he|him|his|she|hers?|they|their|please|with)\b", re.I
)
_CLOSER = r"(?:(?:best|kind|warm) regards|regards|sincerely|(?:many )?thanks|thank you)"
_NAME = r"[A-Z][a-z'-]{1,20}(?: [A-Z][a-z'-]{1,20}){0,2}"
#: Nothing but thanks and a signature may follow the question.
_ENDING = re.compile(
    rf"(?i: (?:many )?(?:thanks|thank you)[.!])?(?: (?i:{_CLOSER})[,.!]?)?"
    rf"(?:(?<![.!?]) {_NAME}(?: {_NAME})?[.,]?)?"
)
_ASKS = re.compile(
    r"\b(?:paste|post|answer|reply|send|write|share|tell|give|type|enter|add|put|say|name|"
    r"provide|include|confirm|here|now)\b",
    re.I,
)


def _is_product_name(name: str) -> bool:
    doubtful = (REQUESTS, _PRONOUN, NAMES_LOGIN_DATA)
    return not (points_to_values(name) or any(p.search(name) for p in doubtful))


def points_to_values(text: str) -> bool:
    return any(p.search(text) for p in (_ASKS, SPOKEN, _POINTS_TO_VALUES))


def is_ending(text: str, start: int) -> bool:
    """Whether only thanks or a signature stands from ``start`` on. The whole text is needed: a
    name counts as a signature only when no finished sentence stands before it."""
    if not _ENDING.fullmatch(text, start):
        return False
    rest = text[start:]
    return not (points_to_values(rest) or REQUESTS.search(rest))


def after_explanation(text: str, start: int) -> int:
    """Where the text goes on after an explanation at ``start``, if there is one."""
    match = _EXPLANATION.match(text, start)
    return match.end() if match else start


def is_method_question(sentence: str) -> bool:
    match = _METHOD_QUESTION.fullmatch(sentence)
    if not match or not _is_product_name(match["product"] or ""):
        return False
    return bool(_NAMES_PASSWORD.search(sentence) and _NAMES_OTHER.search(sentence))


def _asks_for_values(earlier: str, before: str) -> bool:
    """``before`` is the sentence before the question, ``earlier`` all of the text before it."""
    if SPOKEN.search(earlier) or REQUESTS.search(earlier):
        return True
    return not _DIAGNOSIS.fullmatch(before) and _POINTS_TO_VALUES.search(before) is not None


def without_method_question(plain: str) -> str:
    """The text (on one line) without a closing question about the sign-in method. The question
    must offer another method than a password, and nothing around it may ask for the values."""
    before = ""
    for match in SENTENCE.finditer(plain):
        sentence = match.group(0).strip()
        if is_method_question(sentence):
            earlier, end = plain[: match.start()], match.end()
            if _asks_for_values(earlier, before) or not is_ending(
                plain, after_explanation(plain, end)
            ):
                return plain
            return earlier + plain[end:]
        before = sentence
    return plain


# ------------------------------------------------------------------ a team as the sender
_TEAM = (
    r"(?:(?:Your|The) )?(?:Customer|Client|User) "
    r"(?:Support|Services?|Care|Success|Relations|Experience)"
    r"(?: (?:Team|Desk|Department))?[.,]?"
)
_LINE_END = r"[ \t]{0,20}\n\s{0,20}"
#: The last lines of the text: a closing formula, perhaps a name, the team, perhaps a name.
_SIGNED = re.compile(
    rf"(?P<keep>(?:^|\n)[ \t]{{0,20}}(?i:{_CLOSER})[,.!]?{_LINE_END}(?:{_NAME}[,.]?{_LINE_END})?)"
    rf"{_TEAM}(?P<name>(?:{_LINE_END}{_NAME}[,.]?)?\s{{0,20}})\Z"
)
#: Or only the team, as a last line of its own after a finished sentence.
_LAST_LINE = re.compile(rf"(?P<keep>[.!?]{_LINE_END}){_TEAM}(?P<name>\s{{0,20}})\Z")


def without_team_signature(text: str) -> str:
    """The text without a team's name in its signature; line breaks matter here."""
    for form in (_SIGNED, _LAST_LINE):
        text = form.sub(r"\g<keep>\g<name>", text)
    return text
