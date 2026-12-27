"""The daily limit for money (G-06, ADR-014): the worst case of a paid call is reserved before it.

``DailyLimit`` is built at start from ``llm.daily_limit`` and ``llm.pricing``. Each attempt that is
sent to a paid model gets a reservation of its own, retries and fallbacks too. It is written to the
database before the request. The provider's own token counts replace it afterwards; if they are
missing or make no sense, the reservation stays. No answer from the database means no call.

The database is used in a worker thread, with a connection of its own each time, so a locked one
does not stop the other runs of the process. Cancelling a run is safe: a reservation that is being
written stays and nothing is sent, and a settlement that was started is finished.

Amounts are ``Decimal`` in the configuration and whole millionths everywhere else.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from saf_storage_sqlite import (
    Database,
    DaySpend,
    SpendCall,
    SpendLimit,
    StorageError,
    init_db,
    reserve_spend,
    settle_spend,
)

from .contracts import DailyLimitNotCheckedError, DailyLimitReachedError, LLMError, LLMRequest
from .pricing import Currency, ModelKey, ModelPrice, PricingRegistry

log = logging.getLogger(__name__)
_MICROS = Decimal(1_000_000)
_MAX_AMOUNT = Decimal(1_000_000)
#: Tokens the provider adds around our text (roles, template). A token is at least one byte, so the
#: bytes of the request plus this are never fewer than its tokens.
INPUT_OVERHEAD_TOKENS = 500
#: Providers whose client asks for prompt caching: writing the cache may cost more than plain input.
CACHE_WRITERS = frozenset({"anthropic"})
_STORE_ERRORS = (sqlite3.Error, StorageError, OSError, ValueError, OverflowError)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DailyLimitConfig(BaseModel):
    """``llm.daily_limit``. A day is a UTC day."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    amount: Decimal = Field(gt=0, le=_MAX_AMOUNT)  # for each tenant
    amount_all_tenants: Decimal | None = Field(default=None, gt=0, le=_MAX_AMOUNT)  # None: amount
    currency: Currency
    database: Path
    warn_at_percent: int = Field(default=80, ge=1, le=100)
    max_input_bytes: int = Field(default=200_000, ge=1_000, le=1_000_000)

    @field_validator("amount", "amount_all_tenants", mode="before")
    @classmethod
    def _no_float(cls, value: object) -> object:
        if isinstance(value, float | bool):
            raise ValueError('write the amount in quotes, such as "5.00"')
        return value

    @field_validator("database")
    @classmethod
    def _absolute(cls, value: Path) -> Path:
        """A relative path would be another database, and another budget, in each folder."""
        if not value.is_absolute():
            raise ValueError("write the full path of the database")
        return value

    def limits(self) -> SpendLimit:
        total = self.amount if self.amount_all_tenants is None else self.amount_all_tenants
        return SpendLimit(self.currency, _down(self.amount), _down(total))

    @classmethod
    def from_mapping(cls, data: object) -> DailyLimitConfig:
        try:
            return cls.model_validate(data)
        except ValidationError as exc:  # names and reasons, never the values
            found = (f"{'.'.join(map(str, e['loc'])) or 'block'}: {e['msg']}" for e in exc.errors())
            raise LLMError(f"invalid llm.daily_limit: {'; '.join(found)}") from None


def is_near(config: DailyLimitConfig, tenant_micros: int, all_micros: int) -> bool:
    """The warning mark is reached, for the tenant or for all together."""
    limits, share = config.limits(), config.warn_at_percent
    return (
        tenant_micros * 100 >= limits.tenant_micros * share
        or all_micros * 100 >= limits.all_tenants_micros * share
    )


def _down(amount: Decimal) -> int:
    return int((amount * _MICROS).to_integral_value(rounding=ROUND_FLOOR))


def _up(micros: Decimal) -> int:
    return max(int(micros.to_integral_value(rounding=ROUND_CEILING)), 1)


@dataclass(frozen=True)
class Billed:
    """Tokens of one answer as the provider counted them."""

    plain: int
    output: int
    cached: int = 0  # read from the prompt cache
    written: int = 0  # written to the prompt cache


# Rates are for a million tokens and a unit has a million millionths: tokens x rate = millionths.


def worst_case_micros(price: ModelPrice, input_tokens: int, output_tokens: int) -> int:
    rates = (price.input_per_1m, price.cached_input_per_1m, price.cache_write_per_1m)
    dearest = max(rate for rate in rates if rate is not None)
    return _up(input_tokens * dearest + output_tokens * price.output_per_1m)


def used_micros(price: ModelPrice, billed: Billed) -> int:
    cached, write = price.cached_input_per_1m, price.cache_write_per_1m
    return _up(
        billed.plain * price.input_per_1m
        + billed.output * price.output_per_1m
        + billed.cached * (price.input_per_1m if cached is None else cached)
        + billed.written * (price.input_per_1m if write is None else write)
    )


def _check_budget(config: DailyLimitConfig, pricing: PricingRegistry) -> None:
    if pricing.currency != config.currency:
        raise LLMError("llm.daily_limit and llm.pricing name different currencies")
    if min(config.limits().tenant_micros, config.limits().all_tenants_micros) < 1:
        raise LLMError("llm.daily_limit: the amount is too small")


def _is_without_rate(price: ModelPrice) -> bool:
    """A rate of zero would count the model as free."""
    return price.input_per_1m <= 0 or price.output_per_1m <= 0


