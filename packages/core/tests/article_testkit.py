"""A made-up approver of articles at a made-up terminal."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml
from saf_core.knowledge import review_queue_cli
from saf_core.knowledge.review_queue import Approval, KbCandidate, ReviewQueue
from saf_core.replies.approvers import ApproverFile
from saf_core.replies.cli import Console
from saf_testkit.approvers import made_up_approvers

PASSPHRASE = "FAKE correct horse battery"  # noqa: S105 - test value
APPROVER = "staff_alice"


class Person:
    """``typed``: the passphrases, one per question."""

    def __init__(self, *typed: str, interactive: bool = True, columns: int = 80) -> None:
        self.typed = list(typed or (PASSPHRASE,))
        self.lines: list[str] = []
        self.console = Console(
            interactive=lambda: interactive,
            passphrase=lambda _prompt: self.typed.pop(0),
            write=self.lines.append,
            ask=lambda _prompt: "",
            columns=lambda: columns,
        )

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def write_config(db: Path, tenant: str, **more: Any) -> Path:
    path = db.parent / "saf.yaml"
    config = {"mcp": {"tenant_id": tenant, "database": db.name}, **more}
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return path


def register(db: Path) -> None:
    file = ApproverFile(db.parent / "saf_approvers.json")
    if file.is_empty():
        file.register(APPROVER, PASSPHRASE)


def approve_directly(
    queue: ReviewQueue, tenant: str, chunk_id: str, approval: Approval
) -> KbCandidate:
    """Without the command, by a registered approver."""
    path = Path(queue._db.path).parent / "queue_approvers.json"
    [approver] = made_up_approvers(path, APPROVER)
    queue.approvers = ApproverFile(path)
    return queue.approve(tenant, chunk_id, approval, approver)


def approve_as_person(argv: Sequence[str]) -> int:
    """``saf-cli kb approve ... --tenant T --db F`` by a registered approver."""
    given = list(argv)
    db, tenant = Path(given[given.index("--db") + 1]), given[given.index("--tenant") + 1]
    register(db)
    who = ("--approver", APPROVER, "--config", str(write_config(db, tenant)))
    return review_queue_cli.main([*given, *who], Person().console)
