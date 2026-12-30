"""A change of the interface needs a new version of the package, and a connector can ask for it."""

from __future__ import annotations

import sys
from importlib.metadata import EntryPoint
from types import ModuleType

import pytest
import saf_adapter_sdk
from saf_adapter_sdk import IncompatibleAdapterError, registry
from saf_adapter_sdk.fake_adapter import create_fake_adapter
from saf_adapter_sdk.version import SDK_API_VERSION

#: Interface -> version of the package that brought it. A new interface gets a new line.
PACKAGES = {"2.4": "0.7.0", "2.5": "0.8.0"}


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def test_every_interface_has_a_package_version_of_its_own() -> None:
    now = SDK_API_VERSION.rpartition(".")[0]
    assert PACKAGES.get(now) == saf_adapter_sdk.__version__, "raise the package version, too"
    versions = [_numbers(PACKAGES[api]) for api in sorted(PACKAGES, key=_numbers)]
    assert versions == sorted(set(versions))


@pytest.fixture
def plugin(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    module = ModuleType("made_up_connector")
    module.SAF_SDK_API_MAJOR = 2  # type: ignore[attr-defined]
    module.create = create_fake_adapter  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, module.__name__, module)
    point = EntryPoint("made_up", "made_up_connector:create", registry.ADAPTERS_GROUP)
    monkeypatch.setattr(registry, "entry_points", lambda group: [point])
    return module


def test_a_connector_that_needs_more_is_refused_with_both_numbers(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(registry, "SDK_API_VERSION", "2.3.0")
    plugin.SAF_SDK_API_MIN = "2.4"  # type: ignore[attr-defined]
    with pytest.raises(IncompatibleAdapterError) as refused:
        registry.load_adapter("made_up", {})
    assert "2.4" in str(refused.value) and "2.3.0" in str(refused.value)


@pytest.mark.parametrize("needs", [None, "2.0", "2.4", "2.5"])
def test_a_core_that_is_new_enough_loads_it(plugin: ModuleType, needs: str | None) -> None:
    if needs is not None:
        plugin.SAF_SDK_API_MIN = needs  # type: ignore[attr-defined]
    assert registry.load_adapter("made_up", {})


@pytest.mark.parametrize("needs", ["", "two", "2", "2.x", 2.4, "2.4.1.1"])
def test_a_number_that_nobody_can_read_is_refused(plugin: ModuleType, needs: object) -> None:
    plugin.SAF_SDK_API_MIN = needs  # type: ignore[attr-defined]
    with pytest.raises(saf_adapter_sdk.AdapterConfigError, match="SAF_SDK_API_MIN"):
        registry.load_adapter("made_up", {})
