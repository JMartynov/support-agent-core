# support-agent-core

A free, open-source assistant for support engineers. Claude (or another MCP client) reads a ticket of your existing
helpdesk, looks for the answer in your knowledge base and saves an **internal note**. It works on top of **osTicket**
(1.16.6, 1.17.9, 1.18.1, 1.18.5) and **HubSpot Service Hub** and replaces neither.

- **You stay in control.** Nothing goes to a customer and no ticket changes without a person's approval. Replies are off
  by default, and this version sends them to test recipients only ([ADR-013](docs/adr/ADR-013-customer-replies.md)).
- **Your own model.** You use your own Claude subscription or MCP client. The server itself calls no model.
- **Runs on your computer.** No Docker and no cloud service of ours.

> **Status:** early version. Tested with made-up tickets on test systems, not yet used with a real helpdesk.

Demo video (60 to 90 seconds): will be added with the first release.

## Quick start

**Tested systems:** Windows with Python 3.13, by hand. Checks for Linux with Python 3.11, Windows with Python 3.11 and Linux
with Python 3.15 are ready, but have not run yet.

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). Try it first with made-up tickets, without a helpdesk.

> **There is no release yet.** Until then, run it from the source. Here for osTicket; for HubSpot use `saf-adapter-hs` and
> [its guide](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/claude-mcp-quickstart.md):
>
> ```bash
> git clone https://github.com/JMartynov/support-agent-core
> git clone https://github.com/JMartynov/adapter-osticket
> cd adapter-osticket
> uv sync
> uv run python -m saf_adapter_osticket.emulator seed
> ```
>
> Then continue with step 2 of the
> [osTicket guide](https://github.com/JMartynov/adapter-osticket/blob/main/docs/quick-start.md).

With the files of a release:

1. Download into **one new folder**: all files of the newest [release](https://github.com/JMartynov/support-agent-core/releases)
   of this repository, and the `.whl` file of the adapter for your helpdesk,
   [adapter-osticket](https://github.com/JMartynov/adapter-osticket/releases) or
   [saf-adapter-hs](https://github.com/JMartynov/saf-adapter-hs/releases).
2. Install them in that folder. Here for osTicket; for HubSpot write `hubspot` instead of `osticket`, here and in step 3:

   ```bash
   uv venv
   uv pip install --python .venv -r saf-packages.txt ./saf_adapter_osticket-0.1.0-py3-none-any.whl
   ```

   To check a file first, compare its SHA-256 value (`sha256sum <file>`, in PowerShell `Get-FileHash <file>`)
   with the one in `SHA256SUMS`, for the adapter in its `SHA256SUMS.adapter`. Install only from these files. Our package names are **not** on PyPI, so a package with such a name there is not ours.
3. Make the sample tickets. The command shows their numbers and the path of the configuration file:

   ```bash
   uv run --no-project python -m saf_adapter_osticket.emulator seed
   ```

4. Connect Claude Code, on one line and with your own path (on Windows `.venv/Scripts` instead of `.venv/bin`):

   ```bash
   claude mcp add support-agent --scope user '--' <folder>/.venv/bin/saf-mcp-server --config <folder>/.saf-demo/saf.yaml
   ```

5. Start Claude and write, with the first number that step 3 showed: "Read ticket 1 with the support-agent tools, look for an article about it, and save an internal
   note with a draft of the answer." Then ask Claude to read the ticket again: the note is there.

More to try: the guide for [osTicket](https://github.com/JMartynov/adapter-osticket/blob/main/docs/quick-start.md) and for
[HubSpot](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/claude-mcp-quickstart.md).

To use your own osTicket, install the plugin [osticket-ai-bridge](https://github.com/JMartynov/osticket-ai-bridge) on a test
copy first. osTicket 1.16.6 and 1.18.1 no longer get security fixes; please update them.

## Security and privacy

- **Ticket text goes to the model you connect**, for example to Claude under your own contract with Anthropic. Personal
  data such as e-mail addresses is masked in ticket text first, as far as it is recognised. Contents of attached files are
  off by default and are sent unmasked if you switch them on.
- Logs and the audit trail hold identifiers only, no ticket text.
- The server writes internal notes only, checks for a changed ticket before writing, and writes the same note only once.
- Text of customers is treated as data. Tickets with suspected hidden instructions go to a person.
- The osTicket plugin needs a key, HTTPS and a list of allowed addresses. After installation nobody can call it.

How to report a vulnerability: [SECURITY.md](SECURITY.md).

## What you can do with it

| Who | Wants to | How |
| --- | --- | --- |
| Support engineer | Understand a new ticket quickly | "Triage ticket 1": what it is about, what is missing, what to do next |
| Support engineer | Read a long log file | "This ticket has a log. What failed?" Only if reading files is switched on |
| Support engineer | Answer or hand over | A draft that a person sends, or an internal note for the next level |
| Support lead | See how tickets wait | The skills for a weekly digest and for waiting times |
| Developer | Connect another helpdesk | An own [connector](docs/adapter-plugins.md) with the tests that come with it |

Start with osTicket and one line: [installer](https://github.com/JMartynov/support-agent-osticket-installer). Something does not work?
[All errors and what helps](docs/errors.md). Not there? [Report it](https://github.com/JMartynov/support-agent-core/issues/new/choose), without keys and
without text of real tickets.

## What this repo contains

| Package / folder | Purpose |
| --- | --- |
| `packages/adapter-sdk` | **The adapter interface** (adapters themselves are separate plugin repos, see below): universal adapter contract (`TicketSystemAdapter`), capabilities, canonical allowlist DTOs with a ~2,000-token output cap, typed errors, in-memory `FakeAdapter`, reusable Conformance Suite v1, plugin registry (entry points `saf.adapters`, `saf.sim_backends`), `SimBackend` protocol |
| `packages/storage-sqlite` | Embedded SQLite (WAL + FTS5) storage with all 11 tables, writer queue, append-only hash-chained audit, cascading GDPR delete |
| `packages/core` | Headless FSM, Blast-Radius policy engine, Tool Gateway (ACL, budget, OCC, echo suppression, DLQ, rate limiter, circuit breakers), execution ledger and reconciler, guardrails (no LLM maths, grounding verifier, PII-strip, prompt boundaries), No-RAG FTS5 knowledge engine, 3-layer memory, LLM router with kill switch, Zero-PII OpenTelemetry |
| `packages/mcp-server` | Coarse-grained MCP server (7 grouped tools, 3 of them by default) for Claude Code / Google Antigravity, no internal LLM calls |
| `packages/setup` | The program `support-agent`: connects a helpdesk with Claude Code step by step, finds and repairs problems, removes everything again |
| `packages/evals` | 3-level eval pyramid: code evals, trajectory evals, LLM-as-a-judge with Cohen's Kappa |
| `packages/ticket-sim` | Generic CLI harness: seed → run → verify → cleanup; the system-specific part (emulator or live) comes from the adapter plugin |
| `packages/testkit` | Development only, never part of an installation: drives a real Claude session against the MCP server, with the guards against extra payment, session limits, a second reader and a report, and a fake Messages API for offline tests |
| `skills/` | 6 product skills for end users (triage, reply draft, L1→L2 handoff, handover to a colleague, SLA audit, weekly digest) |
| `fixtures/` | Neutral synthetic test data only (no brands, no private IDs) |

Stack: Python 3.11+, uv workspaces, Pydantic v2, httpx, SQLite WAL + FTS5, MCP. No heavy "black-box" agent
frameworks (ADR-001). The core never contains helpdesk-specific code: adapters are installed as plugins (ADR-012). Licence: MIT.

## Related repositories

| Repository | Role | Licence |
| --- | --- | --- |
| [adapter-osticket](https://github.com/JMartynov/adapter-osticket) | Connects osTicket, with an emulator for trying it out | MIT |
| [saf-adapter-hs](https://github.com/JMartynov/saf-adapter-hs) | Connects HubSpot Service Hub, with an emulator | MIT |
| [osticket-ai-bridge](https://github.com/JMartynov/osticket-ai-bridge) | The PHP plugin inside osTicket; talks to the rest only over HTTP/JSON | GPL-2.0 |

osTicket is a trademark of Enhancesoft; HubSpot is a trademark of HubSpot, Inc. Other names belong to their owners. They are
used only to say what this software works with. This is an independent project: it is not authorized, endorsed or sponsored
by these companies, nor affiliated with them.

## Documentation

| Document | What it covers |
| --- | --- |
| [docs/adapter-interface.md](docs/adapter-interface.md) | **Adapter interface reference:** every method, capability, DTO field and error an adapter plugin implements |
| [docs/adapter-plugins.md](docs/adapter-plugins.md) | **ADR-012:** adapters as plugin repositories — plugin packaging, config-only adapter selection (no adapter knowledge in the core), compliance tests, emulators, impact on tickets |
| [docs/stored-data.md](docs/stored-data.md) | Which data is stored, for how long, and what a deletion of a person removes |
| [docs/maintaining.md](docs/maintaining.md) | How to release: order, needed test results, way back |
| [docs/errors.md](docs/errors.md) | **All messages:** why they appear and what helps |
| [docs/runbook.md](docs/runbook.md) | **Something is wrong, what now?** Seven symptoms with commands: switch off, unclear writes, audit chain, leaked key, backup and restore |
| [docs/customer-replies.md](docs/customer-replies.md) | **Customer replies (off by default):** runbook for the person who approves, set-up, states; design in [ADR-013](docs/adr/ADR-013-customer-replies.md) |
| [docs/question-to-reply.md](docs/question-to-reply.md) | **For support engineers:** find a ticket, prepare the reply, approve it, ask for its status; set-up for Claude Desktop and Claude Code |
| [docs/support-chat.md](docs/support-chat.md) | **For support engineers:** discuss a ticket with Claude, set-up and questions to ask |
| [docs/mcp-configs/README.md](docs/mcp-configs/README.md) | Connect Claude or Google Antigravity to the MCP server |
| [packages/setup/README.md](packages/setup/README.md) | **Set up with one program:** connect, examine and repair, remove |
| [docs/adr/README.md](docs/adr/README.md) | **All decision records:** summaries of ADR-001 to ADR-010, links to [ADR-011 (licence)](docs/adr/ADR-011-core-license.md) and the later ones |
| [docs/decoding-stages.md](docs/decoding-stages.md) | Which safety rule reads which form of a message's text |
| [docs/adr/ADR-014-daily-money-limit.md](docs/adr/ADR-014-daily-money-limit.md) | **ADR-014 (proposed, not in use):** a daily limit for paid model calls, and what it cannot see |
| [docs/release-a-picture.md](docs/release-a-picture.md) | **Pictures (off by default, test tickets only):** an engineer releases one screenshot for Claude |
| [docs/ticket-changes.md](docs/ticket-changes.md) | **Ticket changes (off by default):** status, priority, group or person, only after a person approved the change |
| [docs/threats.md](docs/threats.md) | What can happen, what protects against it, which test proves it |
| [docs/not-proven-yet.md](docs/not-proven-yet.md) | What nobody has tried so far, who settles it and before which event |
| [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) | How to contribute, how to report a vulnerability |
| Package notes | [adapter-sdk](packages/adapter-sdk/README.md) · [storage-sqlite](packages/storage-sqlite/README.md) · [core](packages/core/README.md) · [mcp-server](packages/mcp-server/README.md) · [evals](packages/evals/README.md) · [ticket-sim](packages/ticket-sim/README.md) · [setup](packages/setup/README.md) · [testkit](packages/testkit/README.md) |

## Disclaimer

This software is given away free of charge, as is and without warranty. The [licence](LICENSE) applies; this text does not limit
the rights that it grants. No support, updates or availability are promised.

The software uses AI. Results can be wrong, incomplete or unsafe and need review by a person before use. It is not designed
for emergencies or for medical, legal, financial or other high-risk decisions. You choose which data goes to an AI provider.
You are responsible for data protection, your accounts and the terms of the connected services.

Anyone may use, change and share it under the MIT licence, privately or in a company.

## Licence

MIT, see [LICENSE](LICENSE) and [ADR-011](docs/adr/ADR-011-core-license.md). The osTicket plugin is a separate program under
GPL-2.0.
