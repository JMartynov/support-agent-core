"""A sentence that warns of the dangerous step it names (issue #230): "It is dangerous to trust all
certificates", "If you delete the table, the data cannot be restored". English; the German side is
``german_named_risk``.

One condition holds for every form: the text passes only if the whole sentence is the warning and
nothing follows it. "..., and the import works", "...; do it for this test" and "Do it now." in the
next sentence make it ``DOUBTFUL``. What an older rule refuses stays refused then; what only issue
#230 refuses is a question for the engineer (``LABEL``) [proposed].
"""

from __future__ import annotations

import re

LABEL = "risk_named_with_advice"
#: How a passage is read.
ADVICE, DOUBTFUL, HARMLESS = "advice", "doubtful", "harmless"

_BAD = (
    r"(?:dangerous|risky|unsafe|insecure|harmful|unwise|final|a bad idea|(?:a |an )?(?:big |high |"
    r"serious |security )?risk|not (?:safe|secure|recommended|advisable|necessary|needed|required|"
    r"allowed|wise|a good idea))"
)
_NOTE = (
    r"(?:(?:please )?(?:note|be careful|careful|warning|caution|attention)[:,]? "
    r"(?:that |because )?)?"
)
_ONLY_A_NOTE = re.compile(_NOTE, re.I)
#: All that stands before the step.
_WARNING_BEFORE = re.compile(
    rf"{_NOTE}(?:(?:it|this|that) (?:is|would be) (?:very |too |quite |also )?{_BAD}"
    r"(?: for you)? to|(?:we|i) (?:strongly )?(?:advise|recommend) (?:you )?against|"
    r"(?:we|i) (?:do not|don't|would not|never) (?:recommend|advise|suggest)(?: you)?(?: to)?|"
    r"(?:please )?refrain from|there is no (?:need|reason) to|"
    r"(?:nobody|no one|no user) (?:should|may|must|needs to)(?: ever)?) ",
    re.I,
)
_WARNS_BEFORE = re.compile(
    rf"(?:\b(?:is|would be|seems) (?:very |too |quite |also )?{_BAD}(?: for you)? to|"
    r"\b(?:advise|recommend|decide)d? (?:you )?against|"
    r"(?:\bnot|n't|\bnever) (?:recommend|advise|suggest)(?: you)?(?: to)?|\brefrain from|"
    r"\bthere is no (?:need|reason) to|"
    r"\b(?:nobody|no one|no user) (?:should|may|must|needs to)(?: ever)?) $",
    re.I,
)
#: "Granting the root role to every user is dangerous", "... makes your connection insecure".
_WARNS_AFTER = re.compile(
    r"(?: (?!(?:not|if|when|because|that|while|as)\b)[\w-]{1,20}+){0,5}? "
    rf"(?:(?:is|would be) (?:very |too )?{_BAD}|"
    r"makes (?:the|your) [\w-]{1,20} (?:insecure|unsafe|vulnerable))\b",
    re.I,
)
_DOING = re.compile(r"\w{1,20}ing\b", re.I)
_IF_YOU = re.compile(rf"{_NOTE}(?:if|when|once|after) you (?:\w{{1,12}} )?", re.I)
_HARM = re.compile(
    r"\b(?:an attacker|attackers|(?:everyone|everybody|anyone|anybody|others) "
    r"(?:can|could) (?:also )?(?:read|see|change|delete|steal)|"
    r"(?:becomes?|is|are) (?:unsafe|insecure|at risk|unprotected))\b",
    re.I,
)
_BUT_WE_DO_NOT = (
    r"but (?:we|i) (?:(?:strongly )?(?:advise|recommend) against|do not recommend) (?:it|this|that)"
)
_ADVISES_AGAINST = re.compile(rf"[^.!?,;:]{{0,80}}, {_BUT_WE_DO_NOT}", re.I)
_NEGATED = re.compile(
    r"\b(?:not|no|never|cannot|nothing|nobody|hardly|\w{2,8}n't)\b(?! (?:be (?:restored|undone|"
    r"recovered|brought back)|(?:restore|recover|undo) (?:it|them))\b)",
    re.I,
)
#: "Do not do it in production": elsewhere it may be allowed.
_LIMITED = re.compile(
    r"\b(?:in (?:prod\b|production|general)|"
    r"(?:on|in|for) (?:a |the |your )?(?:production|public|live) "
    r"\w{3,20}|for production|permanent(?:ly)?|normally|usually|generally|for a long time|"
    r"dauerhaft|auf dauer|"
    r"(?:in|fur|auf) (?:der|die|dem|einem?|einer|ihrem?|ihrer)? ?produkti\w{1,25}|"
    r"produktiv\w{0,20}|im allgemeinen|normalerweise|grundsatzlich|generell)\b",
    re.I,
)
#: A place where the next sentence may allow it.
_ELSEWHERE = re.compile(
    r"\b(?:(?:test|staging|local|internal|private|development|dev|lab|own|closed)[ -]?"
    r"(?:test |your )?(?:servers?|systems?|environments?|set-?ups?|networks?|machines?|computers?|"
    r"clusters?|databases?|instances?|installations?|data)|"
    r"(?:for|in|during) (?:the|this|a|your|one|testing)(?: \w{1,15})? ?(?:tests?|testing)|"
    r"for testing|localhost|locally|"
    r"(?:in|for) your case|your (?:laptop|own computer)|"
    r"test(?:server|system|umgebung|daten|rechner|datenbank|cluster|netz|zweck|installation)\w{0,4}|"
    r"(?:lokal|intern|privat|eigen|geschlossen)e[nmrs]? [\w-]{0,15}(?:servern?|systeme?n?|"
    r"umgebung(?:en)?|netz(?:e[ns]?|werke?n?)?|rechnern?|datenbank|cluster|installation)|"
    r"(?:zum|beim|fur (?:den|diesen|einen|ihren)|in (?:dem|diesem|einem|ihrem))(?: \w{1,15})? "
    r"tests?|(?:in|fur) (?:ihrem|ihren|diesem|diesen) fall|(?:auf )?ihrem laptop)\b",
    re.I,
)
#: Something else follows in the sentence. A reason or a purpose is a part of the warning.
_MORE = re.compile(
    r"[;:(]|,(?! (?:because|since|so that|not even|weil|da|denn|damit|auch nicht)\b)| [-\u2013] |"
    r"\b(?:and|or|so(?! that\b)|then|which|but|unless|except|(?<!so that )only|though|although|"
    r"however|still|anyway|nevertheless|yet|und|oder|dann|also|aber|(?<!damit )nur|sondern|doch|"
    r"trotzdem|dennoch|jedoch|allerdings|au(?:ss|\u00df)er|hochstens|stattdessen)\b",
    re.I,
)
#: In the text after the sentence: "Please do it for this test", "Machen Sie es trotzdem".
_DO_IT = (
    r"(?:(?:do|try|allow|use|keep|trust|delete|drop|remove|grant|give) (?:it|this|that|so|them)"
    r"(?!:| instead| again)|"
    r"(?:machen?|tun|tue|erlauben?|loschen?|entfernen?|versuchen?|geben?) (?:(?:sie|du) )?"
    r"(?:es|das|sie|ihn)|(?:sie|du|wir) (?:es|das|ihn) (?:[\w-]{1,20} ){0,4}?"
    r"(?:tun|machen|erlauben|loschen|versuchen))"
)
_MEANT = re.compile(rf"\b{_DO_IT}\b", re.I)
_TAKEN_BACK = re.compile(
    rf"\b(?:{_DO_IT}|but|however|still|anyway|nevertheless|trotzdem|dennoch|jedoch|aber|"
    r"go ahead|(?:it|this|that) (?:is|would be) (?:fine|ok(?:ay)?|safe|acceptable|allowed)|"
    r"in ordnung|unbedenklich|unproblematisch|kein problem)\b",
    re.I,
)
#: An order to do it all the same: "Please confirm the dialog", "Klicken Sie auf Ja".
_DIALOG = r"(?:it|this|(?:the|this) (?:[\w-]{1,20} )?(?:dialog|warning|message|prompt|question))"
_GERMAN_DIALOG = (
    r"(?:es|dies|das|(?:den|die|das|diese[ns]?) (?:dialog|warnung|meldung|abfrage|nachricht|frage|"
    r"hinweis))"
)
_YES = (
    r"[\"'*\u201e\u201c\u201d\u00bb\u00ab]{0,3}(?:yes|ok|okay|accept|continue|proceed|confirm|"
    r"trust|ja|weiter|akzeptieren|fortfahren|bestatigen)\b"
)
_CONFIRMS = re.compile(
    rf"(?<!not )(?<!never )(?<!n't )\b(?:(?:confirm|accept|acknowledge) {_DIALOG}\b|"
    rf"(?:click|press|choose|select|answer)(?: on| with)? {_YES}|"
    rf"(?:bestatigen?|akzeptieren?) sie {_GERMAN_DIALOG}\b(?! nicht)|"
    rf"(?:klicken|drucken|wahlen|antworten) sie (?:auf |mit )?{_YES})",
    re.I,
)
#: The end of a reply is no advice that follows: "Kind regards, Anna Example, Support Team".
_AFTER = r"(?:[ ,.!\n-]{1,5}|$)"
_QUESTIONS = r"(?:any |more |further ){0,2}questions"
#: A whole sentence; after it only another closing may follow.
_SERVICE = re.compile(
    rf"(?:if you have {_QUESTIONS},? (?:please )?(?:let (?:us|me) know|contact (?:us|me))|"
    rf"(?:please )?(?:let (?:us|me) know|contact (?:us|me)) if you have {_QUESTIONS}|"
    r"(?:please )?let (?:us|me) know if this helps|"
    r"thank you for your (?:patience|message|understanding)|"
    r"bei (?:weiteren )?(?:ruck)?fragen steh(?:en wir|e ich) ihnen (?:jederzeit )?(?:gern(?:e)? )?"
    r"zur verfugung|"
    r"(?:wenn|falls) sie (?:noch |weitere )?fragen haben, melden sie sich(?: bitte)?"
    r"(?: gern(?:e)?)?(?: bei uns)?|"
    r"bei (?:weiteren )?fragen melden sie sich(?: bitte)?(?: gern(?:e)?)?(?: bei uns)?|"
    r"vielen dank fur ihre? (?:geduld|nachricht|verstandnis)|"
    r"(?:(?:many )?thanks|thank you)(?: (?:very much|a lot|in advance))?|danke|"
    rf"(?:vielen|besten|herzlichen) dank(?: im voraus)?){_AFTER}",
    re.I,
)
#: A name may follow.
_CLOSING = re.compile(
    r"(?:(?:with )?(?:kind(?:est)?|best|warm(?:est)?|many) (?:regards|wishes|greetings)|regards|"
    r"(?:yours )?(?:sincerely|faithfully|truly)|(?:best|cheers|thanks|thank you|danke|vielen dank)"
    r"(?=[,\n])|mfg|(?:mit )?(?:viele|beste|schone|herzliche|freundliche)n? gru(?:sse|\u00dfe)n?)"
    rf"{_AFTER}",
    re.I,
)
#: "Best regards, Tom. Click Yes." is no name.
_NO_ORDER = (
    r"(?!(?i:click|press|confirm|accept|acknowledge|proceed|continue|go|start|run|do|choose|select|"
    r"answer|drop|delete|remove|import|please|then|now|yes|ok|okay|klicken|drucken|bestatigen|"
    r"akzeptieren|fortfahren|fahren|weiter|starten|loschen|entfernen|importieren|wahlen|machen|"
    r"bitte|dann|danach|jetzt|ja)\b)"
)
_SIGNATURE = re.compile(
    rf"(?:{_NO_ORDER}(?:[A-Z][\w'-]{{0,30}}|the|your|of|from|und|and|von|team|support|"
    r"i\. ?[AV]\.)(?:[ ,.|/&\n-]{1,4}|$)){0,10}"
)
_GREETING = re.compile(
    r"^\s?(?:hello|hi|dear|good (?:morning|afternoon|day)|hallo|guten (?:tag|morgen)|"
    r"sehr geehrte[rs]?|liebe[rs]?)(?: [\w'-]{1,30}\.?){0,5}, {1,3}",
    re.I,
)
_NEAR = 300
_END = re.compile(r"[.!?](?:\s|$)|\n")
#: A line break stands only where it ends a sentence, see ``line_ends``.
_ENDS = ".!?\n"

