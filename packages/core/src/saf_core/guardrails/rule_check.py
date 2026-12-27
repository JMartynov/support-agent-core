"""Load-time check of the tenant's regular expressions (issue #58).

Refused are patterns that do not compile and patterns with a *nested unbounded repeat*, such as
``(a+)+`` or ``(\\w+\\s*)*``: when everything else inside the outer repeat may be empty, a run of n
characters can be split in 2^n ways, so a short text can be enough to stall the search. That is
decided from the shape of the pattern alone: ``(?:\\w+\\s+)*`` has one way to split and passes. A
refused pattern may still be harmless where nothing after the repeat can fail, as in ``(a+)+`` at
the very end; it can always be written without the nesting.

Other slow patterns (``.*x.*y``, overlapping alternatives) cannot be told apart reliably here; the
time limit of ``text_rules`` stops them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from importlib import import_module
from typing import Any

# The standard library's own pattern parser. It is not a public interface: where it is missing or
# different, the check is skipped and the time limit alone protects the run.
try:
    _parser: Any = import_module("re._parser")
    _codes: Any = import_module("re._constants")
    _REPEATS = (_codes.MAX_REPEAT, _codes.MIN_REPEAT)
except (ImportError, AttributeError):  # pragma: no cover - other Python implementation
    _parser = None

Node = tuple[Any, Any]


def _inner_sequences() -> dict[Any, Callable[[Any], list[Any]]]:
    """Per kind of node: how to get the sequences directly inside it from its value."""
    repeats = (*_REPEATS, _codes.POSSESSIVE_REPEAT)
    looks = (_codes.ASSERT, _codes.ASSERT_NOT)
    return {
        **dict.fromkeys(repeats, lambda value: [value[2]]),
        **dict.fromkeys(looks, lambda value: [value[1]]),
        _codes.BRANCH: lambda value: value[1],
        _codes.SUBPATTERN: lambda value: [value[-1]],
        _codes.ATOMIC_GROUP: lambda value: [value],
        _codes.GROUPREF_EXISTS: lambda value: [o for o in value[1:] if o is not None],
    }


_INNER = _inner_sequences() if _parser else {}


def rule_problem(pattern: str) -> str | None:
    """Why the pattern is refused, or ``None``."""
    try:
        re.compile(pattern, re.I)
        nodes = list(_parser.parse(pattern, re.I)) if _parser else []
    except (re.error, OverflowError, RecursionError) as exc:
        return f"is not a valid regular expression ({type(exc).__name__})"
    if _explodes(nodes):
        return "has a nested unbounded repeat such as (a+)+; bound or remove one of the repeats"
    return None


def _explodes(nodes: Sequence[Node]) -> bool:
    return any(_unbounded(node) and _pumpable(list(node[1][2])) for node in nodes) or any(
        _explodes(inner) for node in nodes for inner in _children(node)
    )


def _unbounded(node: Node) -> bool:
    """A repeat without an upper limit that may give characters back (not ``++``)."""
    code, value = node
    return code in _REPEATS and value[1] == _codes.MAXREPEAT


def _pumpable(nodes: Sequence[Node]) -> bool:
    """The sequence can be exactly one unbounded repeat, everything beside it being empty."""
    return any(
        _pumps(node) and all(_may_be_empty(other) for other in nodes if other is not node)
        for node in nodes
    )


def _pumps(node: Node) -> bool:
    inside = (*_REPEATS, _codes.SUBPATTERN, _codes.BRANCH)
    return _unbounded(node) or (
        node[0] in inside and any(_pumpable(inner) for inner in _children(node))
    )


def _may_be_empty(node: Node) -> bool:
    """Anchors, look-arounds and back references count as not empty: they restrict the split."""
    code, value = node
    if code in _REPEATS or code == _codes.POSSESSIVE_REPEAT:
        return bool(value[0] == 0)
    if code in (_codes.SUBPATTERN, _codes.BRANCH):
        return any(all(_may_be_empty(n) for n in inner) for inner in _children(node))
    return False


def _children(node: Node) -> list[list[Node]]:
    """The sequences directly inside a node."""
    code, value = node
    return [list(inner) for inner in _INNER[code](value)] if code in _INNER else []
