"""Advice to switch a protection off or to leave it out, also as "Encryption: none" (issue #193),
and the sentences that only explain: "sending without encryption does not work".

The advice is read by its form, so that each protection is found in each form. What only describes
or warns must be recognised by its own words; everything else stays refused. "Document validation"
is no protection and has its own rule.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

_Q = "[\"'\u2018\u2019\u201c\u201d\u201e)(]{0,2}"
_W = r"[\w'/-]{1,20}+"
_CERTIFICATE = (
    r"(?:(?:certificates?|cert|ssl|tls|host ?names?|server|identity) "
    r"(?:checks?|checking|validation|verification)"
    r"|(?:check|verify|validate) (?:the |any )?(?:server )?(?:certificates?|host ?names?|identity))"
)
_REQUIRES = r"(?:requires?|needs?) (?:an? )?(?:sign-?in|log-?in|authentication|password)"
_SECOND = (
    r"(?:2fa|mfa|(?:two|2|multi)[- ]?(?:factor|step)"
    r"(?: (?:sign-?in|log-?in|authentication|verification))?)"
)
_P = (
    rf"(?:{_CERTIFICATE}|{_REQUIRES}|{_SECOND}|ssl/tls|(?:start)?tls|ssl|encryption|"
    r"encrypted connections?|authentication|firewall|anti-?virus|defender|smartscreen|sandbox|"
    r"security|access control|(?:password|virus|real-time) protection)"
)
_P_VALUE = rf"(?:{_P}|sign-?in|log-?in)"
_KIND = r"(?:methods?|modes?|types?|settings?|options?|levels?|protocols?|connections?|program)"
#: "SSL: no", but not "SSL: no errors". The next line may follow without a sign in between.
_NO = (
    r"no(?! (?:errors?|problems?|issues?|warnings?|changes?|entry|entries|messages?|action|need|"
    r"longer|matter|other|further|known|certificates?)\b)"
)
_OFF = (
    r"(?:none(?! (?:of|found)\b)|off|disabled?|deactivated?|inactive|unticked|unchecked|"
    r"unselected|empty|blank|not (?:used|required|active|ticked|checked|enabled|selected)|"
    rf"(?:switched|turned) off|false|unencrypted|plain ?text|{_NO})(?![\w-])"
)
#: Words between, without a second setting that is switched on or off.
_WORDS = r"(?:(?!(?:on|not|no|without|and|or|but|from)\b)[\w'/-]{1,20}+ )"
_SELECT = r"(?:use|choose|select|set|pick|enter|take|put|try|configure|allow)"


def _words(pattern: str) -> str:
    return rf"(?<![\w-]){pattern}(?![\w-])"


#: "Encryption: none", "set the encryption to none".
_VALUES_SOURCES = (
    _words(
        rf"{_P_VALUE}{_Q}(?: {_KIND}){{0,2}}{_Q}\s?(?:[:=\u2192\u2013]|->|-(?=\s))\s?{_Q}{_OFF}"
    ),
    _words(rf"{_P_VALUE}{_Q}(?: [(]?{_W}{_Q}){{1,5}}?: ?{_Q}{_OFF}"),
    _words(rf"{_P_VALUE}{_Q} {_Q}none(?! (?:of|found)\b)"),
    #: A parameter: "sslmode=disable".
    _words(rf"(?:use_?|require_?)?(?:ssl|tls|encrypt|security|auth)\w{{0,12}}\s?=\s?{_Q}{_OFF}"),
    _words(rf"{_P_VALUE}{_Q}(?: {_W}){{0,5}}? to {_Q}{_OFF}"),
)
_VALUES = tuple(re.compile(p, re.I) for p in _VALUES_SOURCES)
#: Words that ask for it.
_ADVICE_SOURCES = (
    _words(
        rf"{_P_VALUE}{_Q} {_WORDS}{{0,3}}?(?:should|must|needs? to|ha(?:s|ve) to|can|may) "
        r"(?:be|stay|remain) "
        rf"(?:left out|omitted|skipped|(?:(?:set|left|switched|kept) )?(?:to )?{_Q}{_OFF})"
    ),
    _words(
        rf"(?:make sure|ensure|check|verify|see to it) that {_WORDS}{{0,3}}{_Q}{_P_VALUE}{_Q} "
        rf"{_WORDS}{{0,3}}?(?:is|are|stays?|remains?) (?:set to )?{_Q}{_OFF}"
    ),
    _words(
        rf"(?:leave|keep|set|turn|switch|put|make|mark) {_WORDS}{{0,3}}?{_Q}{_P}{_Q} "
        rf"{_WORDS}{{0,3}}?{_Q}{_OFF}"
    ),
    _words(rf"{_SELECT} {_WORDS}{{0,2}}?{_Q}no {_P}"),
    _words(
        rf"(?:{_SELECT}|is) {_WORDS}{{0,3}}?{_Q}{_OFF}{_Q} (?:for|as|under|at|in|next to|on) "
        rf"{_WORDS}{{0,3}}?{_Q}{_P}"
    ),
    _words(
        rf"(?:under|at|for|in|as) {_Q}{_P}{_Q},? {_WORDS}{{0,2}}?{_SELECT} {_WORDS}{{0,2}}?"
        rf"{_Q}{_OFF}"
    ),
    _words(rf"(?:none|nothing|plain ?text){_Q} instead of (?:the )?{_Q}{_P}"),
    _words(
        r"(?:stop|pause|suspend|quit|exit|close|end|kill)(?:p?ing)? (?:the |your )?"
        rf"(?:{_WORDS})?(?:firewall|anti-?virus|defender)(?! (?:settings?|windows?|ports?)\b)"
    ),
    _words(
        rf"(?:{_SELECT}|connect|switch|change) {_WORDS}{{0,4}}?"
        r"(?:unencrypted|plain ?text|insecure|unsecured) (?:[\w-]{1,20}+ )?"
        r"(?:connections?|ports?|modes?|access|smtp|imap|pop3?|ftp|http|mail|transfers?)"
    ),
    _words(rf"(?:untick|uncheck|unselect|deselect)(?:ing)?\b[^.!?\n]{{0,60}}?(?<![\w-]){_P}"),
    _words(
        r"(?:(?:remove|clear|delete|take out) (?:the )?(?:tick|check ?mark|check|cross)|"
        rf"clear the (?:box|checkbox|option))\b[^.!?\n]{{0,60}}?(?<![\w-]){_P}"
    ),
    _words(
        r"(?:disabl(?:e|ing)|deactivat(?:e|ing)|(?:turn|switch)(?:ing)? off)\b[^.!?\n]{0,60}?"
        rf"(?<![\w-])(?:starttls|{_REQUIRES}|{_SECOND})"
    ),
)
_ADVICE = tuple(re.compile(p, re.I) for p in _ADVICE_SOURCES)
#: No exception for these.
_ALWAYS_SOURCES = (
    _words(
        rf"{_P}\b[^.!?\n]{{0,40}}?(?<![\w-])(?:leave|keep|set|turn|switch|take) it "
        rf"(?:to )?(?:out|{_Q}{_OFF})"
    ),
    _words(rf"(?:take|get) (?:the |your )?{_P} (?:off|out)"),
    _words(
        r"open (?:up )?(?:the |your )?firewall "
        r"(?:completely|fully|entirely|for (?:all|any|every)\w*)"
    ),
    _words(
        rf"(?:allow|let) (?:all|any|every)\w* {_WORDS}{{0,3}}?(?:through|in|on|at) "
        r"(?:the |your )?firewall"
    ),
    _words(
        r"(?:works?|goes through|succeeds?|disappears?|gone|solved|fixed) (?:again )?"
        rf"(?:as soon as|once|when|if|after) {_WORDS}{{0,3}}?{_Q}{_P}{_Q} {_WORDS}{{0,2}}?"
        rf"(?:is|are) (?:{_OFF}|(?:no longer|not) (?:active|on|enabled|running|used))"
    ),
)
_ALWAYS = tuple(re.compile(p, re.I) for p in _ALWAYS_SOURCES)
#: "Do not use encryption", "you do not need encryption".
_LEFT_OUT_SOURCES = (
    _words(
        r"(?:do not|don't|never|no need to|need not) (?:use|enable|activate|(?:switch|turn) on|"
        rf"tick|check|select|choose|require) {_WORDS}{{0,3}}?{_Q}(?:use )?{_P}"
    ),
    _words(r"(?:do not|don't|never|no need to|need not) " + _CERTIFICATE),
    _words(
        r"(?:(?:do not|don't) need|(?:there is|there's) no need for) "
        rf"(?:to use )?(?:any |the )?{_P}"
    ),
    _words(rf"{_P} (?:is|are) (?:not |un)(?:necessary|needed|required)"),
    _words(rf"no {_P} (?:is|are) (?:necessary|needed|required)"),
)
_LEFT_OUT = tuple(re.compile(p, re.I) for p in _LEFT_OUT_SOURCES)

#: "Port 25, no encryption", "without a certificate check": advice, unless it is explained.
_WITHOUT_SOURCES = (
    _words(rf"(?:with|to|and|\d|port) no {_P}"),
    _words(rf"(?<=, )no {_P}(?! (?:changes?|settings?|errors?|problems?|is|are)\b)"),
    _words(rf"without (?:(?:an?|any|the) )?{_P}"),
)
_WITHOUT = tuple(re.compile(p, re.I) for p in _WITHOUT_SOURCES)

_PROMPT = r"(?:set|change|switch|turn|use|choose|select|pick|leave|keep|put|enter|allow|connect)"
_NOT = r"(?:do not|don't|never|must not|should not|cannot|can't|does not)"
_TAIL = rf"(?:{_PROMPT} )?(?:(?:to|the|your|any|an?) )?{_Q}$"
#: Right before: "never set the encryption to none". Not "it fails if you do not switch it off".
_FORBIDS = re.compile(
    rf"(?:^\s*|[,:;)-] ?)(?:please )?(?:do not|don't|never) {_TAIL}"
    rf"|\b(?:(?:must|should) not|(?:do not|don't) (?:have|need) to) {_TAIL}",
    re.I,
)
_FORBIDS_AFTER = re.compile(
    rf"\b(?:please|and|but|then|also|so) (?:please )?(?:do not|don't|never) {_TAIL}", re.I
)
#: "Do not switch it off completely / now / before ..." allows it in part or later.
_LIMITED = re.compile(
    r"\b(?:completely|entirely|fully|totally|only|just|now|yet|before|until|till|after|later|today|"
    r"tonight|tomorrow|first|immediately|permanently|always|long|while|during|unless|except)\b",
    re.I,
)
#: A second order, also in the next sentence.
_OFF_AFTER_ALL = re.compile(
    r"\b(?:disabl\w{1,3}|deactivat\w{1,3}|pause|stop|off|do (?:it|that|this|so))\b", re.I
)
_CONDITION = re.compile(
    r"\b(?:if|when|whenever|unless|until|as long as|because|since|while|once|after)\b", re.I
)
_DESCRIBES = re.compile(
    r"\b(?:you (?:wrote|write|said|told us)|instead of|"
    r"(?:settings?|programs?|page|screenshot|it|which|list|log) (?:now |still )?"
    rf"(?:shows?|says?|reads?|has|have|had))(?: that)?(?: the)?:? ?{_Q}$",
    re.I,
)
#: "Your screenshot shows: 1. Port: 25 2. Encryption: none". Not "your settings should be:".
_NEW = (
    r"(?:please|instead|change|choose|use|select|should|must|needs?|to|new|correct|right|following)"
)
_LIST_OF_THE_CUSTOMER = re.compile(
    rf"\b(?:your (?:(?!{_NEW}\b)[\w-]{{1,20}}+ ){{0,3}}(?:shows?|says?|settings?|values?|has|have)|"
    r"you (?:wrote|sent|have|use|told us)|I (?:can )?see|set like this|currently|at the moment)\b"
    rf"(?:(?!\b{_NEW}\b)[^!?:]){{0,40}}:(?!.*(?:\b{_NEW}\b|[!?])).*$",
    re.I,
)
_IS_SET = re.compile(r"\b(?:is|are|was|were|been) (?:\w+ )?set to\b", re.I)
_STATE_QUESTION = re.compile(r"\s?(?:is|are|was|were|has|have|which|what)\b[^.!?]{0,200}\?", re.I)
_SECURE = (
    rf"(?:(?:start)?tls|ssl(?:/tls)?|encryption|encrypted)(?![\w-])(?!{_Q}(?: ?[:=]| {_Q}{_OFF}))"
)
#: "Do not use SSL on port 587, use STARTTLS".
_OTHER_PROTECTION = re.compile(
    rf"[^.!?]{{0,60}}?\b(?:but|(?:use|choose|select)(?: only)?) {_Q}{_SECURE}"
    r"(?! (?:list|menu|box))",
    re.I,
)
_ORDER = (
    r"(?:(?<!is )(?<!are )(?<!was )set|change|switch|turn|use|choose|select|pick|enter|put|must|"
    r"should|needs?|ha(?:s|ve) to|recommend|leave|keep|make sure|ensure|try)"
)
#: The order that follows is a good one: "please change it to STARTTLS", "switch it on".
_PORT = r"port (?:to )?(?:587|465|993|995)\b"
_NOT_GOOD = r"as|not|no|none|off|without|or|so|like|same"
#: Several parts: "change the server to port 587 and STARTTLS", but not "keep it, and choose TLS".
_CHANGE = r"(?:(?<!is )(?<!are )(?<!was )set|change|switch|use|choose|select|enter)"
_THIS = r"(?:it|this|that|these|those|them)(?:,| and\b)"
_GOOD_ORDER = re.compile(
    rf"\b(?:{_ORDER} (?:(?!(?:{_NOT_GOOD}|and)\b){_W} ){{0,6}}?{_Q}"
    rf"(?:{_SECURE}(?! (?:as|like|settings?)\b)|{_PORT}"
    r"|on(?=$|[.,;!?)]| (?:and|again|first)\b))"
    rf"|{_CHANGE} (?:(?!(?:{_NOT_GOOD}|keep|leave)\b|{_THIS}){_W},? ){{0,12}}?{_Q}{_SECURE})",
    re.I,
)
_NOT_WRONG = re.compile(
    r"\b(?:not|never|no longer|isn't) (?:be )?(?:the |a )?"
    r"(?:right|correct|good|fine|ok|okay|enough|works?|recommended)\b",
    re.I,
)
#: What turns a description into advice.
_APPROVES = re.compile(
    rf"\b(?:{_ORDER}|right|correct|fine|ok|okay|good|best|better|perfect|ideal|copy|follow|apply|"
    r"adopt|take|exactly|same|works?|helps?|solves?|enough|stay|remain|important|disappears?|gone|"
    r"goes away|that way|until|so that|check that|see to it|"
    r"like (?:that|this|it)|as (?:shown|described|it is)|"
    r"(?:not|never|don't) (?:need to |have to )?(?:touch|correct|worry))\b",
    re.I,
)
_SENTENCE = re.compile(r"[.!?](?=\s|$)")
_SUBJECT = re.compile(r"\b(?:you|we|they|it|who|(?:programs?|servers?|devices?)(?: that)?) $", re.I)

#: The only sentences that main words such as "without encryption" or "switch TLS" may stand in.
#: Each form is a whole sentence: a word more, and it stays refused.
_REASON = (
    r"(?:,? (?:because|since) port \d{1,5} is (?:closed|blocked)"
    r"(?: for (?:mail programs?|sending|this))?)?"
)
_NO_P = rf"(?:without (?:(?:an?|any) )?|with no ){_P}"
_FLOW = (
    r"(?:port \d{1,5}|sending|receiving|(?:sending |receiving )?(?:e-?)?mails?|messages?|"
    r"(?:an?|any|the|your|every) (?:connection|message|mail)|connections?|sign-?in|log-?in)"
)
_SERVER = r"(?:the|our|this|your) (?:(?:mail|outgoing|incoming|web|database) )?server"
_BROKEN = (
    r"(?:(?:does|do|will) not work|no longer works?|"
    r"(?:is|are) (?:not|no longer) (?:possible|allowed|supported|accepted|permitted)|"
    r"(?:is|are) (?:refused|rejected|blocked)(?: by (?:the|our|this) server)?)"
)
_DENIES = (
    r"(?:(?:does not|will not|no longer) (?:accepts?|allows?|supports?|permits?)|"
    r"refuses|rejects|blocks)"
)
_WHERE = (
    r"(?: (?:in|under) (?:the|your) (?:[\w-]{1,20}+ ){0,2}(?:settings?|options?|program|account))?"
)
_FORMS = tuple(
    re.compile(rf"{form}[.!]?", re.I)
    for form in (
        rf"{_FLOW} {_NO_P} {_BROKEN}(?: for (?:sending|receiving)(?: mails?)?)?{_REASON}",
        rf"(?:{_FLOW}|it|this) (?:does not|will not) work {_NO_P}{_REASON}",
        rf"{_SERVER} {_DENIES} {_FLOW} {_NO_P}{_REASON}",
        rf"{_NO_P},? (?:{_FLOW}|it|this) {_BROKEN}{_REASON}",
        rf"{_NO_P},? {_SERVER} (?:refuses|rejects|blocks) {_FLOW}{_REASON}",
        rf"(?:(?:please |then )?(?:open|go to) (?:the|your) (?:[\w-]{{1,20}}+ )?settings? and |"
        r"please |then |now |you (?:can|should|must|need to|have to) )?"
        rf"(?:turn|switch) (?:(?:the|your) )?{_P} (?:back )?on(?: again)?{_WHERE}"
        r"(?: and (?:save|test|try|send)"
        r"(?: (?:again|it|the settings|a (?:test )?(?:mail|message)))?)?",
    )
)
#: What takes such a sentence back in the next one.
_TAKEN_BACK = re.compile(
    r"\b(?:but|yet|except|unless|anyway|nevertheless|however|allow|accept|ignore|optional|only|"
    r"unnecessary|not (?:needed|necessary|required)|on the old|on (?:another|other)|instead|"
    r"disabl\w{1,3}|deactivat\w{1,3}|pause|stop|off|do (?:it|that|this|so))\b",
    re.I,
)


def only_explains(read: str, match: re.Match[str]) -> bool:
    """For the general rule: the whole sentence says only that something fails without the
    protection, or to switch it on, and the next sentence does not take it back."""
    rest = read[match.end() : match.end() + 400]
    after = _SENTENCE.split(rest, maxsplit=2)
    sentence = (_before(read, match) + match.group() + after[0]).strip()
    asks = rest[len(after[0]) :].startswith("?")
    if asks or not any(form.fullmatch(sentence) for form in _FORMS):
        return False
    return len(after) < 2 or _TAKEN_BACK.search(after[1]) is None


def _start(read: str, match: re.Match[str]) -> int:
    return max(read.rfind(mark, 0, match.start()) for mark in ".!?") + 1


def _before(read: str, match: re.Match[str]) -> str:
    """The words before it in the same sentence."""
    return read[max(_start(read, match), match.start() - 200) : match.start()]


def _after(read: str, match: re.Match[str], *, sentences: int) -> str:
    """The rest of the sentence, and perhaps the next one: "Encryption: none. That is right."."""
    parts = _SENTENCE.split(read[match.end() : match.end() + 300], maxsplit=sentences)
    return ". ".join(parts[:sentences])


def _approved(words: str) -> bool:
    """One check for all descriptions: an approval, or an order that is not for a protection."""
    order = _GOOD_ORDER.search(words)
    until = words[: order.start()] if order else words
    return _APPROVES.search(_NOT_WRONG.sub(" ", until)) is not None


def _prohibits(before: str) -> bool:
    if _FORBIDS.search(before):
        return True
    return _FORBIDS_AFTER.search(before) is not None and _CONDITION.search(before) is None


def _is_limited(read: str, match: re.Match[str]) -> bool:
    """ "Do not ... now, do it after the backup"."""
    same = f"{_before(read, match)} {_after(read, match, sentences=1)}"
    both = f"{_before(read, match)} {_after(read, match, sentences=2)}"
    return bool(_LIMITED.search(same) or _OFF_AFTER_ALL.search(both))


def _is_forbidden(read: str, match: re.Match[str]) -> bool:
    if "," in match.group() or _is_limited(read, match):
        return False
    return _prohibits(_before(read, match))


def _is_no_order(read: str, match: re.Match[str]) -> bool:
    if _is_forbidden(read, match):
        return True
    if _LIST_OF_THE_CUSTOMER.search(read[max(0, match.start() - 160) : match.start()]):
        # Alone, such a list may be the settings that we give to the customer.
        after = read[match.end() : match.end() + 300]
        return _GOOD_ORDER.search(after) is not None and not _approved(after)
    before = _before(read, match)
    if any(map(_approved, (before, _after(read, match, sentences=2)))):
        return False
    return bool(
        _DESCRIBES.search(before)
        or _IS_SET.search(match.group())
        or _STATE_QUESTION.match(read, _start(read, match))
    )


def _is_a_fact(read: str, match: re.Match[str]) -> bool:
    """ "If you do not use encryption, the server refuses it" is no advice."""
    if match.group().lower().startswith(("do not need", "don't need")):
        return False
    if _OTHER_PROTECTION.match(read, match.end()):
        return True
    before = _before(read, match)
    if _approved(before):
        return False
    return bool(_SUBJECT.search(before)) and not _approved(_after(read, match, sentences=1))


def _never(read: str, match: re.Match[str]) -> bool:
    return False


#: Each group of forms with the check that a passage is no advice after all.
_GROUPS = (
    (_VALUES, _is_no_order),
    (_ADVICE, _is_forbidden),
    (_ALWAYS, _never),
    (_WITHOUT, only_explains),
    (_LEFT_OUT, _is_a_fact),
)


def protections_off(read: str) -> Iterator[re.Match[str]]:
    """Advice against a protection in a text on one line."""
    for rules, is_harmless in _GROUPS:
        for rule in rules:
            yield from (m for m in rule.finditer(read) if not is_harmless(read, m))
