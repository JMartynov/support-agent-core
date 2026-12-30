"""One person labels the cases in the terminal, without any label of others or of a judge."""

from __future__ import annotations

import textwrap
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from saf_core.replies.screen import printable

from .cases import JudgedCase
from .judge_adapter import RUBRICS
from .labels import (
    QUESTIONS,
    Key,
    Label,
    LabelError,
    LabelFile,
    Verdict,
    answer_of,
    articles_of,
    as_json,
    case_hash,
    keys_of,
    read_labels,
    write_atomic,
)

WIDTH = 76
CHOICES = "g = good, b = bad, s = skip, z = back, q = quit"
_WORDS = {"g": "good", "b": "bad", "s": "skip", "z": "back", "q": "quit"}
_VERDICTS: dict[str, Verdict] = {"good": "good", "bad": "bad"}


def framed(name: str, text: str) -> Iterator[str]:
    """Every line starts with ``|``, so no text of a case can look like a line of this program."""
    yield f"{name}:"
    for line in printable(text).split("\n"):
        yield from (f"  | {part}" for part in textwrap.wrap(line, WIDTH) or [""])


def case_lines(case: JudgedCase) -> list[str]:
    return [
        *framed("Ticket", case.text),
        *framed("Articles the answer may rely on", articles_of(case) or "(none)"),
        *framed("Answer to label", answer_of(case)),
    ]


def _ask(choices: str, allowed: Sequence[str]) -> str:
    """The end of the input or Ctrl+C is the same as quit: every label is saved already."""
    while True:
        try:
            typed = input(f"{choices}: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "quit"
        word = _WORDS.get(typed, typed)
        if word in allowed:
            return word
        print("Please type one of the letters.")


@dataclass
class Session:
    cases: Sequence[JudgedCase]
    path: Path
    by: str
    labels: dict[Key, Label] = field(default_factory=dict)
    _shown: str = ""  # the case that is on the screen

    def __post_init__(self) -> None:
        self._questions = keys_of(self.cases)
        self._cases = {case.case_id: case for case in self.cases}

    @classmethod
    def open(cls, cases: Sequence[JudgedCase], path: Path, by: str) -> Session:
        if not path.exists():
            return cls(cases, path, by)
        file = read_labels(path, cases)
        if file.by != by:
            raise LabelError(f"{path.name}: is the file of {file.by}")
        return cls(cases, path, by, file.by_key())

    def run(self) -> None:
        position: int | None = self._next_open(0)
        while position is not None:
            position = self._step(position)
        print(f"Saved: {len(self.labels)} of {len(self._questions)} labels.")

    def _next_open(self, start: int) -> int:
        """The next question without a label, or the end."""
        end = len(self._questions)
        return next((i for i in range(start, end) if self._questions[i] not in self.labels), end)

    def _step(self, position: int) -> int | None:
        """Ask one question; where to go on, or ``None`` to stop."""
        at_end = position == len(self._questions)
        word = self._ask_at_end() if at_end else self._ask_question(position)
        if word == "quit":
            return None
        if word == "back":
            return max(position - 1, 0)
        if word in _VERDICTS:
            self._save(self._questions[position], _VERDICTS[word])
        return self._next_open(position + 1)

    def _ask_at_end(self) -> str:
        left = len(self._questions) - len(self.labels)
        print(f"\n{left} questions are left. Start again to see them." if left else "\nAll done.")
        return _ask("z = back, q = quit", ("back", "quit"))

    def _ask_question(self, position: int) -> str:
        case_id, rubric = key = self._questions[position]
        case_number, question_number = divmod(position, len(RUBRICS))
        if case_id != self._shown:
            print(f"\n{'=' * WIDTH}\nAnswer {case_number + 1} of {len(self.cases)} ({case_id})")
            print("\n".join(case_lines(self._cases[case_id])))
            self._shown = case_id
        print(f"\nQuestion {question_number + 1} of {len(RUBRICS)} about this answer:")
        print(textwrap.fill(QUESTIONS[rubric], WIDTH))
        if key in self.labels:
            print(f"Your label until now: {self.labels[key].label}")
        return _ask(CHOICES, tuple(_WORDS.values()))

    def _save(self, key: Key, verdict: Verdict) -> None:
        case_id, rubric = key
        digest = case_hash(self._cases[case_id])
        self.labels[key] = Label(case_id=case_id, rubric=rubric, case_hash=digest, label=verdict)
        labels = [self.labels[k] for k in self._questions if k in self.labels]
        write_atomic(self.path, as_json(LabelFile(by=self.by, labels=labels)))
