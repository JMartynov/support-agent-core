"""Which server, rules and tool texts led to an answer in the chat?

The model works in the client, so its name is ``unknown`` here. The client says who it is when it
connects; that is any text, so it is cleaned and cut, and it proves nothing.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver.tools import Tool
from saf_core.identity import (
    CONFIG_IDENTITY,
    RUN_DETAILS,
    UNKNOWN,
    article_hash,
    articles,
    client_label,
    config_identity,
    core_build,
    digest,
    ticket_hash,
)
from saf_core.models import KnowledgeHit

if TYPE_CHECKING:
    from .service import McpBackend

#: Nobody knows which of them the model used, so the newest are recorded.
MAX_ARTICLES = 20
_MAX_TICKETS = 500
_UNKNOWN_MODEL = {"provider": UNKNOWN, "model": UNKNOWN, "region": UNKNOWN}
#: Name and version of the client whose call is being answered.
_client: ContextVar[tuple[str, str]] = ContextVar("saf_client", default=(UNKNOWN, UNKNOWN))


@contextmanager
def called_by(session: Any) -> Iterator[None]:
    info = getattr(getattr(session, "client_params", None), "client_info", None)
    names = client_label(getattr(info, "name", "")), client_label(getattr(info, "version", ""))
    token = _client.set(names)
    try:
        yield
    finally:
        _client.reset(token)


def _keep_newest(memory: dict[str, Any], limit: int) -> None:
    while len(memory) > limit:
        del memory[next(iter(memory))]


def tool_texts(tools: Sequence[Tool]) -> dict[str, object]:
    """All that a client is told about the tools."""
    return {
        tool.name: {
            "description": tool.description,
            "parameters": tool.parameters,
            "output": tool.output_schema,
        }
        for tool in tools
    }


@dataclass
class ChatIdentity:
    #: Without a server (tests, other hosts) there are no tool texts.
    _tools_hash: str = UNKNOWN
    _prompt_hash: str = UNKNOWN
    _config: dict[str, object] | None = None
    _versions: dict[str, str] = field(default_factory=dict)
    _articles: dict[str, str] = field(default_factory=dict)

    def offer(self, tools: Sequence[Tool], *prompts: str) -> None:
        """``prompts``: the fixed texts of the server for the model. The program is read now: later
        the checkout may be another one, and git would hold up the calls of other tickets."""
        core_build()
        self._tools_hash, self._prompt_hash = digest(tool_texts(tools)), digest(prompts)
        self._config = None

    def read(self, ticket_id: str, version: str) -> None:
        self._versions.pop(ticket_id, None)
        self._versions[ticket_id] = version
        _keep_newest(self._versions, _MAX_TICKETS)

    def show(self, hits: Sequence[KnowledgeHit]) -> None:
        for hit in hits:
            self._articles.pop(hit.kb_id, None)
            self._articles[hit.kb_id] = article_hash(hit.title, hit.body)
        _keep_newest(self._articles, MAX_ARTICLES)

    def _with_cited(self, record: Mapping[str, Any]) -> list[dict[str, str]]:
        """A reply may cite what was shown before a restart, or what has changed since."""
        shown = articles(self._articles)
        cited = record.get(RUN_DETAILS, {}).get("articles", [])
        return shown + [article for article in cited if article not in shown]

    def _configuration(self, backend: McpBackend) -> dict[str, object]:
        rules = {
            "policy": backend.settings.policy.model_dump(mode="json"),
            "company_rules": [rule.model_dump(mode="json") for rule in backend.company_rules],
        }
        found = config_identity(backend.settings, rules, self._prompt_hash, [_UNKNOWN_MODEL])
        return {**found, "tools_hash": self._tools_hash}

    def fields(self, backend: McpBackend, record: Mapping[str, object]) -> dict[str, object]:
        """Both parts for a record about ``record["ticket_id"]``."""
        if self._config is None:
            self._config = self._configuration(backend)
        ticket_id = str(record["ticket_id"])
        name, version = _client.get()
        return {
            CONFIG_IDENTITY: {
                **self._config,
                **backend.connector.as_dict(),
                "client_name": name,
                "client_version": version,
            },
            RUN_DETAILS: {
                "ticket_hash": ticket_hash(ticket_id, self._versions.get(ticket_id)),
                "articles": self._with_cited(record),
                "model_calls": UNKNOWN,
            },
        }
