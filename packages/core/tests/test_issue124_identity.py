"""One identity for each answer of the automatic run."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from core_testkit import KNOWLEDGE, TENANT, Harness, kb, rule_based, scripted, settings, ticket
from saf_core import AgentRunner, CoreSettings
from saf_core import identity as ident
from saf_core.config import KillSwitch, PolicyFile
from saf_core.gateway.circuit_breaker import CircuitBreakerConfig
from saf_core.identity import NOT_IN_SETTINGS_HASH, REMOVED, UNKNOWN, client_label, settings_hash
from saf_core.llm_router import prompts
from saf_core.llm_router.contracts import (
    AIUnavailableError,
    DailyLimitReachedError,
    LLMError,
    LLMRequest,
    LLMResponse,
    PaidCallRefusedError,
)
from saf_core.llm_router.fake import rule_based_responder
from saf_core.llm_router.router import LLMRouter, RouterOptions, llm_provider_breakers
from saf_core.reliability import cli
from saf_core.reliability.audit_trail import AuditTrailWriter

EXPORT = ticket("t1", "Export hangs", "The JSON export hangs, says jane.doe@example.test.")
REQUEST = LLMRequest(purpose="triage", system_blocks=("rules",), user_content="ticket")


def _record(h: Harness) -> dict[str, Any]:
    rows = h.rows("SELECT decision_json FROM audit_trail_decisions ORDER BY seq")
    record: dict[str, Any] = json.loads(rows[-1]["decision_json"])
    return record


class Upstream:
    """Answers, or raises what it is given, one after the other."""

    base_url, local = "https://llm.example.test", False

    def __init__(self, model: str, *errors: Exception | None, region: str = "eu") -> None:
        self.provider, self.model_id, self.region = "openai_compatible", model, region
        self.errors = list(errors)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        error = self.errors.pop(0) if self.errors else None
        if error is not None:
            raise error
        return LLMResponse(
            text=rule_based_responder(request), provider=self.provider, model_id=self.model_id
        )


def _router(*chain: Upstream, one_failure_opens: bool = False) -> LLMRouter:
    config = CircuitBreakerConfig(failure_threshold=1) if one_failure_opens else None

    async def no_wait(_: float) -> None:
        return None

    options = RouterOptions(breakers=llm_provider_breakers(config), sleep=no_wait)
    return LLMRouter({"reasoning": chain}, options)


def _down() -> LLMError:
    return LLMError("down", transient=True, status=503)


def _busy() -> LLMError:
    return LLMError("busy", transient=True, status=429, retry_after=1)


def _limit() -> LLMError:
    return DailyLimitReachedError("m", "2026-12-26")


# ------------------------------------------------------------------ configuration identity


def test_a_new_settings_field_changes_the_hash_without_any_other_change() -> None:
    class Later(CoreSettings):
        new_switch: bool = False

    assert settings_hash(Later()) != settings_hash(CoreSettings())
    assert settings_hash(Later(new_switch=True)) != settings_hash(Later())


def test_only_the_switch_and_its_path_are_left_out(tmp_path: Path) -> None:
    assert set(NOT_IN_SETTINGS_HASH) == {"kill_switch", "kill_switch_file"}
    assert all(NOT_IN_SETTINGS_HASH.values())
    off = KillSwitch(default={"ai_enabled": False})
    switched = CoreSettings(kill_switch=off, kill_switch_file=tmp_path / "x.yaml")
    assert settings_hash(switched) == settings_hash(CoreSettings())


def test_the_order_of_keys_does_not_change_the_hashes(tmp_path: Path) -> None:
    topics = {"a": {"risk": "LOW"}, "b": {"risk": "HIGH"}}
    one = CoreSettings(policy=PolicyFile.model_validate({"topics": topics}))
    turned = dict(reversed(topics.items()))
    other = CoreSettings(policy=PolicyFile.model_validate({"topics": turned}))
    assert list(one.policy.topics) != list(other.policy.topics)
    h = Harness(tmp_path, [])
    first, second = (AgentRunner(h.adapter, h.db, s).identity for s in (one, other))
    assert first == second


def test_rules_settings_and_prompt_have_their_own_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Harness(tmp_path, [])

    def changed(core: CoreSettings) -> set[str]:
        new = AgentRunner(h.adapter, h.db, core).identity
        return {name for name, value in new.items() if value != h.runner.identity[name]}

    keywords = {"topic_keywords": {"scheduler": ["cron"]}}
    assert changed(settings(policy=keywords)) == {"rules_hash", "settings_hash"}
    assert changed(settings(budget_max_reads=9)) == {"settings_hash"}
    assert changed(settings(rubric="Be brief.")) == {"settings_hash", "prompt_hash"}
    monkeypatch.setattr(prompts, "RULES_BLOCK", prompts.RULES_BLOCK + ".")
    assert changed(settings()) == {"prompt_hash"}


def test_the_models_are_named_in_the_order_in_which_they_are_tried(tmp_path: Path) -> None:
    h = Harness(tmp_path, [])
    router = _router(Upstream("m-1"), Upstream("m-2", region="local"))
    models = AgentRunner(h.adapter, h.db, settings(), router).identity["models"]
    named = {"tier": "reasoning", "provider": "openai_compatible"}
    assert models == [
        {**named, "model": "m-1", "region": "eu"},
        {**named, "model": "m-2", "region": "local"},
    ]
    assert h.runner.identity["models"] == []


def test_a_program_inside_a_foreign_repository_has_no_commit_of_it(tmp_path: Path) -> None:
    package = tmp_path / "x" / "y" / "z"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    assert ident._git(tmp_path, "init", "-q") is not None
    assert ident._checkout_commit(package, tmp_path) is None


# ------------------------------------------------------------------ run details


def test_a_changed_article_changes_the_run_details_only(tmp_path: Path) -> None:
    records = []
    for name, body in (("a", "Wait for it."), ("b", "Wait for it!")):
        folder = tmp_path / name
        folder.mkdir()
        h = Harness(folder, [EXPORT], rule_based(), knowledge=[kb("kb_1", "Export", body)])
        h.run("t1")
        records.append(_record(h))
        stored = h.rows("SELECT source_hash FROM knowledge_chunks")[0]["source_hash"]
        shown = records[-1]["run_details"]["articles"]
        assert shown == [{"id": "kb_1", "text_hash": stored}]
        assert "text_hash" not in records[-1]  # a short hash of the ticket's text says too much
    first, second = records
    assert first["config_identity"] == second["config_identity"]
    different = {k for k, v in first["run_details"].items() if v != second["run_details"][k]}
    assert different == {"articles"}


def test_the_order_of_articles_does_not_matter() -> None:
    turned = ident.articles({"b": "2", "a": "1"})
    assert turned == ident.articles({"a": "1", "b": "2"})


def test_an_article_that_the_model_looked_up_itself_is_recorded(tmp_path: Path) -> None:
    call = {"tool": "search_verified_knowledge", "args": {"query": "SSH tunnel"}}
    llm = scripted({"investigate": [json.dumps({"tool_calls": [call]})]})
    h = Harness(tmp_path, [EXPORT], llm)
    h.run("t1")
    found = [article["id"] for article in _record(h)["run_details"]["articles"]]
    assert "kb_ssh_tunnel_01" in found and "kb_ssh_tunnel_01" not in _record(h)["kb_ids"]


def test_the_model_calls_are_listed_in_their_order(tmp_path: Path) -> None:
    h = Harness(tmp_path, [EXPORT], _router(Upstream("m-1", _down()), Upstream("m-2")))  # type: ignore[arg-type]
    h.run("t1")
    details = _record(h)["run_details"]
    calls = [(c["purpose"], c["model"], c["fallback"]) for c in details["model_calls"]]
    assert calls[:2] == [("investigate", "m-2", True), ("triage", "m-1", False)]
    assert len(calls) == _record(h)["llm_calls"]
    assert (details["fallback_used"], details["failed_attempts"]) == (True, 1)


def test_the_ticket_version_changes_the_ticket_hash() -> None:
    assert ident.ticket_hash("t1", "v1") != ident.ticket_hash("t1", "v2")


# ------------------------------------------------------------------ failed attempts


def _failed(router: LLMRouter) -> int | None:
    try:
        return asyncio.run(router.complete(REQUEST)).failed_attempts
    except (AIUnavailableError, PaidCallRefusedError) as exc:
        return exc.failed_attempts


@pytest.mark.parametrize(
    ("chain", "expected"),
    [
        (lambda: [Upstream("m-1")], 0),
        (lambda: [Upstream("m-1", _down()), Upstream("m-2")], 1),
        (lambda: [Upstream("m-1", _down()), Upstream("m-2", TimeoutError())], 2),
        (lambda: [Upstream("m-1", LLMError("busy", status=429, retry_after=1))], 1),
        (lambda: [Upstream("m-1", PaidCallRefusedError("m-1")), Upstream("m-2", _down())], 1),
        (lambda: [Upstream("m-1", _busy(), _limit())], 1),
        (lambda: [Upstream("m-1", _busy(), _limit()), Upstream("m-2", _limit())], 1),
        (lambda: [Upstream("m-1", _limit())], 0),
    ],
)
def test_the_router_counts_failed_attempts(
    chain: Callable[[], Sequence[Upstream]], expected: int
) -> None:
    assert _failed(_router(*chain())) == expected


def test_an_open_circuit_sends_nothing_and_is_no_attempt() -> None:
    router = _router(Upstream("m-1", _down()), one_failure_opens=True)
    assert [_failed(router), _failed(router)] == [1, 0]


def test_a_run_in_which_all_models_fail_has_the_number(tmp_path: Path) -> None:
    chain = Upstream("m-1", _down()), Upstream("m-2", _down())
    h = Harness(tmp_path, [EXPORT], _router(*chain))  # type: ignore[arg-type]
    assert h.run("t1").degraded_mode == "ai_unavailable"
    details = _record(h)["run_details"]
    assert (details["model_calls"], details["failed_attempts"]) == ([], 2)


def test_a_run_that_the_daily_limit_ends_has_the_number(tmp_path: Path) -> None:
    router = _router(Upstream("m-1", _busy(), *[_limit()] * 9))
    h = Harness(tmp_path, [EXPORT], router)  # type: ignore[arg-type]
    assert h.run("t1").degraded_mode == "daily_limit_reached"
    assert _record(h)["run_details"]["failed_attempts"] == 1


# ------------------------------------------------------------------ the audit trail


def test_an_old_entry_is_readable_and_the_chain_is_valid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = Harness(tmp_path, [EXPORT], rule_based())
    old = {"ticket_id": "t1", "action": "AUTO_INTERNAL_NOTE", "llm_calls": 2}
    AuditTrailWriter(h.db).append(TENANT, "AUTO_INTERNAL_NOTE", old, "run_old")
    h.run("t1")
    where = ["--tenant", TENANT, "--db", str(h.db.path)]
    assert cli.main(["audit", "verify", *where]) == 0
    capsys.readouterr()
    assert cli.main(["audit", "show", *where, "--ticket", "t1"]) == 0
    first, second = json.loads(capsys.readouterr().out)
    assert (first["config_identity"], first["run_details"]) == ("not recorded", "not recorded")
    assert (first["run_id"], first["llm_calls"]) == ("run_old", 2)
    assert second["config_identity"]["prompt_hash"] and second["run_details"]["articles"]
    assert cli.main(["audit", "show", *where, "--ticket", "t2"]) == 1


def test_no_text_of_the_customer_and_no_hash_of_it(tmp_path: Path) -> None:
    h = Harness(tmp_path, [EXPORT], rule_based())
    h.run("t1")
    record = _record(h)
    text = json.dumps([record["config_identity"], record["run_details"]])
    body = str(EXPORT["entries"][0]["body"])
    for part in (body, str(EXPORT["subject"]), "jane.doe"):
        assert part not in text
        assert hashlib.sha256(part.encode()).hexdigest() not in text


@pytest.mark.parametrize("name", ["jane.doe@example.test", "model@v1.final", "+12025550143"])
def test_a_name_that_the_audit_trail_would_refuse_does_not_fail_the_run(
    tmp_path: Path, name: str
) -> None:
    h = Harness(tmp_path, [EXPORT], _router(Upstream(name)))  # type: ignore[arg-type]
    assert h.run("t1").outcome == "SUCCEEDED"
    assert name not in json.dumps(_record(h))
    assert _record(h)["config_identity"]["models"][0]["model"].startswith("sha256:")


def test_a_long_article_number_is_no_card_number(tmp_path: Path) -> None:
    number = "4111111111111111"
    article = kb(number, "JSON export hangs", "Wait for it.")
    h = Harness(tmp_path, [EXPORT], rule_based(), knowledge=[*KNOWLEDGE, article])
    assert h.run("t1").outcome == "SUCCEEDED"


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("claude-code", "claude-code"),
        ("Client <b>\n1.0", "Client _b_1.0"),
        ("x" * 500, "x" * 40),
        ("x" * 30 + " jane.doe@example.test", REMOVED),
        ("sk-FAKE_abcdefghijklmnop1234", REMOVED),
        ("", UNKNOWN),
        (None, UNKNOWN),
    ],
)
def test_a_client_name_is_cleaned_and_cut(raw: str | None, shown: str) -> None:
    assert client_label(raw) == shown


@pytest.mark.parametrize(
    "command",
    [
        ["audit", "show", "--ticket", "t1"],
        ["audit", "verify"],
        ["dlq", "list"],
        ["dlq", "replay", "--run-id", "r1"],
    ],
)
@pytest.mark.parametrize("content", [b"", b"this is no database" * 99])
def test_a_file_without_the_tables_is_an_error_and_not_a_missing_record(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str], content: bytes
) -> None:
    path = tmp_path / "other.sqlite"
    path.write_bytes(content)
    assert cli.main([*command, "--tenant", TENANT, "--db", str(path)]) == 2
    assert "cannot be read" in json.loads(capsys.readouterr().err)["error"]
