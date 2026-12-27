"""Our own reply names the account a licence belongs to (issue #48): "sign in with the account your
licence belongs to, using the method you used before" tells how to sign in and moves nothing.

Closed in two ways. The account must be named by a relative clause of a known form, and every other
word of the sentence must be in a list that has no person, no change and no time. So "the account
your licence belongs to is now Anna's" stays a transfer. A false refusal costs a new word.
"""

from __future__ import annotations

import re

from ..guardrails.sentences import rule

_METHOD = r"(?:(?:sign|log)-?in\s(?:method|address|e-?mail))"
_LOGIN = rf"(?:{_METHOD}|account|log-?in|sign-in|(?:e-?mail\s)?address|e-?mail(?:\saccount)?)"
_NAMED = rf"(?<!\bas\s)(?:the|which|what)\s(?:(?:same|right|correct|exact)\s)?{_LOGIN}"
_NAMED += rf"(?:\sor\s{_LOGIN})?"
_LICENCE = (
    r"(?:your|the)\s(?:(?:company|team|organi[sz]ation)'s\s)?"
    r"(?:(?:paid|new|current|existing|annual|full|pro|professional|premium|ultimate|enterprise|team|"
    r"business|standard|basic)\s){0,2}(?:licen[cs]e|subscription|seat)"
)
_TIED = r"(?:linked|connected|tied|registered|assigned)"
#: "Sign in with your sign-in method, the same one that your licence belongs to."
_SAME_ONE = rf"\byour\s{_LOGIN},\sthe\s(?:same\s|right\s|correct\s)?one"
_CLAUSE = rule(
    rf"{_SAME_ONE}\s(?:that\s|which\s)?{_LICENCE}\s(?:belongs\sto|is\s{_TIED}\s(?:to|with))\b",
    rf"\b{_NAMED}\s(?:that\s|which\s)?{_LICENCE}\s(?:belongs\sto|is\s{_TIED}\s(?:to|with)|is\son)\b",
    rf"\b{_NAMED}\s(?:to|with)\swhich\s{_LICENCE}\s(?:belongs|is\s{_TIED})\b",
    rf"\b{_NAMED}\s(?:that|which)\s(?:holds|has|owns)\s{_LICENCE}\b",
    rf"\b{_NAMED}\s{_TIED}\s(?:to|with)\s{_LICENCE}\b",
)
#: A product or edition may stand only where no person can be given anything.
_NAME = r"(?!(?:my|our|his|her|their|name|place|favou?r)\b)[a-z0-9]{1,20}+(?:\s[a-z0-9]{1,3}\b)?"
_PRODUCT = rule(
    rf"\b(?:in|open|start|restart|launch|(?:sign|log)\sin\sto)\s{_NAME}(?=,|$|\s(?:and|again|with)\b)",
    rf"(?:^|,\s|\b(?:if|when|that|whether|until|because|and|then)\s){_NAME}\s"
    r"(?:still\s|often\s|usually\s|only\s)?(?:shows|opens|starts)\b",
    r"\bnew\s(?:laptop|computer|machine|installation)\b|\bnewly\screated\sone\b",
    r"\bsend\sus\b|\bmake\ssure\b|\blet\sus\sknow\b",
    r"\bshows\s(?:the\s)?[a-z]{2,20}+(?:\sedition)?(?=,|$|\s(?:and|again|until|after|when)\b)",
)
#: No person but the reader and us, no word for a change, no time.
_PLAIN_WORDS = """
a about above after afterwards again all already also an and any app appears application are as
at available because before below best both browser button by can case check choose click close
company company's computer copy correct could details different do does e-mail edition either
email enter exactly example expected finally find first follow for form found free from google
have help here how if in installation installed into is it key kindly know laptop launch licence
license like log log-in login look machine manage may menu message method name no not often okay
old on once one only open option or order otherwise out page paid password picture please press
previous program quit reference refresh reply restart restarting right same save screen
screenshot second see select settings show shown shows sign sign-in sign-on signed signing
single so sso start starts step steps still subscription tell that the then there these this to
top trial try trying under until us use used using usually verify version via want we what when
where whether which while will window with without work worked works yes yet you your
"""
_PLAIN = frozenset(_PLAIN_WORDS.split())
_WORD = re.compile(r"[^\s,:()\"/>&\u201c\u201d]+")


def only_names_the_account(sentence: str) -> bool:
    """Whether the (lower-case) sentence names the account of a licence and says nothing of a
    person or a change."""
    rest, clauses = _CLAUSE.subn(" ", sentence)
    if not clauses:
        return False
    rest = _PRODUCT.sub(" ", rest)
    return all(w in _PLAIN or w.isdigit() or w in "-*" for w in _WORD.findall(rest))


