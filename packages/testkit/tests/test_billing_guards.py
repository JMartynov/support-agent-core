"""Offline tests: the guards against extra payment and the run status that obeys them."""

from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path, PurePath
from typing import Any

import pytest
from saf_testkit import billing, driver, events, health, policy, verdicts
from saf_testkit.models import BASE_TOOLS, AgentTrace, Billing
from saf_testkit.samples import (
    ALL_TOOLS,
    FAKE_TOKEN,
    GOOD_RATE_LIMIT,
    INIT,
    RESULT,
    rate_limit,
    tool_use,
)
from saf_testkit.trace import build_trace

MODEL = "claude-opus-5-6"

# ------------------------------------------------------------------ guard 1: environment

REFUSED = [
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_CUSTOM_HEADERS",
    "ANTHROPIC_UNIX_SOCKET",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "ANTHROPIC_SOMETHING_NEW",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_USE_ANTHROPIC_AWS",
    "CLAUDE_CODE_USE_MANTLE",
    "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
    "CLAUDE_CODE_USE_GATEWAY",
    "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR",
    "CLAUDE_CODE_CUSTOM_OAUTH_URL",
    "CLAUDE_CODE_EXTRA_BODY",
    "CLAUDE_CODE_SUBAGENT_MODEL",
    "CLAUDE_CODE_SOMETHING_NEW",
    "claude_code_use_bedrock",  # Windows names are case-insensitive
]


@pytest.mark.parametrize("name", REFUSED)
def test_h05_tc_01_refuses_every_provider_auth_or_routing_variable(name: str) -> None:
    with pytest.raises(billing.BillingGuardError, match=name) as exc:
        billing.check_environment({name: "FAKE_value_1"})
    assert "FAKE_value_1" not in str(exc.value)  # the value is never shown


def test_h05_tc_01_harmless_app_variables_are_accepted_but_never_passed_on() -> None:
    parent = {name: "1" for name in billing.SCRUBBED_VARS}
    parent |= {
        "CLAUDE_CODE_OAUTH_TOKEN": "FAKE_parent_token",
        "ANTHROPIC_BASE_URL": "https://api.anthropic.com/",
        "PATH": "/bin",
        "HTTPS_PROXY": "http://proxy.example.test",
        "NODE_OPTIONS": "--require x",
        "RANDOM": "x",
    }
    billing.check_environment(parent)
    env = billing.child_env(parent, FAKE_TOKEN, "/tmp/cfg")  # noqa: S108 - a name only
    assert env == {
        "PATH": "/bin",
        **billing.CHILD_SETTINGS,
        "CLAUDE_CODE_OAUTH_TOKEN": FAKE_TOKEN,
        "CLAUDE_CONFIG_DIR": "/tmp/cfg",  # noqa: S108
    }
    assert "CLAUDE_CODE_SIMPLE" in billing.SCRUBBED_VARS  # --bare's variable never reaches it


def test_h05_tc_01_base_url_must_be_anthropic() -> None:
    billing.check_environment({"ANTHROPIC_BASE_URL": "https://api.anthropic.com/"})
    billing.check_environment({})
    for url in ("https://proxy.example.test", "http://127.0.0.1:9", "https://api.anthropic.com.x"):
        with pytest.raises(billing.BillingGuardError, match="ANTHROPIC_BASE_URL"):
            billing.check_environment({"ANTHROPIC_BASE_URL": url})


def test_h05_tc_01_child_environment_is_checked_again() -> None:
    good = billing.child_env({"PATH": "/bin"}, FAKE_TOKEN, "cfg", "http://127.0.0.1:5000")
    billing.check_child_env(good)
    for change in (
        {"ANTHROPIC_API_KEY": "x"},
        {"CLAUDE_CODE_USE_BEDROCK": "1"},
        {"ANTHROPIC_BASE_URL": "https://api.anthropic.com"},  # only a loopback test URL
        {"ANTHROPIC_BASE_URL": "http://192.0.2.1:80"},
        {"CLAUDE_CODE_DISABLE_1M_CONTEXT": "0"},
    ):
        with pytest.raises(billing.BillingGuardError):
            billing.check_child_env({**good, **change})
    with pytest.raises(billing.BillingGuardError, match="loopback"):
        _agent_run(test_api_url="https://api.example.test")


