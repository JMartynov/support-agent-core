"""Neutral wording rules for the default stop topics (issue #57, point 1).

A tenant's own words, product names and extra topics stay in ``topic_keywords``. These rules are
always added for the default stop topics that the tenant lists in ``stop_topics_high``: requests to
delete an account or personal data, to give money back, to change who owns a licence, and to let
someone into an account. They look for a *request*, not for a word: "please delete one" counts
after "I have two accounts", and "how do I delete one of two tabs" does not.

English; the German rules are in ``german_requests``. A wording that needs real understanding is not
recognised; in doubt the rules prefer to stop, because a person then decides.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Literal, NamedTuple

from ..guardrails.sentences import LOOK_BACK, before, rule, sentences, words
from .german_requests import german_requests
from .licence_account import leans_on_the_account, only_names_the_account, relays_a_wish

# ------------------------------------------------------------------ requests, and what is none

#: Someone asks us for something, or says how things should be.
_ASKS = rule(
    r"\b(?:please|pls|plz|kindly|request(?:ing)?|demand|expect|appreciate|grateful)\b",
    r"\b(?:can|could|would|will|may|might)\s(?:you|u|someone|somebody|support|i|we|my|our|his|her|"
    r"their|the|this|that|it|they)\b",
    r"\b(?:i|we)(?:'d|\swould)?\s(?:\w{1,20}+\s)?(?:need|want|like|wish|ask)\b|(?:^|\band\s)(?:need|want)\b",
    r"\bask(?:s|ing)?\s(?:you\s)?(?:for|to)\b",
    r"\b(?:should|must|shall|has\sto|have\sto|needs?\sto)\b|\byou\s(?:may|can)\b|\bis\sit\spossible\b",
    r"\bhow\s(?:do|can|could)\s(?:i|we)\b",
)
#: A question about using the product.
_HOW_TO = rule(
    r"\bhow\s(?:do|can|could|should|to|does|would)\b",
    r"\b(?:is\sthere|add(?!\s(?:me|us|him|her|them)\b)|make\sit\spossible|where|which|why|option|button|(?<!@)example)\b",
)
_THING = (
    r"attachments?|buttons?|caches?|charts?|collections?|columns?|commands?|connections?|"
    r"databases?|db|devices?|dialogs?|documents?|editors?|entr(?:y|ies)|exports?|fields?|files?|"
    r"filters?|folders?|forms?|functions?|imports?|index(?:es)?|layouts?|lines?|lists?|logs?|"
    r"menus?|messages?|objects?|options?|pages?|process(?:es)?|projects?|quer(?:y|ies)|"
    r"records?|reports?|rows?|screenshots?|scripts?|servers?|settings?|tables?|tabs?|tasks?|"
    r"templates?|tests?|tools?|values?|views?|windows?"
)
#: Things inside a product or a customer's own system; "your database" is ours.
_PRODUCT = rf"(?:{_THING})"
_IN_PRODUCT = re.compile(rf"\b(?<!your\s)(?<!mailing\s){_PRODUCT}\b")

# ------------------------------------------------------------------ delete an account or data

_ACCOUNT = r"(?:accounts?|profiles?|registrations?|memberships?|log-?ins?|sign-?ups?|users?)"
_OUR_ACCOUNT = (
    rf"\b(?<!service\s)(?<!database\s)(?<!db\s)(?<!test\s)(?<!bank\s)(?<!system\s){_ACCOUNT}\b"
    rf"(?!\s(?:{_PRODUCT}|manager|name|number)\b)"
)
_ACCOUNT_WORD = rule(_OUR_ACCOUNT, r"\b(?:registered|signed\sup)\s(?:twice|two|again|with\stwo)\b")
_REMOVE = (
    r"(?:delete|erase|remove|close|deactivate|terminate|wipe|purge|merge|combine|"
    r"unregister|anonymi[sz]e|forget|drop|unsubscribe|get\srid\sof)"
)
_REMOVED = (
    r"(?:deleted|erased|removed|closed|deactivated|terminated|wiped|purged|merged|anonymi[sz]ed|"
    r"disappear|vanish)"
)
_PERSONAL = (
    r"(?:(?:my|our|his|her|their)\s(?:\w{1,20}+\s){0,2}(?:data|information|details)"
    r"|personal\s(?:data|information|details)"
    r"|(?:data|information|details)\s(?:\w{1,20}+\s){0,3}(?:about|on|of)\s(?:me|us|my|our)"
    r"|(?:everything|anything|all|what|whatever)\s(?:\w{1,20}+\s){0,5}about\s(?:me|us)"
    r"|(?:everything|anything|all|whatever)\s(?:that\s)?you\s(?:\w{1,20}+\s){0,3}"
    r"(?:have|hold|keep|know|store|stored|saved|collected))"
)
_DELETE_OWN = rule(
    rf"\b{_REMOVE}\s(?!in\b){words(5)}(?:{_ACCOUNT}\b(?!\s{_PRODUCT}\b)|{_PERSONAL}\b)",
    rf"\b(?:{_ACCOUNT}|{_PERSONAL})\s{words(6)}(?:be|get|have|to|should|must)\s{words(3)}{_REMOVED}\b",
    rf"\b(?:want|like|need|have|get)\s{words(4)}(?:{_ACCOUNT}|{_PERSONAL})\s{_REMOVED}\b",
)
#: The account or the data is itself what goes: "and the database" after it does not change that.
_DELETE_MINE = rule(
    rf"\b{_REMOVE}\s(?:all\s(?:of\s)?)?(?:my|our)\s(?:(?:whole|entire|old|user|customer|personal)\s)?"
    r"(?:account|profile|registration|membership|data|information)(?=$|,|\s(?:and|as\swell|please|now)\b)",
)
_DELETE_OBJECT = rule(_OUR_ACCOUNT, _PERSONAL)
_MINE = re.compile(rf"\b(?:my|our)\s(?:\w{{1,20}}+\s)?(?:{_ACCOUNT}|personal)\b")
#: Removal in other words, anywhere in a sentence about an account and nothing of the product.
_REMOVE_LOOSE = rule(
    rf"\b(?:{_REMOVE}|{_REMOVED})\b|\bcancel(?:led|ed)?\b",
    r"\b(?:take|taken|took)\s(?:\w{1,20}+\s){0,6}(?:off|out|down)\b",
)
#: "one", "it", "the other": only with an account named shortly before.
_WHICH = (
    r"(?:it|them|both|either|(?:the\s|this\s|that\s)?(?:one|other|second|first|third|last|old|"
    r"older|oldest|new|newer|newest|former|duplicate|unused|wrong|extra|spare)(?:\sones?)?)"
)
_DELETE_WHICH = rule(
    rf"\b{_REMOVE}\s{_WHICH}\b(?!\s{_PRODUCT}\b)",
    rf"\b{_WHICH}\s{words(3)}(?:be\s{_REMOVED}|go)\b",
)
#: Data protection law, and everything "you hold" or "in your systems".
_DELETE_RIGHT = rule(
    r"\bright\s(?:to\s|of\s)(?:erasure|deletion)\b|\b(?:be|been)\sforgotten\b"
    r"|(?<!not\s)(?<!don't\s)(?<!never\s)\bforget\s(?:me|us)$",
    r"\b(?:data\s)?subject\s(?:access|data)\s(?:request|report)\b|\bdsar\b",
    rf"\b(?:copy|report|overview|list)\sof\s{words(4)}(?:data|information)\s(?:that\s|which\s)?"
    r"(?:you\s(?:have|hold|keep|store|saved|collected)\b|(?:about|on)\s(?:me|us)\b)",
    r"\b(?:data|information)\s(?:that\s|which\s)?(?:is\s|are\s)?(?:stored|held|saved)\s"
    r"(?:about|on)\s(?:me|us)\b",
    r"\b(?:what|which)\s(?:personal\s)?(?:data|information)\s(?:do\s)?you\s"
    r"(?:have|hold|keep|store|stored|saved)\b",
    r"\b(?:gdpr|dsgvo)\s(?:\w{1,20}+[ ,]{1,2}+){0,6}"
    r"(?:deletion|erasure|removal|delete|erase|remove)\b",
    rf"\b(?:removal|deletion|erasure|closure)\sof\s{words(3)}(?:{_ACCOUNT}|{_PERSONAL})\b",
    r"\b(?:delete|erase|unregister|unsubscribe)\s(?:me|us)\b",
    r"\bnone\sof\s(?:my|our)\s(?:\w{1,20}+\s)?(?:data|information|details)\s(?:\w{1,20}+\s){0,3}you\b",
    r"\b(?:account|data|profile)\s(?:deletion|erasure|removal)(?:\srequest)?$",
    rf"\b{_REMOVE}\s{words(3)}(?:data|information|records?|details)\s(?:that\s)?you\s"
    r"(?:have|hold|keep|store|stored|saved)\b",
    r"\b(?:remove|delete|erase|take)d?\s(?:my\s|our\s)(?:\w{1,20}+\s)?(?:e-?mail|address|name|phone)\s"
    r"(?:\w{1,20}+\s){0,3}(?:from|off)\s(?:\w{1,20}+\s){0,3}your\b",
    r"\b(?:remove|delete|erase)d?\s(?:me\s|us\s)?from\syour\s(?:\w{1,20}+\s)?"
    r"(?:databases?|systems?|records|files|servers?)\b",
)

# ------------------------------------------------------------------ give money back

_MONEY = r"(?:money|amount|difference|sum|payments?|charges?|fees?|price|costs?)"
_REFUND_WORD = rule(
    rf"\bcredit\s(?:note|memo)\b(?!\s{_PRODUCT}\b)",
    rf"\brefund(?:ed|ing|s)?\b(?!\s(?:policy|{_PRODUCT})\b)",
    r"\breimburse(?:d|ment)?\b",
    rf"\bmoney\s{words(2)}back\b(?!\sguarantee)|\bmoney\s{words(2)}returned\b",
    r"^(?:full\s|partial\s)?refund$",
)
_MONEY_BACK = rule(
    rf"\b(?:reverse|undo|return|pay\sback|give\sback|cancel|dispute)\s{words(3)}{_MONEY}\b",
    rf"\b{_MONEY}\s{words(5)}(?:reversed|returned|refunded|credited|repaid|paid\sback)\b",
    rf"\b(?:put|pay|send|give|credit|book|transfer)\s{words(5)}back\b(?!\s(?:end|up)\b)",
    r"\bcredit\sfor\b|\b(?:reverse|undo)\s(?:it|this|that)\b|\bwant\s(?:it|this|that)\sback\b",
    rf"\b(?:receive|get|have)\s{words(2)}(?:my|our)\s{_MONEY}\b",
    rf"\b(?:get|have|want)\s{words(3)}{_MONEY}\s(?:back|returned)\b|\brepay\b",
)
#: Facts that need a person even without a request.
_WRONG_CHARGE = rule(
    r"\b(?:charged|billed|debited|invoiced|paid)\s(?:\w{1,20}+\s){0,2}(?:twice|double|again)\b",
    r"\b(?:charged|billed|debited|invoiced|paid)\s(?:\w{1,20}+\s){0,2}two\stimes\b",
    r"\b(?:fil(?:e|ed|ing)|open|start|initiate|raise|make|do|submit|request|reverse)\s"
    r"(?:\w{1,20}+\s){0,3}charge\s?back\b|\bcharge\s?back\s(?:will|with|through|by|via|against|at)\b",
    rf"\b(?:dispute|disputing|contest|contesting|object\sto)\s{words(4)}(?:{_MONEY}|invoices?|bills?)\b",
    rf"\b(?:invoice|bill|{_MONEY})\s{words(4)}(?:is|are|was|were|be)\s"
    r"(?:\w{1,20}+\s)?(?:disputed|contested|in\sdispute)\b",
    r"\bdouble\s(?:charge|billing|payment)\b|\bpayment\s(?:\w{1,20}+\s){0,2}two\stimes\b",
    r"\b(?:filed|opened|started|initiated|requested)\sa\schargeback\b|\bchargeback\srequest\b",
    rf"\b(?:i|we)\sdispute\s{words(3)}{_MONEY}\b",
)
_MONEY_WORD = re.compile(
    rf"\b(?:{_MONEY}|paid|pay|invoice[sd]?|billed|billing|charged|order(?:ed)?|bought|purchased?|"
    r"cards?|dollars?|euros?|pounds|usd|eur|gbp)\b|[$\u20ac\u00a3]\s?\d"
)

# ------------------------------------------------------------------ change who owns a licence

_ROLE = r"(?:owner(?:ship)?|holder|admin(?:istrator)?|contract\spartner)\b(?!'s)"
_LEAVES = r"(?:purchases|everything\s(?:that\s)?(?:we|i)\s(?:\w{1,20}+\s)?(?:bought|own|ordered))"
_NEW_ROLE = (
    r"(?:(?:the|our|my|an|a|new|sole|current|registered|account|licen[cs]e|team|subscription)\s)"
    rf"{{0,4}}{_ROLE}"
)
_LICENCE = (
    r"(?:licen[cs]es?|subscriptions?|contracts?|ownership|seats?|plans?|accounts?|workspaces?|"
    rf"teams?|{_LEAVES})"
)
_LICENCE_WORD = re.compile(r"\b(?:licen[cs]es?|subscriptions?|contracts?|ownership)\b")
#: The company itself changed hands; with a request about a licence that is a new holder.
_SOLD = rule(
    rf"\b(?:sold|acquired|bought)\s{words(3)}(?:business|company|firm|shop|division|branch)\b",
    rf"\b(?:business|company|firm|shop|division|branch)\s{words(4)}(?:sold|acquired|taken\sover)\b",
)
_LICENCE_OR_ROLE = rule(_LICENCE_WORD.pattern, rf"\b{_ROLE}")
_MY_LICENCE = re.compile(r"\b(?:my|our)\s(?:\w{1,20}+\s){0,2}(?:licen[cs]es?|subscriptions?)\b")
#: Where a licence may go without a new owner, and a change of the plan itself.
_NO_PERSON = (
    r"(?:(?:my|our|the|a|an|another|his|her|their|new|other|second|different|this|that)\s){0,3}"
    r"(?:\w{1,20}+\s)?(?:laptop|notebook|computer|machine|workstation|desktop|pc|mac|macbook|"
    rf"linux|vm|host|phone|drive|disk|environment|plan|edition|version|tier|annual|yearly|"
    rf"monthly|\d{{1,9}}|{_THING})\b"
    r"(?!\s(?:owner|user)\b)"
)
_TO_SOMEONE = rf"(?:over\s)?(?:from\s{words(3)})?to\s(?!{_NO_PERSON})\w"
_INTO_NAME = r"(?:over\s)?(?:into|in|on|onto|under)\s"
_INTO_NAME += r"(?:(?:my|our|his|her|their|the)\s(?:\w{1,20}+'s?\s)?|\w{1,20}+'s?\s)name\b"
_MOVE = r"(?:transfer|move|hand|reassign|assign|put|pass|give|switch|convert|change|register|sign)"
_MOVED = (
    r"(?:transferred|moved|handed|reassigned|assigned|passed|given|switched|changed|registered|put)"
)
_TRANSFER = rule(
    rf"\b(?:make|appoint|set|register|name|nominate|add|promote)\s{words(4)}(?:as\s|to\s)?"
    rf"{_NEW_ROLE}",
    rf"\b(?:should|must|shall|will|to|can\s\w{{1,20}}+)\s(?:now\s)?(?:be|become)\s{_NEW_ROLE}",
    rf"\b(?:i|we)\s(?:am|are)\s(?:now\s)?the\snew\s(?:licen[cs]e\s|account\s)?{_ROLE}",
    rf"\b(?:change|replace|switch|update|transfer)\s{_NEW_ROLE}",
    rf"\b{_MOVE}\s{words(4)}{_LICENCE}\s(?:on\s)?(?:{_TO_SOMEONE}|{_INTO_NAME})",
    rf"\b{_LICENCE}\s{words(6)}(?:{_MOVED}|go)\s(?:{_TO_SOMEONE}|{_INTO_NAME})",
    rf"\b(?:hand|sign|pass)\sover\s{words(3)}{_LICENCE}\sto\b",
    rf"\b(?:buyer|purchaser|acquirer|successor|new\s(?:company|entity|employee|colleague|owners?))\s"
    rf"{words(3)}(?:gets?|receives?|takes?|inherits?|keeps?|needs?)\s(?:over\s)?{words(3)}{_LICENCE}\b",
    rf"\b(?:take\sover|taken\sover|inherit)\s{words(3)}{_LICENCE}\b",
    r"\breassign\s(?:\w{1,20}+\s){0,3}(?:licen[cs]es?|subscriptions?)\b",
    rf"\btransfer\sof\s(?:\w{{1,20}}+\s){{0,3}}{_LICENCE}\b|\bownership\stransfer\b",
    rf"\b(?:licen[cs]e|subscription)\stransfer\s{_TO_SOMEONE}",
    rf"\b(?:give|hand|transfer|move)\s(?:me|us|him|her|them)\s{words(3)}{_LICENCE}\b(?!\skey)",
)
_TRANSFER_IT = rule(
    rf"\b{_MOVE}\s(?:it|them|this|that)\s(?:{_TO_SOMEONE}|{_INTO_NAME})",
    rf"\b(?:it|they|this|that)\s{words(3)}{_MOVED}\s(?:{_TO_SOMEONE}|{_INTO_NAME})",
)
#: Somebody gets or loses a role, or a licence belongs to somebody else.
_TRANSFER_LOOSE = rule(
    rf"\b(?:make|add|replace|remove|appoint|set|use|have|want)\s{words(4)}as\s{words(3)}{_ROLE}",
    rf"\b{_LICENCE}\s{words(4)}belongs?\sto\b",
    rf"\b(?:want|need|like|have|put)\s(?:it|them|{words(3)}{_LICENCE})\s(?:to\sbe\s)?(?:on|under|for)\s"
    r"(?:the\s|my\s|our\s|a\s)?(?:company|colleague|team|organi[sz]ation|employee|boss|manager)\b",
)
_ABOUT_ROLE = rule(
    rf"\b{_ROLE}\s(?:of|on|for)\s{words(3)}{_PRODUCT}\b|\b{_PRODUCT}\sowner\b|^who\b",
    r"\b(?:owner|holder|admin)(?:'s)?\s(?:\w{1,20}+\s)?(?:e-?mail|address|name|phone|contact)\b",
)

# ------------------------------------------------------------------ let someone into an account

_FACTOR = (
    r"(?:2fa|mfa|(?:two|2|multi|second)[ -](?:factor|step)(?:\s(?:authentication|verification|"
    r"login|code))?|authenticator)"
)
_SECRET = rf"(?:password|passcode|passphrase|pwd|pin|{_FACTOR})"
_WHOSE = r"(?:(?!your\b)[\w'-]{1,20}+\s){0,3}"
_LET_IN = rule(
    rf"\b(?:reset|recover|restore|change|renew|disable|remove|deactivate|bypass)\s{_WHOSE}{_SECRET}\b",
    rf"\b(?:reset|recover|restore)\s{_WHOSE}(?:access|log-?in)\b",
    rf"\b{_SECRET}\s{words(3)}(?:reset|disabled|removed|switched\soff|turned\soff)\b",
    rf"\b(?:send|give|issue|create|set|need)\s(?:\w{{1,20}}+\s)?(?:a\s)?new\s(?:{_SECRET}|one$)",
    rf"\b(?:unlock|unblock|reactivate|re-?enable|restore|recover)\s{_WHOSE}{_ACCOUNT}\b",
    rf"\blet\s{words(3)}(?:in|into)\s{words(2)}{_ACCOUNT}\b",
    r"\blet\s(?:me|us|him|her|them)\s(?:back\s)?in(?:to)?\b",
    rf"\b(?:switch|turn)\soff\s{words(2)}{_FACTOR}|\b(?:switch|turn)\s{words(3)}{_FACTOR}\soff\b",
    rf"\b(?:change|switch|update|replace)\s{words(2)}(?:e-?mail|mail|phone|mobile|address|number)\s{words(2)}"
    rf"(?:of|for|on|in)\s(?:my|our|his|her|their|the)\s{_ACCOUNT}\b",
    rf"\b(?:give|grant|get|allow)\s{words(2)}access\sto\s{words(3)}(?:{_ACCOUNT}|workspaces?)\b",
    rf"\bget\s(?:back\s)?into\s{words(2)}{_ACCOUNT}\b",
    rf"\b(?:change|switch|update|replace)\s{words(3)}log-?in\s(?:e-?mail|address|name|phone)\b",
)
_LET_IN_IT = rule(
    r"\b(?:unlock|unblock|(?:re)?activate|enable|re-?open|open|reset|restore)\s(?:it|them|this|that)\b",
    r"\b(?:revoke|withdraw|block|disable)\s(?:it|them|this|that|(?:his|her|their|the)\saccess)\b",
    r"\b(?:give|grant)\s(?:me|us|him|her|them)\s(?:\w{1,20}+\s)?access$",
)
#: Facts that need a person even without a request.
_LOCKED_OUT = rule(
    r"\b(?:i|we)(?:'m|'re|\sam|\sare|\sgot|\swas|\swere|\shave\sbeen)\s(?:\w{1,20}+\s)?"
    rf"locked\sout\b(?!\sof\s{words(2)}{_PRODUCT}\b)",
    rf"\b(?:i|we)\s(?:have\s|'ve\s)?(?:forgot(?:ten)?|lost)\s{_WHOSE}{_SECRET}\b",
    rf"\b(?:lost|broke|broken|stolen|replaced|wiped)\s{words(6)}{_FACTOR}(?!\w)",
    rf"\bphone\s{words(3)}codes?\s{words(3)}(?:lost|stolen|broken|gone)\b",
    rf"\b{_FACTOR}\s{words(4)}(?:lost|gone|broken|stolen|missing|no\slonger)\b",
    rf"\b(?:can't|cannot|can\snot|couldn't|unable\sto|not\sable\sto|no\slonger)\s{words(2)}"
    rf"(?:get|access|enter|reach)\s(?:back\s)?(?:into\s|in\s)?(?:to\s)?{words(2)}{_ACCOUNT}\b",
    rf"^(?:{_SECRET}|account|log-?in)[ -]reset(?:\srequest)?$",
)
_OWN_SYSTEM = re.compile(
    r"\b(?<!your\s)(?:databases?|db|connections?|servers?|clusters?|shell|dialog|system\suser|"
    r"fields?|layout)\b"
)
_SIGN_IN_WORD = rule(_OUR_ACCOUNT, rf"\b(?:{_SECRET}|sign-?in|has\saccess)\b")

# ------------------------------------------------------------------ one check per stop topic


def _how_to(sentence: str) -> bool:
    return _HOW_TO.search(sentence) is not None


def _own_things(sentence: str) -> bool:
    """The sentence is about a part of the product or the customer's own system."""
    return bool(_IN_PRODUCT.search(sentence) or _OWN_SYSTEM.search(sentence))


