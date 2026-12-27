"""What one Python file imports, names and offers, read with ``ast`` and never imported."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property

#: Walks over the modules of a package, so it can reach every module of the packages it names.
_WALKS = {"walk_packages", "iter_modules"}
#: Reads a folder without naming its files.
_LISTS = {"iterdir", "listdir", "scandir", "walk", "glob", "rglob"}
_ALL_FILES = re.compile(r"\*\.py$")
_PATH_PARTS = re.compile(r"[/\\\s]+")
_FIXTURE_NAME = re.compile(r"name=['\"](\w+)")
_WITH_BODY = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class From:
    """``from module import name``, or ``import module`` without a name."""

    module: str
    level: int = 0
    name: str | None = None


def _parts(texts: Iterable[str]) -> set[str]:
    return {part for text in texts for part in _PATH_PARTS.split(text) if part}


@dataclass
class Source:
    imports: list[From] = field(default_factory=list)
    #: name -> import, of the ``from`` imports at module level
    bound: dict[str, From] = field(default_factory=dict)
    strings: list[str] = field(default_factory=list)
    #: every name and attribute that is used
    used: set[str] = field(default_factory=set)
    #: names of arguments: a test asks for a fixture in this way (or by a string)
    arguments: set[str] = field(default_factory=set)
    #: of a conftest: its fixtures, and whether something in it works for every test
    fixtures: set[str] = field(default_factory=set)
    for_all: bool = False

    @cached_property
    def walks(self) -> bool:
        return bool(self.used & _WALKS)

    @cached_property
    def scans(self) -> bool:
        """Reads Python files by a pattern, so any of them can change its result."""
        return self.lists and any(_ALL_FILES.search(text) for text in self.strings)

    @cached_property
    def lists(self) -> bool:
        return bool(self.used & _LISTS)

    @cached_property
    def segments(self) -> set[str]:
        """The parts of everything in the strings that can be a path."""
        return _parts(self.strings)

    @cached_property
    def paths(self) -> set[str]:
        """The same without the strings that hold a sentence."""
        return _parts(text for text in self.strings if not re.search(r"\s", text.strip()))


class _Reader(ast.NodeVisitor):
    def __init__(self) -> None:
        self.source = Source()

    def visit(self, node: ast.AST) -> None:
        if isinstance(node, _WITH_BODY) and ast.get_docstring(node, clean=False) is not None:
            node.body = node.body[1:]
        super().visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        self.source.imports += [From(alias.name) for alias in node.names]

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.source.imports += _names(node).values()

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            self.source.strings.append(node.value)

    def visit_Name(self, node: ast.Name) -> None:
        self.source.used.add(node.id)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self.source.used.add(node.attr)
        self.generic_visit(node)

    def visit_arg(self, node: ast.arg) -> None:
        self.source.arguments.add(node.arg)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """A fixture has its own name or the one given to the decorator."""
        decorators = " ".join(ast.unparse(decorator) for decorator in node.decorator_list)
        if "fixture" in decorators:
            self.source.fixtures |= {node.name, *_FIXTURE_NAME.findall(decorators)}
        self.source.for_all |= node.name.startswith("pytest_") or "autouse" in decorators
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef


def _names(node: ast.ImportFrom) -> dict[str, From]:
    module, level = node.module or "", node.level
    return {alias.asname or alias.name: From(module, level, alias.name) for alias in node.names}


def read_source(text: str) -> Source:
    tree, reader = ast.parse(text), _Reader()
    reader.visit(tree)
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom):
            reader.source.bound |= _names(statement)
    return reader.source
