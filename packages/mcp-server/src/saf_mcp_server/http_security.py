"""Streamable HTTP security (FR-10-04): loopback bind, Host/Origin allowlists, Bearer token.

Order per request: Host (DNS rebinding) → Origin (browser CSRF) → ``Authorization: Bearer``.
A bad Host or Origin is answered with 403, a missing or wrong token with 401. Requests without an
``Origin`` header (non-browser MCP clients) pass the Origin check. Only the Streamable HTTP
transport is offered; the legacy HTTP+SSE transport is not mounted.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .auth import BearerTokenVerifier, McpConfigError

LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
#: Binds that accept any address: no client ever sends them as ``Host``.
WILDCARD = frozenset({"0.0.0.0", "::", ""})  # noqa: S104 - recognised, not used as a bind
_WITH_PORT = re.compile(r"^(?:\[[^\]]+\]|[^:\[\]]+):\d{1,5}$")


def _netloc(host: str, port: int) -> str:
    if _WITH_PORT.match(host):
        return host
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def check_bind(
    host: str, *, allow_non_loopback: bool, extra_hosts: Iterable[str] = ()
) -> list[str]:
    """Refuse a non-loopback bind unless explicitly allowed; then return a warning to print.

    A wildcard bind also needs ``mcp.allowed_hosts``: the names clients use to reach this
    machine, which the Host check (DNS rebinding) must accept.
    """
    if host in LOOPBACK:
        return []
    if not allow_non_loopback:
        raise McpConfigError(
            f"refusing to listen on {host}: use 127.0.0.1, or pass --allow-non-loopback"
        )
    if host in WILDCARD and not tuple(extra_hosts):
        raise McpConfigError(
            f"listening on {host or 'all addresses'} needs mcp.allowed_hosts in saf.yaml: the "
            "host names clients use to reach this machine (every other Host is refused)"
        )
    return [
        f"WARNING: listening on {host}, not on loopback. Anyone who can reach this address and "
        "holds the token can use the server."
    ]


def _bound_names(host: str) -> set[str]:
    return {*LOOPBACK} | (set() if host in WILDCARD else {host})


def allowed_hosts(host: str, port: int, extra: Iterable[str] = ()) -> frozenset[str]:
    """Loopback, the bind address (unless a wildcard) and the configured ``allowed_hosts``."""
    return frozenset(_netloc(h, port).lower() for h in {*_bound_names(host), *extra})


def allowed_origins(host: str, port: int, extra: Iterable[str] = ()) -> frozenset[str]:
    local = {f"http://{_netloc(h, port)}" for h in _bound_names(host)}
    return frozenset(o.lower().rstrip("/") for o in {*local, *extra})


class HttpGuard:
    """ASGI middleware in front of the MCP Streamable HTTP app."""

    def __init__(
        self,
        app: ASGIApp,
        verifier: BearerTokenVerifier,
        hosts: frozenset[str],
        origins: frozenset[str],
    ) -> None:
        self._app = app
        self._verifier = verifier
        self._hosts = frozenset(h.lower() for h in hosts)
        self._origins = origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":  # startup/shutdown reach the MCP app unchanged
            await self._app(scope, receive, send)
            return
        if scope["type"] != "http":  # e.g. websocket: not offered, closed before accepting
            await send({"type": "websocket.close", "code": 1008})
            return
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if headers.get("host", "").lower() not in self._hosts:
            response = PlainTextResponse("Forbidden: host", status_code=403)
        elif origin is not None and origin.lower().rstrip("/") not in self._origins:
            response = PlainTextResponse("Forbidden: origin", status_code=403)
        elif not self._verifier.verify(headers.get("authorization")):
            response = PlainTextResponse(
                "Unauthorized", status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )
        else:
            await self._app(scope, receive, send)
            return
        await response(scope, receive, send)
