"""CONF-21 finds an adapter that delivers a file changed, or hides that one is missing."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable

import pytest
from saf_adapter_sdk.conformance import ConformanceTarget, run_check
from saf_adapter_sdk.fake_adapter import FakeAdapter, sample_tickets

CONTENT = bytes(range(256)) * 20
Files = dict[str, bytes] | None


def fake(files: Files, kind: type[FakeAdapter] = FakeAdapter) -> FakeAdapter:
    adapter = kind(tickets=sample_tickets())
    adapter.attachment_files = files
    return adapter


class Shortened(FakeAdapter):
    async def download_attachment_stream(self, attachment_id: str) -> AsyncIterator[bytes] | None:
        stream = await super().download_attachment_stream(attachment_id)
        assert stream is not None

        async def some() -> AsyncIterator[bytes]:
            async for chunk in stream:
                yield chunk[:-1]

        return some()


class EmptyWhenMissing(FakeAdapter):
    async def download_attachment_stream(self, attachment_id: str) -> AsyncIterator[bytes] | None:
        async def nothing() -> AsyncIterator[bytes]:
            return
            yield b""

        return nothing()


def check(factory: Callable[[], FakeAdapter], attachment: tuple[str, bytes] | None) -> str:
    target = ConformanceTarget(
        factory=lambda _config: factory(), config={}, ticket_id="t1", attachment=attachment
    )
    return asyncio.run(run_check("CONF-21", target, strict=False)).status


def test_downloads_are_complete() -> None:
    assert check(lambda: fake({"7": CONTENT}), ("7", CONTENT)) == "passed"


def test_an_adapter_without_downloads_passes() -> None:
    assert check(lambda: fake(None), None) == "passed"


def test_an_adapter_with_downloads_must_name_a_file() -> None:
    assert check(lambda: fake({}), None) == "skipped"  # failed in strict mode


@pytest.mark.parametrize(
    "factory",
    [
        lambda: fake(None),
        lambda: fake({}),
        lambda: fake({"7": CONTENT}, Shortened),
        lambda: fake(None, EmptyWhenMissing),
    ],
)
def test_wrong_adapters_fail(factory: Callable[[], FakeAdapter]) -> None:
    assert check(factory, ("7", CONTENT)) == "failed"
