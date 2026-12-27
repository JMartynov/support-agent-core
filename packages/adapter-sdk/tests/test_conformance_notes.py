"""CONF-19 and CONF-20 must find an adapter that lets the text of a note take effect."""

from __future__ import annotations

import asyncio
import html
import re
from collections.abc import Callable
from typing import Any, Literal

import pytest
from saf_adapter_sdk.conformance import ConformanceTarget, StoredNote, run_check
from saf_adapter_sdk.fake_adapter import FakeAdapter, sample_tickets

_ANCHOR = re.compile(r"\[ref:([\w.:-]+)\]", re.I)


def _escaped(text: str) -> str:
    return html.escape(text, quote=False).replace("\n", "<br>")


class _Helpdesk(FakeAdapter):
    """Keeps ``write(text)`` with an anchor and reads it back with ``read``."""

    write: Callable[[str], str] = staticmethod(lambda text: text)
    read: Callable[[str], str] = staticmethod(lambda stored: stored)
    anchor: Literal["own", "first", "any"] = "own"

    async def add_internal_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None = None
    ) -> Any:
        result = await super().add_internal_note(ticket_id, body, correlation_id, expected_version)
        if not result.already_existed:
            entry = self._tickets[ticket_id].entries[-1]
            entry["stored"] = type(self).write(body)
            entry["body"] = type(self).read(entry["stored"])
            found = _ANCHOR.findall(body)
            if self.anchor == "first" and found:
                entry["correlation_id"] = found[0]
        return result

    async def find_note_by_correlation_id(self, ticket_id: str, correlation_id: str) -> Any:
        found = await super().find_note_by_correlation_id(ticket_id, correlation_id)
        if found is None and self.anchor == "any":
            for entry in self._tickets[ticket_id].entries:
                if correlation_id in _ANCHOR.findall(entry["body"]):
                    return await super().find_note_by_correlation_id(
                        ticket_id, entry["correlation_id"]
                    )
        return found


def _check(check_id: str, shown_as: Literal["text", "html"], **how: Any) -> tuple[str, str]:
    kind = type("Helpdesk", (_Helpdesk,), {k: _plain(v) for k, v in how.items()})

    async def stored(adapter: Any, ticket_id: str, note_id: str) -> StoredNote:
        notes = {e["entry_id"]: e.get("stored", "") for e in adapter._tickets[ticket_id].entries}
        return StoredNote(notes[note_id], shown_as)

    target = ConformanceTarget(
        factory=lambda _: kind(tickets=sample_tickets()),
        config={},
        ticket_id="t1",
        stored_note=stored,
    )
    result = asyncio.run(run_check(check_id, target))
    return result.status, result.detail


def _plain(value: Any) -> Any:
    return staticmethod(value) if callable(value) else value


def _tags_gone(stored: str) -> str:
    return html.unescape(re.sub(r"<[^<>]*>", " ", stored))


@pytest.mark.parametrize("check_id", ["CONF-19", "CONF-20"])
def test_text_and_escaped_html_pass(check_id: str) -> None:
    assert _check(check_id, "text") == ("passed", "")
    assert _check(check_id, "html", write=_escaped, read=_tags_gone) == ("passed", "")
    lines = {"write": lambda t: "".join(f"<p>{html.escape(x)}</p>" for x in t.split("\n"))}
    assert _check(check_id, "html", read=_tags_gone, **lines) == ("passed", "")
    block = {"write": lambda t: f"<pre>{html.escape(t)}</pre>"}
    assert _check(check_id, "html", read=_tags_gone, **block) == ("passed", "")


@pytest.mark.parametrize(
    ("check_id", "shown_as", "how", "message"),
    [
        ("CONF-19", "html", {"read": _tags_gone}, "did not come back unchanged: Host"),
        ("CONF-19", "html", {"write": _escaped}, "did not come back unchanged: Host"),
        (
            "CONF-19",
            "html",
            {"write": lambda t: _escaped(_escaped(t)), "read": _tags_gone},
            "did not come back unchanged",
        ),
        (
            "CONF-19",
            "html",
            {"write": lambda t: t.replace("<", "&lt;"), "read": _tags_gone},
            "did not come back unchanged: Typed",
        ),
        ("CONF-19", "text", {"anchor": "first"}, "hid the note's own marker"),
        ("CONF-19", "text", {"anchor": "any"}, "counts as a written note"),
        ("CONF-20", "html", {}, "became markup: ['a', 'comment', 'img', 'script', 'your-host']"),
        ("CONF-20", "html", {"write": lambda t: t.replace("<", "&lt;")}, "not shown as written"),
        ("CONF-20", "html", {"write": lambda t: _escaped(_escaped(t))}, "not shown as written"),
        ("CONF-20", "html", {"write": lambda t: html.escape(t)}, "line breaks"),
        ("CONF-20", "html", {"write": lambda t: f"<pre>{t}</pre>"}, "became markup"),
        ("CONF-20", "html", {"write": lambda t: f"<pre></pre>{html.escape(t)}"}, "line breaks"),
        ("CONF-20", "text", {"write": _escaped}, "not shown as written"),
        (
            "CONF-20",
            "html",
            {"write": lambda t: f'<div style="x">{_escaped(t)}</div>'},
            "became markup: ['div']",
        ),
    ],
)
def test_a_note_that_takes_effect_is_found(
    check_id: str, shown_as: Literal["text", "html"], how: dict[str, Any], message: str
) -> None:
    status, detail = _check(check_id, shown_as, **how)
    assert status == "failed" and message in detail, detail


def test_an_adapter_must_show_how_it_keeps_a_note() -> None:
    target = ConformanceTarget(
        factory=lambda _: FakeAdapter(tickets=sample_tickets()), config={}, ticket_id="t1"
    )
    assert asyncio.run(run_check("CONF-20", target)).status == "failed"
    assert asyncio.run(run_check("CONF-20", target, strict=False)).status == "skipped"
