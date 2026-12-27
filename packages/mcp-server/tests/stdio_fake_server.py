"""Launch the stdio server over a FakeAdapter for TC-10-12 (the same code path as ``main``)."""

from __future__ import annotations

import sys
from pathlib import Path

from mcp_testkit import CLEAN, KNOWLEDGE, REF, settings
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_mcp_server.auth import McpSection
from saf_mcp_server.server import build_server, serve_stdio
from saf_mcp_server.service import McpBackend
from saf_storage_sqlite import init_db


def main() -> None:
    section = McpSection(tenant_id="tenant_test", acl_scopes=("l1_support",))
    backend = McpBackend(
        adapter=FakeAdapter(tickets=[CLEAN], knowledge=KNOWLEDGE),
        db=init_db(Path(sys.argv[1]), fs_type_detector=lambda _p: "ext4"),
        settings=settings(),
        auth=section.auth_context(),
        now=lambda: REF,
    )
    serve_stdio(build_server(backend))


if __name__ == "__main__":
    main()
