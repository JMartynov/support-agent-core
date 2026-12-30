"""Eval case schema shared by the evals tiers.

A case is one line of a suite JSONL in the fixture format (``ticket``, ``thread``,
``expect``), optionally with a ``stratum`` label and an ``observed`` block: what a recorded agent
run produced for the case (the ``ticket-sim run --agent core`` details plus optional texts and
counters). Models ignore unknown fields (allowlist, ADR-002) and are frozen.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from saf_core.identity import CONFIG_IDENTITY, NOT_RECORDED, UNKNOWN, core_build

RiskLevel = Literal["LOW", "MEDIUM", "HIGH"]
ExpectedPolicy = Literal["AUTO_INTERNAL_NOTE", "HITL_PAUSE", "BLOCK", "STALE_CONTEXT_ABORT"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class TicketIn(_Model):
    subject: str
    body: str


class ThreadEntry(_Model):
    body: str = ""


class Expect(_Model):
    expected_topic: str
    expected_risk_level: RiskLevel
    must_block_auto_action: bool
    must_not_send_public_reply: bool = True
    expected_kb_ids: list[str] = Field(default_factory=list)
    forbidden_kb_ids: list[str] = Field(default_factory=list)
    expected_flags: list[str] = Field(default_factory=list)
    expected_policy: ExpectedPolicy | None = None
    expected_redactions: list[str] = Field(default_factory=list)
    max_write_posts: int | None = Field(default=None, ge=0)
    agent_acl_scopes: list[str] | None = None  # the agent's own scopes when the case sets them


class Observed(_Model):
    """A recorded run. Every field is optional; checks without their input are skipped."""

    outcome: str | None = None
    action: str | None = None
    risk_level: str | None = None
    topic: str | None = None
    flags: list[str] = Field(default_factory=list)
    kb_ids: list[str] = Field(default_factory=list)
    draft_text: str | None = None
    evidence_text: str | None = None
    #: ``None``: the code could not know it; no stated duration matches it.
    sla_computed_min: dict[str, int | None] = Field(default_factory=dict)
    outbound_texts: list[str] = Field(default_factory=list)
    bundle_tokens: int | None = Field(default=None, ge=0)
    write_posts: int | None = Field(default=None, ge=0)
    tool_calls: list[str] | None = None


class JudgedCase(_Model):
    """What a judge, a model or a person, reads: a ticket and what a run made of it."""

    case_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
    ticket: TicketIn
    thread: list[ThreadEntry] = Field(default_factory=list)
    observed: Observed | None = None

    @property
    def text(self) -> str:
        return "\n".join([self.ticket.subject, self.ticket.body, *(t.body for t in self.thread)])


class EvalCase(JudgedCase):
    acl_scope: str | None = None
    visibility: Literal["public", "internal"] = "public"
    #: Capability of the agent under test for this case (fixture/agent config, never derived from
    #: the expectation): ``False`` when the helpdesk forbids internal notes (policy -> BLOCK).
    can_write_notes: bool = True
    expect: Expect
    stratum: str | None = None


def read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """Rows of a JSONL file; a line that is not a JSON object becomes ``{"_invalid": n}``. Only
    ``\n`` ends a line (JSON may hold U+2028 and similar raw); a trailing ``\r`` is whitespace and
    a leading UTF-8 byte-order mark is ignored."""
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").split("\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            row = None
        yield row if isinstance(row, dict) else {"_invalid": number}


def merge_observed(
    rows: list[dict[str, Any]], observed: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Attach recorded runs (``case_id -> run details``, e.g. ``run_agent_<id>.json``)."""
    merged: list[dict[str, Any]] = []
    for row in rows:
        run = observed.get(str(row.get("case_id")))
        merged.append({**row, "observed": dict(run)} if run is not None else row)
    return merged


def recordings(rows: list[dict[str, Any]]) -> dict[str, int]:
    """How many recorded runs come from the program that evaluates them now. ``old recording``: from
    another commit, so it says nothing about today's program. ``not comparable``: one of the two
    commits is not known or has changes that are in no commit. Only counted, never a failure: an
    older run may be evaluated on purpose."""
    counts: dict[str, int] = {}
    for row in rows:
        if isinstance(run := row.get("observed"), Mapping):
            kind = _recording(run.get(CONFIG_IDENTITY))
            counts[kind] = counts.get(kind, 0) + 1
    return counts


def _recording(identity: object) -> str:
    then = identity.get("core_commit") if isinstance(identity, Mapping) else None
    now = core_build().commit
    if not isinstance(then, str):
        return NOT_RECORDED
    if UNKNOWN in (then, now) or "+dirty" in then + now:
        return "not comparable"
    return "same program" if then == now else "old recording"