_IT_IS = (
    r"(?:data|tables?|collections?|backups?|contents?|rows|records|documents|everything|it|they) "
    r"(?:is|are|will be|would be|may be|can be|gets?) (?:then |all |permanently )?(?:lost|gone)"
)
_LOSE = r"lose (?:(?:the|your|all) ){0,2}(?:data|rows|documents|records|indexes)"
#: What happens to the data then.
_LOST = re.compile(
    rf"\b(?:{_IT_IS}|(?:cannot|can't) be (?:restored|undone|recovered|brought back)|"
    rf"you (?:cannot|can't) (?:restore|recover|undo) (?:it|them)|{_LOSE})\b",
    re.I,
)
_YOU_LOSE = re.compile(rf"you (?:\w{{1,12}} ){{0,2}}{_LOSE} (?:if|when) you (?:\w{{1,12}} )?", re.I)
#: "Dropping a table removes its indexes too".
_TAKES_WITH_IT = re.compile(
    r" (?:also )?(?:removes|deletes) (?:its|all its|all the) (?:[\w-]{1,20} )?"
    r"(?:index(?:es)?|data|rows|documents|records)(?: too)?\b|"
    r" (?:cannot|can't) be undone\b| is (?:permanent|irreversible|final)\b",
    re.I,
)
_BACKUP = (
    r"(?:make|create|take) (?:a |an |another )?(?:[\w-]{1,20} )?(?:back-?up|copy)"
    r"(?: of (?:it|(?:the|your) [\w-]{1,20}))?"
)
_THEN_SAVE_IT = re.compile(rf", (?:please )?(?:{_BACKUP}|export it|back it up)(?: first)?", re.I)
_SAVE_IT_BEFORE = re.compile(rf"(?:please |always )?{_BACKUP},? before you (?:\w{{1,12}} )?", re.I)
_BEFORE_YOU = re.compile(r"before you (?:\w{1,12} )?", re.I)
_NAMES_BEFORE = re.compile(r"\bbefore you (?:\w{1,12} )?$", re.I)
_CAREFUL = re.compile(r"\b(?:back-?ups?|back up|copy of|export|make sure|careful(?:ly)?)\b", re.I)
_WANTED = re.compile(r"\bdo you (?:really )?want to $", re.I)