class DailyLimit:
    """The budget of the day, shared by every process that uses the same database."""

    def __init__(
        self,
        config: DailyLimitConfig,
        db: Database,
        pricing: PricingRegistry,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.config = config
        self.limits = config.limits()
        self.clock = clock  # replace in tests
        self._db = db
        self._pricing = pricing
        self._warned: dict[str, str] = {}  # tenant -> day
        self._warning = threading.Lock()

    @classmethod
    def open(cls, settings: object, pricing: PricingRegistry | None) -> DailyLimit:
        """Everything that can be checked is checked at start."""
        if settings is None:
            raise LLMError("llm.paid_calls: allowed_with_daily_limit needs llm.daily_limit")
        config = DailyLimitConfig.from_mapping(settings)
        if pricing is None:
            raise LLMError("llm.daily_limit needs llm.pricing")
        _check_budget(config, pricing)
        try:
            db = init_db(config.database)
        except _STORE_ERRORS as exc:
            raise LLMError(
                f"the database of llm.daily_limit cannot be used: {type(exc).__name__}"
            ) from None
        return cls(config, db, pricing)

    def for_model(self, model: ModelKey) -> ModelLimit:
        """A paid model without a complete price is refused, never counted as free."""
        name, price = "/".join(model), self._pricing.price(model)
        if price is None or _is_without_rate(price):
            raise LLMError(f"llm.pricing has no price for the paid model {name}")
        if model[0] in CACHE_WRITERS and price.cache_write_per_1m is None:
            raise LLMError(f"llm.pricing needs cache_write_per_1m for {name}")
        return ModelLimit(self, model, price)

    def reserve(self, call: SpendCall) -> int:
        """Reserve ``call.micros`` or raise. Nothing may be sent before this has returned."""
        try:
            with closing(self._db.connect("ledger")) as conn:
                row, before = reserve_spend(conn, call, self.limits, self.clock)
        except _STORE_ERRORS as exc:
            log.error("daily limit not checked error=%s", type(exc).__name__)
            raise DailyLimitNotCheckedError("its database cannot be used") from None
        if row is None:
            raise DailyLimitReachedError(f"{call.provider}/{call.model_id}", before.day)
        self._warn(call, before)
        return row

    def settle(self, reservation_id: int, micros: int) -> None:
        """A failure leaves the full reservation; the answer is not lost for it."""
        try:
            with closing(self._db.connect("ledger")) as conn:
                settle_spend(conn, reservation_id, micros)
        except _STORE_ERRORS as exc:
            log.error("reservation kept, settlement failed error=%s", type(exc).__name__)

    def _warn(self, call: SpendCall, before: DaySpend) -> None:
        """Once a day for each tenant and process."""
        tenant, total = before.tenant_micros + call.micros, before.all_tenants_micros + call.micros
        if not is_near(self.config, tenant, total):
            return
        with self._warning:
            if self._warned.get(call.tenant_id) == before.day:
                return
            self._warned[call.tenant_id] = before.day
        log.warning(
            "daily limit for paid model calls: %d%% reached tenant=%s day=%s",
            self.config.warn_at_percent,
            call.tenant_id,
            before.day,
        )


@dataclass(frozen=True)
class ModelLimit:
    """The daily limit with the price of one model."""

    limit: DailyLimit
    model: ModelKey
    price: ModelPrice

    async def reserve(self, request: LLMRequest, body_bytes: int) -> Reservation:
        problem = self._problem(request, body_bytes)
        if problem is not None:
            raise DailyLimitNotCheckedError(problem)
        tokens = body_bytes + INPUT_OVERHEAD_TOKENS
        micros = worst_case_micros(self.price, tokens, request.max_tokens)
        call = SpendCall(request.tenant_id or "", *self.model, micros)
        loop = asyncio.get_running_loop()
        return Reservation(self, await loop.run_in_executor(None, self.limit.reserve, call))

    def _problem(self, request: LLMRequest, body_bytes: int) -> str | None:
        if not request.tenant_id:
            return "the request names no tenant"
        if request.max_tokens < 1:
            return "the request has no upper limit for the answer"
        if body_bytes > self.limit.config.max_input_bytes:
            return "the request is larger than llm.daily_limit.max_input_bytes"
        return None


@dataclass(frozen=True)
class Reservation:
    model: ModelLimit
    row_id: int

    async def settle(self, billed: Billed | None) -> None:
        """``None``: the usage is unknown, so the full reservation stays."""
        if billed is None:
            return
        micros = used_micros(self.model.price, billed)
        loop = asyncio.get_running_loop()
        work = loop.run_in_executor(None, self.model.limit.settle, self.row_id, micros)
        await asyncio.shield(work)  # cancelled while it waits for a thread: still settled


# ------------------------------------------------------------------ usage, strictly read


def token_count(usage: Mapping[str, Any], key: str) -> int | None:
    """A whole number of tokens; missing counts as ``0``, anything else as ``None``."""
    value = usage.get(key)
    if value is None:
        return 0
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def billed(
    prompt: int | None, output: int | None, cached: int | None = 0, written: int | None = 0
) -> Billed | None:
    """``prompt`` includes ``cached`` and ``written``. An answer always has input and output, so a
    zero there means that the provider did not say it."""
    if prompt is None or output is None or cached is None or written is None:
        return None
    plain = prompt - cached - written
    return Billed(plain, output, cached, written) if prompt and output and plain >= 0 else None