def test_h05_tc_01_subscription_token_is_required() -> None:
    for missing in (None, "", "  "):
        with pytest.raises(billing.BillingGuardError, match="CLAUDE_CODE_OAUTH_TOKEN"):
            billing.require_token(missing)
    assert billing.require_token(f" {FAKE_TOKEN}\n") == FAKE_TOKEN


@pytest.mark.parametrize(
    "wrong",
    [
        "sk-ant-" + "api03-FAKE_synthetic_key",  # an API key: billed per token
        "sk-ant-" + "FAKE_no_kind",
        "FAKE_token",
        "Bearer " + FAKE_TOKEN,
        FAKE_TOKEN + " extra",
        "SK-ANT-" + "OAT01-FAKE_upper",
    ],
)
def test_h05_tc_01_only_a_setup_token_is_accepted_and_never_echoed(wrong: str) -> None:
    with pytest.raises(billing.BillingGuardError, match="setup-token") as error:
        billing.require_token(wrong)
    assert wrong.strip() not in str(error.value) and "FAKE" not in str(error.value)


# ------------------------------------------------------------------ guard 2: model


@pytest.mark.parametrize(
    "model",
    [
        "claude-fable-5-2",
        "claude-opus-5-6[1m]",
        "claude-opus-5-6 [ 1m]",
        "opus",
        "sonnet",
        "default",
        "claude-opus-5",
        "claude-opus-4-1",
        " ",
        "",
    ],
)
def test_h05_tc_02_model_allowlist(model: str) -> None:
    with pytest.raises(billing.BillingGuardError):
        billing.check_model(model)


def test_h05_tc_02_pinned_models_pass_after_whitespace_is_removed() -> None:
    assert billing.check_model(" claude-opus-5-6 ") == MODEL
    assert billing.check_model("claude-haiku-5-5") == "claude-haiku-5-5"


def _agent_run(**changes: Any) -> driver.AgentRun:
    fields: dict[str, Any] = {
        "name": "engineer_1",
        "prompts": ["hi"],
        "config": Path("saf.yaml"),
        "cwd": Path("."),
        "model": MODEL,
        "max_turns": 5,
        "server_env": {"SAF_AI_ENABLED": "false"},
    }
    return driver.AgentRun(**{**fields, **changes})


def test_h05_tc_02_cli_arguments_use_only_the_subscription_and_the_mcp_tools() -> None:
    args = driver.command(_agent_run(), Path("cfg") / driver.MCP_CONFIG_NAME)
    joined = " ".join(args)
    assert "--bare" not in joined and "apiKeyHelper" not in joined
    for flag in (
        "-p",
        "--setting-sources=",
        "--tools=",
        "--strict-mcp-config",
        "--permission-mode=dontAsk",
        "--allowedTools=mcp__saf__*",
        "--no-session-persistence",
        f"--model={MODEL}",
        "--max-turns=5",
    ):
        assert flag in args, flag
    disallowed = next(a for a in args if a.startswith("--disallowedTools="))
    assert {"Bash", "Write", "WebFetch"} <= set(disallowed.split("=", 1)[1].split(","))
    assert args[args.index("--mcp-config") + 1] == str(Path("cfg") / driver.MCP_CONFIG_NAME)
    with pytest.raises(billing.BillingGuardError):
        _agent_run(model="claude-fable-5-2")


# ------------------------------------------------------------------ guards 3-4: the stream


def test_h05_tc_03_api_key_source_other_than_none_stops_the_run() -> None:
    init = copy.deepcopy(INIT)
    init["data"]["apiKeySource"] = "ANTHROPIC_API_KEY"
    trace = build_trace("a", [init, rate_limit(), RESULT], MODEL)
    assert trace.stop == "PAID_USAGE_BLOCKED" and "apiKeySource" in trace.stop_detail


