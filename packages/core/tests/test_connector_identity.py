"""The record of a run names the connector and the program inside the helpdesk."""

from __future__ import annotations

import sys
from importlib import metadata
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
import saf_core.identity as ident
from core_testkit import Harness, rule_based, ticket
from saf_adapter_sdk import SDK_API_VERSION, AdapterCapabilities


@pytest.fixture(autouse=True)
def _read_again() -> None:
    ident._connector_build.cache_clear()


def _installed(
    monkeypatch: pytest.MonkeyPatch, folder: Path, version: str, name: str = "some-connector"
) -> object:
    """A connector as an installer leaves it: a package, its metadata and its entry point."""
    module = ModuleType("some_connector")
    module.__file__ = str(folder / "src" / "some_connector" / "__init__.py")
    monkeypatch.setitem(sys.modules, "some_connector", module)
    dist = SimpleNamespace(name=name, version=version)
    point = SimpleNamespace(module="some_connector.adapter", dist=dist)
    monkeypatch.setattr(metadata, "entry_points", lambda **_: [point])
    return type("Adapter", (), {"__module__": "some_connector.adapter"})()


def test_another_version_gives_another_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = []
    for version in ("1.0.0", "1.1.0"):
        ident._connector_build.cache_clear()
        seen.append(ident.ConnectorIdentity(_installed(monkeypatch, tmp_path, version)).as_dict())
    assert [s["connector_version"] for s in seen] == ["1.0.0", "1.1.0"]
    assert {s["connector_name"] for s in seen} == {"some-connector"}
    assert {s["adapter_api_version"] for s in seen} == {SDK_API_VERSION}


def test_the_commit_comes_from_the_repository_of_the_connector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _installed(monkeypatch, tmp_path, "1.0.0")
    package = tmp_path / "src" / "some_connector"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    who = ("-c", "user.name=T", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false")
    for command in (("init", "-q"), ("add", "."), (*who, "commit", "-qm", "x")):
        assert ident._git(tmp_path, *command) is not None
    head = ident._git(tmp_path, "rev-parse", "HEAD")
    assert ident.ConnectorIdentity(adapter).as_dict()["connector_commit"] == head
    ident._connector_build.cache_clear()
    (tmp_path / "changed.txt").touch()
    assert ident.ConnectorIdentity(adapter).as_dict()["connector_commit"] == f"{head}+dirty"


def test_a_connector_that_nobody_installed_is_unknown() -> None:
    adapter = type("Adapter", (), {"__module__": "nowhere.adapter"})()
    found = ident.ConnectorIdentity(adapter).as_dict()
    assert (found["connector_name"], found["connector_version"]) == ("nowhere", "unknown")
    assert found["connector_commit"] == "unknown"


def test_a_name_that_looks_like_an_address_is_not_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _installed(monkeypatch, tmp_path, "1.0.0", name="a@example.test")
    assert "example" not in str(ident.ConnectorIdentity(adapter).as_dict())


def test_the_plugin_is_the_one_that_was_read_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Harness(tmp_path, [ticket("t1", "Export", "The export stops.")], llm=rule_based())
    versions = iter(["1.2.0", "1.3.0"])
    current = {"version": ""}
    ask = h.adapter.get_capabilities

    async def capabilities() -> AdapterCapabilities:
        plugin = {"helpdesk_plugin_version": current["version"]}
        return (await ask()).model_copy(update=plugin)

    monkeypatch.setattr(h.adapter, "get_capabilities", capabilities)
    for event in ("ev1", "ev2"):
        current["version"] = next(versions)
        h.run("t1", event)
    rows = h.rows("SELECT decision_json FROM audit_trail_decisions ORDER BY rowid")
    texts = [str(row["decision_json"]) for row in rows]
    assert '"1.2.0"' in texts[0] and '"1.3.0"' in texts[-1]


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        (None, "not recorded"),
        ("", "not recorded"),
        ("1.2.0", "1.2.0"),
        ("a@example.test", "[removed]"),
    ],
)
def test_the_version_of_the_plugin_is_text_from_outside(
    tmp_path: Path, given: str | None, kept: str
) -> None:
    h = Harness(tmp_path, [])
    caps = SimpleNamespace(helpdesk_plugin_version=given, settings_sha256=None)
    h.runner.connector.noted(caps)  # type: ignore[arg-type]
    assert h.runner.connector.as_dict()["helpdesk_plugin_version"] == kept


def test_connectors_with_a_common_first_name_are_not_mixed_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def point(module: str, name: str) -> SimpleNamespace:
        return SimpleNamespace(module=module, dist=SimpleNamespace(name=name, version="1"))

    points = [point("acme.one.adapter", "acme-one"), point("acme.two.adapter", "acme-two")]
    monkeypatch.setattr(metadata, "entry_points", lambda **_: points)

    def name(module: str) -> object:
        adapter = type("Adapter", (), {"__module__": module})()
        return ident.ConnectorIdentity(adapter).as_dict()["connector_name"]

    assert (name("acme.two.adapter"), name("acme.two.other")) == ("acme-two", "acme-two")
    assert name("acme.three.adapter") == "acme"  # nobody knows which


def test_a_connector_without_a_src_folder_has_its_commit(
    tmp_path: Path,
) -> None:
    package = tmp_path / "repo" / "flat"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    who = ("-c", "user.name=T", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false")
    for command in (("init", "-q"), ("add", "."), (*who, "commit", "-qm", "x")):
        assert ident._git(package.parent, *command) is not None
    head = ident._git(package, "rev-parse", "HEAD")
    assert ident._checkout_commit(package) == head
    (package.parent / "changed.txt").touch()
    assert ident._checkout_commit(package) == f"{head}+dirty"
