"""The control window for the person: a menu, and one scene after the other."""

from __future__ import annotations

import contextlib
import re
import textwrap
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import articles, cases, computer, overview, pictures, store, tickets, without_claude
from .desk import (
    AI_ON,
    Approve,
    AutomaticNote,
    CopiedArticle,
    Decide,
    DemoError,
    Desk,
    Happens,
    IfPrepared,
    Mail,
    NeedsPerson,
    Overview,
    Publish,
    Refused,
    Reject,
    Release,
    Say,
    Scene,
    Step,
    Ticket,
)
from .workspace import SKILL

WIDTH = 92
#: Reasons of the core that leave the outcome of a sending open.
_OPEN = re.compile("unknown|ambiguous", re.IGNORECASE)
PREPARE = "Prepare that reply for approval."
_PLACE = re.compile(r"\{(\w+)\.(\w+)\}")


def fill(text: str, tickets: dict[str, Ticket]) -> str:
    """``{log.number}`` becomes the number of the ticket that the message ``log`` opened."""
    return _PLACE.sub(lambda m: str(getattr(tickets[m[1]], m[2])), text)


def _named(step: Step) -> list[str]:
    """The messages whose tickets a step speaks of."""
    texts = [getattr(step, field, "") for field in ("text", "look_for")]
    found = [m[1] for text in texts for m in _PLACE.finditer(text)]
    return [name for name in (*found, getattr(step, "name", "")) if name]


def missing(scene: Scene, tickets: Mapping[str, Ticket]) -> list[str]:
    """Messages of earlier scenes that this scene needs and that were not sent yet."""
    there: set[str] = set(tickets)
    found: list[str] = []
    for step in scene.steps:
        if isinstance(step, Mail):
            there.add(step.name)
        found += [name for name in _named(step) if name not in there]
    return list(dict.fromkeys(found))


def wrapped(text: str, indent: str = "") -> str:
    parts = text.split("\n")
    return "\n".join(
        textwrap.fill(p, WIDTH, initial_indent=indent, subsequent_indent=indent) for p in parts
    )


class End(Exception):
    """The person has typed q."""


MENU = """
  1  Choose a scene
  2  Replies that wait for you ({waiting})
  3  Write a message of your own as the customer
  4  Send the other tickets of this set, for questions about many tickets ({unsent} left)
  5  Open the help desk in the browser
  6  Open Claude Code again
  q  End the demo and clean up"""
KEYS = "(Enter: go on, m: menu, q: end)"


