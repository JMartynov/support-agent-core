"""G-07: ``search_knowledge`` says that it found nothing, and how much there was to search."""

from __future__ import annotations

from pathlib import Path

from mcp_testkit import KNOWLEDGE, Harness


def _search(h: Harness, query: str, visibility: str = "internal") -> tuple[int, str | None]:
    found = h.ok("search_knowledge", {"query": query, "visibility": visibility})
    assert bool(found["results"]) == (found["note"] is None)
    return found["articles_readable"], found["note"]


def test_nothing_found_is_said_with_the_number_of_articles(tmp_path: Path) -> None:
    h = Harness(tmp_path, [])
    readable, note = _search(h, "zebra")
    assert note == f"Nothing found. Articles that this search may read: {readable}."
    assert readable == len(KNOWLEDGE) - 2  # one for another scope, one deprecated
    assert _search(h, "zebra", "public")[0] == readable - 1


def test_an_empty_store_points_to_the_import(tmp_path: Path) -> None:
    readable, note = _search(Harness(tmp_path, [], knowledge=[]), "export")
    assert readable == 0 and note is not None and "check the import" in note


def test_a_result_has_no_note(tmp_path: Path) -> None:
    assert _search(Harness(tmp_path, []), "export hangs")[1] is None
