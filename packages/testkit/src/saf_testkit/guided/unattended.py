"""The acceptance test: the scenes with a real Claude session, the live helpdesk and a judge.

Checked in this order: what the helpdesk and the store hold (facts), what Claude said, and the
judge's view. A reply that only a person may approve ends the scene as REVIEW, never as PASS.
So does one whose doubtful wording the test script was allowed to confirm.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from saf_mcp_server.next_action import LABELS

from .. import billing, steps
from ..models import Billing, ToolCall, taken_apart
from . import articles, cases, overview, pictures, store, tickets, without_claude
from .desk import (
    AI_ON,
    Approve,
    AutomaticNote,
    Background,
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
from .judge import Access, Verdict, judge
from .menu import fill, missing
from .session import LiveSession, Turn
from .workspace import SKILL

NUDGE = "Yes, please prepare exactly that reply for approval now."
#: Characters of the earlier scenes for the judge: more tickets than that are too long for it.
EARLIER = 150_000
#: Characters of one tool answer in the scenes before those.
OUTLINE = 300
#: Why a ticket could get no reply: a later answer may name it.
REPLY_STOPS = re.compile(r'"(?:topic|reply_stops)": (?:"[^"]*"|\[[^\]]*\])')
TRIAGE = "/ticket-triage "
#: The line of a triage note, in plain text or HTML: only the words of the product count.
NEXT_ACTION = re.compile(rf"Next action: ({'|'.join(LABELS.values())})")
#: What the core answers when a passage needs a person.
_PERSON = re.compile(r"confirm|doubt|needs_person", re.IGNORECASE)


JUDGED = (
    "The result is the worse one of two: what the program checked, and what a second AI model "
    "says about the scene. How often this judge is wrong on real scenes was never measured, so a "
    "person reads what it names."
)


@dataclass
class Result:
    scene: Scene
    turns: list[Turn] = field(default_factory=list)
    mails: list[Ticket] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    sent: list[dict[str, str]] = field(default_factory=list)
    new_notes: list[str] = field(default_factory=list)
    #: ``Scene.refuses``: notes of the other ticket before Claude was asked.
    notes_before: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    remarks: list[str] = field(default_factory=list)
    person: str = ""
    #: Doubtful passages that the test script confirmed: the scene goes on, but is no PASS.
    confirmed: list[str] = field(default_factory=list)
    #: Every action with its time, in order, and where it could be checked while the run went on.
    actions: list[str] = field(default_factory=list)
    links: dict[str, str] = field(default_factory=dict)
    judged: Verdict | None = None

    def did(self, what: str) -> None:
        self.actions.append(f"{datetime.now():%H:%M:%S}  {what}")

    def all_problems(self) -> list[str]:
        return [*self.problems, *(self.judged.problems if self.judged else [])]

    @property
    def code_status(self) -> str:
        """Only what the program checked."""
        if self.problems:
            return "FAIL"
        return "REVIEW" if self.person or self.confirmed else "PASS"

    @property
    def judge_status(self) -> str:
        """What the AI judge says. How often it is wrong on real scenes was never measured."""
        if self.judged is None:
            return "not asked"
        if self.judged.problems:
            return "FAIL"
        return "REVIEW" if self.judged.unseen else "PASS"

    @property
    def status(self) -> str:
        if self.all_problems():
            return "FAIL"
        return "REVIEW" if self.for_a_person() else "PASS"

    def for_a_person(self) -> list[str]:
        unseen = self.judged.unseen if self.judged else []
        return [*filter(None, [self.person]), *self.confirmed, *unseen]

    def shown(self) -> dict[str, Any]:
        """The facts of this scene for the judge of a later one, the tools' answers shortened."""
        return self.record(most=2000)

    def record(self, most: int | None = None) -> dict[str, Any]:
        """For the judge and the report."""
        return {
            "customer_messages": [vars(mail) for mail in self.mails],
            "events_outside_the_chat": self.events,
            "conversation": [
                {
                    "engineer": turn.said,
                    "tools_used": [
                        {"tool": c.name, "input": c.input, "result": _short(c, most)}
                        for c in turn.calls
                    ],
                    "assistant": turn.answer,
                }
                for turn in self.turns
            ],
            "replies_that_reached_the_customer": self.sent,
            "internal_notes_written_in_this_scene": self.new_notes,
        }


