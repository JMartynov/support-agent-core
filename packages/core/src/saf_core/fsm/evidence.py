"""What a tool or an article says, as evidence for the model: masked first, cut last, and marked."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from ..guardrails.pii_strip import mask

#: The answer of one tool.
TOOL_CHARS = 4_000
#: One article in the first step. The model cannot ask for its rest.
ARTICLE_CHARS = 8_000
CUT = " [CUT HERE: {n} more characters are not shown. Do not guess what they say.]"


def shortened(masked: str, most: int) -> str:
    """``masked``: nothing of a value is left in it, so it may be cut anywhere."""
    left = len(masked) - most
    return masked if left <= 0 else masked[:most] + CUT.format(n=left)


def _masked(value: Any) -> Any:
    """Each text on its own: in JSON a line break is the two characters ``\\n``, and the letter
    directly before a phone number would hide it from the masking."""
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, dict):
        return {key: _masked(one) for key, one in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_masked(one) for one in value]
    return value


def _plain(result: Any) -> Any:
    if isinstance(result, BaseModel):
        return result.model_dump(mode="json")
    if isinstance(result, list | tuple):
        return [_plain(one) for one in result]
    return result


def of_tool(tool: str, result: Any) -> str:
    plain = _masked(_plain(result))
    raw = plain if isinstance(plain, str) else json.dumps(plain, default=str, ensure_ascii=False)
    return f"{tool}: {shortened(mask(raw), TOOL_CHARS)}"


def of_article(kb_id: str, title: str, body: str) -> str:
    return shortened(mask(f"{kb_id}: {title}. {body}"), ARTICLE_CHARS)
