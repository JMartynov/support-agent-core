"""Plugin registry: find adapters and simulation backends by name (ADR-012).

Plugins register Python entry points; the core never imports a concrete adapter:

    [project.entry-points."saf.adapters"]
    <name> = "<plugin_package>.adapter:create_adapter"

The module that holds the factory declares ``SAF_SDK_API_MAJOR = 2`` (the adapter API major
version it implements). A missing or different value is refused with ``IncompatibleAdapterError``.
"""

from __future__ import annotations

import importlib
import re
import sys
from collections.abc import Callable, Mapping
from importlib.metadata import EntryPoint, entry_points
from typing import Any, cast

from pydantic import BaseModel, ConfigDict

from .errors import AdapterConfigError, AdapterNotInstalledError, IncompatibleAdapterError
from .protocol import SimBackend, TicketSystemAdapter
from .version import SDK_API_MAJOR, SDK_API_VERSION

ADAPTERS_GROUP = "saf.adapters"
SIM_BACKENDS_GROUP = "saf.sim_backends"
PLUGIN_MAJOR_ATTRIBUTE = "SAF_SDK_API_MAJOR"
#: Optional: the lowest interface that the plugin needs, such as "2.4".
PLUGIN_MIN_ATTRIBUTE = "SAF_SDK_API_MIN"
_API_NUMBER = re.compile(r"(\d{1,3})\.(\d{1,3})(?:\.\d{1,3})?")


class AdapterInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    package: str
    version: str
    sdk_api_major: int | None
    error: str | None = None  # set when the plugin cannot be imported


def _entry_points(group: str) -> dict[str, EntryPoint]:
    found: dict[str, EntryPoint] = {}
    for ep in entry_points(group=group):
        found.setdefault(ep.name, ep)  # first one on sys.path wins, like importlib does
    return found


def _plugin_major(ep: EntryPoint) -> int | None:
    module_name = ep.value.split(":", 1)[0]
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001 - a broken plugin must not hide the others
        raise AdapterConfigError(
            f"plugin {ep.name!r} cannot be imported: {type(exc).__name__}"
        ) from exc
    value = getattr(module, PLUGIN_MAJOR_ATTRIBUTE, None)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _require_api(ep: EntryPoint) -> None:
    """A plugin that uses something new must not run on a core that does not have it yet."""
    needs = getattr(sys.modules[ep.value.split(":", 1)[0]], PLUGIN_MIN_ATTRIBUTE, None)
    if needs is None:
        return
    found = _API_NUMBER.fullmatch(needs) if isinstance(needs, str) else None
    if found is None:
        raise AdapterConfigError(
            f"plugin {ep.name!r}: {PLUGIN_MIN_ATTRIBUTE} is no version like 2.4"
        )
    has = tuple(int(part) for part in SDK_API_VERSION.split("."))[:2]
    if (int(found[1]), int(found[2])) > has:
        raise IncompatibleAdapterError(ep.name, needs, SDK_API_VERSION)


def _info(ep: EntryPoint) -> AdapterInfo:
    dist = ep.dist
    error: str | None = None
    try:
        major = _plugin_major(ep)
    except AdapterConfigError as exc:
        major, error = None, str(exc)
    return AdapterInfo(
        name=ep.name,
        package=dist.name if dist is not None else ep.value.split(":", 1)[0],
        version=dist.version if dist is not None else "unknown",
        sdk_api_major=major,
        error=error,
    )


def list_adapters() -> list[AdapterInfo]:
    """All installed adapter plugins, sorted by name."""
    return [_info(ep) for _, ep in sorted(_entry_points(ADAPTERS_GROUP).items())]


def list_sim_backends() -> list[str]:
    return sorted(_entry_points(SIM_BACKENDS_GROUP))


def _load_factory(group: str, name: str) -> Callable[[Mapping[str, Any]], Any]:
    if not isinstance(name, str) or not name.strip():
        raise AdapterConfigError("no adapter configured (adapter.plugin is empty)")
    available = _entry_points(group)
    ep = available.get(name)
    if ep is None:
        raise AdapterNotInstalledError(name, list(available))
    major = _plugin_major(ep)
    if major != SDK_API_MAJOR:
        raise IncompatibleAdapterError(name, major, SDK_API_MAJOR)
    _require_api(ep)
    try:
        factory = ep.load()
    except Exception as exc:  # noqa: BLE001
        raise AdapterConfigError(f"plugin {name!r} cannot be loaded: {type(exc).__name__}") from exc
    if not callable(factory):
        raise AdapterConfigError(f"entry point {name!r} in {group} is not callable")
    return cast(Callable[[Mapping[str, Any]], Any], factory)


def load_adapter(name: str, config: Mapping[str, Any]) -> TicketSystemAdapter:
    """Create the adapter registered as ``name``; ``config`` is passed through unchanged."""
    adapter = _load_factory(ADAPTERS_GROUP, name)(config)
    if not isinstance(adapter, TicketSystemAdapter):
        raise AdapterConfigError(f"plugin {name!r} did not return a TicketSystemAdapter")
    return adapter


def load_sim_backend(name: str, config: Mapping[str, Any]) -> SimBackend:
    backend = _load_factory(SIM_BACKENDS_GROUP, name)(config)
    if not isinstance(backend, SimBackend):
        raise AdapterConfigError(f"plugin {name!r} did not return a SimBackend")
    return backend
