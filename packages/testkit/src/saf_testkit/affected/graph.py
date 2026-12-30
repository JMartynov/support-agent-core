"""Which file can reach which: imports, names of packages in strings, and conftest files."""

from __future__ import annotations

import re
import sys
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator
from functools import cached_property
from pathlib import Path

from .modules import Modules, Node
from .project import Project
from .source import From

_DOTTED = re.compile(r"[A-Za-z_][\w-]*(?:\.[A-Za-z_]\w*)*")
_SCRIPT = re.compile(r"[\w-]+\.py\b")


def _endings(file: Path) -> Iterator[str]:
    """The names under which a file may be imported: ``a/b.py`` as ``b`` and ``a.b``."""
    parts = file.parent.parts if file.name == "__init__.py" else (*file.parent.parts, file.stem)
    yield from (".".join(parts[-size:]) for size in range(1, len(parts)))


def _files_of(file: Path, target: From) -> set[Path]:
    """The files that ``from .module import name`` can mean."""
    folder = file.parents[min(target.level, len(file.parents)) - 1]
    module = folder.joinpath(*filter(None, target.module.split(".")))
    places = (module, module / target.name) if target.name else (module,)
    return {one for p in places for one in (p.with_name(f"{p.name}.py"), p / "__init__.py")}


class Graph:
    def __init__(self, projects: Iterable[Project]) -> None:
        listed = list(projects)
        self.modules = Modules(listed)
        self.sources = self.modules.sources
        self.tests = {p.root / f for p in listed for f in p.files if p.in_test_folder(f)}
        #: commands, distributions and entry points -> modules
        self.names: dict[str, set[str]] = defaultdict(set)
        for name, targets in (item for project in listed for item in project.names.items()):
            self.names[name] |= targets
        self.scripts: dict[str, set[Path]] = defaultdict(set)
        for file in self.sources:
            self.scripts[file.name].add(file)

    # ---------------------------------------------------------------- edges

    def _commands(self, file: Path, text: str) -> set[str]:
        """Names of commands, distributions and entry points in a string. Product code mentions a
        command in many messages, so there it counts only as the whole string or its first word."""
        words = _DOTTED.findall(text) if file in self.tests else text.split()[:1]
        return {text, *words} & self.names.keys()

    def _started(self, file: Path, text: str) -> set[str]:
        """The modules that a string can start or load."""
        packages = self.modules.packages
        dotted = (word for word in _DOTTED.findall(text) if word not in self.names)
        started = {word for word in dotted if word.split(".")[0] in packages}
        return started.union(*(self.names[name] for name in self._commands(file, text)))

    def _named(self, file: Path, text: str) -> Iterator[Node]:
        scripts = self.scripts.keys() & set(_SCRIPT.findall(text))
        yield from (Node(path) for name in scripts for path in self.scripts[name])
        for module in self._started(file, text):
            yield from self.modules.module(file, module)
            yield from self.modules.main_of(module)

    def _packages_in(self, file: Path) -> set[str]:
        imports = self.sources[file].imports
        named = {self.modules.absolute(file, target).split(".")[0] for target in imports}
        return named & self.modules.packages

    def _walked(self, file: Path) -> Iterator[Node]:
        """Every module of the packages that the file names; all Python files if it names none."""
        named = self._packages_in(file)
        return (Node(p) for p in self.sources if not named or self.modules.package_of(p) in named)

    def _conftests(self, file: Path) -> Iterator[Node]:
        """A conftest counts with all it imports when the file asks for one of its fixtures, or
        when it has a hook or an ``autouse`` fixture."""
        asked = self.sources[file].arguments | set(self.sources[file].strings)
        for conftest in (folder / "conftest.py" for folder in file.parents):
            source = self.sources.get(conftest)
            if source is not None and conftest != file:
                yield Node(conftest, passing=not (source.for_all or asked & source.fixtures))

    def _all_edges(self, file: Path) -> Iterator[Node]:
        source = self.sources[file]
        for target in source.imports:
            yield from self.modules.imported(file, target)
        for text in source.strings:
            yield from self._named(file, text)
        if source.walks:
            yield from self._walked(file)
        if file.name.startswith(("test_", "conftest")):
            yield from self._conftests(file)

    def edges(self, file: Path) -> set[Node]:
        return set(self._all_edges(file)) - {Node(file)}

    # ---------------------------------------------------------------- gaps

    def lost_helper(self, tests: Iterable[Path], gone: Iterable[Path]) -> tuple[Path, str] | None:
        """A test and the helper that it imports, when the helper is a file of the test folders
        but no known folder of the Python path leads to it. pytest may still find it, so the
        selection would leave tests out without a word. ``gone``: deleted files, for the same
        question."""
        missing = set(gone)
        endings = {ending for file in (*self.tests, *missing) for ending in _endings(file)}
        for file in tests:
            for target in self.sources[file].imports:
                if target.level:
                    if _files_of(file, target) & missing:
                        return file, "." * target.level + (target.module or str(target.name))
                    continue
                if target.module.split(".")[0] in sys.stdlib_module_names:
                    continue
                for name in (target.module, f"{target.module}.{target.name}"):
                    if name in endings and not self.modules.is_exact(file, name):
                        return file, name
        return None

    # ---------------------------------------------------------------- reach

    @cached_property
    def scanning(self) -> list[Path]:
        """Test code that reads Python files by a pattern. Any changed file can be one of them:
        which folder it reads, is not known. It does not depend on what those files import."""
        return [
            file for file, source in self.sources.items() if file in self.tests and source.scans
        ]

    @cached_property
    def users(self) -> dict[Node, set[Node]]:
        """The edges turned round: who reaches this file directly."""
        users: dict[Node, set[Node]] = defaultdict(set)
        for file in self.sources:
            for target in self.edges(file):
                users[target].add(Node(file))
        return users

    def reached_from(self, changed: Iterable[Path]) -> dict[Path, tuple[Path, ...]]:
        """Every Python file that can reach a changed one, with the shortest way to it."""
        ways: dict[Node, tuple[Path, ...]] = {}
        for path in changed:
            ways |= {Node(path): (path,), Node(path, passing=True): (path,)}
        queue = deque(ways)
        while queue:
            node = queue.popleft()
            for user in sorted(self.users.get(node, ()), key=lambda n: str(n.file)):
                if user not in ways:
                    ways[user] = (user.file, *ways[node])
                    queue.append(user)
        return {node.file: way for node, way in reversed(ways.items())}
