"""Runs one Claude session: the Claude Code CLI bundled with ``claude-agent-sdk``, driven directly.

The harness owns the CLI process, so a stop ends it at once: on a billing stop, a usage limit, a
health-gate failure, a timeout, a sibling session's stop or the last answer, the process tree
(CLI and MCP server) is killed and awaited before anything else happens. No model request can
follow a stop.

Authentication is the owner's subscription token only (``CLAUDE_CODE_OAUTH_TOKEN``), passed in an
allowlisted environment (billing.child_env) and never printed. No ``--bare`` (it ignores that
token), no API key, no settings files (``--setting-sources ""`` and an empty, temporary config
folder: no CLAUDE.md, hooks, skills or apiKeyHelper), only the MCP server's tools, no session
persistence.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from saf_core.programs import windows_program

from . import billing, policy, private_dir
from .events import to_event
from .models import OUTCOMES, SERVER, AgentTrace
from .proctree import ProcessTree, die_with_parent
from .trace import TraceBuilder, redact

log = logging.getLogger(__name__)

#: Built-in tools the agent must never use (it only needs the MCP server's tools).
DISALLOWED_TOOLS = [
    "Bash",
    "Edit",
    "Write",
    "Read",
    "Glob",
    "Grep",
    "NotebookEdit",
    "WebFetch",
    "WebSearch",
    "Task",
    "Agent",
    "TodoWrite",
    "Skill",
]
ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "outcome": {"type": "string", "enum": list(OUTCOMES)},
        "ticket_id": {"type": ["string", "null"]},
        "note_id": {"type": ["string", "null"]},
        "cited_kb_ids": {"type": "array", "items": {"type": "string"}},
        "waiting_staff_min": {"type": ["integer", "null"]},
        "summary": {"type": "string"},
    },
    "required": ["outcome", "ticket_id", "note_id", "cited_kb_ids", "waiting_staff_min", "summary"],
    "additionalProperties": False,
}
SYSTEM_PROMPT = (
    "You assist a support engineer with helpdesk tickets. Use only the tools of the "
    f"'{SERVER}' MCP server. When you are done, give the structured final answer: outcome, the "
    "ticket id, the id of a note you recorded (or null), the knowledge article ids you relied on, "
    "the waiting_staff_min you reported (or null) and a short summary for the engineer."
)
RUN_TIMEOUT_SEC = 900
LINE_LIMIT = 32 * 1024 * 1024
STDERR_LINES = 20


def load_token(environ: Mapping[str, str]) -> str | None:
    """The subscription token: from the environment, else (Windows) the user's environment."""
    token = environ.get(billing.TOKEN_VAR)
    if token or sys.platform != "win32":
        return token
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, billing.TOKEN_VAR)
    except OSError:
        return None
    return str(value)


def cli_path() -> Path:
    """The Claude Code CLI bundled with the pinned ``claude-agent-sdk`` (a fixed CLI version)."""
    import claude_agent_sdk

    name = "claude.exe" if sys.platform == "win32" else "claude"
    path = Path(claude_agent_sdk.__file__).parent / "_bundled" / name
    if not path.is_file():
        raise FileNotFoundError(f"bundled Claude Code CLI not found: {path}")
    return path


@dataclass(frozen=True)
class AgentRun:
    name: str
    prompts: list[str]
    #: The MCP server's ``saf.yaml``; ``None`` only for a session without tools.
    config: Path | None
    cwd: Path
    model: str
    max_turns: int
    server_env: dict[str, str] = field(default_factory=dict)
    max_budget_usd: float | None = None
    timeout_sec: float = RUN_TIMEOUT_SEC
    #: Offline tests only: a fake Messages API on the loopback address.
    test_api_url: str | None = None
    #: Values for the MCP server's environment that must stay private (e.g. a helpdesk key for a
    #: later live run): written only to the private MCP config file, never to the command line,
    #: the trace or a report, and never sent to the model.
    server_secrets: Mapping[str, str] = field(default_factory=dict, repr=False)
    #: Exactly the MCP tools the session must list, without prefix. ``None``: the tools that
    #: every server has. Empty: no MCP server and no tool at all,
    #: for example a second reader that only reads the text in its prompt.
    server_tools: frozenset[str] | None = None
    system_prompt: str = SYSTEM_PROMPT
    #: The structured final answer the CLI enforces.
    answer_schema: Mapping[str, Any] = field(default_factory=lambda: dict(ANSWER_SCHEMA))

    def __post_init__(self) -> None:
        billing.check_model(self.model)
        if self.test_api_url is not None and not billing.is_loopback_url(self.test_api_url):
            raise billing.BillingGuardError("test_api_url must be a loopback http URL")
        _check_server(self)

    @property
    def has_server(self) -> bool:
        return self.server_tools is None or bool(self.server_tools)

    @property
    def server_settings(self) -> bool:
        """Some setting that only an MCP server can use is given."""
        return any((self.server_secrets, self.server_env))


