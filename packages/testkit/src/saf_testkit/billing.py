"""No payment beyond the owner's Claude subscription (owner decision 2026-12-22).

Guards, in the order they apply:

1. Environment (before anything starts, and again for every session): no ``ANTHROPIC_*`` variable
   except the official base URL, no ``CLAUDE_CODE_*`` variable outside a short list of harmless
   ones the Claude apps set for their own children (those are dropped, never passed on); the
   subscription token CLAUDE_CODE_OAUTH_TOKEN is required. The Claude Code child gets a fresh
   allowlisted environment, never the parent's.
2. Model: one of the pinned model ids below (no alias, no Fable, no ``[1m]`` variant).
3. ``system/init``: ``apiKeySource`` must be ``"none"`` and the model the requested one; every model
   response must come from that model too (trace.py).
4. Every ``rate_limit_event``: paid overage must be impossible (``overageStatus == "rejected"``)
   and confirmed unused (``isUsingOverage`` exactly ``false``, ``overageInUse`` exactly ``false``
   when present, no unknown overage/credit field signalling use, see overage.py; any of these
   seen once stops the run for good); the five_hour and seven_day
   utilisation must be known. A session without such an event by its second model response is
   stopped as not verified.
5. Between runs: no new run when the five_hour or seven_day utilisation is above the ceiling.

Limit: the billing state is first known after the first model response (the CLI reads it from the
response headers), so one response is always made before the guards in 3-4 can act.

Only variable names are ever reported, never values.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .environment import ALLOWED_MODELS as ALLOWED_MODELS
from .environment import BASE_URL_VAR as BASE_URL_VAR
from .environment import CHILD_SETTINGS as CHILD_SETTINGS
from .environment import CONFIG_DIR_VAR as CONFIG_DIR_VAR
from .environment import OFFICIAL_BASE_URL as OFFICIAL_BASE_URL
from .environment import PASSED_VARS as PASSED_VARS
from .environment import SCRUBBED_VARS as SCRUBBED_VARS
from .environment import TOKEN_VAR as TOKEN_VAR
from .environment import BillingGuardError as BillingGuardError
from .environment import check_child_env as check_child_env
from .environment import check_environment as check_environment
from .environment import check_model as check_model
from .environment import child_env as child_env
from .environment import is_loopback_url as is_loopback_url
from .environment import require_token as require_token
from .models import Billing, InitInfo
from .overage import overage_in_use, use_signals, watched_fields

USAGE_WINDOWS = ("five_hour", "seven_day")
DEFAULT_USAGE_CEILING = 0.80


# ------------------------------------------------------------------ guards 3-4: the stream


def init_problem(init: InitInfo, model: str | None) -> str | None:
    """Guard 3: subscription sign-in, and the model that was asked for."""
    if init.api_key_source != "none":
        return f"apiKeySource is {init.api_key_source!r}, expected 'none' (subscription sign-in)"
    if model is not None and init.model != model:
        return f"the session uses model {init.model!r}, not the requested {model!r}"
    return None


def _windows(info: Mapping[str, Any]) -> dict[str, float]:
    """Utilisation per window from ``unifiedWindows`` and the event's own window."""
    windows = info.get("unifiedWindows")
    pairs = [
        (name, w.get("utilization"))
        for name, w in (windows.items() if isinstance(windows, Mapping) else [])
        if isinstance(w, Mapping)
    ]
    pairs.append((info.get("rateLimitType"), info.get("utilization")))
    return {
        name: float(value)
        for name, value in pairs
        if isinstance(name, str) and isinstance(value, int | float) and not isinstance(value, bool)
    }


def merge_utilization(*parts: Mapping[str, float]) -> dict[str, float]:
    """Per window, the highest value."""
    merged: dict[str, float] = {}
    for part in parts:
        for name, value in part.items():
            merged[name] = max(value, merged.get(name, value))
    return merged