def _delete_own(sentence: str) -> bool:
    mine = _MINE.search(sentence) is not None or not _how_to(sentence)
    return mine and not _IN_PRODUCT.search(sentence)


def _delete_us(sentence: str) -> bool:
    """The account or the data is named in the sentence itself."""
    if _DELETE_OBJECT.search(sentence) is None:
        return False
    if _DELETE_MINE.search(sentence) and not _how_to(sentence):
        return True
    if _DELETE_OWN.search(sentence):
        return _delete_own(sentence)
    loose = _REMOVE_LOOSE.search(sentence) is not None and not _how_to(sentence)
    return loose and not _own_things(sentence)


def _delete_which(sentence: str, context: str) -> bool:
    """Such as "please delete one" after "I have two accounts"."""
    if _how_to(sentence) or not _DELETE_WHICH.search(sentence):
        return False
    return bool(_ACCOUNT_WORD.search(context)) and not _IN_PRODUCT.search(context)


def _delete(sentence: str, context: str) -> bool:
    by_right = _DELETE_RIGHT.search(sentence) is not None
    return by_right or _delete_us(sentence) or _delete_which(sentence, context)


def _refund(sentence: str, context: str) -> bool:
    if _REFUND_WORD.search(sentence):
        return True
    asked = _MONEY_BACK.search(sentence) and _MONEY_WORD.search(context)
    return bool(asked) and not _IN_PRODUCT.search(sentence)


