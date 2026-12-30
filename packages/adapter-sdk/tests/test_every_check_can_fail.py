"""A check is worth something only if a wrong connector fails it: one or more for every check.

The right connector passes the same checks in ``test_sdk_contract.py`` and in the tests of each
API version. A skipped check does not count as failed here.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from saf_adapter_sdk import (
    SDK_API_MAJOR,
    AdapterCapabilities,
    CanonicalCustomerContext,
    CanonicalKnowledgeItem,
    CanonicalTicketBundle,
    CapabilityNotSupportedError,
    ChangeBatch,
    ChangedTicket,
    RateLimitError,
    TransientNetworkError,
    WriteNotSentError,
)
from saf_adapter_sdk.conformance import CHECK_IDS, ConformanceTarget, StoredNote, run_check
from saf_adapter_sdk.fake_adapter import FakeAdapter, sample_knowledge, sample_tickets
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from test_api_1_2 import (
    ChangesWithoutApproval,
    _GuessesNumber,
    _HidesReplacement,
    _IgnoresTeam,
    _LosesCursorWhenIdle,
)
from test_api_1_2 import _target as target_1_2
from test_api_1_3 import _ShowsHidden
from test_api_1_3 import _target as target_1_3
from test_api_1_4 import _RepliesWithoutNames
from test_api_2_2 import _with as with_changed_entries
from test_conformance_notes import _Helpdesk
from test_h07_reply_port import _Marker, _OtherNoteIds, _Retries
from test_h07_reply_port import _target as reply_target
from test_h13_conformance import CONTENT, Shortened
from test_sdk_contract import _BrokenAdapter, _ExtraBundle, _install_plugin, _LeakyAdapter, target

#: Checks that no connector can fail, each with the technical reason. None today.
CANNOT_FAIL: dict[str, str] = {}

FORBIDDEN = {"DEBUG_BLOB": "x"}


def _with_connector(adapter: type[FakeAdapter], **values: Any) -> ConformanceTarget:
    """The target of the right connector, with another connector behind it."""

    def factory(config: Mapping[str, Any]) -> FakeAdapter:
        return adapter(
            tickets=sample_tickets(),
            knowledge=sample_knowledge(),
            customer_context=config.get("customer_context", True),
            fault_injection=config.get("fault_injection", ()),
        )

    return replace(target(), factory=factory, **values)


def _broken(mode: str) -> ConformanceTarget:
    return replace(target(), factory=lambda _config: _BrokenAdapter(mode))


# ------------------------------------------------------------------ CONF-02 and CONF-03


class _CapabilitiesAsDict(FakeAdapter):
    async def get_capabilities(self) -> Any:
        return (await super().get_capabilities()).model_dump()


class _NoTimeToReconcile(FakeAdapter):
    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"reconcile_window_sec": 0})  # not validated again


class _PluginVersionIsAnAddress(FakeAdapter):
    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"helpdesk_plugin_version": "a@example.test"})


class _WithoutTemplates(FakeAdapter):
    list_templates = None  # type: ignore[assignment]


class _VersionNotAsync(FakeAdapter):
    def get_ticket_version(self, ticket_id: str) -> str:  # type: ignore[override]
        return "1"


class _Deletes(FakeAdapter):
    async def delete_ticket(self, ticket_id: str) -> None:
        return None


class _ChangesPermissions(FakeAdapter):
    async def update_permissions(self, ticket_id: str) -> None:
        return None


# ------------------------------------------------------------------ CONF-04


class _OtherOrderEachTime(FakeAdapter):
    calls = 0

    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        batch = await super().pull_changes(cursor)
        self.calls += 1
        items = batch.items if self.calls % 2 else batch.items[::-1]
        return batch.model_copy(update={"items": items, "has_more": False})


class _ReportsTwice(FakeAdapter):
    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        batch = await super().pull_changes(cursor)
        return batch.model_copy(update={"items": [*batch.items, *batch.items]})


class _LosesATicket(FakeAdapter):
    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        batch = await super().pull_changes(cursor)
        kept = [i for i in batch.items if i.ticket_id != "t1"]
        return batch.model_copy(update={"items": kept})


class _NeverEnds(FakeAdapter):
    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        return ChangeBatch(items=[], next_cursor="again", has_more=True)


# ------------------------------------------------------------------ CONF-06


class _ExtraItem(CanonicalKnowledgeItem):
    model_config = {"extra": "allow", "frozen": True}


class _LeaksInTicket(FakeAdapter):
    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        bundle = await super().get_ticket_bundle(ticket_id)
        return _ExtraBundle.model_validate({**bundle.model_dump(), **FORBIDDEN})


class _LeaksInKnowledge(FakeAdapter):
    async def list_knowledge(self, since: Any = None) -> list[CanonicalKnowledgeItem]:
        items = await super().list_knowledge(since)
        return [_ExtraItem.model_validate({**i.model_dump(), **FORBIDDEN}) for i in items]


# ------------------------------------------------------------------ CONF-11


class _HidesTheLimit(FakeAdapter):
    """Waits and asks again by itself: the core never learns about the limit."""

    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        try:
            return await super().get_ticket_bundle(ticket_id)
        except RateLimitError:
            return await super().get_ticket_bundle(ticket_id)


class _NoWaitingTime(FakeAdapter):
    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        try:
            return await super().get_ticket_bundle(ticket_id)
        except RateLimitError:
            raise RateLimitError(retry_after_sec=0) from None


class _LimitWithoutType(FakeAdapter):
    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        try:
            return await super().get_ticket_bundle(ticket_id)
        except RateLimitError:
            raise RuntimeError("429") from None


# ------------------------------------------------------------------ CONF-13


class _ContextNotAnnounced(FakeAdapter):
    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"supports_customer_context": False})


class _ContextOnlyClaimed(FakeAdapter):
    async def get_customer_context(self, ticket: Any) -> CanonicalCustomerContext | None:
        raise CapabilityNotSupportedError("no customer context")


class _ContextNotWritten(FakeAdapter):
    async def get_customer_context(self, ticket: Any) -> CanonicalCustomerContext | None:
        raise AttributeError("customers")


class _DownloadNotWritten(FakeAdapter):
    async def download_attachment_stream(self, attachment_id: str) -> AsyncIterator[bytes] | None:
        raise AttributeError("files")


# ------------------------------------------------------------------ CONF-29


class _ChangesAndRefuses(ChangesWithoutApproval):
    async def update_metadata(self, *args: Any, **kwargs: Any) -> Any:
        await super().update_metadata(*args, **kwargs)
        raise CapabilityNotSupportedError("too late")


class _DryRunWrites(FakeAdapter):
    async def update_metadata(self, ticket_id: str, *args: Any, **kwargs: Any) -> Any:
        result = await super().update_metadata(ticket_id, *args, **kwargs)
        self._bump(self._ticket(ticket_id))
        return result


# ------------------------------------------------------------------ CONF-30

NOT_SENT = {"fault_injection": ["write_not_sent"]}


class _SendsAgain(FakeAdapter):
    async def add_internal_note(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return await super().add_internal_note(*args, **kwargs)
        except WriteNotSentError:
            return await super().add_internal_note(*args, **kwargs)


class _KnowsNoDifference(FakeAdapter):
    async def add_internal_note(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return await super().add_internal_note(*args, **kwargs)
        except WriteNotSentError:
            raise TransientNetworkError("no connection") from None


class _NotSentButStored(_SendsAgain):
    async def add_internal_note(self, *args: Any, **kwargs: Any) -> Any:
        await super().add_internal_note(*args, **kwargs)
        raise WriteNotSentError("wrong")


class _ReplyNotSentButStored(FakeReplyAdapter):
    async def send_customer_reply(self, *args: Any, **kwargs: Any) -> Any:
        try:
            await super().send_customer_reply(*args, **kwargs)
        except WriteNotSentError:
            await super().send_customer_reply(*args, **kwargs)
        raise WriteNotSentError("wrong")


# ------------------------------------------------------------------ CONF-31


class _CountsPositions(FakeAdapter):
    """The next page starts at a position, so a ticket that moves to the end hides another one."""

    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        start = int(cursor or 0)
        order = sorted(self._tickets.items(), key=lambda kv: (kv[1].updated_at, kv[0]))
        items = [
            ChangedTicket(ticket_id=k, updated_at=t.updated_at, version_token=str(t.version))
            for k, t in order[start : start + 1]
        ]
        more = start + 1 < len(order)
        return ChangeBatch(items=items, has_more=more, next_cursor=str(start + 1) if more else "0")


class _StopsAtTheStart(FakeAdapter):
    """Lists what it knew at the first page, and never the change."""

    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        batch = await super().pull_changes(cursor)
        old = [item.model_copy(update={"version_token": "1"}) for item in batch.items]
        return batch.model_copy(update={"items": old})


class _OnePage(FakeAdapter):
    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        return (await super().pull_changes(cursor)).model_copy(update={"has_more": False})


# ------------------------------------------------------------------ all checks


async def _shown_as_html(adapter: Any, ticket_id: str, note_id: str) -> StoredNote:
    notes = {e["entry_id"]: e.get("stored", "") for e in adapter._tickets[ticket_id].entries}
    return StoredNote(notes[note_id], "html")


def _cut_file(_config: Mapping[str, Any]) -> FakeAdapter:
    adapter = Shortened(tickets=sample_tickets())
    adapter.attachment_files = {"7": CONTENT}
    return adapter


class _QuotedMarkWins(_Helpdesk):
    anchor = "first"


WRONG: list[tuple[str, ConformanceTarget, str]] = [
    ("CONF-01", target(plugin_name="not_installed"), "not found in saf.adapters"),
    ("CONF-02", _with_connector(_CapabilitiesAsDict), "get_capabilities type"),
    ("CONF-02", _with_connector(_NoTimeToReconcile), "reconcile_window_sec"),
    ("CONF-02", _with_connector(_PluginVersionIsAnAddress), "helpdesk_plugin_version"),
    ("CONF-03", _with_connector(_WithoutTemplates), "method list_templates missing"),
    ("CONF-03", _with_connector(_VersionNotAsync), "method get_ticket_version is not async"),
    ("CONF-03", _with_connector(_Deletes), "delete_ticket"),
    ("CONF-03", _with_connector(_ChangesPermissions), "update_permissions"),
    ("CONF-04", _with_connector(_OtherOrderEachTime), "not deterministic"),
    ("CONF-04", _with_connector(_ReportsTwice), "a ticket twice"),
    ("CONF-04", _with_connector(_LosesATicket), "seeded ticket missing"),
    ("CONF-04", _with_connector(_NeverEnds), "did not terminate"),
    ("CONF-05", _broken("extra"), "is not exactly"),
    ("CONF-06", _with_connector(_LeaksInTicket), "leaked: ['DEBUG_BLOB']"),
    ("CONF-06", _with_connector(_LeaksInKnowledge), "leaked: ['DEBUG_BLOB']"),
    ("CONF-07", _with_connector(_LeakyAdapter), "stale expected_version was accepted"),
    ("CONF-08", _broken("no_dedupe"), "already_existed"),
    ("CONF-09", _broken("echo"), "is_agent_action"),
    ("CONF-10", _with_connector(_LeakyAdapter), "retried the write"),
    ("CONF-11", _with_connector(_HidesTheLimit), "did not raise RateLimitError"),
    ("CONF-11", _with_connector(_NoWaitingTime), "retry_after_sec must be > 0"),
    ("CONF-11", _with_connector(_LimitWithoutType), "untyped error RuntimeError"),
    ("CONF-12", _broken("closed_ticket"), "ValidationError"),
    ("CONF-13", _with_connector(_ContextNotAnnounced), "without the capability"),
    ("CONF-13", _with_connector(_ContextOnlyClaimed), "claimed but not supported"),
    ("CONF-13", _with_connector(_ContextNotWritten), "raised AttributeError: customers"),
    ("CONF-13", _with_connector(_DownloadNotWritten), "raised AttributeError: files"),
    ("CONF-14", _broken("untyped"), "untyped error"),
    ("CONF-15", _with_connector(_LeakyAdapter), "written to logs"),
    ("CONF-16", _with_connector(_OtherNoteIds, reply_ticket_id="t1"), "another entry_id"),
    ("CONF-17", _with_connector(_Marker, reply_ticket_id="t1"), "reply not found"),
    ("CONF-18", _with_connector(_Retries, reply_ticket_id="t1"), "retried the reply"),
    ("CONF-19", _with_connector(_QuotedMarkWins), "hid the note's own marker"),
    ("CONF-20", _with_connector(_Helpdesk, stored_note=_shown_as_html), "became markup"),
    (
        "CONF-21",
        replace(target(), factory=_cut_file, attachment=("7", CONTENT)),
        "changed or incomplete",
    ),
    ("CONF-22", target_1_2(_LosesCursorWhenIdle), "no cursor"),
    ("CONF-23", target_1_2(_HidesReplacement), "not reported"),
    ("CONF-24", target_1_2(_IgnoresTeam), "ignored"),
    ("CONF-25", target_1_2(_GuessesNumber), "unknown number"),
    ("CONF-26", target_1_3(_ShowsHidden), "outside the scopes"),
    ("CONF-27", _with_connector(_RepliesWithoutNames), "names no key variable"),
    (
        "CONF-28",
        reply_target(with_changed_entries(lambda e: {"message_ref": f"other-{e.entry_id}"})),
        "message_ref",
    ),
    ("CONF-29", _with_connector(ChangesWithoutApproval), "without an approval"),
    ("CONF-29", _with_connector(_ChangesAndRefuses), "refused status_ref and changed"),
    ("CONF-29", _with_connector(_DryRunWrites), "a dry run of update_metadata changed"),
    ("CONF-30", _with_connector(_SendsAgain, not_sent_config=NOT_SENT), "by a second attempt"),
    (
        "CONF-30",
        _with_connector(_KnowsNoDifference, not_sent_config=NOT_SENT),
        "a note without a connection raised TransientNetworkError",
    ),
    ("CONF-30", _with_connector(_NotSentButStored, not_sent_config=NOT_SENT), "and is stored"),
    (
        "CONF-30",
        _with_connector(_ReplyNotSentButStored, not_sent_config=NOT_SENT, reply_ticket_id="t1"),
        "a reply was reported as not sent and is stored",
    ),
    ("CONF-31", _with_connector(_CountsPositions, changes_config={}), "hid the tickets"),
    ("CONF-31", _with_connector(_StopsAtTheStart, changes_config={}), "pages is missing"),
    ("CONF-31", _with_connector(_OnePage, changes_config={}), "gives no page after"),
]


@pytest.mark.parametrize(("check_id", "wrong", "message"), WRONG)
def test_a_wrong_connector_fails(check_id: str, wrong: ConformanceTarget, message: str) -> None:
    result = asyncio.run(run_check(check_id, wrong, strict=False))
    assert result.status == "failed" and message in result.detail, result


@pytest.mark.parametrize("check_id", [c for c in CHECK_IDS if c != "CONF-01"])
def test_the_right_connector_passes_with_the_same_target(check_id: str) -> None:
    result = asyncio.run(run_check(check_id, _with_connector(FakeAdapter), strict=False))
    assert result.status == "passed", result


def test_a_connector_for_another_interface_version_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_plugin(tmp_path, "older", "saf_test_plugin_older", SDK_API_MAJOR - 1)
    monkeypatch.syspath_prepend(str(tmp_path))
    result = asyncio.run(run_check("CONF-01", target(plugin_name="older"), strict=False))
    assert result.status == "failed" and "plugin declares SDK major" in result.detail, result


def test_every_check_has_a_wrong_connector_or_a_reason() -> None:
    proven = {check_id for check_id, _target, _message in WRONG}
    assert all(reason.strip() for reason in CANNOT_FAIL.values())
    assert not proven & set(CANNOT_FAIL), "a check that fails needs no reason"
    assert proven | set(CANNOT_FAIL) == set(CHECK_IDS)
