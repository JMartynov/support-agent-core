"""The rules: which test files a change needs, and when every test runs."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

from .changes import Change
from .graph import Graph
from .named_files import naming
from .project import Project
from .run import MODULES_VARIABLE

#: A change of one of these can affect any test.
_EVERYTHING = (
    "pyproject.toml",
    "*/pyproject.toml",
    "*.lock",
    "conftest.py",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    ".github/*",
    "*saf_testkit/affected/*",
)
_TEXT_ENDINGS = {".md", ".txt", ".rst"}
_TEXT_NAMES = {"LICENSE", "NOTICE", "CODEOWNERS", ".gitignore", ".gitattributes", ".editorconfig"}


@dataclass
class Selection:
    total: int
    tests: dict[str, str] = field(default_factory=dict)  # test file -> reason
    everything: str | None = None  # why every test runs
    notes: list[str] = field(default_factory=list)
    #: modules that the change can affect, for the tests that check every module one by one;
    #: ``None``: all of them
    modules: set[str] | None = None


def _is_text(path: str) -> bool:
    pure = PurePosixPath(path)
    return pure.suffix.lower() in _TEXT_ENDINGS or pure.name in _TEXT_NAMES


def _any(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch(path, pattern) for pattern in patterns)


def _reason(way: tuple[Path, ...], read: Path | None) -> str:
    """``read``: the changed file that is no Python module, but is read by the last one."""
    steps = [p.stem if p.stem != "__init__" else p.parent.name for p in way[1:]]
    steps += [read.name] if read else []
    return "uses " + " > ".join(steps) if steps else "changed"


class Selector:
    """``project``: whose tests run. ``other``: the repository with the change, if not the same."""

    def __init__(self, project: Project, graph: Graph, other: Project | None = None) -> None:
        self.project, self.graph = project, graph
        self.changed_in = other or project
        self.foreign = other is not None

    def select(self, changes: list[Change]) -> Selection:
        selection = Selection(total=len(self.project.tests()))
        reasons = (self._why_everything(change) for change in changes)
        why = next((reason for reason in reasons if reason), None) or self._lost_helper(changes)
        if why is None:
            why = self._reached(changes, selection)
        if why is not None:
            selection.everything = why
            selection.tests = dict.fromkeys(self.project.tests(), "everything runs")
        elif changes:
            self._scanning(changes, selection)
            self._always(selection)
            selection.modules = self._modules(changes)
        self._deleted(changes, selection)
        return selection

    def _lost_helper(self, changes: list[Change]) -> str | None:
        root = self.project.root
        own = [root / f for f in self.project.files if f.endswith(".py")]
        gone = [root / c.path for c in changes if c.deleted and not self.foreign]
        lost = self.graph.lost_helper([f for f in own if f in self.graph.tests], gone)
        if lost is None:
            return None
        return (
            f"{self._own(lost[0])} imports the helper {lost[1]}, but it is deleted, or no "
            f"folder in pytest's 'pythonpath' leads to it"
        )

    def _left_out(self, tests: Iterable[str], path: str) -> set[str]:
        """The slow tests whose cases do not depend on this file (``only`` in the settings)."""
        if self.foreign:
            return set()
        listed = self.project.only
        return {t for t in tests if t in listed and not _any(path, [t, *listed[t]])}

    def _deleted(self, changes: list[Change], selection: Selection) -> None:
        for change in changes:
            if change.deleted and self.changed_in.is_test(change.path):
                selection.notes.append(f"the test file {change.path} is deleted: is that intended?")

    def _why_everything(self, change: Change) -> str | None:
        path = change.path
        if self._of_no_use_here(path):
            return None
        if _any(path, self._everything_for(path)):
            return f"{path} can affect every test"
        gone = change.deleted and not self.changed_in.is_test(path)
        return f"{path} is deleted or renamed" if gone else None

    def _everything_for(self, path: str) -> list[str]:
        own = self.changed_in.everything
        return own if _is_text(path) else [*_EVERYTHING, *own]

    def _of_no_use_here(self, path: str) -> bool:
        """Tests and CI files of the changed repository do nothing in another repository."""
        inside = self.changed_in.in_test_folder(path) or path.startswith(".github/")
        return self.foreign and inside

    def _reached(self, changes: list[Change], selection: Selection) -> str | None:
        """Adds the affected tests; returns why every test must run instead."""
        paths = [c.path for c in changes if not c.deleted and not self._of_no_use_here(c.path)]
        for path in paths:
            tests = self._tests_for(path)
            slow = self._left_out(tests, path)
            if slow != tests.keys():  # a slow test stays when nothing else tests this file
                tests = {test: reason for test, reason in tests.items() if test not in slow}
            for test, reason in tests.items():
                selection.tests.setdefault(test, reason)
            if tests or _is_text(path):
                continue
            if not self.foreign:
                return f"no test is known to reach {path}"
            selection.notes.append(f"nothing here reaches {path}")
        return None

    def _start(self, file: Path) -> list[Path]:
        """The changed module itself, or the code that reads the changed file."""
        if file in self.graph.sources:
            return [file]
        return naming(self.graph.sources, file, _is_text(file.name))

    def _tests_for(self, path: str) -> dict[str, str]:
        file = self.changed_in.root / path
        start = self._start(file)
        found: dict[str, str] = {}
        for reached, way in self.graph.reached_from(start).items():
            test = self._own(reached)
            if test is not None and self.project.is_test(test):
                found[test] = _reason(way, None if start == [file] else file)
        return dict(sorted(found.items()))

    def _own(self, file: Path) -> str | None:
        root = self.project.root
        return file.relative_to(root).as_posix() if file.is_relative_to(root) else None

    def _scanning(self, changes: list[Change], selection: Selection) -> None:
        """Tests that scan the source. They do not count as tests that reach a module: they look at
        its text, not at what it does."""
        changed = [self.changed_in.root / change.path for change in changes]
        if not any(file in self.graph.sources for file in changed):
            return
        found = {self._own(file) for file in self.graph.reached_from(self.graph.scanning)}
        tests = {test for test in found if test is not None and self.project.is_test(test)}
        left_out = [self._left_out(tests, change.path) for change in changes]
        for test in sorted(tests - set.intersection(*left_out)):
            selection.tests.setdefault(test, "scans the source files")

    def _modules(self, changes: list[Change]) -> set[str] | None:
        """``None`` when the change touches a test that uses the list, or one of its helpers."""
        files = [self.changed_in.root / change.path for change in changes]
        if any(map(self._helps_a_listed_test, files)):
            return None
        start = [begin for file in files for begin in self._start(file)]
        reached = self.graph.reached_from(start)
        names = map(self.graph.modules.names.get, reached)
        return {name for name in names if name}

    def _helps_a_listed_test(self, file: Path) -> bool:
        own = self._own(file)
        if own is None or not self.project.in_test_folder(own):
            return False
        users = self.graph.reached_from([file]) if file in self.graph.sources else self._start(file)
        return any(MODULES_VARIABLE in self.graph.sources[user].strings for user in users)

    def _always(self, selection: Selection) -> None:
        tests = self.project.tests()
        for pattern in self.project.always:
            matching = [t for t in tests if fnmatch(t, pattern)]
            if not matching:
                selection.notes.append(f"'always' names {pattern}, but there is no such test file")
            for test in matching:
                selection.tests.setdefault(test, "always runs")
        for test in self.project.only.keys() - set(tests):
            selection.notes.append(f"'only' names {test}, but there is no such test file")
        if not self.project.always:
            selection.notes.append("no list of tests that always run ([tool.saf-affected])")
