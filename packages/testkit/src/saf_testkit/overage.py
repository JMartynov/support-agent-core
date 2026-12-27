"""Overage and credit fields of a ``rate_limit_event``, known and unknown (guard 4).

Known fields (CLI 2.1.355, camelCase):

* ``isUsingOverage`` and ``overageInUse``: two separate flags; each must be exactly ``false``
  when present (``isUsingOverage`` must also be present). The CLI can report
  ``"isUsingOverage": false`` together with ``"overageInUse": true``.
* ``overageStatus`` (must be ``"rejected"``), ``overageDisabledReason`` and ``overageResetsAt``
  (informational).

Any other field whose name speaks of overage, credits, extra usage, spend, payment or grace is
kept in the trace and the report, and fails closed: ``true``, a number above 0 (except times),
a text other than a known "off" value, or a non-empty object or list stops the run as paid usage.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

KNOWN_FIELDS = frozenset(
    {"isUsingOverage", "overageInUse", "overageStatus", "overageDisabledReason", "overageResetsAt"}
)
#: Field names that may carry a paid-usage signal the harness does not know yet.
WATCHED_NAME = re.compile(r"overage|credit|extra.?usage|spend|paid|grace|billing", re.IGNORECASE)
#: Names of times and reasons: their values are informational, not a use signal.
INFO_NAME = re.compile(r"(At|Ms|Seconds|Reason|Reasons)$")
#: Texts that say "not in use".
OFF_TEXTS = frozenset(
    {"", "false", "none", "off", "no", "rejected", "disabled", "inactive", "unavailable"}
)


def _window_fields(info: Mapping[str, Any]) -> dict[str, Any]:
    """Overage/credit fields inside ``unifiedWindows``, and whole windows named that way."""
    windows = info.get("unifiedWindows")
    found: dict[str, Any] = {}
    for name, window in windows.items() if isinstance(windows, Mapping) else []:
        if WATCHED_NAME.search(str(name)):
            found[f"unifiedWindows.{name}"] = window
        elif isinstance(window, Mapping):
            nested = {k: v for k, v in window.items() if WATCHED_NAME.search(str(k))}
            found.update({f"unifiedWindows.{name}.{k}": v for k, v in nested.items()})
    return found


def watched_fields(info: Mapping[str, Any]) -> dict[str, Any]:
    """Overage/credit fields the guards do not know by name (kept as they came), also nested
    in ``unifiedWindows``, and ``rateLimitType`` when it names an overage limit."""
    found = {k: v for k, v in info.items() if k not in KNOWN_FIELDS and WATCHED_NAME.search(str(k))}
    if WATCHED_NAME.search(str(info.get("rateLimitType", ""))):
        found["rateLimitType"] = info["rateLimitType"]
    return {**found, **_window_fields(info)}


def _container_signals(name: str, value: object) -> bool:
    if isinstance(value, Mapping):
        return any(signals_use(str(k), v) for k, v in value.items())
    return any(signals_use(name, v) for v in value)  # type: ignore[attr-defined]


def _scalar_signals(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value > 0
    return not (isinstance(value, str) and value.strip().lower() in OFF_TEXTS)


def signals_use(name: str, value: object) -> bool:
    """Whether an unknown overage/credit field could mean paid usage (fail closed)."""
    if value is None or value is False:
        return False
    if isinstance(value, Mapping | list):
        return _container_signals(name, value)
    return not INFO_NAME.search(name) and _scalar_signals(value)


def use_signals(info: Mapping[str, Any]) -> list[str]:
    """Names of the unknown fields of one event that signal use (an overage rate limit does)."""
    return sorted(
        k for k, v in watched_fields(info).items() if k == "rateLimitType" or signals_use(k, v)
    )


def overage_in_use(info: Mapping[str, Any]) -> bool:
    """``overageInUse`` present and not exactly ``false``."""
    return "overageInUse" in info and info["overageInUse"] is not False
