"""One step of the setup: look at the precondition, work, look at the result."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .home import command
from .log import LOGGER


class SetupError(RuntimeError):
    """What stopped the setup, and the next step for the person. It holds no key."""

    def __init__(self, what: str, next_step: str) -> None:
        super().__init__(what)
        self.next_step = next_step


@dataclass(frozen=True)
class Step:
    name: str
    #: Said after the result was checked.
    done: str
    ready: Callable[[], bool]
    work: Callable[[], None]
    verify: Callable[[], bool]

    def run(self, say: Callable[[str], None]) -> None:
        again = f"Run it again: {command('setup')}. Details: {command('log')}"
        if not self.ready():
            LOGGER.info("step not started: %s", self.name)
            text = f"the step '{self.name}' was not started, because something it needs is missing"
            raise SetupError(text, again)
        self.work()
        if not self.verify():
            LOGGER.info("step without result: %s", self.name)
            raise SetupError(f"the step '{self.name}' did not have the expected result", again)
        LOGGER.info("step done: %s", self.name)
        say(f"  ok  {self.done}")
