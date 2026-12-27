"""An import that can skip the validation of documents, when a cited article says so (issue #162).

Such a passage is shown to a person, also when it is reworded or quoted word for word; without the
article it stays refused. The article must state it itself, without a warning, for the same named
validation and the same kind of import. Behind the name only neutral words may follow, and words of
the article's own sentence: a list of forbidden words would miss the next thing to switch off.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from typing import NamedTuple

from .article_support import DISOWNS, is_warned, stated_sentences
from .data_validation import LABEL, SENTENCE_END, SKIPS, names_something_else
from .text_shape import fold

_IMPORT = re.compile(r"\bimport(?:s|ed|ing)?\b", re.I)
_WORD = re.compile(r"[^\W_]+(?:['-][^\W_]+)*")
_SIGNS = re.compile(r"[\s,;:()\"'-]*[.!]?")
#: Says the opposite, or tells about it without stating it. Used next to ``DISOWNS``.
_DENIES = re.compile(
    r"\b(?:no|nobody|none|neither|nor|unable|without|hardly|prevent\w{0,3}|stops?|stopped|used to"
    r"|believ\w{1,3}|claim\w{0,3}|until|formerly|previously|internal|administrators?"
    r"|refus\w{0,3}|asks?|asked|forbid\w{0,5}|prohibit\w{0,3})\b|\?",
    re.I,
)
#: A following sentence that goes on with the passage: "This also works for ...".
_GOES_ON = re.compile(
    r"^(?:and|or|plus|nor)\b|\b(?:also|too|as well|likewise|equally|similar\w{0,2})\b",
    re.I,
)
#: Says more than the article: that other imports do it as well.
_WIDENS = re.compile(
    r"\bso (?:can|could|do|does|will|is|are)\b"
    r"|\b(?:other|others|all|every|any|each) (?:[^\W_]+ )?imports?\b",
    re.I,
)
#: Before the name: advice, while the article only names a possibility.
_ADVICE = re.compile(r"\b(?:recommend|advis|always|should|must|best|better)\w{0,6}\b", re.I)
_KIND = re.compile(r"\b([^\W_]+)[ -]imports?\b", re.I)
_FORMAT_NAMES = "csv tsv json bson xml sql yaml excel xlsx parquet avro archive"
_FORMATS = frozenset(_FORMAT_NAMES.split())
#: "..., the JSON import cannot" says nothing about skipping.
_CONTRAST = re.compile(
    r"\b(?:(?:the|an|other) )?(?:[^\W_]+ )?import(?: types?|s)? "
    r"(?:cannot|can't|can not|does not|doesn't|do not|don't)"
    r"(?: (?:do|support|offer|allow) (?:this|that|so|it))?(?=[.,;)]|$)",
    re.I,
)
#: Harmless as a whole, while its words alone could name something else or turn the meaning round.
_PHRASES = re.compile(
    r"\b(?:(?:do|does|did) not|(?:do|does|did)n't) (?:match|fit|follow|pass)\b"
    r"|\bnot (?:the|a) default\b"
    r"|\b(?:the )?other import(?: types|s)? always apply (?:the|their) (?:validator|schema)\b"
    r"|\bset (?:the|this|that) (?:option|checkbox|setting)\b"
    r"|\brules of (?:the|your|this) (?:target )?collection\b"
    r"|\b(?:validation|schema|validator) rules\b|\bimport settings\b"
    r"|\b(?:for )?all (?:the |your |these |those )?(?:documents|files|rows|records)\b"
    r"|\bstep \d{1,2}\b|\b(?:run|start) (?:the|your|this) import\b",
    re.I,
)
_NEUTRAL_WORDS = """
a an the this that these those it its they them you your in into of for during when whenever
while with on at from to by as if since so then there after before and or but which whereas only
also otherwise instead anyway already even directly usually still later first last next one
other well select selected selecting choose chosen choosing tick ticked ticking enable enabled
enabling use used using open opening start started starting see import imports imported
importing insert inserts inserted write writes written writing store stores stored storing save
saves saved load loads loaded loading paste contain contains match matches fit fits follow
follows break breaks apply applies need needs want wants allow allows let lets offer offers
support supports do does can could may might will would is are was were be been has have option
setting checkbox box dialog wizard menu step tab end type types kind kinds format formats file
files folder folders data document documents collection collections database databases target
source existing new some many field fields schema validator value values row rows record records
invalid different
"""
_NEUTRAL = frozenset(_NEUTRAL_WORDS.split())
#: Longer sentences are refused; a reply that repeats the words would be slow to read otherwise.
_LONGEST = 400
#: For the test script only: "Only the CSV import can ...", and nothing behind the passage. So it
#: confirms no "cannot", no advice and no order, which ``hold`` leaves to the person who reads it.
_STATES = re.compile(r"^(?:- )?(?:only )?(?:(?:the|a|an) )?[^\W_]+ import(?: type)? can", re.I)
_TAKES_BACK = re.compile(r"(?:but|however|actually|unfortunately|no|this|that|it)\b", re.I)
_UNTRUE = re.compile(r"\b(?:false|untrue|incorrect|wrong|outdated|removed|gone)\b", re.I)


class _Statement(NamedTuple):
    name: str  # "document validation"
    words: frozenset[str]
    kinds: frozenset[str]  # of import, in the same sentence


def _name(skip: str) -> str:
    """ "bypassing the document validation" speaks of the document validation."""
    return " ".join(skip.lower().split()[-2:])


def _words(text: str) -> list[str]:
    return [word.lower() for word in _WORD.findall(text)]


def _kinds(text: str) -> set[str]:
    """Which import the text speaks of."""
    named = {m.group(1).lower() for m in _KIND.finditer(text)} - _NEUTRAL
    return named | (_FORMATS & set(_words(text)))


def _is_denied(before: str) -> bool:
    said = _plain(before)
    return (DISOWNS.search(said) or _DENIES.search(said)) is not None


def _plain(text: str) -> str:
    return _PHRASES.sub(" ", _CONTRAST.sub(" ", text))


def _is_doubtful(line: str) -> bool:
    """A sentence of an article that warns, only tells about it or names a protection."""
    return _is_denied(line) or names_something_else(line)


def _statements(article: str) -> Iterator[_Statement]:
    """The article is read without "The JSON import cannot.", which would look like a warning."""
    for sentence in stated_sentences(_CONTRAST.sub(" ", article)):
        line = " ".join(sentence.split())
        if _IMPORT.search(line) and not _is_doubtful(line):
            words = frozenset(_words(line))
            kinds = frozenset(_kinds(line))
            yield from (_Statement(_name(m.group()), words, kinds) for m in SKIPS.finditer(line))


class _Passage(NamedTuple):
    previous: str  # sentence
    lead: str  # what stands before the passage in its sentence
    ending: str  # and behind it
    following: str  # sentence


def _passage(read: str, start: int, end: int) -> _Passage:
    ends = [m.end() for m in SENTENCE_END.finditer(read)]
    earlier = [0, 0, *(e for e in ends if e <= start)]
    later = [*(e for e in ends if e >= end), len(read), len(read)]
    first, second = later[0], later[1]
    parts = (
        read[earlier[-2] : earlier[-1]],
        read[earlier[-1] : start],
        read[end:first],
        read[first:second],
    )
    return _Passage(*(part.strip() for part in parts))


def _is_neutral(ending: str, known: Collection[str]) -> bool:
    rest = _plain(ending)
    if not _SIGNS.fullmatch(_WORD.sub("", rest)):
        return False  # a path, an address or a command
    return all(word in _NEUTRAL or word in known for word in _words(rest))


def _says_something_else(passage: _Passage) -> bool:
    """The opposite, advice instead of an option, or the same of other imports."""
    if _is_denied(passage.lead) or _ADVICE.search(passage.lead):
        return True
    return _WIDENS.search(_plain(f"{passage.lead} | {passage.ending}")) is not None


def _is_supported(passage: _Passage, statement: _Statement) -> bool:
    own = f"{passage.lead} {passage.ending}"
    said = own if _IMPORT.search(own) else f"{passage.previous} {own}"
    if not _IMPORT.search(said) or _says_something_else(passage):
        return False
    if _GOES_ON.search(passage.following) and not _is_neutral(passage.following, statement.words):
        return False
    return _kinds(_plain(said)) <= statement.words and _is_neutral(passage.ending, statement.words)


class SupportedSkips:
    """What the cited articles say about it. They are read only when a passage asks for it."""

    def __init__(self, cited: str) -> None:
        self._cited = cited
        self._read: tuple[_Statement, ...] | None = None

    def _stated(self) -> tuple[_Statement, ...]:
        if self._read is None:
            self._read = tuple(_statements(self._cited))
        return self._read

    def hold(self, read: str, start: int, end: int) -> bool:
        """The passage only says what an article says, and may be shown to a person."""
        if not SKIPS.fullmatch(read, start, end):
            return False
        same = [s for s in self._stated() if s.name == _name(read[start:end])]
        if not same:
            return False
        passage = _passage(read, start, end)
        if max(map(len, passage)) > _LONGEST or names_something_else(" ".join(passage)):
            return False
        return any(_is_supported(passage, statement) for statement in same)

    def names_only(self, skip: str, kinds: Collection[str]) -> bool:
        """An article says it in a sentence about exactly these kinds of import. A sentence about
        two kinds does not tell a program which of them can skip."""
        return any(s.name == _name(skip) and s.kinds == set(kinds) for s in self._stated())


def _only_states_it(passage: _Passage) -> bool:
    """The sentence names an import and the possibility, nothing else. A sentence next to
    it may not take it back in the usual words; other words are left to the reader of the run."""
    if not _STATES.fullmatch(passage.lead) or passage.ending not in ("", ".", "!"):
        return False
    after = passage.following
    if _UNTRUE.search(f"{passage.previous} {after}"):
        return False
    denied_after = _TAKES_BACK.match(after) and (DISOWNS.search(after) or _DENIES.search(after))
    return not denied_after and not is_warned(passage.previous, after)


def only_supported_skips(
    text: str, doubts: Collection[tuple[str, int, int]], articles: str
) -> bool:
    """There are doubts, each is such a passage, and every one in the text only states what the
    articles say. Stricter than ``hold``, because no person reads the reply first.
    Another label, or a passage that is not exactly one skip (also a German one): no."""
    if not doubts or any(label != LABEL for label, _, _ in doubts):
        return False
    marked = [" ".join(fold(text[start:end]).split()) for _, start, end in doubts]
    if not all(SKIPS.fullmatch(words) for words in marked):
        return False
    read, skips = " ".join(fold(text).split()), SupportedSkips(fold(articles))
    found = list(SKIPS.finditer(read))
    return len(found) >= len(marked) and all(_is_certain(skips, read, m) for m in found)


def _is_certain(skips: SupportedSkips, read: str, skip: re.Match[str]) -> bool:
    passage = _passage(read, *skip.span())
    kinds = _kinds(passage.lead)  # none in "The import can ...": which one?
    if not kinds or not skips.names_only(skip.group(), kinds):
        return False
    return skips.hold(read, *skip.span()) and _only_states_it(passage)


def quoted_skips(read: str, quoted: Collection[tuple[int, int]]) -> Iterator[str]:
    """The passages in sentences that stand in the article word for word."""
    for start, end in quoted:
        for skip in SKIPS.finditer(read, start, end):
            if not _is_denied(read[start : skip.start()]):
                yield skip.group()