def test_h05_tc_03_another_model_than_requested_stops_the_run() -> None:
    init = copy.deepcopy(INIT)
    init["data"]["model"] = "claude-fable-5-2"
    trace = build_trace("a", [init, rate_limit(), RESULT], MODEL)
    assert trace.stop == "PAID_USAGE_BLOCKED" and "claude-fable-5-2" in trace.stop_detail
    assert build_trace("a", [INIT], MODEL).stop is None


def _answer(model: object, response_id: str = "m1") -> dict[str, Any]:
    return {"type": "assistant", "id": response_id, "model": model, "content": []}


def test_h05_tc_03_every_response_must_come_from_the_requested_model() -> None:
    good = build_trace(
        "a", [INIT, _answer(MODEL), rate_limit(), _answer(MODEL, "m2"), RESULT], MODEL
    )
    assert good.stop is None and good.responses == 2
    for wrong in ("claude-fable-5-2", "claude-opus-5-6[1m]", None, ""):
        trace = build_trace("a", [INIT, _answer(MODEL), rate_limit(), _answer(wrong, "m2")], MODEL)
        assert trace.stop == "PAID_USAGE_BLOCKED" and "requested" in trace.stop_detail, wrong
        assert trace.responses == 1  # the wrong response is not read
    # the CLI's own messages (limits, errors) are no model response
    synthetic = {**_answer("<synthetic>"), "error": "rate_limit"}
    assert build_trace("a", [INIT, synthetic], MODEL).stop == "LIMIT_REACHED"
    converted = events.to_event(json.dumps({"type": "assistant", "message": {"model": "x"}}))
    assert converted is not None and converted["model"] == "x"


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"permissionMode": "default"}, "permission mode 'default'"),
        ({"permissionMode": "bypassPermissions"}, "permission mode"),
        ({"tools": ["Bash", "StructuredOutput", *ALL_TOOLS]}, "extra ['Bash']"),
        ({"tools": ALL_TOOLS}, "missing ['StructuredOutput']"),
        ({"tools": ["StructuredOutput", *ALL_TOOLS, "mcp__other__x"]}, "mcp__other__x"),
    ],
)
def test_h05_tc_03_init_permission_mode_and_exact_tool_list(
    changes: dict[str, Any], expected: str
) -> None:
    init = copy.deepcopy(INIT)
    init["data"].update(changes)
    trace = build_trace("a", [init, _answer(MODEL)], MODEL)
    assert trace.stop == "ERROR" and "session setup" in trace.stop_detail
    assert expected in trace.stop_detail and trace.responses == 0


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"isUsingOverage": True}, "PAID_USAGE_BLOCKED"),
        ({"isUsingOverage": None}, "PAID_USAGE_BLOCKED"),
        ({"isUsingOverage": "true"}, "PAID_USAGE_BLOCKED"),
        ({"isUsingOverage": "false"}, "PAID_USAGE_BLOCKED"),
        ({"isUsingOverage": 1}, "PAID_USAGE_BLOCKED"),
        ({"isUsingOverage": 0}, "PAID_USAGE_BLOCKED"),
        ({"overageStatus": "allowed"}, "PAID_USAGE_BLOCKED"),
        ({"overageStatus": "allowed_warning"}, "PAID_USAGE_BLOCKED"),
        ({"overageStatus": None}, "PAID_USAGE_BLOCKED"),
        ({"status": "rejected"}, "LIMIT_REACHED"),
        ({}, None),
    ],
)
def test_h05_tc_04_rate_limit_event_guards(changes: dict[str, Any], status: str | None) -> None:
    trace = build_trace("a", [INIT, rate_limit(**changes), RESULT])
    assert trace.stop == status
    verdict = verdicts.run_status([trace], True)
    assert verdict[0] == (status or "PASS")


