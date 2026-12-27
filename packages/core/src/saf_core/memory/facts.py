"""Semantic memory: ``customer_facts`` with a strict key allowlist (T-15 FR-15-02, ADR-009).

A fact is a short label under an allowlisted key (``vip_tier = enterprise``), never a free-form
customer instruction: unknown keys raise ``FactKeyNotAllowedError``, instruction-like values raise
``StoredInjectionBlockedError`` and anything that is not a short label (sentences, personal data,
secrets) raises ``FactValueRejectedError``. Every fact records ``source_of_truth`` and
``verified_at``. Memory is a cache of the systems of record: ``resolve_effective_fact`` returns the
live value whenever the live system has one.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from saf_storage_sqlite import Database

from ..guardrails.pii_strip import strip_pii
from .clock import Clock, iso, opened, write_transaction
from .errors import FactKeyNotAllowedError, FactValueRejectedError
from .trust import guard_memory_write

#: T-15 section 3: the only keys ``customer_facts`` accepts unless configured otherwise.
DEFAULT_FACT_ALLOWLIST = frozenset(
    {"preferred_language", "vip_tier", "product_edition", "os_platform", "contract_sla_tier"}
)
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._+/-]{0,63}$")
_SOURCE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")

FactSource = Literal["live", "memory", "none"]


@dataclass(frozen=True)
class CustomerFact:
    key: str
    value: str
    source_of_truth: str
    verified_at: str | None
    updated_at: str


@dataclass(frozen=True)
class EffectiveFact:
    value: str | None
    source: FactSource


def resolve_effective_fact(
    live_value: str | None, memory_fact: CustomerFact | None
) -> EffectiveFact:
    """The live system always wins over memory (EC-15-03); memory only fills a gap."""
    if live_value is not None:
        return EffectiveFact(live_value, "live")
    if memory_fact is not None:
        return EffectiveFact(memory_fact.value, "memory")
    return EffectiveFact(None, "none")


def check_allowlist(allowlist: Iterable[str]) -> frozenset[str]:
    keys = frozenset(allowlist)
    bad = sorted(k for k in keys if not _KEY.match(k))
    if bad:
        raise ValueError(f"fact allowlist keys must be snake_case labels: {bad}")
    return keys


def validate_fact(key: str, value: str, source_of_truth: str, allowlist: frozenset[str]) -> None:
    if key not in allowlist:
        raise FactKeyNotAllowedError(f"fact key {key!r} is not in the allowlist")
    guard_memory_write(value, field=f"customer_facts.{key}")
    if not _VALUE.match(value) or strip_pii(value).kinds:
        raise FactValueRejectedError(f"fact {key!r} must be a short label (max 64 characters)")
    if not _SOURCE.match(source_of_truth):
        raise FactValueRejectedError("source_of_truth must be a short snake_case label")


def _fact(row: sqlite3.Row) -> CustomerFact:
    return CustomerFact(
        key=row["fact_key"],
        value=row["fact_value"],
        source_of_truth=row["source_of_truth"],
        verified_at=row["verified_at"],
        updated_at=row["updated_at"],
    )


@dataclass(frozen=True)
class FactWrite:
    key: str
    value: str
    source_of_truth: str
    verified_at: datetime | None = None


class CustomerFacts:
    def __init__(self, db: Database, clock: Clock, allowlist: frozenset[str]) -> None:
        self._db = db
        self._clock = clock
        self.allowlist = allowlist

    def set_fact(self, tenant_id: str, subject_ref: str, fact: FactWrite) -> CustomerFact:
        validate_fact(fact.key, fact.value, fact.source_of_truth, self.allowlist)
        stored = CustomerFact(
            key=fact.key,
            value=fact.value,
            source_of_truth=fact.source_of_truth,
            verified_at=iso(fact.verified_at) if fact.verified_at else None,
            updated_at=iso(self._clock()),
        )
        with opened(self._db) as conn, write_transaction(conn):
            conn.execute(
                "INSERT INTO customer_facts (tenant_id, subject_ref, fact_key, fact_value, "
                "source_of_truth, verified_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (tenant_id, subject_ref, fact_key) DO UPDATE SET "
                "fact_value = excluded.fact_value, source_of_truth = excluded.source_of_truth, "
                "verified_at = excluded.verified_at, updated_at = excluded.updated_at",
                (
                    tenant_id,
                    subject_ref,
                    stored.key,
                    stored.value,
                    stored.source_of_truth,
                    stored.verified_at,
                    stored.updated_at,
                ),
            )
        return stored

    def get_fact(self, tenant_id: str, subject_ref: str, key: str) -> CustomerFact | None:
        """A stored fact; keys removed from the allowlist are not served any more."""
        if key not in self.allowlist:
            return None
        with opened(self._db) as conn:
            row = conn.execute(
                "SELECT fact_key, fact_value, source_of_truth, verified_at, updated_at "
                "FROM customer_facts WHERE tenant_id = ? AND subject_ref = ? AND fact_key = ?",
                (tenant_id, subject_ref, key),
            ).fetchone()
        return _fact(row) if row is not None else None
