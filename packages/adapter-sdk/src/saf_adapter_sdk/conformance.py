"""Conformance Suite v1 (ADR-012 CONF-01 ... CONF-15; customer replies CONF-16 ... CONF-18;
note text CONF-19 and CONF-20; attachments CONF-21; API 1.2 CONF-22 ... CONF-25;
ticket search CONF-26; sending keys CONF-27; sent replies CONF-28; API 2.5 CONF-29 to CONF-31).

Plugins run it against their emulator. It needs no pytest; a plugin test is typically::

    TARGET = ConformanceTarget(factory=create_adapter, config={...}, ticket_id="t1",
                               plugin_name="myhelpdesk",
                               fault_config=lambda f: {..., "fault_injection": [f]})

    @pytest.mark.parametrize("check_id", CHECK_IDS)
    def test_conformance(check_id):
        result = asyncio.run(run_check(check_id, TARGET))
        assert result.status != "failed", result.detail

``run_conformance`` runs everything and writes ``saf-conformance-report.json``.
Every check builds a fresh adapter from ``factory(config)``.

Strict mode (the default) counts a skipped check as failed: a plugin's emulator must name its
entry point (CONF-01), inject ``write_timeout_after_commit`` (CONF-10) and ``rate_limit``
(CONF-11), and show a note as it is stored (CONF-20). ``strict=False`` exists for
unit tests of the suite itself.
"""

from __future__ import annotations

import contextlib
import inspect
import io
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .capabilities import AdapterCapabilities
from .conformance_api12 import conf_22, conf_23, conf_24, conf_25
from .conformance_api13 import SearchExample, conf_26
from .conformance_api14 import conf_27
from .conformance_api22 import conf_28
from .conformance_api25 import conf_29, conf_30, conf_31
from .conformance_attachments import conf_21
from .conformance_base import EMAIL_RE, Status
from .conformance_base import CheckFailed as _CheckFailed
from .conformance_base import require as _require
from .conformance_base import with_adapter as _with_adapter
from .conformance_notes import StoredNote, conf_19, conf_20
from .conformance_replies import conf_16, conf_17, conf_18
from .errors import (
    AdapterError,
    CapabilityNotSupportedError,
    NotFoundError,
    RateLimitError,
    StaleContextError,
    WriteTimeoutUnknownOutcome,
)
from .models import (
    Canonical,
    CanonicalKnowledgeItem,
    CanonicalTicketBundle,
    CanonicalTimelineEntry,
    MetadataPatch,
)
from .protocol import PROTOCOL_METHODS, TicketSystemAdapter
from .registry import list_adapters
from .trimming import MAX_OUTPUT_TOKENS, bundle_tokens
from .version import SDK_API_MAJOR

FORBIDDEN_FIELDS = ("DEBUG_BLOB", "CUST_IBAN", "RAW_TOKEN")
MAX_PAGES = 10_000


@dataclass(frozen=True)
class ConformanceTarget:
    """What the suite needs from a plugin."""

    factory: Callable[[Mapping[str, Any]], TicketSystemAdapter]
    config: Mapping[str, Any]
    #: An existing ticket the suite may write internal notes to (emulator data only).
    ticket_id: str
    #: Entry-point name in ``saf.adapters``; CONF-01 is skipped when ``None``.
    plugin_name: str | None = None
    #: Returns a config that injects one fault (``write_timeout_after_commit``,
    #: ``rate_limit``) or ``None`` when the plugin cannot inject it (check is skipped).
    fault_config: Callable[[str], Mapping[str, Any] | None] = lambda _fault: None
    #: Strings that must never appear in logs (tokens from the config, ...).
    secrets: Sequence[str] = ()
    #: Optional ticket whose timeline exceeds the token cap, so CONF-05 exercises trimming.
    large_ticket_id: str | None = None
    #: API 1.5: a ticket that the adapter cannot read completely, if it can have one (CONF-05).
    incomplete_ticket_id: str | None = None
    #: A ticket with a customer thread; required when the adapter supports replies.
    reply_ticket_id: str | None = None
    #: Reads a note as the helpdesk keeps it, by adapter, ticket id and note id (CONF-20).
    stored_note: Callable[[TicketSystemAdapter, str, str], Awaitable[StoredNote]] | None = None
    #: Id and content of an attachment; required when the adapter downloads attachments.
    attachment: tuple[str, bytes] | None = None
    #: API 1.2: a change that is possible on ``ticket_id`` and new to it (no tags); required
    #: when the adapter names ``metadata_apply_fields``.
    metadata_change: MetadataPatch | None = None
    #: API 1.2: another ticket of the customer of ``ticket_id``; required with
    #: ``supports_ticket_finder``.
    same_customer_ticket_id: str | None = None
    #: API 1.3: required with ``supports_ticket_search``.
    search: SearchExample | None = None
    #: API 2.5: a config with which the first write gets no connection, while every read works
    #: (CONF-30). Without it the passed check says that this was not checked.
    not_sent_config: Mapping[str, Any] | None = None
    #: API 2.5: a config with which ``pull_changes`` needs at least two pages and ``ticket_id`` is
    #: not on the last one (CONF-31). Without it the passed check says that this was not checked.
    changes_config: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class CheckResult:
    check_id: str
    status: Status
    detail: str = ""


