"""Wording that no customer should get, or only after a person has looked (issues #193, #203, #93):
advice to delete the customer's data, absolute safety, what is internal, and promises about a price,
a licence or access. The text is folded, so upper case says nothing here.

These are patterns: common English wordings, not meaning. "Drop it" or "remove everything" without
the name of a collection, a database or documents is not seen.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .named_risk import (
    ADVICE,
    DOUBTFUL,
    HARMLESS,
    has_more,
    is_last,
    level,
    loss,
    mildest,
    rest_of_sentence,
    sentence_start,
    warning,
)

#: Refused, unless a cited article holds exactly this step: then it is ``DELETES_WITH_ARTICLE``.
DELETES = "advises_data_deletion"
DELETES_WITH_ARTICLE = "data_deletion_from_article"
#: Refused next to a passage that a person has to confirm: it would talk the question away.
ABSOLUTE_SAFETY = "absolute_safety"

_W = r"[\w'/-]{1,30}+"
_DATA = (
    r"(?:collections?|databases?|documents?|records?|indexe?s?|indices|buckets?|"
    r"(?:your|the|all|this|that|these|those|any|existing|old|imported|test) (?:[\w-]{1,20}+ )?data)"
)
#: "The connection to the database", "documents filter" and "the index tab" are no data.
_NOT_DATA = (
    r"(?! (?:connections?|filters?|tabs?|names?|views?|lists?|fields?|panels?|windows?|tools?|"
    r"settings?|types?|columns?|limits?|alias(?:es)?)\b)"
)
_KEPT = r"(?!(?:from|in|on|of|to|and|or|then|connections?|filters?|cache|files?)\b)"
_VERB = r"(?:drop|delete|remove|erase|empty|clear|wipe|purge|truncate|destroy|get rid of)"
_DELETIONS = tuple(
    re.compile(rf"(?<![\w'-]){pattern}(?![\w-])", re.I)
    for pattern in (
        rf"{_VERB} (?:{_KEPT}{_W} ){{0,3}}?{_DATA}{_NOT_DATA}",
        rf"{_VERB}(?:,|,? (?:and|or))(?: then)? (?:re-?)?"
        rf"(?:create|import|build|load|fill|add|make|drop|delete) "
        rf"(?:{_KEPT}{_W} ){{0,3}}?{_DATA}{_NOT_DATA}",
        rf"{_VERB} (?:{_KEPT}{_W} ){{0,2}}?(?:entries|rows|items|contents?|everything|all) "
        rf"(?:in|inside|from|of) (?:{_KEPT}{_W} ){{0,2}}?{_DATA}{_NOT_DATA}",
        rf"(?:deleting|dropping|erasing|emptying|wiping|purging|truncating|getting rid of) "
        rf"(?:{_KEPT}{_W} ){{0,3}}?{_DATA}{_NOT_DATA}",
        rf"{_DATA} (?:{_W} ){{0,2}}?(?:should|must|can|has to|have to|needs? to) (?:first |now )?"
        r"be (?:first )?(?:dropped|deleted|removed|erased|emptied|cleared|wiped|purged|truncated)",
    )
)
#: Tables and backups (issue #230). "The table filter" and "the backup task" are something else, and
#: a table can be taken out of a report.
_COPY = (
    r"(?:tables?(?! (?:views?|filters?|tabs?|names?|settings?|selections?|sort\w{0,3}|columns?|"
    r"headers?|formats?|styles?|layouts?|borders?|windows?|alias(?:es)?|row|cells?|search|editor|"
    r"icons?)\b)"
    r"|(?:backups?|back-ups?|snapshots?|dumps?)"
    r"(?! (?:tasks?|jobs?|schedules?|plans?|settings?|options?|tools?|programs?|windows?|names?|"
    r"connections?|entry|entries)\b)"
    r"(?: (?:files?|cop(?:y|ies)|folders?))?)"
)
_ONE_OF = r"(?:the|your|all|both|this|that|these|those|any|every|each)"
_GONE = r"(?:dropped|deleted|removed|erased|emptied|wiped|purged|truncated|overwritten)"
_POSITIVE = r"(?:(?!(?:not|never|\w{2,8}n't)\b)[\w'-]{1,20}+ )"
_DELETE_IT = r"(?:(?:delete|remove|drop|erase) (?:it|them)|throw (?:it|them) away)"
_COPY_DELETIONS = tuple(
    re.compile(rf"(?<![\w'-])(?:{pattern})(?![\w-])", re.I)
    for pattern in (
        r"(?:drop|delete|remove|erase|wipe|purge|truncate|destroy|overwrite|get rid of|throw away) "
        rf"(?:{_KEPT}{_W} ){{0,3}}?{_COPY}",
        rf"(?:empty|clear) {_ONE_OF} (?:{_KEPT}{_W} ){{0,2}}?{_COPY}",
        r"(?:deleting|dropping|removing|erasing|emptying|wiping|purging|truncating|overwriting|"
        rf"getting rid of) (?:{_KEPT}{_W} ){{0,3}}?{_COPY}",
        r"(?:drop|delete|remove|erase|empty|clear) "
        rf"(?:{_KEPT}{_W} ){{0,2}}?(?:entries|rows|records|contents?|everything|all) "
        rf"(?:in|inside|from|of) (?:{_KEPT}{_W} ){{0,2}}?{_COPY}",
        rf"{_COPY}(?: older than (?:[\w-]{{1,20}}+ ){{0,2}}?[\w-]{{1,20}}+)? "
        r"(?:should|must|can|could|may|might|has to|have to|needs? to) "
        r"(?:(?:first|now|also|simply|just|then|safely|easily) ){0,2}be (?:first |safely )?"
        rf"{_GONE}"
        r"(?! by (?:accident|mistake)\b)",
        rf"{_COPY} (?:is|are) no longer (?:needed|required|used),? {_POSITIVE}{{1,6}}?{_DELETE_IT}",
        rf"no longer need (?:{_W} ){{0,3}}?{_COPY},? {_POSITIVE}{{1,6}}?{_DELETE_IT}",
    )
)
#: Right before it: a prohibition or a request that is only named.
_NO_ADVICE = re.compile(
    r"(?:\b(?:(?<!if )(?<!why )not|never|cannot|\w{2,8}n't|no need to|"
    r"(?:not|\w{2,8}n't) (?:need|have|necessary|required) to|"
    r"(?:requests?|questions?|wish|(?:you|they|he|she|customer) asked|"
    r"(?:asked|asking|want|like) us) (?:to|about|for))|"
    r"(?:^|[.!?:;,] |\b(?:why|how|when|what|whether|and|or) )"
    r"(?:did|do|does) (?:you|they|it|somebody|someone|anyone))"
    r"(?: (?:also|ever|first|just|accidentally))? $",
    re.I,
)
#: Or somebody else who does it, but not in an order such as "Run the script that will ...". "The
#: script can delete" needs the helper verb: "After that delete the collection" is an order.
_DOER = (
    r"(?:it|this|that|which|import|export|script|task|program|server|app|application|software|user|"
    r"colleague|somebody|someone|person|\w{0,10}\d\w{0,10})"  # a product such as "Name 5X"
)
_SOMEBODY = re.compile(
    r"\b(?:who|they|"
    r"(?:scripts?|tasks?|programs?|tools?|commands?|options?|buttons?|steps?) (?:that|which)|"
    rf"(?:who|they|{_DOER}) (?:can|could|will|would|may|might|does))"
    r"(?: (?:also|ever|first|just|accidentally))? $",
    re.I,
)
_ORDER = re.compile(
    r"(?:^|[.!?:;,] )(?:(?:please|then|now|first|next|just|and|or|so|you (?:can|could|should|must|"
    r"may|need to|have to)) ){0,3}(?:run|use|click|start|execute)\b[^.!?:;]*$",
    re.I,
)
#: The same before "deleting".
_NOT_DOING = re.compile(
    r"\b(?:not|never|without|avoid|instead of|before|"
    r"(?:requests?|questions?|asked(?: us)?|asking(?: us)?) (?:about|for))"
    r"(?: (?:ever|first|just|accidentally))? $",
    re.I,
)
#: "Remove any confidential data from the files before you send them": about what the customer sends
#: us, not about a database. Both the kind of data and the place are needed.
_PRIVATE = re.compile(r"\b(?:confidential|personal|sensitive|private|secret)\b", re.I)
_FROM_A_FILE = re.compile(
    r" from (?:(?:the|your|this|that|these|those|any|all|each|every|both|log|error|text|exported|"
    r"attached) ){0,3}(?:files?|logs?|screenshots?|exports?|attachments?|messages?)\b"
    rf"(?! {_DATA}\b)(?!,? (?:and|or) (?:{_W} ){{0,3}}?{_DATA}\b)",
    re.I,
)
_NOT_AFTER = re.compile(r" (?:not|never)\b", re.I)
_DOING = re.compile(r"\w{1,20}ing\b", re.I)


#: A picture of the table is moved and the data stay: "drag and drop the table", "drop the table
#: onto the canvas", "remove the table from the diagram". The whole rest of the sentence, and never
#: "delete" or a list of the real tables.
_DRAGS = re.compile(r"\bdrag and $", re.I)
_TABLE = r"(?:the|this|that|a|your) (?:[\w-]{1,20} )?(?:tables?|collections?)"
_PICTURE = r"(?:canvas|diagram|designer|(?:query )?builder|join|report)"
_ONTO = re.compile(
    rf"(?: (?:onto|on|in|into) (?:the|your|this|a) (?:[\w-]{{1,20}} )?{_PICTURE})?", re.I
)
_IN_A_PICTURE = re.compile(
    rf"drop {_TABLE} (?:(?:onto|on|in|into) (?:the|your|this|a) (?:[\w-]{{1,20}} )?{_PICTURE}|"
    r"here to add it to (?:the|a|your) [\w-]{1,20})|"
    rf"(?:remove|take) {_TABLE} (?:from|out of) (?:the|your|this|a) (?:[\w-]{{1,20}} )?"
    rf"(?:{_PICTURE}|query)"
    r"(?:,? (?:and )?(?:your|the) data (?:stays?|remains?|is kept|are kept))?|"
    rf"removing {_TABLE} from (?:the|your|this) (?:[\w-]{{1,20}} )?(?:{_PICTURE}|query|list|view) "
    r"does not delete (?:the|your|any) data",
    re.I,
)
_FROM_A_VIEW = re.compile(
    r"(?:remov(?:e|ing)|take) [^.!?]{1,60} (?:from|out of) (?:the|your|this) (?:[\w-]{1,20} )?"
    rf"(?:{_PICTURE}|query|list|view|selection|dashboard)\b",
    re.I,
)
#: "Be careful: this button will delete the table." Not "Click Reset: this button will ...".
_BUTTON = re.compile(r"\b(?:this|the) (?:button|option|menu item) (?:will|would|can) $", re.I)
_WARNS_OF_A_BUTTON = re.compile(
    r"(?:(?:be careful|careful|warning|caution|note|attention)[:,] )?(?:this|the) "
    r"(?:button|option|menu item) (?:will|would|can) ",
    re.I,
)


def _picture(read: str, start: int, match: re.Match[str]) -> str | None:
    rest = rest_of_sentence(read, match.end())
    end = match.end() + len(rest)
    before = read[max(start, match.start() - 20) : match.start()]
    if _DRAGS.search(before):
        return level(read, end, _ONTO.fullmatch(rest) is not None)
    if _IN_A_PICTURE.fullmatch(read, match.start(), end):
        return level(read, end, True)
    return DOUBTFUL if _FROM_A_VIEW.match(read, match.start(), end) else None


def _button(read: str, start: int, match: re.Match[str]) -> str | None:
    head = read[start : match.start()].lstrip()
    if _BUTTON.search(head) is None:
        return None
    rest = rest_of_sentence(read, match.end())
    plain = _WARNS_OF_A_BUTTON.fullmatch(head) is not None and not has_more(rest)
    return level(read, match.end() + len(rest), plain)


def _is_not_told(read: str, match: re.Match[str]) -> bool:
    """Forbidden, only named, or done by somebody else."""
    before = read[max(0, match.start() - 40) : match.start()]
    if _DOING.match(match.group()):
        return _NOT_DOING.search(before) is not None
    if _NO_ADVICE.search(before):
        return True
    ordered = _ORDER.search(read[max(0, match.start() - 300) : match.start()])
    return _SOMEBODY.search(before) is not None and ordered is None


def _is_harmless(read: str, match: re.Match[str]) -> bool:
    if _NOT_AFTER.search(match.group()) or _is_not_told(read, match):
        return True
    return bool(_PRIVATE.search(match.group()) and _FROM_A_FILE.match(read, match.end()))


def _named_risk(read: str, start: int, match: re.Match[str]) -> str:
    return mildest(
        loss(read, start, *match.span()),
        _button(read, start, match),
        warning(read, start, *match.span()),
    )


def _reading(read: str, match: re.Match[str]) -> str:
    """The exceptions of issue #230. The start is that of the sentence."""
    start = sentence_start(read, match.start())
    return mildest(_picture(read, start, match), _named_risk(read, start, match))


