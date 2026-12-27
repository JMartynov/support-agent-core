"""T-06 review round 5: regression tests (one section per finding)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import yaml
from core_testkit import Harness, rule_based, settings, ticket
from saf_adapter_sdk import AdapterError, RateLimitError, SilentWriteFailureError
from saf_core.config import load_config, load_core_settings
from saf_core.fsm.context import RunContext
from saf_core.fsm.note import _proposal_lines
from saf_core.guardrails import grounding
from saf_core.guardrails.pii_strip import strip_pii
from saf_core.models import DraftReplyProposal, HandoffCard

CASE = ticket("t_one", "SRV lookup fails", "querySrv ENOTFOUND when connecting.")


# 1 ---------------------------------------------- post-send errors reconcile, whatever the cause
def _post_send_failure(tmp_path: Path, *, stored: bool) -> Harness:
    h = Harness(tmp_path, [CASE], llm=rule_based())
    original = h.adapter.add_internal_note

    async def read_back_throttled(*args: Any) -> Any:
        if stored:
            await original(*args)
        try:
            raise RateLimitError(1.0)
        except AdapterError as exc:  # what a phase-aware adapter raises after its POST
            raise SilentWriteFailureError("note sent but not confirmed") from exc

    h.adapter.add_internal_note = read_back_throttled  # type: ignore[method-assign,assignment]
    return h


def test_read_back_429_after_post_reconciles_to_the_stored_note(tmp_path: Path) -> None:
    h = _post_send_failure(tmp_path, stored=True)
    out = h.run("t_one")
    assert out.outcome == "SUCCEEDED" and len(h.notes("t_one")) == 1


def test_read_back_429_after_post_without_a_note_is_ambiguous(tmp_path: Path) -> None:
    out = _post_send_failure(tmp_path, stored=False).run("t_one")
    assert (out.outcome, out.error_code) == ("AMBIGUOUS", "WRITE_OUTCOME_UNKNOWN")


# 2 ---------------------------------------------- every amount form is a hard entity
@pytest.mark.parametrize(
    "amount", ["USD 450", "450 dollars", "450 eur", "EUR 1,200.50", "$450", "450 EUR", "£12"]
)
def test_amount_forms_are_hard_entities(amount: str) -> None:
    draft = DraftReplyProposal.model_validate({"kind": "draft", "text": f"We refund {amount}."})
    verdict = grounding.verify(draft, "no amounts here")
    assert verdict.ungrounded_entities == [amount]
    assert grounding.entity_kind(amount) == "amount"


# 3 ---------------------------------------------- a configured kill-switch file fails closed
@pytest.mark.parametrize("content", ["", "tenants:\n", "tenants:\n  other: {ai_enabled: true}\n"])
def test_kill_switch_file_without_default_turns_ai_off(tmp_path: Path, content: str) -> None:
    (tmp_path / "kill.yaml").write_text(content, encoding="utf-8")
    (tmp_path / "saf.yaml").write_text(
        yaml.safe_dump({"core": {"kill_switch_file": "kill.yaml"}}), encoding="utf-8"
    )
    core = load_core_settings(load_config(tmp_path / "saf.yaml", env={}))
    assert not core.kill_switch.ai_enabled("tenant_test")
    if "other" in content:
        assert core.kill_switch.ai_enabled("other")


# 4 ---------------------------------------------- pasted credentials always go to a human
def test_pasted_credential_pauses_even_for_a_low_risk_topic(tmp_path: Path) -> None:
    uri = "mongodb+srv://" + "FAKE_user:" + "FAKE_pass" + "@cluster0.example.test"
    text = f"{uri} fails: querySrv ENOTFOUND on our Atlas cluster."
    core = settings(
        policy={
            "topics": {"connectivity": {"risk": "LOW"}},
            "topic_keywords": {"connectivity": ["querysrv", "atlas"]},
        }
    )
    h = Harness(tmp_path, [ticket("t_cred", "Cannot connect", text)], llm=rule_based(), core=core)
    out = h.run("t_cred")
    assert out.decision is not None and out.decision.action == "HITL_PAUSE"
    assert "credential_pasted" in out.decision.reasons
    assert "FAKE_pass" not in h.notes("t_cred")[0]


def test_credential_kinds_are_configurable(tmp_path: Path) -> None:
    uri = "mongodb://" + "FAKE_user:" + "FAKE_pass" + "@db.example.test"
    core = settings(credential_redaction_kinds=())
    h = Harness(tmp_path, [ticket("t_c", "Cannot connect", uri)], llm=rule_based(), core=core)
    out = h.run("t_c")
    assert out.decision is not None and "credential_pasted" not in out.decision.reasons


# 5 ---------------------------------------------- handoff images and bare key blocks
def test_handoff_card_images_are_neutralised() -> None:
    card = HandoffCard.model_validate(
        {
            "kind": "handoff",
            "symptom": "See ![chart](https://evil.example.test/x.png) for the crash.",
            "ruled_out": [],
            "facts": [],
            "question_for_l2": "Why?",
        }
    )
    ctx = cast(RunContext, SimpleNamespace(draft=None, handoff=card))
    rendered = "\n".join(_proposal_lines(ctx))
    assert "evil.example.test" not in rendered and "[image removed" in rendered


def test_bare_private_key_block_is_masked_completely() -> None:
    lines = ["MIIEvQIBADANBgkqhkiG9w0BAQEFAASC" + "abcd" * 8, "QWERTYuiop1234567890", "ab=="]
    key = "BEGIN RSA " + "PRIVATE KEY\n" + "\n".join(lines) + "\nEND RSA PRIVATE KEY"
    masked = strip_pii(f"my key: {key}\nthanks").text
    assert masked == "my key: [REDACTED:PRIVATE_KEY]\nthanks"
    assert not any(part in masked for part in lines)
