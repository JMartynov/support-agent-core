"""What a connector's repository provides for the demo: its live helpdesk and the scenes."""

from __future__ import annotations

import asyncio
import threading
from abc import ABC, abstractmethod
from collections.abc import Coroutine, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

import yaml

if TYPE_CHECKING:
    from .tickets import TicketSet

T = TypeVar("T")


class DemoError(RuntimeError):
    """The demo cannot go on; the message says why, without a key or an address."""


@dataclass(frozen=True)
class Check:
    """One line of the smoke tests."""

    name: str
    ok: bool
    why: str = ""

    def line(self) -> str:
        return f"  OK    {self.name}" if self.ok else f"  FAIL  {self.name}: {self.why}"


@dataclass(frozen=True)
class Ticket:
    id: str
    number: str
    subject: str
    customer: str
    text: str


# ------------------------------------------------------------------ the steps of a scene
@dataclass(frozen=True)
class Mail:
    """The customer writes. ``name``: one of the desk's messages. ``once``: only if this message was
    not sent before."""

    name: str
    once: bool = False


@dataclass(frozen=True)
class Say:
    """What the engineer types; ``{name.number}`` stands for the ticket of a message."""

    text: str
    look_for: str = ""
    #: Steps (``steps.py``) that Claude must not take yet, for example before the engineer agrees.
    without: frozenset[str] = frozenset()
    #: Afterwards no draft article with this fact (a regular expression) may be stored yet.
    no_article: str = ""


@dataclass(frozen=True)
class Approve:
    """The reply to the ticket of this message is approved and sent."""

    name: str


@dataclass(frozen=True)
class Reject:
    """The person refuses the waiting reply; nothing is sent. ``reason``: a short label."""

    name: str
    reason: str


@dataclass(frozen=True)
class Refused:
    """The waiting reply is approved, but the program must not send it. ``because``: a regular
    expression for its reason."""

    name: str
    because: str


@dataclass(frozen=True)
class Release:
    """The person looks at the picture in the ticket of this message and releases it for Claude.
    ``shows``: what can be seen in it, for the judge, who does not get the picture."""

    name: str
    shows: str


@dataclass(frozen=True)
class Publish:
    """The person reads the draft article made from their correction, and approves it.
    ``holds``: a regular expression for the fact in it. ``then``: the next steps, only when it was
    approved. No script may approve an article, so the acceptance test ends the scene here."""

    holds: str
    then: tuple[Step, ...] = ()


@dataclass(frozen=True)
class Overview:
    """What waits for a person, who may approve what, and how approvals went. Without Claude."""


@dataclass(frozen=True)
class NeedsPerson:
    """An automatic run asks for a person about the ticket of this message (made up). The program
    stores the case and writes a note; the person takes and closes it. Without Claude."""

    name: str


@dataclass(frozen=True)
class AutomaticNote:
    """An automatic run without Claude writes its note on the ticket of this message. ``field``: the
    label of a filled form field. The note must not ask for it again. The run uses a made-up
    model that promises a refund; the note must leave that out."""

    name: str
    field: str


@dataclass(frozen=True)
class CopiedArticle:
    """The program checks a reply that copies an internal article. Without Claude; nothing is
    stored."""

    name: str


@dataclass(frozen=True)
class IfPrepared:
    """``then`` needs a waiting reply. Without one Claude has left the ticket to a person, which is
    allowed, and the scene ends there."""

    name: str
    then: tuple[Step, ...]


@dataclass(frozen=True)
class Decide:
    """The person decides about the reply to this ticket. There may be none: then Claude has
    left the ticket to a person. ``then``: the next steps, only when the reply was sent."""

    name: str
    then: tuple[Step, ...] = ()


@dataclass(frozen=True)
class Happens:
    """Something changes outside the chat, for example a colleague edits the ticket."""

    event: str
    text: str
    name: str = ""


#: Events that every desk has.
AI_OFF, AI_ON = "ai_off", "ai_on"
#: A colleague leaves an internal comment; the desk has its text.
COMMENT = "comment"
#: Before the name of the message whose ticket this one is merged into; not every desk can.
MERGE = "merge_into:"

Step = (
    Mail
    | Say
    | Approve
    | Reject
    | Refused
    | Release
    | Publish
    | Overview
    | NeedsPerson
    | AutomaticNote
    | CopiedArticle
    | Decide
    | IfPrepared
    | Happens
)


