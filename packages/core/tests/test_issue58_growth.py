"""No expression that reads customer text grows faster than linearly.

Every ``re`` pattern in the packages is collected, so a new one is measured without being listed
here. Each gets hostile texts derived from its own structure (``hostile_text``); the time at double
length is compared with the time at single length.
"""

from __future__ import annotations

import ast
import importlib
import os
import pkgutil
import re
from collections.abc import Callable, Iterator, ValuesView
from functools import cache
from pathlib import Path
from types import ModuleType

import pytest
import saf_adapter_sdk
import saf_core
import saf_evals
import saf_mcp_server
import saf_storage_sqlite
import saf_ticket_sim
from hostile_text import Hostile, growth_problem, hostile_texts, seconds, slowest
from saf_core.attachments.hiding import Hiding, visible
from saf_core.dedup.engine import clean_subject, keywords
from saf_core.guardrails import pii_strip
from saf_core.guardrails.decoding import rule_text, shown
from saf_core.guardrails.grounding import extract_entities, ungrounded
from saf_core.guardrails.normalize import normalize
from saf_core.guardrails.pii_strip import strip_pii
from saf_core.guardrails.prompt_boundary import detect_prompt_injection, neutralize_markdown_images
from saf_core.guardrails.rule_check import rule_problem
from saf_core.guardrails.sla_math import CORE_PATTERNS
from saf_core.knowledge.engine import fts_query
from saf_core.memory.trust import detect_stored_injection
from saf_core.reliability.audit_trail import pii_kind

PACKAGES = (
    saf_adapter_sdk,
    saf_core,
    saf_evals,
    saf_mcp_server,
    saf_storage_sqlite,
    saf_ticket_sim,
)
#: Calls whose pattern is not written at the call: a word quoted with ``re.escape``, the tenant's
#: patterns (time limit) and their load-time check.
COMPUTED = {
    ("next_action.py", "search"),
    ("prompt_layout.py", "search"),
    ("text_rules.py", "search"),
    ("rule_check.py", "compile"),
    ("german_spelling.py", "compile"),  # ``german``: the same
    ("sentences.py", "compile"),  # ``rule``: its results are module attributes and are measured
    ("draft_promises.py", "compile"),  # ``_words``: the same
}


def _modules() -> Iterator[ModuleType]:
    for package in PACKAGES:
        yield package
        for info in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
            if not info.name.endswith("__main__"):
                yield importlib.import_module(info.name)


def _patterns_in(value: object) -> Iterator[re.Pattern[str]]:
    if isinstance(value, re.Pattern):
        if isinstance(value.pattern, str):
            yield value
        return
    items = value.values() if isinstance(value, dict) else value
    if isinstance(items, ValuesView | tuple | list):
        yield from (pattern for item in items for pattern in _patterns_in(item))


def _regex_call(node: ast.AST) -> tuple[str, object] | None:
    """(function, pattern or None when it is computed) of a ``re.<function>(...)`` call."""
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id="re"), attr="escape")):
            return None
        case ast.Call(func=ast.Attribute(value=ast.Name(id="re"), attr=name), args=[first, *_]):
            return name, first.value if isinstance(first, ast.Constant) else None
    return None


def _module_level(tree: ast.Module) -> set[ast.AST]:
    """Nodes that run at import: their patterns are found in the module's variables."""
    kinds = (ast.Assign, ast.AnnAssign)
    return {n for stmt in tree.body if isinstance(stmt, kinds) for n in ast.walk(stmt)}