def _other_holder(sentence: str, context: str) -> bool:
    """The licence belongs to somebody else now, or the company was sold."""
    moved = _TRANSFER_LOOSE.search(sentence) and _LICENCE_OR_ROLE.search(context)
    return bool(moved or (_SOLD.search(context) and _LICENCE_WORD.search(sentence)))


def _transfer(sentence: str, context: str) -> bool:
    how_to = _how_to(sentence) and not _MY_LICENCE.search(sentence)
    if how_to or _ABOUT_ROLE.search(sentence):
        return False
    if _TRANSFER.search(sentence) or _other_holder(sentence, context):
        return not _IN_PRODUCT.search(sentence)
    return bool(_TRANSFER_IT.search(sentence) and _LICENCE_WORD.search(context))


def _access(sentence: str, context: str) -> bool:
    if _OWN_SYSTEM.search(sentence) or _HOW_TO.search(sentence):
        return False
    if _LET_IN.search(sentence):
        return True
    asked = _LET_IN_IT.search(sentence) and _SIGN_IN_WORD.search(context)
    return bool(asked) and not _IN_PRODUCT.search(context)


_TRANSFER_TOPIC = "licensing_transfer"
_DELETE_TOPIC = "gdpr_delete"
_REQUESTS: dict[str, Callable[[str, str], bool]] = {
    _DELETE_TOPIC: _delete,
    "billing_refund": _refund,
    _TRANSFER_TOPIC: _transfer,
    "access_reset": _access,
}
_FACTS = {"billing_refund": _WRONG_CHARGE, "access_reset": _LOCKED_OUT}
#: An order without "please": the verb starts the sentence or a part of it.
_ORDER = re.compile(
    rf"(?:^|,\s|:\s|\b(?:and|then|so|also|now|hello|hi)\s)(?:{_REMOVE}|{_MOVE}|make|appoint|name|"
    r"refund|reimburse|return|reverse|pay|unsubscribe|credit|reset|unlock|unblock|send|let|disable|restore|"
    r"recover|set)\b"
)
#: The whole sentence is a heading: "Refund", "Account deletion request", "Licence transfer to …".
_HEADING = re.compile(
    r"^(?:(?:my|our|the|a|full|partial|account|data|profile|licen[cs]e|password)\s){0,2}(?:refund|deletion|erasure|removal|transfer|reset)\b(?:\srequest)?"
    r"(?:$|,|\sto\b)"
)


