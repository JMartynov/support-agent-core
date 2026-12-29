"""Typed errors of the Tool Gateway. Each carries a stable ``code`` label."""

from __future__ import annotations


class GatewayError(Exception):
    code = "GATEWAY_ERROR"


class ToolNotAllowedError(GatewayError):
    code = "TOOL_NOT_ALLOWED"


class ToolBudgetExceededError(GatewayError):
    """The per-ticket tool budget (calls or wall clock) is used up: the loop is cut by code."""

    code = "TOOL_BUDGET_EXCEEDED"


#: The name for the hard loop cutoff.
BudgetExceededError = ToolBudgetExceededError


class WriteOutcomeUnknownError(GatewayError):
    """The write timed out and reconciliation found no note: the outcome stays AMBIGUOUS."""

    code = "WRITE_OUTCOME_UNKNOWN"
