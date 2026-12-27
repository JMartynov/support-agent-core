"""Zero-PII tracing (ADR-010) with OpenTelemetry GenAI attribute names.

A minimal in-process span recorder (no ``opentelemetry`` dependency yet): spans carry only an
allowlist of attributes, and string values must look like identifiers. Ticket text, prompts,
e-mail addresses and tokens can therefore never be recorded. An exporter to an OTel SDK can wrap
``SpanRecorder.spans`` later without changing callers.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

AttributeValue = str | int | float | bool | None

#: Attribute allowlist: spec name → OpenTelemetry attribute key.
ATTRIBUTE_KEYS: Mapping[str, str] = {
    "request_id": "saf.request_id",
    "account_ref": "saf.account_ref",
    "model_id": "gen_ai.request.model",
    "tokens_in": "gen_ai.usage.input_tokens",
    "tokens_out": "gen_ai.usage.output_tokens",
    "estimated_cost_usd": "saf.estimated_cost_usd",
    # T-14: router, pricing and degradation (labels, counts and hashes only)
    "provider": "gen_ai.system",
    "region": "saf.llm.region",
    "tokens_cached": "saf.llm.tokens_cached",
    "currency": "saf.currency",
    "pricing_version": "saf.pricing_version",
    "fallback_used": "saf.llm.fallback_used",
    "cache_invalidated_on_model_switch": "saf.llm.cache_invalidated_on_model_switch",
    "static_prefix_hash": "saf.llm.static_prefix_hash",
    "degraded_mode": "saf.degraded_mode",
    "latency_ms": "saf.latency_ms",
    "fsm_state": "saf.fsm_state",
    "operation": "gen_ai.operation.name",
    "outcome": "saf.outcome",
}
_SAFE_STRING = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
#: G-07: a process that runs for months keeps only the newest steps in memory.
MAX_SPANS = 1_000
_EMAIL_LIKE = re.compile(r"@")


def pseudonymous_ref(*parts: str) -> str:
    """Stable, non-reversible reference (e.g. ``account_ref`` from tenant + contact)."""
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def _safe(value: AttributeValue) -> bool:
    if value is None or isinstance(value, bool | int | float):
        return True
    return bool(_SAFE_STRING.fullmatch(value)) and not _EMAIL_LIKE.search(value)


@dataclass
class Span:
    name: str
    attributes: dict[str, AttributeValue] = field(default_factory=dict)
    dropped: int = 0  # attributes refused by the allowlist or the value check

    def set(self, key: str, value: AttributeValue) -> None:
        otel_key = ATTRIBUTE_KEYS.get(key)
        if otel_key is None or not _safe(value):
            self.dropped += 1
            return
        self.attributes[otel_key] = value


@dataclass
class SpanRecorder:
    #: The newest ``MAX_SPANS``, oldest first.
    spans: deque[Span] = field(default_factory=lambda: deque(maxlen=MAX_SPANS))

    @contextmanager
    def span(self, name: str, **attributes: AttributeValue) -> Iterator[Span]:
        current = Span(name)
        for key, value in attributes.items():
            current.set(key, value)
        started = time.perf_counter()
        try:
            yield current
        finally:
            current.set("latency_ms", int((time.perf_counter() - started) * 1000))
            self.spans.append(current)

    def dump(self) -> str:
        """Every recorded attribute as text (used by the zero-PII tests)."""
        return "\n".join(f"{s.name} {sorted(s.attributes.items())}" for s in self.spans)
