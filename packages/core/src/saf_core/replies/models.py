"""Records of the customer-reply flow (H-07)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum

from saf_adapter_sdk import ReplyContext

from .doubts import Finding


class ReplyState(StrEnum):
    PREPARED = "PREPARED"  # stored locally, nothing sent
    SENDING = "SENDING"  # the approval is used up; the outcome is not recorded yet
    SENT = "SENT"
    DELIVERY_FAILED = "DELIVERY_FAILED"  # stored in the helpdesk, which reports a failure
    UNKNOWN = "UNKNOWN"  # sent or not is unknown: only looked up, never sent again
    AMBIGUOUS = "AMBIGUOUS"  # not found in time: a person decides
    NOT_SENT = "NOT_SENT"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


#: A message may be on its way: no other reply for the ticket until this is settled.
UNSETTLED = (ReplyState.SENDING, ReplyState.UNKNOWN, ReplyState.AMBIGUOUS)


class ReplyRefused(Exception):  # noqa: N818 - an answer, not a defect
    """The reply may not be prepared, approved or sent. ``reasons`` are short labels."""

    code = "REPLY_REFUSED"

    def __init__(self, *reasons: str) -> None:
        super().__init__(", ".join(reasons))
        self.reasons = reasons


def exact_hash(text: str) -> str:
    """The approval is bound to this: every character counts."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Target:
    """The conversation state a reply answers."""

    thread_ref: str
    recipient_ref: str
    version_token: str
    context_token: str
    after_message_ref: str

    @classmethod
    def of(cls, context: ReplyContext, hashed: Callable[[str], str]) -> Target:
        """``hashed``: the recipient is stored as a keyed hash only."""
        return cls(
            context.thread_ref,
            hashed(context.recipient_ref),
            context.version_token,
            context.context_token,
            context.after_message_ref,
        )


@dataclass(frozen=True)
class Draft:
    reply_id: str
    tenant_id: str
    ticket_id: str
    #: Removed from the store once the reply is settled; the hashes stay.
    text: str | None = field(repr=False)
    text_hash: str
    match_hash: str
    target: Target
    channel: str
    kb_ids: tuple[str, ...]
    template_ids: tuple[str, ...]
    state: ReplyState
    created_at: datetime
    expires_at: datetime
    updated_at: datetime
    reason: str | None = None
    message_ref: str | None = None
    delivery: str | None = None
    #: Keyed hash of the customer's reference, for erasure requests.
    subject_hash: str | None = None
    #: Labels of the doubtful passages (issue #73). Their places are found again for each review.
    doubts: tuple[str, ...] = ()
    #: The approval that was used for the last attempt to send; empty before the first one.
    approval_id: str = ""


@dataclass(frozen=True)
class Approval:
    approval_id: str
    tenant_id: str
    ticket_id: str
    reply_id: str
    text_hash: str
    target: Target
    approver_id: str
    scripted: bool
    issued_at: datetime
    expires_at: datetime
    #: The doubtful passages the approver confirmed, and the version of the rules that found them.
    confirmed: tuple[Finding, ...]
    rules_version: str
    mac: str = ""
    used: bool = False

    @property
    def confirmed_by(self) -> str | None:
        """Who confirmed the doubtful passages. ``scripted`` is signed, and the signature is checked
        before sending. A display later reads the stored row and does not check it: the audit trail
        is the record."""
        if not self.confirmed:
            return None
        return "test_script" if self.scripted else "person"

    def signed_bytes(self) -> bytes:
        """Everything the approval is bound to, in a canonical form."""
        fields = asdict(self)
        for name in ("mac", "used"):
            del fields[name]
        for name in ("issued_at", "expires_at"):
            fields[name] = fields[name].isoformat()
        return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
