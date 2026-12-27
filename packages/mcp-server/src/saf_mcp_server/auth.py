"""Verified identity for Mode B (FR-10-02).

``tenant_id``, ``acl_scopes`` and ``staff_ref`` come only from the local configuration (the
``mcp`` section of ``saf.yaml``); no tool accepts them as an argument. Streamable HTTP adds a
Bearer token read from an environment variable (never from a file in the repository) and compared
in constant time. There is one local token per laptop; per-user / per-role tokens are
not implemented.
"""

from __future__ import annotations

import hmac
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, ValidationError
from saf_core import AuthContext, SafConfig

from .company_rules import CompanyRule, CompanyRules
from .models import TicketStage

TOKEN_ENV_DEFAULT = "SAF_MCP_TOKEN"  # noqa: S105 - the variable's name, not a token
MIN_TOKEN_LENGTH = 32
#: Argument names that would let a client choose its own scope; every tool call carrying one is
#: refused before it reaches a tool.
FORBIDDEN_ARGUMENTS = frozenset(
    {"tenant_id", "acl_scopes", "acl_scope", "auth", "auth_ctx", "staff_ref"}
)


class McpConfigError(Exception):
    """The MCP server cannot start safely with this configuration."""


#: Forms of a placeholder, not words: a real id may be "1088-id".
_PLACEHOLDER = re.compile(r"(?i:todo|tbd|changeme|placeholder|xxx+|(?:your|replace)[-_].*)")
_VARIABLE = ("STAGE_ID", "STATUS_ID")


def _no_placeholder(value: str) -> str:
    """A placeholder never matches, so files of closed tickets would silently stay."""
    if _PLACEHOLDER.fullmatch(value) or value.endswith(_VARIABLE):
        raise ValueError("a placeholder; use the real status id")
    return value


StatusId = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,64}$"), AfterValidator(_no_placeholder)
]


class AttachmentsSection(BaseModel):
    """``mcp.attachments`` (H-13), with or without the support chat. Missing or ``enabled: false``:
    the tool does not exist and nothing is ever downloaded."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    #: Where files are kept on this computer; relative to ``saf.yaml``.
    folder: Path = Path("saf_attachments")
    keep_days: int = Field(default=7, ge=1, le=30)
    #: Helpdesk status ids of a closed ticket: its files are deleted and no longer downloaded.
    closed_statuses: tuple[StatusId, ...] = ()
    #: Known problems of the product (``saf_core.attachments.problems``); relative to ``saf.yaml``.
    known_problems_file: Path | None = None
    #: A best-effort step that hides passwords and keys in what is shown of a file. Off by the
    #: owner's decision: file contents go to the model as they are.
    hide_passwords: bool = False

    def under(self, base: Path) -> AttachmentsSection:
        known = self.known_problems_file
        paths = {"folder": base / self.folder, "known_problems_file": known and base / known}
        return self.model_copy(update=paths)


class SupportChatSection(BaseModel):
    """``mcp.support_chat`` (H-10): its presence switches the staff chat on."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The helpdesk's status id (as the tools show it in ``status_ref``) -> stage of the workflow.
    #: A status that is not listed gets its stage from who wrote last.
    stages: dict[str, TicketStage] = Field(default_factory=dict)
    #: The older place of ``mcp.attachments`` (issue #110); only one of the two may be there.
    attachments: AttachmentsSection = AttachmentsSection()
    #: Notes, hand-overs and replies only on the ticket the chat is open for (issue #164).
    write_only_to_open_ticket: StrictBool = True
    #: The older place of ``mcp.company_rules`` (issue #250); only one of the two may be there.
    company_rules: CompanyRules = ()


