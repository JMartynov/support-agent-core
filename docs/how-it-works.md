# How it works

Claude is the brain, and this program is the door to the helpdesk. Claude may knock; the door decides what comes out and what goes in.

Three words: a **connector** (also "adapter") is the plugin that talks to one helpdesk. **MCP** is the way in which Claude calls tools of
other programs. A **note** is an internal comment that customers do not see.

## The parts

```mermaid
flowchart LR
  E[Support engineer] --> C[Claude with your account]
  C -- tools --> S[MCP server]
  S --> K[Core: rules and checks]
  K --> A[Connector]
  A --> H[(Helpdesk)]
  K --> D[(SQLite files on your computer)]
  P[Approver in an own terminal] --> L[saf-cli]
  L --> K
```

| Part | What it does | Folder |
| --- | --- | --- |
| Adapter interface | The contract that every connector fulfils, with tests | [`packages/adapter-sdk`](../packages/adapter-sdk/README.md) |
| Storage | SQLite database, audit chain, deletion of a person | [`packages/storage-sqlite`](../packages/storage-sqlite/README.md) |
| Core | Rules, checks, search, memory, approvals, automatic run, `saf-cli` | [`packages/core`](../packages/core/README.md) |
| MCP server | The [tools](tools.md) for Claude. It calls no model itself | [`packages/mcp-server`](../packages/mcp-server/README.md) |
| Setup | The program `support-agent` | [`packages/setup`](../packages/setup/README.md) |
| Evals, ticket-sim, testkit | Measure and test. Not needed for the daily work | [`evals`](../packages/evals/README.md), [`ticket-sim`](../packages/ticket-sim/README.md), [`testkit`](../packages/testkit/README.md) |

The core knows no helpdesk. It loads the connector by the name in `adapter.plugin` ([why](adapter-plugins.md)).

## The way of one ticket in the chat

You write: "Read ticket 1, look for an article and save a note."

1. **Start.** Claude starts `saf-mcp-server`. It reads [`saf.yaml`](configuration.md), loads the connector and refuses to start if the key
   for sending is in its environment ([`server.py`](../packages/mcp-server/src/saf_mcp_server/server.py),
   [`sending_keys.py`](../packages/mcp-server/src/saf_mcp_server/sending_keys.py)).
2. **Read.** `read_ticket` asks the connector. The server checks the access scope
   ([`service.py`](../packages/mcp-server/src/saf_mcp_server/service.py)), masks personal data
   ([`pii_strip.py`](../packages/core/src/saf_core/guardrails/pii_strip.py)) and marks customer text as data
   ([`prompt_boundary.py`](../packages/core/src/saf_core/guardrails/prompt_boundary.py)). Code calculates the waiting times
   ([`sla_math.py`](../packages/core/src/saf_core/guardrails/sla_math.py)).
3. **Search.** `search_knowledge` looks in the local index of articles. It filters by access, date and approval first, then it searches
   ([`engine.py`](../packages/core/src/saf_core/knowledge/engine.py)). The index is renewed every 15 minutes.
4. **Think.** Claude writes the text. This happens at your model provider, not in this program.
5. **Check.** `write_note` compares numbers, links and ids in the text with what was read
   ([`grounding.py`](../packages/core/src/saf_core/guardrails/grounding.py)), asks the rules
   ([`policy/engine.py`](../packages/core/src/saf_core/policy/engine.py)) and the emergency switch
   ([`kill_switch.py`](../packages/core/src/saf_core/llm_router/kill_switch.py)).
6. **Write once.** The plan to write is stored first, in the ledger
   ([`ledger.py`](../packages/core/src/saf_core/reliability/ledger.py)). If the ticket has changed, nothing is written. If the connection
   breaks, the program looks for the note and does not simply send it again.
7. **Record.** An entry goes into the audit trail: ids, labels and hashes, no ticket text
   ([`audit_trail.py`](../packages/core/src/saf_core/reliability/audit_trail.py)).

## A reply to a customer

Off by default and only for test recipients. `prepare_customer_reply` stores a text. An approver reads it in an own terminal with
`saf-cli reply approve`, types a passphrase, and that program sends it with a key that Claude's server never has
([`sender.py`](../packages/core/src/saf_core/replies/sender.py)). An approval is for exactly this text, for a short time, and works once.
[Ticket changes](ticket-changes.md) and [pictures](release-a-picture.md) work in the same way.

## The automatic run

Besides the chat there is a run without a person in front of it. It goes through fixed steps
([`states.py`](../packages/core/src/saf_core/fsm/states.py), [`runner.py`](../packages/core/src/saf_core/fsm/runner.py)):

read → clean the text → look for duplicates → ask the switch → investigate → propose → check facts → ask the rules → write the note →
record.

It calls the model in [`llm`](configuration.md#llm) and has a fixed budget: 8 reads, 1 write, 60 seconds. At the moment only
[`ticket-sim`](cli.md#ticket-sim) starts it, with test tickets. Models that cost money are refused by default.

## Where data is stored

Everything is on the computer that runs the server, next to `saf.yaml`. No cloud service of ours is used.

| What | Where |
| --- | --- |
| Ledger, audit trail, index of articles, optional memory | `saf_mcp.sqlite` |
| Prepared replies, proposed changes, released pictures, open cases | `saf_replies.sqlite`, `saf_changes.sqlite`, `saf_pictures.sqlite`, `saf_cases.sqlite`, each only if switched on |
| Downloaded files | `saf_attachments/`, only if switched on |
| Approvers | `saf_approvers.json` |

Every table, how long it is kept and what a deletion removes: [stored data](stored-data.md). Ticket text goes to the model that you
connect.

## What protects what

| Danger | Protection |
| --- | --- |
| Claude writes to a customer | It has no tool for it, and its server has no key for it |
| A hidden instruction in a ticket | Customer text is marked as data; suspicious tickets go to a person; no tool sends, changes or approves |
| An invented number or link | The check of facts refuses it in replies and leaves it out of hand-overs |
| A note is written twice | Ledger, and a search for the note before a repetition |
| Somebody else changed the ticket | The version is compared before every write |
| Claude sees tickets of others | Access scopes from `saf.yaml`. A hidden ticket looks like a missing one |
| Somebody changes the records | Each entry holds the hash of the one before: [`saf-cli audit verify`](cli.md#saf-cli-audit) |
| Something goes wrong | One file [switches the AI off](runbook.md#switch-the-ai-off) at once |

With the tests that prove it: [threats](threats.md). What nobody has tried yet: [not proven yet](not-proven-yet.md).

## Why it is built this way

[Best practices in this project](best-practices.md) explains twenty decisions with code and tests. The records of the decisions are in
[adr](adr/README.md).
