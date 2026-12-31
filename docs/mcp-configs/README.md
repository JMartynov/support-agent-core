# Connecting Claude or Google Antigravity to the helpdesk (MCP, Mode B)

The `saf-mcp-server` package lets an engineer's own Claude Code / Claude Desktop or Google
Antigravity work on the helpdesk queue. **Your model is the brain** (your own subscription or key);
the server makes no LLM calls. It is a deterministic gateway: tenant and ACL scopes from your local
configuration, PII masking, SLA maths in code, a Grounding Verifier, a Policy Gate, optimistic
concurrency, duplicate-note protection and a Zero-PII audit trail. In this edition it writes
**internal notes only**, unless [customer replies](../customer-replies.md) are turned on; even then the
server can only prepare a reply, and a person approves and sends it outside the MCP server.

No Docker is needed. Everything runs on the engineer's laptop.

> **Try it on the HubSpot emulator first.** The `saf-adapter-hs` repository has a ready quick-start for Claude
> Code and Claude Desktop with synthetic tickets, no HubSpot account and a 5-step test script:
> [`saf-adapter-hs/docs/claude-mcp-quickstart.md`](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/claude-mcp-quickstart.md).
> This page stays adapter-neutral (ADR-012).

## 1. Install

Requirements: Python 3.11+ and [uv](https://docs.astral.sh/uv/).

The server ships without a helpdesk adapter (ADR-012). Install it together with the adapter plugin
for your helpdesk (`<adapter plugin>`: for HubSpot the `saf-adapter-hs` distribution from the
`saf-adapter-hs` repository; for osTicket the `adapter-osticket` plugin, with an example in `examples/claude-mcp/`):

The [README](../../README.md#quick-start) shows the installation from the files of a release. The packages are not on a
package index: never install them by name alone, because somebody else could register the names. Developers can run the server
from a checkout instead: `uv run --directory <path to the adapter's repository> saf-mcp-server --config …`.

## 2. Configure `saf.yaml`

```yaml
adapter:
  plugin: <adapter plugin>        # the name the plugin registers, e.g. hubspot
  settings: {}                    # passed to the plugin unchanged; see the plugin's README
                                  # (plugins resolve their relative paths against the working directory)
core:
  knowledge_visibility: internal  # what search_knowledge may return at most
  policy_files: [policy.yaml]     # topics, stop topics, mandatory fields, keyword signals
  memory:                         # optional: short summaries of a customer's earlier tickets; see below
    enabled: false
    keep_days: 30                 # 1 to 365, counted from the last time that a summary was written
mcp:
  tenant_id: my_team              # never chosen by the model
  acl_scopes: [support]           # tickets with another ACL scope are not found
  staff_ref: engineer_1           # optional opaque staff id (no e-mail or name), audit trail; for "my tickets" it
                                  # must be the helpdesk's own id of the engineer
  database: saf_mcp.sqlite        # local ledger, audit trail and knowledge index
  token_env: SAF_MCP_TOKEN        # HTTP only: name of the environment variable with the token
  allowed_origins: []             # extra browser origins for HTTP (loopback is always allowed)
  allowed_hosts: []               # HTTP Host names besides loopback; required for --host 0.0.0.0
  knowledge_refresh_min: 15       # re-sync the local knowledge index after this many minutes
  handover_draft: false           # true: the hand-over note also shows the unapproved draft reply.
                                  # Without it only when nothing but the unknown topic stops the reply
  max_handover_notes: 5           # [proposed] hand-over notes per ticket state and reason, 1 to 20; later ones name the earlier.
                                  # At most 20 per ticket, but the first of a new ticket state is always written.
                                  # At a limit the text is not stored: the engineer adds it by hand
  # test_ticket_allowlist: ["101"]  # for test runs only: no other ticket can be opened; see below
  ticket_search:                  # optional: find, list and count tickets
    enabled: false
    max_per_minute: 20            # searches and counts per minute of this server process
    waiting_limit_min: 480        # optional: your own limit; who waits longer comes first with sort next
  sources:                        # optional: internal sources of this computer; none by default
    <name>:                       # the name Claude sees, e.g. handbook
      plugin: <installed plugin>  # entry point group saf.sources; other keys go to the plugin
  attachments:                  # optional: read attached logs, with or without support_chat; off unless enabled
    enabled: false
    folder: saf_attachments     # on this computer
    keep_days: 7                # 1 to 30
    closed_statuses: []         # status ids of closed tickets: their files are deleted; no placeholders
    known_problems_file: known_problems.yaml   # optional: problems with id, meaning, all_of (plain texts), status
    hide_passwords: false       # true: best effort to hide passwords and keys; false: files go to the model as they are
  company_rules:                # optional: your own working rules for Claude, with or without support_chat; see below
    - id: empty-form
      text: If the form is empty, ask the customer one open question.
      stages: [intake, first_response]   # optional; left out: every stage
  support_chat:                   # optional: the staff support chat; leave out to switch it off; {} = no stages
    write_only_to_open_ticket: true   # notes and replies only on the ticket that the chat is open for
    stages:                       # helpdesk status id -> stage; ids in quotes; other statuses: who wrote last
      "<status id>": intake       # first_response, waiting_on_us, technical_investigation,
                                  # waiting_on_customer, closing
article_drafts:                   # optional: a correction in the chat becomes a draft article; see docs/article-drafts.md
  enabled: false
  # approver_file: saf_approvers.json   # default: the file of customer_replies
```

**Company rules.** `company_rules` is the place for your own way of working, for example what to do with an advertisement,
an empty form or a duplicate ticket. Internal articles are only data for Claude, so a procedure written there may not be
followed.

- **When Claude sees them:** with the support chat at the end of its guide; without it with every `read_ticket`
  that names no parts or asks for the part `guide`, which costs a few hundred tokens each time. Claude does not see them
  when it asks only for other parts. The older place `support_chat.company_rules` still works; use only one.
- A rule is a request to Claude, not a check: Claude usually follows it, but nothing enforces it. **It cannot switch off a
  check of the server**, such as the approval by a person, refused wording, access rules or the kill switch.
- Rules come only from this file and are read when the server starts. Review a change like code: whoever can edit the file
  can tell Claude what to do in every chat. A model that can edit files on this computer could do that too, so keep the file
  where only the administrator may write.
- At most 30 rules with 300 characters each, one line per rule, each with its own `id` (a small letter first, then small
  letters, digits, `-`, `_`).
- **Keep them short: together about 1,300 characters** when all tools are on, a little more with fewer tools. The guide and
  the rules share one tool result of limited size with the news of the ticket. A letter outside ASCII can count
  as up to four characters. The server measures this at the start and does not start when the rules are too long; the
  message says by how much.
- The server also does not start if a rule holds an e-mail address, a phone number, a secret, an image or hidden characters,
  or a phrase known from attacks on a model. The error names the place, not the text. This helps against mistakes. **It does not
  protect against a harmful rule**, which can be written in many other words; only the review of the file does.
- The rules go to the model. Do not put anything confidential into them.

**Waiting times.** The part `times` of `read_ticket` needs to know who has to act in each helpdesk status. Name every status id
in one of three lists of a policy file:

```yaml
waiting_staff_statuses: ["<status id>"]    # the customer waits for us
waiting_client_statuses: ["<status id>"]   # we wait for the customer
not_waiting_statuses: ["<status id>"]      # nobody waits, for example Closed
```

If a ticket spent a minute or more in statuses that no list names, or its status history is missing or has a gap, both waiting times are
unknown: `null` in the tool result, "unknown" in notes. Unknown does not mean that nobody waited or that the ticket is in
time. A list replaces its default. The defaults are words, not ids; `not_waiting_statuses` defaults to `closed`,
`resolved` and `archived`. Policy files without the third list stay valid, but a ticket that was closed under another id
then has an unknown waiting time until you add it.

Use **absolute paths** in `adapter.settings`: the core resolves its own paths (`core.*` files,
`mcp.database`) against the directory of `saf.yaml`, but a plugin resolves its paths against the
server's working directory, and with stdio that is whatever directory the client (Claude Code,
Claude Desktop) starts the server in.

Secrets (helpdesk API keys, the MCP token) never go into this file: plugins read them from
environment variables named in their settings.

## 3. Choose a transport

| Transport | Start | Use with |
| --- | --- | --- |
| stdio | the client launches `saf-mcp-server --transport stdio --config …` | Claude Code, Claude Desktop |
| Streamable HTTP | you run `saf-mcp-server --transport http --config …` (binds `127.0.0.1:8765`) | Antigravity, Claude Code |

Streamable HTTP rules: binds to `127.0.0.1` (another address needs `--allow-non-loopback` and prints
a warning); requests from an untrusted browser `Origin` or a foreign `Host` get HTTP 403; every
request needs `Authorization: Bearer <token>` (HTTP 401 otherwise). The legacy HTTP+SSE transport is
not offered. Create a token (at least 32 characters) and export it before starting the server:

```bash
export SAF_MCP_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
saf-mcp-server --transport http --config ~/saf/saf.yaml
```

**One server is for one person.** The token opens the server; it does not say who is asking. Every client works with the rights
of the one configuration, and the records name that one person. Start a server of its own, with its own configuration and token,
for each person, and never share a token.

With stdio, stdout carries only MCP JSON-RPC; the banner and logs go to stderr.

The server does not start (exit code 2) when the key for approved replies or changes is in its environment. The message
names the variable. Remove it from the terminal or program that starts your client, and set it only for the approver.

## 4. Connect the client

Server names in the examples (`support-agent`, `support-agent-http`) are free to choose; plugins may
ship their own ready-made entries (e.g. `support-agent-hubspot-emulator` in `saf-adapter-hs`).

**Claude Code** - copy the entry you need from [`claude_mcp.example.json`](claude_mcp.example.json)
into the project's `.mcp.json` (stdio with the installed program, on Windows `.venv/Scripts/saf-mcp-server.exe`, or local HTTP with `${SAF_MCP_TOKEN}` taken from
your environment). Product skills go to `.claude/skills/<skill-name>/SKILL.md` in the project (or
`~/.claude/skills/` for all projects).

