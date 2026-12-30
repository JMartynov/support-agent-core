"""Adapter API 2.5: a write that was certainly not sent (CONF-30), and a change between two pages
of ``pull_changes`` (CONF-31)."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from saf_adapter_sdk import TransientNetworkError, WriteNotSentError, WriteTimeoutUnknownOutcome
from saf_adapter_sdk.conformance import run_check
from saf_adapter_sdk.fake_adapter import create_fake_adapter
from saf_adapter_sdk.fake_replies import create_fake_reply_adapter
from test_sdk_contract import target

NOT_SENT = {"fault_injection": ["write_not_sent"]}


@pytest.mark.parametrize("factory", [create_fake_adapter, create_fake_reply_adapter])
def test_a_write_without_a_connection_is_not_sent(factory: object) -> None:
    right = replace(target(), factory=factory, not_sent_config=NOT_SENT, reply_ticket_id="t1")  # type: ignore[arg-type]
    result = asyncio.run(run_check("CONF-30", right))
    assert (result.status, result.detail) == ("passed", "")


def test_an_adapter_without_the_error_passes_and_the_report_says_so() -> None:
    result = asyncio.run(run_check("CONF-30", target()))
    assert result.status == "passed" and "not checked" in result.detail


def test_a_change_between_two_pages_loses_nothing() -> None:
    right = replace(target(), changes_config={})
    result = asyncio.run(run_check("CONF-31", right))
    assert (result.status, result.detail) == ("passed", "")


def test_without_a_config_with_two_pages_the_report_says_so() -> None:
    result = asyncio.run(run_check("CONF-31", target()))
    assert result.status == "passed" and "not checked" in result.detail


def test_an_older_core_sees_a_network_error_and_an_unclear_outcome_is_never_one() -> None:
    assert issubclass(WriteNotSentError, TransientNetworkError)
    assert not issubclass(WriteTimeoutUnknownOutcome, TransientNetworkError)
