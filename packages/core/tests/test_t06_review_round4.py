"""T-06 review round 4: regression tests (one section per finding)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from core_testkit import Harness, rule_based, ticket
from saf_adapter_sdk import (
    AdapterError,
    AuthError,
    SilentWriteFailureError,
    TransientNetworkError,
    ValidationAdapterError,
)
from saf_core.guardrails import grounding
from saf_core.models import DraftReplyProposal

CASE = ticket("t_one", "SRV lookup fails", "querySrv ENOTFOUND when connecting.")


def _harness(tmp_path: Path, error: AdapterError, *, write_first: bool) -> Harness:
    """``add_internal_note`` raises ``error``; with ``write_first`` the note is stored before."""
    h = Harness(tmp_path, [CASE], llm=rule_based())
    original = h.adapter.add_internal_note

    async def failing(*args: Any) -> Any:
        if write_first:
            await original(*args)
        raise error

    h.adapter.add_internal_note = failing  # type: ignore[method-assign,assignment]
    return h


def _ledger(h: Harness) -> str:
    return str(h.rows("SELECT status FROM execution_ledger")[0]["status"])


# 1 -------------------------------------------- errors after the POST are unknown outcomes
@pytest.mark.parametrize(
    "error", [SilentWriteFailureError("read-back failed"), TransientNetworkError("reset")]
)
def test_error_after_send_without_a_note_is_ambiguous(tmp_path: Path, error: AdapterError) -> None:
    h = _harness(tmp_path, error, write_first=False)
    out = h.run("t_one")
    assert (out.outcome, out.error_code) == ("AMBIGUOUS", "WRITE_OUTCOME_UNKNOWN")
    assert _ledger(h) == "AMBIGUOUS"


def test_error_after_send_with_a_stored_note_reconciles(tmp_path: Path) -> None:
    h = _harness(tmp_path, SilentWriteFailureError("read-back failed"), write_first=True)
    out = h.run("t_one")
    assert out.outcome == "SUCCEEDED" and len(h.notes("t_one")) == 1
    assert _ledger(h) == "SUCCEEDED"


@pytest.mark.parametrize("error", [ValidationAdapterError("bad body"), AuthError("401")])
def test_error_before_send_stays_failed(tmp_path: Path, error: AdapterError) -> None:
    h = _harness(tmp_path, error, write_first=False)
    out = h.run("t_one")
    assert out.outcome == "FAILED" and _ledger(h) == "FAILED"


# 2 -------------------------------------------- the standard-name allowlist is bounded
@pytest.mark.parametrize("invented", ["CP-2231", "RFC-77812", "AES-9999", "ISO-99999", "RSA-1"])
def test_invented_ids_shaped_like_standards_are_ungrounded(invented: str) -> None:
    draft = DraftReplyProposal.model_validate({"kind": "draft", "text": f"See {invented}."})
    assert grounding.verify(draft, "unrelated evidence").ungrounded_entities == [invented]


def test_real_standard_names_still_pass() -> None:
    text = "UTF-8, SHA-256, ISO-8601, CP-1252, WINDOWS-1252, AES-256, RSA-2048, RFC-3339."
    draft = DraftReplyProposal.model_validate({"kind": "draft", "text": text})
    assert grounding.verify(draft, "unrelated evidence").passed
