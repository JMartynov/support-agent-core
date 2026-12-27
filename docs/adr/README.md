# Architecture decision records

ADR-001 to ADR-010 were made in the architecture baseline v2.1, section 9.6. That document is not in these repositories,
so their original wording, date, context and rejected alternatives are **not known here**. The summaries below say only
what the tickets and the code show. When the baseline is at hand, compare them with it.

| ADR | Subject | Where the text is |
| --- | --- | --- |
| 001 – 010 | See below | Summaries on this page |
| 011 | Licence of the core | [ADR-011](ADR-011-core-license.md) |
| 012 | Adapters are plugins | [adapter-plugins.md](../adapter-plugins.md) |
| 013 | Customer replies after a person's approval | [ADR-013](ADR-013-customer-replies.md) |
| 014 | Daily limit for paid model calls | [ADR-014](ADR-014-daily-money-limit.md) |
| 015 | One picture for Claude after a person's release | [ADR-015](ADR-015-released-pictures.md) |

Values that the owner has not confirmed are in open-proposals.md.

## ADR-001: one agent with an explicit state machine

- **Decision:** the agent's steps are states and allowed transitions in our own code. No agent framework that hides
  them, no nested orchestrators, no heavy wrappers around the model providers.
- **Source:** rules, T-06 section 2,
  T-14 NFR-14-01.
- **In the code:** `packages/core/src/saf_core/fsm/states.py`; the model clients in `llm_router/` use plain `httpx`.

## ADR-002: allowlists, and basic security in the free core

- **Decision:** only named fields of a helpdesk object pass into the core; unknown fields are dropped, never filtered by
  a list of bad names. Basic security is part of the free core, not of the paid part.
- **Source:** the rules, T-05 section 7, T-10 section 7.
  T-08 section 7 also names it for "HTTP/JSON only" between core and bridge.
- **In the code:** `packages/adapter-sdk/src/saf_adapter_sdk/models.py` (`extra="ignore"`, `frozen=True`),
  `packages/core/src/saf_core/policy/engine.py`.

## ADR-003: source not found

Only cited: T-04 in its references, T-06 as part of "ADR-001…ADR-007". Neither
says what it decides. The architecture document was compared on 2026-12-27: it lists the number with the note "subject not
stated". Only the original of the baseline v2.1 can answer this. The number stays reserved; nothing in the code depends on it.

## ADR-004: source not found

Only cited as part of the range in T-06 and, without its subject, in the private ticket T-03. The result of
the comparison is the same as for ADR-003.

## ADR-005: a timeout is not an error

- **Decision:** after a write without an answer the outcome is unknown. The write is not repeated; the core looks for its
  result by the correlation id. If only some steps of several succeeded, this is recorded as `PARTIAL_FAILURE`; nothing
  is rolled back automatically (no saga).
- **Source:** the rules, T-12 section 7.
- **In the code:** `packages/core/src/saf_core/reliability/ledger.py` and `reconciler.py`.

## ADR-006: flat team of agents, independent checker

- **Decision (inferred from how it is cited, always together with ADR-009):** an agent starts no further levels of
  agents, and the one who checks is not the one who made the change.
- **Source:** dev-agents-and-skills.md, T-01 section 7.
- **In the repository:** an independent reviewer. The core's runtime has one agent and starts no others.

## ADR-007: in Mode B the user's own model is the brain

- **Decision:** the MCP server offers tools and makes no model calls. Mode A, the core's own state machine with a model
  router, is separate.
- **Source:** the rules, T-10 section 7, T-14 section 3.
- **In the code:** `packages/mcp-server`; the test `test_tc_10_02_no_llm_client_in_mcp_server` proves it.

## ADR-008: version check, own changes, poisoned tickets

- **Decision:** before a write the ticket's version is compared with the one that was read. Changes made by the agent
  itself start no new run. A ticket that keeps failing goes to a list for a person (dead-letter queue).
- **Source:** T-13 section 7.
- **In the code:** `packages/core/src/saf_core/gateway/` (`gateway.py`, `echo_filter.py`, `dlq.py`).

## ADR-009: trust labels, taint, few stored facts

- **Decision:** text carries a label for how far it can be trusted. Combined text keeps the lowest trust. Customer text
  reaches a model only inside marked boundaries. Only named facts about a customer may be stored.
- **Source:** the rules, T-15 section 7.
- **In the code:** `packages/core/src/saf_core/memory/trust.py` and `facts.py`, `guardrails/prompt_boundary.py`.
- **In use since H-02 (issue #39):** short summaries of a customer's earlier tickets, off unless `core.memory.enabled` is set
  (`memory/earlier.py`). Stored conversations and stored facts have no user yet (H-02).

## ADR-010: no personal data in logs, a trail that shows changes

- **Decision:** logs, traces and audit records hold ids, labels, counts and hashes, never text, addresses or secrets. The
  audit trail can only grow; each entry holds the hash of the one before.
- **Source:** the rules, T-04 and T-12 section 7.
- **In the code:** `packages/core/src/saf_core/reliability/audit_trail.py`, `telemetry/otel.py`.
