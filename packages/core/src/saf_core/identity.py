"""Which program, rules, settings, prompt and model led to an answer?

Two parts of an audit record, kept apart. ``config_identity``: what is the same for every run until
somebody changes something. ``run_details``: what this one run read and called. Only ids, labels,
counts and hashes. No hash of ticket text: a short text can be guessed.

A record without these parts is shown as ``NOT_RECORDED``: an older one, which stays as it is, or
one of a step that no model wrote.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import metadata
from pathlib import Path
from typing import Any, get_args

from pydantic import BaseModel
from saf_adapter_sdk import SDK_API_VERSION, AdapterCapabilities

from .llm_router.contracts import LLMResponse, Purpose
from .llm_router.prompts import StaticPrompt
from .programs import find_program
from .reliability.audit_trail import pii_kind

UNKNOWN = "unknown"
NOT_RECORDED = "not recorded"
REMOVED = "[removed]"
CONFIG_IDENTITY, RUN_DETAILS = "config_identity", "run_details"
#: Every other field of the core settings is in the hash, also one that is added later.
NOT_IN_SETTINGS_HASH: Mapping[str, str] = {
    "kill_switch": "changes while the program runs; the record says if AI was off",
    "kill_switch_file": "a path of this computer; it changes no answer",
}
MAX_CLIENT_CHARS = 40
_NOT_IN_A_CLIENT_NAME = re.compile(r"[^A-Za-z0-9 ._/()+-]+")
_PACKAGE = Path(__file__).resolve().parent


def digest(value: object) -> str:
    """The same for the same content: the order of keys does not matter, that of a list does."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def settings_hash(settings: BaseModel) -> str:
    values = settings.model_dump(mode="json")
    names = [name for name in type(settings).model_fields if name not in NOT_IN_SETTINGS_HASH]
    return digest({name: values[name] for name in names})


def prompt_hash(static: StaticPrompt) -> str:
    return digest({purpose: static.blocks(purpose) for purpose in get_args(Purpose)})


def article_hash(title: str, body: str) -> str:
    """The same value as ``knowledge_chunks.source_hash``."""
    return hashlib.sha256(f"{title}\n{body}".encode()).hexdigest()


def articles(shown: Mapping[str, str]) -> list[dict[str, str]]:
    """``shown``: article id -> ``article_hash``."""
    return [{"id": kb_id, "text_hash": shown[kb_id]} for kb_id in sorted(shown)]


def ticket_hash(ticket_id: str, version: str | None) -> str:
    return digest([ticket_id, version])


# ------------------------------------------------------------------ program


@dataclass(frozen=True)
class Build:
    version: str
    #: ``+dirty``: with changes that are in no commit.
    commit: str


@lru_cache(maxsize=1)
def core_build() -> Build:
    """Read once: a later checkout does not change the program that already runs."""
    try:
        version = metadata.version("saf-core")
    except metadata.PackageNotFoundError:
        version = UNKNOWN
    commit = _checkout_commit(_PACKAGE, _PACKAGE.parents[2]) or _installed_commit("saf-core")
    return Build(version, commit or UNKNOWN)