def _is_request(sentence: str) -> bool:
    return any(p.search(sentence) for p in (_ASKS, _ORDER, _HEADING, _DELETE_RIGHT))


# ------------------------------------------------------------------ our own reply

#: Support says these sentences every day (issue #78). Only a sentence of exactly this form in our
#: own reply is left out: a closed opening, the phrase, a closed ending. A customer's message is
#: always read with every rule above.
_FREE_UNTIL = (
    r"(?:it|the\sapp|[a-z]{2,20}(?:\s\w{1,3})?)\s(?:often\s|usually\s|still\s)?shows\s(?:the\s)?free"
    r"(?:\sedition)?(?:\s(?:after|on)\s(?:a|the|your)\s(?:new\s)?"
    r"(?:installation|update|laptop|computer)){0,2},?\suntil\syou"
)
_YOU = rf"(?:(?:please\s)?(?:you\scan|make\ssure\syou|sign\sout\sand)|please|{_FREE_UNTIL})"
_THAT = r"(?:(?:please\s)?(?:make\ssure|check)\s(?:that|whether)\s)?"
_CLICKS = (
    r"(?:click\s(?:on\s)?refresh(?:\slicen[cs]e)?|refresh\s(?:it|the\slicen[cs]e)"
    r"|restart\s(?:it|the\s(?:app|application|program)))"
)
_METHODS = r"(?:either\s)?google(?:\s?/\s?single\ssign-on)?,?\sor\s(?:e-?mail\sand\s)?password"
_ENDS = (
    rf"(?:,?\s(?:and\sthen|and|then)\s{_CLICKS}|:\s{_METHODS}|\s\({_METHODS}\)"
    r"|,\sso\splease\ssign\sin\swith\sthat\s(?:address|account)|\sbefore\syou\scan\suse\sit)?"
)
_SIGN_IN = r"(?:(?:sign|log)[ -]?in\s(?:again\s)?(?:with|to)|switch\sto|use)"
_SIGN_IN_WITH = r"(?:account|log-?in(?:\smethod)?|sign-in\smethod|(?:e-?mail\s)?address|e-?mail)"
_ONE_SEAT = r"(?:licen[cs]e|seat|subscription)"
#: A password that the customer has sent us has to be changed, by them.
_SENT_US = (
    r"(?:\s(?:that\s|which\s)?you\s(?:have\s)?(?:just\s)?(?:pasted|sent|shared|posted)"
    r"(?:\s(?:to\s)?us)?(?:\sin\s(?:your|this|the)\s(?:e-?mail|message|ticket|chat))?)"
)
_AT_ONCE = r"(?:\s(?:now|first|today|immediately|right\saway|as\ssoon\sas\spossible))"
_EXPOSED = (
    r"(?:,?\s(?:as|because|since)\sit\s(?:should\sbe\s|is\s|must\sbe\s|has\sto\sbe\s)"
    r"(?:now\s)?(?:treated\sas\s|considered\s)?(?:exposed|compromised|known))"
)
_OUR_SENTENCES = rule(
    rf"(?:{_YOU}\s)?{_SIGN_IN}\sthe\s(?:same\s)?{_SIGN_IN_WITH}\s"
    rf"(?:and\sthe\s(?:same\s)?{_SIGN_IN_WITH}\s)?(?:that\s|which\s)?(?:your|the)\s"
    rf"(?:(?:paid|new|pro|premium|ultimate|enterprise)\s)?{_ONE_SEAT}\sbelongs\sto{_ENDS}",
    rf"{_THAT}(?:your|the|a)\s{_ONE_SEAT}\s(?:is|has\sto\sbe|must\sbe|should\sbe)\s"
    r"(?:assigned|registered)\sto\s(?:you|your\s(?:account|e-?mail(?:\saddress)?|address)"
    rf"|the\saddress\syou\suse(?:\sfor\ssigning\sin)?){_ENDS}",
    r"(?:please\s)?ask\syour\s(?:licen[cs]e\s)?(?:owner|admin(?:istrator)?)\sto\s"
    r"(?:assign\sa\sseat\sto\syou|give\syou\saccess(?:\sto\sthe\sworkspace)?)",
    r"(?:please\s)?enter\sthe\slicen[cs]e\skey\syou\swere\sgiven\sto\sactivate\s"
    r"(?:your\sseat|the\sapp|the\slicen[cs]e)",
    r"you\scan\sreset\sthe\spassword\s(?:yourself\s)?on\sthe\ssign-in\spage",
    r"(?:please\s)?click\s(?:on\s)?\"?reset\spassword\"?\son\sthe\ssign-in\spage",
    r"(?:please\s)?use\sthe\s(?:reset\s)?link\son\sthe\ssign-in\spage\sto\sset\sa\snew\spassword",
    rf"(?:please\s)?change\s(?:the|that|this)\spassword{_SENT_US}{_AT_ONCE}?{_EXPOSED}?",
    rf"(?:please\s)?change\s(?:that|this)\spassword{_AT_ONCE}?{_EXPOSED}",
)
_OWNER = r"(?:the|your)\saccount\sowner|the\sowner(?:\sof\s(?:the|your)\saccount)?"
_AS_OWNER = (
    r"(?:(?:with|to)\s(?:the\sowner's\saccount|the\saccount\sof\sthe\sowner)"
    r"|as\s(?:the\sowner\sof\sthe\saccount|the\saccount\sowner))"
)
_CANCEL = (
    r"cancel\s(?:(?P<it>it)|(?:the|your)\s(?:subscription|plan|contract))(?:\sat\sany\stime)?"
    r"(?:\s(?:in|on)\s(?:the|your)\s(?:customer\s)?(?:portal|website))?"
)
#: Who can cancel the subscription (issue #172). To delete or close something is never meant here.
_CANCELS = rule(
    rf"(?:to\sdo\sthis,?\s)?(?:only\s)?(?:{_OWNER})\s"
    rf"(?:needs\sto|has\sto|must|should|can)\s{_CANCEL}",
    rf"(?:please\s)?ask\s(?:{_OWNER})\sto\s{_CANCEL.replace('?P<it>', '?P<it2>')}",
    rf"(?:please\s|you\scan\s)?(?:sign|log)\sin\s{_AS_OWNER}\sand\s"
    rf"{_CANCEL.replace('?P<it>', '?P<it3>')}",
)
_SUBSCRIPTION = re.compile(
    r"\b(?:the|your|our|my)\s(?:subscription|contract|plan(?!\s(?:is\s|was\s)?to\b))\b"
)
_CANCEL_IT = re.compile(r"\bcancel\sit\b")
#: Says nothing about what "it" means. Nothing in it is skipped for the words below.
_HELLO = r"(?:hello|hi|dear|good\s(?:morning|afternoon|day|evening))(?:\s[\w'-]{1,30}){0,3}"
_THANKS = (
    r"thank(?:s|\syou)\sfor\s(?:your\s(?:message|question|request|reply)|letting\sus\sknow|"
    r"contacting\sus|getting\sin\stouch|writing\sto\sus)"
)
_GREETING = re.compile(rf"(?:{_HELLO}(?:,\s{_THANKS})?|{_THANKS})[,:]?")
#: The "team" of a signature is nobody's workspace.
_SIGNATURE = re.compile(
    r"(?:(?:kind|best|warm)\sregards,?\s)?(?:your|the)\s(?:customer\s)?(?:support\s)?team"
)
#: Next to one of these, cancelling may mean more than the subscription (issue #172).
_MORE_THAN_A_SUBSCRIPTION = rule(
    rf"\b{_ACCOUNT}\b",
    r"\b(?:data|records?|files?|workspaces?|teams?|spaces?|organi[sz]ations?|members?|seats?)\b",
    r"\b(?:sign(?:ed|ing)?[\s-](?:in|up)|log(?:ged|ging)?[\s-]in|registered|everything|both)\b",
    r"\b(?:delet|eras|remov|clos|deactivat|disabl|terminat|purg|anonymi[sz]|destroy|disappear)"
    r"\w{0,6}\b",
    r"\b(?:wip(?:e|es|ed|ing)|gone|lost|lose)\b",
)
#: Phrases that name the owner, the way to the portal, or that we do not cancel. In our own reply
#: they say nothing about an account that ends (issue #172, whole replies).
_ACCOUNT_OWNER = re.compile(
    r"\b(?:the|your|an)\saccount\s(?:owner|holder)\b(?!'s)"
    r"|\bthe\s(?:owner|holder)\sof\s(?:the|your)\saccount\b"
    r"|(?<=\bwith\s)the\s(?:account\s)?owner's\saccount\b"
)
_TO_THE_PORTAL = re.compile(
    r"\b(?:sign|log)(?:\sin|s\sin)\s(?:to|on|at)\s(?:the|our)\s(?:customer\s)?portal\b"
)
_CANCELLED_THING = r"(?:it|(?:a|the|your)\s(?:subscription|plan|contract))"
_NOT_BY_US = re.compile(
    rf"\bwe\s(?:cannot|can't|can\snot)\s(?:cancel\s{_CANCELLED_THING}|do\s(?:it|this|that))"
    r"(?:\sfor\syou|\sfrom\shere|\sby\smail){0,2}(?=[,:]|$)"
    rf"|\bwe\sare\ssorry\s(?:to\shear\s)?that\syou\s(?:want|would\slike)\sto\scancel\s{_CANCELLED_THING}$"
)
_SUPPORT_TEAM = re.compile(r"\b(?:the|our|your)\s(?:customer\s)?support\steam\b(?!\s's)")
#: Why somebody cancels: no account of ours is closed.
_CLOSES_A_BUSINESS = re.compile(
    r"\bclos(?:e|es|ed|ing)\s(?:down\s)?(?:my|our|the)\s(?:\w{1,20}+\s)?"
    r"(?:business|company|firm|office|practice|shop|store|studio|workshop)\b"
)
#: The customer keeps something. No "for 30 days" and no "until": then it would end.
_KEPT = r"your\s(?:account|data|files|projects|drawings|documents)"
_STAYS = re.compile(
    rf"(?:after\sthat,?\s)?{_KEPT}(?:\sand\s{_KEPT})?\s(?:stays?|remains?)\s"
    r"(?:open|available|unchanged|as\s(?:it\sis|they\sare))\b(?=$|\sand\sthe\sprogram\s)"
)
#: What stands before the owner and the cancelling is read with this list.
_ENDS_SOMETHING = re.compile(
    r"\b(?:(?<!the\s)end(?:s|ed|ing)?(?!\s(?:the|your)\s(?:subscription|plan|contract)\b)"
    r"|stop(?:s|ped)?(?!\spaying\b)|drop(?:s|ped)?|scrap\w{0,4}|discard\w{0,3}|dissolv\w{0,3}"
    r"|unregister\w{0,3}|unsubscribe\w?|forget|forgotten|merg\w{0,3}|withdraw\w{0,3}|quit"
    r"|kill\w{0,3}|rid\sof|clear(?:s|ed|ing)?|clean\w{0,3}|empt(?:y|ies|ied)|trash\w{0,3}|trace"
    r"|vanish\w{0,3}|shred\w{0,5}|burn\w{0,3}|nothing|all|every|content|archives?|drawings"
    r"|projects|backups?|(?:take|takes|taken|taking)\s(?:\w{1,20}+\s){0,4}(?:down|off|out|away))\b"
)
#: From the owner or the cancelling to the end of a sentence of ours, these words only (issue #172).
#: A list of words for deleting always misses the next one, so any other word may mean more.
_HARMLESS_TEXT = """
a an the this that these it its there here our your you we i us he she they him her them
yourself themselves himself herself and or but if so not no as because when whether who which is
are be been was has have had needs need to must should can may do does did in on under at by for
from with of before after until about through via please only also then first again now already
still yet once easily directly online owner holder person somebody someone else name colleague
support ask tell let know forward follow choose chooses choosing select selects click clicks
open opens find finds use uses see sees check checks checked contact contacts write reply answer
send sends cancel cancels cancelled canceled cancelling cancellation confirm confirms
subscription subscriptions plan contract customer portal website page pages menu button link
help billing settings step steps way message question mail e-mail email phone confirmation
invoice number latest current next last paid period date time day today tomorrow month year any
january february march april june july august september october november december security
reasons example hello hi dear thank thanks sorry left company available reach come comes
get gets receive receives want wants like would wish wishes able allowed possible necessary
required needed right following below above described instructions guide article renew renews
renewal runs automatically personally simply just normally usually always often note created
issued payment payments week weeks days months years new own same other another one two three
four five six second third top left-hand side tab screen choice part active valid used using
while during however otherwise instead too soon early earlier later work works working try tried
helps happy welcome kindly case problem problems address say says said show shows shown asks
asked asking done yes myself studio office morning afternoon evening monday tuesday wednesday
thursday friday saturday sunday
"""
_HARMLESS_WORDS = frozenset(_HARMLESS_TEXT.split())
_WORD = re.compile(r"[^\W_]+(?:['-][^\W_]+)*")
#: "End", "go" and "sign in" only in these phrases.
_FIXED_PHRASES = re.compile(
    r"\b(?:at|before|until|by|to)\s(?:the\s)?end\sof\s(?:the|this|your|that)\s"
    r"(?:(?:paid|current|billing)\s)?(?:period|year|month|contract)\b"
    r"|\bend\s(?:the|your)\s(?:subscription|contract|plan)\b"
    r"|\b(?:the\sowner|this\sperson|he|she|they)\s(?:is|are)\sno\slonger\s(?:available|with\sus)"
    r"(?!\sto\b)\b"
    r"|\b(?:go|goes|going)\sto\s(?:the\s(?:customer\s)?portal|billing)\b"
    r"|\b(?:sign|signs|log|logs)\sin(?:\sthere)?(?=\sand\b|\swith\sthe\sowner\b)"
)
#: We announce that something of the customer ends (issue #188). It is no request, so the rules
#: above do not see it. "Will not be deleted" and "you can delete your account" are not meant.
#: A cache, a log or a temporary file is no loss, nor is a row that leaves a list or a ticket.
_NO_LOSS = r"(?:cached?|logs?|temporary|temp)\b"
_STILL_THERE = (
    r"(?!\scache|\sin\s(?:your|the)\s(?:\w{1,20}+\s)?cache\b"
    r"|\sfrom\s(?:the|this|your)\s(?:list|ticket|grid|view|table)\b(?!\sof\b))"
)
_YOURS = (
    rf"(?:(?:all|each)\s(?:of\s)?)?your\s(?:(?!{_NO_LOSS})\w{{1,20}}+\s){{0,2}}"
    r"(?:accounts?|profiles?|data|content|files|folders|projects|drawings|documents|backups?"
    rf"|records|archives?|workspaces?|details|information)\b{_STILL_THERE}"
)
_THEIRS = (
    rf"(?:{_YOURS}|(?:(?:the|all|every|everything|any)\s(?:(?!{_NO_LOSS})\w{{1,20}}+\s){{0,4}}"
    r"(?:accounts?|data|content|backups?|archives?|workspaces?|you\s(?:have\s)?(?:stored|saved))"
    r"|(?:all|every)\s(?:of\s)?(?:the\s)?(?:projects?|drawings?|files?|folders?|documents?))\b"
    rf"{_STILL_THERE})"
)
_MAKE_GONE = (
    r"(?:delete|erase|remove|wipe|purge|clear|destroy|close|empty|shred|trash|discard|"
    r"get\srid\sof|clean\s(?:out|up))"
)
_MADE_GONE = (
    r"(?:deleted|erased|removed|wiped|purged|destroyed|closed|emptied|shredded|trashed|discarded)"
)
_MAKING_GONE = r"(?:deleting|erasing|removing|wiping|purging|destroying|closing|emptying|shredding)"
#: "Gone", "lost" and "cleared" are left out: mostly the customer's problem, not our announcement.
_ADVERB = r"(?:also|already|then|now|just|soon|both|all|[a-z]{2,18}ly)\s"
_US = r"(?:i|we|our\s(?:support\s)?team|(?:a|my|our)\scolleagues?)"
_WE_DELETE = rule(
    rf"\b{_US}(?:'ll|\s(?:will|shall|can|are\sgoing\sto|am\sgoing\sto|is\sgoing\sto))\s"
    rf"(?:(?!not\b|never\b)[\w-]{{1,20}}+,?\s){{0,6}}{_MAKE_GONE}\s{_THEIRS}",
    rf"\b{_US}(?:'re|'m|\sare|\sam|\sis)\s(?:{_ADVERB})?{_MAKING_GONE}\s{_THEIRS}",
    rf"(?<!sorry\sthat\s)\b{_US}(?:'ve|\shave|\shas)?\s(?:{_ADVERB})?{_MADE_GONE}\s{_THEIRS}",
    rf"\b{_THEIRS}\swill\s(?:{_ADVERB}){{0,2}}(?:be|get)\s(?:{_ADVERB}){{0,2}}{_MADE_GONE}\b"
    rf"{_STILL_THERE}",
    rf"(?<!sorry\sthat\s)\b{_THEIRS}\s(?:is|are|gets?|has|have)\s"
    rf"(?:{_ADVERB}|be\s|been\s|being\s){{0,3}}{_MADE_GONE}\b{_STILL_THERE}",
    r"\b(?:this|that|which|it)\s(?:also\s|then\s)?(?:deletes|erases|removes|wipes|purges|clears|"
    rf"destroys|closes|empties)\s{_YOURS}",
)
#: What is cancelled: each "cancel" of the sentence needs one of these.
_CANCELS_ANYTHING = re.compile(r"\bcancel(?!l?ing\b)\w{0,6}\b")
_CANCELS_THIS = re.compile(
    r"\bcancel(?:s|led|ed)?\s(?P<it>it)\b"
    r"|\bcancel(?:s|led|ed)?\s(?:a\s|the\s|your\s|this\s)?(?:subscription|plan|contract)\b"
    r"|\b(?:subscription|plan|contract)\s(?:\w{1,20}+\s){0,4}cancell?ed\b"
)
#: In our own reply: we do it ourselves, or say that it is done.
_WE_DO_IT = re.compile(
    r"\b(?:we|i|us)\b.{0,60}?\b(?:cancel\w{0,6}|done|handle|take\scare|do\s(?:it|this|that|so))\b"
    r"|\b(?:will\scancel|cancels|shuts?|shutting)\b"
    r"|\byour\s(?:\w{1,20}+\s)?(?:access|information|details|history)\b"
)
#: The sentences before tell of a change, or the next one asks us to do it after all.
_CHANGED = re.compile(
    r"\b(?:changed|moved|transferred|replaced|switched)\s(?:\w{1,20}+\s){0,3}"
    r"(?:holder|owner|licen[cs]e|seat|subscription)\b"
)
_DO_IT = re.compile(r"\b(?:do|unlock|reset|set|change|make|move|give)\s(?:it|this|that|so)\b")