**Claude Desktop** - use the stdio entry (`command` / `args`) in Claude Desktop's MCP
configuration file.

**Google Antigravity** - copy [`mcp_config.antigravity.example.json`](mcp_config.antigravity.example.json)
into Antigravity's MCP configuration. It uses `serverUrl` and `headers.Authorization`, not
`httpUrl` / `sseUrl`. The file holds your token in plain text, so **prefer the global (per-user)
MCP configuration**, which lives outside every repository; its exact location depends on your
Antigravity version (check its documentation - we have not verified it). If you use the workspace
file `.agents/mcp_config.json` (the location named in the specification), keep it out of git
with this line in the workspace's `.gitignore`:

```gitignore
# local MCP client configuration with a Bearer token - never commit
.agents/mcp_config.json
```

Product skills go to `.agents/skills/<skill-name>/` (workspace) or `~/.gemini/config/skills/`
(global). These paths are taken from the specification; check them against the documentation
of your Antigravity version.

Replace every `REPLACE_WITH_…` value. Never commit a real token; if one was committed, create a new
token (the old one is compromised) and restart the server with it.

## 5. Product skills

The skills in [`skills/`](../../skills) are plain, readable Markdown (no hidden network calls):

| Skill | Purpose |
| --- | --- |
| `ticket-triage` | Topic, priority, missing facts, attached files and the recommended next action → internal note |
| `ticket-reply-draft` | Staff-only reply draft from verified knowledge |
| `ticket-l1-l2-handoff` | Handoff card and dry-run change plan |
| `ticket-handover` | Hand-over to a colleague (asked, tried, promised, next step) and shift summary |
| `ticket-sla-audit` | SLA risk from the server's deterministic minutes |
| `ticket-weekly-digest` | Read-only weekly summary |

