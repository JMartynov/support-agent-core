"""The Python modules of the repositories, and which file an import leads to."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .project import Project
from .source import From, Source, read_source


@dataclass(frozen=True)
class Node:
    """A file. ``passing``: only loaded because a module below it is imported (``__init__.py``);
    what it imports itself does not count for the importer."""

    file: Path
    passing: bool = False


def _is_package(file: Path) -> bool:
    return file.name == "__init__.py"


def _sources(projects: list[Project]) -> dict[Path, Source]:
    files = (p.root / f for p in projects for f in p.files if f.endswith(".py"))
    return {file: read_source(file.read_text("utf-8")) for file in files}


class Modules:
    """The Python modules of several repositories, and how a name leads to one of them."""

    def __init__(self, projects: list[Project]) -> None:
        self.by_name: dict[str, Path] = {}
        for project in projects:
            for name, path in project.modules().items():
                self.by_name.setdefault(name, project.root / path)
        self.sources = _sources(projects)
        self.names = {path: name for name, path in reversed(self.by_name.items())}
        #: packages, not single modules in a test folder: a string may hold any ordinary word
        self.packages = {n for n, p in self.by_name.items() if "." not in n and _is_package(p)}

    def package_of(self, file: Path) -> str:
        return self.names.get(file, "").split(".")[0]

    def absolute(self, file: Path, target: From) -> str:
        if not target.level:
            return target.module
        own = self.names.get(file, "").split(".")
        keep = max(len(own) - target.level + _is_package(file), 0)
        return ".".join([*own[:keep], *filter(None, [target.module])])

    def _find(self, file: Path, module: str) -> tuple[str, Path] | None:
        """The module, or the nearest package above it that exists. A test helper lies next to
        the file that imports it."""
        first = module.split(".")[0]
        beside = file.parent / f"{first}.py"
        if beside in self.sources and beside != file:
            return first, beside
        above = (name for name in _with_parents(module) if name in self.by_name)
        name = next(above, None)
        return (name, self.by_name[name]) if name else None

    def is_exact(self, file: Path, module: str) -> bool:
        """This very module is known, not only a package above it."""
        return module in self.by_name or file.parent / f"{module}.py" in self.sources

    def _packages_above(self, module: str) -> Iterator[Node]:
        for name in _with_parents(module)[1:]:
            if name in self.by_name:
                yield Node(self.by_name[name], passing=True)

    def module(self, file: Path, module: str) -> Iterator[Node]:
        found = self._find(file, module)
        if found is not None:
            yield Node(found[1])
            yield from self._packages_above(found[0])

    def main_of(self, package: str) -> Iterator[Node]:
        main = self.by_name.get(f"{package}.__main__")
        if main is not None:
            yield Node(main)

    def _origin(self, file: Path, target: From) -> tuple[str, Path, From] | None:
        """The package, its file and the import by which it only passes on this name."""
        found = self._find(file, self.absolute(file, target))
        if found is None or not _is_package(found[1]):
            return None
        origin = self.sources[found[1]].bound.get(target.name or "")
        return (*found, origin) if origin else None

    def imported(self, file: Path, target: From, depth: int = 9) -> Iterator[Node]:
        """A name that a package only passes on leads to the module it comes from, not to
        everything the package imports. ``depth`` ends a circle of packages."""
        module = self.absolute(file, target)
        inner = f"{module}.{target.name}"
        if inner in self.by_name:
            yield from self.module(file, inner)
            return
        passed_on = self._origin(file, target) if depth else None
        if passed_on is None:
            yield from self.module(file, module)
            return
        package, path, origin = passed_on
        yield Node(path, passing=True)
        yield from self._packages_above(package)
        yield from self.imported(path, origin, depth - 1)


def _with_parents(module: str) -> list[str]:
    parts = module.split(".")
    return [".".join(parts[:size]) for size in range(len(parts), 0, -1)]
