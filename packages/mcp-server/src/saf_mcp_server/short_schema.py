"""A shorter form of a tool's input schema: it is in the model's context for the whole session.

``x | None = None`` becomes ``anyOf`` with ``null`` and a default. A model leaves an argument out
instead, so only the type itself is shown. The server still accepts ``null``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_NOTHING = {"type": "null"}


def shortened(schema: Mapping[str, Any]) -> dict[str, Any]:
    properties = {name: _short(field) for name, field in schema.get("properties", {}).items()}
    return {**schema, "properties": properties}


def _short(field: Mapping[str, Any]) -> dict[str, Any]:
    choices = [choice for choice in field.get("anyOf", ()) if choice != _NOTHING]
    if len(choices) != 1 or field.get("default", 0) is not None:
        return dict(field)
    rest = {key: value for key, value in field.items() if key not in ("anyOf", "default")}
    return {**choices[0], **rest}
