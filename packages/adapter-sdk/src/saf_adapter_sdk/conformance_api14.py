"""Conformance check of adapter API 1.4: CONF-27, the names of the sending keys (core #112)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .conformance_base import Status, require, with_adapter
from .protocol import TicketSystemAdapter
from .sending_keys import SendingKeyVariables, are_variable_names, can_act

if TYPE_CHECKING:
    from .conformance import ConformanceTarget


async def conf_27(target: ConformanceTarget) -> Status:
    """An adapter that can send or change names the variables of the keys for it."""

    async def run(a: TicketSystemAdapter) -> None:
        names = a.sending_key_variables() if isinstance(a, SendingKeyVariables) else ()
        require(
            bool(names) or not can_act(a), "an adapter that sends or changes names no key variable"
        )
        # The name itself is not shown: it could be the key.
        require(
            are_variable_names(names),
            "sending_key_variables is no tuple of environment variable names",
        )

    await with_adapter(target, run)
    return "passed"
