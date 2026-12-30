"""Which Python files read a data file or a text, by the names in their strings."""

from __future__ import annotations

from collections.abc import Mapping
from fnmatch import fnmatch
from pathlib import Path

from .source import Source


def _folders(file: Path, changed: Path) -> set[str]:
    """The folders that lead to the changed file from the lowest folder above both."""
    above = next((folder for folder in file.parents if changed.is_relative_to(folder)), None)
    return set(changed.parent.relative_to(above).parts if above else changed.parent.parts[-1:])


def _has_pattern(folders: set[str], parts: set[str], name: str) -> bool:
    """A pattern such as ``*.md``, together with one of the folders if there are any. Signs alone,
    such as ``*``, are ordinary text in most strings: they count only with a folder."""
    if folders and not folders & parts:
        return False
    patterns = (part for part in parts if "*" in part and part != "**")
    return any(fnmatch(name, p) for p in patterns if folders or any(map(str.isalnum, p)))


def _names(file: Path, source: Source, changed: Path, text: bool) -> bool:
    parts = source.paths if text else source.segments
    if changed.name in parts:
        return True
    folders = _folders(file, changed)
    if source.lists or not text:
        return _reads_folder(folders, parts, changed.name)
    return _has_pattern(folders, parts, changed.name)


def _reads_folder(folders: set[str], parts: set[str], name: str) -> bool:
    named = bool(folders) and folders <= parts
    return named or _has_pattern(folders, parts, name)


def naming(sources: Mapping[Path, Source], changed: Path, text: bool) -> list[Path]:
    """The files that name this file, or the folders that lead to it. For a ``text`` the folders
    alone are not enough: the file must also list them or have a pattern for the name, and a
    sentence with a hint to a document does not count."""
    return [file for file, source in sources.items() if _names(file, source, changed, text)]
