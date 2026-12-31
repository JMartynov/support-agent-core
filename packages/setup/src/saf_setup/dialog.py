"""Questions in the terminal. Input that does not come from a terminal is read line by line."""

from __future__ import annotations

import getpass
import sys
from collections.abc import Sequence

from saf_adapter_sdk.setup import Choice, Finding

SIGNS = {"ok": "  ok  ", "warning": "  !   ", "problem": "  X   "}


class NoAnswer(RuntimeError):
    """The input ended before all questions were answered."""


class Terminal:
    def say(self, text: str) -> None:
        # A console with an old code page must not stop the setup.
        encoding = sys.stdout.encoding or "utf-8"
        print(text.encode(encoding, "replace").decode(encoding), flush=True)

    def show(self, finding: Finding) -> None:
        self.say(SIGNS[finding.level] + finding.text)
        if finding.advice:
            self.say("      -> " + finding.advice.replace("\n", "\n         "))

    def ask(self, question: str, default: str = "") -> str:
        hint = f" [{default}]" if default else ""
        return self._line(f"{question}{hint}: ") or default

    def secret(self, question: str) -> str:
        if sys.stdin.isatty():
            return getpass.getpass(f"{question} (it stays hidden): ").strip()
        return self._line(f"{question}: ")

    def confirm(self, question: str, *, default: bool = False) -> bool:
        while True:
            answer = self._line(f"{question} [{'Y/n' if default else 'y/N'}]: ").lower()
            if not answer:
                return default
            if answer in ("y", "yes", "n", "no"):
                return answer.startswith("y")
            self.say("Please type y or n.")

    def choose(self, question: str, choices: Sequence[Choice]) -> list[str]:
        """Numbers, separated by commas. Empty: nothing is chosen."""
        for number, choice in enumerate(choices, start=1):
            self.say(f"  {number:>2}  {choice.label}")
        while True:
            answer = self._line(f"{question} (numbers with commas): ")
            words = answer.replace(",", " ").split()
            if all(word.isdecimal() and 1 <= int(word) <= len(choices) for word in words):
                return list(dict.fromkeys(choices[int(word) - 1].value for word in words))
            self.say(f"Please type numbers from 1 to {len(choices)}.")

    @staticmethod
    def _line(prompt: str) -> str:
        print(prompt, end="", flush=True)
        line = sys.stdin.readline()
        if not line:
            raise NoAnswer("the input ended")
        return line.strip()
