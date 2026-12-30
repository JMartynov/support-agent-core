"""One hash for the settings of a connector that influence answers."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any


def _sorted(value: Any) -> Any:
    """The same for the same content: neither keys, sets nor lists of names have an order here."""
    if isinstance(value, Mapping):
        return {str(key): _sorted(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, list | tuple | set | frozenset):
        return sorted((_sorted(one) for one in value), key=lambda one: json.dumps(one))
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value)


def settings_hash(settings: Mapping[str, Any]) -> str:
    """The connector chooses what goes in: only names and switches that decide what is read or
    shown. A key, an address or a time would change the hash although every answer stays the same,
    and the hash of a short secret can be guessed."""
    text = json.dumps(_sorted(settings), separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()