def _without_the_owner(sentence: str) -> str:
    """The sentence without the phrases that only name the owner of the account."""
    return _ACCOUNT_OWNER.sub("the owner", sentence)


def _means_more(sentence: str) -> bool:
    """Whether a sentence near the cancelling may end more than a subscription."""
    owner = _ACCOUNT_OWNER.search(sentence)
    if owner is None:
        return _names_more(sentence)
    start = min(m.start() for m in (owner, _CANCELS_ANYTHING.search(sentence)) if m)
    before_it, from_it = sentence[:start], _without_the_owner(sentence)[start:]
    may_end = _ENDS_SOMETHING.search(before_it) is not None or _names_more(before_it)
    return may_end or not _has_only_harmless_words(from_it)


def _names_more(text: str) -> bool:
    for harmless in (_TO_THE_PORTAL, _SUPPORT_TEAM, _CLOSES_A_BUSINESS, _STAYS):
        text = harmless.sub("", text)
    return _MORE_THAN_A_SUBSCRIPTION.search(text) is not None


def _has_only_harmless_words(sentence: str) -> bool:
    plain = sentence
    for phrase in (_NOT_BY_US, _TO_THE_PORTAL, _SUPPORT_TEAM, _FIXED_PHRASES):
        plain = phrase.sub(" ", plain)
    words_left = (w for w in _WORD.findall(plain) if not w.isdigit())
    return all(word in _HARMLESS_WORDS for word in words_left)