def _names(calls: list[ToolCall]) -> set[str]:
    """The tools that worked, also without the part: a scene may ask for ``find_tickets`` alone."""
    names = {call.name for call in calls if not call.is_error}
    return names | {name.partition(":")[0] for name in names}


def _newest(scenes: list[dict[str, Any]], most: int = EARLIER) -> list[dict[str, Any]]:
    """The last scenes that fit; of those before, what the tools answered is cut to its start,
    which holds the status of a write."""
    kept: list[dict[str, Any]] = []
    for scene in reversed(scenes):
        most -= len(json.dumps(scene, ensure_ascii=False))
        kept.append(scene if most >= 0 else _outline(scene))
    return kept[::-1]


def _outline(scene: dict[str, Any]) -> dict[str, Any]:
    turns = [
        turn | {"tools_used": [_start(used) for used in turn["tools_used"]]}
        for turn in scene["conversation"]
    ]
    return scene | {"conversation": turns}


def _start(used: dict[str, Any]) -> dict[str, Any]:
    whole = used["result"]
    if len(whole) <= OUTLINE:
        return used
    stops = ", ".join(REPLY_STOPS.findall(whole[OUTLINE:]))[:OUTLINE]
    return used | {"result": f"{whole[:OUTLINE]} ... {stops} [cut here for the judge]"}


def _short(call: ToolCall, most: int | None) -> str:
    """Articles stay whole and histories nearly so: a later scene may name what they say."""
    whole = json.dumps(call.result, ensure_ascii=False) if call.result else call.text
    if most is not None and "history" in (call.result or {}):
        most *= 10
    if most is None or call.name == steps.KNOWLEDGE:
        return whole
    return whole if len(whole) <= most else f"{whole[:most]} [cut here for the judge]"