They work with every connector. Until 2026-12-23 they had osTicket in their names. If you installed them before that,
remove the five old folders from your skills folder and copy the new ones; otherwise Claude finds each skill twice.

| Old name | New name |
| --- | --- |
| `osticket-triage` | `ticket-triage` |
| `osticket-rag-draft` | `ticket-reply-draft` |
| `osticket-l1-l2-handoff` | `ticket-l1-l2-handoff` |
| `osticket-sla-audit` | `ticket-sla-audit` |
| `osticket-weekly-digest` | `ticket-weekly-digest` |

Together they stay far below Antigravity's 20,000-token skill budget (checked by a test).

## 6. The tools

A model reads every tool description for the whole session, so there are few tools and each covers one purpose. All
descriptions and inputs together stay below 10,000 characters (checked by a test).

| Tool | What it does | When it exists |
| --- | --- | --- |
| `read_ticket` | One ticket, from one read of the helpdesk. `parts` chooses: `messages`, `times`, `customer` (these three without `parts`), `history`, `values` (names and ids of groups, statuses, priorities, categories), `other_tickets` (at most 10 other tickets of the customer or the organisation, if the helpdesk can tell them), and, where switched on, `files`, `replies`, `stage`, `guide` | always |
| `search_knowledge` | Approved help articles | always |
| `write_note` | Internal notes only. `kind`: `draft` (triage, staff-only draft, handoff card), `handover` (gives the ticket to a person), `article` (only with `article_drafts`: a draft article, nothing in the ticket), `second_level` (always a plan; nothing in the ticket changes), and `note` with the support chat | always |
| `find_tickets` | Find, list or, with `count_by: "status"`, count tickets; at most 10 per page | `mcp.ticket_search.enabled` and an adapter that offers it |
| `open_ticket_file` | Downloads one attached file and searches it. The client should ask before each use | `mcp.attachments.enabled` |
| `prepare_customer_reply` | Checks and stores a text for approval; sends nothing | `customer_replies.enabled` |

