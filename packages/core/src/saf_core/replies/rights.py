"""What one approver may do (ADR-013, section 10). A right is a short name:

- ``approve_replies``, ``release_pictures``, ``register_others``
- ``confirm:<label>``: confirm this kind of doubtful wording (``doubts.DOUBTFUL``)
- ``change:<field>``: approve a change of this field of a ticket

``confirm:every`` and ``change:every`` also cover what a later version adds. A name that is not
known here gives nothing.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from typing import Protocol

from .doubts import DOUBTFUL
from .models import ReplyRefused

APPROVE_REPLIES = "approve_replies"
RELEASE_PICTURES = "release_pictures"
REGISTER_OTHERS = "register_others"
_CONFIRM, _CHANGE, _EVERY = "confirm", "change", "every"
#: ``changes.config.ChangeField``; a test compares them.
CHANGE_FIELDS = ("status_ref", "priority_ref", "group_ref", "assigned_staff_ref")

Rights = frozenset[str]
NO_RIGHTS: Rights = frozenset()


def to_confirm(labels: Iterable[str]) -> Rights:
    return frozenset(f"{_CONFIRM}:{label}" for label in labels)


def to_change(fields: Iterable[str]) -> Rights:
    return frozenset(f"{_CHANGE}:{field}" for field in fields)


def to_send(labels: Iterable[str]) -> Rights:
    """A reply with doubtful wording of these kinds."""
    return to_confirm(labels) | {APPROVE_REPLIES}


ALL_RIGHTS: Rights = to_send([_EVERY]) | to_change([_EVERY]) | {RELEASE_PICTURES, REGISTER_OTHERS}
KNOWN_RIGHTS: Rights = ALL_RIGHTS | to_confirm(DOUBTFUL) | to_change(CHANGE_FIELDS)


def missing(have: Collection[str], needed: Iterable[str]) -> tuple[str, ...]:
    """What of ``needed`` is not in ``have``, sorted."""

    def covered(right: str) -> bool:
        kind, _, _ = right.partition(":")
        return right in have or f"{kind}:{_EVERY}" in have

    return tuple(sorted(right for right in set(needed) if not covered(right)))


class HasRights(Protocol):
    def missing(self, needed: Iterable[str]) -> tuple[str, ...]: ...


def refusal(lacking: Iterable[str]) -> ReplyRefused:
    return ReplyRefused(*(f"approver_may_not:{right}" for right in lacking))


def require(approver: HasRights, needed: Iterable[str]) -> None:
    if lacking := approver.missing(needed):
        raise refusal(lacking)