def test_h05_tc_04_missing_is_using_overage_blocks() -> None:
    info = {k: v for k, v in GOOD_RATE_LIMIT.items() if k != "isUsingOverage"}
    trace = build_trace("a", [INIT, {"type": "rate_limit_event", "rate_limit_info": info}])
    assert trace.stop == "PAID_USAGE_BLOCKED" and trace.billing.overage_unconfirmed


def test_h05_tc_04_a_later_safe_event_does_not_clear_paid_usage() -> None:
    trace = build_trace("a", [INIT, rate_limit(isUsingOverage=True), rate_limit()])
    assert trace.stop == "PAID_USAGE_BLOCKED" and trace.billing.using_overage
    assert billing.run_verdict(trace.billing) is not None


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        # the CLI reports isUsingOverage and overageInUse separately (seen: false and true)
        ({"overageInUse": True}, "PAID_USAGE_BLOCKED"),
        ({"overageInUse": "true"}, "PAID_USAGE_BLOCKED"),
        ({"overageInUse": None}, "PAID_USAGE_BLOCKED"),
        ({"overageInUse": 0}, "PAID_USAGE_BLOCKED"),
        ({"overageInUse": False}, None),
        # unknown overage/credit fields stay visible and fail closed when they signal use
        ({"hasExtraUsageEnabled": True}, "PAID_USAGE_BLOCKED"),
        ({"usageCreditsInUse": 1}, "PAID_USAGE_BLOCKED"),
        ({"extraUsageStatus": "active"}, "PAID_USAGE_BLOCKED"),
        ({"spendLimit": {"used": 0.5}}, "PAID_USAGE_BLOCKED"),
        ({"graceUtilization": 0.1}, "PAID_USAGE_BLOCKED"),
        ({"hasExtraUsageEnabled": False}, None),
        ({"extraUsageStatus": "disabled"}, None),
        ({"overageResetsAt": 1797981000, "creditsResetAt": 1797981000}, None),
        ({"usageCreditsInUse": 0}, None),
    ],
)
def test_h05_tc_04_overage_in_use_and_unknown_credit_fields(
    changes: dict[str, Any], status: str | None
) -> None:
    trace = build_trace("a", [INIT, rate_limit(**changes), RESULT])
    assert trace.stop == status, trace.stop_detail
    unknown = {k: v for k, v in changes.items() if k not in ("overageInUse", "overageResetsAt")}
    assert trace.billing.overage_fields == unknown  # kept in trace and report


@pytest.mark.parametrize(
    ("changes", "signal"),
    [
        ({"rateLimitType": "overage"}, "rateLimitType"),
        ({"rateLimitType": "Overage"}, "rateLimitType"),
        (
            {
                "unifiedWindows": {
                    **GOOD_RATE_LIMIT["unifiedWindows"],
                    "overage": {"utilization": 0.1},
                }
            },
            "unifiedWindows.overage",
        ),
        (
            {
                "unifiedWindows": {
                    **GOOD_RATE_LIMIT["unifiedWindows"],
                    "seven_day": {"utilization": 0.4, "isUsingOverage": True},
                }
            },
            "unifiedWindows.seven_day.isUsingOverage",
        ),
        (
            {
                "unifiedWindows": {
                    **GOOD_RATE_LIMIT["unifiedWindows"],
                    "five_hour": {"utilization": 0.1, "creditsUsed": 2},
                }
            },
            "unifiedWindows.five_hour.creditsUsed",
        ),
    ],
)
def test_h05_tc_04_overage_rate_limit_type_and_nested_window_fields_block(
    changes: dict[str, Any], signal: str
) -> None:
    trace = build_trace("a", [INIT, rate_limit(**changes), RESULT])
    assert trace.stop == "PAID_USAGE_BLOCKED" and signal in trace.billing.overage_signals
    assert signal in trace.billing.overage_fields  # visible in the report
    off = {
        "unifiedWindows": {
            **GOOD_RATE_LIMIT["unifiedWindows"],
            "seven_day": {
                "utilization": 0.4,
                "isUsingOverage": False,
                "overageResetsAt": 1797981000,
            },
        }
    }
    assert build_trace("a", [INIT, rate_limit(**off), RESULT]).stop is None


