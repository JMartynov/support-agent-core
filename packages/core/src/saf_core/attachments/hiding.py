"""One line of a customer's file: hidden characters removed, then passwords and keys hidden (H-13).

By the owner's decision the contents of an attachment go to the model as they are. Hiding passwords
and keys is one simple step that can be switched on (``hide_passwords``). It is a best effort: it
knows usual words and shapes, not meaning. Hiding too much is cheap in a log, so the rest of the
line goes.

Every rule is linear on hostile text (issue #58).
"""

from __future__ import annotations

import re
import unicodedata

# ------------------------------------------------------------------ hidden characters

#: Colour codes and other instructions to a terminal.
_TERMINAL = re.compile(
    r"\x1b\[[0-?]*+[ -/]*+[@-~]?"
    r"|\x1b\][^\x07\x1b]{0,500}+(?:\x07|\x1b\\)?"
    r"|\x1b[^\[\]]?"
    r"|\x9b[0-?]*+[@-~]?"
)
#: Shown as nothing, but "printable" for Python.
_ALSO_HIDDEN = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]"
)


def _visible(char: str) -> str:
    if char == "\r" or unicodedata.category(char).startswith("Z"):
        return " "
    return "" if unicodedata.category(char) in ("Cc", "Cf", "Cs") else char


def visible(line: str) -> str:
    """What a reader sees: without colour codes, zero-width and other hidden characters. A search
    and the rules below would otherwise not recognise a word that has one inside."""
    line = line.rstrip("\r").replace("\t", " ")
    if not line.isprintable():
        line = "".join(map(_visible, _TERMINAL.sub("", line)))
    return line if line.isascii() else _ALSO_HIDDEN.sub("", line)


# ------------------------------------------------------------------ passwords

HIDDEN = "[REDACTED:SECRET]"
_LOGIN = "[REDACTED:LOGIN]"
_WORD = re.compile(r"\S++")
_LINK = re.compile(r"://|%3A%2F%2F", re.I)
_AT = re.compile(r"@|%40", re.I)
#: Cheap test, because the expression below is slow on every line of a big log.
_HINTS = tuple("pass pw kennw secret token cred key auth cookie bearer sig session -u -p".split())  # noqa: SIM905
_HARMLESS = (
    r"(?!s?\s{1,3}(?:authentication|authenticator|failed|failure|error|expired|missing|required|incorrect|prompt|dialog"
    r"|policy|manager|not\s(?:found|set|provided|given|accepted))\b)"
)
_CREDENTIAL = re.compile(
    # Long words, also inside a name such as ``dbPassword_1``.
    r"(?i:passwor[dt]|passwd|passphrase|passcode|kennwort)" + _HARMLESS + r"|(?i:secret|credential"
    r"|(?:api|access|private|account|shared|master|encryption)[ _-]?key|authorization|cookie"
    r"|bearer|session[ _-]?id)s?(?![a-z])" + _HARMLESS +
    # Short words only as a name with a value.
    r"|(?:(?<![A-Za-z])(?i:pass|pw|pwd|(?<!unexpected )token|sig|signature|auth|creds?)"
    r"|(?<=[a-z])(?:Pass|Pwd|Pw|Token|Signature))"
    r"(?=[\"'\\\s\]]{0,6}(?:[:=>]|%3[AD]|(?i:is|ist|lautet)\s))"
    r"|(?<!\S)(?:-[pu]|--user)(?=[\s='\"])"
)
_NO_VALUE = re.compile(r"[^A-Za-z0-9]*+")


# ------------------------------------------------------------------ private keys

HIDDEN_KEY = "[REDACTED:PRIVATE_KEY]"
#: Appended to a line whose cut part begins a key.
KEY_MARK = "-----BEGIN PRIVATE KEY"
KEY_EDGE = re.compile(r"(BEGIN|END) [A-Z0-9 ]{0,40}PRIVATE KEY", re.I)
_PUTTY = re.compile(r"\s{0,9}Private-Lines\s?:", re.I)
_KEY_LINE = re.compile(r"[\s>-]*+(?:[A-Za-z0-9+/=_]{4,}+[\s-]*+)*+")
_ANY_LINE = re.compile(r"(?s:.*)")
#: The longest usual key has about 200 lines. A log that only mentions the marker is not hidden to
#: its end.
_MAX_KEY_LINES = 250


class Hiding:
    """Goes through a file line by line, always from the first one."""

    def __init__(self) -> None:
        self._key: re.Pattern[str] | None = None  # what the next line of a key looks like
        self._key_lines = 0
        self._value_follows = False

    def __call__(self, line: str) -> str:
        if self._in_key(line):
            self._value_follows = False
            return HIDDEN_KEY
        if self._value_follows and line.strip():
            self._value_follows = False
            return HIDDEN
        return self._without_password(line)

    def _in_key(self, line: str) -> bool:
        edges = list(KEY_EDGE.finditer(line)) if "KEY" in line.upper() else []
        begins = [e for e in edges if e.group(1).upper() == "BEGIN"]
        if begins:
            closed = edges[-1].group(1).upper() == "END"
            self._begin_key(None if closed else _next_line(line, begins[-1]))
            return True
        if _PUTTY.match(line):
            self._begin_key(_KEY_LINE)
            return True
        hidden = self._key is not None and self._key.fullmatch(line) is not None
        self._key_lines += 1
        over = bool(edges) or self._key_lines >= _MAX_KEY_LINES
        if over or not hidden:
            self._key = None
        return hidden

    def _begin_key(self, next_line: re.Pattern[str] | None) -> None:
        self._key, self._key_lines = next_line, 0

    def _without_password(self, line: str) -> str:
        if _LINK.search(line):
            line = _WORD.sub(_without_login, line)
        folded = line.casefold()
        if not any(hint in folded for hint in _HINTS):
            return line
        found = _CREDENTIAL.search(line)
        if found is None:
            return line
        rest = line[found.end() :]
        if _NO_VALUE.fullmatch(rest):
            self._value_follows = any(sign in rest for sign in ":=>")
            return line
        return f"{line[: found.end()]} {HIDDEN}"


def _without_login(match: re.Match[str]) -> str:
    """Everything between "://" and the last "@" of the word, so that a password may contain
    any character."""
    word = match.group(0)
    link = _LINK.search(word)
    ends = list(_AT.finditer(word, link.end())) if link else []
    if link is None or not ends:
        return word
    return f"{word[: link.end()]}{_LOGIN}{word[ends[-1].start() :]}"


def _next_line(line: str, begin: re.Match[str]) -> re.Pattern[str]:
    """After a marker with dashes everything up to the end marker is the key."""
    return _ANY_LINE if line[: begin.start()].endswith("-") else _KEY_LINE