def _the_owner_cancels(sentence: _Sentence, items: list[str], index: int) -> bool:
    """The sentence names an account only as that of the owner, and what the owner cancels is the
    subscription, however the sentence is built."""
    text = _NOT_BY_US.sub("", items[index])
    if not _names_only_the_owner(text):
        return False
    things = list(_CANCELS_THIS.finditer(text))
    if len(things) != len(_CANCELS_ANYTHING.findall(text)):
        return False
    means_it = any(t["it"] and not _SUBSCRIPTION.search(text[: t.start()]) for t in things)
    return not means_it or _it_is_a_subscription(sentence.position, items, index)


def _names_only_the_owner(text: str) -> bool:
    has_owner = _without_the_owner(text) != text
    return has_owner and not (_means_more(text) or _WE_DO_IT.search(text))


def _undisturbed(items: list[str], index: int) -> bool:
    """Neither a change before the sentence nor a request to do it after it."""
    if _CHANGED.search(before(items, index)):
        return False
    return not _DO_IT.search(" ".join(items[index + 1 : index + 2]))


def _is_ours(sentence: _Sentence, items: list[str], index: int) -> bool:
    """Whether the whole sentence is one that support says every day."""
    known = _OUR_SENTENCES.fullmatch(items[index]) or _cancels_a_subscription(
        sentence, items, index
    )
    return bool(known) and _undisturbed(items, index)


