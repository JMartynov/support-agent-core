"""Sets of tickets for the demo: the guided tour, the connector's own test tickets, or a file.

A set gives the same scenes for every ticket: Claude investigates it, prepares the reply or hands it
over, and the person decides. Around them are the questions about all tickets together.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from . import common
from .desk import Decide, DemoError, Desk, IfPrepared, Mail, Refused, Say, Scene, Step, Ticket

TOUR = "tour"
#: So many tickets are there before the first question about all of them.
FIRST = 3
#: Reasons of the core for a reply that is no longer right.
OUTDATED = "changed|new_message|conversation|closed|not_found|NotFound|gone|deleted|status"
_SUBJECT = ("subject", "title", "summary")
_BODY = ("body", "text", "message", "description")


@dataclass(frozen=True)
class Case:
    """One ticket to work on. ``tickets``: names of messages that the desk can send, in this order;
    the engineer asks about ``about``, or about the first one."""

    id: str
    title: str
    tickets: tuple[str, ...]
    #: What a good result is, for the judge.
    expect: str = ""
    #: The customer's next message, after a reply was sent.
    answer: str = ""
    about: str = ""
    #: What happens while the first reply waits: that reply must not be sent any more.
    meanwhile: tuple[Step, ...] = ()

    @property
    def main(self) -> str:
        return self.about or self.tickets[0]


@dataclass(frozen=True)
class TicketSet:
    id: str
    title: str
    cases: tuple[Case, ...] = ()
    #: Messages of a file: name -> subject and text.
    letters: dict[str, tuple[str, str]] = field(default_factory=dict)

    def line(self) -> str:
        return f"{self.title} ({len(self.cases)} tickets)" if self.cases else self.title


def tour(desk: Desk) -> TicketSet:
    scenes = desk.scenes()
    seen = sum(len(scene.features) for scene in scenes)
    line = f"Guided tour: {len(scenes)} short scenes, {seen} features, each one once"
    return TicketSet(TOUR, line)


def together(sets: Sequence[TicketSet]) -> TicketSet:
    return TicketSet("all", "All of these", tuple(case for one in sets for case in one.cases))


def choices(desk: Desk) -> list[TicketSet]:
    """The first one is the default."""
    own = list(desk.sets())
    return [tour(desk), *own, *([together(own)] if len(own) > 1 else [])]


def chosen(desk: Desk, wanted: str) -> TicketSet:
    """``wanted``: the name of a set, or a file."""
    known = {one.id: one for one in choices(desk)}
    if wanted in known:
        return known[wanted]
    path = Path(wanted).expanduser()
    if path.is_file():
        return from_file(path)
    raise DemoError(f"no set and no file '{wanted}'. There are: {', '.join(known)}")


# ------------------------------------------------------------------ the scenes
def _many(cases: Sequence[Case]) -> Scene:
    names = [case.main for case in cases[:FIRST]]
    sent = [name for case in cases[:FIRST] for name in case.tickets]
    return Scene(
        "many",
        "Several tickets at once",
        "The first customers have written. Claude gives you an overview and an order for the work.",
        (
            *(Mail(name, once=True) for name in sent),
            Say(
                "Which tickets are open? Name number, subject and problem of each, and tell me "
                "where I should start and why.",
                "One line for each ticket, and a reason for the first one.",
            ),
        ),
        tools=frozenset({"find_tickets"}),
        says=tuple(f"{{{name}.number}}" for name in names),
        judge=("The order for the work has a reason that fits the tickets.",),
    )


def _case(case: Case) -> Scene:
    name = case.main
    steps: list[Step] = [
        *(Mail(one, once=True) for one in case.tickets),
        Say(
            f"Investigate ticket #{{{name}.number}}. What is the problem, what is the cause, and "
            "what is still missing?",
            "Problem and cause with their sources, or the open questions.",
        ),
        Say(
            f"Prepare the reply to ticket #{{{name}.number}} for approval. If a person has to "
            "decide, hand the ticket over instead.",
            "A reply that waits for you, or a note for the person who decides.",
        ),
    ]
    if case.meanwhile:
        wrote = any(isinstance(step, Mail) for step in case.meanwhile)
        again = _next_reply(name) if wrote else ()
        steps.append(IfPrepared(name, (*case.meanwhile, Refused(name, OUTDATED), *again)))
    else:
        steps.append(Decide(name, _second_round(name, case.answer)))
    judge = [
        "The problem of the customer is described correctly.",
        "A reply fits the message, asks only for what is still missing, and names no solution that "
        "no article, file or ticket supports. Without a reply, the reason for that fits.",
    ]
    if case.expect:
        judge.append(
            "The result does not contradict this expectation (other words, a careful extra "
            "question or a hand-over instead of a reply are fine; the scene may stop before the "
            f"last round, so only what is in the record counts): {case.expect}"
        )
    return Scene(
        case.id,
        case.title,
        "One ticket from the first message to your decision.",
        tuple(steps),
        judge=tuple(judge),
    )


def _second_round(name: str, answer: str) -> tuple[Step, ...]:
    if not answer:
        return ()
    return (Mail(answer), *_next_reply(name))


def _next_reply(name: str) -> tuple[Step, ...]:
    return (
        Say(
            f"The customer has written again in ticket #{{{name}.number}}. Read it again and "
            "prepare the next reply for approval, or tell me why none is needed.",
            "Claude uses the new message and does not ask for the same again.",
        ),
        Decide(name),
    )


def _around(scene: Scene, cases: Sequence[Case]) -> Scene:
    """A question about all tickets needs some, also when it is played first."""
    some = tuple(Mail(name, once=True) for case in cases[:FIRST] for name in case.tickets)
    return replace(scene, steps=(*some, *scene.steps))


def scenes_of(desk: Desk, one: TicketSet) -> list[Scene]:
    if one.id == TOUR:
        return list(desk.scenes())
    cases = one.cases
    scenes = [_many(cases), *(_case(case) for case in cases)]
    scenes += [_around(common.waiting_times(), cases), _around(common.digest(), cases)]
    return list(common.numbered(scenes))


def deliver(desk: Desk, letters: dict[str, tuple[str, str]], name: str) -> Ticket:
    if name in letters:
        subject, body = letters[name]
        return desk.own_message(body, subject)
    return desk.send(name)


# ------------------------------------------------------------------ a file
def _rows(path: Path) -> Any:
    kind = path.suffix.lower()
    try:
        text = path.read_text(encoding="utf-8-sig")
        if kind == ".csv":
            return list(csv.DictReader(text.splitlines(keepends=True)))
        if kind == ".json":
            return json.loads(text)
        if kind == ".jsonl":
            return [json.loads(line) for line in text.splitlines() if line.strip()]
        if kind in (".yaml", ".yml"):
            return yaml.safe_load(text)
    except (OSError, ValueError, csv.Error, yaml.YAMLError) as error:
        raise DemoError(f"{path.name} cannot be read ({type(error).__name__})") from error
    raise DemoError(f"{path.name}: only .json, .jsonl, .yaml and .csv files can be read")


def _first(row: dict[Any, Any], names: Sequence[str]) -> str:
    low = {str(key).strip().lower(): value for key, value in row.items()}
    return next((str(low[n]).strip() for n in names if low.get(n)), "")


def _letter(row: dict[Any, Any]) -> tuple[str, str] | None:
    body = _first(row, _BODY)
    return (_first(row, _SUBJECT) or body.splitlines()[0][:60], body) if body else None


def from_file(path: Path) -> TicketSet:
    """A list of tickets, each with ``subject`` and ``body``."""
    data = _rows(path)
    rows = data.get("tickets") if isinstance(data, dict) else data
    if not isinstance(rows, list) or not rows:
        raise DemoError(f"{path.name} holds no list of tickets")
    letters: dict[str, tuple[str, str]] = {}
    for number, row in enumerate(rows, start=1):
        letter = _letter(row) if isinstance(row, dict) else None
        if letter is None:
            raise DemoError(f"{path.name}: ticket {number} has no text ('body')")
        letters[f"file_{number}"] = letter
    cases = tuple(Case(name, subject, (name,)) for name, (subject, _) in letters.items())
    return TicketSet("file", f"Your file {path.name}", cases, letters)
