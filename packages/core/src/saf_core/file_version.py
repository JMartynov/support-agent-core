"""The version of the small database files: replies, ticket changes, open cases, released pictures.

An older program must not work with a file whose new parts it does not know. The number is SQLite's
``user_version``. A file from before the numbers has 0 and gets one at the next start.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from saf_adapter_sdk import AdapterConfigError


def check_file_version(conn: sqlite3.Connection, path: Path, known: int) -> None:
    """Inside the first transaction and before anything is written. ``known``: raise it with every
    change of the tables that an older program would not understand."""
    found = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if found > known:
        raise AdapterConfigError(
            f"{path.name} was written by a newer program (file version {found}, this program "
            f"knows {known}). Nothing was changed. Use the newer program for it"
        )
    if found < known:
        conn.execute(f"PRAGMA user_version = {int(known)}")
