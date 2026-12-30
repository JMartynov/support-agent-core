"""ARCH-04 … ARCH-08 (ADR-012): the core starts only with an adapter named in saf.yaml."""

from __future__ import annotations

import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml
from core_testkit import REF, Harness, rule_based
from saf_adapter_sdk import (
    SDK_API_MAJOR,
    AdapterConfigError,
    AdapterNotInstalledError,
    IncompatibleAdapterError,
)
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core import AgentRunner, TicketEvent, load_config, load_configured_adapter
from saf_core.config import PLUGIN_ENV, load_core_settings

MODULES = ("saf_t06_plugin_one", "saf_t06_plugin_two", "saf_t06_plugin_old")


def _install(root: Path, name: str, module: str, major: int) -> None:
    (root / f"{module}.py").write_text(
        textwrap.dedent(f"""\
        from saf_adapter_sdk.fake_adapter import FakeAdapter
        SAF_SDK_API_MAJOR = {major}
        RECEIVED = []

        def create_adapter(config):
            RECEIVED.append(config)
            return FakeAdapter(tickets=list(config.get("tickets", [])),
                               knowledge=list(config.get("knowledge", [])))
        """),
        encoding="utf-8",
    )
    dist = root / f"{module}-0.0.1.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {module}\nVersion: 0.0.1\n", encoding="utf-8"
    )
    (dist / "entry_points.txt").write_text(
        f"[saf.adapters]\n{name} = {module}:create_adapter\n", encoding="utf-8"
    )


@pytest.fixture
def plugins(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "plugins"
    root.mkdir()
    _install(root, "dummy_one", MODULES[0], SDK_API_MAJOR)
    _install(root, "dummy_two", MODULES[1], SDK_API_MAJOR)
    _install(root, "dummy_old", MODULES[2], SDK_API_MAJOR - 1)
    sys.path.insert(0, str(root))
    try:
        yield root
    finally:
        sys.path.remove(str(root))
        for module in MODULES:
            sys.modules.pop(module, None)


def _config(tmp_path: Path, adapter: dict[str, object]) -> Path:
    path = tmp_path / "saf.yaml"
    path.write_text(yaml.safe_dump({"adapter": adapter}), encoding="utf-8")
    return path


@pytest.mark.parametrize("adapter", [{}, {"plugin": ""}, {"plugin": None, "settings": {}}])
def test_arch_04_no_adapter_configured(tmp_path: Path, adapter: dict[str, object]) -> None:
    config = load_config(_config(tmp_path, adapter), env={})
    with pytest.raises(AdapterConfigError):
        load_configured_adapter(config)


def test_arch_04_no_config_file_at_all() -> None:
    with pytest.raises(AdapterConfigError):
        load_configured_adapter(load_config(None, env={}))


def test_arch_05_unknown_plugin_lists_installed(tmp_path: Path, plugins: Path) -> None:
    config = load_config(_config(tmp_path, {"plugin": "nope"}), env={})
    with pytest.raises(AdapterNotInstalledError) as info:
        load_configured_adapter(config)
    assert "dummy_one" in str(info.value) and "dummy_two" in str(info.value)


def test_arch_05_env_override_selects_plugin(tmp_path: Path, plugins: Path) -> None:
    config = load_config(_config(tmp_path, {"plugin": "nope"}), env={PLUGIN_ENV: "dummy_two"})
    assert isinstance(load_configured_adapter(config), FakeAdapter)


def test_arch_06_other_sdk_major_is_refused(tmp_path: Path, plugins: Path) -> None:
    config = load_config(_config(tmp_path, {"plugin": "dummy_old"}), env={})
    with pytest.raises(IncompatibleAdapterError):
        load_configured_adapter(config)


def test_arch_07_settings_pass_through_unchanged(tmp_path: Path, plugins: Path) -> None:
    settings = {"mode": "emulator", "nested": {"a": [1, 2]}, "UPPER": "kept", "unknown_key": None}
    config = load_config(_config(tmp_path, {"plugin": "dummy_one", "settings": settings}), env={})
    load_configured_adapter(config)
    received = sys.modules[MODULES[0]].RECEIVED
    assert received == [settings]


def _swap_run(tmp_path: Path, plugin: str) -> list[tuple[str, str | None, str, tuple[str, ...]]]:
    from core_testkit import KNOWLEDGE, ticket

    tickets = [
        ticket("t1", "SRV lookup fails", "querySrv ENOTFOUND on connect."),
        ticket("t2", "Refund please", "We want a refund for our order."),
    ]
    work = tmp_path / plugin
    work.mkdir()
    cfg = load_config(
        _config(work, {"plugin": plugin, "settings": {"tickets": tickets, "knowledge": KNOWLEDGE}}),
        env={},
    )
    adapter = load_configured_adapter(cfg)
    h = Harness(work, tickets, llm=rule_based())
    runner = AgentRunner(adapter, h.db, h.core, rule_based())
    import asyncio

    asyncio.run(runner.sync_knowledge(h.auth))
    results: list[tuple[str, str | None, str, tuple[str, ...]]] = []
    for tid in ("t1", "t2"):
        out = asyncio.run(runner.run(TicketEvent(event_id="e", ticket_id=tid), h.auth, REF))
        assert out.decision is not None
        results.append((out.outcome, out.topic, out.decision.action, tuple(out.kb_ids)))
    return results


def test_arch_08_swap_two_plugins_same_results(tmp_path: Path, plugins: Path) -> None:
    assert _swap_run(tmp_path, "dummy_one") == _swap_run(tmp_path, "dummy_two")


def test_core_settings_from_files(tmp_path: Path) -> None:
    (tmp_path / "policy.yaml").write_text(
        yaml.safe_dump({"topics": {"general": {"risk": "LOW"}}, "x_unknown": 1}), encoding="utf-8"
    )
    (tmp_path / "keywords.yaml").write_text(
        yaml.safe_dump({"topic_keywords": {"general": ["x"]}}), encoding="utf-8"
    )
    (tmp_path / "kill.yaml").write_text(
        yaml.safe_dump({"default": {"ai_enabled": False}}), encoding="utf-8"
    )
    (tmp_path / "saf.yaml").write_text(
        yaml.safe_dump(
            {
                "adapter": {"plugin": "x"},
                "core": {
                    "policy_files": ["policy.yaml", "keywords.yaml"],
                    "kill_switch_file": "kill.yaml",
                },
            }
        ),
        encoding="utf-8",
    )
    core = load_core_settings(load_config(tmp_path / "saf.yaml", env={}))
    assert "general" in core.allowed_topics and "billing_refund" in core.allowed_topics
    assert core.policy.topic_keywords == {"general": ["x"]}
    assert not core.kill_switch.ai_enabled("any")


def test_missing_kill_switch_file_fails_closed(tmp_path: Path) -> None:
    (tmp_path / "saf.yaml").write_text(
        yaml.safe_dump({"core": {"kill_switch_file": "missing.yaml"}}), encoding="utf-8"
    )
    core = load_core_settings(load_config(tmp_path / "saf.yaml", env={}))
    assert not core.kill_switch.ai_enabled("any")


def test_broken_yaml_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "saf.yaml"
    path.write_text("adapter: [unclosed", encoding="utf-8")
    with pytest.raises(AdapterConfigError):
        load_config(path, env={})
