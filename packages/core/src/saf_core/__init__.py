"""Headless agent core: FSM, policy, tool gateway, guardrails, knowledge (T-06).

The core is adapter-agnostic (ADR-012): it loads one adapter plugin by name from ``saf.yaml``
through the ``saf_adapter_sdk`` registry and never imports a concrete adapter.
"""

from .config import (
    CoreSettings,
    SafConfig,
    load_config,
    load_configured_adapter,
    load_core_settings,
)
from .fsm.runner import AgentRunner, correlation_id_for

# The Org AI Kill-Switch is org policy, not an LLM client: exported here so hosts without any
# model (the MCP server, ADR-007) use the same hot-reloaded, fail-closed switch (H-01).
from .llm_router.kill_switch import KILL_SWITCH_ENV, OrgKillSwitch, env_forces_off
from .llm_router.router import FakeLLMClient, LLMClient, LLMRequest, LLMResponse
from .models import (
    AuthContext,
    DraftReplyProposal,
    GroundingVerdict,
    HandoffCard,
    PolicyDecision,
    ProposalKind,
    RunOutcome,
    TicketEvent,
    TriageProposal,
)

__version__ = "0.1.0"

__all__ = [
    "AgentRunner",
    "AuthContext",
    "CoreSettings",
    "DraftReplyProposal",
    "FakeLLMClient",
    "GroundingVerdict",
    "HandoffCard",
    "KILL_SWITCH_ENV",
    "LLMClient",
    "OrgKillSwitch",
    "LLMRequest",
    "LLMResponse",
    "PolicyDecision",
    "ProposalKind",
    "RunOutcome",
    "SafConfig",
    "TicketEvent",
    "TriageProposal",
    "correlation_id_for",
    "env_forces_off",
    "load_config",
    "load_configured_adapter",
    "load_core_settings",
]
