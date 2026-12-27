"""Keyed hashes of customer references (H-07).

A plain hash of an e-mail address or contact id can be reversed by trying all likely values. The
store therefore keeps HMACs, whose random key lies in a file of its own next to the database: a copy
of the database alone does not reveal who the customer was.

A new key makes the old hashes useless, so it is created only together with a new database. Existing
data without its key is refused: an erasure would otherwise report "nothing found".
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path

from .models import ReplyRefused

_KEY_BYTES = 32


class KeyedHash:
    def __init__(self, path: Path, *, new_store: bool) -> None:
        """Call it while the database is locked: then only one process creates the key."""
        key = _read(path)
        if key is None and not new_store:
            raise ReplyRefused("reply_store_key_missing_or_damaged")
        self._key = key or _create(path)

    def __call__(self, value: str) -> str:
        return hmac.new(self._key, value.encode("utf-8"), hashlib.sha256).hexdigest()


def _read(path: Path) -> bytes | None:
    """``None`` for a missing, empty or damaged file."""
    try:
        key = bytes.fromhex(path.read_text(encoding="ascii").strip())
    except (FileNotFoundError, ValueError):
        return None
    return key if len(key) == _KEY_BYTES else None


def _create(path: Path) -> bytes:
    """All or nothing, readable for the owner only (on Windows the folder's rights apply)."""
    key = secrets.token_bytes(_KEY_BYTES)
    draft = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    handle = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(handle, "w", encoding="ascii") as file:
            file.write(key.hex())
            file.flush()
            os.fsync(file.fileno())
        draft.replace(path)
    finally:
        draft.unlink(missing_ok=True)
    return key
