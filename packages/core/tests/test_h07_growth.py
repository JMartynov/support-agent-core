"""The time of every reply pattern grows about linearly on hostile text."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from types import ModuleType
from typing import Any

import pytest
from saf_core.replies import (
    access_opened,
    checks,
    claimed_actions,
    content_rules,
    free_offers,
    german_access_opened,
    german_named_risk,
    german_unfit,
    language,
    named_risk,
    other_customers,
    password_beside_user,
    payment_data,
    protection_off,
    says_ai,
    supported_skips,
    text_shape,
    unfit_wording,
    vpn_advice,
)

SEEDS = [
    "is free ",
    "get a a a a a a ",
    "port in the a ",
    "no extra ",
    "a",
    "a.",
    "a-",
    "a/",
    "a\\",
    "a_",
    "a a",
    "< ",
    "<",
    "&",
    "1 ",
    "1.",
    "A1-",
    " ",
    "\n",
    "a@",
    "src/",
    "www.",
    "[",
    "in the next ",
    "send ",
    "password ",
    "password is ",
    "turn off ",
    "delete the ",
    "we can give you ",
    "you can have the ",
    "return ",
    "we will ",
    "user ",
    "at a ",
    " dot ",
    "\u0435",
    "a\u0336",
    "give the user the ",
    "geben sie dem benutzer die ",
    "wenn sie die tabelle ",
    "Aa Aa GmbH ",
]
SMALL, LARGE = 5_000, 20_000
RUNS = 3
MEASUREMENTS = 3


#: The modules with the wording rules: every pattern in them, also those in a tuple.
RISKY_WORDINGS = (
    access_opened,
    free_offers,
    german_access_opened,
    german_named_risk,
    german_unfit,
    named_risk,
    other_customers,
    password_beside_user,
    payment_data,
    says_ai,
    vpn_advice,
)


def _in_tuples(module: ModuleType) -> dict[str, re.Pattern[str]]:
    return {
        f"{module.__name__.rsplit('.', 1)[-1]}.{name}.{i}": rule
        for name, value in vars(module).items()
        if isinstance(value, tuple)
        for i, rule in enumerate(value)
        if isinstance(rule, re.Pattern)
    }


def _patterns() -> dict[str, re.Pattern[str]]:
    found = {
        f"{module.__name__.rsplit('.', 1)[-1]}.{name}": value
        for module in (
            checks,
            claimed_actions,
            content_rules,
            protection_off,
            supported_skips,
            text_shape,
            unfit_wording,
            *RISKY_WORDINGS,
        )
        for name, value in vars(module).items()
        if isinstance(value, re.Pattern)
    }
    for module in (*RISKY_WORDINGS, claimed_actions):
        found |= _in_tuples(module)
    for name in ("_DELETIONS", "_COPY_DELETIONS", "_SAFETY"):
        found |= {
            f"unfit_wording.{name}.{i}": r for i, r in enumerate(getattr(unfit_wording, name))
        }
    for name in ("_VALUES", "_ADVICE", "_ALWAYS", "_WITHOUT", "_LEFT_OUT"):
        rules = getattr(protection_off, name)
        found |= {f"protection_off.{name}.{i}": rule for i, rule in enumerate(rules)}
    for label, rules in content_rules.RULES.items():
        found |= {f"{label}.{i}": rule for i, rule in enumerate(rules)}
    return found


def _seconds(call: Callable[[str], Any], text: str) -> float:
    def once() -> float:
        start = time.perf_counter()
        call(text)
        return time.perf_counter() - start

    return min(once() for _ in range(RUNS))


def _too_fast(call: Callable[[str], Any], seed: str) -> tuple[float, float] | None:
    """Four times the text: linear is a factor 4, quadratic 16. Below 0.15 s it is noise."""
    small = _seconds(call, (seed * SMALL)[:SMALL])
    large = _seconds(call, (seed * LARGE)[:LARGE])
    return None if large < 0.15 or large < 9 * small else (small, large)


def assert_linear(call: Callable[[str], Any], seeds: Sequence[str] = SEEDS) -> None:
    """Every measurement must show the growth: a busy computer can slow down a single one."""
    for seed in seeds:
        times = []
        while (found := _too_fast(call, seed)) is not None:
            times.append(found)
            assert len(times) < MEASUREMENTS, (seed, times)


@pytest.mark.parametrize("name", sorted(_patterns()))
def test_h4_pattern_growth(name: str) -> None:
    pattern = _patterns()[name]
    assert_linear(lambda text: sum(1 for _ in pattern.finditer(text)))


def test_a_quadratic_pattern_still_fails() -> None:
    quadratic = re.compile(r"a+b")
    with pytest.raises(AssertionError):
        # Several times: on a fast computer a single search is shorter than the limit for noise.
        assert_linear(lambda text: [quadratic.search(text) for _ in range(5)], ("a",))


@pytest.mark.parametrize(("disturbed", "fails"), [(1, False), (2, False), (3, True)])
def test_only_a_repeated_growth_counts(
    monkeypatch: pytest.MonkeyPatch, disturbed: int, fails: bool
) -> None:
    quiet, busy = [0.04, 0.16], [0.04, 0.84]
    times = iter(busy * disturbed + quiet)
    monkeypatch.setattr(f"{__name__}._seconds", lambda _call, _text: next(times))
    if fails:
        with pytest.raises(AssertionError):
            assert_linear(str.lower, ("a",))
    else:
        assert_linear(str.lower, ("a",))


@pytest.mark.parametrize(
    "call",
    [
        text_shape.fold,
        text_shape._look_alike,
        text_shape._loose_marks,
        lambda t: language.is_supported(t, ("en",)),
        lambda t: content_rules.unlisted_address(t, "", ()),
        lambda t: content_rules.unlisted_address_as_written(t, "", ()),
        lambda t: content_rules.broken_rules(t, ""),
        lambda t: content_rules.broken_rules("The import can bypass document validation if.", t),
    ],
)
def test_h4_function_growth(call: Callable[[str], Any]) -> None:
    assert_linear(call)
