"""The demo shows everything the product can do for tickets: a new tool or workflow without a scene
fails the tests of the connector's repository."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from saf_mcp_server import chat, server

from .. import steps
from .desk import (
    Approve,
    AutomaticNote,
    CopiedArticle,
    Happens,
    Mail,
    NeedsPerson,
    Overview,
    Publish,
    Refused,
    Reject,
    Release,
    Say,
    Scene,
)
from .workspace import product_skills


def product_steps() -> frozenset[str]:
    """Everything the MCP server's tools can do, as steps (``steps.py``)."""
    parts = {f"{steps.READ}:{part}" for part in server.PART_TEXTS}
    kinds = {f"{steps.NOTE}:{kind}" for kind in server.KIND_TEXTS}
    rest = {steps.KNOWLEDGE, steps.REPLY, *INSIDE[steps.FIND], *INSIDE[steps.FILE]}
    # The rules for the chat are not a feature: the scene with the command shows them. Ticket
    # changes are off by default, also in the demo.
    return frozenset((parts | kinds | rest) - {steps.GUIDE, steps.CHANGES})


#: Tools that always offer all their steps.
INSIDE = {
    steps.FIND: (steps.FOUND, steps.COUNTS, steps.NEXT),
    steps.FILE: (steps.FILE_INFO, steps.FILE_TEXT, steps.FILE_PICTURE),
}


def offered_steps(tools: Mapping[str, Mapping[str, Any]]) -> frozenset[str]:
    """What a server offers. ``tools``: name -> input schema."""
    return frozenset(step for name in tools for step in _inside(name, tools[name]))


def _inside(name: str, schema: Mapping[str, Any]) -> Iterable[str]:
    if name not in (steps.READ, steps.NOTE):
        return INSIDE.get(name, (name,))
    fields = schema["properties"]
    chosen = fields["parts"]["items"] if name == steps.READ else fields["kind"]
    return [f"{name}:{one}" for one in chosen.get("enum") or [chosen["const"]]]


def without_a_scene(scenes: Sequence[Scene]) -> list[str]:
    """Steps of the tools, workflows and kinds of scene steps that no scene shows."""
    shown = {tool for scene in scenes for tool in scene.tools} | {
        skill for scene in scenes for skill in scene.skills
    }
    wanted = {*product_steps(), *(path.name for path in product_skills()), chat.PROMPT_NAME}
    played = {type(step) for scene in scenes for step in scene.steps}
    # ``Decide`` belongs to the other sets of tickets: there the outcome is open.
    kinds = {Mail, Say, Approve, Reject, Refused, Release, Publish, Overview, NeedsPerson, Happens}
    kinds |= {AutomaticNote, CopiedArticle}
    kinds -= played
    return sorted(wanted - shown) + sorted(kind.__name__ for kind in kinds)


def shown_twice(scenes: Sequence[Scene]) -> list[str]:
    """Features that more than one scene shows, and scenes that show nothing new."""
    count = Counter(feature for scene in scenes for feature in scene.features)
    twice = [feature for feature, times in count.items() if times > 1]
    return sorted(twice) + [scene.id for scene in scenes if not scene.features]


def not_offered(offered: Iterable[str]) -> list[str]:
    """Steps that this demo's server does not offer: its settings leave one out."""
    return sorted(product_steps() - set(offered))
