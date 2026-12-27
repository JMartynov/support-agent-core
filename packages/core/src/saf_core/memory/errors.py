"""Typed memory errors (T-15). Messages name ids or keys only, never stored text."""

from __future__ import annotations

from .trust import StoredInjectionBlockedError


class MemoryLayerError(Exception):
    """Base class of the memory layer errors."""


class CorruptedDAGError(MemoryLayerError):
    """FR-15-01 / EC-15-02: a cycle, a broken parent or a cross-session link in ``message_dag``."""


class MessageNotFoundError(MemoryLayerError, LookupError):
    """The message does not exist in the session (or has expired)."""


class DuplicateMessageError(MemoryLayerError):
    """A message id is written once; an edit is a new branch, never an overwrite."""


class FactKeyNotAllowedError(MemoryLayerError, ValueError):
    """FR-15-02: ``customer_facts`` accepts only the configured key allowlist."""


class FactValueRejectedError(MemoryLayerError, ValueError):
    """A fact value is a short label; free text, personal data or secrets are refused."""


class SubjectChangeError(MemoryLayerError):
    """A rewrite of a stored item cannot move it to another data subject."""


class ErasedMeanwhileError(MemoryLayerError):
    """A person's data was erased since the text was made: it may be about that person."""


class BlobDirectoryRequiredError(MemoryLayerError):
    """Rows to delete reference blobs, but no blob store was given: deleting the rows would
    orphan the files (and the personal data in them), so nothing is deleted."""


__all__ = [
    "BlobDirectoryRequiredError",
    "CorruptedDAGError",
    "DuplicateMessageError",
    "ErasedMeanwhileError",
    "FactKeyNotAllowedError",
    "FactValueRejectedError",
    "MemoryLayerError",
    "MessageNotFoundError",
    "StoredInjectionBlockedError",
    "SubjectChangeError",
]
