"""T-12 review round 9: regression tests (each failed on d1d2ba7)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
import yaml
from core_testkit import Harness, rule_based, ticket
from saf_adapter_sdk import AdapterConfigError
from saf_core.config import load_config, load_core_settings
from saf_core.reliability import WriteReconciler
from t12_testkit import FakeClock, key, rig

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."


def test_token_like_topic_name_is_refused_at_load(tmp_path: Path) -> None:
    """A label-shaped name the audit would refuse as an API token fails at load already."""
    name = "pk_" + "partner_account_tier2"
    (tmp_path / "policy.yaml").write_text(
        yaml.safe_dump({"topics": {name: {"risk": "LOW"}}}), encoding="utf-8"
    )
    (tmp_path / "saf.yaml").write_text(
        yaml.safe_dump({"core": {"policy_files": ["policy.yaml"]}}), encoding="utf-8"
    )
    with pytest.raises(AdapterConfigError, match="api_token"):
        load_core_settings(load_config(tmp_path / "saf.yaml", env={}))


def test_missing_human_queue_is_logged_as_an_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    h = Harness(
        tmp_path,
        [ticket("t_q", "Cannot connect", SRV)],
        llm=rule_based(),
        faults=["write_timeout_before_commit"],
    )
    h.runner.sleep = FakeClock().sleep
    assert h.runner.human_queue is None
    with caplog.at_level(logging.WARNING):
        assert h.run("t_q", "ev1").outcome == "AMBIGUOUS"
    errors = [r for r in caplog.records if "no human queue" in r.getMessage()]
    assert errors and all(r.levelno == logging.ERROR for r in errors)


def test_recover_expired_leases_counts_only_rows_it_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = rig(tmp_path, lease_sec=30)
    r.ledger.acquire(key(), "h", "saf-corr-0")
    r.clock.advance(31)
    first = WriteReconciler(r.ledger, r.reconciler().settings)
    stale = r.ledger.expired_pending(r.clock())  # listed by a second worker too
    assert first.recover_expired_leases() == [key()]
    second = WriteReconciler(r.ledger, r.reconciler().settings)
    monkeypatch.setattr(second.ledger, "expired_pending", lambda _now: stale)
    assert second.recover_expired_leases() == []  # already moved by the first worker
