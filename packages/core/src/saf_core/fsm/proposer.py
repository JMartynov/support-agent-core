"""INVESTIGATE model loop, PROPOSE and the corrective retries.

Every model answer is parsed into a strict Pydantic schema. An invalid answer gets exactly one
retry with the schema error as feedback; a second failure returns ``None`` (→ HITL_PAUSE with
``INVALID_PROPOSAL_SCHEMA``). The model never sees ``tenant_id`` or ACL scopes and cannot pass them.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from saf_adapter_sdk import AdapterError

from ..gateway.circuit_breaker import CircuitOpenError
from ..gateway.errors import ArticleSearchFailedError, RunTimeUpError, SwitchedOffError
from ..gateway.gateway import ToolNotAllowedError
from ..guardrails import grounding
from ..guardrails.pii_strip import mask
from ..guardrails.sla_math import waiting_values
from ..llm_router.prompts import DynamicContext, StaticPrompt, build_request, left_out_line
from ..llm_router.router import LLMClient, LLMRequest, LLMResponse, Purpose, failed_attempts
from ..models import (
    DraftReplyProposal,
    GroundingVerdict,
    HandoffCard,
    KnowledgeHit,
    TriageProposal,
)
from ..telemetry.otel import Span, SpanRecorder
from .context import RunContext
from .note import SEARCH_FAILED

log = logging.getLogger(__name__)
M = TypeVar("M", bound=BaseModel)
Grounded = DraftReplyProposal | HandoffCard
#: No model call is started with less time than this.
SHORTEST_CALL_SEC = 5.0
#: System hint added when the model repeats an identical read (served from the session cache).
LOOP_WARNING_HINT = (
    "loop_warning: {tool} was already called with the same arguments and its result is above; "
    "do not call it again. Answer with the evidence you have."
)


#: Zero-PII response fields recorded on the ``saf.llm`` span (IDs, counts, hashes only).
_SPAN_FIELDS = (
    "provider",
    "model_id",
    "region",
    "tokens_in",
    "tokens_out",
    "tokens_cached",
    "estimated_cost_usd",
    "currency",
    "pricing_version",
    "fallback_used",
    "cache_invalidated_on_model_switch",
    "static_prefix_hash",
)


def _record_response(span: Span, response: LLMResponse) -> None:
    for name in _SPAN_FIELDS:
        value = getattr(response, name)
        if value != "":  # unset provider/region/hash of single clients
            span.set(name, value)


def _schema_error(exc: ValidationError | ValueError) -> str:
    if isinstance(exc, ValidationError):
        fields = sorted({".".join(str(p) for p in e["loc"]) or "body" for e in exc.errors()})
        return "invalid JSON for the schema; fix fields: " + ", ".join(fields)
    return "the answer was not a single JSON object"


def _left_out(ctx: RunContext) -> str:
    if ctx.bundle is None:
        return ""
    whole = ctx.bundle.untrimmed or ctx.bundle
    related = len(whole.related) + whole.related_omitted
    entries = ctx.bundle.older_entries_omitted
    return left_out_line(entries, related, is_at_least=whole.is_source_incomplete)


class Proposer:
    def __init__(
        self,
        llm: LLMClient,
        static: StaticPrompt,
        recorder: SpanRecorder,
        account_ref: str,
    ) -> None:
        self._llm = llm
        self._static = static
        self._recorder = recorder
        self._account = account_ref

    # ------------------------------------------------------------------ model call
    async def _answer(self, ctx: RunContext, request: LLMRequest) -> LLMResponse:
        """One request, only while the AI is on, and never longer than the run may still take."""
        if not ctx.still_on():
            raise SwitchedOffError("the AI was switched off during the run")
        left = ctx.gateway.seconds_left()
        if left < min(SHORTEST_CALL_SEC, ctx.gateway.budget.wall_clock_sec / 10):
            raise RunTimeUpError("too little time left for a model call")
        try:
            async with asyncio.timeout(left) as limit:
                return await self._llm.complete(replace(request, tenant_id=ctx.auth.tenant_id))
        except TimeoutError:
            if limit.expired():
                raise RunTimeUpError("the model did not answer within the time left") from None
            raise

    async def _call(self, ctx: RunContext, request: LLMRequest) -> str:
        with self._recorder.span(
            "saf.llm",
            request_id=ctx.run_id,
            account_ref=self._account,
            fsm_state=str(ctx.machine.state),
            operation="chat",
        ) as span:
            try:
                response = await self._answer(ctx, request)
            except Exception as exc:
                ctx.model_calls.failed_attempts += failed_attempts(exc)
                raise
            _record_response(span, response)
        ctx.llm_calls += 1
        ctx.model_calls.add(request.purpose, response)
        ctx.costs.append(response.estimated_cost_usd)
        if response.estimated_cost_usd is not None:
            ctx.currency, ctx.pricing_version = response.currency, response.pricing_version
        return response.text

    def _request(self, ctx: RunContext, purpose: Purpose, feedback: str = "") -> LLMRequest:
        dynamic = DynamicContext(
            ticket_id=ctx.ticket_id,
            reference_time=ctx.reference_time,
            ticket_text=ctx.text,
            evidence=tuple(ctx.evidence),
            facts={**ctx.sla.model_dump(mode="json"), **waiting_values(ctx.sla)}
            if ctx.sla
            else None,
            feedback=feedback,
            left_out=_left_out(ctx),
        )
        return build_request(purpose, self._static, dynamic, hints=self.hints(ctx))

    def hints(self, ctx: RunContext) -> dict[str, Any]:
        return {
            "ticket_id": ctx.ticket_id,
            "allowed_topics": self._static.allowed_topics,
            "stop_topics": self._static.stop_topics,
            "guessed_topic": ctx.guessed_topic,
            "kb_ids": [h.kb_id for h in ctx.kb_hits],
            "escalated": ctx.escalated,
            "subject": ctx.text.splitlines()[0].removeprefix("Subject: ") if ctx.text else "",
            "ruled_out": [
                line.split(":", 1)[1].strip()
                for line in ctx.text.splitlines()
                if line.lower().startswith("[internal_note] ruled out:")
            ],
            "facts": list(ctx.extracted_facts),
        }

    async def _parse(
        self,
        ctx: RunContext,
        purpose: Purpose,
        validate: Callable[[str], M],
        feedback: str = "",
    ) -> M | None:
        for attempt in range(2):
            text = await self._call(ctx, self._request(ctx, purpose, feedback))
            try:
                return validate(text)
            except (ValidationError, ValueError) as exc:
                feedback = _schema_error(exc)
                ctx.retries += attempt == 0
                log.info("proposal rejected run=%s purpose=%s", ctx.run_id, purpose)
        return None

    # ------------------------------------------------------------------ steps
    async def triage(self, ctx: RunContext) -> TriageProposal | None:
        context = {"allowed_topics": set(self._static.allowed_topics)}
        return await self._parse(
            ctx,
            "triage",
            lambda t: TriageProposal.model_validate_json(t, context=context),
        )

    async def draft(self, ctx: RunContext, feedback: str = "") -> DraftReplyProposal | None:
        return await self._parse(ctx, "draft", DraftReplyProposal.model_validate_json, feedback)

    async def handoff(self, ctx: RunContext, feedback: str = "") -> HandoffCard | None:
        return await self._parse(ctx, "handoff", _parse_handoff, feedback)

    async def investigate(self, ctx: RunContext, rounds: int) -> None:
        """Let the model request extra read tools; the gateway enforces allowlist and budget."""
        for _ in range(rounds):
            calls = _tool_calls(await self._call(ctx, self._request(ctx, "investigate")))
            if not calls or not await self._serve(ctx, calls):
                return

    async def _serve(self, ctx: RunContext, calls: list[ToolCall | None]) -> bool:
        """Serve the model's calls; a malformed, refused or failing call stops the investigation
        and marks the run for a human (``model_tool_call_refused``). Only the prompt's read
        tools may be called. An open adapter circuit is a failing read too; rate-limit
        and quota refusals already are (``RateLimitError`` is an ``AdapterError``). Budget
        errors propagate."""
        for call in calls:
            try:
                result = await self._read(ctx, call)
            except ArticleSearchFailedError:
                ctx.kb_search_failed = True
                ctx.evidence.append(SEARCH_FAILED)
                continue
            except (ToolNotAllowedError, AdapterError, CircuitOpenError):
                ctx.tool_call_refused = True
                return False
            assert call is not None
            ctx.evidence.append(_evidence_text(call[0], result))
            if isinstance(result, list):
                ctx.show_articles([hit for hit in result if isinstance(hit, KnowledgeHit)])
            if ctx.gateway.loop_warning:  # LoopCutoff hint
                ctx.evidence.append(LOOP_WARNING_HINT.format(tool=call[0]))
        return True

    async def _read(self, ctx: RunContext, call: ToolCall | None) -> Any:
        if call is None:
            raise ToolNotAllowedError("malformed tool call")
        if call[0] not in self._static.read_tools:
            raise ToolNotAllowedError(f"tool {call[0]!r} is not offered to the model")
        return await ctx.gateway.read(call[0], call[1])

    async def ground(self, ctx: RunContext, proposal: Grounded) -> tuple[Grounded | None, bool]:
        """Verify; on failure ask once more with the ungrounded entities as feedback."""
        evidence = "\n".join([ctx.text, ctx.rule_text, *ctx.evidence])
        verdict = grounding.verify(proposal, evidence)
        if verdict.passed:
            return proposal, True
        feedback = "these values are not in the evidence: " + ", ".join(verdict.ungrounded_entities)
        ctx.retries += 1
        retry = await (
            self.draft(ctx, feedback)
            if isinstance(proposal, DraftReplyProposal)
            else self.handoff(ctx, feedback)
        )
        second = grounding.verify(retry, evidence, retried=True) if retry else None
        ctx.grounding = _merge(
            ctx.grounding, second or verdict.model_copy(update={"retried": True})
        )
        return (retry, True) if second is not None and second.passed else (None, False)


def _merge(old: GroundingVerdict | None, new: GroundingVerdict) -> GroundingVerdict:
    if old is None:
        return new
    entities = [*old.ungrounded_entities, *new.ungrounded_entities]
    return GroundingVerdict(
        passed=old.passed and new.passed,
        ungrounded_entities=list(dict.fromkeys(entities)),
        retried=old.retried or new.retried,
    )


def _parse_handoff(text: str) -> HandoffCard:
    card = HandoffCard.model_validate_json(text)
    if card.token_count() > 350:
        raise ValueError("handoff card is longer than ~350 tokens")
    return card


ToolCall = tuple[str, dict[str, Any]]


def _tool_calls(text: str) -> list[ToolCall | None]:
    """Parsed model tool calls; ``None`` marks a malformed call (rejected, never served)."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    calls = data.get("tool_calls") if isinstance(data, dict) else None
    if not isinstance(calls, list):
        return []
    return [_tool_call(c) for c in calls]


def _tool_call(raw: object) -> ToolCall | None:
    """Only ``{"tool": str, "args": {str: scalar}}``; anything else is rejected."""
    if not isinstance(raw, dict) or not isinstance(raw.get("tool"), str):
        return None
    args = raw.get("args", {})
    if args is None:
        args = {}
    if not isinstance(args, dict) or not all(_scalar_arg(k, v) for k, v in args.items()):
        return None
    return raw["tool"], dict(args)


def _scalar_arg(key: object, value: object) -> bool:
    return isinstance(key, str) and isinstance(value, str | int | float | bool)


def _evidence_text(tool: str, result: Any) -> str:
    """Tool output as PII-stripped text, capped at 4,000 characters."""
    if isinstance(result, list):
        items = [r.model_dump() if isinstance(r, BaseModel) else r for r in result]
        raw = json.dumps(items, default=str)
    elif isinstance(result, BaseModel):
        raw = result.model_dump_json()
    else:
        raw = str(result)
    return f"{tool}: {mask(raw)[:4000]}"
