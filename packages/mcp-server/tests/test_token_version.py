"""S-02: a chat token from before the generic names answers "cannot be told", not "changed"."""

from __future__ import annotations

from saf_mcp_server.chat_changes import Seen, Snapshot, TicketHash, parse_token, token_of


def test_a_token_from_before_the_new_names_is_not_compared() -> None:
    mac = TicketHash(b"made-up-key", "t_1")
    seen = Snapshot(Seen(1, "a" * 12), Seen(2, "b" * 8), Seen(3, "c" * 8), 0)
    token = token_of(mac, seen)
    assert parse_token(mac, token) == seen
    body = "1" + token.rpartition("-")[0][1:]
    assert parse_token(mac, f"{body}-{mac(body, 6)}") is None
