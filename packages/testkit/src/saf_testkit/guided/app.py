"""The program: smoke tests, start, the demo or the acceptance test, and the clean-up."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import billing, policy
from ..driver import load_token
from . import choice, real_run, tickets, workspace
from .desk import Background, Check, DemoError, Desk, Scene
from .judge import Access
from .menu import Menu
from .running import only_one
from .session import LiveSession
from .smoke import claude_check, server_check, unreadable
from .unattended import Acceptance, write_report

MODEL = "claude-opus-5-6"
#: Exit code: nothing failed, but a reply needs a person's approval.
REVIEW = 3


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="The guided support demo on a live helpdesk.")
    way = parser.add_mutually_exclusive_group()
    way.add_argument("--check", action="store_true", help="smoke tests only, changes nothing")
    way.add_argument("--cleanup", action="store_true", help="remove what an earlier demo left")
    way.add_argument(
        "--acceptance", action="store_true", help="play all scenes with a real Claude and a judge"
    )
    way.add_argument(
        "--checked",
        action="store_true",
        help="whether the present skills, tool texts and rules passed with a real Claude; no run",
    )
    way.add_argument("--list", action="store_true", help="show the ticket sets and their scenes")
    way.add_argument(
        "--load", action="store_true", help="send all tickets of the set and read them, no Claude"
    )
    parser.add_argument(
        "--tickets",
        metavar="SET",
        help="which tickets: a set of --list, or a file (.json, .jsonl, .yaml, .csv) with "
        "'subject' and 'body'. Without it the demo asks; a script gets the tour",
    )
    parser.add_argument("--limit", type=_positive, help="only so many tickets of the set")
    parser.add_argument("--scene", action="append", help="acceptance: only this scene (repeat)")
    parser.add_argument("--model", default=MODEL, help="acceptance: the model of the subscription")
    return parser


def passed(checks: Sequence[Check]) -> bool:
    print("\n".join(check.line() for check in checks))
    return all(check.ok for check in checks)


def clean_up(desk: Desk, folder: Path) -> bool:
    print("\nCleaning up ...")
    left: list[str] = []
    if not workspace.remove(folder):
        left.append(f"{folder} (still open in Claude Code: close that session)")
    try:
        left += desk.clean()
    except Exception as error:  # noqa: BLE001 - its text could hold an address
        why = str(error) if isinstance(error, DemoError) else type(error).__name__
        left.append(f"not everything could be removed ({why})")
    if left:
        print("Still there:\n  " + "\n  ".join(left))
        print("Run the program again with --cleanup.")
        return False
    print("The helpdesk is clean: tickets, contacts, messages and files of the demo are removed.")
    print("Claude Code itself keeps its history of the chat on this computer.")
    return True


def main(make: Callable[[], Desk], reports: Path, arguments: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    options = _parser().parse_args(arguments)
    try:
        desk = make()
        if options.list:
            return choice.show_sets(desk)
        if options.checked:
            steering = real_run.steering_hash(desk.steering())
            good, line = real_run.checked(desk.system, options.model, steering, reports)
            print(line)
            return 0 if good else 1
        folder = workspace.folder(desk.system)
        with only_one(folder):
            return _run(desk, folder, options, reports)
    except DemoError as error:
        print(f"The demo cannot start: {error}")
        return 2
    except (KeyboardInterrupt, EOFError):
        print("\nEnded. Nothing was changed.")
        return 2


def _run(desk: Desk, folder: Path, options: argparse.Namespace, reports: Path) -> int:
    if options.cleanup:
        return 0 if clean_up(desk, folder) else 1
    if options.check and desk.unfinished():
        print("An earlier demo was not cleaned up. Run the program with --cleanup.")
    elif desk.unfinished():
        print("An earlier demo was not cleaned up. That is done first.")
        if not clean_up(desk, folder):
            return 1
    print(f"Smoke tests for {desk.system}:")
    if not passed([claude_check(), *desk.before()]):
        print("The demo does not start. Nothing was changed.")
        return 2
    if options.check:
        return 0
    return _start(_Run(desk, folder, options, reports, choice.source(desk, options)))


@dataclass
class _Run:
    desk: Desk
    folder: Path
    options: argparse.Namespace
    reports: Path
    source: tickets.TicketSet


def _start(run: _Run) -> int:
    desk, folder, options = run.desk, run.folder, run.options
    code, clean = 1, False
    try:
        print("\nPreparing the helpdesk ...")
        desk.start(unattended=options.acceptance)
        workspace.write(folder, desk.system, desk.server())
        loop = Background()
        found, tools = loop.run(server_check(desk.server()))
        if passed([found]):
            if options.load:
                code = _load(run, loop)
            elif options.acceptance:
                code = _acceptance(run, tools, loop)
            else:
                Menu(desk, folder, tickets_from=run.source).run()
                code = 0
    except (DemoError, billing.BillingGuardError) as error:
        print(f"\nThe demo cannot go on: {error}")
    except (KeyboardInterrupt, EOFError):
        print("\nThe demo was ended.")
    finally:
        clean = clean_up(desk, folder)
    return code if clean else 1


def _load(run: _Run, loop: Background) -> int:
    """Every ticket of the set reaches the helpdesk and can be read through the MCP server."""
    names = [name for case in run.source.cases for name in case.tickets]
    sent = dict(run.desk.known()) if not names else {}
    run.desk.in_a_row = True
    for number, name in enumerate(names, start=1):
        sent[name] = ticket = tickets.deliver(run.desk, run.source.letters, name)
        print(f'  {number:>3} of {len(names)}  #{ticket.number}  "{ticket.subject}"')
    bad = loop.run(unreadable(run.desk.server(), [t.id for t in sent.values()]))
    print(f"\n{len(sent)} tickets were sent, {len(sent) - len(bad)} can be read by Claude.")
    return 1 if bad else 0


def _positive(text: str) -> int:
    number = int(text)
    if number < 1:
        raise ValueError(text)
    return number


def _chosen(scenes: list[Scene], wanted: Sequence[str] | None) -> list[Scene]:
    unknown = set(wanted or ()) - {s.id for s in scenes}
    if unknown:
        raise DemoError(f"unknown scene: {', '.join(sorted(unknown))}")
    return [s for s in scenes if not wanted or s.id in wanted]


@contextlib.contextmanager
def _session(loop: Background, session: LiveSession) -> Iterator[LiveSession]:
    loop.run(session.__aenter__())
    try:
        yield session
    finally:
        loop.run(session.__aexit__())


def _acceptance(run: _Run, tools: frozenset[str], loop: Background) -> int:
    desk, options = run.desk, run.options
    steering = real_run.steering_hash(desk.steering())
    billing.check_environment(os.environ)
    policy.check_machine_policy()
    access = Access(billing.require_token(load_token(os.environ)), options.model)
    scenes = _chosen(tickets.scenes_of(desk, run.source), options.scene)
    print(f"\nPlaying {len(scenes)} scenes with real Claude ({options.model}) ...")
    with _session(loop, LiveSession(run.folder, tools, access.token, access.model)) as session:
        test = Acceptance(desk, session, access, loop, run.source.letters)
        results = test.run(scenes)
        used = billing.merge_billing([session.trace.billing, test.billing])
    verdict = billing.run_verdict(used)
    paid = "Billing: subscription only, no paid usage."
    if verdict is not None:
        paid = f"Billing: {verdict[0]}, {verdict[1]}"
    if test.stopped:
        paid += f" The run was stopped: {test.stopped}"
    report = write_report(desk, results, paid, run.reports, run.source.title)
    counts = {s: sum(r.status == s for r in results) for s in ("PASS", "REVIEW", "FAIL")}
    print(f"\n{json.dumps(counts)}  {paid}\nReport: {report}")
    incomplete = len(results) < len(scenes) or bool(test.stopped)
    code = REVIEW if counts["REVIEW"] else 0
    if any((verdict, incomplete, counts["FAIL"])):
        code = 1
    if steering == real_run.steering_hash(desk.steering()):  # else nobody knows what was played
        _record(run, report, steering, code)
    return code


def _record(run: _Run, report: Path, steering: str, code: int) -> None:
    whole = run.source.id == tickets.TOUR and not run.options.scene
    done = real_run.RealRun(
        system=run.desk.system,
        model=run.options.model,
        steering_sha256=steering,
        whole=whole,
        exit_code=code,
        **real_run.of_report(report),
    )
    real_run.write(done, report)


def server_entry(module: str, root: Path) -> dict[str, Any]:
    """``.mcp.json``: the repository's own starter, which knows where the reading key is."""
    env = {"PYTHONPATH": str(root), "PYTHONUTF8": "1"}
    return {"type": "stdio", "command": sys.executable, "args": ["-m", module], "env": env}
