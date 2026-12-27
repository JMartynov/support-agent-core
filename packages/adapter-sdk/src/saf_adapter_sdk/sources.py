"""Internal sources: knowledge that only this company has, connected on this computer.

A source is a plugin in a private package, found like an adapter:

    [project.entry-points."saf.sources"]
    <plugin> = "<package>.<module>:create_source"

It exists for the server only when ``mcp.sources`` in the local ``saf.yaml`` names it. A source only
reads. What it returns is for staff: the server never lets it into a customer reply.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .errors import AdapterConfigError

SOURCES_GROUP = "saf.sources"


@dataclass(frozen=True)
class SourceAnswer:
    #: Internal knowledge. A customer reply that repeats it is refused.
    internal: str
    #: Text from the customer's own file. A reply to the same ticket may repeat it.
    from_file: str = ""


class SourceError(Exception):
    """The source cannot answer. The message is shown to the engineer: no paths, no contents."""


@runtime_checkable
class InternalSource(Protocol):
    #: One sentence for the model: what it knows, and how to ask.
    description: str

    def ask(self, question: str) -> SourceAnswer: ...


@runtime_checkable
class FileResearch(Protocol):
    """A source that can also examine a file of a ticket."""

    def research_file(self, path: Path, name: str, question: str) -> SourceAnswer: ...


def _factory(plugin: str) -> Callable[[Mapping[str, Any]], object]:
    found = next((e for e in entry_points(group=SOURCES_GROUP) if e.name == plugin), None)
    if found is None:
        raise AdapterConfigError(f"source plugin {plugin!r} is not installed")
    try:
        factory = found.load()
    except Exception as exc:  # noqa: BLE001 - whatever is wrong with it
        raise AdapterConfigError(
            f"source plugin {plugin!r} cannot be loaded: {type(exc).__name__}"
        ) from exc
    if not callable(factory):
        raise AdapterConfigError(f"source plugin {plugin!r} is not callable")
    return factory  # type: ignore[no-any-return]


def load_source(plugin: str, config: Mapping[str, Any]) -> InternalSource:
    """``config`` is the plugin's own part of ``saf.yaml``, passed on unchanged."""
    try:
        source = _factory(plugin)(config)
    except SourceError as exc:
        raise AdapterConfigError(f"source plugin {plugin!r}: {exc}") from None
    if not isinstance(source, InternalSource):
        raise AdapterConfigError(f"source plugin {plugin!r} did not return an InternalSource")
    return source
