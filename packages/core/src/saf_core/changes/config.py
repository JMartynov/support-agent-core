"""The ``ticket_changes`` section of ``saf.yaml`` (issue #102). Without it changes are off."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, field_validator
from saf_adapter_sdk import AdapterConfigError

from ..config import SafConfig

ChangeField = Literal["status_ref", "priority_ref", "group_ref", "assigned_staff_ref"]

#: [proposed] No ticket changes in a real helpdesk, derived from issue #133: there the owner decided
#: about customer replies, not about ticket changes. It has its own constant, so that approving
#: replies does not also open changes. Change this only after a decision of the owner about ticket
#: changes, with a link to it, and a security review.
LIVE_CHANGES_APPROVED: Final[bool] = False
LIVE_REFUSED = (
    "ticket_changes.test_targets_only: false is refused, because the owner has not approved "
    "ticket changes in a real helpdesk. Set it to true or remove the line"
)


class ChangesConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: StrictBool = False
    #: What may be proposed for approval. The connector and the helpdesk have their own lists.
    fields: tuple[ChangeField, ...] = ()
    #: Only the emulator and proven test systems, for persons too. The connector checks it again.
    #: ``false`` is refused while ``LIVE_CHANGES_APPROVED`` is off.
    test_targets_only: StrictBool = True
    #: Proposals and approvals: ids only, no names and no text of the ticket.
    database: Path = Path("saf_changes.sqlite")
    #: The same file as for customer replies.
    approver_file: Path = Path("saf_approvers.json")
    #: From the passphrase to the change.
    approval_ttl_sec: int = Field(default=120, ge=30, le=900)
    #: From showing the change to the passphrase.
    review_ttl_sec: int = Field(default=900, ge=60, le=900)
    draft_ttl_sec: int = Field(default=4 * 3600, ge=300, le=86400)
    retention_days: int = Field(default=30, ge=1, le=365)

    @field_validator("test_targets_only")
    @classmethod
    def _no_live_changes(cls, value: bool) -> bool:
        if not value and not LIVE_CHANGES_APPROVED:
            raise ValueError(LIVE_REFUSED)
        return value

    @property
    def reaches_only_test_targets(self) -> bool:
        """What approving and changing go by, also for a configuration nobody has checked."""
        return self.test_targets_only or not LIVE_CHANGES_APPROVED


def load_changes_config(config: SafConfig) -> ChangesConfig:
    raw = (config.model_extra or {}).get("ticket_changes")
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise AdapterConfigError("ticket_changes must be a mapping")
    try:
        section = ChangesConfig.model_validate(dict(raw))
    except ValidationError as exc:
        if any(LIVE_REFUSED in e["msg"] for e in exc.errors()):
            raise AdapterConfigError(LIVE_REFUSED) from None
        names = sorted({".".join(map(str, e["loc"])) for e in exc.errors()})
        raise AdapterConfigError(f"invalid ticket_changes: {', '.join(names)}") from None
    base = config.base_dir  # an absolute path on the right of "/" wins
    paths = {"database": base / section.database, "approver_file": base / section.approver_file}
    return section.model_copy(update=paths)
