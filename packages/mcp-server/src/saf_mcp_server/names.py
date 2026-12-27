"""Readable names of groups, statuses, priorities and categories (issue #155). Never of staff."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field

from saf_adapter_sdk import CanonicalDirectory, DirectoryItem
from saf_core.guardrails.normalize import normalize
from saf_core.guardrails.pii_strip import mask

log = logging.getLogger(__name__)
#: Somebody changes these lists rarely, and each read of a ticket needs them.
KEEP_SEC = 600.0
#: After a failure tickets are shown without names, and the helpdesk is not asked at every call.
RETRY_SEC = 60.0
NAME_CHARS = 60


@dataclass(frozen=True)
class Value:
    name: str
    #: Of a status: the group that uses it, where each group has statuses of its own.
    group: str | None = None


def _values(items: list[DirectoryItem]) -> dict[str, Value]:
    return {
        i.ref: Value(" ".join(mask(normalize(i.name)).split())[:NAME_CHARS], i.parent_ref)
        for i in items
    }


@dataclass(frozen=True)
class Names:
    """Field of a ticket -> id -> name."""

    fields: Mapping[str, Mapping[str, Value]] = field(default_factory=dict)

    @classmethod
    def of(cls, directory: CanonicalDirectory) -> Names:
        return cls(
            {
                "group_ref": _values(directory.groups),
                "status_ref": _values(directory.statuses),
                "priority_ref": _values(directory.priorities),
                "category_ref": _values(directory.categories),
            }
        )

    def name(self, field_name: str, ref: str | None) -> str | None:
        found = self.fields.get(field_name, {}).get(ref or "")
        return found.name or None if found else None

    def with_name(self, field_name: str, ref: str) -> str:
        """For a note: "High (3)"."""
        name = self.name(field_name, ref)
        return f"{name} ({ref})" if name and name != ref else ref

    def allowed(self, field_name: str, group: str | None = None) -> dict[str, str]:
        """``group``: without the statuses that only another group uses."""
        found = self.fields.get(field_name, {})
        return {ref: v.name for ref, v in found.items() if group in (None, v.group) or not v.group}


@dataclass
class NameCache:
    names: Names | None = None
    #: On the backend's monotonic clock.
    ask_again: float | None = None

    async def read(
        self, now: float, ask: Callable[[], Awaitable[CanonicalDirectory]]
    ) -> Names | None:
        """``None``: the helpdesk does not tell them now. A ticket is readable without them."""
        if self.ask_again is not None and now < self.ask_again:
            return self.names
        try:
            self.names = Names.of(await ask())
        except Exception as exc:  # noqa: BLE001 - whatever it is, the ticket stays readable
            log.warning("no names of groups and priorities: %s", type(exc).__name__)
            self.ask_again = now + RETRY_SEC
            return self.names
        self.ask_again = now + KEEP_SEC
        return self.names