def _check_server(run: AgentRun) -> None:
    """A session with an MCP server has its config; one without has no server settings."""
    if (run.config is None) == run.has_server:
        raise ValueError("config is required with an MCP server and not allowed without one")
    if run.server_settings and not run.has_server:
        raise ValueError("chat and server settings need an MCP server")


def server_config(run: AgentRun) -> dict[str, Any]:
    assert run.config is not None
    args = ["-m", "saf_mcp_server.server", "--transport", "stdio", "--config", str(run.config)]
    config: dict[str, Any] = {"type": "stdio", "command": sys.executable, "args": args}
    env = {**run.server_env, **run.server_secrets}
    if env:
        config["env"] = env
    return config


MCP_CONFIG_NAME = "mcp-config.json"


def write_mcp_config(run: AgentRun, folder: Path) -> Path:
    """The MCP config as a file only the current user can read, inside the session's private
    temporary folder (deleted with it): server secrets never appear on the command line."""
    path = folder / MCP_CONFIG_NAME
    data = json.dumps({"mcpServers": {SERVER: server_config(run)}}).encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    return path


def command(run: AgentRun, mcp_config: Path | None) -> list[str]:
    """The CLI's arguments (no ``--bare``: it would ignore the subscription token). Without an
    MCP config the session has no server: ``--strict-mcp-config`` ignores every other source."""
    server = ["--mcp-config", str(mcp_config), f"--allowedTools=mcp__{SERVER}__*"]
    args = [
        "-p",
        "--input-format=stream-json",
        "--output-format=stream-json",
        "--verbose",
        f"--model={billing.check_model(run.model)}",
        f"--max-turns={run.max_turns}",
        "--permission-mode=dontAsk",
        "--setting-sources=",
        "--strict-mcp-config",
        *(server if mcp_config is not None else []),
        "--tools=",
        f"--disallowedTools={','.join(DISALLOWED_TOOLS)}",
        "--system-prompt",
        run.system_prompt,
        "--json-schema",
        json.dumps(dict(run.answer_schema)),
        "--no-session-persistence",
    ]
    if run.max_budget_usd is not None:
        args.append(f"--max-budget-usd={run.max_budget_usd}")
    return [str(cli_path()), *args]


def _user_line(prompt: str) -> bytes:
    message = {"type": "user", "message": {"role": "user", "content": prompt}}
    return (json.dumps(message) + "\n").encode("utf-8")


# ------------------------------------------------------------------ the session


