"""What is stored, under which name, and what is refused."""

from __future__ import annotations

import asyncio
import gzip
import os
import struct
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from h13_testkit import LOG, REF, bomb, chunks, patched_size, saved, small, store, zipped
from saf_core.attachments import AttachmentRefused, FileRef, refuse_name
from saf_core.attachments.archives import members
from saf_core.attachments.kinds import REASONS
from saf_core.attachments.limits import DEFAULT_LIMITS
from saf_core.attachments.store import DAY

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 50


def left_over(tmp_path: Path) -> list[str]:
    return [p.name for p in tmp_path.rglob("*") if p.is_file()]


def refusal(tmp_path: Path, content: bytes, **limits: float) -> str:
    with pytest.raises(AttachmentRefused) as caught:
        asyncio.run(saved(tmp_path, content, limits=small(**limits)))
    assert left_over(tmp_path) == []
    return caught.value.reason


def test_a_log_is_stored_under_a_hashed_name(tmp_path: Path) -> None:
    ref = FileRef("tenant_test", "../../t", "..\\CON")
    stored = asyncio.run(store(tmp_path).save(ref, chunks(LOG.encode())))
    assert stored.path.read_bytes() == LOG.encode()
    assert stored.kind == "text" and stored.size == len(LOG)
    assert stored.path.parent.parent == tmp_path / "files"
    assert stored.path.stem == ref.name and len(ref.name) == 32


def test_two_tickets_never_share_a_file(tmp_path: Path) -> None:
    asyncio.run(saved(tmp_path, LOG))
    for other in (
        FileRef("tenant_test", "t_2", "9001"),
        FileRef("tenant_two", "t_1", "9001"),
        FileRef("tenant_test", "t_1", "9002"),
        FileRef("tenant_test", "t_19", "001"),
    ):
        assert store(tmp_path).get(other) is None
        assert (other.folder, other.name) != (REF.folder, REF.name)
    assert store(tmp_path).get(REF) is not None


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"", "empty"),
        (PNG, "image_needs_engineers_ok"),
        (b"\xff\xd8\xff\xe0" + b"\0" * 20, "image_needs_engineers_ok"),
        (b"%PDF-1.7 text", "pdf_not_supported"),
        (b"MZ\x90\0" + b"\0" * 60, "program_or_script"),
        (b"\x7fELF" + b"\0" * 60, "program_or_script"),
        (b"#!/bin/sh\necho hi\n", "program_or_script"),
        (b"\xd0\xcf\x11\xe0" + b"\0" * 60, "office_file"),
        (b"7z\xbc\xaf\x27\x1c" + b"\0" * 60, "archive_format"),
        (b"log.txt" + b"\0" * 600, "not_text"),
        (b"one zero byte\0 in a long text " + b"x" * 600, "not_text"),
        (b"PK\x03\x04 and nothing else", "broken_archive"),
        (gzip.compress(LOG.encode())[:12], "broken_archive"),
        (zipped({"a.log": LOG})[:-30], "broken_archive"),
        (zipped({"a.log": LOG}) + b"more", "broken_archive"),
    ],
)
def test_the_content_decides(tmp_path: Path, content: bytes, reason: str) -> None:
    assert refusal(tmp_path, content) == reason


def test_text_that_begins_like_a_program_is_text(tmp_path: Path) -> None:
    assert asyncio.run(saved(tmp_path, "MZ-17 started\nBM done\n")).kind == "text"


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("shot.PNG", "image_needs_engineers_ok"),
        ("report.pdf", "pdf_not_supported"),
        ("setup.exe", "program_or_script"),
        ("log.txt.exe. ", "program_or_script"),
        ("log\u202etxt.\u200bbat", "program_or_script"),
        ("run.sh.gz", "program_or_script"),
        ("table.xlsx", "office_file"),
        ("logs.tar.gz", "archive_format"),
        ("logs.zip.gz", "archive_in_archive"),
    ],
)
def test_the_name_can_only_refuse(name: str, reason: str) -> None:
    with pytest.raises(AttachmentRefused) as caught:
        refuse_name(name)
    assert caught.value.reason == reason


