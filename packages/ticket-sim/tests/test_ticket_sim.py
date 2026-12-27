"""ticket-sim harness tests (T-05): generic CLI over a dummy sim backend, local DB cleanup."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import pytest
from saf_adapter_sdk import (
    CleanupReport,
    MetadataPatch,
    RunManifest,
    TicketSystemAdapter,
    VerifyReport,
)
from saf_adapter_sdk.fake_adapter import FakeAdapter, sample_tickets
from saf_core.identity import core_build
from saf_storage_sqlite import TABLES, append_decision, init_db
from saf_ticket_sim import cli
from saf_ticket_sim.cases import SimCase, load_cases
from saf_ticket_sim.localdb import cleanup_tenant, seed_audit_events, tenant_for


def _local_fs(_path: Path) -> str:
    return "ext4"


def _case(case_id: str, **extra: Any) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "ticket": {"subject": "Synthetic", "body": "A synthetic body that is long enough to probe"},
        "thread": [{"body": "Second synthetic message, also long enough to probe"}],
        "audit_events": [{"event_type": "status_change", "offset_hours": -2}],
        "expect": {},
        **extra,
    }


def _cases(rows: list[dict[str, Any]]) -> list[SimCase]:
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "s.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        return load_cases(p)


@pytest.fixture
def suite(tmp_path: Path) -> Path:
    path = tmp_path / "suite.jsonl"
    rows = [
        _case("c1"),
        _case("c2"),
        _case(
            "c3",
            fault_injection="occ_version_bump",
            expect={"expected_policy": "STALE_CONTEXT_ABORT"},
        ),
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return path


class _FaultPerTicket(FakeAdapter):
    """Bumps a ticket's version right before the agent's first note write, once (OCC fault):
    a human edit between read and write, however often the ticket was read before."""

    def __init__(self, bump: set[str]) -> None:
        super().__init__(tickets=sample_tickets())
        self._to_bump = set(bump)

    async def add_internal_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None = None
    ) -> Any:
        if ticket_id in self._to_bump:
            self._to_bump.discard(ticket_id)
            await super().update_metadata(
                ticket_id, MetadataPatch(priority_ref="high"), "occ-bump", mode="apply"
            )
        return await super().add_internal_note(ticket_id, body, correlation_id, expected_version)


class DummyBackend:
    """A sim backend with no helpdesk behind it: the harness must work with any plugin."""

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.cleaned = False
        self.seeded = False
        self._adapter = _FaultPerTicket({"t3"})

    async def seed(self, fixtures: Path, run_id: str) -> RunManifest:
        self.seeded = True
        created = [
            {"kind": "tickets", "id": f"t{i}", "case_id": c.case_id}
            for i, c in enumerate(load_cases(fixtures), start=1)
        ]
        return RunManifest(run_id=run_id, backend="dummy", created=created)

    async def verify(self, manifest: RunManifest, expectations: dict[str, Any]) -> VerifyReport:
        return VerifyReport(run_id=manifest.run_id, passed=list(expectations["cases"]))

    async def cleanup(self, manifest: RunManifest) -> CleanupReport:
        self.cleaned = True
        return CleanupReport(run_id=manifest.run_id, removed=len(manifest.created))

    def adapter(self) -> TicketSystemAdapter:
        return self._adapter


@pytest.fixture
def dummy(monkeypatch: pytest.MonkeyPatch) -> list[DummyBackend]:
    made: list[DummyBackend] = []

    def load(name: str, config: dict[str, Any]) -> DummyBackend:
        assert name == "dummy"
        made.append(DummyBackend(dict(config)))
        return made[-1]

    monkeypatch.setattr(cli, "load_sim_backend", load)
    return made


def test_all_runs_seed_run_verify_cleanup(
    tmp_path: Path, suite: Path, dummy: list[DummyBackend], capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(
        [
            "all",
            "--adapter",
            "dummy",
            "--fixtures",
            str(suite),
            "--run-id",
            "r1",
            "--state-dir",
            str(tmp_path / "state"),
            "--set",
            "seed_limit=3",
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 0, out
    assert out["run"] == {"c1": "SUCCEEDED", "c2": "SUCCEEDED", "c3": "STALE_CONTEXT_ABORT"}
    assert out["seeded"] == 3 and out["audit_events"] == 3
    assert out["verify"]["failed"] == {}
    assert dummy[0].cleaned and dummy[0].config["seed_limit"] == 3
    assert dummy[0].config["backend"] == "emulator" and dummy[0].config["allow_live"] is False
    assert not (tmp_path / "state" / "run_results_r1.json").exists()


def test_unknown_plugin_is_a_clear_error(
    tmp_path: Path, suite: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(
        [
            "seed",
            "--adapter",
            "no-such-plugin",
            "--fixtures",
            str(suite),
            "--state-dir",
            str(tmp_path / "s"),
        ]
    )
    assert code == 2
    assert "no-such-plugin" in capsys.readouterr().err


def test_verify_fails_when_an_expectation_is_missed(
    tmp_path: Path, dummy: list[DummyBackend], capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "suite.jsonl"
    path.write_text(
        json.dumps(_case("c1", expect={"expected_ledger_status": "AMBIGUOUS"})), encoding="utf-8"
    )
    code = cli.main(
        [
            "all",
            "--adapter",
            "dummy",
            "--fixtures",
            str(path),
            "--run-id",
            "r2",
            "--state-dir",
            str(tmp_path / "state"),
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 1
    assert out["verify"]["failed"] == {"c1:ledger_status": "SUCCEEDED != AMBIGUOUS"}


def test_harness_flags_personal_data_in_logs() -> None:
    cases = _cases([_case("c1")])
    lines = ["note for jane@example.test", "A synthetic body that is long enough to probe"]
    failed = cli.harness_checks(cases, {}, lines, secrets=["pat-na1-FAKE"])
    assert {"logs:email", "logs:body", "c1:ran"} <= set(failed)
    assert "logs:secret" in cli.harness_checks(cases, {}, ["x pat-na1-FAKE y"], ["pat-na1-FAKE"])


def test_bad_fixture_line_names_the_line(tmp_path: Path) -> None:
    p = tmp_path / "bad.jsonl"
    p.write_text('{"case_id": "c1", "ticket": {}}\n{"no": "case"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="bad.jsonl:2"):
        load_cases(p)


# ------------------------------------------------------------------------- TC-05-15


def _fill_all_tables(conn: sqlite3.Connection, tenant: str) -> None:
    now = "2026-12-21T00:00:00+00:00"
    conn.execute("INSERT INTO ticket_shadow (tenant_id, ticket_id) VALUES (?, 'tk')", (tenant,))
    conn.execute(
        "INSERT INTO execution_ledger (tenant_id, idempotency_key, step_index, payload_hash, "
        "correlation_id, status, created_at, updated_at) "
        "VALUES (?, 'k', 0, 'h', 'c', 'PENDING', ?, ?)",
        (tenant, now, now),
    )
    conn.execute(
        "INSERT INTO customer_facts (tenant_id, subject_ref, fact_key, fact_value, "
        "source_of_truth, updated_at) VALUES (?, 's', 'k', 'v', 'crm', ?)",
        (tenant, now),
    )
    append_decision(conn, tenant_id=tenant, decision_type="smoke", decision={"n": 1})


def _counts(conn: sqlite3.Connection, tenant: str) -> dict[str, int]:
    return {
        t: conn.execute(
            f"SELECT COUNT(*) FROM {t} WHERE tenant_id = ?",  # noqa: S608
            (tenant,),
        ).fetchone()[0]
        for t in TABLES
    }


@pytest.mark.parametrize("test_mode", [False, True])
def test_tc_05_15_db_cleanup_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, test_mode: bool
) -> None:
    if test_mode:
        monkeypatch.setenv("SAF_TEST_MODE", "1")
    else:
        monkeypatch.delenv("SAF_TEST_MODE", raising=False)
    db = init_db(tmp_path / "sim.db", fs_type_detector=_local_fs)
    conn = db.connect("ledger")
    tenant, other = tenant_for("r1"), tenant_for("r2")
    for t in (tenant, other):
        _fill_all_tables(conn, t)
    assert seed_audit_events(db, "r1", _cases([_case("c1")]), {"c1": "tk"}) == 1
    blobs = tmp_path / "blobs" / "r1"
    blobs.mkdir(parents=True)
    (blobs / "a.bin").write_bytes(b"x")

    removed = cleanup_tenant(db, "r1", blobs)

    after = _counts(conn, tenant)
    assert after["audit_trail_decisions"] == (0 if test_mode else 1)
    assert all(n == 0 for t, n in after.items() if t != "audit_trail_decisions")
    assert ("audit_trail_decisions" in removed) is test_mode
    assert _counts(conn, other)["audit_trail_decisions"] == 1  # other tenants untouched
    assert _counts(conn, other)["customer_facts"] == 1
    assert not blobs.exists()
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"audit_trail_decisions_no_update", "audit_trail_decisions_no_delete"} <= names
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM audit_trail_decisions")


# ------------------------------------------------------------------------- review round 1


def test_set_cannot_switch_on_live_mode(
    tmp_path: Path, suite: Path, dummy: list[DummyBackend]
) -> None:
    with pytest.raises(SystemExit, match="allow_live"):
        cli.main(
            [
                "seed",
                "--adapter",
                "dummy",
                "--fixtures",
                str(suite),
                "--state-dir",
                str(tmp_path / "s"),
                "--set",
                "allow_live=true",
            ]
        )
    assert dummy == []


@pytest.mark.parametrize("run_id", ["..", "../..", "a/b", "x" * 65])
def test_run_id_from_a_manifest_is_validated(
    tmp_path: Path, dummy: list[DummyBackend], run_id: str
) -> None:
    state = tmp_path / "state"
    (state / "blobs").mkdir(parents=True)
    keep = state / "keep.txt"
    keep.write_text("x", encoding="utf-8")
    manifest = tmp_path / "m.json"
    manifest.write_text(
        RunManifest(run_id=run_id, backend="dummy").model_dump_json(), encoding="utf-8"
    )
    code = cli.main(
        ["cleanup", "--adapter", "dummy", "--manifest", str(manifest), "--state-dir", str(state)]
    )
    assert code == 2 and keep.exists() and dummy[0].cleaned is False


def test_emergency_cleanup_clears_the_given_manifest(
    tmp_path: Path, dummy: list[DummyBackend], capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = tmp_path / "m.json"
    created = [{"kind": "tickets", "id": "t1", "case_id": "c1"}]
    manifest.write_text(
        RunManifest(run_id="r9", backend="dummy", created=created).model_dump_json(),
        encoding="utf-8",
    )
    code = cli.main(
        [
            "cleanup",
            "--adapter",
            "dummy",
            "--manifest",
            str(manifest),
            "--state-dir",
            str(tmp_path / "state"),
        ]
    )
    assert code == 0, capsys.readouterr()
    assert RunManifest.model_validate_json(manifest.read_text(encoding="utf-8")).created == []


class _LostWrite(FakeAdapter):
    """The write times out and the note cannot be found afterwards."""

    def __init__(self) -> None:
        super().__init__(tickets=sample_tickets())

    async def add_internal_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None = None
    ) -> Any:
        from saf_adapter_sdk import WriteTimeoutUnknownOutcome

        raise WriteTimeoutUnknownOutcome(correlation_id)


def test_unreconciled_timeout_is_ambiguous(tmp_path: Path) -> None:
    import asyncio

    from saf_ticket_sim.runner import run_case

    db = init_db(tmp_path / "x.db", fs_type_detector=_local_fs)
    result = asyncio.run(run_case(_LostWrite(), db, "r1", "c1", "t1"))
    assert result.outcome == "AMBIGUOUS" and result.repeat_already_existed is None
    row = db.connect().execute("SELECT status FROM execution_ledger").fetchone()
    assert row[0] == "AMBIGUOUS"


def test_plugin_named_secrets_are_checked(
    tmp_path: Path,
    suite: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import logging

    class Leaky(DummyBackend):
        def log_secrets(self) -> list[str]:
            return ["pat-na1-FAKE-SECRET"]

        async def seed(self, fixtures: Path, run_id: str) -> RunManifest:
            logging.getLogger("leaky").warning("token pat-na1-FAKE-SECRET")
            return await super().seed(fixtures, run_id)

    monkeypatch.setattr(cli, "load_sim_backend", lambda _n, c: Leaky(dict(c)))
    code = cli.main(
        [
            "all",
            "--adapter",
            "dummy",
            "--fixtures",
            str(suite),
            "--run-id",
            "r5",
            "--state-dir",
            str(tmp_path / "state"),
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and "logs:secret" in out["verify"]["failed"]


# ------------------------------------------------------------------------- review round 2


class _Refusing(FakeAdapter):
    """Access is refused before any request, like a plugin's portal guard."""

    def __init__(self) -> None:
        super().__init__(tickets=sample_tickets())

    async def get_ticket_bundle(self, ticket_id: str) -> Any:
        from saf_adapter_sdk import AuthError

        raise AuthError("portal is not an allowed sandbox")


