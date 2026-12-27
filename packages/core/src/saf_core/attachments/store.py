"""Where downloaded attachments are kept on the engineer's computer (H-13).

``<root>/<hash of tenant and ticket>/<hash of file id>.bin``. No name chosen by a customer is ever
used as a path. The time of the file is the time of the download; there is no other record.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .archives import check_archive
from .kinds import HEAD_BYTES, AttachmentRefused, Kind, kind_of
from .limits import DEFAULT_LIMITS, Limits

DAY = 86_400
_OURS = re.compile(r"[0-9a-f]{32}\.(?:bin|[0-9a-f]{32}\.part)")
_FOLDER = re.compile(r"[0-9a-f]{32}")
#: A partial file this old belongs to no running download.
_PART_SEC = 3600


def _hash(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True)
class FileRef:
    tenant_id: str
    ticket_id: str
    file_id: str

    @property
    def folder(self) -> str:
        return _hash(self.tenant_id, self.ticket_id)

    @property
    def name(self) -> str:
        return _hash(self.tenant_id, self.ticket_id, self.file_id)


@dataclass(frozen=True)
class Stored:
    path: Path
    kind: Kind
    size: int
    downloaded_at: float
    delete_after: float
    sha256: str = ""  # only from ``save``


@dataclass
class _Part:
    """A file while it arrives."""

    path: Path
    max_bytes: int
    too_much: str
    size: int = 0
    head: bytes = b""
    kind: Kind | None = None
    digest: hashlib._Hash = field(default_factory=hashlib.sha256)

    def take(self, chunk: bytes) -> bytes:
        self.size += len(chunk)
        if self.size > self.max_bytes:
            raise AttachmentRefused(self.too_much)
        self.digest.update(chunk)
        if self.kind is None:
            self.head += chunk
            if len(self.head) >= HEAD_BYTES:
                self.settle()
        return chunk

    def settle(self) -> Kind:
        if self.kind is None:
            self.kind = kind_of(self.head[:HEAD_BYTES])
        return self.kind


@dataclass
class AttachmentStore:
    root: Path
    keep_days: int = 7
    limits: Limits = DEFAULT_LIMITS
    clock: Callable[[], float] = time.time

    # ------------------------------------------------------------------ save
    async def save(self, ref: FileRef, chunks: AsyncIterator[bytes]) -> Stored:
        """Store what arrives, or refuse it and leave nothing behind."""
        folder = self.root / ref.folder
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        part = self._part(folder, ref)
        try:
            await self._receive(part, chunks)
            kind = part.settle()
            await asyncio.to_thread(check_archive, part.path, kind, self.limits)
            os.replace(part.path, self._path(ref))
        except TimeoutError:
            raise AttachmentRefused("download_timeout") from None
        finally:
            part.path.unlink(missing_ok=True)
        stored = self.get(ref)
        if stored is None:  # pragma: no cover - a virus scanner took it
            raise AttachmentRefused("not_text")
        return Stored(**{**vars(stored), "sha256": part.digest.hexdigest()})

    def _part(self, folder: Path, ref: FileRef) -> _Part:
        used = sum(f.stat().st_size for f in folder.glob("*.bin") if f != self._path(ref))
        room = self.limits.ticket_bytes - used
        path = folder / f"{ref.name}.{uuid.uuid4().hex}.part"
        if room < self.limits.download_bytes:
            return _Part(path, room, "ticket_folder_full")
        return _Part(path, self.limits.download_bytes, "too_large")

    async def _receive(self, part: _Part, chunks: AsyncIterator[bytes]) -> None:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(part.path, flags, 0o600), "wb") as target:
            async with asyncio.timeout(self.limits.download_sec):
                async for chunk in chunks:
                    target.write(part.take(chunk))

    # ------------------------------------------------------------------ find
    def _path(self, ref: FileRef) -> Path:
        return self.root / ref.folder / f"{ref.name}.bin"

    def get(self, ref: FileRef) -> Stored | None:
        path = self._path(ref)
        try:
            info = path.stat()
            with path.open("rb") as file:
                kind = kind_of(file.read(HEAD_BYTES))
        except (OSError, AttachmentRefused):
            return None
        delete_after = info.st_mtime + self.keep_days * DAY
        if delete_after <= self.clock():
            self._delete(path)
            return None
        return Stored(path, kind, info.st_size, info.st_mtime, delete_after)

    # ------------------------------------------------------------------ delete
    def discard(self, ref: FileRef) -> None:
        self._delete(self._path(ref))

    def count(self, tenant_id: str, ticket_id: str) -> int:
        folder = self.root / FileRef(tenant_id, ticket_id, "").folder
        return len(list(folder.glob("*.bin")))

    def count_all(self) -> int:
        return sum(len(list(folder.glob("*.bin"))) for folder in self._folders())

    def delete_ticket(self, tenant_id: str, ticket_id: str) -> int:
        return self._delete_where(self.root / FileRef(tenant_id, ticket_id, "").folder, 0)

    def delete_all(self) -> int:
        return sum(self._delete_where(folder, 0) for folder in self._folders())

    def sweep(self) -> int:
        """Delete what is older than ``keep_days``."""
        return sum(self._delete_where(folder, self.keep_days * DAY) for folder in self._folders())

    def _folders(self) -> Iterator[Path]:
        if self.root.is_dir():
            yield from [f for f in self.root.iterdir() if _FOLDER.fullmatch(f.name) and f.is_dir()]

    def _delete_where(self, folder: Path, older_than: float) -> int:
        """Only files this class has written; anything else in the folder is left alone."""
        if not folder.is_dir():
            return 0
        deleted = 0
        for path in [p for p in folder.iterdir() if _OURS.fullmatch(p.name)]:
            limit = min(older_than, _PART_SEC) if path.suffix == ".part" else older_than
            deleted += self._too_old(path, limit) and self._delete(path) and path.suffix == ".bin"
        with contextlib.suppress(OSError):  # not empty
            folder.rmdir()
        return deleted

    def _too_old(self, path: Path, seconds: float) -> bool:
        with contextlib.suppress(OSError):
            return seconds == 0 or path.stat().st_mtime + seconds <= self.clock()
        return False

    def _delete(self, path: Path) -> bool:
        with contextlib.suppress(OSError):  # in use on Windows: the next sweep takes it
            path.unlink()
            return True
        return False