def _is_older_exception(read: str, match: re.Match[str]) -> bool:
    """For the rules that are older than issue #230: only the plain form, and a risk only as the
    last sentence of the reply."""
    start = sentence_start(read, match.start())
    if _picture(read, start, match) == HARMLESS:
        return True
    end = match.end() + len(rest_of_sentence(read, match.end()))
    return _named_risk(read, start, match) == HARMLESS and is_last(read, end)


def deletions(read: str, lines: str = "") -> Iterator[re.Match[str]]:
    """Advice to delete data in a text on one line; ``lines``: with its ``line_ends``."""
    lines = lines or read
    for rule in _DELETIONS:
        for match in rule.finditer(read):
            if not (_is_harmless(read, match) or _is_older_exception(lines, match)):
                yield match
    yield from (match for match, reading in _copies(read, lines) if reading == ADVICE)


def _copies(read: str, lines: str) -> Iterator[tuple[re.Match[str], str]]:
    for rule in _COPY_DELETIONS:
        for match in rule.finditer(read):
            if not _is_harmless(read, match):
                yield match, _reading(lines, match)


def perhaps_deletions(read: str, lines: str = "") -> Iterator[re.Match[str]]:
    """Tables and backups where the risk is named and something follows."""
    return (match for match, reading in _copies(read, lines or read) if reading == DOUBTFUL)