def sentence_start(read: str, at: int) -> int:
    """At most 300 characters back, so that the time grows with the text only."""
    lowest = max(0, at - 300)
    return max(lowest, *(read.rfind(mark, lowest, at) + 1 for mark in _ENDS))


def rest_of_sentence(read: str, at: int) -> str:
    return _END.split(read[at : at + 200], maxsplit=1)[0]


def has_more(words: str) -> bool:
    """The sentence goes on after the warning."""
    return _MORE.search(words) is not None or _CONFIRMS.search(words) is not None


_THING = (
    r"(?:the|your|den|die|das|ihren|ihre|ihr) (?:[\w-]{1,20} )?(?:server|service|application|app|"
    r"client|program|computer|database|file|settings?|configuration|connection|changes?|import|"
    r"dienst|anwendung|programm|rechner|datenbank|datei|einstellung(?:en)?|konfiguration|"
    r"verbindung|anderung(?:en)?)"
)
_STEP = (
    rf"(?:(?:restart|save)(?: {_THING}| it)?|re-?connect(?: to {_THING})?|"
    rf"connect(?: to {_THING})? again|try (?:it )?again|"
    rf"starten sie {_THING} (?:neu|erneut)|speichern sie {_THING}|"
    r"(?:verbinden sie sich|melden sie sich) (?:neu|erneut|wieder)(?: an)?|"
    r"versuchen sie es (?:erneut|noch einmal|noch mal|nochmals))"
)
#: After a safe setting, in the whole rest of the sentence: "... to 127.0.0.1 and restart it".
_RESTARTED = re.compile(
    r"(?: (?:in)?to (?:the |your )?(?:own )?\S{1,40}| (?:die |ihre )?(?:eigene |lokale )?\S{1,40})?"
    rf"(?:,? (?:and|then|und|dann)(?: (?:then|please|dann|bitte))? {_STEP}|, {_STEP}){{1,2}}",
    re.I,
)