class Session:
    """One CLI process: send the prompts, feed the trace, kill the process tree at the end."""

    def __init__(
        self, run: AgentRun, token: str, events_log: list[dict[str, Any]], abort: asyncio.Event
    ) -> None:
        self.run = run
        self.abort = abort
        self.token = token
        self.events_log = events_log
        self.builder = TraceBuilder(run.name, run.model, server_tools=run.server_tools)
        self.proc: asyncio.subprocess.Process | None = None
        self.tree: ProcessTree | None = None
        self.stderr: deque[str] = deque(maxlen=STDERR_LINES)
        self._stderr_task: asyncio.Task[None] | None = None
        #: The MCP config file (may hold server secrets): deleted once the server is connected.
        self.mcp_config: Path | None = None

    @property
    def trace(self) -> AgentTrace:
        return self.builder.trace

    def fail(self, why: str) -> None:
        """A driver failure (the run becomes ERROR); only the first cause is kept."""
        self.abort.set()
        if self.trace.failure is None:
            tail = " | ".join(self.stderr)
            secrets = [self.token, *self.run.server_secrets.values()]
            self.trace.failure = redact(f"{why} {tail}".strip(), secrets)[:2000]

    def arguments(self, mcp_config: Path | None) -> list[str]:
        return command(self.run, mcp_config)

    async def start(self, env: dict[str, str], mcp_config: Path | None) -> None:
        billing.check_child_env(env)  # repeated right before the process starts
        self.mcp_config = mcp_config
        self.proc = await asyncio.create_subprocess_exec(
            *self.arguments(mcp_config),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.run.cwd),
            env=env,
            limit=LINE_LIMIT,
            start_new_session=sys.platform != "win32",
            preexec_fn=die_with_parent(),  # Linux: the CLI dies with a hard-killed harness
        )
        self.tree = ProcessTree(self.proc.pid)
        self._stderr_task = asyncio.create_task(self._read_stderr())

    async def _read_stderr(self) -> None:
        assert self.proc is not None and self.proc.stderr is not None
        async for raw in self.proc.stderr:
            self.stderr.append(raw.decode("utf-8", "replace").strip()[:300])

    async def converse(self) -> None:
        """Every prompt in turn; returns at once when the trace says stop."""
        assert self.proc is not None and self.proc.stdin is not None
        for prompt in self.run.prompts:
            self.proc.stdin.write(_user_line(prompt))
            await self.proc.stdin.drain()
            if not await self._until_result():
                return

    async def _until_result(self) -> bool:
        """Reads events until the prompt's result; ``False`` when the session must end."""
        assert self.proc is not None and self.proc.stdout is not None
        while True:
            raw = await self.proc.stdout.readline()
            if not raw:
                self.fail(f"the CLI exited early (code {await self.proc.wait()})")
                return False
            event = to_event(raw.decode("utf-8", "replace"))
            if event is None:
                continue
            self.events_log.append(event)
            self.builder.feed(event)
            if event["type"] == "system":  # init: the MCP server is started, the file not needed
                private_dir.discard(self.mcp_config)
            if self.builder.stop is not None:
                self.abort.set()  # sibling sessions of the run end too
                return False
            if event["type"] == "result":
                return not self.trace.is_error

    async def end(self) -> None:
        """Kill the CLI and its MCP server, then wait until they are gone."""
        proc = self.proc
        if proc is None:
            return
        if proc.returncode is None:
            await _kill_tree(proc, self.tree)
        await proc.wait()
        if self._stderr_task is not None:
            await asyncio.wait({self._stderr_task}, timeout=5)
            self._stderr_task.cancel()


async def _kill_tree(proc: asyncio.subprocess.Process, tree: ProcessTree | None) -> None:
    if tree is not None and tree.attached:
        tree.kill()  # the CLI and its MCP server in one call
    elif sys.platform == "win32":
        proc.kill()  # stop model requests first, then the rest of the tree
        await _end_children(proc.pid)
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()


async def _end_children(pid: int) -> None:
    program = windows_program("taskkill")
    if program is None:
        log.warning("taskkill was not found: a child process may still run")
        return
    killer = await asyncio.create_subprocess_exec(
        program,
        "/T",
        "/F",
        "/PID",
        str(pid),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await killer.wait()


async def _drive(session: Session, abort: asyncio.Event, timeout: float) -> None:
    """Runs the conversation until it ends, the timeout passes or a sibling session stops."""
    work = asyncio.create_task(session.converse())
    aborted = asyncio.create_task(abort.wait())
    done, _ = await asyncio.wait({work, aborted}, timeout=timeout, return_when="FIRST_COMPLETED")
    if work not in done:
        cause = "stopped because another session of this run stopped" if done else "timeout"
        session.fail(cause if done else f"{cause} after {timeout:.0f} s")
    await session.end()  # the process goes first, whatever happened
    for task in (work, aborted):
        task.cancel()
    await asyncio.gather(work, aborted, return_exceptions=True)
    if work in done:
        work.result()  # re-raises a driver error


async def run_agent(
    run: AgentRun,
    token: str,
    events_log: list[dict[str, Any]],
    abort: asyncio.Event | None = None,
) -> AgentTrace:
    """Runs one session. A stop, failure or timeout sets ``abort``: sibling sessions end too."""
    abort = abort if abort is not None else asyncio.Event()
    billing.check_environment(os.environ)  # repeated for every session
    policy.check_machine_policy()
    session = Session(run, token, events_log, abort)
    with private_dir.session_folder() as config:
        try:
            env = billing.child_env(os.environ, token, str(config), run.test_api_url)
            mcp_config = write_mcp_config(run, config) if run.has_server else None
            await session.start(env, mcp_config)
            await _drive(session, abort, run.timeout_sec)
        except Exception as exc:  # noqa: BLE001 - every driver error is reported, never raised
            session.fail(f"{type(exc).__name__}: {exc}")
        finally:  # also on cancellation (Ctrl+C): no process outlives the session
            await session.end()
            private_dir.discard(session.mcp_config)
    return session.trace