@pytest.mark.parametrize("name", ["log.txt", "global.log", "log", "a.json", "logs.zip", "x.log.gz"])
def test_usual_names_pass(name: str) -> None:
    refuse_name(name)


def test_every_reason_has_a_sentence() -> None:
    for reason, sentence in REASONS.items():
        assert AttachmentRefused(reason).args == (sentence,)


# ------------------------------------------------------------------ limits


def test_a_huge_file_is_stopped_while_it_arrives(tmp_path: Path) -> None:
    taken = 0

    async def long() -> AsyncIterator[bytes]:  # it ends, so that a missing limit fails the test
        nonlocal taken
        for _ in range(200):
            taken += 1000
            yield b"x" * 1000

    async def run() -> None:
        await store(tmp_path, limits=small(download_bytes=50_000)).save(REF, long())

    with pytest.raises(AttachmentRefused) as caught:
        asyncio.run(run())
    assert caught.value.reason == "too_large"
    assert taken == 51_000
    assert left_over(tmp_path) == []


def test_a_slow_download_is_stopped(tmp_path: Path) -> None:
    async def slow() -> AsyncIterator[bytes]:
        yield b"a"
        await asyncio.sleep(30)
        yield b"b"

    with pytest.raises(AttachmentRefused) as caught:
        asyncio.run(store(tmp_path, limits=small(download_sec=0.05)).save(REF, slow()))
    assert caught.value.reason == "download_timeout"
    assert left_over(tmp_path) == []


def test_all_files_of_a_ticket_have_a_limit(tmp_path: Path) -> None:
    files = store(tmp_path, limits=small(ticket_bytes=len(LOG) + 10))
    asyncio.run(files.save(REF, chunks(LOG.encode())))
    asyncio.run(files.save(REF, chunks(LOG.encode())))  # the same file again takes no more room
    with pytest.raises(AttachmentRefused) as caught:
        asyncio.run(files.save(FileRef("tenant_test", "t_1", "2"), chunks(LOG.encode())))
    assert caught.value.reason == "ticket_folder_full"


def test_an_error_while_downloading_leaves_nothing(tmp_path: Path) -> None:
    async def failing() -> AsyncIterator[bytes]:
        yield b"a"
        raise ConnectionError

    with pytest.raises(ConnectionError):
        asyncio.run(store(tmp_path).save(REF, failing()))
    assert left_over(tmp_path) == []


# ------------------------------------------------------------------ archives


def test_contents_of_a_zip_and_what_cannot_be_read(tmp_path: Path) -> None:
    link = zipfile.ZipInfo("link.log")
    link.external_attr = 0o120777 << 16
    content = {
        "logs/a.log": LOG,
        "../../evil.log": "x",
        "C:\\CON": "x",
        "run.ps1": "x",
        "shot.png": "x",
        "inner.zip": "x",
        "inner.log.gz": "x",
    }
    path = tmp_path / "x.zip"
    path.write_bytes(zipped(content))
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(link, "/etc/passwd")
        archive.writestr("many.log", LOG, compress_type=zipfile.ZIP_LZMA)
        archive.writestr("folder/", "")
    stored = asyncio.run(saved(tmp_path, path.read_bytes()))
    found = members(stored.path, "zip", DEFAULT_LIMITS)
    assert [m.reason for m in found] == [
        None,
        None,
        None,
        "program_or_script",
        "image_needs_engineers_ok",
        "archive_in_archive",
        "archive_in_archive",
        "link_in_archive",
        "archive_format",
    ]
    assert [m.number for m in found] == list(range(1, 10))
    written = [p for p in tmp_path.rglob("*") if p.is_file() and p != path]
    assert written == [stored.path]  # nothing was unpacked


