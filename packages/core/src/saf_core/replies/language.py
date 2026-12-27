"""Which language a message is written in, as far as the stop-topic keywords need it (H-07).

Keywords cannot find a refund request in a language they were not written for. A message that is
not recognisably in a configured language therefore goes to a person. Function words only; this
is no general language detector.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection

_WORDS = {
    "en": "the and is are was not with this that have has please you we my it for from when what "
    "how does do can cannot but on to of in i your after our all should would will",
    "de": "der das und ist sind nicht mit wir ich ein eine mein meine bitte sie ihnen auf wenn wie "
    "kann aber zu den dem von ihr zuruck fur bis",
    "fr": "le les et est sont pas avec nous vous je une mon ma votre pour quand comment peut mais "
    "sur du des au veux svp merci bonjour",
    "es": "el los las y es son con nosotros usted yo una mi por para cuando como puede pero del "
    "quiero gracias hola que",
    "it": "il gli e sono con noi voi io una mio mia per quando come puo ma della voglio grazie "
    "che non",
    "pt": "os uma meu minha voce eu nao com para quando como pode mas do da quero obrigado que",
    "nl": "het een en zijn niet met wij ik mijn uw voor wanneer hoe kan maar van graag bedankt",
    "pl": "jest nie z my ja moj moja prosze dla kiedy jak moze ale chce dziekuje sie",
}
LANGUAGES = tuple(_WORDS)
#: The languages that the wording rules read.
CHECKED = frozenset({"en", "de"})
_SETS = {name: frozenset(words.split()) for name, words in _WORDS.items()}
_FEW = 3
#: More of the other languages. What English or German also has ("do", "on", "je") is left out.
_ELSEWHERE_TEXT = (
    "de del la las los un une uno unos il lo le les du au aux est ses votre vos notre nos leur "
    "passe su sus tu contrasena clave sua seu suas seus senha nao dos della delle di per sono uw "
    "het een uit op wachtwoord wij niet jest twoje haslo przez nie czy lub ze"
)
_ELSEWHERE = frozenset(_ELSEWHERE_TEXT.split())
#: More words of English and German replies, for a single sentence without a function word.
_COMMON = (
    "a ab abfrage above access account achtung add added again aktuell alle allem allen aller "
    "alles allow als also always am an andere anderen anmelden another ansicht answer antwort "
    "any app application as ask at attach attached auch aufgabe aus available back based be "
    "been before begann bei beiden beim below benutzer bereits bericht best better between bild "
    "bildschirm bis both browser button by bzw call change changed check choose click close "
    "closes code column company computer connection copy correct could create current customer "
    "da dabei dafur damit danach danke dann darauf darum dass data database date datei daten "
    "datenbank datum day days dein deine deinen deiner delete dem denen denn deren des dessen "
    "details dich did die dies diese diesem diesen dieser dieses different dir disable doch "
    "document done dort down du durch during each early easy eben edit eigentlich einem einen "
    "einer eines einfach eintrag either else email empty enable enough enter er ergebnis erneut "
    "error erst es etwas euer eure every exact example expected export failed fails failure "
    "falls fast fehler feld fenster fertig fest few field file final fine firma first fix fixed "
    "folder folgende folgenden follow found frage fragen fragt frau free freundliche "
    "freundlichen fuhren full funktioniert ganz geben gehen geht gern gerne gestern get gibt "
    "ging give glad gleich go good got great grosse gruss grusse grussen gut gute guten haben "
    "had half hallo halten happen happy hard hat hatte he heisst hello help helps her here herr "
    "heute hi hier hilfe hilfreich hilft him his hope hours however if ihm ihn ihnen ihre ihrem "
    "ihren ihrer im immer import important in information install instead into invalid "
    "inzwischen issue ist item its ja jede jeden jeder jemand jetzt just keep kein keine keinen "
    "kennwort key kleine klicken know kommt konnen konnte konto kunde lang lange large lassen "
    "last later lauft least leer left leider less let letzte letzten level library licence "
    "license liegt like line link links list little lizenz local log long longer look looks "
    "machen machine macht mail make mal man manchmal many may mean means mehr meistens melden "
    "menge menu message might minute minuten minutes missing mochten mode moglich more morgen "
    "most move much muss mussen must nach nachricht nachsten name namen near need needed needs "
    "neu neue neuen never new next nichts nie no noch note nothing now number nun nur nutzen ob "
    "oben oder off offnen oft often ohne ok okay old on once only open opens option or order "
    "ordner other others our out over own page part password passwort path per pfad pick place "
    "plan please port possible press previous print private probieren problem process product "
    "program programm provide prufen public put query question quick quit rather reach read "
    "ready really recent rechts refused regards reload remove replace reply report request "
    "required reset restart result results richtig right row rows run runs sagen same save says "
    "schalten schicken schliessen schnell schon schritt screen search second seconds see seems "
    "seen sehen sehr seit seite select send senden sent server service session set setting "
    "settings setzen sheet short should show shows sich side sign simple since sind single size "
    "skip slow small so sobald sollte sollten some something sometimes sonst soon sorry sort "
    "source spalte spater speed speicher speichern start starten state statt stehen steht "
    "stellen step steps still stop string such suchen support sure switch system tab tabelle "
    "table tag take team teilen tell test text than thank thanks that their them then there "
    "these they thing things think those three through ticket time timeout times tls today "
    "together too tool top total tried trotzdem true try turn two type uber ubrigens unable "
    "under unless unlike uns unser unsere unten unter until up update upgrade us use used "
    "useful user using usual usually value values verbindung vergessen verify version verwenden "
    "very via viel viele vielen vielleicht view voll vom vor vorher wahlen wait wann want "
    "wanted war warten warum was way wegen weil weiter welche welcome wenn wer werden were wert "
    "werte whether which while who whole why wichtig wieder window wir wird wissen without wo "
    "woche wollen word words work worked works worth wrong wurde wurden year yes yet yours "
    "yourself zeigen zeigt zeile zeit ziel zuerst zugriff zum zunachst zur zusammen zwei "
)
_KNOWN = _SETS["en"] | _SETS["de"] | frozenset(_COMMON.split())
#: Endings and letter groups that the other languages do not have.
_GERMAN_FORM = re.compile(
    r"(?:ung|ungen|keit|heit|lich|liche[mnrs]?|ieren|iert|schaft|isch|ische[mnrs]?|ings?|ly|ness)$|sch|ck|tz"
)
_MIN_WORDS = 12  # shorter text without any function word may be an error line
_FOREIGN_SHARE = 0.2


def _is_technical(token: str) -> bool:
    return any(mark in token[:-1] for mark in "./\\:=_&#")


def _plain_words(text: str) -> list[str]:
    prose = " ".join(t for t in text.split() if not _is_technical(t))  # no hosts, paths, codes
    decomposed = unicodedata.normalize("NFKD", prose.lower())
    kept = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    return re.findall(r"[^\W\d_]+", kept)


def _other_script(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    foreign = sum(not unicodedata.name(c, "").startswith("LATIN") for c in letters)
    return foreign > _FOREIGN_SHARE * len(letters)


def unchecked_parts(text: str, configured: Collection[str]) -> list[tuple[int, int]]:
    """Where a reply is written in a language without wording rules (issue #199).

    The whole text, if such a language is switched on and the text is not recognisably English or
    German (otherwise that reply is refused as ``unsupported_language``). In every other text,
    whatever is switched on, the sentences and lines that look like another language."""
    if not set(configured) <= CHECKED and not _is_checked(text):
        return [(0, len(text))]
    found: list[tuple[int, int]] = []
    follows = False
    for match in _PIECE.finditer(text):
        is_foreign = _is_foreign(match.group())
        if is_foreign and follows:  # one question about neighbours, not one for each
            found[-1] = (found[-1][0], match.end())
        elif is_foreign:
            found.append(match.span())
        follows = is_foreign
    return found


#: A sentence, or a line without its end mark.
_PIECE = re.compile(r"[^\s.!?](?:[^\n.!?]|[.!?]+(?=[^\s.!?]))*+[.!?]*")
#: A menu path, code, a setting or a quoted name: no sentence.
_NO_PROSE = re.compile(r"[\u2192\u25b8|<>={}\[\]`$\\;]|->|::|\w\(|https?:")
_WORD = re.compile(r"[^\W\d_]+")


def _is_foreign(piece: str) -> bool:
    """More than two words, of which none is known as English or German, or more function words of
    another language than known ones. Product names, menu paths and code are not judged."""
    if _NO_PROSE.search(piece):
        return False
    words = _plain_words(piece)
    if len(words) < _FEW:
        return False
    if _other_script(piece):
        return True
    written = _WORD.findall(unicodedata.normalize("NFC", piece))
    known = max(sum(_is_known(word) for word in words), _with_umlaut(written))
    foreign = _with_foreign_accent(written) + _foreign_words(words)
    return foreign > known or not (known or _is_name(written))


_UMLAUT = frozenset("äöüß")


def _with_umlaut(written: list[str]) -> int:
    return sum(not _UMLAUT.isdisjoint(word.lower()) for word in written)


def _with_foreign_accent(written: list[str]) -> int:
    """Capitalised words may be names, so they do not count."""
    return sum(word[0].islower() and _has_accent(word) for word in written)


def _foreign_words(words: list[str]) -> int:
    """As many as the best matching other language has."""
    return max(
        sum(w in _SETS[n] or w in _ELSEWHERE for w in words) for n in LANGUAGES if n not in CHECKED
    )


def _is_name(written: list[str]) -> bool:
    return all(word[0].isupper() or word.isupper() for word in written)


def _has_accent(word: str) -> bool:
    return any(not c.isascii() and c not in _UMLAUT for c in word)


def _is_known(word: str) -> bool:
    return word in _KNOWN or _GERMAN_FORM.search(word) is not None


def _is_checked(text: str) -> bool:
    """Unlike ``is_supported``, a text without any known word is not let through."""
    known = any(w in _SETS[name] for w in _plain_words(text) for name in CHECKED)
    return known and is_supported(text, CHECKED)


def is_supported(text: str, configured: Collection[str]) -> bool:
    """Recognisably in one of the ``configured`` languages, or too short to tell."""
    if _other_script(text):
        return False
    words = _plain_words(text)
    hits = {name: sum(w in known for w in words) for name, known in _SETS.items()}
    ours = max((hits[name] for name in configured), default=0)
    if not ours:
        return not any(hits.values()) and len(words) < _MIN_WORDS
    return ours >= max(hits.values())