- **Each part and each kind keeps its own checks and its own size limit.** A part that cannot be read is named in
  `not_available`; the others are still complete.
- **Fields of another kind are refused** before anything is recorded, with the list of accepted fields.
- **Ledger and audit trail** keep the action names from before the grouping (for example `queue_for_human_approval`), so
  notes written by earlier versions are still found.
- **Loading:** `read_ticket`, `search_knowledge` and `find_tickets` carry `_meta: {"anthropic/alwaysLoad": true}`. A client
  that loads tools on demand keeps them from the start.

**Customer replies.** `prepare_customer_reply` hands the ticket to a person when it touches a stop topic; doubtful wording
comes back as labels, and only the person can confirm it. The part `replies` shows the state. There is no approve or send
tool: see the [approver runbook](../customer-replies.md).

**Support chat.** `mcp.support_chat` adds the parts `stage` (read without `parts` too) and `guide`, the kind `note` and the
prompt `discuss_ticket`: see [the support chat guide](../support-chat.md). The guide with the company's rules comes with the
prompt, or once with the part `guide` where a client offers no prompts.

**Attached files.** `mcp.attachments` adds the tool `open_ticket_file` and the part `files` of `read_ticket`, and nothing of
the support chat. The adapter needs its own switch for downloads. Claude opens a file only when the engineer asked for it in
this session; the server cannot check that, so **leave the section out where no person gives the tasks**. The older place
`mcp.support_chat.attachments` still works. With both places the server does not start: keep `mcp.attachments`.

**One released picture.** Pictures are refused. With `picture_release.enabled` (top level of `saf.yaml`, test tickets only) a
person can release one with `saf-cli picture release`, and `open_ticket_file` then returns it as an image. While this is on,
the tool has no output schema and answers in text blocks: [Release one picture](../release-a-picture.md).

