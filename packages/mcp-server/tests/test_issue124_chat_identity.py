"""Notes, replies and proposed changes of the chat say what led to them.

``golden/tool_list.json`` holds everything a client is told about the tools, with every option
switched on, so a review sees each changed word. Write it again after a wanted change:
``SAF_WRITE_GOLDEN=1 uv run pytest packages/mcp-server/tests/test_issue124_chat_identity.py``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.types import Implementation
from mcp_testkit import CLEAN, Harness, list_tools, run_sync
from saf_adapter_sdk import AdapterCapabilities
from saf_core import identity as core_identity
from saf_core.changes import ChangesConfig
from saf_core.identity import article_hash
from saf_core.knowledge.article_drafts import ArticleDraftsConfig
from saf_core.models import KnowledgeHit
from saf_core.reliability import cli
from saf_mcp_server import attachments, server, tools_article, tools_changes
from saf_mcp_server.auth import AttachmentsSection
from saf_mcp_server.chat import guide
from saf_mcp_server.server import build_server
from saf_mcp_server.tools_sources import SourceDesk
from test_h16_ticket_search import TICKETS, SearchHarness
from test_internal_sources import LogBook
from test_issue102_change_tools import ChangeHarness

GOLDEN = Path(__file__).with_name("golden") / "tool_list.json"
CITED = "kb_dns_srv_01"
NOTE = {"ticket_id": "t101", "kind": "note", "content": {"text": "The export hangs."}}


@pytest.fixture
def h(tmp_path: Path) -> SearchHarness:
    """A server with everything switched on."""
    harness = SearchHarness(tmp_path, [*TICKETS, CLEAN])
    harness.backend.chat_stages = {}
    harness.backend.sources = SourceDesk({"logbook": LogBook()})
    files = AttachmentsSection(enabled=True, folder=tmp_path / "files")
    attachments.enable(harness.backend, files)
    changes = ChangesConfig(enabled=True, database=tmp_path / "changes.db")
    tools_changes.enable(harness.backend, changes)
    tools_article.enable(harness.backend, ArticleDraftsConfig(enabled=True))
    harness.with_replies()
    harness.server = build_server(harness.backend)
    return harness


def _identity(h: SearchHarness) -> dict[str, Any]:
    """Of the server as it is built now."""
    record = {"ticket_id": "t101"}
    built = build_server(h.backend)
    assert built is not None
    found: dict[str, Any] = json.loads(json.dumps(h.backend.about_answer(record)))
    return found


def _changed(before: dict[str, Any], after: dict[str, Any]) -> set[str]:
    parts = ("config_identity", "run_details")
    return {k for part in parts for k, v in before[part].items() if after[part][k] != v}


def _write_note(h: SearchHarness, client: Implementation | None = None) -> dict[str, Any]:
    async def write() -> None:
        async with Client(h.server, client_info=client) as chat:
            read = await chat.call_tool("read_ticket", {"ticket_id": "t101"})
            assert read.structured_content is not None
            marker = read.structured_content["correlation_id"]
            done = await chat.call_tool("write_note", {**NOTE, "correlation_id": marker})
            assert not done.is_error, done.content

    run_sync(write())
    return _last(h, "fsm_run")


def _last(h: Harness, decision_type: str) -> dict[str, Any]:
    rows = h.rows("SELECT decision_type, decision_json FROM audit_trail_decisions ORDER BY seq")
    found = [row["decision_json"] for row in rows if row["decision_type"] == decision_type]
    record: dict[str, Any] = json.loads(found[-1])
    return record


def test_the_complete_list_of_tools_is_the_stored_one(h: SearchHarness) -> None:
    tools = [
        tool.model_dump(mode="json", by_alias=True, exclude_none=True)
        for tool in run_sync(list_tools(h.server))
    ]
    for tool in tools:
        tool["description"] = tool["description"].splitlines()
    names = [tool["name"] for tool in tools]
    now = {
        "instructions": str(h.server.instructions).split(". "),
        "guide": guide(names, h.backend.company_rules).splitlines(),
        "tools": sorted(tools, key=lambda tool: str(tool["name"])),
    }
    text = json.dumps(now, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if os.environ.get("SAF_WRITE_GOLDEN"):
        GOLDEN.write_text(text, encoding="utf-8", newline="\n")
    assert text == GOLDEN.read_text(encoding="utf-8"), "see the top of this file"


def test_one_letter_in_a_tool_text_changes_the_identity(
    h: SearchHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _identity(h)
    assert _identity(h) == before
    text = server.KIND_TEXTS["note"]
    monkeypatch.setitem(server.KIND_TEXTS, "note", text + ".")
    assert _changed(before, _identity(h)) == {"tools_hash"}


def test_one_letter_in_the_instructions_changes_the_prompt_only(
    h: SearchHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _identity(h)
    monkeypatch.setattr(server, "INSTRUCTIONS", server.INSTRUCTIONS + ".")
    assert _changed(before, _identity(h)) == {"prompt_hash"}


def test_a_note_says_what_led_to_it(h: SearchHarness) -> None:
    h.ok("search_knowledge", {"query": "export hangs"})
    record = _write_note(h, Implementation(name="claude-code", version="2.1.0"))
    config, details = record["config_identity"], record["run_details"]
    assert config["models"] == [{"provider": "unknown", "model": "unknown", "region": "unknown"}]
    assert (config["client_name"], config["client_version"]) == ("claude-code", "2.1.0")
    assert len(config["tools_hash"]) == len(config["prompt_hash"]) == 64
    assert config["connector_name"] and config["connector_version"] and config["connector_commit"]
    assert config["helpdesk_plugin_version"] == "not recorded"
    assert "kb_export_01" in [article["id"] for article in details["articles"]]
    assert details["model_calls"] == "unknown"
    assert "export hangs" not in json.dumps([config, details]).lower()


def test_a_note_names_the_plugin_of_the_helpdesk(
    h: SearchHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    ask = h.backend.adapter.get_capabilities

    async def capabilities() -> AdapterCapabilities:
        return (await ask()).model_copy(update={"helpdesk_plugin_version": "1.2.0"})

    monkeypatch.setattr(h.backend.adapter, "get_capabilities", capabilities)
    record = _write_note(h, Implementation(name="claude-code", version="2.1.0"))
    assert record["config_identity"]["helpdesk_plugin_version"] == "1.2.0"


def test_what_the_client_says_about_itself_cannot_stop_the_record(h: SearchHarness) -> None:
    client = Implementation(name="jane.doe@example.test", version="1 <script>" + "x" * 90)
    config = _write_note(h, client)["config_identity"]
    assert config["client_name"] == "[removed]"
    assert len(config["client_version"]) == 40 and "<" not in config["client_version"]


def test_a_changed_article_changes_the_run_details_only(h: SearchHarness) -> None:
    h.ok("search_knowledge", {"query": "export hangs"})
    before = _identity(h)
    conn = h.backend.db.connect()
    conn.execute("UPDATE knowledge_chunks SET body = body || '!' WHERE chunk_id = 'kb_export_01'")
    conn.close()
    h.ok("search_knowledge", {"query": "export hangs"})
    assert _changed(before, _identity(h)) == {"articles"}


def _prepare(h: SearchHarness) -> list[dict[str, str]]:
    """The articles in the record of a prepared reply."""
    marker = h.ok("read_ticket", {"ticket_id": "t_clean"})["correlation_id"]
    text = "Please check that DNS can resolve the SRV record of your cluster."
    given = {"ticket_id": "t_clean", "text": text, "correlation_id": marker}
    done = h.ok("prepare_customer_reply", {**given, "cited_kb_ids": [CITED]})
    assert done["status"] == "PREPARED", done["reasons"]
    record = _last(h, "customer_reply")
    assert record["action"] == "reply_prepared" and "tools_hash" in record["config_identity"]
    assert record["run_details"]["ticket_hash"]
    found: list[dict[str, str]] = record["run_details"]["articles"]
    return found


def _stored_hash(h: SearchHarness) -> str:
    (row,) = h.rows(f"SELECT title, body FROM knowledge_chunks WHERE chunk_id = '{CITED}'")  # noqa: S608
    return article_hash(row["title"], row["body"])


def test_a_prepared_reply_says_it_too_without_a_search_in_this_process(h: SearchHarness) -> None:
    assert _prepare(h) == [{"id": CITED, "text_hash": _stored_hash(h)}]


def test_an_article_that_changed_before_it_was_cited_has_both_texts(h: SearchHarness) -> None:
    h.ok("search_knowledge", {"query": "SRV record DNS"})
    before = _stored_hash(h)
    conn = h.backend.db.connect()
    conn.execute("UPDATE knowledge_chunks SET body = body || '!' WHERE chunk_id = ?", (CITED,))
    conn.close()
    hashes = {one["text_hash"] for one in _prepare(h) if one["id"] == CITED}
    assert hashes == {before, _stored_hash(h)}


def test_an_article_that_was_shown_and_cited_is_named_once(h: SearchHarness) -> None:
    h.ok("search_knowledge", {"query": "SRV record DNS"})
    assert [one["id"] for one in _prepare(h)].count(CITED) == 1


def test_a_proposed_change_says_it_too(tmp_path: Path) -> None:
    changes = ChangeHarness(tmp_path)
    changes.propose(status_ref="closed")
    assert "tools_hash" in _last(changes, "ticket_change")["config_identity"]


def test_the_chain_stays_valid_and_free_of_personal_data(
    h: SearchHarness, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_note(h)
    path = str(h.backend.db.path)
    assert cli.main(["audit", "verify", "--tenant", h.auth.tenant_id, "--db", path]) == 0
    assert json.loads(capsys.readouterr().out)["pii_violation_decision_ids"] == []


def test_only_the_newest_articles_are_kept(h: SearchHarness) -> None:
    hits = [
        KnowledgeHit(kb_id=f"k{n}", title="t", source_type="article", body="b") for n in range(50)
    ]
    h.backend.identity.show(hits)
    kept = {article["id"] for article in _identity(h)["run_details"]["articles"]}
    assert kept == {f"k{n}" for n in range(30, 50)}


def _too_many_articles(h: SearchHarness) -> tuple[set[str], set[str]]:
    """Searches for eight long articles; the ids that were shown and those that did not fit. The
    last word of each article is its own code, behind the part that is shown."""
    h.ok("search_knowledge", {"query": "zebra"})  # the import, which would remove them again
    conn = h.backend.db.connect()
    for n in range(8):
        row = (h.auth.tenant_id, f"kb_zebra_{n}", "zebra " * 900 + f"KB-770{n}")
        conn.execute(
            "INSERT INTO knowledge_chunks (tenant_id, chunk_id, body, title, source_type, "
            "visibility, status, language, source_updated_at, source_hash) VALUES (?, ?, ?, "
            "'Zebra', 'article', 'public', 'active', 'en', '2025-01-01T00:00:00+00:00', 'h')",
            row,
        )
    conn.close()
    found = h.ok("search_knowledge", {"query": "zebra", "top_k": 8})
    shown = {result["kb_id"] for result in found["results"]}
    assert shown and found["results_omitted"] == 8 - len(shown) > 0
    return shown, {f"kb_zebra_{n}" for n in range(8)} - shown


def test_an_article_that_did_not_fit_into_the_answer_is_not_recorded(h: SearchHarness) -> None:
    shown, _ = _too_many_articles(h)
    assert {a["id"] for a in _identity(h)["run_details"]["articles"]} == shown


def test_only_a_shown_article_is_evidence_and_then_all_of_it(h: SearchHarness) -> None:
    shown, omitted = _too_many_articles(h)

    def refused(kb_id: str) -> list[str]:
        marker = h.ok("read_ticket", {"ticket_id": "t_clean"})["correlation_id"]
        text = f"See article {kb_id}, which names KB-770{kb_id[-1]}."
        note = {"ticket_id": "t_clean", "kind": "note", "content": {"text": text}}
        done = h.ok("write_note", {**note, "correlation_id": marker})
        entities: list[str] = done["ungrounded_entities"]
        assert (done["status"] == "REJECTED") == bool(entities)
        return entities

    left_out = min(omitted)
    assert f"KB-770{left_out[-1]}" in refused(left_out)
    for kb_id in sorted(shown):
        assert refused(kb_id) == []


def test_a_checkout_after_the_start_is_not_the_running_program(
    h: SearchHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    core_identity.core_build.cache_clear()
    build_server(h.backend)
    monkeypatch.setattr(core_identity, "_git", lambda *_: "f" * 40)
    config = h.backend.about_answer({"ticket_id": "t101"})["config_identity"]
    core_identity.core_build.cache_clear()
    assert isinstance(config, dict) and not config["core_commit"].startswith("f" * 40)
