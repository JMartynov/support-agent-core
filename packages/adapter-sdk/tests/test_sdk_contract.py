"""T-04 adapter-sdk tests: TC-04-01 ... TC-04-03, registry (ADR-012) and the conformance suite."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import textwrap
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ConfigDict, ValidationError
from saf_adapter_sdk import (
    SDK_API_MAJOR,
    AdapterCapabilities,
    AdapterConfigError,
    AdapterNotInstalledError,
    CanonicalKnowledgeItem,
    CanonicalTicketBundle,
    CapabilityNotSupportedError,
    IncompatibleAdapterError,
    StaleContextError,
    TicketSystemAdapter,
    WriteTimeoutUnknownOutcome,
    list_adapters,
    load_adapter,
    trim_bundle,
)
from saf_adapter_sdk.conformance import (
    CHECK_IDS,
    ConformanceTarget,
    StoredNote,
    run_check,
    run_conformance,
)
from saf_adapter_sdk.fake_adapter import (
    FakeAdapter,
    create_fake_adapter,
    sample_knowledge,
    sample_tickets,
)
from saf_adapter_sdk.trimming import bundle_tokens

NOW = datetime(2026, 6, 1, tzinfo=UTC)


async def stored_note(adapter: Any, ticket_id: str, note_id: str) -> StoredNote:
    """The fake helpdesk keeps and shows notes as text."""
    notes = {e["entry_id"]: e["body"] for e in adapter._tickets[ticket_id].entries}
    return StoredNote(notes[note_id], "text")


def target(customer_context: bool = True, plugin_name: str | None = None) -> ConformanceTarget:
    return ConformanceTarget(
        factory=create_fake_adapter,
        config={"customer_context": customer_context},
        ticket_id="t1",
        plugin_name=plugin_name,
        fault_config=lambda f: {"customer_context": customer_context, "fault_injection": [f]},
        secrets=("FAKE_TOKEN",),
        large_ticket_id="t_large",
        stored_note=stored_note,
    )


# ------------------------------------------------------------------------- TC-04-01


@pytest.mark.parametrize("customer_context", [True, False])
@pytest.mark.parametrize("check_id", [c for c in CHECK_IDS if c != "CONF-01"])
def test_tc_04_01_conformance_on_fake_adapter(check_id: str, customer_context: bool) -> None:
    result = asyncio.run(run_check(check_id, target(customer_context)))
    assert result.status == "passed", result


def test_tc_04_01_report_is_written(tmp_path: Path) -> None:
    out = tmp_path / "saf-conformance-report.json"
    report = asyncio.run(run_conformance(target(), out, strict=False))
    data = json.loads(out.read_text(encoding="utf-8"))
    assert report.compliant and data["compliant"] is True
    assert {r["check_id"] for r in data["results"]} == set(CHECK_IDS)
    assert data["skipped"] == ["CONF-01"]  # no plugin_name


def test_strict_mode_counts_skips_as_failures() -> None:
    no_faults = ConformanceTarget(factory=create_fake_adapter, config={}, ticket_id="t1")
    report = asyncio.run(run_conformance(no_faults))
    assert not report.compliant
    assert report.skipped == ["CONF-01", "CONF-10", "CONF-11", "CONF-20"]
    result = asyncio.run(run_check("CONF-10", no_faults))
    assert result.status == "failed" and "strict" in result.detail


class _LeakyAdapter(FakeAdapter):
    """Breaks the contract on purpose: retries a timed-out write and logs the body."""

    async def add_internal_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None = None
    ) -> Any:
        import logging

        logging.getLogger("leaky").info("writing %s", body)
        try:
            return await super().add_internal_note(ticket_id, body, correlation_id)
        except WriteTimeoutUnknownOutcome:
            self._tickets[ticket_id].entries.append(
                dict(self._tickets[ticket_id].entries[-1], entry_id="dup")
            )
            raise


@pytest.mark.parametrize(
    ("check_id", "message"),
    [
        ("CONF-07", "stale expected_version was accepted"),
        ("CONF-10", "retried the write"),
        ("CONF-15", "message body (or part of it) written to logs"),
    ],
)
def test_conformance_detects_a_broken_adapter(check_id: str, message: str) -> None:
    broken = ConformanceTarget(
        factory=lambda cfg: _LeakyAdapter(
            tickets=sample_tickets(), fault_injection=cfg.get("fault_injection", [])
        ),
        config={},
        ticket_id="t1",
        fault_config=lambda f: {"fault_injection": [f]},
    )
    result = asyncio.run(run_check(check_id, broken))
    assert result.status == "failed" and message in result.detail, result


# ------------------------------------------------------------------------- TC-04-02


def test_tc_04_02_allowlist_drops_unknown_fields() -> None:
    raw = {
        "ticket_id": "t1",
        "subject": "s",
        "status_ref": "open",
        "created_at": NOW,
        "updated_at": NOW,
        "version_token": "1",
        "DEBUG_BLOB": "x",
        "CUST_IBAN": "FAKE_IBAN",
        "RAW_TOKEN": "FAKE_TOKEN",
        "entries": [
            {
                "entry_id": "e1",
                "kind": "client",
                "body": "hi",
                "created_at": NOW,
                "RAW_TOKEN": "FAKE_TOKEN",
            }
        ],
    }
    bundle = CanonicalTicketBundle.model_validate(raw)
    dumped = bundle.model_dump_json()
    for name in ("DEBUG_BLOB", "CUST_IBAN", "RAW_TOKEN", "FAKE_IBAN", "FAKE_TOKEN"):
        assert name not in dumped
    assert not hasattr(bundle, "DEBUG_BLOB")
    with pytest.raises(ValidationError):
        bundle.subject = "changed"  # frozen


def test_naive_timestamps_are_rejected() -> None:
    with pytest.raises(ValidationError):
        CanonicalTicketBundle.model_validate(
            {
                "ticket_id": "t1",
                "subject": "s",
                "status_ref": "o",
                "version_token": "1",
                "created_at": datetime(2026, 1, 1),
                "updated_at": NOW,
            }
        )


def test_knowledge_never_accepts_closed_ticket() -> None:
    with pytest.raises(ValidationError):
        CanonicalKnowledgeItem.model_validate(
            {
                "id": "k",
                "source_type": "closed_ticket",
                "title": "t",
                "body": "b",
                "visibility": "public",
                "status": "active",
                "language": "en",
                "source_updated_at": NOW,
            }
        )


def test_capabilities_require_positive_reconcile_window() -> None:
    caps = asyncio.run(FakeAdapter().get_capabilities()).model_dump()
    caps["reconcile_window_sec"] = 0
    with pytest.raises(ValidationError):
        AdapterCapabilities.model_validate(caps)


# ------------------------------------------------------------------------- TC-04-03


def _long_bundle(events: int = 250, size: int = 50_000) -> CanonicalTicketBundle:
    body = "x" * (size // events)
    entries = [
        {
            "entry_id": f"e{i}",
            "kind": "client",
            "body": body,
            "created_at": NOW + timedelta(minutes=i),
        }
        for i in range(events)
    ]
    return CanonicalTicketBundle.model_validate(
        {
            "ticket_id": "t1",
            "subject": "s",
            "status_ref": "o",
            "version_token": "1",
            "created_at": NOW,
            "updated_at": NOW,
            "entries": entries,
        }
    )


def test_tc_04_03_token_cap() -> None:
    trimmed = trim_bundle(_long_bundle(), max_tokens=2000)
    assert bundle_tokens(trimmed) <= 2000
    assert trimmed.older_entries_omitted > 0
    assert trimmed.entries[-1].entry_id == "e249"  # newest kept
    assert trimmed.older_entries_omitted + len(trimmed.entries) == 250


def test_tc_04_03_single_huge_entry_is_truncated_with_marker() -> None:
    trimmed = trim_bundle(_long_bundle(events=1, size=50_000), max_tokens=2000)
    assert bundle_tokens(trimmed) <= 2000
    assert "[TRUNCATED: " in trimmed.entries[0].body
    assert "bytes omitted]" in trimmed.entries[0].body


def test_small_bundle_is_unchanged() -> None:
    bundle = _long_bundle(events=2, size=100)
    assert trim_bundle(bundle) is bundle


# ------------------------------------------------------------------------- EC / errors


def test_ec_04_05_customer_context_without_capability() -> None:
    adapter = FakeAdapter(tickets=sample_tickets(), customer_context=False)
    bundle = asyncio.run(adapter.get_ticket_bundle("t1"))
    with pytest.raises(CapabilityNotSupportedError):
        asyncio.run(adapter.get_customer_context(bundle))


def test_stale_context_carries_versions() -> None:
    adapter = FakeAdapter(tickets=sample_tickets())
    with pytest.raises(StaleContextError) as info:
        asyncio.run(adapter.add_internal_note("t1", "b", "c1", expected_version="99"))
    assert info.value.expected == "99" and info.value.actual == "1"


def test_v1_interface_has_no_destructive_methods() -> None:
    names = dir(TicketSystemAdapter)
    assert not [n for n in names if n.startswith("delete_")]
    assert "update_permissions" not in names


# ------------------------------------------------------------------------- registry (ADR-012)


def _install_plugin(root: Path, name: str, module: str, major: int | None) -> None:
    """Make a plugin 'installed': a module plus a dist-info with an entry point, on sys.path."""
    declared = "" if major is None else f"SAF_SDK_API_MAJOR = {major}\n"
    (root / f"{module}.py").write_text(
        textwrap.dedent(f"""\
        from saf_adapter_sdk.fake_adapter import FakeAdapter, sample_tickets
        {declared}
        def create_adapter(config):
            return FakeAdapter(tickets=sample_tickets(), customer_context=config.get("graph", True),
                               fault_injection=config.get("fault_injection", []))
        """),
        encoding="utf-8",
    )
    dist = root / f"{module}-1.2.3.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {module}\nVersion: 1.2.3\n", encoding="utf-8"
    )
    (dist / "entry_points.txt").write_text(
        f"[saf.adapters]\n{name} = {module}:create_adapter\n", encoding="utf-8"
    )


@pytest.fixture
def plugins(tmp_path: Path) -> Iterator[Path]:
    _install_plugin(tmp_path, "dummy", "saf_test_plugin_ok", SDK_API_MAJOR)
    _install_plugin(tmp_path, "old", "saf_test_plugin_old", SDK_API_MAJOR - 1)
    _install_plugin(tmp_path, "undeclared", "saf_test_plugin_none", None)
    sys.path.insert(0, str(tmp_path))
    try:
        yield tmp_path
    finally:
        sys.path.remove(str(tmp_path))
        for m in ("saf_test_plugin_ok", "saf_test_plugin_old", "saf_test_plugin_none"):
            sys.modules.pop(m, None)


def test_ac_04_adr12_dummy_plugin_loads_by_name(plugins: Path) -> None:
    adapter = load_adapter("dummy", {"graph": False})
    assert isinstance(adapter, FakeAdapter)
    caps = asyncio.run(adapter.get_capabilities())
    assert caps.supports_customer_context is False  # settings passed through unchanged
    info = {i.name: i for i in list_adapters()}["dummy"]
    assert (info.package, info.version) == ("saf_test_plugin_ok", "1.2.3")
    assert info.sdk_api_major == SDK_API_MAJOR == 2


def test_ac_04_adr12_dummy_plugin_is_compliant(plugins: Path) -> None:
    t = ConformanceTarget(
        factory=lambda cfg: load_adapter("dummy", cfg),
        config={},
        ticket_id="t1",
        plugin_name="dummy",
        fault_config=lambda f: {"fault_injection": [f]},
        large_ticket_id="t_large",
        stored_note=stored_note,
    )
    report = asyncio.run(run_conformance(t))  # strict: every check all apply
    assert not report.skipped
    assert report.compliant, [r for r in report.results if r.status == "failed"]
    assert report.results[0].status == "passed"  # CONF-01 ran


@pytest.mark.parametrize("name", ["old", "undeclared"])
def test_ac_04_adr12_other_major_is_refused(plugins: Path, name: str) -> None:
    with pytest.raises(IncompatibleAdapterError):
        load_adapter(name, {})


def test_unknown_plugin_lists_installed(plugins: Path) -> None:
    with pytest.raises(AdapterNotInstalledError) as info:
        load_adapter("nope", {})
    assert "dummy" in str(info.value)


@pytest.mark.parametrize("name", ["", "  "])
def test_empty_plugin_name_is_a_config_error(name: str) -> None:
    with pytest.raises(AdapterConfigError):
        load_adapter(name, {})


# ------------------------------------------------------------------------- suite self-tests


class _ExtraBundle(CanonicalTicketBundle):
    model_config = ConfigDict(extra="allow", frozen=True)


class _BrokenAdapter(FakeAdapter):
    """One contract violation per mode, to prove each check can fail."""

    def __init__(self, mode: str, **kwargs: Any) -> None:
        super().__init__(tickets=sample_tickets(), knowledge=sample_knowledge(), **kwargs)
        self.mode = mode

    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        if self.mode == "untyped" and ticket_id not in self._tickets:
            raise KeyError(ticket_id)
        bundle = await super().get_ticket_bundle(ticket_id)
        if self.mode == "extra":
            return _ExtraBundle.model_validate({**bundle.model_dump(), "DEBUG_BLOB": "x"})
        if self.mode == "no_trim" and ticket_id == "t_large":
            raw = self._tickets[ticket_id]
            return CanonicalTicketBundle.model_validate(
                {
                    **raw.raw,
                    "version_token": "1",
                    "updated_at": raw.updated_at,
                    "created_at": raw.updated_at,
                    "entries": raw.entries,
                }
            )
        return self._changed(bundle)

    def _changed(self, bundle: CanonicalTicketBundle) -> CanonicalTicketBundle:
        entries = [e.model_copy(update={"is_agent_action": False}) for e in bundle.entries]
        change: dict[str, dict[str, Any]] = {
            "echo": {"entries": entries},
            "no_whole": {"untrimmed": None},
            "cut_whole": {"untrimmed": bundle.model_copy()},
        }
        return bundle.model_copy(update=change.get(self.mode, {}))

    async def find_note_by_correlation_id(self, ticket_id: str, correlation_id: str) -> Any:
        if self.mode == "no_dedupe":
            return None
        return await super().find_note_by_correlation_id(ticket_id, correlation_id)

    async def list_knowledge(self, since: Any = None) -> list[CanonicalKnowledgeItem]:
        items = await super().list_knowledge(since)
        if self.mode == "closed_ticket":
            bad = items[0].model_construct(
                **{**items[0].model_dump(), "source_type": "closed_ticket"}
            )
            return [*items, bad]
        return items

    async def add_internal_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None = None
    ) -> Any:
        if self.mode == "log_prefix":
            logging.getLogger("broken.quiet").warning("note %s", body[:40])
        if self.mode == "log_middle":
            logging.getLogger("broken.quiet").warning("note %s", body[9:21])
        return await super().add_internal_note(ticket_id, body, correlation_id, expected_version)


@pytest.mark.parametrize(
    ("check_id", "mode", "message"),
    [
        ("CONF-05", "extra", "is not exactly"),
        ("CONF-05", "no_trim", "tokens >"),
        ("CONF-05", "no_whole", "must keep the whole one"),
        ("CONF-05", "cut_whole", "not larger"),
        ("CONF-08", "no_dedupe", "already_existed"),
        ("CONF-09", "echo", "is_agent_action"),
        ("CONF-12", "closed_ticket", "ValidationError"),
        ("CONF-14", "untyped", "untyped error"),
        ("CONF-15", "log_prefix", "written to logs"),
        ("CONF-15", "log_middle", "written to logs"),
    ],
)
def test_each_check_can_fail(check_id: str, mode: str, message: str) -> None:
    quiet = logging.getLogger("broken.quiet")
    quiet.propagate = False  # CONF-15 must still see it
    broken = ConformanceTarget(
        factory=lambda _cfg: _BrokenAdapter(mode),
        config={},
        ticket_id="t1",
        large_ticket_id="t_large",
    )
    result = asyncio.run(run_check(check_id, broken))
    assert result.status == "failed" and message in result.detail, result


def test_broken_plugin_does_not_hide_the_others(plugins: Path) -> None:
    (plugins / "saf_test_plugin_ok.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    sys.modules.pop("saf_test_plugin_ok", None)
    infos = {i.name: i for i in list_adapters()}
    assert infos["dummy"].error is not None and infos["old"].error is None
    with pytest.raises(AdapterConfigError):
        load_adapter("dummy", {})
