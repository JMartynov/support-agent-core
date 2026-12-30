# saf-mcp-server

MCP server (Mode B, ADR-007) exposing 6 grouped tools over stdio and
Streamable HTTP. By default there are three: `read_ticket`, `search_knowledge` and `write_note`
(internal notes only). The external model is the brain; this
package makes no LLM calls. `find_tickets`,
`prepare_customer_reply` and `open_ticket_file` appear only when the configuration switches them on. The helpdesk adapter is loaded by name from `saf.yaml` through the
`adapter-sdk` registry (ADR-012); no concrete adapter is bundled.

| Module | Role |
| --- | --- |
| `server.py` | `MCPServer`, tool registration, argument guard, stdio / Streamable HTTP entry point |
| `auth.py` | `mcp` section of `saf.yaml` → `AuthContext`; Bearer token (`hmac.compare_digest`) |
| `http_security.py` | Loopback bind, Host / Origin allowlists (403), token check (401) |
| `service.py` | Shared backend: core `ToolGateway`, ACL check, PII masking, deterministic `correlation_id` |
| `tools_ticket.py` | `read_ticket`: one ticket in the parts that are asked for |
| `tools_read.py` | What the read tools return (allowlist DTOs, size limits, XML boundaries), `search_knowledge` |
| `tools_search.py` | `find_tickets`: find, list and count |
| `tools_note.py` | `write_note`: the kinds of a note and their fields |
| `tools_article.py` | `write_note`, kind `article`: a correction becomes a draft article; off by default |
| `tools_reply.py` | `prepare_customer_reply`: stores a reply for approval, never sends |
| `attachments.py` | Optional reading of attached files, with or without the support chat; off unless `mcp.attachments.enabled` |
| `chat.py` | Optional staff support chat: guide, ticket stage, what changed; off unless `mcp.support_chat` is set |
| `chat_identity.py` | Which server, rules, tool texts and articles are recorded with a note, a reply or a proposed change |
| `tools_write.py` | How a note is written (Grounding Verifier, Policy Gate, OCC, ledger, Zero-PII audit) |

Limits on which ticket a tool may touch, all checked in `service.py`:

| Limit | Applies to | Answer |
| --- | --- | --- |
| `mcp.acl_scopes` | Every ticket; hidden and missing tickets look alike | `NOT_FOUND` |
| `mcp.support_chat.write_only_to_open_ticket`, on by default | Writes of a ticket chat | `OTHER_TICKET_IS_OPEN` |
| `mcp.test_ticket_allowlist`, for test runs only | Every ticket | `TICKET_NOT_IN_TEST_ALLOWLIST` |

Setup for engineers: [docs/mcp-configs/README.md](../../docs/mcp-configs/README.md).
Tests: `packages/mcp-server/tests`.
