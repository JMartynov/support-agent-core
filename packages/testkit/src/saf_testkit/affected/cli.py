"""Command line of the test selection."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from io import TextIOWrapper
from pathlib import Path

from .changes import Change, GitError, changes
from .graph import Graph
from .project import Project, load
from .run import MODULES_VARIABLE, run
from .select import Selection, Selector


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m saf_testkit.affected", description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(), help="whose tests run (default: here)")
    parser.add_argument("--base", default="origin/main", help="compare with this commit or branch")
    parser.add_argument(
        "--changed-repo", type=Path, help="another checkout; its change is tested here"
    )
    parser.add_argument("--run", action="store_true", help="run the selected tests")
    parser.add_argument("--parts", type=int, default=6, help="processes side by side (default 6)")
    return parser.parse_args(argv)


def _projects(repo: Path, other: Path | None) -> list[Project]:
    """The repository first, then the changed one and the checkouts they use. A second checkout of
    the same repository adds nothing."""
    found = [load(repo)]
    wanted = [other] if other else []
    for project in found:
        for root in [*wanted, *project.siblings]:
            if root in [p.root for p in found]:
                continue
            new = load(root)
            if new.title not in [p.title for p in found]:
                found.append(new)
    return found


def choose(repo: Path, base: str, other: Path | None = None) -> tuple[Selection, list[Change]]:
    changed = changes(other or repo, base)
    projects = _projects(repo, other)
    project = projects[0]
    missing = next((p.missing for p in projects if p.missing), None)
    problem = f"the checkout {missing} is missing" if missing else None
    everything = dict.fromkeys(project.tests(), "everything runs")
    if problem is None:
        try:
            graph = Graph(projects)
        except (SyntaxError, UnicodeDecodeError) as error:
            problem = f"a Python file cannot be read: {error}"
        else:
            second = next((p for p in projects if p.root == other), None)
            return Selector(project, graph, second).select(changed), changed
    return Selection(len(everything), everything, problem), changed


def show(selection: Selection, changed: list[Change]) -> None:
    print(f"{len(changed)} changed files; {len(selection.tests)} of {selection.total} test files")
    if selection.everything:
        print(f"EVERYTHING runs: {selection.everything}")
    else:
        if selection.modules is not None:
            print(f"{len(selection.modules)} modules for tests that check every module one by one")
        for test, reason in sorted(selection.tests.items()):
            print(f"  {test}: {reason}")
    for note in selection.notes:
        print(f"note: {note}")


def variables(selection: Selection) -> dict[str, str]:
    """For the tests that check every module one by one."""
    if selection.modules is None:
        return {}
    return {MODULES_VARIABLE: ",".join(sorted(selection.modules))}


def _is_used(repo: Path, other: Path | None) -> bool:
    """The tests import the checkout that the repository names, not just any copy of it."""
    return other in (None, repo) or other in load(repo).siblings


def show_every_character() -> None:
    """A console of Windows may not know a character of a failing test; that is no crash."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            stream.reconfigure(errors="replace")


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _arguments(argv)
    show_every_character()
    repo = arguments.repo.resolve()
    other = arguments.changed_repo.resolve() if arguments.changed_repo else None
    try:
        selection, changed = choose(repo, arguments.base, other if other != repo else None)
    except GitError as error:
        print(f"cannot select: {error}", file=sys.stderr)
        return 2
    show(selection, changed)
    if not arguments.run or not selection.tests:
        return 0
    if not _is_used(repo, other):
        print(
            f"not run: the tests of {repo.name} use another checkout than {other}", file=sys.stderr
        )
        return 2
    return run(repo, sorted(selection.tests), max(1, arguments.parts), variables(selection))
