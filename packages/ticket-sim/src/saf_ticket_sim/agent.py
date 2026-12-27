"""``ticket-sim run --agent core``: drive the saf_core FSM through its public API (T-06 step 43).

First every seeded ticket is ingested once (dedup shadow only, no model, no write), so duplicate
and cluster detection does not depend on the order of the batch, as with a backlog import. Then
the tickets are processed in creation order and the same event is replayed to prove that no
second note is written (AC-06-03). The model is ``FakeLLMClient`` with the
rule-based responder unless ``--llm config`` selects the ``llm`` block of the agent config.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from saf_adapter_sdk import TicketSystemAdapter
from saf_core import AgentRunner, AuthContext, RunOutcome, TicketEvent
from saf_core.config import CoreSettings, load_config, load_core_settings
from saf_core.identity import CONFIG_IDENTITY
from saf_core.llm_router.fake import rule_based_fake_llm
from saf_core.llm_router.router import LLMClient, create_llm_client
from saf_storage_sqlite import Database

from .localdb import tenant_for
from .runner import CaseResult

_OUTCOMES = {"SUCCEEDED", "FAILED", "AMBIGUOUS", "STALE_CONTEXT_ABORT"}


@dataclass(frozen=True)
class AgentSetup:
    settings: CoreSettings
    acl_scopes: tuple[str, ...]
    client: LLMClient | None  # built from the ``llm`` block (--llm config); None = fake
    invent: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # case_id -> fake ids

    @property
    def llm_mode(self) -> str:
        """``fake`` (rule-based FakeLLMClient) or ``config`` (the configured model), recorded per
        case so evals can skip checks that only hold for the fake model."""
        return "fake" if self.client is None else "config"

    def llm(self, tickets: Mapping[str, str]) -> LLMClient:
        """The model for this run; case ids in ``fake_llm.invent_entities`` map to ticket ids."""
        if self.client is not None:
            return self.client
        by_ticket = {tickets[case]: ids for case, ids in self.invent.items() if case in tickets}
        return rule_based_fake_llm(by_ticket)


def load_agent(config_path: Path | None, llm_mode: str) -> AgentSetup:
    """Validate the agent config and build the LLM client (before anything is seeded).

    Raises ``AdapterConfigError`` / ``LLMError`` for a bad config, a missing key or a bad URL.
    """
    config = load_config(config_path, env={})
    settings = load_core_settings(config)
    scopes = tuple(str(s) for s in config.core.get("acl_scopes", []))
    fake = (config.model_extra or {}).get("fake_llm") or {}
    invent = {
        str(k): tuple(str(v) for v in vs) for k, vs in (fake.get("invent_entities") or {}).items()
    }
    client = create_llm_client(config.llm) if llm_mode == "config" else None
    return AgentSetup(settings, scopes, client, invent)


def _summary(out: RunOutcome) -> dict[str, Any]:
    decision = out.decision
    return {
        "outcome": out.outcome,
        "action": decision.action if decision else None,
        "risk_level": decision.risk_level if decision else None,
        "reasons": decision.reasons if decision else [],
        "topic": out.topic,
        "flags": out.flags,
        "kb_ids": out.kb_ids,
        "cluster_id": out.dedup.cluster_id if out.dedup else None,
        "probable_duplicate_of": out.dedup.probable_duplicate_of if out.dedup else None,
        "missing_fields": out.sla.missing_fields if out.sla else [],
        "llm_calls": out.llm_calls,
        "error_code": out.error_code,
    }


@dataclass(frozen=True)
class SimBatch:
    """The seeded run: its id and ``case_id -> ticket_id`` in creation order."""

    run_id: str
    tickets: Mapping[str, str]


async def run_core_cases(
    setup: AgentSetup, adapter: TicketSystemAdapter, db: Database, batch: SimBatch
) -> tuple[list[CaseResult], dict[str, dict[str, Any]]]:
    run_id, tickets = batch.run_id, batch.tickets
    auth = AuthContext(tenant_id=tenant_for(run_id), acl_scopes=setup.acl_scopes)
    runner = AgentRunner(adapter, db, setup.settings, setup.llm(tickets))
    await runner.sync_knowledge(auth)
    for ticket_id in tickets.values():  # dedup pre-pass over the whole batch
        await runner.ingest_only(ticket_id, auth)
    results: list[CaseResult] = []
    details: dict[str, dict[str, Any]] = {}
    for case_id, ticket_id in tickets.items():  # creation order, like a live event stream
        event = TicketEvent(event_id=f"sim-{run_id}", ticket_id=ticket_id, kind="manual")
        out = await runner.run(event, auth, datetime.now(UTC))
        repeat = None
        if out.outcome == "SUCCEEDED":
            repeat = (await runner.run(event, auth, datetime.now(UTC))).already_existed
        outcome = out.outcome if out.outcome in _OUTCOMES else "FAILED"
        results.append(CaseResult(case_id, ticket_id, outcome, out.error_code, repeat))
        # G-05: the same identity as in the audit record of an answer
        made_by = {"llm_mode": setup.llm_mode, CONFIG_IDENTITY: runner.identity}
        details[case_id] = {**_summary(out), **made_by}
    return results, details


def write_details(state: Path, run_id: str, details: dict[str, dict[str, Any]]) -> Path:
    path = state / f"run_agent_{run_id}.json"
    path.write_text(json.dumps(details, indent=2, sort_keys=True), encoding="utf-8")
    return path
