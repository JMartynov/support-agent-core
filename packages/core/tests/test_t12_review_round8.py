"""T-12 review round 8: regression tests (failed on 464432b unless marked as a guard)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from saf_adapter_sdk import AdapterConfigError
from saf_core.config import load_config, load_core_settings
from saf_core.reliability import AuditTrailWriter, AuditZeroPIIViolationError, WriteReconciler
from t12_testkit import TENANT, Remote, key, make_db, rig, run, step


def _settings(tmp_path: Path, policy: dict[str, Any]) -> Any:
    (tmp_path / "policy.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    (tmp_path / "saf.yaml").write_text(
        yaml.safe_dump({"core": {"policy_files": ["policy.yaml"]}}), encoding="utf-8"
    )
    return load_core_settings(load_config(tmp_path / "saf.yaml", env={}))


# ------------------------------------------------------------------ R8-1
@pytest.mark.parametrize(
    ("policy", "named"),
    [
        ({"topics": {"account access": {"risk": "HIGH"}}}, "account access"),
        ({"topic_keywords": {"zugang_zurücksetzen": ["passwort"]}}, "zugang_zurücksetzen"),
        ({"stop_topics_high": ["s" + "x" * 53]}, "s" + "x" * 53),  # "stop_topic:" + 54 > 64
        ({"topic_flags": {"general": ["needs review"]}}, "needs review"),
    ],
)
def test_r8_1_non_label_topic_names_fail_at_load(
    tmp_path: Path, policy: dict[str, Any], named: str
) -> None:
    with pytest.raises(AdapterConfigError) as err:
        _settings(tmp_path, policy)
    assert named in str(err.value) and "label" in str(err.value)


def test_r8_1_non_label_flag_in_settings_is_refused() -> None:
    """Was dropped silently at run time (T-06); now refused when the settings are built."""
    from core_testkit import settings

    bad = {"topic_flags": {"licensing_transfer": ["verify_contract_owner", "Bad Name!"]}}
    with pytest.raises(ValueError, match="Bad Name!"):
        settings(policy=bad)


def test_r8_1_label_names_load(tmp_path: Path) -> None:
    """Guard: labels as the real policies use them still load (also 53-char stop topics)."""
    core = _settings(
        tmp_path,
        {
            "topics": {"connectivity_dns": {"risk": "LOW"}, "access_reset": {"risk": "HIGH"}},
            "stop_topics_high": ["access_reset", "s" + "x" * 52],
            "topic_keywords": {"connectivity_dns": ["querySrv", "ENOTFOUND"]},
            "topic_flags": {"access_reset": ["identity_check"]},
        },
    )
    assert "connectivity_dns" in core.allowed_topics


# ------------------------------------------------------------------ nit 1
@pytest.mark.parametrize(
    "label",
    ["AKIA" + "FAKE0123456789AB", "card:4111-1111-1111-1111"],  # built at run time
)
def test_nit_label_fields_still_get_key_and_card_checks(tmp_path: Path, label: str) -> None:
    with pytest.raises(AuditZeroPIIViolationError):
        AuditTrailWriter(make_db(tmp_path)).append(TENANT, "BLOCK", {"flags": [label]})


# ------------------------------------------------------------------ nit 2
def test_nit_renew_lease_needs_an_unexpired_lease(tmp_path: Path) -> None:
    r = rig(tmp_path, lease_sec=30)
    r.ledger.acquire(key(), "h", "saf-corr-0")
    r.clock.advance(31)  # expired: another worker may already be recovering the row
    assert r.ledger.renew_lease(key()) is False


def test_nit_recovery_rechecks_the_lease_in_the_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale list of expired rows must not move a freshly re-leased PENDING step."""
    r = rig(tmp_path, lease_sec=30)
    stale = [key()]  # listed while the first lease was expired
    with pytest.raises(type(rejected_error())):
        run(r.reconciler().execute(step(Remote(fail_with=rejected_error()))))
    assert r.status() == "FAILED"
    r.ledger.acquire(key(), step(Remote()).payload_hash, "saf-corr-0")  # fresh lease
    monkeypatch.setattr(r.ledger, "expired_pending", lambda _now: stale)
    moved = WriteReconciler(r.ledger, r.reconciler().settings).recover_expired_leases()
    assert moved == [] and r.status() == "PENDING"


def rejected_error() -> Exception:
    from t12_testkit import rejected

    return rejected()
