"""Local out-of-band blob store clean-up (T-15 FR-15-04).

``message_dag`` and ``case_summaries`` keep only a ``blob_ref`` (attachments and long bodies live
outside SQLite). A blob reference is a plain file name inside one configured directory: anything
with a path separator, a parent reference, a leading dot or a trailing dot/space is refused —
on write (``check_blob_ref``) and again on delete — so a stored reference can never make the
clean-up delete a file outside the blob directory. Windows treats ``blob1.`` like ``blob1`` and
``BLOB1`` like ``blob1``; ``blob_key`` is the normalised form used to decide whether a file is
still referenced.

``BlobStore`` only removes files. Which names are due for deletion is kept durably in the
database (``blob_pending.py``), written in the same transaction that deletes the rows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_SAFE_REF = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9_-])?$")


class InvalidBlobRefError(ValueError):
    """A blob reference that is not a plain, unambiguous file name."""


def is_safe_ref(ref: str) -> bool:
    return bool(_SAFE_REF.match(ref)) and ".." not in ref


def check_blob_ref(ref: str | None) -> None:
    """Refuse an unsafe reference before it is stored (``None`` = no blob)."""
    if ref is not None and not is_safe_ref(ref):
        raise InvalidBlobRefError("blob_ref must be a plain file name (letters, digits, ._-)")


def blob_key(ref: str) -> str:
    """Case- and trailing-dot/space-insensitive key (how Windows resolves the file name)."""
    return ref.rstrip(". ").lower()


@dataclass(frozen=True)
class BlobDeletion:
    """Counts only (Zero-PII): files removed, references without a file, refused references,
    files that could not be removed (kept for retry), files kept because a row references them."""

    deleted: int = 0
    missing: int = 0
    refused: int = 0
    failed: int = 0
    kept: int = 0

    @property
    def ok(self) -> bool:
        return self.refused == 0 and self.failed == 0

    def as_dict(self) -> dict[str, int]:
        return {
            "deleted": self.deleted,
            "missing": self.missing,
            "refused": self.refused,
            "failed": self.failed,
            "kept": self.kept,
        }


class BlobStore:
    """Files named by ``blob_ref`` directly inside ``root``."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def path_for(self, ref: str) -> Path | None:
        """The file of ``ref``, or ``None`` when the reference is not a safe plain file name."""
        if not is_safe_ref(ref):
            return None
        candidate = self.root / ref
        return candidate if candidate.parent == self.root else None

    def remove(self, ref: str) -> str:
        """Remove one file: ``deleted``, ``missing``, ``refused`` or ``failed`` (``OSError``)."""
        path = self.path_for(ref)
        if path is None:
            return "refused"
        if not (path.is_symlink() or path.exists()):
            return "missing"
        if not path.is_symlink() and not path.is_file():
            return "refused"  # a directory is never a blob
        try:
            path.unlink()  # a symlink is removed itself, its target is never followed
        except OSError:
            return "failed"
        return "deleted"