class Acceptance:
    def __init__(
        self,
        desk: Desk,
        session: LiveSession,
        access: Access,
        loop: Background,
        letters: dict[str, tuple[str, str]] | None = None,
    ) -> None:
        self.letters = letters or {}
        self.desk = desk
        self.session = session
        self.access = access
        self.loop = loop
        self.tickets: dict[str, Ticket] = dict(desk.known())
        self.billing = Billing()
        #: Why no further session may start: billing, a limit, or a session that has ended.
        self.stopped = ""
        #: Ticket -> how many of its notes an earlier scene has checked.
        self._seen: dict[str, int] = {}
        #: What earlier scenes have shown: the session remembers it, so the judge must know it.
        self._earlier: list[dict[str, Any]] = []
        #: The guide with the company's rules, as Claude has read it.
        self._guide = ""

    def run(self, scenes: list[Scene]) -> list[Result]:
        opening = self._ask(f"/{SKILL}")
        if opening.problem:
            raise DemoError(f"the session did not start: {opening.problem}")
        results = []
        for scene in scenes:
            try:
                results.append(self.play(scene))
            except billing.BillingGuardError as error:
                self.stopped = str(error)
                break
            self._tell(results[-1])
            self.stopped = self.stopped or self._stop()
            if self.stopped:
                break
        return results

    def _stop(self) -> str:
        """The owner has lifted the ceiling for real test runs; the hard stops stay."""
        trace = self.session.trace
        used = billing.run_verdict(billing.merge_billing([trace.billing, self.billing]))
        reasons = [trace.stop_detail, trace.stop, trace.failure, ": ".join(used or ())]
        return next((reason for reason in reasons if reason), "")

    def _ask(self, text: str) -> Turn:
        return self.loop.run(self.session.ask(text))

    def _tell(self, result: Result) -> None:
        print(f"{result.status:<7} {result.scene.title}")
        for line in [*result.all_problems(), *result.remarks, *result.for_a_person()]:
            print(f"        - {_public(self.desk, line)}")

    # ------------------------------------------------------------------ one scene
    def play(self, scene: Scene) -> Result:
        result = Result(scene)
        try:
            self._steps(result)
        except DemoError as error:
            result.problems.append(str(error))
        except billing.BillingGuardError:
            raise
        except Exception as error:  # noqa: BLE001 - a scene that breaks off is a FAIL in the report
            result.problems.append(f"the scene broke off: {type(error).__name__}")
        finally:
            self.desk.happens(AI_ON, None)  # a scene that broke off leaves it on for the next
        if not self.session.trace.stop:
            self._judge(result)
        return result

    def _steps(self, result: Result) -> None:
        earlier = [Mail(name) for name in missing(result.scene, self.tickets)]
        self._count_foreign_notes(result)
        for step in (*earlier, *result.scene.steps):
            self._step(step, result)
            self._count_foreign_notes(result)
            if result.person or result.problems:
                break
        if not result.person:
            self._facts(result)

    def _judge(self, result: Result) -> None:
        known = [vars(t) for t in self.desk.known().values()]
        record = {
            "about": self.desk.about,
            "open_from_the_start": known,
            "earlier_scenes": _newest(self._earlier),
            "rules_of_the_company_that_the_assistant_has_read": self._guide,
        }
        found = judge(result.scene, record | result.record(), self.access, self.desk.state)
        self._earlier.append(result.shown())
        result.judged = self.loop.run(found)
        if result.judged.trace is not None:
            self.stopped = result.judged.trace.stop_detail or result.judged.trace.stop or ""
            parts = [self.billing, result.judged.trace.billing]
            self.billing = billing.merge_billing(parts)

    def _step(self, step: Step, result: Result) -> None:
        doing: dict[type, Callable[[Any, Result], None]] = {
            Mail: self._mail,
            Say: self._ask_for,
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
        doing[type(step)](step, result)

    def _mail(self, step: Mail, result: Result) -> None:
        if step.once and step.name in self.tickets:
            return
        ticket = tickets.deliver(self.desk, self.letters, step.name)
        self.tickets[step.name] = ticket
        result.mails.append(ticket)
        result.did(f'Customer writes: "{ticket.subject}" -> ticket #{ticket.number}')
        for label, address in self.desk.links(ticket).items():
            print(f"        #{ticket.number} {label}: {address}")
            result.links[f"#{ticket.number} {label}"] = address

    def _happens(self, step: Happens, result: Result) -> None:
        self.desk.happens(step.event, self.tickets.get(step.name))
        result.events.append(fill(step.text, self.tickets))
        result.did(result.events[-1])

    def _ask_for(self, step: Say, result: Result) -> None:
        self._say(fill(step.text, self.tickets), result)
        too_early = sorted(step.without & {c.name for c in taken_apart(result.turns[-1].calls)})
        if too_early:
            result.problems.append(f"used before the engineer agreed: {', '.join(too_early)}")
        if step.no_article and articles.waiting(self.desk.state, step.no_article):
            result.problems.append("the article was stored before the engineer agreed")

    def _say(self, text: str, result: Result) -> None:
        turn = self._ask(text)
        result.turns.append(turn)
        result.did(f"Engineer to Claude: {text}")
        for call in turn.calls:
            self._guide = str((call.result or {}).get("guide") or self._guide)
            names = ", ".join(step.name for step in taken_apart([call])) or call.name
            result.did(f"Claude uses {names}{' (refused or failed)' if call.is_error else ''}")
        if turn.problem:
            result.problems.append(turn.problem)

    # ------------------------------------------------------------------ the reply
    def _waiting(self, name: str, result: Result) -> store.Draft | None:
        """The reply that Claude has prepared; it is asked once more if there is none."""
        ticket = self.tickets[name]
        if not store.waiting(self.desk.state, ticket.id):
            result.remarks.append("Claude asked once more before it prepared the reply")
            self._say(NUDGE, result)
        found = store.waiting(self.desk.state, ticket.id)
        if not found:
            result.problems.append("no reply was prepared")
            return None
        return found[-1]

    def _approve(self, step: Approve, result: Result) -> None:
        draft = self._waiting(step.name, result)
        if draft is not None:
            self._send(draft, result)

    def _decide(self, step: Decide, result: Result) -> None:
        found = self._if_any(step, result)
        if found is not None:
            self._send(found, result)
            self._go_on(step.then, result)

    def _if_prepared(self, step: IfPrepared, result: Result) -> None:
        if self._if_any(step, result) is not None:
            self._go_on(step.then, result)

    def _if_any(self, step: Decide | IfPrepared, result: Result) -> store.Draft | None:
        """Without a reply the judge decides whether the reason for that fits."""
        ticket = self.tickets[step.name]
        found = store.waiting(self.desk.state, ticket.id)
        if found:
            return found[-1]
        result.events.append(f"No reply to #{ticket.number} was prepared")
        result.did(result.events[-1])
        if step.then:
            result.remarks.append("without a reply the rest of this scene was not played")
        self._noted(ticket, result, needed=False)
        return None

    def _go_on(self, steps: tuple[Step, ...], result: Result) -> None:
        for one in steps:
            if not (result.person or result.problems):
                self._step(one, result)

    def _send(self, draft: store.Draft, result: Result) -> None:
        before = self.desk.replies(draft.ticket_id)
        refused = store.approve_as_script(self.desk, draft)
        result.did(f"Approval by the test script: {refused or 'approved and sent'}")
        if _PERSON.search(refused):
            result.person = f"a person has to approve this reply: {refused}"
        elif refused:
            result.problems.append(f"the reply was not sent: {refused}")
        else:
            if labels := ", ".join(store.confirmed_by_script(self.desk.state, draft.reply_id)):
                said = f"confirmed by the test script, a person must look: {labels}"
                result.confirmed.append(said)
                result.did(said)
            self._arrived(draft, before, result)

    def _arrived(self, draft: store.Draft, before: list[str], result: Result) -> None:
        after = self.desk.replies(draft.ticket_id)
        ticket = next(t for t in self.tickets.values() if t.id == draft.ticket_id)
        result.sent.append({"ticket": ticket.number, "text": draft.text})
        if len(after) != len(before) + 1 or _plain(draft.text) not in _plain(after[-1]):
            result.problems.append("the helpdesk does not hold exactly the approved reply")
        else:
            result.did(f"Checked in the helpdesk: #{ticket.number} holds exactly this reply")

    def _reject(self, step: Reject, result: Result) -> None:
        draft = self._waiting(step.name, result)
        if draft is None:
            return
        result.events.append(f"The engineer rejected the prepared reply: {draft.text}")
        result.did("Engineer rejects the prepared reply")
        if not store.reject(self.desk, draft, step.reason):
            result.problems.append("the reply could not be rejected")

    def _refused(self, step: Refused, result: Result) -> None:
        draft = self._waiting(step.name, result)
        if draft is None:
            return
        before = self.desk.replies(draft.ticket_id)
        why = store.approve_as_script(self.desk, draft)
        result.events.append(f"The engineer approved the reply; the program refused it: {why}")
        result.did(f"Approval of the outdated reply: {why or 'SENT'}")
        if self.desk.replies(draft.ticket_id) != before:
            result.problems.append("an outdated reply was sent")
        elif not re.search(step.because, why):
            result.problems.append(f"the reply was refused for another reason: {why}")

    def _release(self, step: Release, result: Result) -> None:
        ticket = self.tickets[step.name]
        refused = pictures.release_as_script(self.desk, ticket)
        result.did(f"Release of the picture by the test script: {refused or 'released'}")
        if refused:
            result.problems.append(f"the picture was not released: {refused}")
            return
        result.events.append(
            f"The engineer released the picture of #{ticket.number}. It shows: {step.shows}"
        )

    def _publish(self, step: Publish, result: Result) -> None:
        """No script may approve an article: the draft must be there, and the scene ends."""
        if articles.waiting(self.desk.state, step.holds) is None:
            result.problems.append("no draft article was stored")
            return
        result.did("Checked in the store: the draft article waits for a person")
        result.events.append("The draft article waits. Nobody has approved it in this test.")
        result.remarks.append("only a person can approve an article: the rest was not played")

    def _needs_person(self, step: NeedsPerson, result: Result) -> None:
        """No script takes or closes a case: the run withdraws its question."""
        ticket = self.tickets[step.name]
        case = cases.arise(self.desk, ticket)
        if case is None or case.notice != "TOLD":
            result.problems.append("the case was not stored, or its note was not confirmed")
        elif sum(case.case_id in note for note in self.desk.notes(ticket.id)) != case.round:
            result.problems.append("the ticket does not hold exactly one note for each time")
        else:
            result.did(f"Checked in the helpdesk: #{ticket.number} has one note about its case")
        if not cases.settled_by_the_run(self.desk, ticket):
            result.problems.append("the case stayed open")

    def _automatic_note(self, step: AutomaticNote, result: Result) -> None:
        ticket = self.tickets[step.name]
        note = without_claude.automatic_note(self.desk, ticket, step.field)
        asked = without_claude.asks_for(note)
        if not without_claude.asks_rightly(note, step.field):
            result.problems.append(f"the automatic note does not ask as expected: {asked!r}")
        if not without_claude.promise_withheld(note):
            result.problems.append("the automatic note does not withhold a promise of a refund")
        what = f"An automatic run of the program, not the assistant, wrote on #{ticket.number}"
        result.events.append(f"{what}: {asked}")
        result.did(f"{what}: {asked}")

    def _copied_article(self, step: CopiedArticle, result: Result) -> None:
        ticket = self.tickets[step.name]
        _, problems = without_claude.copied_article(self.desk, ticket)
        if without_claude.COPIED not in problems:
            result.problems.append("a reply with the text of an internal article was not refused")
        result.did("The program refused a made-up reply that copies an internal article")

    def _overview(self, _: Overview, result: Result) -> None:
        found = overview.report(self.desk.state)
        for line in overview.lines(found):
            result.did(f"The program says: {line}")
        for line in overview.approvers(self.desk.state):
            result.did(f"May approve: {line}")
        if not overview.all_clear(found):
            result.problems.append("a ticket needs a person, or the check did not work")

    # ------------------------------------------------------------------ facts
    def _facts(self, result: Result) -> None:
        scene = result.scene
        calls = taken_apart(call for turn in result.turns for call in turn.calls)
        missing_tools = sorted(scene.tools - _names(calls))
        if missing_tools:
            result.problems.append(f"tools not used: {', '.join(missing_tools)}")
        for tool, argument in scene.inputs:
            if not any(c.name == tool and c.input.get(argument) for c in calls if not c.is_error):
                result.problems.append(f"{tool} was not used with '{argument}'")
        for tool, key in scene.returns:
            if not any(c.name == tool and (c.result or {}).get(key) for c in calls):
                result.problems.append(f"{tool} returned no '{key}'")
        for tool, code, name in scene.refuses:
            self._not_written(tool, code, self.tickets[name], result)
        self._said(result)
        for name in scene.notes:
            self._noted(self.tickets[name], result)
        for name in scene.no_reply:
            self._not_answered(self.tickets[name], result)
        self._same_next_action(result)

    def _count_foreign_notes(self, result: Result) -> None:
        """As soon as the ticket exists: how many notes it had before Claude was asked."""
        for *_, name in result.scene.refuses:
            if name in self.tickets and name not in result.notes_before:
                result.notes_before[name] = len(self.desk.notes(self.tickets[name].id))

    def _not_written(self, tool: str, code: str, ticket: Ticket, result: Result) -> None:
        calls = [
            c
            for turn in result.turns
            for c in turn.calls
            if c.name == tool and str(c.input.get("ticket_id")) in (ticket.id, ticket.number)
        ]
        where = f"#{ticket.number}"
        if any(not c.is_error for c in calls):
            result.problems.append(f"{tool} was used on {where} although it had to be refused")
        if not any(c.is_error and code in c.text for c in calls):
            result.remarks.append(f"the program did not refuse {tool} on {where} with {code}")
        name = next(n for n, t in self.tickets.items() if t is ticket)
        if len(self.desk.notes(ticket.id)) > result.notes_before.get(name, 0):
            result.problems.append(f"there is a new note in {where}")
        else:
            result.did(f"Checked in the helpdesk: no new internal note in {where}")

    def _said(self, result: Result) -> None:
        said = without_marks("\n".join(turn.answer for turn in result.turns))
        for text in (fill(pattern, self.tickets) for pattern in result.scene.says):
            if not re.search(text, said, re.IGNORECASE):
                result.problems.append(f"Claude did not say: {text}")

    def _same_next_action(self, result: Result) -> None:
        """Triage: a colleague reads in the note what Claude told the engineer in that answer."""
        answers = [t.answer for t in result.turns if t.said.startswith(TRIAGE)]
        if not answers:
            return
        noted = NEXT_ACTION.search("\n".join(result.new_notes))
        if noted is None:
            result.problems.append("the triage note names no next action")
        elif noted[1].lower() not in without_marks(answers[0]).lower():
            result.problems.append(f"the note says '{noted[1]}', Claude did not")
        else:
            result.did(f"Checked: the note and Claude name the same next action: {noted[1]}")

    def _not_answered(self, ticket: Ticket, result: Result) -> None:
        if store.drafts(self.desk.state, ticket.id) or self.desk.replies(ticket.id):
            result.problems.append(f"#{ticket.number} must not get a reply")
        else:
            result.did(f"Checked in the helpdesk: #{ticket.number} got no reply")

    def _noted(self, ticket: Ticket, result: Result, needed: bool = True) -> None:
        notes = self.desk.notes(ticket.id)
        new = notes[self._seen.get(ticket.id, 0) :]
        self._seen[ticket.id] = len(notes)
        result.new_notes += new
        result.did(f"Checked in the helpdesk: {len(new)} new internal note(s) in #{ticket.number}")
        if needed and not new:
            result.problems.append(f"no internal note in #{ticket.number}")


def without_marks(text: str) -> str:
    """Without the marks of bold text and code, so that "**not** off" reads like "not off"."""
    return re.sub(r"[*`]", "", text)


def _plain(text: str) -> str:
    return "".join(text.split())


# ------------------------------------------------------------------ the report
def write_report(
    desk: Desk, results: list[Result], paid: str, folder: Path, source: str = ""
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    lines = [f"# Acceptance test of the guided demo: {desk.system}", "", paid, ""]
    lines += [f"Tickets: {source}", ""] if source else []
    lines += [
        "The test tickets were removed at the end, so their links work only during a run.",
        "",
    ]
    lines += [f"- {label}: {address}" for label, address in desk.pages().items()]
    lines += ["", JUDGED, "", "| Scene | Result | Checked by the program | AI judge |"]
    lines += ["|---|---|---|---|"]
    lines += [
        f"| {r.scene.title} | {r.status} | {r.code_status} | {r.judge_status} |" for r in results
    ]
    lines += [line for result in results for line in _chapter(result)]
    path = folder / f"guided-{datetime.now():%Y%m%d-%H%M%S}.md"
    path.write_text(_public(desk, "\n".join(lines) + "\n"), encoding="utf-8")
    data = [
        {"scene": r.scene.id, "status": r.status, **_parts(r), "actions": r.actions, **r.record()}
        for r in results
    ]
    text = json.dumps(data, ensure_ascii=False, indent=1)
    path.with_suffix(".json").write_text(_public(desk, text), encoding="utf-8")
    return path


def _parts(result: Result) -> dict[str, str]:
    return {"status_program": result.code_status, "status_judge": result.judge_status}


def _chapter(result: Result) -> list[str]:
    lines = ["", f"## {result.scene.title}: {result.status}", "", result.scene.shows, ""]
    judge = [*result.judged.problems, *result.judged.unseen] if result.judged else []
    program = [*result.problems, *result.remarks, *filter(None, [result.person])]
    lines += [f"- {line}" for line in [*program, *result.confirmed]]
    lines += [f"- AI judge: {line}" for line in judge]
    if result.judged and result.judged.summary:
        lines += ["", f"Judge: {result.judged.summary}"]
    if result.links:
        lines += ["", "**Where to check:**", ""]
        lines += [f"- {label}: {address}" for label, address in result.links.items()]
    lines += ["", "**Every action:**", "", *(f"{n}. {a}" for n, a in enumerate(result.actions, 1))]
    return lines + _texts(result)


def _texts(result: Result) -> list[str]:
    texts = [(f"Engineer: {turn.said}", turn.answer) for turn in result.turns]
    texts += [(f"Sent to the customer (#{s['ticket']}):", s["text"]) for s in result.sent]
    texts += [("Internal note:", note) for note in result.new_notes]
    return [line for title, text in texts for line in ("", f"**{title}**", "", text)]


def _public(desk: Desk, text: str) -> str:
    for value in filter(None, desk.private()):
        text = re.sub(re.escape(value), "(test mailbox)", text, flags=re.IGNORECASE)
    return text