@dataclass
class Menu:
    """Enter is always the next sensible step; everything else is in the menu."""

    desk: Desk
    workspace: Path
    ask: Callable[[str], str] = input
    show: Callable[[str], None] = print
    #: The tickets of this demo; the tour if none are given.
    tickets_from: tickets.TicketSet | None = None
    open_claude: Callable[[Path], bool] = computer.open_claude
    copy: Callable[[str], bool] = computer.copy
    tickets: dict[str, Ticket] = field(default_factory=dict)
    done: set[str] = field(default_factory=set)
    skipped: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.source = self.tickets_from or tickets.tour(self.desk)
        self.scenes = tickets.scenes_of(self.desk, self.source)
        self.tickets.update(self.desk.known())

    # ------------------------------------------------------------------ the way through the demo
    def run(self) -> None:
        with contextlib.suppress(End):
            self.connect()
            while True:
                self._safely(self._forward)

    def _forward(self) -> None:
        coming = self._next()
        self.show(f"\n{'=' * WIDTH}")
        if coming is None:
            self.show("That was everything.")
            self._seen()
            if self._answer("Enter: end the demo and clean up, m: menu: ") == "m":
                self.menu()
                return
            raise End
        self.show(f"NEXT ({len(self.done)} of {len(self.scenes)} done): {coming.title}")
        choice = self._answer("Enter: start, s: skip, m: menu, q: end: ")
        if choice == "m":
            self.menu()
        elif choice == "s":
            self.skipped.add(coming.id)
        else:
            self.play(coming)

    def _seen(self) -> None:
        found = [f for scene in self.scenes if scene.id in self.done for f in scene.features]
        if found:
            self.show(f"\nYOU HAVE SEEN {len(found)} FEATURES:")
        for feature in found:
            self.show(f"  + {feature}")

    def _answer(self, question: str) -> str:
        """``q`` ends the demo from everywhere."""
        said = self.ask(question).strip().lower()
        if said in ("q", "quit", "exit"):
            raise End
        return said

    def _safely(self, action: Callable[[], None]) -> None:
        try:
            action()
        except (End, EOFError):
            raise
        except DemoError as error:
            self.show(wrapped(f"\nThat did not work: {error}"))
        except Exception as error:  # noqa: BLE001 - one failed request must not end the demo
            self.show(f"\nThat did not work ({type(error).__name__}). Please try it again.")

    # ------------------------------------------------------------------ the menu
    def menu(self) -> None:
        choices: dict[str, Callable[[], None]] = {
            "1": self.choose_scene,
            "2": self.approvals,
            "3": self.own_message,
            "4": self.load_all,
            "5": self.pages,
            "6": self.connect,
        }
        waiting = len(store.waiting(self.desk.state))
        self.show(MENU.format(waiting=waiting, unsent=len(self._unsent())))
        choice = self._answer("Your choice (Enter: back): ")
        if choice in choices:
            choices[choice]()
        elif choice:
            self.show("Please type one of the numbers.")

    def connect(self) -> None:
        self.show("\nCONNECT CLAUDE")
        own = self._answer(
            "Press Enter: Claude Code opens in a new window. (i: I use another window or an IDE) "
        )
        if own == "i" or not self.open_claude(self.workspace):
            self.show("\n  In an IDE or the app: open this folder with a new session.")
            self.show(f"      {self.workspace}")
            self.show(f"      Then type /{SKILL}")
            self.show("\n  Or in a terminal:")
            self.show(textwrap.indent(computer.by_hand(self.workspace), "      "))
            if paid := computer.paid_ways():
                self.show(
                    f"\n  STOP: remove {', '.join(paid)} there first, or Claude may cost money."
                )
        self.show("\nIf Claude asks: sign in with your subscription, trust the folder and allow")
        self.show("the server 'saf'.")
        self._answer("Press Enter when Claude says that it is ready: ")

    def _unsent(self) -> list[str]:
        names = [name for case in self.source.cases for name in case.tickets]
        return [name for name in names if name not in self.tickets]

    def load_all(self) -> None:
        names = self._unsent()
        if not names:
            self.show("All tickets of this set are there.")
        for number, name in enumerate(names, start=1):
            self.desk.in_a_row = number < len(names)
            try:
                ticket = self._send(name)
            finally:
                self.desk.in_a_row = False
            self.show(f'  {number} of {len(names)}: #{ticket.number} "{ticket.subject}"')

    def _next(self) -> Scene | None:
        return next((s for s in self.scenes if s.id not in self.done | self.skipped), None)

    def choose_scene(self) -> None:
        for scene in self.scenes:
            self.show(f"  {'done' if scene.id in self.done else '    '}  {scene.title}")
        choice = self._answer("Number of the scene (Enter: back): ")
        if choice.isdecimal() and 1 <= int(choice) <= len(self.scenes):
            self.play(self.scenes[int(choice) - 1])

    def approvals(self) -> None:
        found = store.waiting(self.desk.state)
        if not found:
            self.show("No reply is waiting. In the chat, ask Claude to prepare the reply.")
        for draft in found:
            self._decided(draft)

    def _decided(self, draft: store.Draft) -> bool:
        """``True``: it was sent. Asks until the person has decided."""
        self.show("\n" + wrapped(draft.text, "    | "))
        ways = {"": self._send_reply, "a": self._send_reply, "approve": self._send_reply}
        ways |= {"r": self._withdraw, "reject": self._withdraw}
        while draft in store.waiting(self.desk.state, draft.ticket_id):
            choice = self._answer("Enter: approve and send, r: reject, l: later: ")
            if choice in ("l", "later"):
                self.show("It keeps waiting: number 2 in the menu.")
                return False
            if choice in ways and ways[choice](draft):
                break
        return store.state_of(self.desk.state, draft.reply_id) == store.SENT

    def _send_reply(self, draft: store.Draft) -> bool:
        """``True``: nothing more to decide, also when nobody can say whether it was sent."""
        refused = store.approve_as_person(self.desk, draft)
        self.show(_not_sent(refused) if refused else "Sent to the customer.")
        self._check_at(self._ticket_of(draft), "the ticket" if refused else "the reply")
        return not refused or bool(_OPEN.search(refused))

    def _withdraw(self, draft: store.Draft) -> bool:
        gone = store.reject(self.desk, draft, "engineer_rejected")
        self.show("Rejected. Nothing was sent." if gone else "That did not work.")
        return gone

    def own_message(self) -> None:
        self.show("Write the customer's message in one line. No real names or data, please.")
        text = self.ask("Message (Enter: back): ").strip()  # q could be a text here
        if text:
            self.show("Sending ...")
            ticket = self.desk.own_message(text)
            self.tickets[f"typed_{ticket.id}"] = ticket
            self._came(ticket)

    def pages(self) -> None:
        for label, address in self.desk.pages().items():
            self.show(f"  {label}: {address}")
            webbrowser.open(address)
        if self.desk.page_notes():
            self.show(self.desk.page_notes())

    # ------------------------------------------------------------------ one scene
    def play(self, scene: Scene) -> None:
        self.show(f"\n{scene.title}\n{'-' * WIDTH}\n{wrapped(scene.shows)}")
        for feature in scene.features:
            self.show(f"  + {feature}")
        for name in missing(scene, self.tickets):
            self.show("\nThis scene needs a ticket of an earlier one.")
            self._mail(Mail(name))
        try:
            if not all(self._step(step) for step in scene.steps):
                return
        finally:
            self.desk.happens(AI_ON, None)  # a scene that is left early leaves it on for the next
        self.done.add(scene.id)
        self.show("\nEnd of this scene.")

    def _step(self, step: Step) -> bool:
        """``False``: the person wants back to the menu."""
        doing: dict[type, Callable[[Any], bool]] = {
            Mail: self._mail,
            Say: self._say,
            Approve: self._approve,
            Reject: self._reject,
            Refused: self._refused,
            Release: self._release,
            Publish: self._publish,
            Overview: self._overview,
            NeedsPerson: self._needs_person,
            AutomaticNote: self._automatic_note,
            CopiedArticle: self._copied_article,
            Decide: self._decide,
            IfPrepared: self._if_prepared,
            Happens: self._happens,
        }
        return doing[type(step)](step)

    def _send(self, name: str) -> Ticket:
        self.tickets[name] = ticket = tickets.deliver(self.desk, self.source.letters, name)
        return ticket

    def _mail(self, step: Mail) -> bool:
        if step.once and step.name in self.tickets:
            return True
        self.show("\nThe customer writes ...")
        self._came(self._send(step.name))
        return True

    def _happens(self, step: Happens) -> bool:
        self.desk.happens(step.event, self.tickets.get(step.name))
        self.show("\n" + wrapped(fill(step.text, self.tickets)))
        if step.name:
            self._check_at(self.tickets[step.name], "the ticket after this change")
        return True

    def _ticket_of(self, draft: store.Draft) -> Ticket | None:
        return next((t for t in self.tickets.values() if t.id == draft.ticket_id), None)

    def _check_at(self, ticket: Ticket | None, what: str) -> None:
        """Where the person can see in the helpdesk itself what has happened."""
        links = self.desk.links(ticket) if ticket else {}
        if links:
            self.show(f"\nCHECK IT YOURSELF: {what}")
            for label, address in links.items():
                self.show(f"  {label}: {address}")

    def _came(self, ticket: Ticket) -> None:
        self.show(f'\nTicket #{ticket.number} from {ticket.customer}: "{ticket.subject}"')
        self.show(wrapped(ticket.text.strip(), "    | "))
        self._check_at(ticket, "the new message")

    def _say(self, step: Say) -> bool:
        text = fill(step.text, self.tickets)
        copied = self.copy(text)
        how = "paste this into Claude (it is copied)" if copied else "type this into Claude"
        self.show(f"\nWHAT TO DO: {how} and press Enter there\n")
        self.show(wrapped(text, "    "))
        if step.look_for:
            seen = "WHAT YOU SHOULD SEE: " + fill(step.look_for, self.tickets)
            self.show("\n" + wrapped(seen))
        for name in dict.fromkeys(m[1] for m in _PLACE.finditer(step.text)):
            self._check_at(
                self.tickets[name], f"what Claude says about #{self.tickets[name].number}"
            )
        return self._goes_on(f"\nWhen Claude has answered {KEYS}: ")

    def _goes_on(self, question: str) -> bool:
        if self._answer(question) != "m":
            return True
        self.show("This scene stays open; you can start it again.")
        return False

    def _waiting(self, name: str) -> store.Draft | None:
        """The newest reply that waits. Only the store decides whether there is one."""
        ticket = self.tickets[name]
        while True:
            found = store.waiting(self.desk.state, ticket.id)
            if found:
                self.show(f"\nThe reply to #{ticket.number} waits for you. Nothing was sent yet.")
                return found[-1]
            self.show(f"\nNo reply to #{ticket.number} is waiting yet. Type into Claude:")
            self.copy(PREPARE)
            self.show(f"\n    {PREPARE}\n")
            if not self._goes_on(f"When Claude has prepared it {KEYS}: "):
                return None

    def _approve(self, step: Approve) -> bool:
        while (draft := self._waiting(step.name)) is not None:
            self.show("\nWHAT TO DO: read the text, then type your passphrase to send it.")
            refused = store.approve_as_person(self.desk, draft)
            if not refused:
                self.show("Sent to the customer.")
                self._check_at(self.tickets[step.name], "exactly this text reached the customer")
                return True
            self.show(_not_sent(refused))
            if _OPEN.search(refused):
                self._check_at(self.tickets[step.name], "whether the reply is there")
                break
            if not self._goes_on(f"Try again {KEYS}: "):
                break
        return False

    def _decide(self, step: Decide) -> bool:
        """The person's own decision: approve, reject, or accept that there is no reply."""
        ticket = self.tickets[step.name]
        found = store.waiting(self.desk.state, ticket.id)
        if not found:
            return self._left_to_a_person(ticket)
        self.show(f"\nWHAT TO DO: decide about the reply to #{ticket.number}.")
        return all(self._step(one) for one in step.then) if self._decided(found[-1]) else True

    def _if_prepared(self, step: IfPrepared) -> bool:
        ticket = self.tickets[step.name]
        if not store.waiting(self.desk.state, ticket.id):
            return self._left_to_a_person(ticket)
        return all(self._step(one) for one in step.then)

    def _left_to_a_person(self, ticket: Ticket) -> bool:
        self.show(f"\nNo reply to #{ticket.number} waits: Claude has left it to a person.")
        self._check_at(ticket, "an internal note, and no reply to the customer")
        return self._goes_on(f"\nNext {KEYS}: ")

    def _reject(self, step: Reject) -> bool:
        draft = self._waiting(step.name)
        if draft is None:
            return False
        self.show("\n" + wrapped(draft.text, "    | "))
        if not self._goes_on(f"\nThis time you say no: reject it {KEYS}: "):
            return False
        gone = store.reject(self.desk, draft, step.reason)
        self.show("Rejected. Nothing was sent." if gone else "That did not work.")
        self._check_at(self.tickets[step.name], "no reply was sent")
        return gone

    def _release(self, step: Release) -> bool:
        ticket = self.tickets[step.name]
        while True:
            self.show(f"\nWHAT TO DO: look at the picture in #{ticket.number} and release it.")
            refused = pictures.release_as_person(self.desk, ticket)
            if not refused:
                self.show("Released for 15 minutes. Claude can open this one picture now.")
                return True
            self.show(f"Not released: {refused.replace('_', ' ')}.")
            if not self._goes_on(f"Try again {KEYS}: "):
                return False

    def _publish(self, step: Publish) -> bool:
        while True:
            draft = articles.waiting(self.desk.state, step.holds)
            if draft is None and articles.approved(self.desk.state, step.holds):
                self.show("\nYou have approved this article already. Claude can find it.")
                return all(self._step(one) for one in step.then)
            if draft is None:
                self.show("\nNo draft article with your fact is stored. Tell Claude:")
                self.show(wrapped("Yes, store exactly this.", "    "))
            else:
                self.show("\nWHAT TO DO: read the article, then type your passphrase.")
                refused = articles.approve_as_person(self.desk, draft)
                if not refused:
                    self.show("Approved. Claude can find it now.")
                    return all(self._step(one) for one in step.then)
                self.show(f"Not approved: {refused.replace('_', ' ')}.")
            if not self._goes_on(f"Try again {KEYS}: "):
                return False

    def _needs_person(self, step: NeedsPerson) -> bool:
        ticket = self.tickets[step.name]
        self.show(f"\nAn automatic run needs a person for #{ticket.number} (made up for the demo).")
        case = cases.arise(self.desk, ticket)
        if case is None:
            self.show("The case was not stored. Please report this.")
            return self._goes_on(f"Next {KEYS}: ")
        self.show(f"WHAT THE PROGRAM DID (saf-cli case update): stored case {case.case_id}.")
        told = case.notice == "TOLD"
        self._check_at(ticket, "an internal note that a person is needed" if told else "no note")
        if not told:
            self.show("The note was not confirmed. The case is open all the same.")
        if not self._goes_on(f"\nTake the case and close it {KEYS}: "):
            return False
        refused = cases.settle_as_person(self.desk, case)
        self.show(f"Not closed: {refused.replace('_', ' ')}." if refused else "The case is closed.")
        return not refused or self._goes_on(f"Next {KEYS}: ")

    def _automatic_note(self, step: AutomaticNote) -> bool:
        ticket = self.tickets[step.name]
        self.show(f"\nAn automatic run without Claude writes a note on #{ticket.number} ...")
        note = without_claude.automatic_note(self.desk, ticket, step.field)
        self.show(wrapped(f"The note asks: {without_claude.asks_for(note) or 'for nothing'}"))
        if without_claude.asks_rightly(note, step.field):
            self.show(wrapped(f"It does not ask for '{step.field}': the customer filled that in."))
        else:
            self.show("WRONG: it asks for the wrong things. Please report this.")
        self.show(wrapped(f"The made-up model of this run drafted: '{without_claude.PROMISE}'"))
        if without_claude.promise_withheld(note):
            self.show("The note leaves that out and calls a person.")
        else:
            self.show("WRONG: that is not left out. Please report this.")
        self._check_at(ticket, "the new internal note")
        return self._goes_on(f"\nNext {KEYS}: ")

    def _copied_article(self, step: CopiedArticle) -> bool:
        ticket = self.tickets[step.name]
        passage, problems = without_claude.copied_article(self.desk, ticket)
        self.show(f"\nSomebody copies an internal article into a reply on #{ticket.number}:")
        self.show(wrapped(f'"{passage}"'))
        if without_claude.COPIED in problems:
            self.show(f"\nWHAT THE PROGRAM SAYS: refused ({', '.join(problems)}).")
        else:
            self.show("\nWRONG: it was not refused. Please report this.")
        return self._goes_on(f"\nNext {KEYS}: ")

    def _overview(self, _: Overview) -> bool:
        self.show("\nWHAT THE PROGRAM SAYS (saf-cli health):")
        for line in overview.lines(overview.report(self.desk.state)):
            self.show(line)  # not wrapped: a command must stay in one piece
        self.show("\nWHO MAY APPROVE WHAT (saf-cli reply approvers):")
        for line in overview.approvers(self.desk.state):
            self.show(wrapped(line))
        return self._goes_on(f"\nNext {KEYS}: ")

    def _refused(self, step: Refused) -> bool:
        while (draft := self._waiting(step.name)) is not None:
            self.show(
                "\nWHAT TO DO: try to approve it. The program must refuse: the ticket changed."
            )
            refused = store.approve_as_person(self.desk, draft)
            if not refused:
                self.show("WRONG: it was sent. Please report this.")
                return False
            self.show(_not_sent(refused))
            if re.search(step.because, refused):
                self.show("Right: the safety stop worked.")
                self._check_at(self.tickets[step.name], "the old reply was not sent")
                return True
            if not self._goes_on(f"That was another reason. Try again {KEYS}: "):
                break
        return False


def _not_sent(refused: str) -> str:
    if _OPEN.search(refused):
        return "Nobody can say whether it was sent. Look at the ticket in the help desk first."
    if "NotFound" in refused:
        return "Not sent: the ticket is no longer in the help desk."
    return f"Not sent: {refused.replace('_', ' ')}."
