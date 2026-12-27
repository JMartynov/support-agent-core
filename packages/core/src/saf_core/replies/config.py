"""The ``customer_replies`` section of ``saf.yaml`` (H-07). Missing or ``enabled: false``: off."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    ValidationInfo,
    field_validator,
)
from saf_adapter_sdk import AdapterConfigError

from ..config import SafConfig
from .harmless_names import plain_name

#: Owner decision of 2026-12-26 (issue #133): no customer reply to a real recipient. Change this
#: only after a new decision of the owner, with a link to it, and a security review.
LIVE_CUSTOMERS_APPROVED: Final[bool] = False
LIVE_REFUSED = (
    "customer_replies.test_targets_only: false is refused, because the owner has not approved "
    "replies to real customers. Set it to true or remove the line"
)


class ScriptedApproverSection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    #: Owner decision of 2026-12-23, "simulator only": the script may also confirm doubtful wording,
    #: and only while the adapter's connection is proven to be its emulator on this machine.
    confirm_doubtful_on_emulator: StrictBool = False
    #: Owner decision of 2026-12-27, "test portal only": in an unattended test the script may also
    #: confirm that an import can skip the validation of documents, if a cited public article says
    #: so and the adapter names a reason why the system is a test account. That reason can be the
    #: owner's own configuration. While this is on, no person can approve.
    confirm_data_validation_on_test_account: StrictBool = False

    @field_validator("confirm_data_validation_on_test_account")
    @classmethod
    def _only_for_the_script(cls, value: bool, info: ValidationInfo) -> bool:
        if value and info.data.get("enabled") is not True:
            raise ValueError("needs scripted_approver.enabled")
        return value


class RepliesConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    #: Prepared texts and approvals; separate from the ledger and audit database.
    database: Path = Path("saf_replies.sqlite")
    #: Salted verifiers of the approvers' passphrases, written by ``saf-cli reply register``.
    approver_file: Path = Path("saf_approvers.json")
    #: Which conversations a reply may go to, for persons too: only test targets of the adapter.
    #: ``false`` is refused while ``LIVE_CUSTOMERS_APPROVED`` is off.
    test_targets_only: bool = True
    #: From the passphrase to the post.
    approval_ttl_sec: int = Field(default=120, ge=30, le=900)
    #: From showing the text to the passphrase.
    review_ttl_sec: int = Field(default=900, ge=60, le=900)
    #: After this no text is kept, whatever the state.
    draft_ttl_sec: int = Field(default=4 * 3600, ge=300, le=86400)
    #: Ids and hashes of finished replies, approvals and recorded notes.
    retention_days: int = Field(default=30, ge=1, le=365)
    #: Highest ticket risk (core policy) that may get a prepared reply.
    max_risk: Literal["LOW", "MEDIUM"] = "LOW"
    #: Languages the policy's topic keywords cover; other messages go to a person.
    #: The wording checks read English and German; a reply in another language is a question for the
    #: approving engineer (issue #199). The German rules are new: not for real customers until a
    #: German speaker has reviewed them.
    languages: tuple[Literal["en", "de", "fr", "es", "it", "pt", "nl", "pl"], ...] = ("en",)
    #: Domains and IP addresses a reply may name without a cited public article.
    allowed_domains: tuple[str, ...] = ()
    #: Product names that look like a password ("AcmeDB"). Near words about login data they are not
    #: taken for one. Exact names, no patterns; the person is still asked.
    harmless_names: tuple[Annotated[str, AfterValidator(plain_name)], ...] = Field(
        default=(), max_length=50
    )
    #: A longer conversation goes to a person instead of through the checks.
    max_checked_chars: int = Field(default=40_000, ge=1_000, le=200_000)
    #: Unattended test runs only; the adapter must also confirm a test system and recipient.
    scripted_approver: ScriptedApproverSection = Field(default_factory=ScriptedApproverSection)

    @field_validator("test_targets_only")
    @classmethod
    def _no_live_customers(cls, value: bool) -> bool:
        if not value and not LIVE_CUSTOMERS_APPROVED:
            raise ValueError(LIVE_REFUSED)
        return value

    @field_validator("scripted_approver")
    @classmethod
    def _confirms_for_test_targets_only(
        cls, value: ScriptedApproverSection, info: ValidationInfo
    ) -> ScriptedApproverSection:
        test_only = info.data.get("test_targets_only") is True
        if value.confirm_data_validation_on_test_account and not test_only:
            raise ValueError("confirm_data_validation_on_test_account needs test_targets_only")
        return value

    @property
    def reaches_only_test_targets(self) -> bool:
        """What the sender asks: also right for a section that went past the check above."""
        return self.test_targets_only or not LIVE_CUSTOMERS_APPROVED


def load_replies_config(config: SafConfig) -> RepliesConfig:
    raw = (config.model_extra or {}).get("customer_replies")
    if raw is None:
        return RepliesConfig()
    if not isinstance(raw, Mapping):
        raise AdapterConfigError("customer_replies must be a mapping")
    try:
        section = RepliesConfig.model_validate(dict(raw))
    except ValidationError as exc:
        if any(LIVE_REFUSED in e["msg"] for e in exc.errors()):
            raise AdapterConfigError(LIVE_REFUSED) from None
        raise AdapterConfigError(f"invalid customer_replies: {_field_names(exc)}") from None
    base = config.base_dir  # an absolute path on the right of "/" wins
    paths = {"database": base / section.database, "approver_file": base / section.approver_file}
    return section.model_copy(update=paths)


def _field_names(exc: ValidationError) -> str:
    return ", ".join(sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()}))
