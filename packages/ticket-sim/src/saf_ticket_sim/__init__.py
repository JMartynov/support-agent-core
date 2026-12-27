"""Generic ``ticket-sim`` harness: seed → run → verify → cleanup over any adapter plugin (T-05).

The harness knows no helpdesk: it loads a ``SimBackend`` by name from the ``saf.sim_backends``
entry-point group (ADR-012) and talks to the adapter only through ``TicketSystemAdapter``.
"""

__version__ = "0.1.0"
