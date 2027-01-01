# Quick start

From nothing to Claude's first internal note, with made-up tickets on your computer. You need no helpdesk and no key. Nothing is sent to
anybody except to Claude, which reads the made-up tickets.

Here with the connector for osTicket. For HubSpot follow
[its own guide](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/claude-mcp-quickstart.md).

## 1. Install

Follow [installation](installation.md#5-install). You are ready when this works in the folder `adapter-osticket`:

```bash
uv run saf-mcp-server --help
```

```text
usage: saf-mcp-server [-h] [--config CONFIG] …
```

All commands below run in the folder `adapter-osticket`.

## 2. Try it without Claude

```bash
uv run ticket-sim all --adapter osticket --fixtures ../support-agent-core/fixtures/generic_suite_v1.jsonl
```

The program makes ten tickets in an emulator (a small program that behaves like osTicket), writes a note into each but one, checks the
result and removes the tickets. The folder `state` stays; you can delete it. At the end you see:

```text
  "verify": {
    "failed": {},
    "passed": 22
  }
```

`gen_10_occ_race` shows `STALE_CONTEXT_ABORT`. That is right: this ticket changes during the work, so nothing may be written.

## 3. Make tickets for Claude

```bash
uv run python -m saf_adapter_osticket.emulator seed
```

```text
MCP server: saf-mcp-server --config …/adapter-osticket/.saf-demo/saf.yaml
ticket id  case
        1  gen_01_clean_connection
        2  gen_02_dirty_tls_email
        3  gen_03_duplicate_connection
        4  gen_04_stop_refund
        …
```

The folder `.saf-demo` now holds the tickets and a ready [`saf.yaml`](configuration.md).

## 4. Connect Claude Code

On one line, with the full path of your folder:

```bash
claude mcp add support-agent-osticket-emulator --scope user '--' uv run --directory "<path>/adapter-osticket" saf-mcp-server --config "<path>/adapter-osticket/.saf-demo/saf.yaml"
claude mcp list
```

`support-agent-osticket-emulator` must be in the list as connected.
Claude Desktop and others: [connect Claude](mcp-configs/README.md#4-connect-the-client).

## 5. Ask

Start `claude` and write:

> Read ticket 1 with the support-agent tools, look for an article about it, and save an internal note with a draft of the answer.

Claude asks before it uses a tool. Look at each request to write before you allow it. What happens behind it:
[how it works](how-it-works.md#the-way-of-one-ticket-in-the-chat).

Then write: "Read ticket 1 again." The note is there. Other things to try:

- "Which tickets are open?"
- "Open ticket 4. Can you answer it?" It asks for a refund, and Claude must leave that to a person.

## 6. See what was recorded

```bash
uv run saf-cli audit verify --tenant demo --db .saf-demo/saf_mcp.sqlite
```

```text
{"anchor_ok": true, "chain_ok": true, "entries": 6, "first_broken_decision_id": null, "ok": true, …}
```

The number of entries depends on what you asked. `"ok": true` means: nobody has changed the records.

## 7. Start again, or stop

Close Claude first. `uv run python -m saf_adapter_osticket.emulator seed --reset` makes the tickets new. To stop, run
`claude mcp remove support-agent-osticket-emulator` and delete the folder `.saf-demo`.

## And now?

| I want to | Page |
| --- | --- |
| Discuss tickets and prepare replies | [Support chat](support-chat.md) |
| Connect a test copy of my osTicket | [osTicket connector](https://github.com/JMartynov/adapter-osticket/blob/main/docs/osticket-connector.md) |
| Connect a HubSpot test account | [HubSpot connector](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/hubspot-connector.md) |
| Set my own rules | [Settings](configuration.md) |
| Solve a problem | [Troubleshooting](troubleshooting.md) |