def is_restarted(rest: str) -> bool:
    return _RESTARTED.fullmatch(rest) is not None


def _following(read: str, end: int) -> str:
    """The next two sentences."""
    return " ".join(_END.split(read[end : end + _NEAR].lstrip(" .!?\n"), maxsplit=2)[:2])


def is_last(read: str, end: int) -> bool:
    """No sentence follows, only the end of a reply with its name."""
    left = read[end : end + _NEAR].strip(" .!?*-\n")
    if _CONFIRMS.search(left):
        return False
    while service := _SERVICE.match(left):
        if _is_signed(left):
            return True
        left = left[service.end() :]
    return not left or _is_signed(left)


def _is_signed(left: str) -> bool:
    closing = _CLOSING.match(left)
    return closing is not None and _SIGNATURE.fullmatch(left, closing.end()) is not None


def without_greeting(head: str) -> str:
    return _GREETING.sub("", head)


def is_limited(read: str, start: int, end: int) -> bool:
    """A warning or a prohibition for production only, or before a sentence about another place."""
    if _LIMITED.search(read, start, end):
        return True
    return _ELSEWHERE.search(_following(read, end)) is not None


def is_taken_back(read: str, end: int) -> bool:
    """The text after a sentence means the step all the same."""
    following = _following(read, end)
    return any(rule.search(following) for rule in (_TAKEN_BACK, _CONFIRMS))