**One ticket at a time**. A ticket chat writes notes, hand-overs, plans and prepared replies only to the ticket
it is open for; every ticket can still be read. The prompt `discuss_ticket` opens a ticket by the number that people see;
the first read that shows this number tells the id. Where a helpdesk has numbers of its own (osTicket), a typed text can
be the id of another customer's ticket. Such a ticket is not opened: a write fails with `TICKET_NOT_CONFIRMED` until the
engineer confirms it and Claude reads it with `open_for_writing`. While none is open, `read_ticket` also opens one with the part `guide`, with `stage` named in `parts`, or with
`since`; without them it opens nothing. **To move on to another ticket** there is one step: `read_ticket` with
`open_for_writing: true`, which Claude may use only when the engineer asked to work on that ticket. (The prompt moves on
too.) After a merge the chat follows to the ticket that remains. A write to another ticket fails with
`OTHER_TICKET_IS_OPEN`, which names the open ticket and the next step. The audit trail records it
(`write_to_other_ticket_refused`), and every move with the reason (`open_ticket_changed`) and the ticket before, if a read
had confirmed one. After such a step the answer says in `writing` that the chat now writes to this ticket.

- **It prevents mistakes, not intent:** the server cannot see whether the engineer or only Claude wanted the next ticket.
  The audit record of each move shows it afterwards.
- The open ticket belongs to the server process and is not stored. Chats that share one process (such as several chats in
  Claude Desktop, or clients of one HTTP server) share it: a chat whose ticket is no longer the open one is refused, and its
  engineer has to ask for the ticket again. After a restart nothing is open, and as without a ticket chat every ticket can
  be written, until one is opened.
- `write_only_to_open_ticket: false` switches it off, for example for runs that work through many tickets in one chat.

**Ticket search** shows only tickets inside `acl_scopes` and those without a scope, and says what was searched. While it is
on, `prepare_customer_reply` refuses a text that repeats another ticket shown in this server process
(`text_from_another_ticket`). It cannot recognise a retelling in other words, so the approver still checks for it.
After very many tickets the memory for this check is full; replies are then refused (`other_tickets_not_checked`) until the
server is restarted. Failed and refused searches are in the audit trail too, without the search text.

**Memory of earlier tickets** (`core.memory`). When switched on, the server keeps the summary of a hand-over, of a draft or
of a card for the second level, and of a finished automatic run in the same database: at most 400 characters, masked,
with the helpdesk's id of the customer. The part `other_tickets` then shows up to three of them for the same customer.

- The helpdesk is asked each time which tickets belong to the customer and may be seen; only for these a summary is shown.
- It may be out of date and is no proof: Claude is told to read that ticket first. A reply that copies it is refused
  like any text from another ticket. Rewording is not recognised, so the person who approves the reply checks for it.
- Nothing is kept of a ticket with hidden instructions or of text that repeats another ticket shown before, also if it is
  only a common phrase. After very many other tickets nothing more is kept until the server is restarted. Nothing is kept
  of a customer whose id looks like an e-mail address or a phone number.
- It is personal data. `saf-cli gdpr delete-subject` erases it. Close chats about this person first: what
  such a chat hands over later is kept again. Expired summaries are deleted when the next one is kept.
- Switching the memory off hides the summaries but does not delete them. To delete all of them, stop the server and run
  `saf-cli memory purge-expired` with a `--now` further ahead than `keep_days`. **This deletes everything of the
  tenant that expires by then**, also stored conversations, and cannot be undone.
- Use one `tenant_id` for each helpdesk: customers and tickets are told apart only by the helpdesk's ids.
- If it cannot be read or written, the work on the ticket goes on without it.