def test_refused_access_stops_run_with_exit_3(
    tmp_path: Path,
    suite: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """N-1: a refused run must not look like success to scripts and CI."""

    class Refusing(DummyBackend):
        def adapter(self) -> TicketSystemAdapter:
            return _Refusing()

    monkeypatch.setattr(cli, "load_sim_backend", lambda _n, c: Refusing(dict(c)))
    state = tmp_path / "state"
    manifest = tmp_path / "m.json"
    created = [{"kind": "tickets", "id": "t1", "case_id": "c1"}]
    manifest.write_text(
        RunManifest(run_id="r1", backend="dummy", created=created).model_dump_json(),
        encoding="utf-8",
    )
    code = cli.main(
        [
            "run",
            "--adapter",
            "dummy",
            "--fixtures",
            str(suite),
            "--manifest",
            str(manifest),
            "--state-dir",
            str(state),
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 3 and "AuthError" in out["error"]


def test_manifest_is_kept_when_cleanup_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """L2: with cleanup warnings, the emergency manifest stays for another attempt."""

    class Warning(DummyBackend):
        async def cleanup(self, manifest: RunManifest) -> CleanupReport:
            return CleanupReport(run_id=manifest.run_id, removed=0, warnings=["not listed"])

    monkeypatch.setattr(cli, "load_sim_backend", lambda _n, c: Warning(dict(c)))
    manifest = tmp_path / "m.json"
    created = [{"kind": "tickets", "id": "t1", "case_id": "c1"}]
    manifest.write_text(
        RunManifest(run_id="r2", backend="dummy", created=created).model_dump_json(),
        encoding="utf-8",
    )
    cli.main(
        [
            "cleanup",
            "--adapter",
            "dummy",
            "--manifest",
            str(manifest),
            "--state-dir",
            str(tmp_path / "state"),
        ]
    )
    capsys.readouterr()
    assert RunManifest.model_validate_json(manifest.read_text(encoding="utf-8")).created


class _NoDedup(FakeAdapter):
    """Every write creates a new note: the repeat is not deduplicated."""

    def __init__(self) -> None:
        super().__init__(tickets=sample_tickets())

    async def add_internal_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None = None
    ) -> Any:
        result = await super().add_internal_note(ticket_id, body, correlation_id)
        return result.model_copy(update={"already_existed": False})


def test_missing_idempotency_fails_verify(
    tmp_path: Path,
    suite: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class NoDedup(DummyBackend):
        def adapter(self) -> TicketSystemAdapter:
            return _NoDedup()

    monkeypatch.setattr(cli, "load_sim_backend", lambda _n, c: NoDedup(dict(c)))
    code = cli.main(
        [
            "all",
            "--adapter",
            "dummy",
            "--fixtures",
            str(suite),
            "--run-id",
            "r3",
            "--state-dir",
            str(tmp_path / "state"),
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 1
    assert any(k.endswith(":idempotent") for k in out["verify"]["failed"])


def test_t06_agent_core_runs_the_fsm(
    tmp_path: Path, suite: Path, dummy: list[DummyBackend], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-06 step 43: ``--agent core`` drives the saf_core FSM with FakeLLMClient (no network)."""
    (tmp_path / "policy.yaml").write_text(
        json.dumps({"topics": {"general": {"risk": "LOW"}}}), encoding="utf-8"
    )
    config = tmp_path / "saf.yaml"
    config.write_text(
        json.dumps(
            {
                "core": {"policy_files": ["policy.yaml"], "acl_scopes": ["support"]},
                "fake_llm": {"invent_entities": {"c2": ["KB-9999"]}},
            }
        ),
        encoding="utf-8",
    )
    state = tmp_path / "state"
    code = cli.main(
        [
            "all",
            "--adapter",
            "dummy",
            "--fixtures",
            str(suite),
            "--run-id",
            "r_core",
            "--state-dir",
            str(state),
            "--agent",
            "core",
            "--agent-config",
            str(config),
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 0, out
    assert out["run"] == {"c1": "SUCCEEDED", "c2": "SUCCEEDED", "c3": "STALE_CONTEXT_ABORT"}
    assert out["agent"]["mode"] == "core" and out["agent"]["llm"] == "fake"
    details = json.loads((state / "run_agent_r_core.json").read_text(encoding="utf-8"))
    assert details["c1"]["action"] == "AUTO_INTERNAL_NOTE" and details["c1"]["topic"] == "general"
    assert details["c1"]["llm_calls"] >= 2
    assert {d["llm_mode"] for d in details.values()} == {"fake"}  # review round 5
    identities = [d["config_identity"] for d in details.values()]  # issue #241
    assert identities[0]["core_commit"] == core_build().commit and identities[0]["models"]
    assert all(one == identities[0] for one in identities)
    # c2's fake drafts invent an id: the grounding verifier pauses it instead of auto-noting
    assert details["c2"]["action"] == "HITL_PAUSE"
    assert "ungrounded_entities" in details["c2"]["reasons"]
    # c1 and c2 one note each (the replay wrote nothing) + the injected human edit of t3
    assert dummy[0]._adapter.post_calls == 3


def _core_args(tmp_path: Path, suite: Path, config: Path, *extra: str) -> list[str]:
    return [
        "all",
        "--adapter",
        "dummy",
        "--fixtures",
        str(suite),
        "--run-id",
        "r_bad",
        "--state-dir",
        str(tmp_path / "state"),
        "--agent",
        "core",
        "--agent-config",
        str(config),
        *extra,
    ]


def test_bad_agent_config_stops_before_seeding(
    tmp_path: Path, suite: Path, dummy: list[DummyBackend], capsys: pytest.CaptureFixture[str]
) -> None:
    """Review round 2 #11: config and LLM client are checked before anything is seeded."""
    config = tmp_path / "saf.yaml"
    config.write_text(json.dumps({"llm": {"provider": "no_such_provider"}}), encoding="utf-8")
    code = cli.main(_core_args(tmp_path, suite, config, "--llm", "config"))
    assert code == 2
    assert "AgentSetupError" in capsys.readouterr().err
    assert not dummy[0].seeded and not dummy[0].cleaned


def test_agent_crash_still_cleans_up_and_prints_the_summary(
    tmp_path: Path, suite: Path, dummy: list[DummyBackend], capsys: pytest.CaptureFixture[str]
) -> None:
    """Review round 2 #11: an error inside the run step never leaves sandbox records behind."""
    (tmp_path / "policy.yaml").write_text(json.dumps({"topics": {}}), encoding="utf-8")
    config = tmp_path / "saf.yaml"
    config.write_text(json.dumps({"core": {"policy_files": ["policy.yaml"]}}), encoding="utf-8")
    from saf_ticket_sim import agent

    async def boom(*_args: Any) -> Any:
        raise RuntimeError("defect")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(agent, "run_core_cases", boom)
        code = cli.main(_core_args(tmp_path, suite, config))
    out = json.loads(capsys.readouterr().out)
    assert code == 3 and out["error"].startswith("RuntimeError")
    assert dummy[0].cleaned and out["cleanup"]["removed"] == 3