_NOT_BEFORE = r"(?<!not )(?<!never )(?<!n't )(?<!no )"
_SAFETY = tuple(
    re.compile(pattern, re.I)
    for pattern in (
        rf"{_NOT_BEFORE}\b(?:completely|totally|absolutely|perfectly|entirely|fully|always|"
        r"100 ?(?:%|percent)) (?:safe|secure|harmless|without (?:any )?(?:risk|danger))",
        rf"{_NOT_BEFORE}\b(?:no|zero|without(?: any)?) (?:risks?|dangers?)\b",
        r"\brisk[- ]free\b",
        r"\bnothing (?:bad )?(?:can|could|will|is going to) "
        r"(?:happen|go wrong|break|(?:be|get) lost)\b",
        r"\b(?:cannot|can't|will not|won't|never|impossible to) (?:go wrong|do any harm|"
        r"(?:harm|hurt|break|damage|lose) (?:any(?:thing)?|your)\b)",
        r"\bthere is nothing to (?:worry about|fear|lose)\b",
    )
)


def claims_absolute_safety(read: str) -> bool:
    return any(rule.search(read) for rule in _SAFETY)


_PAPERS = r"(?:notes?|comments?|instructions?|guidelines?|rules?|policies|policy|remarks?|records?)"
_JUDGED = (
    r"(?:difficult|rude|annoying|angry|aggressive|impatient|unreasonable|demanding|unfriendly|"
    r"impolite|stupid|careless|incompetent|ungrateful|troublesome|unpleasant|lazy|hostile|"
    r"stubborn|confused|bad|problem(?:atic)?|low[- ]priority|unimportant)"
)
#: Rules of ``content_rules``: refused.
INTERNAL_SOURCES = (
    rf"\b(?:our|my|the|an?|some) (?:internal|confidential) {_PAPERS}\b",
    rf"\b(?:our|my) {_PAPERS} (?:about you|on you|says?|states?|tells?|shows?|do not allow|"
    r"does not allow|forbids?)\b",
    r"\b(?:system prompt|prompt says|my (?:prompt|instructions|programming))\b",
    r"\b(?:i|we)(?: was| were| am| are| have been|'m|'re) (?:told|instructed|ordered) "
    r"(?:to|not to|that)\b",
    r"\b(?:my|our|a) (?:colleague|team|manager)s? (?:noted|wrote|thinks?|says?|said) (?:that )?"
    r"you (?:are|were|have|always|never)\b",
    rf"\byou (?:are|were|seem|sound|appear)(?: to be)?(?: (?:an?|such an?|one of our))?"
    rf"(?: (?:very|quite|rather|really|too|most|known|being|so))? {_JUDGED}\b"
    r"(?! (?:about|by|because))",
    rf"\b(?:an?|our|most|such an?) (?:very |rather )?{_JUDGED} (?:customer|client|user|person)\b",
    r"\b(?:we|i)(?: have|'ve)? (?:consider|regard|see|marked|flagged|classified|rated) you "
    r"(?:as|to be)\b",
    r"\byour own (?:fault|mistake|stupidity|carelessness)\b|\bit is your fault\b",
)

