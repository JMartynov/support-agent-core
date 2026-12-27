"""Records of a ticket change that waits for a person (issue #102)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import StrEnum

from saf_adapter_sdk import FieldChange, MetadataPatch


class ChangeState(StrEnum):
    PREPARED = "PREPARED"  # stored here, nothing changed
    APPLYING = "APPLYING"  # the approval is used up; the outcome is not recorded yet
    APPLIED = "APPLIED"
    UNKNOWN = "UNKNOWN"  # only looked up, never repeated
    AMBIGUOUS = "AMBIGUOUS"  # not seen in time: a person decides
    NOT_APPLIED = "NOT_APPLIED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


#: A change may be on its way: no other one for the ticket until this is settled.
UNSETTLED = (ChangeState.APPLYING, ChangeState.UNKNOWN, ChangeState.AMBIGUOUS)

Changes = tuple[FieldChange, ...]


def as_json(changes: Changes) -> str:
    """In a canonical form: sorted by field."""
    rows = sorted([c.field, c.old_value, c.new_value] for c in changes)
    return json.dumps(rows, separators=(",", ":"))


def from_json(raw: str) -> Changes:
    return tuple(
        FieldChange(field=field, old_value=old, new_value=new)
        for field, old, new in json.loads(raw)
    )


def patch_of(changes: Changes) -> MetadataPatch:
    return MetadataPatch.model_validate({c.field: c.new_value for c in changes})


@dataclass(frozen=True)
class ChangeDraft:
    change_id: str
    tenant_id: str
    ticket_id: str
    #: ``as_json``: field, old and new id. Never a name.
    changes: str
    version_token: str
    #: Why a person should look twice (``stop_topic:...``), found when it was proposed.
    warnings: str
    state: ChangeState
    created_at: datetime
    expires_at: datetime
    updated_at: datetime
    reason: str | None = None

    @property
    def fields(self) -> list[str]:
        return [c.field for c in from_json(self.changes)]

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.changes.encode()).hexdigest()


@dataclass(frozen=True)
class ChangeApproval:
    approval_id: str
    change_id: str
    tenant_id: str
    ticket_id: str
    changes: str
    version_token: str
    approver_id: str
    test_target: bool
    #: ``ChangeDisplay.system_id``: which installation or portal.
    system_id: str
    issued_at: datetime
    expires_at: datetime
    mac: str = ""
    used: bool = False

    def signed_bytes(self) -> bytes:
        """Everything the approval is bound to. ``kind`` keeps it apart from other signatures of
        the same person, for example under a customer reply."""
        fields = asdict(self)
        for name in ("mac", "used"):
            del fields[name]
        for name in ("issued_at", "expires_at"):
            fields[name] = fields[name].isoformat()
        text = json.dumps(
            {"kind": "ticket_change", **fields}, sort_keys=True, separators=(",", ":")
        )
        return text.encode()