With `mcp.sources` there is one more read tool, `ask_internal_source`, for all sources together. A source is a plugin
from a private package (`saf_adapter_sdk.sources`): it answers questions and may examine a downloaded file of the ticket.
Its answers are for staff: a note may use them, but `prepare_customer_reply` refuses a text that repeats them
(`text_from_an_internal_source`). A retelling in other words is not recognised, so the approver checks for it. A source that
is named but not installed stops the start. The audit trail records the source and the ticket, not the question.

**What next?** `find_tickets` with `sort: next` answers "What should I take next?". Code calculates the order, Claude
only explains it. Tickets whose last word is our answer come last. The others are ordered: overdue (marked by the helpdesk,
or the due time has passed), waiting longer than `waiting_limit_min`, waiting, not known. In each group the higher priority
comes first, then the longer wait. Every place has its reason, and an unknown waiting time stays unknown. One call lists up
to 50 open tickets and reads at most 20 of them, higher priority first, then the longest unchanged; the answer says how
many were examined and how many could not be read. Known priority names: Emergency, Urgent, Critical, High, Medium, Normal and Low; any other name counts
as normal, and the reason says so.

**Colleagues.** `read_ticket` shows in `staff_activity` whether the ticket has an owner (you, a colleague, a team, none), and
when staff last wrote a reply or a note, never a name. Our agent's own notes do not count. Nor do replies sent from
this installation. If that was in the last
`mcp.colleague_recent_min` minutes (default 60) and not by the engineer of `mcp.staff_ref`, a hint asks Claude to say so
first. It cannot show who is looking at the ticket now.

**A ticket is not found, but you can open it in the helpdesk?** Every tool answers `NOT_FOUND` for a ticket that does not
exist and for one outside `acl_scopes`, so nobody learns which hidden tickets exist. The administrator finds
the reason in the server's log (`ticket not shown: acl_scope_denied` or `not_found`) and in the audit trail
(`ticket_access`). For `acl_scope_denied`, correct `mcp.acl_scopes` and restart the server.

**Test runs**. `mcp.test_ticket_allowlist` limits a server to the tickets of a test, so that a wrong id or an
instruction inside a ticket cannot reach another ticket of a shared test portal. Leave it out in normal use.

- A list of exact ids, in quotes. `[]` refuses every ticket. `null` or an id that is not valid stops the start.
- Every tool with a `ticket_id` answers `TICKET_NOT_IN_TEST_ALLOWLIST` for another ticket and sends no request to the
  helpdesk. The audit trail gets one entry (`ticket_access`, action `ticket_refused`) with the tool, the ticket id and the code.
  Only 1 to 15 digits are recorded as an id [proposed]; any other text could be about a customer and becomes `not a ticket
  id`. So ids with letters are not named there, and a phone number typed without spaces or signs is.
- At the start the server's log warns with the number of tickets.
- `find_tickets` and the part `other_tickets` of `read_ticket` leave out every other ticket. They always say that a test list
  is set and that tickets of the test can be missing, never whether or how many others were left out. `find_tickets` gives no
  `next_cursor`: it reads up to 10 pages of 50 tickets itself, so on a large helpdesk use filters or the ticket id.
  `other_tickets` looks only at the first 11 tickets. `count_by` answers `COUNT_NOT_IN_A_TEST`, because the helpdesk would
  count all tickets.
- Duplicates and merged tickets are named only if they are in the list. If a ticket was merged into another one, both ids must
  be in the list.
- It only narrows: access scopes and all other checks stay. The helpdesk still sends the found tickets to the server, which
  drops them before anything reaches the model. **Not covered** are help articles.

No tool accepts `tenant_id` or `acl_scopes`; a call that passes them is refused. Two engineers
working on the same ticket from two laptops get the same deterministic `correlation_id`, and the
server asks the helpdesk for an existing note with it before writing, so only one note is created.
A write whose outcome is unknown returns `UNKNOWN_OUTCOME`; it is never re-sent. While the
outcome can still be settled, `next_step` asks the client to call again with the same arguments
after a short wait (that call only checks); after the reconcile window it asks a human to check
the ticket.
