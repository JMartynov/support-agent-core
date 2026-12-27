"""``ticket-sim`` command line (T-05 section 5).

    ticket-sim all --adapter <plugin> --backend emulator --fixtures suite.jsonl --run-id r1
    ticket-sim cleanup --adapter <plugin> --backend live --allow-live-sandbox \\
        --config sandbox.yaml --manifest state/run_manifest_r1.json

Plugin-specific settings go through ``--config`` and ``--set key=value``; the harness passes them
to the plugin's ``create_sim_backend`` unchanged.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from saf_adapter_sdk import (
    AdapterError,
    AdapterRegistryError,
    RunManifest,
    SimBackend,
    TicketSystemAdapter,
)
from saf_adapter_sdk.email_address import EMAIL
from saf_adapter_sdk.registry import load_sim_backend
from saf_storage_sqlite import Database, init_db

from .cases import SimCase, load_cases
from .localdb import cleanup_tenant, seed_audit_events
from .runner import CaseResult, run_case

log = logging.getLogger("saf_ticket_sim")


class AgentSetupError(Exception):
    """``--agent core``: the agent config or LLM client is invalid (nothing was seeded)."""


RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
#: Keys the harness owns; ``--set`` must not override them (e.g. switch on live mode).
RESERVED_KEYS = frozenset(
    {
        "backend",
        "allow_live",
        "state_dir",
        "gdpr_delete_contacts",
        "config_file",
        "crm_file",
        "knowledge_file",
    }
)
MIN_TEXT_PROBE = 24


class LogCapture(logging.Handler):
    """Keeps every log message of the run for the zero-PII check (NFR-05-02)."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="ticket-sim")
    parser.add_argument("command", choices=["seed", "run", "verify", "cleanup", "all"])
    parser.add_argument("--adapter", required=True, help="plugin name (saf.sim_backends)")
    parser.add_argument("--backend", default="emulator", help="plugin backend, e.g. emulator|live")
    parser.add_argument(
        "--allow-live-sandbox",
        "--allow-live",
        dest="allow_live",
        action="store_true",
        help="permit a live test system (plugin guards it)",
    )
    parser.add_argument("--config", type=Path, help="plugin configuration file")
    parser.add_argument("--fixtures", type=Path, help="suite JSONL (T-03 format)")
    parser.add_argument("--knowledge", type=Path)
    parser.add_argument("--crm", type=Path)
    parser.add_argument(
        "--audit", type=Path, help="accepted for compatibility; events are read from the suite"
    )
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--manifest", type=Path, help="existing run manifest (cleanup/verify)")
    parser.add_argument("--state-dir", type=Path, default=Path("state"))
    parser.add_argument("--db", type=Path, help="local SQLite file (default: <state>/sim.db)")
    parser.add_argument("--gdpr-delete-contacts", action="store_true")
    parser.add_argument(
        "--agent",
        choices=["smoke", "core"],
        default="smoke",
        help="run step: built-in smoke note (default) or the saf_core FSM (T-06)",
    )
    parser.add_argument("--agent-config", type=Path, help="saf.yaml with the core section")
    parser.add_argument(
        "--llm",
        choices=["fake", "config"],
        default="fake",
        help="--agent core: FakeLLMClient (default, no network) or the llm block of the config",
    )
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="extra plugin setting (JSON values allowed)",
    )
    return parser.parse_args(argv)


def backend_config(args: argparse.Namespace) -> dict[str, Any]:
    config: dict[str, Any] = {
        "backend": args.backend,
        "allow_live": args.allow_live,
        "state_dir": str(args.state_dir),
        "gdpr_delete_contacts": args.gdpr_delete_contacts,
    }
    for key, value in (
        ("config_file", args.config),
        ("crm_file", args.crm),
        ("knowledge_file", args.knowledge),
    ):
        if value is not None:
            config[key] = str(value)
    for item in args.set:
        key, sep, raw = item.partition("=")
        if not sep:
            raise SystemExit(f"--set needs KEY=VALUE, got {item!r}")
        if key in RESERVED_KEYS:
            raise SystemExit(f"--set cannot change {key!r}; use the matching option")
        try:
            config[key] = json.loads(raw)
        except json.JSONDecodeError:
            config[key] = raw
    return config


def _tickets(manifest: RunManifest) -> dict[str, str]:
    return {e["case_id"]: e["id"] for e in manifest.created if e.get("kind") == "tickets"}


def _results_path(state_dir: Path, run_id: str) -> Path:
    return state_dir / f"run_results_{run_id}.json"


