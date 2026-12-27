#!/usr/bin/env python3
"""Install the free version from its packages and write a first internal note (T-11, FR-11-01).

Builds the packages of this repository and of the adapter repositories given on the command line.
Then, in a new folder, as the README says: installs them, starts ``saf-mcp-server``, makes the
sample tickets. Over MCP it reads one, finds the article for it and writes a note. Repeating the
note must not write a second one.

Usage: python scripts/check_clean_install.py CONNECTOR_FOLDER [CONNECTOR_FOLDER ...] [--keep FOLDER]
Exit code 0 when every adapter passes. Needs uv; packages come from its cache or the package index.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from build_packages import LIST, build, build_wheel, uv

#: These would lead Python back into a checkout.
CHECKOUT_VARIABLES = ("PYTHONPATH", "VIRTUAL_ENV", "UV_PROJECT", "UV_PROJECT_ENVIRONMENT")
DRAFT = "Please check host, port, firewall and DNS settings."
PROTOCOL = "2025-06-18"
TIMEOUT = 300
FAILURES = (SystemExit, OSError, ValueError, KeyError, subprocess.SubprocessError)


class CheckError(ValueError):
    """A step did not give the expected result."""


@dataclass(frozen=True)
class Install:
    """One adapter, installed in the folder ``place`` as the README says."""

    module: str
    place: Path

    @property
    def programs(self) -> Path:
        return self.place / ".venv" / ("Scripts" if os.name == "nt" else "bin")

    def command(self, program: str, *args: str) -> list[str]:
        return [str(self.programs / program), *args]

    def run(self, program: str, *args: str) -> str:
        return _run(self.command(program, *args), self.place).stdout


def _environment() -> dict[str, str]:
    kept = {k: v for k, v in os.environ.items() if k not in CHECKOUT_VARIABLES}
    return {**kept, "PYTHONUTF8": "1"}


def _run(command: list[str], folder: Path) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(
        command,
        cwd=folder,
        env=_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=TIMEOUT,
        check=False,
    )
    if done.returncode != 0:
        raise CheckError(f"exit {done.returncode}: {' '.join(command)}\n{done.stderr[-2000:]}")
    return done


def install(packages: Path, adapter: Path, place: Path) -> Install:
    """Follow the README: all files in one folder, an environment there, install from the files."""
    shutil.copytree(packages, place)
    wheel = build_wheel(adapter, place)
    _run([*uv(), "venv"], place)
    _run([*uv(), "pip", "install", "--python", ".venv", "-r", LIST, f"./{wheel}"], place)
    return Install(wheel.split("-", 1)[0], place)


class Session:
    """The few MCP messages the check needs, over stdio."""

    def __init__(self, to: IO[str], back: IO[str]) -> None:
        self._to, self._back, self._last = to, back, 0

    def send(self, method: str, params: dict[str, Any], *, answer: bool = True) -> Any:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        if answer:
            self._last += 1
            message["id"] = self._last
        self._to.write(json.dumps(message) + "\n")
        self._to.flush()
        return self._answer() if answer else None

    def _answer(self) -> Any:
        for line in self._back:
            message = json.loads(line)  # anything else on stdout breaks MCP and fails here
            if message.get("id") == self._last and "method" not in message:
                if "error" in message:
                    raise CheckError(f"the server answered with an error: {message['error']}")
                return message["result"]
        raise CheckError("the server stopped")

    def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        result = self.send("tools/call", {"name": tool, "arguments": arguments})
        text = "".join(part.get("text", "") for part in result["content"])
        if result.get("isError"):
            raise CheckError(f"{tool}: {text[:500]}")
        content = result.get("structuredContent") or json.loads(text)
        assert isinstance(content, dict)
        return content


def _first_ticket(table: str) -> str:
    for line in table.splitlines():
        words = line.split()
        if len(words) > 1 and words[0].isdigit():
            return words[0]
    raise CheckError(f"no ticket in the table:\n{table[:500]}")


def _seed(install: Install) -> str:
    """Make the sample tickets with the command of the adapter; the id of the first one."""
    return _first_ticket(install.run("python", "-m", f"{install.module}.emulator", "seed"))


def _use(session: Session, ticket: str) -> dict[str, Any]:
    client = {"name": "clean-install-check", "version": "1"}
    session.send(
        "initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": client}
    )
    session.send("notifications/initialized", {}, answer=False)
    tools = sorted(tool["name"] for tool in session.send("tools/list", {})["tools"])
    read = session.call("read_ticket", ticket_id=ticket)
    found = session.call("search_knowledge", query="cannot connect firewall DNS")
    if not found["results"]:
        raise CheckError("no sample article was found")
    article = found["results"][0]["kb_id"]
    note = {
        "ticket_id": ticket,
        "correlation_id": read["correlation_id"],
        "kind": "draft",
        "content": {"draft": {"text": DRAFT, "cited_kb_ids": [article]}},
    }
    first, second = session.call("write_note", **note), session.call("write_note", **note)
    if first.get("status") != "WRITTEN" or not second.get("already_existed"):
        raise CheckError(f"the note was not written exactly once: {first} / {second}")
    return {"tools": tools, "ticket": ticket, "note": first["status"]}


def check(install: Install) -> dict[str, Any]:
    install.run("saf-mcp-server", "--help")
    ticket = _seed(install)
    log = install.place / "server.log"
    config = str(install.place / ".saf-demo" / "saf.yaml")
    with log.open("w", encoding="utf-8") as errors:
        server = subprocess.Popen(
            install.command("saf-mcp-server", "--config", config),
            cwd=install.place,
            env=_environment(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            text=True,
            encoding="utf-8",
        )
        assert server.stdin and server.stdout
        try:
            result = _use(Session(server.stdin, server.stdout), ticket)
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=20)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    if "Disclaimer" not in log.read_text(encoding="utf-8"):
        raise CheckError("the start message on stderr does not name the disclaimer")
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("adapters", nargs="+", type=Path, help="adapter repositories")
    parser.add_argument("--keep", type=Path, default=None, help="work here and keep the files")
    args = parser.parse_args(argv)
    ok = True
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        base = (args.keep or Path(temporary)).resolve()
        build(base / "packages")
        for adapter in args.adapters:
            name = adapter.resolve().name
            try:
                result = check(install(base / "packages", adapter, base / name))
                print(f"PASS {name}: {json.dumps(result)}")
            except FAILURES as exc:
                ok = False
                print(f"FAIL {name}: {exc}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