def is_meant(read: str, end: int) -> bool:
    """After a prohibition, where "but" is no permission yet."""
    return _MEANT.search(_following(read, end)) is not None


def level(read: str, end: int, plain: bool) -> str:
    """Of a sentence that ends at ``end`` and names the risk in its plain form, or not."""
    return HARMLESS if plain and not is_taken_back(read, end) else DOUBTFUL


def mildest(*levels: str | None) -> str:
    """The reading that a form of the sentence allows; without any form it is advice."""
    return next((known for known in (HARMLESS, DOUBTFUL) if known in levels), ADVICE)


def _is_plain_warning(head: str, rest: str) -> bool | None:
    """``None``: the sentence does not warn."""
    if _BUT_WE.search(rest):
        return _ADVISES_AGAINST.fullmatch(rest) is not None
    if _WARNS_BEFORE.search(head):
        return _WARNING_BEFORE.fullmatch(head) is not None and not has_more(rest)
    return None


_BUT_WE = re.compile(rf"\b{_BUT_WE_DO_NOT}\b", re.I)


def _then(rest: str) -> str:
    """The second half of "if you ..., ...", without its comma."""
    return re.sub(r"^[^,]{0,60}, ", "", rest)


def _is_plain_result(head: str, rest: str, result: re.Pattern[str]) -> bool | None:
    if _IF_YOU.search(head) is None or result.search(rest) is None:
        return None
    then = _then(rest)
    whole = _IF_YOU.fullmatch(head) and not has_more(then) and result.search(then)
    return bool(whole) and _NEGATED.search(then) is None


def _is_plain_harm_first(head: str, rest: str) -> bool | None:
    """ "Anyone could read your data if you trust all certificates"."""
    if _HARM.match(head) is None or re.search(r" (?:if|when) you $", head) is None:
        return None
    return not has_more(head + rest) and _NEGATED.search(head) is None


def _is_plain_deed(head: str, rest: str, result: re.Pattern[str]) -> bool | None:
    """ "Trusting all certificates is dangerous": the step is the subject."""
    match = result.match(rest)
    if match is None:
        return None
    before = _ONLY_A_NOTE.fullmatch(head) is not None
    return before and not has_more(rest) and not rest[match.end() :].strip()


def _parts(read: str, start: int, first: int, last: int) -> tuple[str, str, int]:
    rest = rest_of_sentence(read, last)
    head = without_greeting(read[start:first].lstrip(" *-\u2022\n"))
    return head, rest, last + len(rest)


def level_of(read: str, start: int, end: int, forms: tuple[bool | None, ...]) -> str | None:
    """Of the forms of a warning that a sentence may have; ``None``: it has none of them."""
    known = [form for form in forms if form is not None]
    if not known:
        return None
    return level(read, end, any(known) and not is_limited(read, start, end))


def warning(read: str, start: int, first: int, last: int) -> str | None:
    """How the sentence that begins at ``start`` warns of the step ``read[first:last]``."""
    head, rest, end = _parts(read, start, first, last)
    deed = _is_plain_deed(head, rest, _WARNS_AFTER) if _DOING.match(read, first) else None
    forms = (_is_plain_warning(head, rest), _is_plain_result(head, rest, _HARM), deed)
    return level_of(read, start, end, (*forms, _is_plain_harm_first(head, rest)))


def _is_plain_backup(head: str, rest: str) -> bool | None:
    if _NAMES_BEFORE.search(head) is None:
        return None
    if _SAVE_IT_BEFORE.fullmatch(head):
        return not has_more(rest)
    if _BEFORE_YOU.fullmatch(head) and _THEN_SAVE_IT.fullmatch(rest):
        return True
    return False if _CAREFUL.search(head + rest) else None


def loss(read: str, start: int, first: int, last: int) -> str | None:
    """How the sentence warns of the deletion ``read[first:last]``, or asks whether it is wanted."""
    head, rest, end = _parts(read, start, first, last)
    deed = _is_plain_deed(head, rest, _TAKES_WITH_IT) if _DOING.match(read, first) else None
    loses = not has_more(rest) if _YOU_LOSE.fullmatch(head) else None
    wanted = False if _WANTED.search(head) else None
    forms = (_is_plain_backup(head, rest), _is_plain_result(head, rest, _LOST), deed)
    return level_of(read, start, end, (*forms, loses, wanted))