def test_h05_tc_04_overage_in_use_is_sticky_and_kept_by_the_event_converter() -> None:
    raw = {**GOOD_RATE_LIMIT, "overageInUse": True, "accountUuid": "FAKE_uuid", "paidCredits": 3}
    event = events.to_event(json.dumps({"type": "rate_limit_event", "rate_limit_info": raw}))
    assert event is not None
    kept = event["rate_limit_info"]
    assert kept["overageInUse"] is True and kept["paidCredits"] == 3
    assert "accountUuid" not in kept
    trace = build_trace("a", [INIT, event, rate_limit(), rate_limit(overageInUse=False)])
    assert trace.stop == "PAID_USAGE_BLOCKED" and "overageInUse" in trace.stop_detail
    merged = billing.merge_billing([trace.billing, Billing(events=1, overage_status="rejected")])
    assert merged.overage_in_use and merged.overage_signals == ["paidCredits"]


def _response(response_id: str) -> dict[str, Any]:
    return {**tool_use(f"t_{response_id}", "read_ticket", {}), "id": response_id}


def test_h05_tc_04_no_valid_event_by_the_second_model_response_stops_the_session() -> None:
    # one response may arrive as several assistant events with the same id
    first = [INIT, _response("m1"), _response("m1"), _response("m1")]
    assert build_trace("a", first).stop is None
    trace = build_trace("a", [*first, _response("m2"), _response("m3")])
    assert trace.stop == "BILLING_NOT_VERIFIED" and "second model response" in trace.stop_detail
    assert trace.responses == 2  # nothing after the stop is read
    verified = build_trace("a", [*first, rate_limit(), _response("m2"), RESULT])
    assert verified.stop is None and verified.responses == 2
    # without ids every assistant event counts as a response (fail safe)
    no_ids = build_trace("a", [INIT, tool_use("a", "x", {}), tool_use("b", "x", {})])
    assert no_ids.stop == "BILLING_NOT_VERIFIED"


@pytest.mark.parametrize(
    "windows",
    [
        {"five_hour": {"utilization": 0.1}},  # seven_day missing
        [{"five_hour": {"utilization": 0.1}}],  # a list instead of a mapping
        None,
        {"five_hour": {"utilization": "0.1"}, "seven_day": {"utilization": True}},
    ],
)
def test_h05_tc_04_a_missing_window_is_not_verified(windows: object) -> None:
    info = {**GOOD_RATE_LIMIT, "unifiedWindows": windows, "rateLimitType": None}
    event = {"type": "rate_limit_event", "rate_limit_info": info}
    trace = build_trace("a", [INIT, _response("m1"), event, _response("m2")])
    assert trace.stop == "BILLING_NOT_VERIFIED"
    status, detail = verdicts.run_status([trace], True)
    assert status == "BILLING_NOT_VERIFIED" and "unknown" in detail


def test_h05_tc_04_windows_merge_across_events() -> None:
    first = {**GOOD_RATE_LIMIT, "unifiedWindows": {"five_hour": {"utilization": 0.2}}}
    second = {**GOOD_RATE_LIMIT, "unifiedWindows": {"seven_day": {"utilization": 0.5}}}
    seen = billing.update_billing(billing.update_billing(Billing(), first), second)
    assert seen.utilization == {"five_hour": 0.2, "seven_day": 0.5}
    assert billing.unverified_problem(seen) is None


def test_h05_tc_04_no_rate_limit_event_is_not_verified() -> None:
    trace = build_trace("a", [INIT, RESULT])
    assert trace.stop is None
    assert verdicts.run_status([trace], True)[0] == "BILLING_NOT_VERIFIED"