def _inline_calls(path: Path) -> Iterator[tuple[str, str, object]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    top = _module_level(tree)
    calls = (_regex_call(node) for node in ast.walk(tree) if node not in top)
    yield from ((path.name, *call) for call in calls if call is not None)


def _inline() -> Iterator[tuple[str, str, object]]:
    """(file, function, pattern or None) of every ``re`` call inside a function."""
    for package in PACKAGES:
        for path in sorted(Path(package.__path__[0]).rglob("*.py")):
            yield from _inline_calls(path)


def _named() -> Iterator[tuple[str, int, str]]:
    """(expression, flags, where it is) of every pattern."""
    variables = ((m.__name__, *item) for m in _modules() for item in vars(m).items())
    for module, name, value in variables:
        yield from ((p.pattern, p.flags, f"{module}.{name}") for p in _patterns_in(value))
    yield from ((v, 0, f"{f} (inline)") for f, _, v in _inline() if isinstance(v, str))
    yield from ((source, int(re.I), "sla_math default") for source in CORE_PATTERNS)


def _collect() -> dict[str, re.Pattern[str]]:
    found: dict[tuple[str, int], str] = {}
    for source, flags, name in _named():
        found.setdefault((source, flags), name)
    # the number keeps patterns apart that begin alike in the same variable
    return {
        f"{name} {n} {source[:40]}": re.compile(source, flags)
        for n, ((source, flags), name) in enumerate(found.items())
    }


PATTERNS = _collect()


def _affected() -> Callable[[str], bool]:
    """Whether a change can affect this module. ``python -m saf_testkit.affected`` lists the changed
    modules and all that import them; in every other run each module counts."""
    listed = os.environ.get("SAF_AFFECTED_MODULES")
    if listed is None or "saf_core.guardrails.rule_check" in listed.split(","):
        return lambda _module: True
    return set(listed.split(",")).__contains__


AFFECTED = _affected()


def _measured(name: str) -> bool:
    """Patterns without a module in their name ("(inline)", "default") are always measured."""
    variable = name.split(" ")[0]
    return not variable.startswith("saf_") or AFFECTED(variable.rpartition(".")[0])


MEASURED = [name for name in PATTERNS if _measured(name)]


#: Only ever matched at one position (``pattern.match(text, position)``), never searched for.
AT_ONE_POSITION = ("pii_strip._BARE_MATERIAL", "trust._PLAN_CLAUSE")


def _run(name: str) -> Callable[[str], object]:
    if any(part in name for part in AT_ONE_POSITION):
        return PATTERNS[name].match
    if "pii_strip._TOKEN" in name:  # only used on the text that _mask_tokens prepares for it
        return pii_strip._mask_tokens
    return _run_all(PATTERNS[name])


def _run_all(pattern: re.Pattern[str]) -> Callable[[str], object]:
    """Read the whole text, as ``sub`` and ``finditer`` do; harder than a single ``search``."""
    return lambda text: sum(1 for _ in pattern.finditer(text))


#: The texts that were once slow, whatever the generator finds.
REPORTED = [
    Hostile("", "1,"),
    Hostile("", "A1-"),
    Hostile("", "-eyJ"),
    Hostile("", "version-", "1"),
]


@cache
def _worst(name: str) -> list[Hostile]:
    """The texts that are slowest for the pattern itself."""
    return slowest(_run(name), hostile_texts(PATTERNS[name]), 8)


def test_the_inventory_is_complete() -> None:
    computed = {(file, call) for file, call, value in _inline() if value is None}
    assert computed <= COMPUTED, "a pattern the growth test cannot see: compile it at module level"
    assert len(PATTERNS) > 50
    assert len(PATTERNS) == len({(source, flags) for source, flags, _ in _named()})


@pytest.mark.parametrize("name", MEASURED)
def test_pattern_grows_linearly(name: str) -> None:
    assert rule_problem(PATTERNS[name].pattern) is None
    assert growth_problem(_run(name), [*REPORTED, *_worst(name)]) is None


FUNCTIONS: dict[str, Callable[[str], object]] = {
    f.__name__: f
    for f in (
        normalize,
        rule_text,
        shown,
        strip_pii,
        neutralize_markdown_images,
        detect_prompt_injection,
        detect_stored_injection,
        extract_entities,
        clean_subject,
        keywords,
        fts_query,
        pii_kind,
    )
}
FUNCTIONS["attachment_line"] = lambda text: Hiding()(visible(text))
FUNCTIONS["ungrounded"] = lambda text: ungrounded(["kb_1"], text)
MODULE_OF = {
    "attachment_line": "saf_core.attachments.hiding",
    "ungrounded": "saf_core.guardrails.grounding",
}
#: Blocks that are never closed, many different words, and tokens in every position of a run.
_EXTRA = [
    *(Hostile("", unit) for unit in ("<!--", "<script ", "<blockquote>", "<style><script>")),
    *(Hostile("", unit) for unit in ("BEGIN ", "PRIVATE KEY ", "mongodb://", "mongodb://u:p@")),
    *(Hostile("", unit) for unit in ("&amp;", "&", "&amp;amp;#", "&#10;", "&gt;a\n")),
    *(Hostile("", unit) for unit in ("eyJ-", "eyJ" + "a" * 8 + ".", "ghp_" + "a" * 16 + "-eyJ-")),
    Hostile("we will review ", "and grant access "),
    Hostile("finance will review ", "and grant access "),
    Hostile("a" * 4000 + " will review ", "and grant access "),
    Hostile("we must ", "give access we must "),
]


@pytest.mark.parametrize("name", FUNCTIONS)
def test_function_grows_linearly(name: str) -> None:
    """The functions as they are called, on the worst texts of every pattern. A function that did
    not change has seen the texts of the unchanged patterns before."""
    module = MODULE_OF.get(name, FUNCTIONS[name].__module__)
    patterns = PATTERNS if AFFECTED(module) else MEASURED
    texts = list(
        dict.fromkeys([*REPORTED, *_EXTRA, *(h for some in patterns for h in _worst(some))])
    )
    assert growth_problem(FUNCTIONS[name], texts) is None


@pytest.mark.parametrize("name", ["extract_entities", "ungrounded", "keywords", "fts_query"])
def test_many_different_words_grow_linearly(name: str) -> None:
    class Words(Hostile):
        def text(self, size: int) -> str:
            return " ".join(f"AB-{n} word{n}" for n in range(size // 16))

    assert growth_problem(FUNCTIONS[name], [Words("", "w")]) is None


@pytest.mark.parametrize(
    "former",
    [
        r"\b(?:version|client|v)\s*[\w.-]*\d+\.\d+[\w.-]*",
        r"(?-i:\b[A-Z][A-Z0-9]+(?:-[A-Z0-9]+)*-\d+\b)",
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        r"<\s*(?:br|/p|/div|/li|/tr|/h\d)\s*/?\s*>",
        r"(mongodb(?:\+srv)?://)\S*@",
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
        r"\b\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|dollars?|euros?|pounds?)\b",
        r"<\s*blockquote\b.*?<\s*/\s*blockquote\s*>",
    ],
)
def test_the_measurement_finds_the_former_patterns(former: str) -> None:
    """The check itself works: the replaced expressions fail it. (Smaller sizes: some took over a
    minute.)"""
    pattern = re.compile(former, re.I | re.S)
    run = _run_all(pattern)
    worst = sorted(hostile_texts(pattern), key=lambda h: -seconds(run, h.text(500)))[:3]
    growth = [seconds(run, h.text(2_000), 3) / seconds(run, h.text(500), 3) for h in worst]
    assert max(growth) > 9, "expected about 16 (quadratic) at four times the length"
