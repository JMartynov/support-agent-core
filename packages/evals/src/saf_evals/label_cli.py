"""``saf-cli evals label | compare | calibration-input``: labels from people for the judge.

    saf-cli evals label --by p1
    saf-cli evals compare labels-p1.json labels-p2.json
    saf-cli evals calibration-input labels-p1.json labels-p2.json --judge-report judge.json \\
        --out calibration.jsonl

The guide is in the README of this package. Nothing here calls a model or gives a label itself.
Exit 0 when done, 2 when an input is refused.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from .label_compare import AgreedFile, Pair, calibration_rows, comparison_lines, judge_scores
from .label_session import Session, case_lines
from .labels import LabelError, PersonId, as_json, load_cases, read_model, write_new

CASES = Path("fixtures/judge_cases_v1.jsonl")
FOLDER = Path("state/judge-labels")
AGREED = FOLDER / "agreed.json"


def _person(text: str) -> str:
    try:
        return TypeAdapter(PersonId).validate_python(text)
    except ValidationError:
        raise argparse.ArgumentTypeError(
            "a short id such as p1: small letters, digits and hyphens, no full name"
        ) from None


def add_commands(commands: Any) -> None:
    label = commands.add_parser("label", help="label the cases in the terminal, as a person")
    label.add_argument("--by", required=True, type=_person, help="your short id, such as p1")
    label.add_argument("--folder", type=Path, default=FOLDER, help="where your file is saved")
    compare = commands.add_parser("compare", help="compare the labels of two people")
    compare.add_argument("--show", action="store_true", help="show the cases with other labels")
    finish = commands.add_parser("calibration-input", help="agreed labels and judge, in one file")
    finish.add_argument("--judge-report", required=True, type=Path, help="output of --tier judge")
    finish.add_argument("--out", required=True, type=Path, help="new file for --calibration")
    for cmd in (compare, finish):
        cmd.add_argument("files", nargs=2, type=Path, help="the label files of the two people")
        cmd.add_argument("--agreed", type=Path, default=AGREED, help="file for the common labels")
    for cmd in (label, compare, finish):
        cmd.add_argument("--cases", type=Path, default=CASES, help="the cases, JSONL")


def _label(args: argparse.Namespace) -> None:
    if not sys.stdin.isatty():
        raise LabelError("labels come from a person who types them in a terminal")
    path = args.folder / f"labels-{args.by}.json"
    print(f"Your labels are saved in {path} after each answer.")
    Session.open(load_cases(args.cases), path, args.by).run()


def _compare(args: argparse.Namespace) -> None:
    pair = Pair.read(load_cases(args.cases), args.files)
    differ = pair.disagreements()
    print("\n".join(comparison_lines(pair)))
    if args.show:
        ids = {row.case_id for row in differ}
        for case in (case for case in pair.cases if case.case_id in ids):
            print("\n".join(["", case.case_id, *case_lines(case)]))
    if args.agreed.exists():
        print(f"\n{args.agreed} is already there and was not changed.")
        return
    write_new(args.agreed, as_json(AgreedFile(disagreements=differ)))
    print(f"\nWrite one label and a reason for each of them in {args.agreed}.")


def _calibration_input(args: argparse.Namespace) -> None:
    cases = load_cases(args.cases)
    agreed = Pair.read(cases, args.files).agreed(read_model(args.agreed, AgreedFile))
    write_new(args.out, calibration_rows(agreed, judge_scores(args.judge_report, cases)))
    print(f"{len(agreed)} labels written to {args.out}.")


COMMANDS = {"label": _label, "compare": _compare, "calibration-input": _calibration_input}


def run(args: argparse.Namespace) -> int:
    try:
        COMMANDS[args.command](args)
    except LabelError as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Refused: {exc.strerror}: {exc.filename}", file=sys.stderr)
        return 2
    return 0
