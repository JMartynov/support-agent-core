"""Adapter API 1.4: an adapter names the variables of its sending keys (core #112)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest
from saf_adapter_sdk import SendingKeyVariables
from saf_adapter_sdk.conformance import ConformanceTarget, run_check
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_adapter_sdk.fake_extras import FakeFullAdapter
from saf_adapter_sdk.fake_replies import FakeReplyAdapter


def _run(adapter: type[FakeAdapter]) -> tuple[str, str]:
    def factory(config: Mapping[str, Any]) -> Any:
        return adapter()

    target = ConformanceTarget(factory=factory, config={}, ticket_id="t1")
    result = asyncio.run(run_check("CONF-27", target))
    return result.status, result.detail


@pytest.mark.parametrize("adapter", [FakeAdapter, FakeReplyAdapter, FakeFullAdapter])
def test_the_fakes_name_their_keys(adapter: type[FakeAdapter]) -> None:
    assert _run(adapter) == ("passed", "")


def test_an_adapter_that_only_reads_needs_nothing_new() -> None:
    assert not isinstance(FakeAdapter(), SendingKeyVariables)


class _RepliesWithoutNames(FakeReplyAdapter):
    sending_key_variables = None  # type: ignore[assignment]


class _OnlyChangesFields(FakeFullAdapter):
    send_customer_reply = None  # type: ignore[assignment]

    def sending_key_variables(self) -> tuple[str, ...]:
        return ()


class _SwitchedOff(FakeReplyAdapter):
    """Replies are off, but the key can be there."""

    async def get_capabilities(self) -> Any:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"supports_customer_replies": False})

    def sending_key_variables(self) -> tuple[str, ...]:
        return ()


@pytest.mark.parametrize("adapter", [_RepliesWithoutNames, _OnlyChangesFields, _SwitchedOff])
def test_an_adapter_that_acts_must_name_its_keys(adapter: type[FakeAdapter]) -> None:
    status, detail = _run(adapter)
    assert status == "failed" and "names no key variable" in detail


@pytest.mark.parametrize("wrong", [("FAKE_a_key_and_not_a_name",), ("",), "ONE_NAME", (7,)])
def test_a_wrong_answer_is_found_and_not_shown(wrong: Any) -> None:
    adapter = type("_Wrong", (FakeReplyAdapter,), {"sending_key_variables": lambda _self: wrong})
    status, detail = _run(adapter)
    assert status == "failed" and "no tuple of environment variable names" in detail
    assert "FAKE_" not in detail