def update_billing(billing: Billing, info: Mapping[str, Any]) -> Billing:
    """Fold one ``rate_limit_event``'s raw ``rate_limit_info`` (camelCase, as the CLI sends it)."""
    resets_at = info.get("resetsAt")
    in_use = info.get("isUsingOverage")
    return Billing(
        events=billing.events + 1,
        status=_text(info.get("status")),
        overage_status=_text(info.get("overageStatus")),
        overage_disabled_reason=_text(info.get("overageDisabledReason")),
        using_overage=billing.using_overage or in_use is True,
        overage_unconfirmed=billing.overage_unconfirmed or in_use is not False,
        overage_in_use=billing.overage_in_use or overage_in_use(info),
        overage_fields={**billing.overage_fields, **watched_fields(info)},
        overage_signals=sorted({*billing.overage_signals, *use_signals(info)}),
        utilization={**billing.utilization, **_windows(info)},
        resets_at=resets_at if isinstance(resets_at, int) else billing.resets_at,
    )


def merge_billing(items: Sequence[Billing]) -> Billing:
    """Several sessions' states: any paid or unconfirmed overage wins, the highest utilisation
    per window, the least safe overage and limit status."""
    seen = [b for b in items if b.events]
    return _merged(seen) if seen else Billing()


def _least_safe(values: list[str | None], safe: str) -> str | None:
    """The first value other than ``safe`` (``safe`` when all are)."""
    return next((v for v in values if v != safe), safe)


#: Flags that stay set once any session saw them.
STICKY_FLAGS = ("using_overage", "overage_unconfirmed", "overage_in_use")


def _overage_merged(seen: Sequence[Billing]) -> dict[str, Any]:
    """Paid-usage signals of several sessions: any one counts."""
    flags: dict[str, Any] = {f: any(getattr(b, f) for b in seen) for f in STICKY_FLAGS}
    flags["overage_fields"] = {k: v for b in seen for k, v in b.overage_fields.items()}
    flags["overage_signals"] = sorted({n for b in seen for n in b.overage_signals})
    return flags


def _merged(seen: Sequence[Billing]) -> Billing:
    statuses = [b.status for b in seen]
    return seen[-1].model_copy(
        update={
            "events": sum(b.events for b in seen),
            "status": "rejected" if "rejected" in statuses else statuses[-1],
            "overage_status": _least_safe([b.overage_status for b in seen], "rejected"),
            **_overage_merged(seen),
            "utilization": merge_utilization(*(b.utilization for b in seen)),
        }
    )


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def paid_usage_problem(billing: Billing) -> str | None:
    """Guard 4: paid overage used, possible, or not confirmed unused."""
    if billing.using_overage:
        return "the subscription reported isUsingOverage=true (paid extra usage)"
    if billing.overage_in_use:
        return "the subscription reported overageInUse other than false (paid extra usage)"
    if billing.overage_signals:
        return (
            f"unknown overage/credit fields signal use: {', '.join(billing.overage_signals)} "
            "(fail closed)"
        )
    if not billing.events:
        return None
    if billing.overage_unconfirmed:
        return "isUsingOverage was not exactly false: paid extra usage cannot be ruled out"
    if billing.overage_status != "rejected":
        return (
            f"overageStatus is {billing.overage_status!r}, not 'rejected': paid extra usage "
            "would be possible. Turn extra usage off for this account before running the suite."
        )
    return None


def missing_windows(billing: Billing) -> list[str]:
    return [w for w in USAGE_WINDOWS if w not in billing.utilization]


def unverified_problem(billing: Billing) -> str | None:
    """Why the subscription state is not verified yet (``None`` when it is)."""
    if billing.events == 0:
        return "no rate_limit_event arrived: billing state not verified"
    missing = missing_windows(billing)
    return f"utilisation of {missing} unknown: billing state not verified" if missing else None


def run_verdict(billing: Billing) -> tuple[str, str] | None:
    """Guard 4 after a run: ``(status, detail)`` when the suite must stop, else ``None``."""
    problem = paid_usage_problem(billing)
    if problem is not None:
        return "PAID_USAGE_BLOCKED", problem
    unverified = unverified_problem(billing)
    if unverified is not None:
        return "BILLING_NOT_VERIFIED", unverified
    if billing.status == "rejected":
        return "LIMIT_REACHED", "the subscription usage limit is reached"
    return None


def usage_ceiling_problem(billing: Billing, ceiling: float) -> str | None:
    """Guard 5: keep the owner's own allowance (checked before each new run)."""
    over = {
        w: billing.utilization[w]
        for w in USAGE_WINDOWS
        if billing.utilization.get(w, 0.0) > ceiling
    }
    if over:
        shown = ", ".join(f"{w}={v:.2f}" for w, v in over.items())
        return f"subscription utilisation above the ceiling {ceiling:.2f}: {shown}"
    return None