class TicketSearchSection(BaseModel):
    """``mcp.ticket_search`` (H-16). Off by default: then its tools do not exist."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    #: Searches and counts per minute of this server process.
    max_per_minute: int = Field(default=20, ge=1, le=120)
    #: Our own limit for the order of the work (H-20): who waits longer comes before the others.
    waiting_limit_min: int | None = Field(default=None, ge=1, le=525_600)


class SourceSection(BaseModel):
    """One entry of ``mcp.sources``. ``plugin`` is the installed plugin; everything else is passed
    to it unchanged."""

    model_config = ConfigDict(frozen=True, extra="allow")

    plugin: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")

    @property
    def options(self) -> dict[str, object]:
        return dict(self.model_extra or {})


#: Exact ids as text, no patterns; the same form as the tools accept.
AllowedTicket = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]
SourceName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]


class McpSection(BaseModel):
    """The ``mcp`` section of ``saf.yaml`` (local, per laptop)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=128)
    acl_scopes: tuple[str, ...] = ()
    #: An opaque helpdesk staff id (no e-mail address or name: it goes into the audit trail).
    staff_ref: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    #: Local SQLite file (ledger, audit trail, knowledge index); relative to ``saf.yaml``.
    database: Path = Path("saf_mcp.sqlite")
    token_env: str = Field(default=TOKEN_ENV_DEFAULT, pattern=r"^[A-Z][A-Z0-9_]{0,63}$")
    #: Extra browser origins allowed for Streamable HTTP (loopback origins are always allowed).
    allowed_origins: tuple[str, ...] = ()
    #: Minutes before the local knowledge index is re-synced from the helpdesk.
    knowledge_refresh_min: int = Field(default=15, ge=1, le=1440)
    #: Host names (``name`` or ``name:port``) accepted in the ``Host`` header besides loopback and
    #: the bind address; required for a wildcard bind (``--host 0.0.0.0``).
    allowed_hosts: tuple[Annotated[str, Field(pattern=r"^[A-Za-z0-9.\-\[\]:]{1,255}$")], ...] = ()

    #: Write the unapproved draft reply into the hand-over note.
    #: Off by default: a paused ticket's note then holds no draft (T-10, issue #57).
    handover_draft: bool = False
    #: [proposed] Hand-over notes for one state of a ticket and one reason (issue #113).
    max_handover_notes: int = Field(default=5, ge=1, le=20)
    #: For test runs only (issue #66): no other ticket can be opened. Absent: no limit; an empty
    #: list: no ticket at all.
    test_ticket_allowlist: tuple[AllowedTicket, ...] | None = None
    #: Reading customer attachments (H-13). Use ``attachment_settings``: it knows the older place.
    attachments: AttachmentsSection = AttachmentsSection()
    #: The staff support chat (H-10); absent: neither its tool nor its prompt exists.
    support_chat: SupportChatSection | None = None
    #: The company's own working rules for Claude, with and without the chat (issues #167, #250).
    #: They only add text. Use ``rules``: it knows the older place.
    company_rules: CompanyRules = ()
    #: An opened ticket gets a hint if a colleague wrote on it in these minutes (H-22).
    colleague_recent_min: int = Field(default=60, ge=1, le=10_080)
    #: Finding, listing and counting tickets (H-16).
    ticket_search: TicketSearchSection = TicketSearchSection()
    #: Internal sources of this computer, by the name that the model sees. None by default.
    sources: dict[SourceName, SourceSection] = Field(default_factory=dict)

    @property
    def attachment_settings(self) -> AttachmentsSection:
        chat = self.support_chat
        if chat is not None and "attachments" in chat.model_fields_set:
            return chat.attachments
        return self.attachments

    @property
    def rules(self) -> CompanyRules:
        chat = self.support_chat
        return self.company_rules or (chat.company_rules if chat is not None else ())

    def auth_context(self) -> AuthContext:
        return AuthContext(
            tenant_id=self.tenant_id, acl_scopes=self.acl_scopes, staff_ref=self.staff_ref
        )


def _raw_section(config: SafConfig) -> dict[str, object]:
    raw = (config.model_extra or {}).get("mcp")
    if not isinstance(raw, Mapping):
        raise McpConfigError("saf.yaml needs an 'mcp' section with tenant_id")
    if raw.get("support_chat", {}) is None:
        raise McpConfigError(
            "mcp.support_chat is empty: write 'support_chat: {}' to switch the chat on, or remove "
            "the line"
        )
    _refuse_two_places(raw)
    if raw.get("test_ticket_allowlist", ()) is None:
        raise McpConfigError(
            "mcp.test_ticket_allowlist is empty: write [] to refuse every ticket or remove the line"
        )
    return dict(raw)


def _refuse_two_places(raw: Mapping[str, object]) -> None:
    chat = raw.get("support_chat")
    for moved in ("attachments", "company_rules"):
        if moved in raw and isinstance(chat, Mapping) and moved in chat:
            raise McpConfigError(
                f"mcp.{moved} and mcp.support_chat.{moved} are both there: keep mcp.{moved} "
                "(it works with and without the chat) and remove the other one"
            )


def load_mcp_section(config: SafConfig) -> McpSection:
    raw = _raw_section(config)
    try:
        section = McpSection.model_validate(raw)
    except ValidationError as exc:
        raise McpConfigError(f"invalid mcp section: {_fields(exc)}") from None
    database = section.database
    if database.is_absolute():
        return section
    return section.model_copy(update={"database": config.base_dir / database})


def _fields(exc: ValidationError) -> str:
    return ", ".join(sorted({".".join(map(str, _place(e["loc"]))) for e in exc.errors()}))


def _place(loc: tuple[int | str, ...]) -> tuple[int | str, ...]:
    """Without an unknown key inside a company rule: it may be the text of the rule."""
    if "company_rules" not in loc:
        return loc
    known = (*McpSection.model_fields, *SupportChatSection.model_fields, *CompanyRule.model_fields)
    return tuple(p if isinstance(p, int) or p in known else "(unknown field)" for p in loc)


class BearerTokenVerifier:
    """Checks ``Authorization: Bearer <token>`` with ``hmac.compare_digest``."""

    def __init__(self, token: str) -> None:
        if len(token) < MIN_TOKEN_LENGTH:
            raise McpConfigError(f"the MCP token must be at least {MIN_TOKEN_LENGTH} characters")
        self._token = token.encode("utf-8")

    @classmethod
    def from_env(cls, name: str, environ: Mapping[str, str]) -> BearerTokenVerifier:
        token = environ.get(name, "")
        if not token:
            raise McpConfigError(f"environment variable {name} is not set (HTTP needs a token)")
        return cls(token)

    def verify(self, header: str | None) -> bool:
        if not header:
            return False
        scheme, _, presented = header.partition(" ")
        if scheme.lower() != "bearer" or not presented:
            return False
        return hmac.compare_digest(presented.strip().encode("utf-8"), self._token)