def harness_checks(
    cases: list[SimCase], results: dict[str, CaseResult], log_lines: list[str], secrets: list[str]
) -> dict[str, str]:
    """Checks the harness can make itself; returns failed check → reason."""
    failed: dict[str, str] = {}
    for case in cases:
        result = results.get(case.case_id)
        if result is None:
            failed[f"{case.case_id}:ran"] = "no run result"
            continue
        want = case.expect.get("expected_ledger_status")
        if want is not None and result.outcome != want:
            failed[f"{case.case_id}:ledger_status"] = f"{result.outcome} != {want}"
        if case.expect.get("expected_policy") == "STALE_CONTEXT_ABORT" and (
            result.outcome != "STALE_CONTEXT_ABORT"
        ):
            failed[f"{case.case_id}:stale_context"] = result.outcome
        if result.outcome == "SUCCEEDED" and result.repeat_already_existed is not True:
            failed[f"{case.case_id}:idempotent"] = "repeat write was not deduplicated"
        if case.fault_injection is None and result.outcome != "SUCCEEDED":
            failed[f"{case.case_id}:note"] = f"{result.outcome} ({result.error})"
    text = "\n".join(log_lines)
    if EMAIL.search(text):
        failed["logs:email"] = "an e-mail address was logged"
    if any(s and s in text for s in secrets):
        failed["logs:secret"] = "a secret was logged"
    probes = [
        t.strip()[:MIN_TEXT_PROBE]
        for c in cases
        for t in c.texts
        if len(t.strip()) >= MIN_TEXT_PROBE
    ]
    if any(p in text for p in probes):
        failed["logs:body"] = "message text was logged"
    return failed


async def execute(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    capture = LogCapture()
    root = logging.getLogger()
    root.addHandler(capture)
    if root.level > logging.INFO or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)
    try:
        return await _execute(args, capture, started)
    finally:
        root.removeHandler(capture)


@dataclass
class _Session:
    """State of one CLI invocation shared by the steps."""

    args: argparse.Namespace
    backend: SimBackend
    db: Database
    run_id: str
    cases: list[SimCase]
    capture: LogCapture
    agent: Any = None  # saf_ticket_sim.agent.AgentSetup for --agent core
    manifest: RunManifest | None = None
    summary: dict[str, Any] = field(default_factory=dict)

    @property
    def state(self) -> Path:
        return Path(self.args.state_dir)

    def wants(self, *commands: str) -> bool:
        return self.args.command in commands


