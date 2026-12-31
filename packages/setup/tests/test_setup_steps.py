"""A step runs only if its precondition is met, and counts only if its result is right."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from saf_adapter_sdk.setup import Finding
from saf_setup import steps
from saf_setup.steps import SetupError, Step


def step(log: list[str], *, ready: bool = True, right: bool = True) -> Step:
    return Step("copy", "Copied.", lambda: ready, lambda: log.append("work"), lambda: right)


def test_a_step_without_its_precondition_does_nothing() -> None:
    log: list[str] = []

    with pytest.raises(SetupError, match="was not started") as stopped:
        step(log, ready=False).run(log.append)

    assert log == []
    assert "setup" in stopped.value.next_step


def test_a_wrong_result_is_not_called_done() -> None:
    log: list[str] = []

    with pytest.raises(SetupError, match="did not have the expected result"):
        step(log, right=False).run(log.append)

    assert log == ["work"]


def test_a_right_result_is_said() -> None:
    log: list[str] = []

    step(log).run(log.append)

    assert log == ["work", "  ok  Copied."]


@pytest.mark.parametrize("level", ["problem", "warning"])
def test_no_finding_without_a_next_step(level: str) -> None:
    with pytest.raises(ValueError, match="next"):
        Finding(level, "broken", "It is broken.")  # type: ignore[arg-type]


def test_every_stop_names_the_next_step() -> None:
    calls = [
        node
        for file in Path(steps.__file__).parent.glob("*.py")
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "SetupError"
    ]
    assert len(calls) > 8
    assert all(len(call.args) == 2 for call in calls)
