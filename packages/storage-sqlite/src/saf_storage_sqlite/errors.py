"""Storage errors (T-04)."""

from __future__ import annotations


class StorageError(Exception):
    """Base class of storage errors."""


class FTS5UnavailableError(StorageError):
    """The SQLite build has no FTS5 module (startup self-check)."""


class UnsafeFilesystemError(StorageError):
    """The database path is on a network file system where WAL is unsafe."""


class NewerDatabaseError(StorageError):
    """The database was upgraded by a newer version of the program."""


class IdempotencyPayloadMismatchError(StorageError):
    """Same (tenant, idempotency key, step) was recorded with a different payload hash."""


class PersonalDataInAuditError(StorageError):
    """Something that looks like personal data was passed to the immutable audit trail."""
