"""No key that can act on tickets in the process a model works with (ADR-013, core #112)."""

from __future__ import annotations

from collections.abc import Mapping

from saf_adapter_sdk import SendingKeyVariables, TicketSystemAdapter, are_variable_names, can_act

from .auth import McpConfigError


def _ask_for_key_names(adapter: TicketSystemAdapter) -> tuple[str, ...]:
    if not isinstance(adapter, SendingKeyVariables):
        return ()
    try:
        return adapter.sending_key_variables()
    except Exception as exc:  # noqa: BLE001 - its text could hold a key
        raise McpConfigError(
            f"not started: the adapter's sending_key_variables failed ({type(exc).__name__})"
        ) from None


def _sending_key_names(adapter: TicketSystemAdapter) -> tuple[str, ...]:
    names = _ask_for_key_names(adapter)
    if not are_variable_names(names):
        raise McpConfigError(
            "not started: the adapter's sending_key_variables is no tuple of variable names"
        )
    if not names and can_act(adapter):
        raise McpConfigError(
            "not started: the adapter can send replies or change tickets, but does not name the "
            "variables of its keys (sending_key_variables, adapter API 1.4). Update it."
        )
    return names


def refuse_sending_keys(adapter: TicketSystemAdapter, environ: Mapping[str, str]) -> None:
    """The key for approved replies and changes stays out of the process a model works with
    (ADR-013, core #112). Only the adapter knows the variables' names: its settings rename them."""
    if found := [name for name in _sending_key_names(adapter) if environ.get(name)]:
        raise McpConfigError(
            f"not started: {', '.join(found)} is set in this server's environment. It holds a key "
            "that can send customer replies or change tickets, and a model works with this server. "
            "Set it only in the approver's process."
        )
