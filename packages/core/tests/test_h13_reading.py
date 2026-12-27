"""H-13: what the chat gets to see of a file, and how much of it was read."""

from __future__ import annotations

import asyncio
import gzip
import time
import tracemalloc
from pathlib import Path

import pytest
from h13_testkit import CAUSE, LOG, bomb, patched_size, report, saved, small, zipped
from saf_adapter_sdk import AdapterConfigError
from saf_core.attachments import AttachmentRefused, KnownProblem, Query, load_known_problems

REFUSED = KnownProblem(
    id="refused", meaning="Nothing listens.", all_of=("connection REFUSED", "cannot open")
)
BINARY = b"\0" * 50
OTHER = KnownProblem(id="other", meaning="Other.", all_of=("Connection refused", "not there"))


def test_the_cause_is_found_with_its_line(tmp_path: Path) -> None:
    result = report(asyncio.run(saved(tmp_path, LOG)), known=[REFUSED, OTHER])
    assert [p.problem.id for p in result.problems] == ["refused"]
    assert result.problems[0].places == ((None, 42), (None, 41))
    errors = {f.line: (f.text, f.count) for f in result.lines if f.line > 5}
    assert errors == {
        41: ("10:01:00 ERROR cannot open connection 17", 2),  # and the one in line 43
        42: (f"Caused by: {CAUSE}", 1),
    }
    assert [f.line for f in result.lines[:5]] == [1, 2, 3, 4, 5]
    assert result.coverage.everything and result.coverage.lines == 44


def test_a_clean_log_has_no_cause(tmp_path: Path) -> None:
    result = report(asyncio.run(saved(tmp_path, "INFO start\nINFO stop\n")), known=[REFUSED])
    assert result.problems == () and result.matches == 0
    assert result.coverage.everything and result.coverage.lines == 2


def test_search_shows_the_lines_around(tmp_path: Path) -> None:
    stored = asyncio.run(saved(tmp_path, LOG))
    result = report(stored, Query(find="caused BY"))
    assert [f.line for f in result.lines] == [39, 40, 41, 42, 43, 44]
    assert result.matches == 1 and not result.more
    many = report(stored, Query(find="tick"))
    assert many.matches == 38 and len(many.lines) == 43 and not many.more
    later = report(stored, Query(find="ERROR", from_line=42))
    assert [f.line for f in later.lines] == [42, 43, 44]


def test_a_piece_from_a_line_on(tmp_path: Path) -> None:
    stored = asyncio.run(saved(tmp_path, "\n".join(f"line {n}" for n in range(1, 200))))
    result = report(stored, Query(from_line=50))
    assert [f.line for f in result.lines] == list(range(50, 110))
    assert result.more and result.matches == 0


def test_a_search_sees_the_text_as_it_is_shown(tmp_path: Path) -> None:
    text = "pass" + "word=FAKE_abcdef\nopen db1.example.com\nmail jane.doe@example.test"
    stored = asyncio.run(saved(tmp_path, text))
    assert report(stored, Query(find="FAKE")).matches == 0
    for shown in ("db1.example", "jane.doe@"):
        assert report(stored, Query(find=shown)).matches == 1
    assert report(stored, Query(find="FAKE"), hide_passwords=False).matches == 1


def test_the_search_text_is_no_pattern(tmp_path: Path) -> None:
    stored = asyncio.run(saved(tmp_path, "aaa\n(a+)+$\n"))
    assert report(stored, Query(find="(a+)+$")).matches == 1
    assert report(stored, Query(find="a.a")).matches == 0


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_encodings_and_line_ends(tmp_path: Path, encoding: str) -> None:
    stored = asyncio.run(saved(tmp_path, "eins\r\nzwei \u00fc\r\n".encode(encoding)))
    result = report(stored, Query(find="\u00fc"))
    assert [f.text for f in result.lines] == ["eins", "zwei \u00fc"]


def test_gzip_is_read(tmp_path: Path) -> None:
    result = report(asyncio.run(saved(tmp_path, gzip.compress(LOG.encode()))), known=[REFUSED])
    assert result.problems and result.coverage.everything


# ------------------------------------------------------------------ archives and coverage


def test_all_readable_files_of_an_archive(tmp_path: Path) -> None:
    content: dict[str, bytes | str] = {
        "a.log": "INFO a",
        "b.log": LOG,
        "c.bin.log": b"\0" * 50,
        "d.png": "x",
    }
    stored = asyncio.run(saved(tmp_path, zipped(content)))
    result = report(stored, known=[REFUSED])
    assert result.problems[0].places == ((2, 42), (2, 41))
    coverage = result.coverage
    assert (coverage.members_read, coverage.members_total) == (2, 4)
    assert not coverage.everything and coverage.stopped_by is None
    one = report(stored, Query(member=2))
    assert one.coverage.everything and {f.member for f in one.lines} == {2}


@pytest.mark.parametrize(
    ("member", "reason"),
    [(3, "not_text"), (4, "image_needs_engineers_ok"), (5, "no_such_member")],
)
def test_a_member_that_cannot_be_read_is_refused(tmp_path: Path, member: int, reason: str) -> None:
    content: dict[str, bytes | str] = {
        "a.log": "x",
        "b.log": LOG,
        "c.log": b"\0" * 50,
        "d.png": "x",
    }
    stored = asyncio.run(saved(tmp_path, zipped(content)))
    with pytest.raises(AttachmentRefused) as caught:
        report(stored, Query(member=member))
    assert caught.value.reason == reason