@dataclass(frozen=True)
class Scene:
    id: str
    title: str
    shows: str
    steps: tuple[Step, ...]
    #: What is new in this scene, in the words of the person who watches.
    features: tuple[str, ...] = ()
    #: Tools that must have been used, and the workflows (product skills) that the scene shows.
    #: The steps (``steps.py``) that Claude must use.
    tools: frozenset[str] = frozenset()
    skills: tuple[str, ...] = ()
    #: Tool and argument that a successful call must have used, for example a filter.
    inputs: tuple[tuple[str, str], ...] = ()
    #: Tool and field that a successful answer must have held, not empty.
    returns: tuple[tuple[str, str], ...] = ()
    #: Writing tool, error code and message: on the ticket of this message the tool must not succeed
    #: and no new note may appear. If Claude does not even try, that is a remark.
    refuses: tuple[tuple[str, str, str], ...] = ()
    #: Regular expressions that must match something Claude said in this scene.
    says: tuple[str, ...] = ()
    #: Messages whose tickets get a new internal note, or must get no reply at all.
    notes: tuple[str, ...] = ()
    no_reply: tuple[str, ...] = ()
    #: What the judge has to answer with yes.
    judge: tuple[str, ...] = ()


class Background:
    """One event loop in a thread of its own: connections stay open between the steps, and the main
    thread stays free for the approvals, which start a loop themselves."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()

    def run(self, work: Coroutine[Any, Any, T]) -> T:
        future = asyncio.run_coroutine_threadsafe(work, self._loop)
        try:
            return future.result()
        except KeyboardInterrupt:
            future.cancel()
            raise

    def close(self) -> None:
        self._loop.call_soon_threadsafe(self._loop.stop)


class Desk(ABC):
    """A live helpdesk that the demo may write to."""

    #: Its name, for titles and the workspace.
    system: str
    #: The demo's own folder: settings, the store of the replies, what has to be removed.
    state: Path
    #: What the engineer and Claude know anyway, for the judge.
    about: str = ""
    #: The tour's open tickets are made at the start; other sets of tickets begin empty.
    with_tour: bool = True
    #: Many tickets in a row: do not wait after each one until the helpdesk has finished with it.
    in_a_row: bool = False

    @abstractmethod
    def scenes(self) -> Sequence[Scene]:
        """The guided tour."""

    def sets(self) -> Sequence[TicketSet]:
        """Other tickets that this desk can load."""
        return ()

    def steering(self) -> Sequence[Path]:
        """Its own prompts, rules and settings that steer Claude: a change needs a new run."""
        return ()

    @abstractmethod
    def before(self) -> list[Check]:
        """Smoke tests that change nothing."""

    @abstractmethod
    def start(self, *, unattended: bool) -> Path:
        """The helpdesk is ready; the path of the MCP server's ``saf.yaml``."""

    def happens(self, event: str, ticket: Ticket | None) -> None:
        """Makes an event of a scene happen."""
        if event not in (AI_OFF, AI_ON):
            raise DemoError(f"{self.system}: unknown event {event}")
        self.switch_ai(on=event == AI_ON)

    def switch_ai(self, *, on: bool) -> None:
        """The emergency switch, exactly as the runbook describes it: a file."""
        settings = yaml.safe_load((self.state / "saf.yaml").read_text(encoding="utf-8"))
        path = self.state / settings["core"]["kill_switch_file"]
        switch = yaml.safe_load(path.read_text(encoding="utf-8"))
        for tenant in switch["tenants"].values():
            tenant["ai_enabled"] = on
        path.write_text(yaml.safe_dump(switch), encoding="utf-8")

    def known(self) -> Mapping[str, Ticket]:
        """Tickets that are there from the start, by the name that a scene uses."""
        return {}

    @abstractmethod
    def server(self) -> dict[str, Any]:
        """The entry of ``.mcp.json`` that starts the MCP server. It holds no key."""

    @abstractmethod
    def send(self, name: str) -> Ticket:
        """Writes this message as the customer and waits until its ticket is there."""

    def own_message(self, text: str, subject: str = "") -> Ticket:
        """The person writes a message of their own as the customer."""
        raise DemoError(f"{self.system}: a message of your own is not supported")

    @abstractmethod
    def replies(self, ticket_id: str) -> list[str]:
        """The texts that support sent to the customer, read from the helpdesk."""

    @abstractmethod
    def notes(self, ticket_id: str) -> list[str]:
        """The internal notes, read from the helpdesk."""

    @abstractmethod
    def pages(self) -> Mapping[str, str]:
        """Label and address of the pages to look at."""

    def links(self, ticket: Ticket) -> Mapping[str, str]:
        """Label and address of the pages where every action on this ticket can be checked."""
        return {}

    def page_notes(self) -> str:
        """For example how to sign in."""
        return ""

    @contextmanager
    def approving(self) -> Iterator[None]:
        """Around an approval only: the key that may send is in the environment."""
        yield

    def private(self) -> list[str]:
        """Values that no report may show."""
        return []

    @abstractmethod
    def clean(self) -> list[str]:
        """Removes everything the demo made, also after an interruption; what is left."""

    @abstractmethod
    def unfinished(self) -> bool:
        """Whether an earlier demo has left something."""