def _git(folder: Path, *args: str) -> str | None:
    git = find_program("git")
    if git is None:
        return None
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    options = ("--no-optional-locks", "-c", "core.fsmonitor=false")
    try:
        done = subprocess.run(  # noqa: S603 - fixed git sub-commands, no input from outside
            [git, *options, "-C", str(folder), *args],
            stdin=subprocess.DEVNULL,  # the MCP server's stdin is the connection to its client
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
            env=env,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _checkout_commit(package: Path, watched: Path | None = None) -> str | None:
    """``watched``: a change in this folder (default: the repository) makes the commit ``+dirty``.
    Only if git tracks this very file: a program that is installed inside the repository of
    somebody else must not report the commit of that repository."""
    if _git(package, "ls-files", "--error-unmatch", "__init__.py") is None:
        return None
    head = _git(package, "rev-parse", "HEAD")
    changes = _git(package, "status", "--porcelain", "--", str(watched or ":/"))
    if not head or changes is None:
        return None
    return head + ("+dirty" if changes else "")


def _installed_commit(distribution: str) -> str | None:
    """PEP 610: written by the installer for a package that comes from a git repository."""
    try:
        text = metadata.distribution(distribution).read_text("direct_url.json")
        commit = json.loads(text or "{}").get("vcs_info", {}).get("commit_id")
    except (metadata.PackageNotFoundError, OSError, ValueError, AttributeError):
        return None
    return str(commit) if re.fullmatch(r"[0-9a-f]{7,64}", str(commit)) else None


# ------------------------------------------------------------------ connector


def _distribution_of(module: str) -> metadata.Distribution | None:
    """Two connectors may share the first part of their name (``acme.one``, ``acme.two``): the one
    with most in common counts, and none if two have the same."""
    parts = module.split(".")
    best = 0
    found: list[metadata.Distribution] = []
    for point in metadata.entry_points(group="saf.adapters"):
        common = len(os.path.commonprefix([parts, point.module.split(".")]))
        if point.dist is None or common == 0 or common < best:
            continue
        found = [point.dist] if common > best else [*found, point.dist]
        best = common
    return found[0] if len({dist.name for dist in found}) == 1 else None


@lru_cache(maxsize=16)
def _connector_build(module: str) -> tuple[str, Build]:
    """Name and build of the connector with this module. Nothing here knows which connectors
    exist: they are found by their entry point. Read once, like ``core_build``."""
    package = module.partition(".")[0]
    dist = _distribution_of(module)
    file = getattr(sys.modules.get(package), "__file__", None)
    commit = _checkout_commit(Path(file).resolve().parent) if file else None
    if dist is None:
        return label(package), Build(UNKNOWN, commit or UNKNOWN)
    commit = commit or _installed_commit(dist.name) or UNKNOWN
    return label(dist.name), Build(label(dist.version), commit)


class ConnectorIdentity:
    """Which connector, and which program inside the helpdesk, led to an answer?

    The version of the second one is the one that the connector named last; a connector may ask only
    once. It is text from outside: cleaned, cut, and checked for addresses and keys.
    """

    def __init__(self, adapter: object) -> None:
        self._name, self._build = _connector_build(type(adapter).__module__)
        self._plugin = NOT_RECORDED
        self._settings = NOT_RECORDED

    def noted(self, caps: AdapterCapabilities) -> AdapterCapabilities:
        plugin = caps.helpdesk_plugin_version
        self._plugin = client_label(plugin) if plugin else NOT_RECORDED
        self._settings = caps.settings_sha256 or NOT_RECORDED
        return caps

    def as_dict(self) -> dict[str, object]:
        return {
            "adapter_api_version": SDK_API_VERSION,
            "connector_name": self._name,
            "connector_version": self._build.version,
            "connector_commit": self._build.commit,
            "connector_settings": self._settings,
            "helpdesk_plugin_version": self._plugin,
        }


# ------------------------------------------------------------------ names from outside


def label(name: str) -> str:
    """A name from our own configuration. The audit trail refuses what looks like an address or a
    key, and a refused record would fail the run; such a name is still recognised by its hash."""
    if not name:
        return UNKNOWN
    return name if pii_kind(name) is None else f"sha256:{digest(name)[:16]}"


def client_label(text: object) -> str:
    """What a chat client says about itself: any text. Checked before it is cut, or half an address
    would be left."""
    raw = str(text or "")[:1000]
    if pii_kind(raw) is not None:
        return REMOVED
    clean = " ".join(_NOT_IN_A_CLIENT_NAME.sub("_", raw).split())[:MAX_CLIENT_CHARS].strip()
    if pii_kind(clean) is not None:
        return REMOVED
    return clean or UNKNOWN


# ------------------------------------------------------------------ the two parts


def configured_models(llm: object | None) -> list[dict[str, str]]:
    """The models that may be asked, in this order. A router names those of each tier."""
    if llm is None:
        return []
    named = getattr(llm, "configured_models", None)
    if named is None:
        named = [("", getattr(llm, "provider", ""), getattr(llm, "model_id", ""), "")]
    else:
        named = named()
    found = []
    for tier, provider, model, region in named:
        one = {"provider": label(provider), "model": label(model), "region": label(region)}
        found.append({"tier": tier, **one} if tier else one)
    return found


def config_identity(
    settings: BaseModel, rules: object, prompt: str, models: Sequence[Mapping[str, str]]
) -> dict[str, object]:
    build = core_build()
    return {
        "core_version": build.version,
        "core_commit": build.commit,
        "rules_hash": digest(rules),
        "settings_hash": settings_hash(settings),
        "prompt_hash": prompt,
        "models": [dict(model) for model in models],
    }


@dataclass
class ModelCalls:
    """What one run asked the models, in this order."""

    calls: list[dict[str, object]] = field(default_factory=list)
    #: Requests that were sent and gave no answer, also of a run in which every model failed.
    failed_attempts: int = 0

    def add(self, purpose: str, response: LLMResponse) -> None:
        self.failed_attempts += response.failed_attempts
        self.calls.append(
            {
                "purpose": purpose,
                "provider": label(response.provider),
                "model": label(response.model_id),
                "region": label(response.region),
                "pricing_version": response.pricing_version and label(response.pricing_version),
                "fallback": response.fallback_used,
            }
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "model_calls": self.calls,
            "fallback_used": any(call["fallback"] for call in self.calls),
            "failed_attempts": self.failed_attempts,
        }


def recorded(record: Mapping[str, Any]) -> dict[str, object]:
    """Both parts of a stored record, or ``NOT_RECORDED`` for each part it does not have."""
    parts: Iterable[str] = (CONFIG_IDENTITY, RUN_DETAILS)
    return {part: record.get(part) or NOT_RECORDED for part in parts}
