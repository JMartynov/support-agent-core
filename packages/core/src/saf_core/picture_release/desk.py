"""The releasing side: looks at one picture for the person, and records the release.

Used by ``saf-cli picture`` only. Nothing here can be reached through the MCP server.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

from saf_adapter_sdk import CanonicalTicketBundle, TicketSystemAdapter

from ..attachments.kinds import AttachmentRefused
from ..attachments.picture_file import Fetched, fetch
from ..models import AuthContext
from ..reliability.audit_trail import AuditTrailWriter
from ..replies.approvers import SCRIPTED_ID, ApproverFile
from ..replies.models import ReplyRefused
from ..replies.rights import RELEASE_PICTURES
from .config import PictureReleaseConfig
from .store import Release, ReleaseStore, new_release
from .target import target_basis

DECISION_TYPE = "picture_release"


class Releaser(Protocol):
    """``PersonApprover``, or the script of a test run."""

    @property
    def approver_id(self) -> str: ...

    @property
    def scripted(self) -> bool: ...

    def sign(self, data: bytes) -> str: ...


class ScriptedReleaser:
    """Unattended test runs only: needs ``scripted_release`` and a test target, both checked in
    ``release``. It has no key and no entry in the file of approvers."""

    approver_id = SCRIPTED_ID
    scripted = True

    def sign(self, data: bytes) -> str:
        return ""


@dataclass(frozen=True)
class Look:
    """What the person is shown; a release is bound to exactly this file."""

    ticket_id: str
    number: str
    file_id: str
    filename: str = field(repr=False)
    fetched: Fetched
    #: Why the ticket is a test target. ``None``: it is not one.
    basis: str | None
    shown_at: datetime


@dataclass(frozen=True)
class ReleaseDesk:
    adapter: TicketSystemAdapter
    auth: AuthContext
    config: PictureReleaseConfig
    store: ReleaseStore
    audit: AuditTrailWriter
    now: Callable[[], datetime]

    async def look(self, ticket_id: str, file_id: str) -> Look:
        """Loads the picture into memory; refused before that if it could not be released."""
        bundle = await self.adapter.get_ticket_bundle(ticket_id)
        if bundle.acl_scope is not None and bundle.acl_scope not in self.auth.acl_scopes:
            raise ReplyRefused("acl_scope_denied")
        filename = _name_of(bundle, file_id)
        basis = await self._basis(bundle.ticket_id)
        fetched = await _load(self.adapter, file_id)
        number = (bundle.number or "").strip() or bundle.ticket_id
        return Look(bundle.ticket_id, number, file_id, filename, fetched, basis, self.now())

    async def _basis(self, ticket_id: str) -> str | None:
        if not self.config.reaches_only_test_targets:
            return None
        return await target_basis(self.adapter, ticket_id)

    def release(self, look: Look, approver: Releaser) -> Release:
        """The approval and the action in one step, so the right is checked once, right here."""
        now = self.now()
        self._require_recent(look, now)
        if look.basis is None and self.config.reaches_only_test_targets:
            raise ReplyRefused("not_a_test_target")
        self._require_may_release(look, approver)
        approver_id = approver.approver_id
        until = now + timedelta(seconds=self.config.release_ttl_sec)
        who = (self.auth.tenant_id, approver_id)
        where = (look.ticket_id, look.file_id)
        release = new_release(who, where, look.fetched.sha256, (now, until))
        # Before the row: no release that nobody can trace.
        why = [look.basis or "live_ticket"]
        about: dict[str, Any] = {"approved_by": approver_id, "reasons": why}
        if approver.scripted:
            about["mode"] = "scripted_test"
        else:
            seconds = math.ceil((now - look.shown_at).total_seconds())
            about |= {"mode": "person", "decision_seconds": seconds}
        self._record(release, "released", about)
        self.store.add(release)
        return release

    def _require_may_release(self, look: Look, approver: Releaser) -> None:
        if approver.scripted and not self.config.scripted_release:
            raise ReplyRefused("scripted_release_off")
        if approver.scripted and look.basis is None:
            raise ReplyRefused("not_a_test_target")
        if not isinstance(approver, ScriptedReleaser):  # a person: whatever the object says
            ApproverFile(self.config.approver_file).require(approver, [RELEASE_PICTURES])

    def _require_recent(self, look: Look, now: datetime) -> None:
        if not 0 <= (now - look.shown_at).total_seconds() <= self.config.review_ttl_sec:
            raise ReplyRefused("review_expired")

    def withdraw(self, release_id: str) -> Release:
        """Needs no passphrase: it only takes away."""
        found = next((r for r in self.releases() if r.release_id == release_id), None)
        if found is None:
            raise ReplyRefused("release_not_found")
        if found.is_live(self.now()):
            self.store.withdraw(release_id, self.now())
            self._record(found, "withdrawn", {})
        return next(r for r in self.releases() if r.release_id == release_id)

    def releases(self, ticket_id: str | None = None) -> list[Release]:
        return self.store.of_tenant(self.auth.tenant_id, ticket_id)

    def _record(self, release: Release, action: str, more: dict[str, Any]) -> None:
        """Ids and hashes, never the name of the file or anything of the picture."""
        record = {
            "action": action,
            "ticket_id": release.ticket_id,
            "attachment_id": release.file_id,
            "content_hash": release.sha256,
            "correlation_id": release.release_id,
            **more,
        }
        self.audit.append(self.auth.tenant_id, DECISION_TYPE, record)


async def _load(adapter: TicketSystemAdapter, file_id: str) -> Fetched:
    stream = await adapter.download_attachment_stream(file_id)
    if stream is None:
        raise ReplyRefused("adapter_downloads_no_files")
    try:
        return await fetch(stream)
    except AttachmentRefused as exc:
        raise ReplyRefused(exc.reason) from None


def _name_of(bundle: CanonicalTicketBundle, file_id: str) -> str:
    """Only a file of this ticket."""
    files = (bundle.untrimmed or bundle).attachments
    found = next((a.filename for a in files if a.attachment_id == file_id), None)
    if found is None:
        raise ReplyRefused("file_not_in_this_ticket")
    return found
