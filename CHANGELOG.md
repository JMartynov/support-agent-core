# Changelog

## 0.1.0 (not released yet)

The first public version.

- `docs/errors.md` explains every message and what helps; the README names use cases and how to report an error.
- **For authors of connectors (adapter API 2.5):** `update_metadata(mode="apply")` is deprecated and must be refused with
  `CapabilityNotSupportedError`, because it knows no approval. The conformance check CONF-29 demands it. Approved changes
  go through `apply_metadata_change`; the mode goes with version 3.0. New and optional is `WriteNotSentError`: no byte of a
  write left, for example because no connection could be opened (CONF-30). CONF-31 changes a ticket between two pages of `pull_changes`; name a
  configuration with two pages as `changes_config`, otherwise the report says "not checked".
- **Works with** osTicket 1.16.6, 1.17.9, 1.18.1 and 1.18.5, and with HubSpot Service Hub, each through its own adapter.
- A repeated `support-agent setup` no longer asks for rules that it would not store, and explains when the helpdesk stops
  answering in the middle; nothing is stored then. With several helpdesks installed, each command that is shown names the one
  meant. `doctor` finds a setting that was deleted from `saf.yaml`, and stores no refused key if the helpdesk shows its keys
  again (`shows_keys_again`). It warns when the rules may come from another account (`account_setting`).
- **Only the support tools:** in the folder that `support-agent setup` makes, Claude Code may use nothing else, also no tool that
  a later version brings. Before, tools that send a message or start a run were not on the list of forbidden ones, so only
  Claude Code's own question stood before them. `support-agent doctor --fix` updates an existing folder.
- **Set up with one program:** `support-agent setup` connects a helpdesk with Claude Code in a terminal, VS Code or a JetBrains
  IDE, `doctor --fix` finds and repairs problems, `undo` removes everything ([guide](packages/setup/README.md)). A connector
  joins with an optional setup class.
- **For engineers:** read a ticket with Claude, find and list tickets, search the knowledge base, save internal notes and
  hand-overs, discuss a ticket in the support chat, read attached log files (off by default).
- **With a person's approval, off by default:** customer replies (test recipients only) and changes of status, priority,
  group or person.
- **One screenshot for Claude,** off by default and for test tickets only: an engineer looks at it and releases it outside the
  chat ([guide](docs/release-a-picture.md)).
- **From a correction to an article,** off by default: Claude stores what an engineer corrected as an internal draft. It is
  found only after a registered approver has approved it with a passphrase ([guide](docs/article-drafts.md)).
- **Judge calibration:** limits for missed mistakes and for refused good answers, with a reason for each limit that failed.
- **Labels for the judge:** fifty made-up answers and a small program with which two people label them, compare their labels
  and prepare the calibration ([guide](packages/evals/README.md)). No labels exist yet.
- **Rights per approver:** replies, kinds of doubtful wording, ticket fields, pictures, articles, registering others. At
  least one approver always has every right. An approver file from before needs `saf-cli reply confirm-rights` once per
  person, the first one with `--may all`; an older program refuses the new file.
- **For test runs on a shared helpdesk:** with `mcp.test_ticket_allowlist` the search, the work list and the part `other_tickets`
  show only the listed tickets; duplicates and merged tickets are named only if listed; counting is refused ([details](docs/mcp-configs/README.md)).
- **For the person who runs it:** `saf-cli health` names each ticket that needs a person, with the command that settles it,
  and shows totals of approvals in the last seven days, never per person and nothing below five.
- **Cases for a person,** off by default: `saf-cli case` stores each ticket that needs a person until it is settled, records
  who took it, and can write one internal note about it ([runbook](docs/runbook.md#store-the-cases-and-tell-a-person)).
- **Safety:** access rules per ticket, masking of recognised personal data in ticket text, checks of every cited article,
  no second note after a repeated request, audit trail without ticket text, off switch.
- **The same rules everywhere:** the automatic run and the chat judge a ticket alike, amounts are compared as a whole, copied
  text of an internal article is refused, and switching the AI off or the time limit also stops a run in progress
  ([ADR-016](docs/adr/ADR-016-what-both-ways-check.md)).
- **An unknown name in a policy file stops the start** and names the file and similar names; own remarks begin with `x_`.
- **After a restored backup** an open reply or ticket change is looked for in the helpdesk, and a person settles what is not
  found there.
- **Articles from the helpdesk** that look like an instruction to an AI wait for a person (`saf-cli kb held`, `kb clear`).
- **The automatic run** uses the form fields of the customer, and a failed search is reported as a failure.
- **Drafts** take links and articles only from articles and our own people, never from the customer. The draft of an automatic
  run is searched for risky topics as well, and a helpdesk without internal notes gets a case for a person instead of a note.
- **For contributors:** `python -m saf_testkit.check` runs every local check and stores the result; git can ask for it before a
  push ([how](packages/testkit/README.md#all-local-checks)).
- **To try it out:** made-up tickets and an emulator for each helpdesk come with the packages.
- **Clearer records:** the hash of the connector's settings is recorded, older programs refuse newer database files, cut texts
  carry a mark, and the report of the unattended demo shows the AI judge apart from the program's own checks.
- **Deletion of a person** also removes the data that finds duplicates, which now ends after 30 days
  ([what is stored](docs/stored-data.md)).
- **Releases:** the job stops without the results of the slow tests for the released code, and a guide describes the order and the
  way back ([maintaining](docs/maintaining.md)). A connector can name the lowest interface that it needs.