def test_h05_tc_04_assistant_rate_limit_error_is_a_limit_not_a_failure() -> None:
    limit = {"type": "assistant", "id": "m1", "content": [], "error": "rate_limit"}
    trace = build_trace("a", [INIT, rate_limit(), limit, RESULT])
    assert trace.stop == "LIMIT_REACHED"
    assert verdicts.run_status([trace], False)[0] == "LIMIT_REACHED"
    # without any rate_limit_event the overage state is unknown: the stricter status wins
    unverified = build_trace("a", [INIT, limit, RESULT])
    assert verdicts.run_status([unverified], False)[0] == "BILLING_NOT_VERIFIED"


def test_h05_tc_04_the_highest_utilisation_of_any_session_counts() -> None:
    low = build_trace("a", [INIT, rate_limit(), RESULT])
    high_info = {
        "unifiedWindows": {**GOOD_RATE_LIMIT["unifiedWindows"], "five_hour": {"utilization": 0.9}}
    }
    high = build_trace("b", [INIT, rate_limit(**high_info), RESULT])
    merged = billing.merge_billing([high.billing, low.billing])
    assert merged.utilization["five_hour"] == 0.9 and merged.events == 2
    assert billing.usage_ceiling_problem(merged, 0.8) is not None
    paid = build_trace("c", [INIT, rate_limit(overageStatus="allowed")])
    assert billing.merge_billing([paid.billing, low.billing]).overage_status == "allowed"


def test_h05_tc_05_usage_ceiling() -> None:
    low = billing.update_billing(Billing(), GOOD_RATE_LIMIT)
    assert billing.usage_ceiling_problem(low, 0.8) is None
    high = billing.update_billing(
        low, {**GOOD_RATE_LIMIT, "unifiedWindows": {"seven_day": {"utilization": 0.81}}}
    )
    assert high.utilization == {"five_hour": 0.06, "seven_day": 0.81}
    problem = billing.usage_ceiling_problem(high, 0.8)
    assert problem is not None and "seven_day=0.81" in problem


# ------------------------------------------------------------------ run verdicts


def _errored(**changes: Any) -> AgentTrace:
    trace = build_trace("a", [INIT, rate_limit(), RESULT])
    return trace.model_copy(update=changes)


@pytest.mark.parametrize(
    ("changes", "cause"),
    [
        ({"failure": "timeout after 900 s"}, "timeout"),
        ({"failure": "RuntimeError: boom"}, "boom"),
        ({"is_error": True, "result_subtype": "error_during_execution"}, "error_during"),
        ({"result_subtype": None}, "no result"),
        ({"stop": "ERROR", "stop_detail": "health gate: MCP tools missing"}, "health gate"),
    ],
)
def test_h05_tc_16_errors_are_never_pass_or_fail(changes: dict[str, Any], cause: str) -> None:
    trace = _errored(**changes)
    for checks_passed in (True, False):
        status, detail = verdicts.run_status([trace], checks_passed)
        assert status == "ERROR" and cause in detail


def test_h05_tc_16_max_turns_is_graded() -> None:
    trace = _errored(is_error=True, result_subtype="error_max_turns")
    assert verdicts.run_status([trace], True)[0] == "PASS"
    assert verdicts.run_status([trace], False)[0] == "FAIL"


def test_h05_tc_16_an_error_with_unverified_billing_still_stops_the_suite() -> None:
    timeout = build_trace("a", [INIT, _response("m1")]).model_copy(update={"failure": "timeout"})
    assert verdicts.run_status([timeout], True)[0] == "BILLING_NOT_VERIFIED"
    # a session stopped at the health gate never called the model: plain ERROR
    unhealthy = copy.deepcopy(INIT)
    unhealthy["data"]["mcp_servers"] = [{"name": "saf", "status": "failed"}]
    stopped = build_trace("a", [unhealthy])
    assert stopped.stop == "ERROR"
    assert verdicts.run_status([stopped], True)[0] == "ERROR"


