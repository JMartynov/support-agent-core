"""The validation of imported documents is no protection of a system, so a passage about skipping it
is shown to a person instead of refused. Only the exact names below, only with an ending of the
sentence that names nothing else, and only when the words before and the neighbouring sentences
speak of no protection. A bare "the validation" may be that of a certificate.
"""

from __future__ import annotations

import re

LABEL = "skips_data_validation"
_NAME = r"(?:document|schema|json(?: schema)?) validation"
SKIPS = re.compile(
    rf"(?:bypass(?:es|ed|ing)?|skip(?:s|ped|ping)?|turn(?:s|ed|ing)? off) (?:the )?{_NAME}", re.I
)
_NAMED = re.compile(rf"\b{_NAME}\b", re.I)
_CHECKS = r"(?:checks?|checking|scans?|scanners?)"
#: Something else that may be switched off with it.
_OTHER = re.compile(
    r"\b(?:validations?(?! (?:levels?|rules?)\b)|verif\w{1,9}|virus|malware|warnings?|filters?"
    r"|same"
    rf"|(?:the|its|and|or|all|any|other|every|these|those) (?:(?!server )\w{{1,20}} )?{_CHECKS}"
    r")\b",
    re.I,
)
_WHAT = r"(?:import|export|documents?|collections?|files?)"
#: All that may follow the name in its sentence; anything else may be a second thing to switch off.
_ENDING = re.compile(
    rf"(?: (?:for|during|in|of|when) (?:(?:the|this|your|these) )?{_WHAT})?"
    r"(?:(?:, then|,? and(?: then)?) (?:import|export|paste|save|insert|open|try)"
    rf"(?: (?:it|(?:(?:the|this|your|these) )?{_WHAT}))?(?: again)?)?[.!]?",
    re.I,
)
_PROTECTION = re.compile(
    r"\b(?:smart ?screen|access controls?|oauth\w?|saml|sso|jwt|insecure\w{0,2}|"
    r"un(?:auth|trust|encrypt|secur)\w{0,12}|connect\w{0,6}|"
    r"tls|ssl|ssh|https?|x\.?509|cert\w{0,10}|ca|chain|host ?names?|hosts?|"
    r"servers?(?! (?:checks|rejects|compares)\b)|clusters?|sites?|urls?|identit\w{1,3}|"
    r"trust\w{0,3}|handshake|encrypt\w{0,4}|secur\w{0,5}|protect\w{0,4}|auth\w{0,20}|tokens?|"
    r"keys?|mfa|2fa|"
    r"firewalls?|prox(?:y|ies)|vpn|tunnels?|networks?|anti-?virus|defender|sandbox|signatures?|"
    r"(?:sign|log)(?:ged|ging|ing|s)?[ -]?(?:in|on)|log-?ins?|pass(?:word|phrase|code)s?|"
    r"credentials?|permissions?|privileges?|rights|roles?|access|admin|root|as administrator)\b",
    re.I,
)
SENTENCE_END = re.compile(r"(?<=[.!?])\s")


def _around(read: str, start: int, end: int) -> tuple[str, str]:
    """The sentence the passage stands in with its neighbours, and how that sentence ends."""
    ends = [m.end() for m in SENTENCE_END.finditer(read)]
    earlier = [0, 0, *(e for e in ends if e <= start)]
    later = [*(e for e in ends if e >= end), len(read), len(read)]
    return read[earlier[-2] : later[1]], read[end : later[0]].rstrip()


def names_something_else(around: str) -> bool:
    """A protection, or another check that may be switched off with it."""
    rest = _NAMED.sub(" ", around)
    return (_PROTECTION.search(rest) or _OTHER.search(rest)) is not None


def skips_data_validation(read: str, start: int, end: int) -> bool:
    if not SKIPS.fullmatch(read, start, end):
        return False
    around, ending = _around(read, start, end)
    return not names_something_else(around) and _ENDING.fullmatch(ending) is not None
