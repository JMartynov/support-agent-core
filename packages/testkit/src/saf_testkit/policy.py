"""Guard 1b: no machine-level Claude Code policy may shape the sessions.

Managed settings rank above everything the harness passes on the command line (model, permission
mode, tools, MCP servers, environment, hooks), so the suite refuses to start when one exists.
Locations, from the official "Deploy managed settings" page
(https://code.claude.com/docs/en/managed-settings, section "Where each mechanism stores the
policy", read 2026-12-22):

* File-based: ``managed-settings.json``, an optional ``managed-settings.d/`` directory and
  ``managed-mcp.json`` in ``/Library/Application Support/ClaudeCode/`` (macOS),
  ``/etc/claude-code/`` (Linux and WSL) and ``C:\\Program Files\\ClaudeCode\\`` (Windows).
* macOS configuration profile: the ``com.anthropic.claudecode`` managed preferences domain.
  The docs name the domain only; the files checked are where macOS stores managed preferences
  (``/Library/Managed Preferences/[<user>/]com.anthropic.claudecode.plist``).
* Windows registry: the ``Settings`` value under ``HKLM\\SOFTWARE\\Policies\\ClaudeCode`` and the
  user-writable fallback under ``HKCU\\SOFTWARE\\Policies\\ClaudeCode``.

Not covered (documented limits): server-managed settings, which Claude Code fetches from the
claude.ai admin console or a gateway for eligible Team/Enterprise sign-ins and which leave no
file before the session starts; and, on WSL, the Windows policy that ``wslInheritsWindowsSettings``
can pull in. The stream guards (init: apiKeySource, model, permission mode, exact tool list;
every rate_limit_event) still apply to such sessions.
"""

from __future__ import annotations

import getpass
import sys
from collections.abc import Callable, Iterable
from pathlib import Path, PurePath

from .environment import BillingGuardError

DOCS = "https://code.claude.com/docs/en/managed-settings"
FILES = ("managed-settings.json", "managed-settings.d", "managed-mcp.json")
SYSTEM_DIRS = {
    "darwin": "/Library/Application Support/ClaudeCode",
    "linux": "/etc/claude-code",
    "win32": "C:/Program Files/ClaudeCode",
}
PLIST = "com.anthropic.claudecode.plist"
MANAGED_PREFERENCES = "/Library/Managed Preferences"
REGISTRY_KEY = r"SOFTWARE\Policies\ClaudeCode"
REGISTRY_HIVES = ("HKLM", "HKCU")

#: (hive, key) -> whether the key exists
RegistryProbe = Callable[[str, str], bool]


def policy_paths(platform: str, user: str = "") -> list[PurePath]:
    """Every file or directory that would hold a machine-level policy on ``platform``."""
    base = SYSTEM_DIRS.get("linux" if platform.startswith("linux") else platform)
    paths: list[PurePath] = [PurePath(base, name) for name in FILES] if base else []
    if platform == "darwin":
        paths.append(PurePath(MANAGED_PREFERENCES, PLIST))
        if user:
            paths.append(PurePath(MANAGED_PREFERENCES, user, PLIST))
    return paths


def _registry_key_exists(hive: str, key: str) -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    root = winreg.HKEY_LOCAL_MACHINE if hive == "HKLM" else winreg.HKEY_CURRENT_USER
    try:
        with winreg.OpenKey(root, key):
            return True
    except FileNotFoundError:
        return False
    except OSError:
        return True  # present but not readable: fail closed


def _exists(path: PurePath) -> bool:
    try:
        return Path(path).exists()
    except OSError:
        return True  # cannot tell: fail closed


def found_policies(
    platform: str = sys.platform,
    user: str | None = None,
    exists: Callable[[PurePath], bool] = _exists,
    registry: RegistryProbe = _registry_key_exists,
) -> list[str]:
    """The machine-level policy sources present (paths and registry keys, no contents)."""
    found = [str(p) for p in policy_paths(platform, user or _user()) if exists(p)]
    if platform == "win32":
        found += [f"{h}\\{REGISTRY_KEY}" for h in REGISTRY_HIVES if registry(h, REGISTRY_KEY)]
    return found


def _user() -> str:
    try:
        return getpass.getuser()
    except (OSError, KeyError):
        return ""


def check_machine_policy(found: Iterable[str] | None = None) -> None:
    """Refuse to run while a managed settings file, profile or policy registry key exists."""
    present = list(found_policies() if found is None else found)
    if present:
        raise BillingGuardError(
            "refusing to run: Claude Code managed settings are present on this machine "
            f"({', '.join(present)}); they would override the harness's model, permission, tool "
            f"and MCP settings. Run the suite on a machine without them (see {DOCS})."
        )
