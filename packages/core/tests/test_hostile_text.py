"""The check that every growth test trusts: it must object to a slow search, and only to that one.
The time is calculated, so a busy computer changes nothing."""

from __future__ import annotations

from collections.abc import Callable

import hostile_text
import pytest
from hostile_text import MEASUREMENTS, SIZE, Hostile, growth_problem

TEXTS = [Hostile("", "a"), Hostile("", "b")]


def _took(monkeypatch: pytest.MonkeyPatch, duration: Callable[[str], float]) -> str | None:
    def seconds(run: object, text: str, times: int = 1) -> float:
        return duration(text)

    monkeypatch.setattr(hostile_text, "seconds", seconds)
    return growth_problem(len, TEXTS)


def test_linear_is_no_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _took(monkeypatch, lambda text: len(text) * 4e-6) is None


def test_quadratic_is_a_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    problem = _took(monkeypatch, lambda text: (len(text) / SIZE) ** 2 * 0.1)
    assert problem is not None and str(2 * SIZE) in problem


def test_one_slow_text_among_others_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    def duration(text: str) -> float:
        return (len(text) / SIZE) ** 2 * 0.1 if text.startswith("b") else len(text) * 1e-7

    problem = _took(monkeypatch, duration)
    assert problem is not None and "'b'" in problem


def test_too_slow_for_a_short_text_is_a_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    problem = _took(monkeypatch, lambda text: 3.0)
    assert problem is not None and "for only" in problem


def test_growth_that_nobody_would_notice_is_no_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _took(monkeypatch, lambda text: (len(text) / SIZE) ** 2 * 0.005) is None


def test_one_disturbed_measurement_is_no_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    doubled = 0

    def duration(text: str) -> float:
        nonlocal doubled
        if len(text) < 2 * SIZE:
            return len(text) * 4e-6
        doubled += 1
        return 0.1 if doubled % MEASUREMENTS == 0 else 1.0

    assert _took(monkeypatch, duration) is None
