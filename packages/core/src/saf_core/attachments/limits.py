"""Limits for customer attachments (H-13). Every value is [proposed]."""

from __future__ import annotations

from dataclasses import dataclass

MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
MAX_TICKET_BYTES = 100 * 1024 * 1024  # all files of one ticket on this computer
DOWNLOAD_TIMEOUT_SEC = 60.0
MAX_MEMBERS = 200
MAX_CONTENTS_TABLE_BYTES = 512 * 1024
MAX_UNPACKED_BYTES = 50 * 1024 * 1024  # per call, over all members
MAX_LINE_CHARS = 20_000  # the rest of a longer line is not read
READ_TIMEOUT_SEC = 20.0


@dataclass(frozen=True)
class Limits:
    download_bytes: int = MAX_DOWNLOAD_BYTES
    ticket_bytes: int = MAX_TICKET_BYTES
    download_sec: float = DOWNLOAD_TIMEOUT_SEC
    members: int = MAX_MEMBERS
    contents_table_bytes: int = MAX_CONTENTS_TABLE_BYTES
    unpacked_bytes: int = MAX_UNPACKED_BYTES
    line_chars: int = MAX_LINE_CHARS
    read_sec: float = READ_TIMEOUT_SEC


DEFAULT_LIMITS = Limits()