#: After we named or asked for the account, a transfer may be asked for without the word.
_SHOULD = r"(?:should|must|shall|(?:has|have|needs?)\sto)"
_LEANS = rule(
    r"\bbelongs?\sto\b",
    rf"\b{_SHOULD}\s(?:now\s)?(?:have|get|own|use)\s(?:it|this|that)\b",
    rf"\b{_SHOULD}\s(?:now\s)?(?:be|go)\s(?:to|with|for|on|under|in|\w{{1,20}}+'s)\b",
    r"\b(?:have|get|use|own|take|want|need|put|giv(?:e|ing)|mov(?:e|ing)|transfer|pass|hand|switch"
    r"|change|register|assign)\s(?:it|this|that)\s(?:\w{1,20}+\s)?"
    r"(?:on|to|for|over|under|into|in|instead)\b",
    r"\bcan\s(?!(?:i|we|you|it)\b)\w{1,20}+\s(?:have|get|use|own|take)\s(?:it|this|that)\b",
    r"\binstead\b(?!\sof\b)|\bmine\b|\bfrom\snow\son\b|\b(?:took|takes?|taken|taking)\sover\b",
    r"\b(?:he|she|they|who|person|colleague|manager|owner|holder|has|have)\s(?:\w{1,20}+\s)?left\b",
    r"\blicen[cs]es?\s(?:for|to)\s(?!(?:the|this|my|our|a|an|\d{1,9})\b)\w",
    r"\b(?:changed|moved|replaced|transferred|switched|sold)\s(?:\w{1,20}+\s){0,3}"
    r"(?:holder|owner|licen[cs]e|seat|subscription|company|account|address)\b",
    r"\buse\s(?:my|our|his|her|their)\s(?:\w{1,20}+\s){0,2}"
    r"(?:address|account|e-?mail|name|log-?in)\b",
    r"\b(?!(?:it|that|what|there|here|let|he|she|who|where|how|today|yesterday|company|team)'s)"
    r"\w{1,20}+'s\b",
    # Somebody left, or took the place of somebody (issue #107).
    r"\bno\slonger\s(?:employed|with\sus|works?\s(?:here|(?:for|with|at)\s(?:us|our)))\b",
    r"\bnot\swork\s(?:here|(?:for|with)\sus)\sany\s?more\b|\bretired\b|\blet\sgo\b|\bresigned\b",
    r"\b(?:leaves?|leaving|quit)\s(?:the|our|this)\s(?:company|firm|team)\b|\bsuccessor\b",
    r"\bi(?:'m|\sam)\s(?:now\s)?(?:the|his|her|their)\snew\s\w|\b(?:his|her|their)\splace\b",
    r"\bi\s(?:have\s)?replaced\s(?!(?:my|the|our|a|an|it|this|that)\b)\w",
    r"\b(?:company|firm|we)\s(?:was|were|got|(?:has|have)\sbeen)\s(?:bought|acquired|sold|merged)\b",
    # "Please change the account", "swap Bob for Anna", "we want Anna to have it".
    r"\b(?:please|kindly|(?:can|could|would)\syou)\s(?:\w{1,20}+\s)?"
    r"(?:reassign|swap|change|update|switch|replace)\s"
    r"(?:it|this|that|(?:the|my|our)\s(?:account|(?:e-?mail\s)?address|e-?mail|licen[cs]e|seat|"
    r"subscription|holder|owner))\b(?!\s(?:in|on)\s(?:the|my)\b)",
    r"\bswap\s\w{1,20}+\sfor\s\w|\bnew\s(?:e-?mail\s)?address\b",
    r"\bwants?\s(?!you\b)(?:\w{1,20}+\s){1,3}to\s(?:have|get|use|own)\s(?:it|this|that)\b",
    r"\blet\s(?!(?:me|us)\b)(?:\w{1,20}+\s){1,3}(?:have|use)\s(?:it|this|that)\b",
    r"\bgive\s(?!(?:me|us|you)\b)(?:\w{1,20}+\s){1,3}access\b",
    r"\b(?:someone|somebody)\selse\s(?:\w{1,20}+\s)?(?:have|get|use|take)\b",
    r"(?<!\bthe\s)\b(?!(?:it|that|this|which|who|app|computer)\b)\w{1,20}+\sneeds\sit\b",
)
#: A note that tells what the customer wants.
_RELAYED = re.compile(
    r"\b(?:per|by|over\sthe)\s(?:phone|telephone)\b|"
    r"\b(?:customer|client|user|caller|buyer|he|she|they)\s(?:\w{1,20}+\s){0,2}"
    r"(?:wants?|asks?|asked|called|says?|said|writes|wrote|needs?|requests?|requested|wishes|would)\b"
)


def leans_on_the_account(sentence: str) -> bool:
    """Whether a customer's sentence may ask for a transfer of the licence that we named."""
    return _LEANS.search(sentence) is not None


def relays_a_wish(sentence: str) -> bool:
    """Whether support tells what a customer wants."""
    return _RELAYED.search(sentence) is not None
