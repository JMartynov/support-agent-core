"""``saf-cli spend today --tenant <id> --config <saf.yaml>``: the money of the day (G-06).

Reads ``llm.daily_limit`` and prints one JSON object: the UTC day, what is used, reserved and left,
and the limits. Nothing is changed or created, and no model or helpdesk is called. Exit 0, or 2 for
a usage error, a configuration without a valid limit, or a database that cannot be read.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from saf_adapter_sdk import AdapterConfigError
from saf_storage_sqlite import DaySpend, StorageError, day_spend

from ..config import load_config
from ..reliability.health import read_only_address
from .contracts import LLMError
from .daily_limit import DailyLimitConfig, is_near


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="saf-cli spend", description="money for paid model calls")
    commands = parser.add_subparsers(dest="command", required=True)
    today = commands.add_parser("today", help="used, reserved and left today (UTC); reads only")
    today.add_argument("--tenant", required=True, help="tenant id")
    today.add_argument("--config", required=True, type=Path, help="saf.yaml with llm.daily_limit")
    return parser


def spend_today(
    config: DailyLimitConfig, tenant_id: str, now: Callable[[], datetime] = _utc_now
) -> dict[str, object]:
    """Amounts as text with six decimals. ``day`` is later than the date when the clock was moved
    back: that day's budget is still the current one."""
    uri = read_only_address(config.database)
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
        conn.row_factory = sqlite3.Row
        spent = day_spend(conn, tenant_id, config.currency, now)
    return _report(config, tenant_id, spent)


def _report(config: DailyLimitConfig, tenant_id: str, spent: DaySpend) -> dict[str, object]:
    limits = config.limits()
    left = min(
        limits.tenant_micros - spent.tenant_micros,
        limits.all_tenants_micros - spent.all_tenants_micros,
    )
    return {
        "tenant_id": tenant_id,
        "day": spent.day,
        "currency": config.currency,
        "used": _money(spent.used_micros),
        "reserved": _money(spent.reserved_micros),
        "left": _money(max(left, 0)),
        "limit": _money(limits.tenant_micros),
        "all_tenants": _money(spent.all_tenants_micros),
        "limit_all_tenants": _money(limits.all_tenants_micros),
        "warning": is_near(config, spent.tenant_micros, spent.all_tenants_micros),
    }


def _money(micros: int) -> str:
    return f"{Decimal(micros).scaleb(-6):.6f}"


def _fail(message: str) -> int:
    print(json.dumps({"ok": False, "error": message}), file=sys.stderr)
    return 2


def main(argv: Sequence[str]) -> int:
    """``argv`` starts with ``spend`` (handed over by ``saf-cli``)."""
    try:
        args = _parser().parse_args(argv[1:])
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    try:
        llm = load_config(args.config, env={}).llm
        if llm.get("daily_limit") is None:
            return _fail("the configuration has no llm.daily_limit")
        config = DailyLimitConfig.from_mapping(llm["daily_limit"])
        report = {**spend_today(config, str(args.tenant)), "paid_calls": _setting(llm)}
    except (AdapterConfigError, LLMError) as exc:
        return _fail(str(exc))
    except (sqlite3.Error, StorageError, OSError) as exc:
        return _fail(f"the database cannot be read: {type(exc).__name__}")
    print(json.dumps(report, sort_keys=True))
    return 0


def _setting(llm: dict[str, object]) -> str:
    return str(llm.get("paid_calls", "refused"))
