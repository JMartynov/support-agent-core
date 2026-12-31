"""Typed errors of the adapter interface and the plugin registry (ADR-012).

Adapters map every helpdesk failure to exactly one of these classes; the core never sees
``httpx`` or helpdesk-specific exceptions.
"""

from __future__ import annotations


class AdapterError(Exception):
    """Base class of every error an adapter may raise."""


class TransientNetworkError(AdapterError):
    """Connection reset or 5xx on a read; reads may be retried with backoff.

    From a write it says nothing about the outcome, unless it is a ``WriteNotSentError``."""


class WriteNotSentError(TransientNetworkError):
    """API 2.5: this call sent no byte of its write, so it stored nothing.

    Only for an error before the first byte: no connection could be opened, no connection was free,
    or a read before the write failed. Every other error of the connection is
    ``WriteTimeoutUnknownOutcome``. When in doubt, the outcome is unknown."""


class WriteTimeoutUnknownOutcome(AdapterError):  # noqa: N818 - name fixed by the spec
    """A write timed out and may or may not have been stored.

    This is a signal to RECONCILE via ``find_note_by_correlation_id``, never to retry the write.
    """

    def __init__(self, correlation_id: str, message: str = "write outcome unknown") -> None:
        super().__init__(f"{message} (correlation_id={correlation_id})")
        self.correlation_id = correlation_id


class RateLimitError(AdapterError):
    """HTTP 429 or an exhausted quota."""

    def __init__(self, retry_after_sec: float, message: str = "rate limited") -> None:
        super().__init__(f"{message}; retry after {retry_after_sec}s")
        self.retry_after_sec = retry_after_sec


class DailyQuotaExceededError(RateLimitError):
    """The adapter's optional daily quota is used up."""


class StaleContextError(AdapterError):
    """``expected_version`` no longer matches the ticket (optimistic concurrency)."""

    def __init__(self, expected: str, actual: str) -> None:
        super().__init__(f"stale context: expected version {expected!r}, actual {actual!r}")
        self.expected = expected
        self.actual = actual


class AuthError(AdapterError):
    """401/403: bad, expired or insufficient credentials."""


class ValidationAdapterError(AdapterError):
    """The helpdesk (or the adapter's own settings model) rejected the input."""


class NotFoundError(AdapterError):
    """Ticket, note or attachment does not exist (or is not visible)."""


class CapabilityNotSupportedError(AdapterError):
    """An optional method was called although the capability is not supported."""


class SilentWriteFailureError(AdapterError):
    """The helpdesk acknowledged a write that cannot be read back (before/after verify)."""


# ---------------------------------------------------------------------------- registry (ADR-012)


class AdapterRegistryError(Exception):
    """Base class of plugin-loading errors (raised by the core, not by adapters)."""


class AdapterConfigError(AdapterRegistryError):
    """No adapter is configured, or the configuration is malformed."""


class AdapterNotInstalledError(AdapterRegistryError):
    """No plugin with the requested name is installed."""

    def __init__(self, name: str, installed: list[str]) -> None:
        listed = ", ".join(sorted(installed)) or "none"
        super().__init__(f"adapter plugin {name!r} is not installed; installed plugins: {listed}")
        self.name = name
        self.installed = sorted(installed)


class IncompatibleAdapterError(AdapterRegistryError):
    """The plugin implements another major version of the adapter API, or needs a newer one."""

    def __init__(self, name: str, plugin_major: int | str | None, sdk_major: int | str) -> None:
        said = f"implements SDK API major {plugin_major}, this core needs {sdk_major}"
        if isinstance(plugin_major, str):
            said = f"needs adapter API {plugin_major}, this core has {sdk_major}. Update the core"
        super().__init__(f"adapter plugin {name!r} {said}")
        self.name = name
        self.plugin_major = plugin_major
        self.sdk_major = sdk_major
