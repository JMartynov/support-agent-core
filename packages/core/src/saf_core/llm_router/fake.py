"""Deterministic responder for ``FakeLLMClient`` in end-to-end runs (NFR-06-01).

It answers from the structured ``hints`` of the request (the topic guessed from configured
keywords, the knowledge ids the gateway returned), never from a network model. Tests that need a
"hacked" or invalid answer script ``FakeLLMClient`` directly instead.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from .router import FakeLLMClient, LLMRequest


def _triage(hints: dict[str, Any]) -> dict[str, Any]:
    stop = set(hints.get("stop_topics") or [])
    allowed = [t for t in hints.get("allowed_topics") or [] if t not in stop]
    fallback = "general" if "general" in allowed else (allowed or ["general"])[0]
    topic = hints.get("guessed_topic") or fallback
    return {"kind": "triage", "topic": topic, "needs_handoff": bool(hints.get("escalated"))}


def _draft(hints: dict[str, Any], invented: Sequence[str] = ()) -> dict[str, Any]:
    kb_ids = list(hints.get("kb_ids") or [])[:1]
    text = (
        "Suggested next steps for staff: follow the cited knowledge article and ask for any "
        "missing details in one message."
        if kb_ids
        else "No approved article matches; ask the customer for the missing details in one message."
    )
    if invented:  # simulated hallucination: ids that appear in no evidence
        text += " Also check " + " and ".join(invented) + "."
    return {"kind": "draft", "text": text, "cited_kb_ids": kb_ids, "cited_template_ids": []}


def _handoff(hints: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "handoff",
        "symptom": str(hints.get("subject") or "See ticket"),
        "ruled_out": list(hints.get("ruled_out") or [])[:5],
        "facts": list(hints.get("facts") or [])[:8],
        "question_for_l2": "Please confirm the root cause and the next diagnostic step.",
    }


def rule_based_responder(request: LLMRequest) -> str:
    return _respond(request, {})


def _respond(request: LLMRequest, invent: Mapping[str, Sequence[str]]) -> str:
    hints = dict(request.hints)
    if request.purpose == "draft":
        return json.dumps(_draft(hints, invent.get(str(hints.get("ticket_id")), ())))
    builders = {"triage": _triage, "handoff": _handoff}
    builder = builders.get(request.purpose)
    payload = builder(hints) if builder else {"tool_calls": []}
    return json.dumps(payload)


def rule_based_fake_llm(invent: Mapping[str, Sequence[str]] | None = None) -> FakeLLMClient:
    """Deterministic fake model. ``invent`` maps a ticket id to ids the drafts for that ticket
    will make up on every attempt, to exercise the grounding verifier end to end."""
    table = dict(invent or {})
    return FakeLLMClient(lambda request: _respond(request, table), model_id="fake-rule-based")
