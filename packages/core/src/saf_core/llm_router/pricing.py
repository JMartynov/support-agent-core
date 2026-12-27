"""Versioned pricing registry (T-14 FR-14-04). Money is computed in code, never by a model.

The core ships **no prices**: rates change and are not verified here, so every rate comes from the
operator's configuration (``llm.pricing`` in ``saf.yaml``), tagged with ``pricing_version`` and one
``currency`` (USD or EUR). The amount is in that currency; no exchange rate is applied.

``calculate`` returns ``None`` (not ``0.0``) for local models (Ollama) and for any
(provider, model) without a registry entry, so an unknown cost is never reported as free.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .contracts import LLMError

Currency = Literal["USD", "EUR"]
ModelKey = tuple[str, str]  # (provider, model_id)
_PER_MILLION = Decimal(1_000_000)
_QUANTUM = Decimal("0.000001")


class ModelPrice(BaseModel):
    """Rates per one million tokens in the registry currency."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    input_per_1m: Decimal = Field(ge=0)
    output_per_1m: Decimal = Field(ge=0)
    cached_input_per_1m: Decimal | None = Field(default=None, ge=0)  # None: billed as input
    #: Only the daily limit uses it (``daily_limit.py``); ``calculate`` counts it as input.
    cache_write_per_1m: Decimal | None = Field(default=None, ge=0)


class CostEstimate(BaseModel):
    model_config = ConfigDict(frozen=True)

    amount: float
    currency: Currency
    pricing_version: str


class PricingRegistry(BaseModel):
    """``models`` maps ``"<provider>/<model_id>"`` to its rates."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    pricing_version: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")
    currency: Currency
    models: dict[str, ModelPrice] = Field(default_factory=dict)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> PricingRegistry:
        try:
            return cls.model_validate(dict(data))
        except ValidationError as exc:
            raise LLMError(f"invalid llm.pricing: {exc.error_count()} error(s)") from None

    def price(self, model: ModelKey) -> ModelPrice | None:
        provider, model_id = model
        return self.models.get(f"{provider}/{model_id}")

    def calculate(
        self, model: ModelKey, usage: tuple[int, int, int], *, local: bool = False
    ) -> CostEstimate | None:
        """``model`` = (provider, model_id); ``usage`` = (uncached input tokens, output tokens,
        cached input tokens)."""
        rates = None if local else self.price(model)
        if rates is None:
            return None
        tokens_in, tokens_out, tokens_cached = (Decimal(max(n, 0)) for n in usage)
        cached_rate = rates.input_per_1m
        if rates.cached_input_per_1m is not None:
            cached_rate = rates.cached_input_per_1m
        total = (
            tokens_in * rates.input_per_1m
            + tokens_out * rates.output_per_1m
            + tokens_cached * cached_rate
        ) / _PER_MILLION
        amount = float(total.quantize(_QUANTUM, rounding=ROUND_HALF_UP))
        return CostEstimate(
            amount=amount, currency=self.currency, pricing_version=self.pricing_version
        )


def calculate(
    registry: PricingRegistry | None,
    model: ModelKey,
    usage: tuple[int, int, int],
    *,
    local: bool = False,
) -> CostEstimate | None:
    """Module-level helper: no registry means no known price (``None``)."""
    if registry is None:
        return None
    return registry.calculate(model, usage, local=local)
