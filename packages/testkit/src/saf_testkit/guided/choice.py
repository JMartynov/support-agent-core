"""Which tickets the demo uses: asked once at the start, or given by a script."""

from __future__ import annotations

import argparse
from dataclasses import replace

from . import tickets
from .desk import DemoError, Desk


def show_sets(desk: Desk) -> int:
    for one in tickets.choices(desk):
        print(f"\n{one.id}: {one.line()}")
        for scene in tickets.scenes_of(desk, one) if one.id != "all" else ():
            print(f"    {scene.id:<40} {scene.title}")
            for feature in scene.features:
                print(f"    {'':<40}    - {feature}")
    return 0


def ask_for_tickets(desk: Desk) -> tickets.TicketSet:
    offered = tickets.choices(desk)
    print(f"\n{offered[0].line()}")
    while (said := input("Press Enter to start it (o: other tickets, q: end): ").strip()) != "o":
        if not said:
            return offered[0]
        if said.lower() == "q":
            raise KeyboardInterrupt
        print("Please press Enter, or type o or q.")
    print("\nOTHER TICKETS: the same steps for each ticket, to practise or to test\n")
    for number, one in enumerate(offered, start=1):
        print(f"  {number:>2}  {one.line()}")
    print("   or type the path of your own file (.json, .csv, .yaml): made-up tickets only")
    while True:
        said = input("\nPress Enter for 1, or type a number: ").strip().strip("\"'")
        try:
            if said.isdecimal() and 1 <= int(said) <= len(offered):
                return offered[int(said) - 1]
            return tickets.chosen(desk, said) if said else offered[0]
        except DemoError as error:
            print(error)


def source(desk: Desk, options: argparse.Namespace) -> tickets.TicketSet:
    if options.limit and options.tickets in (None, tickets.TOUR):
        raise DemoError("--limit needs --tickets with a set or a file: the tour is always whole")
    if options.tickets:
        one = tickets.chosen(desk, options.tickets)
    elif options.acceptance or options.load or options.check:
        one = tickets.tour(desk)
    else:
        one = ask_for_tickets(desk)
    desk.with_tour = one.id == tickets.TOUR
    return replace(one, cases=one.cases[: options.limit]) if options.limit else one