def test_an_archive_hidden_behind_a_text_name_is_not_opened(tmp_path: Path) -> None:
    stored = asyncio.run(saved(tmp_path, zipped({"a.log": zipped({"b.log": LOG})})))
    with pytest.raises(AttachmentRefused) as caught:
        report(stored, Query(member=1))
    assert caught.value.reason == "archive_in_archive"


def test_a_bomb_stops_at_the_limit_with_little_memory(tmp_path: Path) -> None:
    stored = asyncio.run(saved(tmp_path, bomb(120)))
    tracemalloc.start()
    result = report(stored, limits=small(unpacked_bytes=5_000_000), monotonic=lambda: 0.0)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert result.coverage.stopped_by == "size_limit" and not result.coverage.everything
    assert result.coverage.lines < 5_000_000 // 16
    assert peak < 3_000_000


def test_many_empty_gzip_parts_do_not_hold_the_reader(tmp_path: Path) -> None:
    empty = gzip.compress(b"")
    stored = asyncio.run(saved(tmp_path, gzip.compress(b"one\n") + empty * 900))
    assert report(stored).coverage.lines == 1
    parts = gzip.compress(b"one\n") + empty * 50 + gzip.compress(b"two\n")
    assert report(asyncio.run(saved(tmp_path, parts))).coverage.lines == 2
    started = time.perf_counter()
    stored = asyncio.run(saved(tmp_path, gzip.compress(b"one\n") + empty * 400_000))
    with pytest.raises(AttachmentRefused):
        report(stored)
    assert time.perf_counter() - started < 10


def test_a_damaged_gzip_is_refused(tmp_path: Path) -> None:
    whole = gzip.compress(LOG.encode() * 50)
    for damaged in (whole[:-20], whole[:-6] + b"\0" * 6):
        stored = asyncio.run(saved(tmp_path, damaged))
        with pytest.raises(AttachmentRefused) as caught:
            report(stored)
        assert caught.value.reason == "broken_archive"


def test_a_wrong_size_in_the_header_does_not_help(tmp_path: Path) -> None:
    lying = patched_size(zipped({"a.log": "x\n" * 5000}), 10)
    stored = asyncio.run(saved(tmp_path, lying))
    with pytest.raises(AttachmentRefused):
        report(stored, Query(member=1))


def test_the_size_limit_counts_over_all_members(tmp_path: Path) -> None:
    content = {f"{n}.log": "x\n" * 5000 for n in range(5)}
    stored = asyncio.run(saved(tmp_path, zipped(content)))
    coverage = report(stored, limits=small(unpacked_bytes=25_000)).coverage
    assert coverage.stopped_by == "size_limit"
    assert (coverage.members_read, coverage.members_total) == (2, 5)
    exact = report(stored, limits=small(unpacked_bytes=50_000)).coverage
    assert exact.everything


def test_reading_has_a_time_limit(tmp_path: Path) -> None:
    ticks = iter(range(0, 10_000, 15))
    stored = asyncio.run(saved(tmp_path, "x\n" * 200_000))
    coverage = report(stored, monotonic=lambda: float(next(ticks))).coverage
    assert coverage.stopped_by == "time_limit" and not coverage.everything


def test_a_very_long_line_is_cut_and_reported(tmp_path: Path) -> None:
    text = "a " * 9_994 + "jane.doe@example.test" + "x" * 300_000 + "\nERROR next"
    result = report(asyncio.run(saved(tmp_path, text)))
    assert result.coverage.cut_lines == 1 and not result.coverage.everything
    assert result.coverage.lines == 2
    assert result.lines[-1].text == "ERROR next"
    found = report(asyncio.run(saved(tmp_path, text)), Query(find="jane"))
    assert found.matches == 0  # the word at the cut is dropped, not shown in half


def test_undecodable_characters_are_a_gap(tmp_path: Path) -> None:
    for broken in (
        b"INFO \xff\xfe x\nERROR y\n",
        b"INFO ok\nERROR y \xc3",
        "ab".encode("utf-16")[:-1],
    ):
        coverage = report(asyncio.run(saved(tmp_path, broken))).coverage
        assert coverage.undecodable > 0 and not coverage.everything


def test_a_folder_with_content_is_listed(tmp_path: Path) -> None:
    stored = asyncio.run(saved(tmp_path, zipped({"x/": "ERROR hidden", "y/": "", "a.log": "INFO"})))
    coverage = report(stored).coverage
    assert coverage.members_total == 2


@pytest.mark.parametrize(
    "line",
    ["ts=1 level=error msg=x", '{"level": "error"}', '{"s":"E", "c":"NETWORK"}', "[error] x"],
)
def test_error_lines_of_other_formats(tmp_path: Path, line: str) -> None:
    text = "INFO\n" * 9 + line
    assert report(asyncio.run(saved(tmp_path, text))).lines[-1].text == line


# ------------------------------------------------------------------ configuration


def test_known_problems_are_loaded_and_checked(tmp_path: Path) -> None:
    path = tmp_path / "known.yaml"
    good = "problems:\n  - {id: a, meaning: M, all_of: [some text]}\n"
    path.write_text(good, encoding="utf-8")
    assert load_known_problems(path)[0].all_of == ("some text",)
    assert load_known_problems(path)[0].status == "proposed"  # never confirmed by omission
    for bad in (
        good + "  - {id: a, meaning: N, all_of: [other text]}\n",
        good.replace("some text", "abc"),
        good.replace("[some text]", "[]"),
        good.replace("meaning", "sense"),
        "problems: [",
        "#" * 300_000,
    ):
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(AdapterConfigError):
            load_known_problems(path)
    with pytest.raises(AdapterConfigError):
        load_known_problems(tmp_path / "missing.yaml")