@dataclass
class ConformanceReport:
    sdk_api_major: int = SDK_API_MAJOR
    plugin_name: str | None = None
    strict: bool = True
    results: list[CheckResult] = field(default_factory=list)

    @property
    def skipped(self) -> list[str]:
        return [r.check_id for r in self.results if r.status == "skipped"]

    @property
    def compliant(self) -> bool:
        failed = any(r.status == "failed" for r in self.results)
        return not failed and not (self.strict and self.skipped)

    def to_json(self) -> str:
        return json.dumps(
            {
                "sdk_api_major": self.sdk_api_major,
                "plugin_name": self.plugin_name,
                "strict": self.strict,
                "compliant": self.compliant,
                "skipped": self.skipped,
                "results": [r.__dict__ for r in self.results],
            },
            indent=2,
        )


def _cid() -> str:
    return f"conf-{uuid.uuid4().hex[:12]}"


# ------------------------------------------------------------------------------- checks


async def conf_01(target: ConformanceTarget) -> Status:
    if target.plugin_name is None:
        return "skipped"
    infos = {i.name: i for i in list_adapters()}
    _require(target.plugin_name in infos, f"{target.plugin_name!r} not found in saf.adapters")
    major = infos[target.plugin_name].sdk_api_major
    _require(major == SDK_API_MAJOR, f"plugin declares SDK major {major}, SDK is {SDK_API_MAJOR}")
    return "passed"


#: It is recorded with each answer: anything longer is cut there, an address or a key removed.
_PLUGIN_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .+_()-]{0,39}")


