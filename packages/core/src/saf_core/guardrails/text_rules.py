"""Search untrusted text with the tenant's regular expressions, under a time limit (issue #58).

A pattern from the tenant's configuration can be very slow on a crafted text, and Python cannot
stop a running ``re`` search: it holds the interpreter lock, so neither a thread nor a signal
handler gets control. The searches therefore run in one small helper process that is killed when a
scan exceeds ``TIME_LIMIT_SEC``. This works the same way on Windows and Linux and needs no new
dependency.

Fail closed: a pattern without an answer makes the scan incomplete. ``detect_stop_topics`` reports
that as ``TEXT_RULE_LIMIT``, which the policy engine always sends to a person. Logs name the reason
only, never the text.

The helper gets the text through a pipe (never on its command line), runs isolated (``-I -S``) and
inherits no secrets from the environment. It ends with its parent.
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal

log = logging.getLogger(__name__)
#: The policy reason (a label) when a text could not be checked against every rule.
TEXT_RULE_LIMIT = "text_rule_limit"
#: The policy reason when the connector could not read the whole ticket.
TICKET_INCOMPLETE = "ticket_incomplete"
#: Reasons that are no topic: whether the ticket has a stop topic is unknown.
NOT_ALL_READ = (TEXT_RULE_LIMIT, TICKET_INCOMPLETE)
TIME_LIMIT_SEC = 2.0  # all patterns of one scan together
START_LIMIT_SEC = 30.0  # starting the helper is not the text's fault: a slow machine gets time
START_RETRY_SEC = 60.0  # after a failed start: a scan holds the lock, so it must not wait each time
MAX_CHARS = 200_000  # a ticket bundle is trimmed to about 8,000 characters
_CACHED_TEXTS = 64
_TIMEOUT = "time limit"
_READY = '"ready"\n'
#: Environment the helper may need to start; everything else (tokens!) is withheld.
_ENV = ("SYSTEMROOT", "PATH", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH")

#: One JSON line in (text, patterns, limit), one JSON line out per pattern (span or null).
#: ``dump_traceback_later(exit=True)`` ends the helper from a C thread even during a search, so it
#: cannot outlive a parent that was killed; its dump goes to the closed stderr.
_WORKER = """
import faulthandler, json, re, sys
compiled = {}
def say(value):
    sys.stdout.write(json.dumps(value) + "\\n")
    sys.stdout.flush()
say("ready")
for line in sys.stdin:
    job = json.loads(line)
    faulthandler.dump_traceback_later(job["limit"], exit=True)
    for pattern in job["patterns"]:
        rule = compiled.get(pattern)
        if rule is None:
            rule = compiled[pattern] = re.compile(pattern, re.I)
        match = rule.search(job["text"])
        say(match.span() if match else None)
    faulthandler.cancel_dump_traceback_later()