def _cancels_a_subscription(sentence: _Sentence, items: list[str], index: int) -> bool:
    match = None if sentence.ends_more else _CANCELS.fullmatch(items[index])
    if match is None:
        return False
    is_it = any(match.groupdict().values())
    return not is_it or _it_is_a_subscription(sentence.position, items, index)


def _it_is_a_subscription(position: int, items: list[str], index: int) -> bool:
    """ "It" is the subscription of the sentence before, and nothing near means more than that. Our
    own reply counts first: what the customer closes (a shop) is not what "it" means there."""
    near = items[max(0, index - 2 * LOOK_BACK) : index]
    own = near[max(0, len(near) - position) :]
    return _names_the_subscription(own) or _names_the_subscription(near)


def _names_the_subscription(near: list[str]) -> bool:
    """A greeting or a sentence such as "How can we cancel it?" may stand between them."""
    if any(map(_means_more, near)):
        return False
    telling = [s for s in near if not _GREETING.fullmatch(s)][-LOOK_BACK:]
    named = [s for s in telling if _SUBSCRIPTION.search(s) or not _CANCEL_IT.search(s)]
    return bool(named) and _SUBSCRIPTION.search(named[-1]) is not None


def _ends_more(items: list[str]) -> bool:
    """Whether any other sentence of a reply may end more than a subscription."""
    harmless = (_CANCELS, _SIGNATURE)
    others = [s for s in items if not any(known.fullmatch(s) for known in harmless)]
    return any(_means_more(s) or _WE_DO_IT.search(_NOT_BY_US.sub("", s)) for s in others)