def test_encrypted_and_oversized_members_are_marked(tmp_path: Path) -> None:
    archive = zipped({"a.log": LOG})
    at = archive.index(b"PK\x01\x02") + 8
    encrypted = archive[:at] + struct.pack("<H", 1) + archive[at + 2 :]
    path = tmp_path / "x"
    path.write_bytes(encrypted)
    assert members(path, "zip", DEFAULT_LIMITS)[0].reason == "password_protected"
    path.write_bytes(patched_size(archive, 2**31))
    assert members(path, "zip", DEFAULT_LIMITS)[0].reason == "too_large"


def test_an_archive_with_many_files_is_refused(tmp_path: Path) -> None:
    many = zipped({f"{n}.log": "x" for n in range(201)})
    assert refusal(tmp_path, many) == "too_many_members"


def test_a_wrong_count_does_not_help(tmp_path: Path) -> None:
    many = zipped({f"{n}.log": "x" for n in range(201)})
    lying = many[:-12] + struct.pack("<H", 1) + many[-10:]
    assert refusal(tmp_path, lying) == "too_many_members"


def test_the_contents_table_is_checked_before_it_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*_: object) -> None:
        raise AssertionError("the table was read")

    monkeypatch.setattr(zipfile, "ZipFile", never)
    assert refusal(tmp_path, _table(50), contents_table_bytes=1000) == "too_many_members"


def _table(count: int) -> bytes:
    end = struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, count, count, count * 46, 4, 0)
    return b"PK\x03\x04" + b"\0" * (count * 46) + end


def test_zip64_is_refused(tmp_path: Path) -> None:
    end = _table(1)[-22:]
    locator = b"PK\x06\x07" + b"\0" * 16
    assert refusal(tmp_path, b"PK\x03\x04" + b"\0" * 60 + locator + end) == "archive_format"


def test_a_bomb_is_small_on_disk(tmp_path: Path) -> None:
    stored = asyncio.run(saved(tmp_path, bomb(60)))
    assert stored.kind == "gzip"
    assert sum(p.stat().st_size for p in tmp_path.rglob("*") if p.is_file()) < 1_000_000


# ------------------------------------------------------------------ deletion


def test_files_are_deleted_after_the_set_time(tmp_path: Path) -> None:
    stored = asyncio.run(saved(tmp_path, LOG))
    later = stored.downloaded_at + 7 * DAY
    assert store(tmp_path, clock=lambda: later - 60).sweep() == 0
    assert store(tmp_path, clock=lambda: later - 60).get(REF) is not None
    assert len(left_over(tmp_path)) == 1
    assert store(tmp_path, clock=lambda: later + 1).get(REF) is None  # also without a sweep
    assert left_over(tmp_path) == []


def test_sweep_deletes_old_and_partial_files_only(tmp_path: Path) -> None:
    files = store(tmp_path)
    stored = asyncio.run(saved(tmp_path, LOG))
    part = stored.path.with_name(f"{REF.name}.{'0' * 32}.part")
    part.write_text("x")
    foreign = stored.path.with_name("notes.txt")
    foreign.write_text("x")
    assert files.sweep() == 0 and part.exists()  # may belong to a running download
    os.utime(part, (1, 1))
    assert files.sweep() == 0 and not part.exists()
    os.utime(stored.path, (1, 1))
    os.utime(foreign, (1, 1))
    assert files.sweep() == 1
    assert left_over(tmp_path) == ["notes.txt"]


def test_the_files_of_one_ticket_or_all_can_be_deleted(tmp_path: Path) -> None:
    files = store(tmp_path)
    other = FileRef("tenant_test", "t_2", "9001")
    asyncio.run(files.save(REF, chunks(b"a")))
    asyncio.run(files.save(other, chunks(b"b")))
    assert files.delete_ticket("tenant_test", "t_1") == 1
    assert files.get(REF) is None and files.get(other) is not None
    assert files.delete_all() == 1
    assert left_over(tmp_path) == []
    assert files.delete_ticket("tenant_test", "t_1") == 0
