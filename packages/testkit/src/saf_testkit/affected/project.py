"""One repository: its files, its Python modules and its settings."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Any

from .changes import files

#: Not every ``src``: a sample project below ``tests`` has one, too.
_SOURCES = re.compile(r"((?:packages/[^/]+/)?src)/")


def _table(data: dict[str, Any], *keys: str) -> dict[str, Any]:
    for key in keys:
        value = data.get(key)
        data = value if isinstance(value, dict) else {}
    return data


def _read(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


@dataclass
class Project:
    root: Path
    title: str
    files: list[str]
    always: list[str]
    everything: list[str]
    test_roots: list[str]
    python_path: list[str]
    #: test file -> the only files that its cases depend on, whatever its source seems to read
    only: dict[str, list[str]] = field(default_factory=dict)
    #: distribution, command and entry-point names, with the modules they stand for
    names: dict[str, set[str]] = field(default_factory=dict)
    siblings: list[Path] = field(default_factory=list)
    missing: str | None = None  # a checkout that is named but not there

    def tests(self) -> list[str]:
        return [f for f in self.files if self.is_test(f)]

    def is_test(self, path: str) -> bool:
        return self.in_test_folder(path) and fnmatch(PurePosixPath(path).name, "test_*.py")

    def in_test_folder(self, path: str) -> bool:
        return any(root in (".", "") or path.startswith(f"{root}/") for root in self.test_roots)

    def modules(self) -> dict[str, str]:
        """Dotted name -> file, for the packages below ``src`` and the folders on the path."""
        found: dict[str, str] = {}
        for path in self.files:
            if path.endswith(".py"):
                found.update({name: path for name in self._names_of(path) if name not in found})
        return found

    def source_folders(self) -> list[Path]:
        """The folders that hold the packages of this checkout."""
        ours = (_SOURCES.match(f) for f in self.files if f.endswith(".py"))
        found = {match.group(1) for match in ours if match}
        return [self.root / folder for folder in sorted(found)]

    def _names_of(self, path: str) -> list[str]:
        folders = ["", *(f"{p.strip('./')}/" for p in self.python_path if p.strip("./"))]
        if "src/" in path:
            folders = [path[: path.index("src/") + 4]]
        inside = [path[len(f) :] for f in folders if path.startswith(f)]
        return [p.removesuffix(".py").removesuffix("/__init__").replace("/", ".") for p in inside]


def _module(target: object) -> str:
    return str(target).split(":")[0].strip()


def _entries(settings: dict[str, Any]) -> list[tuple[str, str]]:
    """(name, module) of the commands and entry points; a group stands for all its entries."""
    project = _table(settings, "project")
    pairs = [(name, _module(target)) for name, target in _table(project, "scripts").items()]
    for group, entries in _table(project, "entry-points").items():
        for name, target in entries.items():
            pairs += [(group, _module(target)), (name, _module(target))]
    return pairs


def _packages(folder: str, listed: list[str]) -> set[str]:
    source = f"{folder}src/"
    names = {path[len(source) :].split("/")[0] for path in listed if path.startswith(source)}
    return {name for name in names if "." not in name}


def _add_names(project: Project) -> None:
    """The names under which other code can start or load the packages of this repository."""
    for path in (f for f in project.files if PurePosixPath(f).name == "pyproject.toml"):
        settings = _read(project.root / path)
        for name, module in _entries(settings):
            project.names.setdefault(name, set()).add(module)
        title = str(_table(settings, "project").get("name", ""))
        packages = _packages(path.removesuffix("pyproject.toml"), project.files)
        project.names.setdefault(title, set()).update(packages)


def _checkout(folder: Path) -> Path | None:
    above = (p for p in (folder, *folder.parents) if (p / ".git").exists())
    return next(above, None) if folder.exists() else None


def _add_siblings(project: Project, settings: dict[str, Any]) -> None:
    """The checkouts of other repositories that ``[tool.uv.sources]`` names by path."""
    sources = _table(settings, "tool", "uv", "sources").values()
    for path in [str(s["path"]) for s in sources if isinstance(s, dict) and "path" in s]:
        top = _checkout((project.root / path).resolve())
        if top is None:
            project.missing = path
        elif top not in (project.root, *project.siblings):
            project.siblings.append(top)


def load(root: Path) -> Project:
    settings = _read(root / "pyproject.toml") if (root / "pyproject.toml").is_file() else {}
    own = _table(settings, "tool", "saf-affected")
    pytest = _table(settings, "tool", "pytest", "ini_options")
    project = Project(
        root=root,
        title=str(_table(settings, "project").get("name", root.name)),
        files=files(root),
        always=list(own.get("always", [])),
        everything=list(own.get("everything", [])),
        test_roots=[str(p).strip("/") for p in pytest.get("testpaths", ["tests"])],
        python_path=list(pytest.get("pythonpath", [])),
        only={test: list(paths) for test, paths in _table(own, "only").items()},
    )
    _add_names(project)
    _add_siblings(project, settings)
    return project
