"""A correction from the chat as a draft article: found in the store, and approved by the person."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from saf_core.config import load_config
from saf_core.knowledge import review_queue_cli
from saf_core.knowledge.review_queue import ReviewQueue
from saf_core.replies.cli import identity
from saf_storage_sqlite import Database

from .desk import Desk
from .store import APPROVER, asked, registered


def _queue(state: Path) -> tuple[ReviewQueue, str] | None:
    auth, database = identity(load_config(state / "saf.yaml"))
    return (ReviewQueue(Database(database)), auth.tenant_id) if database.is_file() else None


def waiting(state: Path, holds: str) -> str | None:
    """The newest draft with this fact."""
    return _newest(state, holds, "draft")


def approved(state: Path, holds: str) -> bool:
    """The scene is played again: this fact is an article already."""
    return _newest(state, holds, "active") is not None


def _newest(state: Path, holds: str, status: Literal["draft", "active"]) -> str | None:
    found = _queue(state)
    if found is None:
        return None
    queue, tenant = found
    for draft in reversed(queue.list_items(tenant, status)):
        item = queue.show(tenant, draft.chunk_id)
        if re.search(holds, f"{item['title']}\n{item['body']}", re.IGNORECASE):
            return draft.chunk_id
    return None


def approve_as_person(desk: Desk, draft: str) -> str:
    """The core's own command: it shows the article and asks for the passphrase. Empty: active,
    otherwise why not. There is no way for a script."""
    if refused := registered(desk):
        return refused
    today = f"{datetime.now(UTC):%Y-%m-%d}T00:00:00Z"
    who = ["--approver", APPROVER, "--reviewer", "demo", "--effective-from", today]
    config = ["--config", str(desk.state / "saf.yaml")]
    refused = asked(["kb", "approve", "--id", draft, *who, *config], review_queue_cli.main)
    found = _queue(desk.state)
    active = found is not None and found[0].get(found[1], draft).status == "active"
    return "" if active else refused or "it is still a draft"