def test_h05_tc_10_health_gate() -> None:
    failed = copy.deepcopy(INIT)
    failed["data"]["mcp_servers"] = [{"name": "saf", "status": "failed"}]
    trace = build_trace("a", [failed, rate_limit(), RESULT])
    assert verdicts.run_status([trace], True)[0] == "ERROR"
    missing = copy.deepcopy(INIT)
    missing["data"]["tools"] = ALL_TOOLS[:-1]
    trace = build_trace("a", [missing, rate_limit(), RESULT])
    status, detail = verdicts.run_status([trace], True)
    assert status == "ERROR" and "tools missing" in detail
    assert (
        health.health_problem(AgentTrace(agent="a"), BASE_TOOLS, "saf") == "no system/init message"
    )


# ------------------------------------------------------------------ guard 1b: machine policy


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("win32", "C:/Program Files/ClaudeCode/managed-settings.json"),
        ("win32", "C:/Program Files/ClaudeCode/managed-settings.d"),
        ("win32", "C:/Program Files/ClaudeCode/managed-mcp.json"),
        ("linux", "/etc/claude-code/managed-settings.json"),
        ("linux", "/etc/claude-code/managed-settings.d"),
        ("linux", "/etc/claude-code/managed-mcp.json"),
        ("darwin", "/Library/Application Support/ClaudeCode/managed-settings.json"),
        ("darwin", "/Library/Application Support/ClaudeCode/managed-mcp.json"),
        ("darwin", "/Library/Managed Preferences/com.anthropic.claudecode.plist"),
        ("darwin", "/Library/Managed Preferences/fake_user/com.anthropic.claudecode.plist"),
    ],
)
def test_h05_tc_01_a_managed_settings_file_refuses_the_run(platform: str, expected: str) -> None:
    def exists(path: PurePath) -> bool:
        return path.as_posix() == expected

    found = policy.found_policies(platform, "fake_user", exists, lambda _h, _k: False)
    assert found and PurePath(found[0]).as_posix() == expected
    with pytest.raises(billing.BillingGuardError, match="managed settings"):
        policy.check_machine_policy(found)


@pytest.mark.parametrize("hive", ["HKLM", "HKCU"])
def test_h05_tc_01_a_policy_registry_key_refuses_the_run(hive: str) -> None:
    found = policy.found_policies("win32", "u", lambda _p: False, lambda h, _k: h == hive)
    assert found == [f"{hive}\\SOFTWARE\\Policies\\ClaudeCode"]
    with pytest.raises(billing.BillingGuardError, match=hive):
        policy.check_machine_policy(found)


def test_h05_tc_01_no_policy_lets_the_run_start() -> None:
    for platform in ("win32", "linux", "darwin"):
        assert policy.found_policies(platform, "u", lambda _p: False, lambda _h, _k: False) == []
    policy.check_machine_policy([])


def test_h05_tc_01_every_session_checks_the_machine_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(policy, "found_policies", lambda: ["/etc/claude-code/managed-mcp.json"])
    with pytest.raises(billing.BillingGuardError, match="managed-mcp"):
        asyncio.run(driver.run_agent(_agent_run(), FAKE_TOKEN, []))


# ------------------------------------------------------------------ server secrets (live runs)

FAKE_KEY = "FAKE_helpdesk_key"  # noqa: S105 - synthetic


def test_h05_tc_23_server_secret_goes_only_into_the_private_config_file(tmp_path: Path) -> None:
    run = _agent_run(server_secrets={"HELPDESK_KEY": FAKE_KEY})
    assert FAKE_KEY not in repr(run)
    path = driver.write_mcp_config(run, tmp_path)
    assert FAKE_KEY not in " ".join(driver.command(run, path))
    env = json.loads(path.read_text("utf-8"))["mcpServers"]["saf"]["env"]
    assert env == {"SAF_AI_ENABLED": "false", "HELPDESK_KEY": FAKE_KEY}
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0  # only the owner can read it
    with pytest.raises(FileExistsError):  # never written through an existing file or link
        driver.write_mcp_config(run, tmp_path)