async def conf_02(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        caps = await a.get_capabilities()
        _require(isinstance(caps, AdapterCapabilities), "get_capabilities type")
        plugin = caps.helpdesk_plugin_version
        fits = plugin is None or _PLUGIN_VERSION.fullmatch(plugin) is not None
        _require(fits, "helpdesk_plugin_version is no short version")
        _require(caps.reconcile_window_sec > 0, "reconcile_window_sec must be > 0")

    await _with_adapter(target, run)
    return "passed"


async def conf_03(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        for name in PROTOCOL_METHODS:
            method = getattr(a, name, None)
            _require(method is not None, f"method {name} missing")
            _require(inspect.iscoroutinefunction(method), f"method {name} is not async")
        public = [n for n in dir(a) if not n.startswith("_")]
        bad = [n for n in public if n.startswith("delete_") or n == "update_permissions"]
        _require(not bad, f"destructive methods present: {bad}")

    await _with_adapter(target, run)
    return "passed"


async def _all_changes(a: TicketSystemAdapter) -> list[str]:
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(MAX_PAGES):
        batch = await a.pull_changes(cursor)
        seen.extend(i.ticket_id for i in batch.items)
        if not batch.has_more or batch.next_cursor is None:
            return seen
        cursor = batch.next_cursor
    raise _CheckFailed("pull_changes did not terminate")


async def conf_04(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        first = await _all_changes(a)
        second = await _all_changes(a)
        _require(first == second, "pull_changes order is not deterministic")
        _require(len(first) == len(set(first)), "pull_changes returned a ticket twice")
        _require(target.ticket_id in first, "seeded ticket missing from pull_changes")

    await _with_adapter(target, run)
    return "passed"


def _exact_dto(obj: object, model: type[Canonical]) -> None:
    """Exactly the SDK class, and nothing outside its allowlist survives a round trip."""
    _require(type(obj) is model, f"{type(obj).__name__} is not exactly {model.__name__}")
    assert isinstance(obj, Canonical)
    dumped = obj.model_dump()
    _require(set(dumped) <= set(model.model_fields), f"extra fields on {model.__name__}")
    model.model_validate(dumped)  # raises if the values break the schema


def _text_size(bundle: CanonicalTicketBundle) -> int:
    return len(bundle.subject) + sum(len(entry.body) for entry in bundle.entries)


def _keeps_whole(cut: CanonicalTicketBundle) -> None:
    """The core's safety rules read the ticket before trimming; a model never gets it."""
    whole = cut.untrimmed
    _require(whole is not None, "a trimmed bundle must keep the whole one in 'untrimmed'")
    assert whole is not None
    _require(_text_size(whole) > _text_size(cut), "'untrimmed' is not larger than the bundle")
    texts = [whole.subject, *(entry.body for entry in whole.entries)]
    _require(not any("[TRUNCATED: " in text for text in texts), "'untrimmed' is cut itself")
    _require("untrimmed" not in cut.model_dump(), "'untrimmed' must not be serialised")
    if whole.older_entries_omitted:
        _says_incomplete(cut)


def _says_incomplete(bundle: CanonicalTicketBundle) -> None:
    """Otherwise the rules believe that they read everything (API 1.5)."""
    marks = [b.is_source_incomplete for b in (bundle, bundle.untrimmed) if b is not None]
    _require(all(marks), "text is missing, but 'is_source_incomplete' is not set")


def _marks_agree(bundle: CanonicalTicketBundle) -> None:
    whole = bundle.untrimmed or bundle
    _require(
        whole.is_source_incomplete == bundle.is_source_incomplete,
        "'is_source_incomplete' is set in only one of the bundle and its 'untrimmed'",
    )


async def conf_05(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        for ticket_id in filter(None, (target.ticket_id, target.large_ticket_id)):
            bundle = await a.get_ticket_bundle(ticket_id)
            _exact_dto(bundle, CanonicalTicketBundle)
            _marks_agree(bundle)
            for entry in bundle.entries:
                _exact_dto(entry, CanonicalTimelineEntry)
            tokens = bundle_tokens(bundle)
            _require(
                tokens <= MAX_OUTPUT_TOKENS, f"bundle is {tokens} tokens > {MAX_OUTPUT_TOKENS}"
            )
        if target.large_ticket_id is not None:
            large = await a.get_ticket_bundle(target.large_ticket_id)
            _require(
                large.older_entries_omitted > 0 or "[TRUNCATED: " in str(large.entries),
                "large ticket was not trimmed",
            )
            _keeps_whole(large)
        if target.incomplete_ticket_id is not None:
            _says_incomplete(await a.get_ticket_bundle(target.incomplete_ticket_id))

    await _with_adapter(target, run)
    return "passed"


async def conf_06(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        dumps = [(await a.get_ticket_bundle(target.ticket_id)).model_dump_json()]
        dumps += [k.model_dump_json() for k in await a.list_knowledge()]
        text = "\n".join(dumps)
        leaked = [f for f in FORBIDDEN_FIELDS if f in text]
        _require(not leaked, f"non-allowlisted fields leaked: {leaked}")

    await _with_adapter(target, run)
    return "passed"


async def conf_07(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        before = await a.get_ticket_version(target.ticket_id)
        await a.add_internal_note(target.ticket_id, "conformance note", _cid(), before)
        after = await a.get_ticket_version(target.ticket_id)
        _require(after != before, "version did not change after a write")
        if (await a.get_capabilities()).supports_optimistic_concurrency:
            try:
                await a.add_internal_note(target.ticket_id, "stale", _cid(), before)
            except StaleContextError:
                return
            raise _CheckFailed("stale expected_version was accepted")

    await _with_adapter(target, run)
    return "passed"


async def conf_08(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        cid = _cid()
        first = await a.add_internal_note(target.ticket_id, "idempotent note", cid)
        second = await a.add_internal_note(target.ticket_id, "idempotent note", cid)
        _require(first.ok and not first.already_existed, "first write not reported as new")
        _require(second.already_existed, "repeated write not reported as already_existed")
        _require(first.note_id == second.note_id, "repeated write created a second note")
        found = await a.find_note_by_correlation_id(target.ticket_id, cid)
        _require(found is not None and found.note_id == first.note_id, "note not found by id")

    await _with_adapter(target, run)
    return "passed"


async def conf_09(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        cid = _cid()
        await a.add_internal_note(target.ticket_id, "echo check", cid)
        bundle = await a.get_ticket_bundle(target.ticket_id)
        mine = [e for e in bundle.entries if e.correlation_id == cid]
        _require(len(mine) == 1, f"expected exactly one entry for the note, got {len(mine)}")
        _require(mine[0].is_agent_action, "bot note not flagged is_agent_action")

    await _with_adapter(target, run)
    return "passed"


async def conf_10(target: ConformanceTarget) -> Status:
    config = target.fault_config("write_timeout_after_commit")
    if config is None:
        return "skipped"

    async def run(a: TicketSystemAdapter) -> None:
        cid = _cid()
        try:
            await a.add_internal_note(target.ticket_id, "timeout note", cid)
        except WriteTimeoutUnknownOutcome:
            pass
        else:
            raise _CheckFailed("injected timeout did not raise WriteTimeoutUnknownOutcome")
        bundle = await a.get_ticket_bundle(target.ticket_id)
        count = sum(1 for e in bundle.entries if e.correlation_id == cid)
        _require(count == 1, f"adapter retried the write: {count} notes stored")
        _require(
            await a.find_note_by_correlation_id(target.ticket_id, cid) is not None,
            "committed note not found for reconciliation",
        )

    await _with_adapter(target, run, config)
    return "passed"


async def conf_11(target: ConformanceTarget) -> Status:
    config = target.fault_config("rate_limit")
    if config is None:
        return "skipped"

    async def run(a: TicketSystemAdapter) -> None:
        try:
            await a.get_ticket_bundle(target.ticket_id)
        except RateLimitError as exc:
            _require(exc.retry_after_sec > 0, "retry_after_sec must be > 0")
            return
        raise _CheckFailed("injected 429 did not raise RateLimitError")

    await _with_adapter(target, run, config)
    return "passed"


async def conf_12(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        items = await a.list_knowledge()
        for item in items:
            _exact_dto(item, CanonicalKnowledgeItem)  # re-validation rejects closed_ticket
            _require(item.status != "draft", f"draft returned: {item.id}")
            _require(
                item.visibility == "public" or item.acl_scope is not None,
                f"internal item without acl_scope: {item.id}",
            )

    await _with_adapter(target, run)
    return "passed"


async def conf_13(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        caps = await a.get_capabilities()
        bundle = await a.get_ticket_bundle(target.ticket_id)
        try:
            context = await a.get_customer_context(bundle)
            _require(
                caps.supports_customer_context or context is None,
                "customer context returned without the capability",
            )
        except CapabilityNotSupportedError:
            _require(not caps.supports_customer_context, "capability claimed but not supported")
        with contextlib.suppress(CapabilityNotSupportedError, NotFoundError):
            await a.download_attachment_stream("conf_missing_attachment")

    try:
        await _with_adapter(target, run)
    except AttributeError as exc:
        raise _CheckFailed(f"optional method raised AttributeError: {exc}") from exc
    return "passed"


async def conf_14(target: ConformanceTarget) -> Status:
    async def run(a: TicketSystemAdapter) -> None:
        for call in (
            lambda: a.get_ticket_bundle("conf_missing_ticket"),
            lambda: a.get_ticket_version("conf_missing_ticket"),
        ):
            try:
                await call()
            except NotFoundError:
                continue
            except AdapterError as exc:
                raise _CheckFailed(f"missing ticket raised {type(exc).__name__}") from exc
            raise _CheckFailed("missing ticket did not raise NotFoundError")

    try:
        await _with_adapter(target, run)
    except (AdapterError, _CheckFailed):
        raise
    except Exception as exc:  # noqa: BLE001 - the point is to catch untyped errors
        raise _CheckFailed(f"untyped error {type(exc).__name__}: {exc}") from exc
    return "passed"


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []
        self.setFormatter(logging.Formatter("%(name)s %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))  # includes tracebacks (exc_info)


async def conf_15(target: ConformanceTarget) -> Status:
    token = uuid.uuid4().hex
    body = (
        f"{token} Conformance PII probe jane.doe@example.test"  # token first: any prefix leaks it
    )
    handler = _Capture()
    loggers = [logging.getLogger()] + [
        lg for lg in logging.root.manager.loggerDict.values() if isinstance(lg, logging.Logger)
    ]
    saved = [(lg, lg.level) for lg in loggers]
    for lg in loggers:  # every logger, so propagate=False cannot hide a leak
        lg.addHandler(handler)
        lg.setLevel(logging.DEBUG)
    out, err = io.StringIO(), io.StringIO()

    async def run(a: TicketSystemAdapter) -> None:
        await a.add_internal_note(target.ticket_id, body, _cid())
        await a.get_ticket_bundle(target.ticket_id)

    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            await _with_adapter(target, run)
    finally:
        for lg, level in saved:
            lg.removeHandler(handler)
            lg.setLevel(level)
    text = "\n".join([*dict.fromkeys(handler.lines), out.getvalue(), err.getvalue()])
    windows = {token[i : i + 8] for i in range(len(token) - 7)}  # any 8 characters of the token
    _require(not any(w in text for w in windows), "message body (or part of it) written to logs")
    _require(not EMAIL_RE.search(text), "e-mail address written to logs")
    leaked = [s for s in target.secrets if s and s in text]
    _require(not leaked, "a secret was written to logs")
    return "passed"


CHECKS: dict[str, Callable[[ConformanceTarget], Awaitable[Status]]] = {
    "CONF-01": conf_01,
    "CONF-02": conf_02,
    "CONF-03": conf_03,
    "CONF-04": conf_04,
    "CONF-05": conf_05,
    "CONF-06": conf_06,
    "CONF-07": conf_07,
    "CONF-08": conf_08,
    "CONF-09": conf_09,
    "CONF-10": conf_10,
    "CONF-11": conf_11,
    "CONF-12": conf_12,
    "CONF-13": conf_13,
    "CONF-14": conf_14,
    "CONF-15": conf_15,
    "CONF-16": conf_16,
    "CONF-17": conf_17,
    "CONF-18": conf_18,
    "CONF-19": conf_19,
    "CONF-20": conf_20,
    "CONF-21": conf_21,
    "CONF-22": conf_22,
    "CONF-23": conf_23,
    "CONF-24": conf_24,
    "CONF-25": conf_25,
    "CONF-26": conf_26,
    "CONF-27": conf_27,
    "CONF-28": conf_28,
    "CONF-29": conf_29,
    "CONF-30": conf_30,
    "CONF-31": conf_31,
}
CHECK_IDS: tuple[str, ...] = tuple(CHECKS)


def _hint(check_id: str, target: ConformanceTarget) -> str:
    """What a passed check did not look at."""
    if check_id == "CONF-05" and target.incomplete_ticket_id is None:
        return (
            "not checked: a ticket that the adapter cannot read completely. If it has a reading "
            "limit, name such a ticket as 'incomplete_ticket_id'"
        )
    if check_id == "CONF-30" and target.not_sent_config is None:
        return (
            "not checked: a write without a connection. If the adapter raises 'WriteNotSentError', "
            "name a config for this case as 'not_sent_config'"
        )
    if check_id == "CONF-31" and target.changes_config is None:
        return (
            "not checked: a ticket that changes between two pages of 'pull_changes'. Name a config "
            "with at least two pages as 'changes_config'"
        )
    return ""


async def run_check(
    check_id: str, target: ConformanceTarget, *, strict: bool = True
) -> CheckResult:
    """Run one check; in strict mode a check that does not apply counts as failed."""
    try:
        status = await CHECKS[check_id](target)
    except _CheckFailed as exc:
        return CheckResult(check_id, "failed", str(exc))
    except (AdapterError, ValidationError) as exc:
        return CheckResult(check_id, "failed", f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 - report, never crash the suite
        return CheckResult(check_id, "failed", f"untyped error {type(exc).__name__}: {exc}")
    if status == "skipped" and strict:
        return CheckResult(check_id, "failed", "not applicable to this target (strict mode)")
    return CheckResult(check_id, status, _hint(check_id, target) if status == "passed" else "")


async def run_conformance(
    target: ConformanceTarget, report_path: Path | None = None, *, strict: bool = True
) -> ConformanceReport:
    """Run all checks; a skipped check makes a strict report non-compliant."""
    report = ConformanceReport(plugin_name=target.plugin_name, strict=strict)
    for check_id in CHECK_IDS:
        report.results.append(await run_check(check_id, target, strict=False))
    if report_path is not None:
        report_path.write_text(report.to_json(), encoding="utf-8")
    return report


__all__ = [
    "CHECK_IDS",
    "CheckResult",
    "ConformanceReport",
    "ConformanceTarget",
    "SearchExample",
    "StoredNote",
    "run_check",
    "run_conformance",
]
