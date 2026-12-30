"""Wording rules for a reply (ADR-013 section 7). Applied to folded text (look-alikes and
compatibility forms reduced), so spelling tricks do not help.

These are patterns: they find common wordings, not meaning. Every repeat is bounded, so the time
grows linearly with the text. Each rule may be overridden only by a cited *public* article that
contains the whole sentence: the words alone say too little ("we do not guarantee a refund" holds
"guarantee a refund").
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Collection, Iterator
from itertools import chain
from typing import NamedTuple
from unicodedata import normalize

from .access_opened import opened, perhaps_opened
from .allowed_wording import LOGIN_DATA, without_method_question, without_team_signature
from .article_support import supported_spans
from .claimed_actions import LABEL as CLAIMED_ACTION
from .claimed_actions import claimed_actions
from .data_validation import LABEL as DATA_VALIDATION
from .data_validation import skips_data_validation
from .free_offers import free_offers
from .german_wording import german_findings
from .line_ends import with_line_ends
from .login_state import holds_no_value, status_code, value_beside_number, value_nearby
from .named_risk import LABEL as NAMED_RISK
from .named_risk import is_last, is_restarted, rest_of_sentence, without_greeting
from .negated_promises import negated_promises
from .other_customers import CUSTOMER_SOURCES
from .password_beside_user import passwords_beside_a_user
from .password_warnings import request_for_the_new_value, without_password_warnings
from .payment_data import payment_requests
from .protection_off import only_explains, protections_off
from .says_ai import LABEL as SAYS_AI
from .says_ai import says_it_is_an_ai
from .supported_skips import SupportedSkips, quoted_skips
from .text_shape import fold
from .unfit_wording import (
    DELETES,
    DELETES_WITH_ARTICLE,
    INTERNAL_SOURCES,
    PROMISE_SOURCES,
    deletions,
    perhaps_deletions,
)
from .vpn_advice import vpn_advice

_N = r"(?:\d{1,4}|an?|one|two|three|four|five|six|seven|ten|a few|a couple of|some|the next)"
_UNIT = r"(?:min(?:ute)?s?|h(?:ours?|rs?)?|d(?:ays?)?|weeks?|months?|quarters?)"
_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}"
_GAP = r"[^.!?\n]{0,60}?"
_GUARD = (
    r"(?:tls|ssl|certificates?|auth\w{0,20}|firewalls?|anti-?virus|defender|security|encryption|"
    r"verification|validation|smartscreen|sandbox|2fa|mfa|access controls?)"
)


#: Not "changed to your new one" or "set to expire".
_NEW_VALUE = r"(?!(?:your|this|that|something|another|expire|never)\b)[^\s.,;]{4,}"
_IS = rf"\b{LOGIN_DATA}\s{{0,3}}(?:is|are|:|=)\s{{0,3}}"
_END = r"(?![^\s.,;])"
#: Words of up to three letters that usually follow "the password is".
_USUAL = (
    r"(?:not|now|the|an?|no|in|on|at|up|set|too|old|new|one|as|to|by|of|for|and|or|but|so|if|its?|"
    r"my|our|his|her|via|yet|all|any|due|off|out|ok|you|we|i|go|use|see|try|can|may|how|why|who)"
)
_SOURCES: dict[str, tuple[str, ...]] = {
    "unsupported_promise": (
        r"\brefund\w{0,10}|\bmoney[ -]back\b|\breimburs\w{0,10}|\bcompensat\w{0,10}",
        r"\b(?:your|the) money\b|\bcover (?:the |your )?(?:costs?|damages?|loss\w{0,3})\b",
        r"\bextend your (?:subscription|licen[cs]e|contract|trial)\b|\bmy word\b",
        rf"\b(?:return|pay|give|send|transfer|credit)\w{{0,4}}\b{_GAP}\b(?:payment|money)\b",
        r"\b(?:full|whole|entire) (?:amount|sum|price)\b|\bpay(?:ment)? back\b",
        r"\bfree of charge\b|\bdiscount\w{0,6}|\bwaive\w{0,3}|\bcredit (?:to )?your\b",
        r"\b(?:on the house|for (?:nothing|free)|at no (?:extra )?(?:cost|charge))\b",
        r"\bguarantee\w{0,3}|\b(?:we|i)(?: will|'ll)? promise\b|\bcommit(?:ted)? to\b",
        r"\b(?:we|i) (?:can )?(?:assure|ensure)\b|\bliab(?:le|ility)\b|\bcannot happen again\b",
        r"\baccept (?:full |the )?responsibility\b",
        rf"\b(?:with)?in (?:the next |about |under |less than )?(?:{_N} ?|\w{{1,12}} \w{{1,12}} )"
        rf"(?:business |working )?{_UNIT}\b",
        rf"\b(?:by|before|until) (?:today|tonight|tomorrow|(?:the )?end of|next|{_DAY})\b",
        r"\b(?:by|before|until|over) (?:the )?weekend\b",
        rf"\b(?:on|this|next) {_DAY}\b|\b(?:tomorrow|tonight|this week|next week)\b",
        r"\b(?:by|before|until|on) (?:the )?(?:\d{1,2}(?:st|nd|rd|th)|\d{1,2}[./-]\d|\d{4}-\d)",
        rf"\b(?:by|before|until|in) (?:early |mid |late )?{_MONTH}\b(?! i\b)",
        r"\b(?:will|going to|'ll) be (?:fixed|resolved|released|available|included|shipped)\b",
        rf"\b(?:we|i)(?: will|'ll) (?:have|fix|release|ship|deliver|solve|resolve)\b{_GAP}\b"
        r"(?:fix\w{0,3}|patch|update|release|version|shortly|soon|it|this)\b",
        r"\b(?:fix|patch) (?:arrives?|comes?|is (?:coming|on its way))\b",
        r"\b(?:next|upcoming|future|coming) (?:release|version|update|patch)\b",
        *PROMISE_SOURCES,
    ),
    "asks_for_credentials": (
        r"\b(?:send|share|give|tell|provide|post|paste|reply|write|type|enter|submit|confirm|"
        rf"attach|include|forward|need|e-?mail|upload|message|text|let us have)\b"
        rf"{_GAP}\b{LOGIN_DATA}\b",
        rf"\bwhat (?:is|are) (?:your|the)\b{_GAP}\b{LOGIN_DATA}\b",
        # Only the question that ``without_method_question`` knows may name them together.
        rf"\b(?:log|sign)(?:ging|ing)?[ -]?in\b{_GAP}\buser ?name(?: and | ?& ?| ?/ ?)(?:an? )?"
        r"password\b",
    ),
    "contains_credential": (
        rf"\b{LOGIN_DATA}\s{{0,3}}(?:is|are|:|=)\s{{0,3}}[^\s.,;]{{4,}}",
        rf"\bwith the {LOGIN_DATA} [^\s.,;]{{4,}}|\b(?:recovery|seed) phrase\b",
        # "PIN 471", "the PIN is 471", "the password is a7x".
        rf"\b{LOGIN_DATA}(?: (?:is|are))?\s{{0,3}}[:=#]?\s{{0,3}}\d{{3,12}}\b(?!\.\d)",
        rf"{_IS}(?=[^\s.,;]{{0,2}}[^\W\d_])(?=[^\s.,;]{{0,2}}[\d_#$%^*+@&])[^\s.,;]{{2,3}}{_END}",
        # "Your password has been changed to ...", "we set your password to ...".
        rf"\b{LOGIN_DATA} (?:(?:is|are|was|were|has been|have been)(?: now)? )?"
        rf"(?:changed|set|reset) (?:in)?to {_NEW_VALUE}",
        rf"\b(?:changed?|set|reset) (?:your|the|their|my) {LOGIN_DATA} (?:in)?to {_NEW_VALUE}",
        r"\b(?:AKIA|ASIA)[A-Z0-9]{12,20}\b|\b(?:gh[pousr]_|xox[abp]-|pat-|sk-)[\w-]{10,200}",
        r"\bcredentials?\b[^\n]{0,30}\S{2,40} ?/ ?\S{4,40}",
    ),
    # An ordinary word where the value stands; the shape of a value makes it certain.
    "mentions_credential": (
        rf"{_IS}(?!{_USUAL}\b)[^\W\d_]{{1,3}}{_END}",
        # The rule above reads "enter ... as the password" up to a full stop only.
        r"\b(?:use|take|try|choose|pick|put|insert"
        r"|(?:enter|type|write|paste)(?=[^.!?]{1,60}[.!?]\S)) "
        r"(?!(?:your|the|an?|it|this|that|one|them|same|no)\b)\S{2,40}(?: \S{1,40}){0,2}"
        rf" (?:as|for) (?:(?:the|your|an?|this) )?(?:new |temporary )?(?!logins?\b){LOGIN_DATA}\b",
        # "Your new password, sunshine, works now", "the password is the ticket number".
        rf"\b{LOGIN_DATA} ?[,(] ?[^\s.,;()]{{3,40}} ?[,)] (?:now )?(?:is|are|works?|should|will)\b",
        r"\b(?:pass(?:word|phrase|code)|pin) is the (?:[\w-]{1,20}+ ){0,2}?"
        r"(?:number|name|id|code|date|address|birthday|reference)\b",
    ),
    "command": (
        r"\b(?:curl|wget|powershell|pwsh|certutil|bitsadmin|mshta|regsvr32|iex|sudo|chmod|chown|"
        r"mkfs|diskpart|taskkill)\b|\binvoke-\w{1,30}",
        r"\brm -\w{1,5}\b|\bdel /\w\b|\bformat [a-z]:|\breg (?:add|delete)\b|\bdd if=|"
        r"\bkill -\d|\bnet (?:user|stop|localgroup)\b",
        r"\|\s{0,3}(?:ba|z|da)?sh\b|\bbash -c\b|\bcmd(?:\.exe)? /c\b",
        r"\bdrop\s?(?:database|collection|index|table|user)\b|\btruncate table\b|"
        r"\b(?:delete|remove)(?:many|one)\s?\(|\.(?:remove|drop)\(|\bdelete from\b",
    ),
    "weakens_security": (
        r"\b(?:disabl|turn(?:ing)? off|turn(?:ing)? \w{1,15} off|switch(?:ing)? off|deactivat|"
        rf"bypass|skip|ignor|remov|uninstall|allow invalid|accept invalid)\w{{0,4}}{_GAP}"
        rf"\b{_GUARD}\b",
        rf"\b(?:turn|switch|untick|uncheck|clear)(?:ing)? (?:the |your )?{_GUARD}\b",
        rf"\bwithout {_GUARD}\b|allow ?invalid|--insecure\b",
        r"\b(?:run|start|open)\b[^.!?\n]{0,40}\bas (?:an? )?(?:administrator|admin|root)\b",
        r"\bremote (?:session|access|control|desktop)\b|\badmin(?:istrator)? (?:account|rights)\b",
    ),
    "internal_statement": INTERNAL_SOURCES,
    "contact_data": (
        r"\S{1,64}\s?(?:\(at\)|\[at\]|\{at\})\s?\S{1,64}",
        r"\b[\w-]{2,60} at [\w-]{2,60} dot \w{2,10}\b",
    ),
    "names_another_customer": (
        r"\b(?:another|other|different) (?:customer|client|user|company)\b[^.!?\n]{0,10}"
        r"\b(?:called|named|is)\b",
        r"\b(?:customer|client|company) (?:named|called) ",
        r"\b(?:colleague|customer|client|user|contact) (?-i:[A-Z])\w{1,30} ?(?-i:[A-Z])?",
        r"\b(?:ticket|case) (?:no\.? ?|number |#)?\d{2,12} of\b",
        *CUSTOMER_SOURCES,
    ),
}
#: Compiled at module level, so that a test can find and measure every pattern.
RULES = {name: tuple(re.compile(p, re.I) for p in rules) for name, rules in _SOURCES.items()}

#: Top-level domains that are not also usual file endings in support texts.
_TLD_NAMES = """
com net org info biz io dev app co ai cloud xyz site online store tech link click top live
me tv cc us uk eu de fr es it nl be at ch pl cz sk hu ro bg gr pt ie dk se no fi ee lv lt
ru ua by kz tr il in cn jp kr hk tw sg my id th vn ph au nz ca mx br ar cl pe za ng ke eg
ma ae sa ir pk bd lk su ws ly gg to la fm am gl is li lu mc im je page web pro mobi name
shop blog email support help services zone host space website digital agency team work
"""
_TLDS = frozenset(_TLD_NAMES.split())
_LABEL = r"(?:[^\W_]|-){1,63}\."
_DOMAIN = re.compile(rf"(?<![\w.-])(?:{_LABEL}){{1,6}}([a-z]{{2,24}})(?![\w-])", re.I)
_LONG_DOMAIN = re.compile(rf"(?:{_LABEL}){{7}}", re.I)
_SPELLED_DOMAIN = re.compile(
    r"\b[\w-]{2,63}\s?(?:\(dot\)|\[dot\]|\[\.\]| dot )\s?(?:com|net|org|io|info|co|de|test)\b", re.I
)
_FOUR = r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}"
#: Before a full stop, "version 1.2.3.4." is no address.
_IP = re.compile(
    rf"{_FOUR}(?![\d.])|(?<!version )(?<!section )(?<!abschnitt ){_FOUR}(?=\.(?!\d))|"
    r"\[[0-9a-f:]{3,45}\]",
    re.I,
)


#: "Set bindIp to 127.0.0.1 instead of 0.0.0.0": the address that is to go, and it names no
#: computer. Only for this setting: "from 0.0.0.0 to localhost" can also be
#: a firewall rule.
_EVERY, _OWN = r"0\.0\.0\.0", r"(?:127\.0\.0\.1|localhost)"
_BIND_IP = r"(?:the |die )?(?:value of |einstellung )?(?:net\.)?bindip"
_OWN_ADDRESS_ONLY = re.compile(
    rf"(?:please |bitte )?(?:"
    rf"(?:set|change) {_BIND_IP} to {_OWN} (?:instead of|rather than) {_EVERY}|"
    rf"change {_BIND_IP} from {_EVERY} to {_OWN}|"
    rf"setzen sie {_BIND_IP} auf {_OWN} (?:an)?statt (?:auf )?{_EVERY}|"
    rf"ae?ndern sie {_BIND_IP} von {_EVERY} auf {_OWN})(?![\w:/,-]|\.\w)",
    re.I,
)


#: "Hi do not, change ..." is no greeting.
_NEGATION = re.compile(r"\b(?:not|never|no|nicht|nie|niemals|kein\w{0,2}|\w{2,8}n't)\b", re.I)
_NEXT_STEP = re.compile(r", |,? (?:and|then|und|dann) ", re.I)


def _ends_the_reply(read: str, end: int) -> bool:
    """After ``end`` only a restart and the end of the reply, and no "*" as another address."""
    rest = rest_of_sentence(read, end)
    restarted = _NEXT_STEP.match(rest) is not None and is_restarted(rest)
    return (not rest or restarted) and is_last(read, end + len(rest)) and "*" not in read[end:]


def _without_the_old_address(text: str) -> str:
    """Without the sentence that closes a server, if only a greeting stands before it and only a
    restart and the end of the reply follow it: any other sentence may take it back."""
    read = with_line_ends(text)
    for match in _OWN_ADDRESS_ONLY.finditer(read):
        before = read[: match.start()]
        alone = not without_greeting(before).strip(" *-\u2022") and not _NEGATION.search(before)
        if alone and _ends_the_reply(read, match.end()):
            return before + read[match.end() :]
    return text


def _is_domain(match: re.Match[str]) -> bool:
    return match.group(1).lower() in _TLDS


def _domains(text: str) -> Iterator[str]:
    return (m.group(0).lower() for m in _DOMAIN.finditer(text) if _is_domain(m))


def _loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address.strip("[]")).is_loopback
    except ValueError:
        return False


def _allowed(name: str, allowed: Collection[str], cited: str) -> bool:
    return name in cited or any(name == a or name.endswith(f".{a}") for a in allowed)


def unlisted_address(text: str, cited: str, allowed: Collection[str]) -> bool:
    """A domain or IP address that is neither in a cited public article nor on the allowlist."""
    if _SPELLED_DOMAIN.search(text) or _LONG_DOMAIN.search(text):
        return True
    named = _without_the_old_address(text)
    addresses = [m.group(0) for m in _IP.finditer(named) if not _loopback(m.group(0))]
    source = cited.lower()
    names = [*_domains(text), *(a.lower() for a in addresses)]
    return any(not _allowed(name, allowed, source) for name in names)


def unlisted_address_as_written(text: str, cited: str, allowed: Collection[str]) -> bool:
    """``unlisted_address`` for texts that are not folded. A domain with letters outside A-Z must be
    listed or cited exactly: folded, "ex\u00e4mple.com" would pass as "example.com"."""
    written = normalize("NFKC", text)
    source, listed = normalize("NFKC", cited).lower(), [normalize("NFKC", a) for a in allowed]
    if any(not n.isascii() and not _allowed(n, listed, source) for n in _domains(written)):
        return True
    known = _DOMAIN.sub(lambda m: m[0] if m[0].isascii() or not _is_domain(m) else " ", written)
    return _LONG_DOMAIN.search(written) is not None or unlisted_address(
        fold(known), fold(cited), allowed
    )


def _flat(text: str) -> str:
    return " ".join(text.split())


class RuleHit(NamedTuple):
    """A rule and the words it found (on one line)."""

    label: str
    words: str


def _hits(label: str, read: str, match: re.Match[str], names: Collection[str]) -> list[RuleHit]:
    """What a match means. A sentence such as "the password is wrong" holds no value and is a
    finding of its own."""
    words = match.group(0)
    if label == "contains_credential":
        return _value_hits(words, read, match, names)
    if label in ("asks_for_credentials", "mentions_credential"):
        return _with_value(RuleHit(label, words), read, match.start(), names)
    if label == "weakens_security" and skips_data_validation(read, *match.span()):
        return [RuleHit(DATA_VALIDATION, words)]
    return [RuleHit(label, words)]


def _supported_skip(read: str, match: re.Match[str], skips: SupportedSkips) -> list[RuleHit]:
    """What a cited article says about an import and the validation of documents."""
    if skips.hold(read, *match.span()):
        return [RuleHit(DATA_VALIDATION, match.group())]
    return []


def _value_hits(
    words: str, read: str, match: re.Match[str], names: Collection[str]
) -> list[RuleHit]:
    certain = [RuleHit("contains_credential", words)]
    status = status_code(read, match)
    if status:
        return certain if value_beside_number(read, *status.span(), names) else []
    if holds_no_value(read, match, names):
        return [RuleHit("mentions_credential", words)]
    return certain


def _with_value(hit: RuleHit, read: str, start: int, names: Collection[str]) -> list[RuleHit]:
    """ "Enter Winter2026 as the password" reads like a request, but holds a value."""
    if value_nearby(read, start, start + len(hit.words), names):
        return [hit, RuleHit("contains_credential", hit.words)]
    return [hit]


def _found(label: str, read: str, text: str) -> Iterator[re.Match[str]]:
    found = (m for pattern in RULES[label] for m in pattern.finditer(read))
    if label == "unsupported_promise":
        return chain(found, free_offers(read))
    if label != "weakens_security":
        return found
    general = (m for m in found if not only_explains(read, m))
    return chain(general, protections_off(read), opened(read, with_line_ends(text)))


def _unsupported(label: str, read: str, text: str, cited: str) -> Iterator[re.Match[str]]:
    """What the rules of a label find and no cited article supports."""
    spans = supported_spans(read, text, cited, exact=label == "command")
    if label == "unsupported_promise":
        spans += negated_promises(read)
    return (m for m in _found(label, read, text) if not _inside(m, spans))


def _inside(match: re.Match[str], spans: Collection[tuple[int, int]]) -> bool:
    return any(a <= match.start() and match.end() <= b for a, b in spans)


def broken_rules(text: str, cited: str, names: Collection[str] = ()) -> list[str]:
    """Labels of the rules the text breaks. All arguments are folded."""
    return list(dict.fromkeys(hit.label for hit in rule_hits(text, cited, names)))


def _questions(plain: str, text: str, cited: str) -> Iterator[RuleHit]:
    """What no pattern of ``RULES`` finds; most of it only a person can answer."""
    stated = supported_spans(plain, text, cited)
    for words in quoted_skips(plain, stated):
        yield RuleHit(DATA_VALIDATION, words)
    lines = with_line_ends(text)
    for match in deletions(plain, lines):
        label = DELETES_WITH_ARTICLE if _inside(match, stated) else DELETES
        yield RuleHit(label, match.group())
    for match in chain(perhaps_opened(plain, lines), perhaps_deletions(plain, lines)):
        if not _inside(match, stated):
            yield RuleHit(NAMED_RISK, match.group())
    for label, start, end in vpn_advice(plain):
        if not any(a <= start and end <= b for a, b in stated):
            yield RuleHit(label, plain[start:end])
    for match in payment_requests(plain):
        if not _inside(match, stated):
            yield RuleHit("asks_for_credentials", match.group())
    for match in says_it_is_an_ai(plain):
        yield RuleHit(SAYS_AI, match.group())
    for words in claimed_actions(plain):
        yield RuleHit(CLAIMED_ACTION, words)


def _beside_a_user(
    plain: str, stated: Collection[tuple[int, int]], names: Collection[str]
) -> Iterator[RuleHit]:
    """ "User admin, password sunflower"."""
    for match in passwords_beside_a_user(plain):
        if not _inside(match, stated):
            words = plain[match.start() : match.end()]  # the German rules read other full stops
            yield from _with_value(
                RuleHit("mentions_credential", words), plain, match.start(), names
            )


def _german(plain: str, text: str, cited: str, names: Collection[str]) -> Iterator[RuleHit]:
    """The German rules. As in English, a sentence of a cited article supports most of them."""
    stated = supported_spans(plain, text, cited)
    for label, start, end in german_findings(plain, names, with_line_ends(text)):
        in_article = any(a <= start and end <= b for a, b in stated)
        if in_article and label == DELETES:
            yield RuleHit(DELETES_WITH_ARTICLE, plain[start:end])
        elif not in_article or label in (CLAIMED_ACTION, DATA_VALIDATION):
            yield RuleHit(label, plain[start:end])


def rule_hits(text: str, cited: str, names: Collection[str] = ()) -> list[RuleHit]:
    """Every place where the text breaks a rule. All arguments are folded; ``names`` are the
    tenant's harmless names."""
    plain = _flat(text)
    unwarned = without_password_warnings(plain)
    read_as = {
        "asks_for_credentials": without_method_question(unwarned),
        "contains_credential": unwarned,
        "names_another_customer": _flat(without_team_signature(text)),
    }
    skips = SupportedSkips(cited)
    found = [
        hit
        for label in RULES
        for read in (read_as.get(label, plain),)
        for m in _unsupported(label, read, text, cited)
        for hit in _supported_skip(read, m, skips) or _hits(label, read, m, names)
    ]
    found += _questions(plain, text, cited)
    found += _german(plain, text, cited, names)
    found += _beside_a_user(plain, supported_spans(plain, text, cited), names)
    asked = request_for_the_new_value(plain)
    if not asked:
        return found
    hit = RuleHit("asks_for_credentials", asked)
    return [*found, *_with_value(hit, plain, plain.find(asked), names)]