async def _execute(args: argparse.Namespace, capture: LogCapture, started: float) -> int:
    state: Path = args.state_dir
    state.mkdir(parents=True, exist_ok=True)
    db: Database = init_db(args.db or state / "sim.db")
    try:
        backend: SimBackend = load_sim_backend(args.adapter, backend_config(args))
        agent = _prepare_agent(args)  # config and LLM client are checked before any seed
    except (AdapterRegistryError, AdapterError, AgentSetupError) as exc:
        print(f"ticket-sim: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    manifest: RunManifest | None = None
    if args.manifest is not None:
        manifest = RunManifest.model_validate_json(args.manifest.read_text(encoding="utf-8"))
    run_id = args.run_id or (manifest.run_id if manifest else f"run_{int(time.time())}")
    if not RUN_ID_RE.fullmatch(run_id) or (manifest is not None and manifest.run_id != run_id):
        print("ticket-sim: run id must match [A-Za-z0-9_-]{1,64} and the manifest", file=sys.stderr)
        return 2
    cases = load_cases(args.fixtures) if args.fixtures else []
    session = _Session(args, backend, db, run_id, cases, capture, agent, manifest)
    session.summary = {"run_id": run_id, "command": args.command}
    try:
        exit_code = await _drive(session)
    finally:
        closer = getattr(backend, "aclose", None)  # optional; not part of SimBackend v1
        if callable(closer):
            await closer()
    session.summary["seconds"] = round(time.perf_counter() - started, 3)
    print(json.dumps(session.summary, indent=2, sort_keys=True))
    return exit_code


def _prepare_agent(args: argparse.Namespace) -> Any:
    if args.agent != "core" or args.command not in ("run", "all"):
        return None
    from .agent import load_agent

    try:
        return load_agent(args.agent_config, args.llm)
    except Exception as exc:  # noqa: BLE001 - any config/model problem stops before seeding
        raise AgentSetupError(f"{type(exc).__name__}: {exc}") from None


async def _drive(s: _Session) -> int:
    """seed → run → verify, then cleanup in ``finally``: an error in a step (adapter, agent,
    model or an unexpected defect) is reported in the summary and never leaves records behind."""
    exit_code = 0
    try:
        await _seed_step(s)
        if s.manifest is None:
            s.manifest = _manifest_from_state(s.state, s.run_id)
        await _run_agent_step(s)
        exit_code = await _verify_step(s)
    except AdapterError as exc:
        s.summary["error"], exit_code = f"{type(exc).__name__}: {exc}", 3
    except Exception as exc:  # noqa: BLE001 - reported (type only), then cleaned up
        s.summary["error"], exit_code = f"{type(exc).__name__} (see the log)", 3
        log.exception("ticket-sim step failed")
    finally:
        exit_code = await _cleanup_guarded(s, exit_code)
    return exit_code


async def _seed_step(s: _Session) -> None:
    if not s.wants("seed", "all"):
        return
    if s.args.fixtures is None:
        raise SystemExit("--fixtures is required for seed")
    s.manifest = await s.backend.seed(s.args.fixtures, s.run_id)
    s.summary["seeded"] = len(s.manifest.created)
    s.summary["audit_events"] = seed_audit_events(s.db, s.run_id, s.cases, _tickets(s.manifest))


async def _run_agent_step(s: _Session) -> None:
    if not s.wants("run", "all"):
        return
    assert s.manifest is not None
    ran, extra = await _run_step(s, s.backend.adapter(), s.manifest)
    s.summary.update(extra)
    _results_path(s.state, s.run_id).write_text(
        json.dumps([r.to_dict() for r in ran], indent=2), encoding="utf-8"
    )
    s.summary["run"] = {r.case_id: r.outcome for r in ran}


async def _verify_step(s: _Session) -> int:
    if not s.wants("verify", "all"):
        return 0
    assert s.manifest is not None
    results_file = _results_path(s.state, s.run_id)
    results = {}
    if results_file.exists():
        rows = json.loads(results_file.read_text(encoding="utf-8"))
        results = {d["case_id"]: CaseResult(**d) for d in rows}
    expectations = {
        "cases": {c.case_id: {"expect": c.expect, "thread_count": c.thread_count} for c in s.cases}
    }
    report = await s.backend.verify(s.manifest, expectations)
    secrets = _secrets(s.backend)
    failed = dict(report.failed) | harness_checks(s.cases, results, s.capture.lines, secrets)
    s.summary["verify"] = {"passed": len(report.passed), "failed": failed}
    return 1 if failed else 0


async def _cleanup_guarded(s: _Session, exit_code: int) -> int:
    if not s.wants("cleanup", "all") or s.manifest is None:
        return exit_code
    try:
        await _cleanup_step(s, s.manifest)
    except AdapterError as exc:
        s.summary["cleanup_error"] = f"{type(exc).__name__}: {exc}"
        return 3
    return exit_code


async def _cleanup_step(s: _Session, manifest: RunManifest) -> None:
    cleanup = await s.backend.cleanup(manifest)
    blobs = (s.state / "blobs" / s.run_id).resolve()
    if not blobs.is_relative_to((s.state / "blobs").resolve()):
        raise SystemExit("blob directory escapes the state directory")
    s.summary["cleanup"] = {
        "removed": cleanup.removed,
        "warnings": cleanup.warnings,
        "local": cleanup_tenant(s.db, s.run_id, blobs),
    }
    if s.args.manifest is not None and not cleanup.warnings:  # emergency-cleanup file
        cleared = manifest.model_copy(update={"created": []})
        s.args.manifest.write_text(cleared.model_dump_json(indent=2), encoding="utf-8")
    _results_path(s.state, s.run_id).unlink(missing_ok=True)


async def _run_step(
    s: _Session, adapter: TicketSystemAdapter, manifest: RunManifest
) -> tuple[list[CaseResult], dict[str, Any]]:
    """Run the agent over the seeded tickets: the T-05 smoke note, or the core FSM (T-06)."""
    run_id, tickets, db = manifest.run_id, _tickets(manifest), s.db
    if s.agent is None:
        ran = [await run_case(adapter, db, run_id, c, t) for c, t in sorted(tickets.items())]
        return ran, {}
    from .agent import SimBatch, run_core_cases, write_details

    ran, details = await run_core_cases(s.agent, adapter, db, SimBatch(run_id, tickets))
    path = write_details(s.args.state_dir, run_id, details)
    return ran, {"agent": {"mode": "core", "llm": s.args.llm, "details": str(path)}}


def _secrets(backend: object) -> list[str]:
    """Values that must not reach the logs: the plugin may name them (optional ``log_secrets``)
    and ``SAF_SIM_SECRET_ENVS`` may list environment variables holding more."""
    named = getattr(backend, "log_secrets", None)
    values = [str(v) for v in named()] if callable(named) else []
    for env in os.environ.get("SAF_SIM_SECRET_ENVS", "").split(","):
        if env.strip() and os.environ.get(env.strip()):
            values.append(os.environ[env.strip()])
    return values


def _manifest_from_state(state: Path, run_id: str) -> RunManifest:
    path = state / f"run_manifest_{run_id}.json"
    if not path.exists():
        raise SystemExit(f"no manifest for run {run_id!r}; pass --manifest or run seed first")
    return RunManifest.model_validate_json(path.read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(execute(parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
