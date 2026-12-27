"""Advice that opens a system instead of switching a protection off (issue #230): trust every
certificate, the root role, listening everywhere, a password in plain text, no SELinux, and
remote access for us. English; the German side is ``german_access_opened``, and a VPN has its own
module, ``vpn_advice``. Refused like the advice in ``protection_off``.

Only an order or a proposal counts. "Which role does the user have?", "the server listens on all
interfaces", "do not trust all certificates" and advice towards the safe setting ("your own address
instead of 0.0.0.0") pass. Warnings are read in ``named_risk``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .allowed_wording import LOGIN_DATA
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
    rest_of_sentence,
    sentence_start,
    warning,
)

_Q = "[\"'\u2018\u2019\u201c\u201d)(]{0,2}"
#: A word between, but none that turns the meaning round.
_W = r"(?:(?!(?:not|never|no|without)\b)[^\s.!?;]{1,30}+ )"
_SOFTWARE_OPTIONS = (
    r"(?:trustservercertificate|trust_?all_?\w{0,20}|insecure_?skip_?verify|(?:tls|ssl)insecure)"
    r"(?: ?[:=] ?(?:true|yes|1))?",
    r"reject_?unauthorized ?[:=] ?(?:false|0)",
    r"--?bind_?ip_?all|bindipall ?[:=] ?true",
    r"setenforce (?:0|permissive)",
    r"selinux ?[:=] ?(?:disabled|permissive|off|0)",
)
_MAY = r"(?:can|could|may|might|should|must|has to|have to|needs? to)"
_ALL_CERTIFICATES = rf"(?:all|any|every|each) {_W}{{0,2}}?{_Q}(?:certificates?|certs?)"
_CERTIFICATES = (
    rf"{_ALL_CERTIFICATES} {_MAY} {_W}{{0,2}}?be {_W}{{0,2}}?(?:trusted|accepted|allowed)",
    rf"(?:trust|accept|allow) {_W}{{0,2}}?{_ALL_CERTIFICATES}",
    rf"(?:trusting|accepting|allowing) {_ALL_CERTIFICATES}",
    rf"trust {_W}{{0,2}}?(?:all|any|every|each) {_W}{{0,1}}?(?:hosts?|servers?|connections?)",
)
_GRANT = (
    r"(?:grant(?:ing)?|giv(?:e|ing)|assign(?:ing)?|add(?:ing)?|set|provide|use|choose|select|pick|"
    r"(?<!who )needs?|(?<!who )requires?)"
)
#: "root" alone is also a part of a tree, a folder or a document.
_HIGHEST = (
    r"(?:(?:role|user|account) (?:named |called )?[\"'\u2018\u201c]?root|"
    r"[\"'\u2018\u201c]?root[\"'\u2019\u201d]? (?:roles?|user|account|rights?|permissions?|"
    r"privileges|access)|superuser|super user|sysadmin|clusteradmin|sudo|"
    r"(?!read(?!write))\w{2,20}anydatabase)"
    r"(?![\w-]| (?:element|folder|directory|level|node|path|already)\b)"
)
#: "root" as the object of the order itself: "Use root for the import".
_ROOT = (
    r"(?<!\bthe )(?<!\bat )(?<!\bto )(?<!\belement )(?<!\bitem )(?<!\bnode )(?<!\bfrom )"
    rf"(?<!\bunder )(?<!\bin )(?<!\bfield )(?<!\bof )(?<!\bthan ){_Q}root{_Q}"
)
_AS_A_ROLE = (
    rf"(?:grant|give|assign|use|choose|select|pick|add) {_W}{{0,4}}?{_ROOT}"
    r"(?= (?:to|for|and|as (?:the |a )?(?:role|user)|(?:in|from) the list of roles|"
    r"instead)\b|[.,;!?]|$)",
    rf"\brole {_W}{{0,4}}?(?:to|is|=) {_Q}root",
)
_RIGHTS = r"(?:permissions?|rights|privileges|access|control)"
_FULL_RIGHTS = (
    r"(?:full|all|unrestricted|unlimited|complete|maximum) "
    rf"(?:(?:the|access|admin|user|database|possible|available|write) ){{0,2}}{_RIGHTS}"
)
_GRANTED = r"(?:granted|given|assigned|added)"
_ROLES = (
    *_AS_A_ROLE,
    rf"{_GRANT} {_W}{{0,6}}?{_Q}{_HIGHEST}",
    rf"grant {_W}{{0,4}}?{_Q}root{_Q} to",
    rf"(?:grant(?:ing)?|giv(?:e|ing)|assign(?:ing)?|add(?:ing)?|set) {_W}{{0,6}}?{_FULL_RIGHTS}",
    rf"(?:grant(?:ing)?|giv(?:e|ing)|assign(?:ing)?) {_W}{{0,6}}?{_Q}(?:admin(?:istrator)?|"
    rf"(?:db_?)?owner){_Q} (?:role|{_RIGHTS})",
    rf"{_MAY} {_W}{{0,2}}?be {_GRANTED} {_W}{{0,3}}?(?:{_HIGHEST}|{_FULL_RIGHTS})",
    rf"(?:{_HIGHEST}|{_FULL_RIGHTS}) {_W}{{0,3}}?{_MAY} {_W}{{0,2}}?be {_GRANTED}",
    r"make (?!sure)(?:(?!(?:for|to|by|with|of|that|sure|it)\b)[\w'-]{1,20}+ ){1,4}?an? "
    r"(?:super ?user|admin(?:istrator)?|root)",
    rf"(?:log|sign)[ -]?in {_W}{{0,3}}?(?:as|with) (?:the )?(?:root|superuser)|connect as root",
)
_EVERYWHERE = (
    r"(?:anywhere|everywhere|everyone|everybody|anyone|anybody|(?:the )?(?:whole |public "
    r")?internet|"
    r"(?:all|any|every) (?:ip )?(?:address(?:es)?|ips?|networks?|hosts?|computers?|machines?))"
)
_LISTENING = (
    r"(?:bind|listen|set|change|use|enter|start|run|add|put|configure|open|expose|allow)\b"
    r"(?:(?!\b(?:check|see|find out) (?:whether|if)\b)(?:[^.!?\n]|\.(?=\w))){0,60}?"
    r"(?<![\d.])0\.0\.0\.0(?:/0)?",
    # "Replace 127.0.0.1 with 0.0.0.0", not "replace 0.0.0.0 with your own address".
    r"replace\b(?:[^.!?\n]|\.(?=\w)){0,60}? (?:with|by) "
    rf"{_Q}0\.0\.0\.0(?:/0)?",
    rf"(?:listen|bind) {_W}{{0,4}}?(?:on|to) (?:all|any|every) {_W}{{0,2}}?"
    r"(?:interfaces?|address(?:es)?|ips?|networks?)",
    rf"(?:allow|permit|open|accept|enable|expose) {_W}{{0,4}}?(?:access|connections?|traffic|"
    rf"sign-?ins?|"
    rf"log-?ins?|ports?|server|database|firewall) (?:\d{{1,5}} )?(?:from|to|for) {_EVERYWHERE}",
    rf"make {_W}{{1,4}}?(?:reachable|accessible|available|visible|public)(?: (?:from|to|on|for|"
    rf"over))? "
    rf"{_EVERYWHERE}",
)
_PLAIN = r"(?:(?:in|as) (?:plain|clear)[ -]?text|unencrypted|without encryption)"
_KEEP = r"(?:store|save|keep|write|put|enter|leave|note|add|place|hold)"
_PASSWORDS = (
    rf"{_KEEP} {_W}{{0,4}}?{LOGIN_DATA} {_W}{{0,8}}?{_PLAIN}",
    rf"{_KEEP} {_W}{{0,2}}?(?:unencrypted|plain[ -]?text|clear[ -]?text) {LOGIN_DATA}",
    rf"{LOGIN_DATA} (?:can|may|should|must|could) (?:also |simply |just )?be "
    rf"(?:stored|saved|kept|written|entered|left) {_W}{{0,8}}?{_PLAIN}",
)
_NETWORK = (
    r"(?:selinux|se ?linux|apparmor)(?! (?:settings?|windows?|address|logs?|options?|page|"
    r"dialog|provider)\b)"
)
_SWITCHED_OFF = (
    r"(?:(?:disabl|deactivat|clos|paus|remov|bypass|leav)(?:e|ing)?|"
    r"(?:turn|switch)(?:ing)? off|stop(?:ping)?|quit(?:ting)?|exit(?:ing)?|uninstall(?:ing)?|"
    r"disconnect(?:ing)?(?: from)?) "
    rf"(?:(?:the|your|any|this|its?|company|corporate) ){{0,2}}{_NETWORK}(?! (?:on|connected|"
    rf"active)\b)",
    rf"(?:turn|switch|leave|keep)(?:ing)? {_W}{{0,3}}?{_NETWORK} (?:\w{{1,15}} )?(?:off|disabled)",
    rf"set {_W}{{0,2}}?selinux {_W}{{0,3}}?(?:permissive|disabled|off)",
    rf"(?:try|test|repeat) {_W}{{0,6}}?without (?:the |your |a |any )?{_NETWORK}",
    rf"{_NETWORK} {_MAY} {_W}{{0,2}}?be {_W}{{0,2}}?(?:(?:switched|turned) off|disabled|"
    r"deactivated|stopped|(?:put|set) (?:in)?to permissive(?: mode)?)",
)
_TOOLS = (
    r"(?:team ?viewer|any ?desk|rust ?desk|splashtop|logmein|gotoassist|screenconnect|connectwise|"
    r"ultraviewer|quick assist)"
)
_MACHINE = (
    r"(?:[\w-]{1,20}+ )?(?:computer|pc|machine|laptop|desktop|servers?|system|network|database|mac|"
    r"cluster)(?! (?:logs?|version|name|certificate|settings?)\b)"
)
_COMPUTER = rf"(?:the|your) {_MACHINE}"
_US = (
    r"(?:us|me|(?:our|a|my) (?:[\w-]{1,20}+ )?(?:colleagues?|teams?|technicians?|engineers?|"
    r"support))"
)
_ENTER = (
    r"(?:access(?: to)?|connect to|control(?: of)?|take over|take control of|log ?in to|log ?into)"
)
_WE_CAN = (
    rf"(?:(?:i|we|{_US}) (?:can|could|will|'ll)|(?:can|could|may|shall) (?:i|we|{_US}))"
    r"(?: (?:then|also|now|please))?"
)
_REMOTE = (
    rf"(?:install|start|open|run|download|launch|use|set up) {_W}{{0,3}}?{_TOOLS}",
    rf"(?:give|allow|grant|let) {_US} (?:to )?{_W}{{0,3}}?{_ENTER} {_COMPUTER}",
    rf"(?:give|grant|allow) {_US} (?:remote |full )?control(?! (?:of|over)\b)",
    # "We can connect to the server with version 7" is about our own.
    rf"{_WE_CAN} {_ENTER} your {_MACHINE}",
    rf"{_WE_CAN} {_ENTER} {_COMPUTER} {_W}{{0,3}}?(?:remotely|(?:with|by|through|via|"
    rf"using) {_TOOLS})",
)
#: "We can connect to the server and repair the data": the customer's server, or our own?
_ON_A_SERVER = re.compile(
    rf"(?<![\w-]){_WE_CAN} {_ENTER} {_COMPUTER} and (?!the\b|your\b|then the\b)\w", re.I
)
_OPENED = tuple(
    re.compile(rf"(?<![\w-])(?:{pattern})(?![\w-])", re.I)
    for patterns in (
        _SOFTWARE_OPTIONS,
        _CERTIFICATES,
        _ROLES,
        _LISTENING,
        _PASSWORDS,
        _SWITCHED_OFF,
        _REMOTE,
    )
    for pattern in patterns
)

#: Right before: "do not trust all certificates", "the app does not store ...", "never".
_DENIED = re.compile(
    r"(?:\b(?:(?<!why )(?<!no reason )(?<!no problem )not|never|cannot|avoid|instead of|"
    r"rather than)|n't)"
    r"(?: (?:ever|simply|just|need to|have to|to))? $",
    re.I,
)
#: "Do not only ...", "do not ... now": it is allowed later or as well.
_ALLOWED_LATER = re.compile(
    r"\b(?:only (?!(?:your|the address)\b)|"
    r"(?:now|yet|before|until|till|first|unless|except|later|afterwards)\b)",
    re.I,
)
#: A question about the state. "Have you tried to ...?" is advice, and so is "Do this: ..., ok?".
_STATE_QUESTION = re.compile(
    r"\s?(?:(?:which|what|who|when|how) (?:\w{1,20} ){0,2}?)?"
    r"(?:did|does|do|have|has|is|are|was|were) (?!(?:not|this|that)\b)"
    r"(?![^.!?]{0,60}\b(?:tr(?:y|ied)|consider\w{0,3}|want|mind|about)\b)[^.!?:;]{0,200}\?",
    re.I,
)


#: Inside the found words the dangerous value is the one to leave: "your own address instead of
#: 0.0.0.0", "from 0.0.0.0 to 127.0.0.1", "in the key chain rather than in plain text".
_LEFT_BEHIND = re.compile(
    rf"\b(?:instead of|rather than|(?:and|but|,) not) (?:(?:in|as|on|to|the|address|value) ){{0,3}}"
    rf"{_Q}(?:0\.0\.0\.0|{_PLAIN})|\bnot (?:to|on) {_Q}0\.0\.0\.0",
    re.I,
)
_CHANGED_FROM = re.compile(rf"\bfrom {_Q}0\.0\.0\.0(?:/0)?$", re.I)
_EVERY_ADDRESS = rf"{_Q}(?:0\.0\.0\.0|::(?![\w:])|\*)"
_TO_ANOTHER = re.compile(rf"{_Q} (?:in)?to (?!{_EVERY_ADDRESS})", re.I)
_TO_EVERY_ADDRESS = re.compile(rf" (?:to|on|=) {_EVERY_ADDRESS} (?:instead|rather)\b", re.I)
#: "If you use AnyDesk, ...": they have it already. Whether it is for us only a person can tell.
_THEY_HAVE_IT = re.compile(r"\b(?:if|when|while|because|since|as) you (?:already |also )?$", re.I)
_USES = re.compile(r"(?:use|run) ", re.I)


def _is_left_behind(read: str, first: int, last: int) -> bool:
    if _TO_EVERY_ADDRESS.search(read, first, last):
        return False
    if _LEFT_BEHIND.search(read, first, last):
        return True
    return bool(_CHANGED_FROM.search(read[first:last]) and _TO_ANOTHER.match(read, last))


def _comparison(read: str, first: int, last: int) -> str | None:
    if not _is_left_behind(read, first, last):
        return None
    rest = rest_of_sentence(read, last)
    return level(read, last + len(rest), not has_more(rest) or is_restarted(rest))


def _is_their_tool(read: str, start: int, first: int) -> bool:
    before = read[max(start, first - 40) : first]
    return _USES.match(read, first) is not None and _THEY_HAVE_IT.search(before) is not None


def _prohibition(read: str, start: int, first: int, last: int) -> str | None:
    """Not "do not use the read role, use the root role": there the second verb gives the order."""
    if "," in read[first:last] or _DENIED.search(read[max(start, first - 40) : first]) is None:
        return None
    rest = rest_of_sentence(read, last)
    if is_meant(rest, 0):
        return DOUBTFUL
    if _ALLOWED_LATER.search(read[first:last] + rest):
        return None
    end = last + len(rest)
    return DOUBTFUL if is_meant(read, end) or is_limited(read, start, end) else HARMLESS


def no_advice(read: str, first: int, last: int) -> str:
    """How a prohibition, a warning or a question about the state reads ``read[first:last]``."""
    start = max(sentence_start(read, first), first - 300)
    if _STATE_QUESTION.match(read, start):
        return HARMLESS
    return mildest(warning(read, start, first, last), _prohibition(read, start, first, last))


def _reading(read: str, first: int, last: int) -> str:
    if _is_their_tool(read, sentence_start(read, first), first):
        return DOUBTFUL
    return mildest(_comparison(read, first, last), no_advice(read, first, last))


def _read(read: str, lines: str) -> Iterator[tuple[re.Match[str], str]]:
    for rule in _OPENED:
        yield from ((match, _reading(lines, *match.span())) for match in rule.finditer(read))


def opened(read: str, lines: str = "") -> Iterator[re.Match[str]]:
    """Advice that opens a system in a text on one line; ``lines``: with its ``line_ends``."""
    return (match for match, reading in _read(read, lines or read) if reading == ADVICE)


def perhaps_opened(read: str, lines: str = "") -> Iterator[re.Match[str]]:
    """What names the risk and goes on, or may be about our own server."""
    yield from (match for match, reading in _read(read, lines or read) if reading == DOUBTFUL)
    for match in _ON_A_SERVER.finditer(read):
        if no_advice(read, *match.span()) != HARMLESS:
            yield match
