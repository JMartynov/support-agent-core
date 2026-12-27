"""Org AI Kill-Switch with hot reload (T-14 FR-14-05, EC-14-04).

``OrgKillSwitch(path)`` answers ``is_ai_enabled(tenant_id)`` from ``kill_switch.yaml``
(``default.ai_enabled`` and the per-tenant override ``tenants.<id>.ai_enabled``). The file is
re-read whenever its signature (mtime, size, inode, content hash) changes, so the next ticket
after an edit sees the new value without a restart.

Fail closed (as ``load_core_settings``): a missing, unreadable or invalid file turns AI off for
every tenant; a file without ``default.ai_enabled`` turns it off unless a tenant entry turns it on.

The environment can only switch AI **off**: when ``SAF_AI_ENABLED`` is set to anything other than
``1``/``true``/``yes``/``on`` every tenant is off; set to one of those it changes nothing.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from ..config import KillSwitch, SafConfig

log = logging.getLogger(__name__)
KILL_SWITCH_ENV = "SAF_AI_ENABLED"
_TRUE = frozenset({"1", "true", "yes", "on"})
_AI_OFF = KillSwitch(default={"ai_enabled": False})
Signature = tuple[int, int, int, str]


def parse_kill_switch(data: Mapping[str, Any]) -> KillSwitch:
    default = data.get("default") or {}
    tenants = data.get("tenants") or {}
    return KillSwitch.model_validate(
        {"default": {"ai_enabled": False, **default}, "tenants": tenants}
    )


def _load(path: Path) -> KillSwitch:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(data, Mapping):
            raise ValueError("not a mapping")
        return parse_kill_switch(data)
    except (OSError, yaml.YAMLError, ValueError, ValidationError, TypeError) as exc:
        log.error("kill-switch file unreadable, AI off for all tenants: %s", type(exc).__name__)
        return _AI_OFF


class OrgKillSwitch:
    def __init__(
        self,
        path: Path,
        env: Callable[[], Mapping[str, str]] = lambda: os.environ,
    ) -> None:
        self.path = path
        self._env = env
        self._signature: Signature | None = None
        self._value = _AI_OFF

    @classmethod
    def from_config(cls, config: SafConfig) -> OrgKillSwitch | None:
        """The switch for ``core.kill_switch_file`` (relative to ``saf.yaml``), if configured."""
        name = config.core.get("kill_switch_file")
        if not name:
            return None
        path = Path(str(name))
        return cls(path if path.is_absolute() else config.base_dir / path)

    def _stat(self) -> Signature | None:
        """mtime, size, inode and a content hash: a same-size edit within one mtime tick is
        still seen (the file is small; it is read once per ticket)."""
        try:
            st = self.path.stat()
            digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size, st.st_ino, digest

    def current(self) -> KillSwitch:
        """The file's current content (re-read when it changed)."""
        signature = self._stat()
        if signature is None:
            self._signature, self._value = None, _AI_OFF
        elif signature != self._signature:
            self._signature, self._value = signature, _load(self.path)
        return self._value

    def env_forces_off(self) -> bool:
        return env_forces_off(self._env())

    def is_ai_enabled(self, tenant_id: str) -> bool:
        if self.env_forces_off():
            return False
        return self.current().ai_enabled(tenant_id)

    def are_customer_replies_enabled(self, tenant_id: str) -> bool:
        """H-07: ``tenants.<id>.customer_replies_enabled``, and only while AI is on as well."""
        return self.is_ai_enabled(tenant_id) and self.current().customer_replies_enabled(tenant_id)

    def are_ticket_changes_enabled(self, tenant_id: str) -> bool:
        """Issue #102: ``tenants.<id>.ticket_changes_enabled``, and only while AI is on as well."""
        return self.is_ai_enabled(tenant_id) and self.current().ticket_changes_enabled(tenant_id)


def env_forces_off(environ: Mapping[str, str]) -> bool:
    """``SAF_AI_ENABLED`` set to anything but ``1/true/yes/on`` switches AI off (off-only)."""
    raw = environ.get(KILL_SWITCH_ENV)
    return raw is not None and raw.strip().lower() not in _TRUE