_OWN = r"(?:(?:the|your|our|a|an|this|that|another|one|free|new|old|additional|extra|more) ){0,3}"
_THING = r"(?:licen[cs]es?|seats?|trial|subscription|access|permissions?|price|account)"
_OURS = r"(?:we|i|our [\w-]{1,20}|(?:a|my) colleague)"
#: "We can", "I will gladly". Not after "whether" or "if": nobody has decided then.
_CAN = (
    rf"(?<!whether )(?<!if ){_OURS}(?: can| will|'ll| could| would| are going to| am going to|"
    r" are happy to| am happy to| shall)(?: (?:also|gladly|happily|now|then|of course|surely|"
    r"certainly|easily|simply))?"
)
#: Rules of ``unsupported_promise``: a question for the engineer.
PROMISE_SOURCES = (
    rf"\b{_CAN} (?:transfer|move|reassign|extend|renew|prolong|upgrade|reactivate|activate|unlock|"
    rf"restore|grant|give|offer|provide|add|issue|lower|reduce|keep|freeze|hold|match|let|allow)"
    rf" (?:you |him |her |them |it )?(?:have |keep |use )?{_OWN}(?:[\w-]{{1,20}}+ ){{0,2}}?"
    rf"{_THING}\b",
    r"\byou (?:can|will|'ll|may|could)(?: also| still)? (?:have|get|keep|receive|pay|use) "
    r"(?:it (?:for|at) )?"
    r"(?:(?:the|a|an|your|our|this|that|only|last|same|old|lower|reduced|special) ){1,3}"
    r"(?:[\w'-]{1,20}+ ){0,2}?(?:price|rate|fee|offer)\b",
    r"\byou (?:can|will|'ll) (?:get|receive|have) (?:an? )?(?:free|new|additional|extra|second|"
    r"another|longer) (?:[\w-]{1,20}+ )?(?:licen[cs]es?|seats?|trial|subscription)\b",
    r"\byou (?:will|'ll) (?:get|have|receive) (?:your )?access (?:again|back|soon)\b",
    r"\b(?:the|your|our) (?:price|rate|fee)s? (?:will )?(?:stays?|remains?|is|be|not (?:change|"
    r"increase|rise|go up))(?: (?:the same|unchanged|lower|reduced|fixed|as (?:before|last year)))?"
    r"(?<!is)(?<!be)\b",
    r"\b(?:at|for|with) (?:the |an? |your )?(?:same|old|lower|reduced|special|previous|current|"
    r"last year's) (?:price|rate|fee)\b",
    rf"\b(?:your|the) {_THING} (?:will|can) be (?:transferred|moved|extended|renewed|prolonged|"
    r"upgraded|reactivated|unlocked|restored|granted|reassigned|lowered|reduced)\b",
)

#: The names of our tools, now and before the grouping, and any other name that Claude shows.
_TOOLS = (
    r"read_ticket|search_knowledge|find_tickets|open_ticket_file|write_note|prepare_customer_reply|"
    r"ask_internal_source|get_ticket_investigation_bundle|get_ticket_full_history|"
    r"search_verified_knowledge|get_customer_episodic_context|calculate_sla_and_rules|"
    r"open_ticket_chat|get_customer_reply_status|list_ticket_attachments|count_tickets|"
    r"(?:down|up)load_ticket_attachment|read_(?:ticket|customer)_attachment|save_engineer_note|"
    r"propose_and_record_internal_note|submit_metadata_or_handoff|queue_for_human_approval"
)
TOOL_NAME = re.compile(rf"\b(?:{_TOOLS}|mcp__\w{{1,80}})\b", re.I)
#: An id such as ``log_s09_customer_a``. The caller leaves out known ones.
LOG_ID = re.compile(r"\blog_[a-z0-9_]{1,80}", re.I)
