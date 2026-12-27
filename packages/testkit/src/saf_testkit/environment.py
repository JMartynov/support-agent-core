"""Guards 1 and 2 of billing.py: the environment and the model, checked before any session.

The parent environment may hold no ``ANTHROPIC_*`` variable (except the official base URL) and no
``CLAUDE_CODE_*`` variable outside a short list of harmless ones the Claude apps set for their own
children. The Claude Code child never inherits the parent environment: it gets an allowlist.
Only variable names are ever reported, never values.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from urllib.parse import urlsplit


class BillingGuardError(Exception):
    """The suite must not start (or continue): it could cost more than the subscription."""


TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN"  # noqa: S105 - a variable name
BASE_URL_VAR = "ANTHROPIC_BASE_URL"
OFFICIAL_BASE_URL = "https://api.anthropic.com"
#: Variables the Claude desktop app and Claude Code set for their own child processes. None of
#: them chooses a provider, a credential or a route to the model; they are dropped, not passed on.
SCRUBBED_VARS = frozenset(
    {
        "CLAUDE_CODE_ACCOUNT_UUID",
        "CLAUDE_CODE_CHILD_NOTES_DIR",
        "CLAUDE_CODE_CHILD_SESSION",
        "CLAUDE_CODE_DESKTOP_APP_VERSION",
        "CLAUDE_CODE_DISABLE_1M_CONTEXT",
        "CLAUDE_CODE_DISABLE_CRON",
        "CLAUDE_CODE_DISABLE_TERMINAL_TITLE",
        "CLAUDE_CODE_EAGER_FLUSH",
        "CLAUDE_CODE_EMIT_STARTUP_TIMING",
        "CLAUDE_CODE_EMIT_TOOL_USE_SUMMARIES",
        "CLAUDE_CODE_ENABLE_ASK_USER_QUESTION_TOOL",
        "CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING",
        "CLAUDE_CODE_ENTRYPOINT",
        "CLAUDE_CODE_EXECPATH",
        "CLAUDE_CODE_HOST_SESSION_ID",
        "CLAUDE_CODE_HOST_SHORT_SCRATCHPAD",
        "CLAUDE_CODE_HOST_SHORT_TEMP_DIRS",
        "CLAUDE_CODE_MESSAGING_SOCKET",
        "CLAUDE_CODE_MESSAGING_TOKEN",
        "CLAUDE_CODE_ORGANIZATION_UUID",
        "CLAUDE_CODE_REPORT_FINDINGS",
        "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH",
        "CLAUDE_CODE_SESSION_ATTENDED",
        "CLAUDE_CODE_SESSION_ID",
        "CLAUDE_CODE_SIMPLE",
        "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS",
        "CLAUDE_CODE_STARTUP_FAILURE_RESULTS",
        "CLAUDE_CODE_TERMINAL_MCP_TOOLS",
        "CLAUDE_CODE_USER_EMAIL",
    }
)
#: Operating-system variables passed to the child (everything else is left out).
PASSED_VARS = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "COMMONPROGRAMFILES",
    "USERNAME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "TZ",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "OS",
)
#: Set by the harness for every session (on top of the token and the config folder).
CHILD_SETTINGS = {
    "CLAUDE_CODE_DISABLE_1M_CONTEXT": "1",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_AUTOUPDATER": "1",
    "DISABLE_TELEMETRY": "1",
    "DISABLE_ERROR_REPORTING": "1",
}
CONFIG_DIR_VAR = "CLAUDE_CONFIG_DIR"
#: Full pinned model ids the suite may use (none needs usage credits or the 1M context).
ALLOWED_MODELS = ("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5")

# ------------------------------------------------------------------ guard 1: environment


def _refused(name: str, value: str) -> bool:
    upper = name.upper()
    if upper == BASE_URL_VAR:
        return value.strip().rstrip("/") != OFFICIAL_BASE_URL
    if upper.startswith("ANTHROPIC_"):
        return True
    return upper.startswith("CLAUDE_CODE_") and upper != TOKEN_VAR and upper not in SCRUBBED_VARS


def check_environment(environ: Mapping[str, str]) -> None:
    """Guard 1, minus the token itself (see :func:`require_token`)."""
    refused = sorted(name for name, value in environ.items() if _refused(name, value))
    if refused:
        raise BillingGuardError(
            f"refusing to run: {', '.join(refused)} is set; it could route or bill the model "
            f"outside the Claude subscription. Unset it and use {TOKEN_VAR} only."
        )


#: The prefix of the long-lived subscription token ``claude setup-token`` prints. An API key
#: (``sk-ant-api...``) or any other credential is refused.
TOKEN_PREFIX = "sk-ant-oat"  # noqa: S105 - a prefix, not a token


def is_setup_token(value: str) -> bool:
    """One word with the prefix ``claude setup-token`` gives its tokens."""
    return value.startswith(TOKEN_PREFIX) and len(value.split()) == 1


def require_token(token: str | None) -> str:
    """The subscription token, stripped; refused (never echoed) unless it has the right prefix."""
    if token is None or not token.strip():
        raise BillingGuardError(
            f"{TOKEN_VAR} is not set: run `claude setup-token` once and store the token as a "
            "user environment variable (locally) or a repository secret (CI)."
        )
    value = token.strip()
    if not is_setup_token(value):
        raise BillingGuardError(
            f"{TOKEN_VAR} is not a subscription token from `claude setup-token` (expected the "
            f"prefix {TOKEN_PREFIX}...); API keys and other credentials are refused."
        )
    return value


def is_loopback_url(url: str) -> bool:
    """A plain-http URL on the loopback address (the offline tests' fake Messages API)."""
    parts = urlsplit(url)
    try:
        return parts.scheme == "http" and ipaddress.ip_address(parts.hostname or "").is_loopback
    except ValueError:
        return False


def child_env(
    environ: Mapping[str, str], token: str, config_dir: str, test_api_url: str | None = None
) -> dict[str, str]:
    """The whole environment of one Claude Code session, built from an allowlist."""
    upper = {k.upper(): v for k, v in environ.items()}
    env = {name: upper[name] for name in PASSED_VARS if name in upper}
    env.update(CHILD_SETTINGS)
    env[TOKEN_VAR] = require_token(token)
    env[CONFIG_DIR_VAR] = config_dir
    if test_api_url is not None:
        env[BASE_URL_VAR] = test_api_url
    check_child_env(env)
    return env


def _child_env_problem(env: Mapping[str, str]) -> str | None:
    allowed = {*PASSED_VARS, *CHILD_SETTINGS, TOKEN_VAR, CONFIG_DIR_VAR, BASE_URL_VAR}
    extra = sorted(set(env) - allowed)
    if extra:
        return f"child environment holds unexpected variables: {extra}"
    if not is_loopback_url(env.get(BASE_URL_VAR, "http://127.0.0.1")):
        return f"{BASE_URL_VAR} of the child must be unset (tests: loopback)"
    unset = [f"{k}={v}" for k, v in CHILD_SETTINGS.items() if env.get(k) != v]
    return f"child environment must set {unset}" if unset else None


def check_child_env(env: Mapping[str, str]) -> None:
    """Repeated for every session: nothing but the allowlist reaches the child."""
    problem = _child_env_problem(env)
    if problem is not None:
        raise BillingGuardError(problem)


# ------------------------------------------------------------------ guard 2: model


def check_model(model: str) -> str:
    """Guard 2: a full pinned id from :data:`ALLOWED_MODELS` (whitespace removed first)."""
    name = "".join(model.split()).lower()
    if name not in ALLOWED_MODELS:
        raise BillingGuardError(
            f"model {model!r} is not allowed: use one of {', '.join(ALLOWED_MODELS)} "
            "(no alias, no Fable, no [1m] variant)"
        )
    return name
