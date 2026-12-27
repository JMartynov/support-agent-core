"""What a file is: decided by its first bytes; the name can only refuse it (H-13)."""

from __future__ import annotations

import codecs
import unicodedata
from typing import Literal

Kind = Literal["text", "zip", "gzip"]
HEAD_BYTES = 64 * 1024

#: Reason codes, each with the sentence for the engineer.
REASONS = {
    "image_needs_engineers_ok": "an image is present; it was not opened and not sent",
    "image_not_supported": "an image of a kind that is never opened or sent",
    "pdf_not_supported": "PDF files are not supported yet",
    "program_or_script": "programs and scripts are never opened",
    "office_file": "Office files are not supported",
    "archive_format": "only plain ZIP and GZ archives are supported",
    "archive_in_archive": "an archive inside an archive is not opened",
    "password_protected": "the archive is password protected",
    "link_in_archive": "a link in an archive is not followed",
    "too_many_members": "the archive has too many files",
    "broken_archive": "the archive is damaged or unusual",
    "not_text": "the content is not text",
    "encoding_not_supported": "UTF-32 text is not supported; UTF-8 and UTF-16 are",
    "empty": "the file is empty",
    "too_large": "the file is larger than the limit",
    "ticket_folder_full": "the files of this ticket on this computer reached the limit",
    "download_timeout": "the download took too long",
    "no_such_member": "the archive has no such file",
    # Only for a picture that a person wants to release (issue #261).
    "not_a_picture": "the content is no PNG, JPEG, GIF or WEBP picture",
    "broken_picture": "the picture is damaged or unusual",
    "moving_picture": "a picture that moves is not supported; ask for a still one",
    "picture_too_large": "the picture has too many bytes",
    "too_many_pixels": "the picture has too many pixels",
    "picture_changed": "the file is not the one that was released",
}


class AttachmentRefused(Exception):
    """``reason`` is a key of ``REASONS``; nothing of the file is quoted."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(REASONS[reason])


_EXTENSIONS = {
    "image_needs_engineers_ok": "png jpg jpeg jpe jfif gif webp",
    "image_not_supported": "bmp tif tiff heic heif avif ico",
    "pdf_not_supported": "pdf",
    "program_or_script": (
        "exe com scr pif msi msp msix dll sys cpl drv ocx jar jnlp war ear class apk ipa app dmg "
        "pkg deb rpm appimage iso img vhd vhdx bat cmd ps1 psm1 psd1 vb vbs vbe js mjs cjs jse ws "
        "wsf wsc wsh hta sh bash zsh csh ksh fish command py pyc pyw pyz pl pm rb php phar lua tcl "
        "groovy lnk url reg inf scf chm desktop so dylib elf bin wasm"
    ),
    "office_file": (
        "doc docx docm dot dotx dotm xls xlsx xlsm xlsb xlt xltx xltm xlam ppt pptx pptm pps ppsx "
        "odt ods odp rtf one msg pub"
    ),
    "archive_format": "7z rar tar tgz tbz tbz2 txz bz2 xz zst lz lz4 lzma cab arj z",
}
_BY_EXTENSION = {ext: reason for reason, all_ in _EXTENSIONS.items() for ext in all_.split()}
_ARCHIVES = ("zip", "gz")
_MAGIC: tuple[tuple[bytes, str], ...] = (
    (codecs.BOM_UTF32_LE, "encoding_not_supported"),  # begins like UTF-16
    (codecs.BOM_UTF32_BE, "encoding_not_supported"),
    (b"\x89PNG", "image_needs_engineers_ok"),
    (b"\xff\xd8\xff", "image_needs_engineers_ok"),
    (b"GIF8", "image_needs_engineers_ok"),
    (b"BM", "image_not_supported"),
    (b"WEBP", "image_needs_engineers_ok"),
    (b"%PDF", "pdf_not_supported"),
    (b"MZ", "program_or_script"),
    (b"\x7fELF", "program_or_script"),
    (b"#!", "program_or_script"),
    (b"\xca\xfe\xba\xbe", "program_or_script"),
    (b"\xcf\xfa\xed\xfe", "program_or_script"),
    (b"\xce\xfa\xed\xfe", "program_or_script"),
    (b"\xd0\xcf\x11\xe0", "office_file"),
    (b"{\\rtf", "office_file"),
    (b"7z\xbc\xaf", "archive_format"),
    (b"Rar!", "archive_format"),
    (b"\xfd7zXZ", "archive_format"),
    (b"BZh", "archive_format"),
    (b"\x28\xb5\x2f\xfd", "archive_format"),
    (b"MSCF", "archive_format"),
)
#: Magic numbers made of plain letters: a text may begin with them, so they count only for a file
#: that is not text.
_LETTERS = (b"BM", b"MZ", b"BZh", b"GIF8", b"Rar!", b"MSCF", b"WEBP")
_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
_CONTROL = frozenset(range(32)) - frozenset(b"\t\n\r\f\x1b\b")


def _extension(name: str) -> str:
    """The last extension as an operating system reads it: without hidden characters and without
    dots and spaces at the end."""
    shown = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cf"))
    _, dot, extension = shown.rstrip(". ").rpartition(".")
    return extension.strip().lower() if dot else ""


def refuse_name(name: str) -> None:
    """Refuse what the name alone gives away; also ``script.sh.gz``."""
    extension = _extension(name)
    if extension == "gz":
        extension = _extension(name.rstrip(". ")[:-3])
        if extension in _ARCHIVES:
            raise AttachmentRefused("archive_in_archive")
    reason = _BY_EXTENSION.get(extension)
    if reason is not None:
        raise AttachmentRefused(reason)


def refuse_member_name(name: str) -> None:
    refuse_name(name)
    if _extension(name) in _ARCHIVES:
        raise AttachmentRefused("archive_in_archive")


def encoding_of(head: bytes) -> str:
    return next((name for bom, name in _BOMS if head.startswith(bom)), "utf-8")


def _is_text(head: bytes) -> bool:
    if encoding_of(head) == "utf-16":
        return True
    strange = sum(head.count(code) for code in _CONTROL)
    return b"\0" not in head and strange * 100 <= len(head)


def _refuse_magic(head: bytes, is_text: bool) -> None:
    head = head[8:] if head.startswith(b"RIFF") else head  # the size stands before the type
    magics = [m for m in _MAGIC if not (is_text and m[0] in _LETTERS)]
    reason = next((reason for magic, reason in magics if head.startswith(magic)), None)
    if reason is not None:
        raise AttachmentRefused(reason)


def kind_of(head: bytes) -> Kind:
    """``head``: the first ``HEAD_BYTES`` of the file, or all of it."""
    if not head:
        raise AttachmentRefused("empty")
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    is_text = _is_text(head)
    _refuse_magic(head, is_text)
    if not is_text:
        raise AttachmentRefused("not_text")
    return "text"


def require_text(head: bytes) -> None:
    """For a file inside an archive."""
    if head and kind_of(head) != "text":
        raise AttachmentRefused("archive_in_archive")
