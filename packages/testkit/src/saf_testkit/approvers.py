"""Registered approvers for tests that call the sender, the applier or a desk directly.

These ask the approver file for the rights, so an approver built by hand has none. The entries here
come from a real registration. It is slow by design, so it is done once per process.
"""

from __future__ import annotations

from collections.abc import Collection
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

from saf_core.replies.approvers import ApproverFile, PersonApprover
from saf_core.replies.rights import ALL_RIGHTS, Rights

PASSPHRASE = "FAKE passphrase of a test approver"  # noqa: S105 - test value
_FIRST = "staff_first"


def made_up_approvers(
    path: Path, *names: str, may: Collection[str] = ALL_RIGHTS
) -> list[PersonApprover]:
    """Writes the approver file ``path`` with these approvers and returns them, unlocked. ``path``
    must be the ``approver_file`` of the configuration under test. Besides them the file holds
    ``staff_first`` with every right."""
    content, people = _registered(names, frozenset(may))
    path.write_bytes(content)
    return list(people)


@cache
def _registered(names: tuple[str, ...], may: Rights) -> tuple[bytes, tuple[PersonApprover, ...]]:
    with TemporaryDirectory() as folder:
        file = ApproverFile(Path(folder) / "approvers.json")
        file.register(_FIRST, PASSPHRASE)
        first = file.unlock(_FIRST, PASSPHRASE)
        for name in names:
            file.register(name, PASSPHRASE, first, may)
        people = tuple(file.unlock(name, PASSPHRASE) for name in names)
        return file.path.read_bytes(), people
