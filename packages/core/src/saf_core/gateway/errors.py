"""Typed errors of the Tool Gateway. Each carries a stable ``code`` label."""

from __future__ import annotations


class GatewayError(Exception):
    code = "GATEWAY_ERROR"


class ToolNotAllowedError(GatewayError):
    code = "TOOL_NOT_ALLOWED"


class ToolBudgetExceededError(GatewayError):
    """The per-ticket tool budget (calls or wall clock) is used up: the loop is cut by code."""

    code = "TOOL_BUDGET_EXCEEDED"


class RunTimeUpError(ToolBudgetExceededError):
    """The time of the run is used up, or too little is left for a model call."""

    code = "RUN_TIME_LIMIT"


class SwitchedOffError(GatewayError):
    """The AI was switched off while the run was working. Nothing was sent."""

    code = "SWITCHED_OFF"


class ArticleSearchFailedError(GatewayError):
    """The search in the articles failed. That is not "no article found"."""

    code = "ARTICLE_SEARCH_FAILED"


#: The name for the hard loop cutoff.
BudgetExceededError = ToolBudgetExceededError


class WriteOutcomeUnknownError(GatewayError):
    """The write timed out and reconciliation found no note: the outcome stays AMBIGUOUS."""

    code = "WRITE_OUTCOME_UNKNOWN"