"""

Span = tuple[int, int] | None


@dataclass(frozen=True)
class Scan:
    """The matched text per pattern (``None``: no match, or no answer)."""

    matches: tuple[str | None, ...]
    complete: bool


class _HelperError(Exception):
    """The helper did not start, died, or did not answer in time."""


@dataclass
class _Helper:
    """The helper process; started on first use and again after it was killed."""

    process: subprocess.Popen[str] | None = None
    answers: queue.Queue[str | None] = field(default_factory=queue.Queue)
    reader: threading.Thread | None = None
    no_start_before: float = 0.0  # set by a failed start

    def search(self, text: str, patterns: Sequence[str]) -> Iterable[Span]:
        """Yields one answer per pattern; raises ``_HelperError`` at the first missing one."""
        process = self.process if self.process and self.process.poll() is None else self._start()
        job = {"text": text, "patterns": patterns, "limit": TIME_LIMIT_SEC * 2}
        deadline = time.monotonic() + TIME_LIMIT_SEC
        # In a thread: a helper that does not read would block a long write without any limit.
        threading.Thread(target=_send, args=(process, json.dumps(job) + "\n"), daemon=True).start()
        for _ in patterns:
            yield _span_of(self._answer(deadline))

    def _answer(self, deadline: float) -> str:
        try:
            line = self.answers.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            raise _HelperError(_TIMEOUT) from None
        if line is None:
            raise _HelperError("helper ended")
        return line

    def _start(self) -> subprocess.Popen[str]:
        self.stop()
        if time.monotonic() < self.no_start_before:
            raise _HelperError("start failed before")
        self.no_start_before = time.monotonic() + START_RETRY_SEC
        self.process, self.answers = _open(), queue.Queue()
        self.reader = threading.Thread(target=_pump, args=(self.process, self.answers), daemon=True)
        self.reader.start()
        if not self._ready():
            self.no_start_before = time.monotonic() + START_RETRY_SEC
            raise _HelperError("start")
        self.no_start_before = 0.0
        return self.process

    def _ready(self) -> bool:
        """The helper's first line. A silent process or another first line is not our helper."""
        try:
            return self._answer(time.monotonic() + START_LIMIT_SEC) == _READY
        except _HelperError:
            return False

    def stop(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        process.kill()
        process.wait()
        if self.reader is not None:
            self.reader.join()  # it ends with the process; then the pipe can be closed
        for pipe in (process.stdin, process.stdout):
            with contextlib.suppress(OSError):  # unsent data for a process that is gone
                if pipe is not None:
                    pipe.close()


def _open() -> subprocess.Popen[str]:
    # The base interpreter, not a virtual environment's launcher: killing a launcher might
    # leave the real process running. The helper needs only the standard library.
    python = getattr(sys, "_base_executable", None) or sys.executable
    try:
        return subprocess.Popen(  # noqa: S603 - fixed command, no shell, no user input
            [python, "-I", "-S", "-c", _WORKER],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="ascii",
            env={k: v for k in _ENV if (v := os.environ.get(k)) is not None},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, TypeError, ValueError):
        raise _HelperError("start") from None


def _send(process: subprocess.Popen[str], line: str) -> None:
    """A failure needs no report: the answers then end or do not come in time."""
    assert process.stdin is not None
    with contextlib.suppress(OSError, ValueError):
        process.stdin.write(line)
        process.stdin.flush()


def _span_of(line: str) -> Span:
    """One answer of the helper; anything but ``null`` or two numbers is a broken helper."""
    try:
        answer = json.loads(line)
        if answer is None:
            return None
        start, end = answer
        return int(start), int(end)
    except (TypeError, ValueError):
        raise _HelperError("answer") from None


def _pump(process: subprocess.Popen[str], answers: queue.Queue[str | None]) -> None:
    assert process.stdout is not None
    with contextlib.suppress(OSError, ValueError):  # not our helper's output
        for line in process.stdout:
            answers.put(line)
    answers.put(None)


class _Scanner:
    """The helper and the answers for the latest texts.

    A run asks several times about the same text (topics, facts, checklist). Remembering the
    answers keeps them consistent and means that a slow text costs its time limit once, not at
    every question or retry. Keys are digests; no text is kept.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._helper = _Helper()
        #: digest -> pattern -> span, ``None`` (no match) or ``False`` (gave no answer in time)
        self._known: OrderedDict[bytes, dict[str, Span | Literal[False]]] = OrderedDict()

    def scan(self, text: str, patterns: Sequence[str]) -> dict[str, Span | Literal[False]]:
        with self._lock:
            known = self._remembered(text)
            missing = [p for p in dict.fromkeys(patterns) if p not in known]
            failed = self._search(text, missing, known) if missing else {}
            return {p: known[p] if p in known else failed[p] for p in patterns}

    def _remembered(self, text: str) -> dict[str, Span | Literal[False]]:
        key = hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()
        known = self._known.setdefault(key, {})
        self._known.move_to_end(key)
        while len(self._known) > _CACHED_TEXTS:
            self._known.popitem(last=False)
        return known

    def _search(
        self, text: str, missing: list[str], known: dict[str, Span | Literal[False]]
    ) -> dict[str, Span | Literal[False]]:
        """Adds the answers to ``known``; returns the patterns that got none."""
        try:
            for pattern, span in zip(missing, self._helper.search(text, missing), strict=True):
                known[pattern] = span
            return {}
        except _HelperError as exc:
            self._helper.stop()
            open_: dict[str, Span | Literal[False]] = {p: False for p in missing if p not in known}
            log.warning("text rules incomplete: %s, %d open", exc, len(open_))
            if exc.args == (_TIMEOUT,):
                known.update(open_)
            return open_
        except BaseException:  # interrupted: unread answers must not reach the next scan
            self._helper.stop()
            raise

    def close(self) -> None:
        with self._lock:
            self._helper.stop()


_SCANNER = _Scanner()
atexit.register(_SCANNER.close)


def scan(text: str, patterns: Sequence[str], *, trusted: Collection[str] = frozenset()) -> Scan:
    """Search ``text`` for every pattern (case-insensitive).

    ``trusted`` patterns are the core's own: their run time is proven by the growth tests, so they
    are searched here. All others run in the helper under the time limit.
    """
    spans = {p: _span(re.search(p, text, re.I)) for p in patterns if p in trusted}
    spans.update(_limited(text, [p for p in patterns if p not in trusted]))
    found = [spans[p] for p in patterns]
    return Scan(
        matches=tuple(text[s[0] : s[1]] if s else None for s in found),
        complete=False not in found,
    )


def _span(match: re.Match[str] | None) -> Span | Literal[False]:
    return match.span() if match else None


def _limited(text: str, patterns: list[str]) -> dict[str, Span | Literal[False]]:
    if not patterns:
        return {}
    if len(text) > MAX_CHARS:
        log.warning("text rules incomplete: text too long, %d open", len(patterns))
        return dict.fromkeys(patterns, False)
    return _SCANNER.scan(text, patterns)