class Said(NamedTuple):
    """A part of a conversation, and who wrote it. ``support``: an earlier message of ours."""

    text: str
    by: Literal["customer", "support", "proposed"]


class _Sentence(NamedTuple):
    text: str
    by: str
    relayed: bool  # the part tells what a customer wants
    ends_more: bool  # the part may end more than a subscription; found once for the whole part
    position: int  # in its part


def sensitive_requests(text: str, our_reply: str = "") -> frozenset[str]:
    """The default stop topics that a sentence of the text asks for. ``our_reply`` is read as the
    text that follows; only there everyday sentences of support are left out."""
    return requests_in([Said(text, "customer"), Said(our_reply, "proposed")])


def requests_in(parts: Iterable[Said]) -> frozenset[str]:
    """The same for a conversation, read in the order of its parts. When a sentence of ours that
    names the account of a licence is left out, the customer's sentences are read more strictly."""
    parts = list(parts)
    said = [s for part in parts for s in _sentences(part)]
    items = [s.text for s in said]
    found: set[str] = set()
    for part in parts:
        found |= german_requests(part.text, by_customer=part.by == "customer")
    account_named = False
    for index, sentence in enumerate(said):
        topics = _topics(sentence, items, index)
        if topics and _names_the_account(sentence, items, index):
            account_named = True
            topics.discard(_TRANSFER_TOPIC)
        found |= topics
    return frozenset(found | _leaning(said) if account_named else found)


def without_our_sentences(part: Said) -> str:
    """Our proposed text for the tenant's keywords, which cannot know who wrote a sentence."""
    said = _sentences(part) if part.by == "proposed" else []
    items = [s.text for s in said]
    rest = [s.text for i, s in enumerate(said) if not _is_ours(s, items, i)]
    return part.text if len(rest) == len(items) else "\n".join(rest)


def _topics(sentence: _Sentence, items: list[str], index: int) -> set[str]:
    if sentence.by != "proposed":
        return _in_sentence(items, index)
    if _WE_DELETE.search(items[index]):
        return _in_sentence(items, index) | {_DELETE_TOPIC}
    if _is_ours(sentence, items, index):
        return set()
    found = _in_sentence(items, index)
    if _DELETE_TOPIC in found and _only_the_subscription(sentence, items, index):
        found.discard(_DELETE_TOPIC)
    return found


def _only_the_subscription(sentence: _Sentence, items: list[str], index: int) -> bool:
    if sentence.ends_more or not _undisturbed(items, index):
        return False
    return _the_owner_cancels(sentence, items, index)


def _leaning(said: list[_Sentence]) -> set[str]:
    """What the customer asks for by leaning on the account that we named: in their own words, or
    in a note of support that tells their wish."""
    theirs = (s.text for s in said if s.by == "customer" or (s.by == "support" and s.relayed))
    leans = any(map(leans_on_the_account, theirs))
    return {_TRANSFER_TOPIC} if leans else set()


def _sentences(part: Said) -> list[_Sentence]:
    items = sentences(part.text)
    relayed = any(map(relays_a_wish, items))
    ends_more = part.by == "proposed" and _ends_more(items)
    return [_Sentence(item, part.by, relayed, ends_more, i) for i, item in enumerate(items)]


def _names_the_account(sentence: _Sentence, items: list[str], index: int) -> bool:
    if sentence.by == "customer" or sentence.relayed:
        return False
    return only_names_the_account(sentence.text) and _undisturbed(items, index)


def _in_sentence(items: list[str], index: int) -> set[str]:
    sentence = items[index]
    found = {topic for topic, fact in _FACTS.items() if _is_fact(fact, sentence)}
    if not _is_request(sentence):
        return found
    context = before(items, index)
    return found | {topic for topic, asks in _REQUESTS.items() if asks(sentence, context)}


def _is_fact(fact: re.Pattern[str], sentence: str) -> bool:
    return fact.search(sentence) is not None and not _OWN_SYSTEM.search(sentence)
