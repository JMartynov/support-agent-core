"""Typed errors of the Tool Gateway (T-06, T-13). Each carries a stable ``code`` label."""

from __future__ import annotations


class GatewayError(Exception):
    code = "GATEWAY_ERROR"


class ToolNotAllowedError(GatewayError):
    code = "TOOL_NOT_ALLOWED"


class ToolBudgetExceededError(GatewayError):
    """The per-ticket tool budget (calls or wall clock) is used up: the loop is cut by code."""

    code = "TOOL_BUDGET_EXCEEDED"


#: The name T-13 (FR-13-06) uses for the hard loop cutoff.
BudgetExceededError = ToolBudgetExceededError


class WriteOutcomeUnknownError(GatewayError):
    """The write timed out and reconciliation found no note: the outcome stays AMBIGUOUS."""

    code = "WRITE_OUTCOME_UNKNOWN"
