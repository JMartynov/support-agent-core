"""The version of the small stores: replies, ticket changes, open cases, released pictures.

An older program must not work with a store whose new parts it does not know. The number is in a
table of its own, one row per store: several stores may share a file, also with the main database,
whose ``user_version`` counts its own migrations. A store without a number gets one when it opens.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from saf_adapter_sdk import AdapterConfigError

_TABLE = """CREATE TABLE IF NOT EXISTS saf_store_versions (
  store TEXT PRIMARY KEY, version INTEGER NOT NULL)"""


def check_file_version(conn: sqlite3.Connection, path: Path, store: str, known: int) -> None:
    """Inside the first transaction and before anything is written. ``known``: raise it with every
    change of the tables that an older program would not understand."""
    conn.execute(_TABLE)
    row = conn.execute(
        "SELECT version FROM saf_store_versions WHERE store = ?", (store,)
    ).fetchone()
    found = int(row[0]) if row else 0
    if found > known:
        raise AdapterConfigError(
            f"{path.name} was written by a newer program (file version {found}, this program "
            f"knows {known}). Nothing was changed. Use the newer program for it"
        )
    if found < known:
        conn.execute("INSERT OR REPLACE INTO saf_store_versions VALUES (?, ?)", (store, known))
