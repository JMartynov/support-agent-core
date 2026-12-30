"""The ``picture_release`` section of ``saf.yaml``. Without it no picture is shown."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    field_validator,
    model_validator,
)
from saf_adapter_sdk import AdapterConfigError

from ..config import SafConfig

#: Owner decision of 2026-12-27: nobody has signed the privacy check, so no
#: picture of a real customer goes to Claude. It has its own constant: approving replies or ticket
#: changes does not open this. Change it only after a decision of the owner about customers'
#: pictures, with a link to it, and a security review.
LIVE_PICTURES_APPROVED: Final[bool] = False
LIVE_REFUSED = (
    "picture_release.test_targets_only: false is refused, because the privacy check for pictures "
    "of real customers is not signed. Set it to true or remove the line"
)

#: The file for released pictures, next to the main database.
PICTURES = Path("saf_pictures.sqlite")


class PictureReleaseConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: StrictBool = False
    #: Only tickets that the connector proves to be test targets, for persons too. ``false`` is
    #: refused while ``LIVE_PICTURES_APPROVED`` is off.
    test_targets_only: StrictBool = True
    #: Releases: ids (also of the person who released), hashes and times; no name of a customer or
    #: file, and no content.
    database: Path = PICTURES
    #: The same file as for customer replies.
    approver_file: Path = Path("saf_approvers.json")
    #: How long Claude can open a released picture.
    release_ttl_sec: int = Field(default=900, ge=60, le=3600)
    #: From showing the picture to the passphrase.
    review_ttl_sec: int = Field(default=900, ge=60, le=900)
    retention_days: int = Field(default=30, ge=1, le=365)
    #: Unattended test runs only: ``saf-cli picture test-release`` stands in for the person, and
    #: only for a proven test target.
    scripted_release: StrictBool = False

    @field_validator("test_targets_only")
    @classmethod
    def _no_live_customers(cls, value: bool) -> bool:
        if not value and not LIVE_PICTURES_APPROVED:
            raise ValueError(LIVE_REFUSED)
        return value

    @model_validator(mode="after")
    def _script_for_test_targets_only(self) -> PictureReleaseConfig:
        if self.scripted_release and not self.test_targets_only:
            raise ValueError("scripted_release needs test_targets_only")
        return self

    @property
    def reaches_only_test_targets(self) -> bool:
        """What releasing and showing go by, also for a configuration nobody has checked."""
        return self.test_targets_only or not LIVE_PICTURES_APPROVED


def _problem(exc: ValidationError) -> str:
    """Names of settings only."""
    errors = exc.errors()
    if any(LIVE_REFUSED in e["msg"] for e in errors):
        return LIVE_REFUSED
    names = sorted({".".join(map(str, e["loc"])) or "scripted_release" for e in errors})
    return f"invalid picture_release: {', '.join(names)}"


def load_picture_release_config(config: SafConfig) -> PictureReleaseConfig:
    raw = (config.model_extra or {}).get("picture_release")
    raw = {} if raw is None else raw
    if not isinstance(raw, Mapping):
        raise AdapterConfigError("picture_release must be a mapping")
    try:
        section = PictureReleaseConfig.model_validate(dict(raw))
    except ValidationError as exc:
        raise AdapterConfigError(_problem(exc)) from None
    base = config.base_dir  # an absolute path on the right of "/" wins
    paths = {"database": base / section.database, "approver_file": base / section.approver_file}
    return section.model_copy(update=paths)
