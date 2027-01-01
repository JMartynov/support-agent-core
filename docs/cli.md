# All commands

Every command of this repository, with its options, defaults, exit codes and an example. A test compares the commands
and options of `saf-mcp-server`, `support-agent`, `saf-cli` and `ticket-sim` with the programs. It does not check defaults, exit codes,
examples, the programs for development and the scripts.

| Program | For whom | What it does |
| --- | --- | --- |
| [`saf-mcp-server`](#saf-mcp-server) | Claude starts it | The server with the [tools](tools.md) |
| [`support-agent`](#support-agent) | Support engineer | Connects a helpdesk with Claude, finds and repairs problems |
| [`saf-cli`](#saf-cli) | Administrator, approver | Checks, approvals, clean-up. Claude cannot use it as a tool |
| [`ticket-sim`](#ticket-sim) | Developer | Plays made-up tickets through a connector |
| [`python -m saf_testkit…`](#programs-for-development) and [`scripts/`](#scripts) | Developer | Tests and checks of this repository |

**How to start them.** In a checkout, write `uv run` in front and work in the folder of the connector, for example
`adapter-osticket`: `uv run saf-cli health --config .saf-demo/saf.yaml`. The folder `support-agent-core` alone has no connector.
How to install: [installation](installation.md).

**About the examples.** They were run on the emulator of osTicket with made-up tickets. Paths and long ids are shortened. Every
command also has `--help`.

## saf-mcp-server

Starts the MCP server. MCP (Model Context Protocol) is the way in which Claude calls tools of other programs. Normally Claude
starts this program itself ([how to connect](mcp-configs/README.md)).

| Option | Meaning | Default |
| --- | --- | --- |
| `--config FILE` | Path of `saf.yaml` | The variable `SAF_CONFIG` |
| `--transport stdio\|http` | `stdio`: Claude starts the server. `http`: you start it and clients connect | `stdio` |
| `--host ADDRESS` | Only `http`: address to listen on | `127.0.0.1` |
| `--port NUMBER` | Only `http`: port. The path is `/mcp` | `8765` |
| `--allow-non-loopback` | Only `http`: allow an address that other computers can reach. Prints a warning | off |
| `--chat-link TICKET` | Print a link that opens the Claude desktop app for this ticket, then end | – |
| `--delete-attachments` | Delete all downloaded files of this configuration, then end | – |

Exit codes: `0` ended normally, `2` not started; the line on the screen says why. Exit `1` with a Python traceback is a fault of the
program.

```console
$ saf-mcp-server --config saf.yaml --delete-attachments
0 files deleted
$ saf-mcp-server --config saf.yaml --chat-link 4711
claude://claude.ai/new?q=Discuss%20ticket%204711%20with%20me.%20Use%20the%20support-agent%20tools%3A%20…
$ saf-mcp-server --config saf.yaml --transport http
saf-mcp-server: environment variable SAF_MCP_TOKEN is not set (HTTP needs a token)
```

With `http`, every request needs the token, at least 32 characters. Without the right token the answer is HTTP 401, from a foreign
host or web page HTTP 403. [How to make a token](mcp-configs/README.md#3-choose-a-transport).

## support-agent

Connects one helpdesk with Claude Code on this computer. It needs a connector that is installed in the same Python environment. More
about the way with and without Claude: [setup package](../packages/setup/README.md).

| Command | What it does | Options |
| --- | --- | --- |
| `support-agent setup` | Set everything up, step by step. It can be repeated at any time | `--with-claude` or `--without-claude`: skip the question whether Claude guides you |
| `support-agent connect` | Only the access to the helpdesk and the choice of test tickets | |
| `support-agent doctor` | Find problems. Each has a code, explained in [errors](errors.md#the-program-support-agent) | `--fix`: repair what is safe |
| `support-agent start` | Open Claude in this terminal | |
| `support-agent log` | Path of the log and its last 30 lines: steps and codes only | |
| `support-agent undo` | Remove the key and the files of the setup. Notes in tickets stay | |
| `support-agent serve` | The MCP server of this setup. Claude starts it, not you | |
| `support-agent guide` | The tools for the setup with Claude. Claude starts it, not you | |

Every command also takes `--helpdesk NAME`. It is needed only if several connectors are installed.

Exit codes: `0` done, `1` a problem; the last line says what to do next. `2` wrong arguments.

```console
$ support-agent doctor --helpdesk osticket

support-agent: nothing is set up yet.
Next: Run: support-agent setup
```

## saf-cli

For the person who looks after the system and for the people who approve. Answers are JSON, except the questions of the
interactive commands. Common options:

| Option | Meaning |
| --- | --- |
| `--tenant ID` | The `mcp.tenant_id` of `saf.yaml` |
| `--db FILE` | The database of the server, `mcp.database`, by default `saf_mcp.sqlite` next to `saf.yaml` |
| `--config FILE` | `saf.yaml`. For `reply`, `change`, `picture` and `kb` the default is the variable `SAF_CONFIG` |

**Interactive** commands ask questions and need a real terminal, for approvals at least 80 characters wide. Started by a script they
answer `{"ok": false, "refused": ["needs_an_interactive_terminal"]}` with exit code 1. That is on purpose: an approval must come from
a person. What a word behind `refused` means: [errors](errors.md#what-refused-means).

**Exit codes**, if a section does not say something else: `0` done, `1` refused or a problem was found, `2` wrong arguments,
configuration or database.

| Group | For |
| --- | --- |
| [`audit`](#saf-cli-audit) | The trail of decisions |
| [`health`](#saf-cli-health) | The daily check |
| [`dlq`](#saf-cli-dlq) | Automatic runs that failed too often |
| [`note`](#saf-cli-note) | Notes of which nobody knows whether they were written |
| [`case`](#saf-cli-case) | Tickets that need a person |
| [`reply`](#saf-cli-reply) | Approve and send customer replies |
| [`change`](#saf-cli-change) | Approve ticket changes |
| [`picture`](#saf-cli-picture) | Release one picture for Claude |
| [`kb`](#saf-cli-kb) | Draft articles and held articles |
| [`memory`](#saf-cli-memory), [`gdpr`](#saf-cli-gdpr) | Delete old data, delete one person |
| [`spend`](#saf-cli-spend) | Money for paid model calls |
| [`evals`](#saf-cli-evals) | Measure the quality |

### saf-cli audit

The audit trail is a chain: each entry holds a hash (a checksum) of the one before, so a changed or removed entry is noticed.

| Command | What it does | Options |
| --- | --- | --- |
| `audit verify` | Check the chain, and that no entry holds personal data | `--tenant`, `--db` (both needed), `--expected-head HASH`: this earlier end of the chain must still be there, `--expected-count N`: the chain may not be shorter |
| `audit show` | The records of one ticket, with version, rules and models that led to them | `--tenant`, `--ticket`, `--db` (all needed) |

```console
$ saf-cli audit verify --tenant demo --db saf_mcp.sqlite
{"anchor_ok": true, "chain_ok": true, "entries": 6, "first_broken_decision_id": null, "ok": true, "pii_violation_decision_ids": [], "tenant_id": "demo"}
```

Exit `1`: the chain is broken ([runbook](runbook.md#3-the-audit-chain-is-broken)), or `show` found no record. Exit `2`: also when the
tenant has no entries (`no audit entries for tenant`).

### saf-cli health

`saf-cli health` shows numbers of the last seven days and everything that needs a person. It only reads.

| Option | Meaning |
| --- | --- |
| `--config FILE` | `saf.yaml`. Replaces the two others |
| `--tenant ID`, `--db FILE` | Instead of `--config`; both together |

```console
$ saf-cli health --config saf.yaml
{"approvals": {"pictures": "too few", "replies": "too few", "ticket_changes": "too few"}, …, "needs_a_person": [], …, "ok": true, "problems": [], …, "tenant_id": "demo", …}
```

Exit `0`: nothing to do. `1`: look at `problems` and `needs_a_person`. `2`: could not be checked. Every field is explained in the
[daily check](runbook.md#the-daily-check).

### saf-cli dlq

The dead-letter queue: automatic runs that were set aside after repeated errors. The chat with Claude makes no such runs.

| Command | What it does | Options |
| --- | --- | --- |
| `dlq list` | List them, without ticket text | `--tenant`, `--db` (needed) |
| `dlq replay` | Let one be worked on again | `--run-id`, `--tenant`, `--db` (needed) |

```console
$ saf-cli dlq list --tenant demo --db saf_mcp.sqlite
[]
$ saf-cli dlq replay --tenant demo --run-id x --db saf_mcp.sqlite
{"ok": false, "error": "no dead-lettered run"}
```

Exit `1` of `replay`: this run is not set aside.

### saf-cli note

After a lost connection nobody knows whether a note arrived. These commands record what **you** saw in the ticket. They send nothing.

| Command | What it does | Options |
| --- | --- | --- |
| `note absent` | Chat: the note is not in the ticket, so Claude may write again. Interactive | `--tenant`, `--ticket`, `--by STAFF_ID`, `--db` (all needed) |
| `note open` | Automatic runs: list the notes with an open outcome | `--tenant`, `--db` (needed) |
| `note settle` | Automatic runs: record the outcome. Interactive | `--marker` from `note open`, `--by`, `--tenant`, `--db` and one of `--found`, `--missing` (all needed); `--ticket` if `note open` does not know it |

```console
$ saf-cli note open --tenant demo --db saf_mcp.sqlite
[]
```

A note must be older than five minutes. What to look at first: [runbook](runbook.md#2-it-is-unclear-whether-something-was-written).

### saf-cli case

Tickets that need a person, in a list of their own. Needs `human_cases.enabled`
([settings](configuration.md#human_cases), [how to use it](runbook.md#store-the-cases-and-tell-a-person)).

| Command | What it does | Options |
| --- | --- | --- |
| `case update` | Store new cases, close settled ones, tell a person. For a scheduler | `--config` (needed) |
| `case list` | The open cases, each with the command that settles it | `--config` (needed) |
| `case take` | Record that you look at a case. Interactive | `--config`, `--case ID`, `--by STAFF_ID` (needed) |
| `case close` | End a case that only a run knew. Interactive | `--config`, `--case ID`, `--by STAFF_ID` (needed) |

```console
$ saf-cli case update --config saf.yaml
{"new": 0, "not_told": 0, "open": 0, "problems": [], "settled": 0, "told": 0, "unreadable": []}
```

Exit `1`: a case is open, `health` found a problem, or the command was refused.

### Approvers

The groups `reply`, `change`, `picture` and `kb` have the same five commands for the people who approve. Each person has an opaque
staff id (no name) and a passphrase of their own. With the default settings all groups use one file, so each person is registered once.

| Command, here for `reply` | What it does | Options |
| --- | --- | --- |
| `reply register` | Add an approver. Interactive | `--approver ID` (needed), `--by ID`: who vouches; needed except for the first one, `--may RIGHT`: repeat it for each right, or `all` |
| `reply rights` | Replace everything that a person may do. Interactive, both persons are needed | `--approver` (needed), `--by`, `--may` |
| `reply confirm-rights` | Keep an entry from before the rights existed. Interactive | `--approver` (needed), `--may` |
| `reply unregister` | Remove an approver. Interactive | `--approver` (needed), `--by` |
| `reply approvers` | Who is registered, and what the file says they may do | |

All take `--config`. The names of the rights: [what an approver may do](customer-replies.md#what-an-approver-may-do).

```console
$ saf-cli reply approvers --config saf.yaml
[]
```

### saf-cli reply

Customer replies that Claude prepared. Off by default. The whole way: [customer replies](customer-replies.md).

| Command | What it does | Options besides `--config` |
| --- | --- | --- |
| `reply list` | Prepared and past replies, never their text | `--ticket ID`: only this ticket |
| `reply approve` | Read one reply, approve and send it. Interactive | `--reply-id`, `--approver` (needed) |
| `reply test-approve` | Approval by a script, for test targets only and only if switched on | `--reply-id` (needed) |
| `reply check` | Look for a reply whose outcome is open. Never sends | `--reply-id` (needed) |
| `reply resolve` | Record what the helpdesk shows for an `AMBIGUOUS` reply. Interactive | `--reply-id`, `--approver`, `--outcome delivered\|not-delivered` (needed) |
| `reply status` | One reply and the steps that it has passed | `--reply-id` (needed) |
| `reply edit` | Replace the text by a file. Sends nothing | `--reply-id`, `--text-file FILE` (needed): UTF-8, at most 64 KiB |
| `reply reject` | Refuse a reply with a reason | `--reply-id`, `--reason LABEL` (needed): small letters, digits and `_`, such as `wrong_answer` |
| `reply cancel` | Withdraw a prepared reply | `--reply-id` (needed) |
| `reply purge` | Remove expired texts and old rows | |

The five commands for [approvers](#approvers) with `--approver`, `--by` and `--may` belong to this group, too.

```console
$ saf-cli reply list --config saf.yaml
[]
$ saf-cli reply cancel --reply-id x --config saf.yaml
{"ok": false, "refused": ["unknown_reply"]}
```

Exit `1`: refused, or it is not proven that the reply was sent.

### saf-cli change

Changes of status, priority, group or person that Claude proposed. Off by default. The whole way: [ticket changes](ticket-changes.md).

| Command | What it does | Options besides `--config` |
| --- | --- | --- |
| `change list` | Proposed and past changes, without names | `--ticket ID`: only this ticket |
| `change approve` | Read one change, approve it and make it. Interactive | `--change-id`, `--approver` (needed) |
| `change check` | Look at a change whose outcome is open. Changes nothing | `--change-id` (needed) |
| `change resolve` | Record what the helpdesk shows for an `AMBIGUOUS` change. Interactive | `--change-id`, `--approver`, `--outcome applied\|not-applied` (needed) |
| `change cancel` | Withdraw a proposed change | `--change-id` (needed) |

Also the five commands for [approvers](#approvers) with `--approver`, `--by` and `--may`.

```console
$ saf-cli change list --config saf.yaml
[
  {
    "change_id": "change_7579…ce24",
    "ticket_id": "1",
    "fields": [
      "priority_ref"
    ],
    "state": "PREPARED",
    "expires_at": "2027-01-01T23:35:25+00:00"
  }
]
```

### saf-cli picture

A person releases exactly one picture of a ticket for Claude. Off by default, test tickets only:
[release a picture](release-a-picture.md).

| Command | What it does | Options besides `--config` |
| --- | --- | --- |
| `picture release` | Look at one picture and release it. Interactive | `--ticket`, `--file FILE_ID` (not the name), `--approver` (needed) |
| `picture test-release` | Release by a script, for test targets only and only if switched on | `--ticket`, `--file` (needed) |
| `picture list` | Releases, never a name or a picture | `--ticket ID`: only this ticket |
| `picture withdraw` | End a release at once | `--release-id` (needed) |

Also the five commands for [approvers](#approvers) with `--approver`, `--by` and `--may`.

```console
$ saf-cli picture list --config saf.yaml
[]
```

### saf-cli kb

Articles of the knowledge base: drafts that came from a correction in the chat, and helpdesk articles that wait for a person because
they look like an attack on the model. The whole way: [article drafts](article-drafts.md) and
[an article waits](runbook.md#an-article-waits-for-a-person).

| Command | What it does | Options |
| --- | --- | --- |
| `kb list` | List drafts and articles of this queue | `--status draft\|active\|deprecated\|all` (default `draft`) |
| `kb show` | One of them with its text; personal data is masked | `--id` (needed) |
| `kb approve` | Draft becomes active. Interactive | `--id`, `--approver`, `--reviewer ROLE`, `--effective-from TIME` (needed); `--public`: replies to customers may cite it; `--effective-to TIME`, `--product-version LABEL`, `--staging-file FILE`, `--config` |
| `kb reject` | Remove a draft | `--id`, `--reason TEXT` (needed) |
| `kb deprecate` | The search no longer finds the article | `--id` (needed) |
| `kb held` | Helpdesk articles that wait for a person | |
| `kb clear` | Use a held article. Interactive | `--id`, `--approver` (needed), `--config` |
| `kb words` | Show or set search words, so that other wordings find an article | `--id`: one article; `--set "WORDS"` and `--reviewer ROLE`: new words |

`TIME` is ISO 8601 with time zone, for example `2027-01-01T00:00:00Z`. `--tenant` and `--db` are needed, except for `approve`,
`clear` and the five commands for [approvers](#approvers) (with `--approver`, `--by`, `--may`), which take them from `--config`.

```console
$ saf-cli kb list --tenant demo --db saf_mcp.sqlite
{"ok": true, "result": [{"acl_scope": "support", "approved_by": null, "chunk_id": "kbq-1-…", …, "status": "draft", "title": "Connection blocked by an office firewall", "visibility": "internal"}]}
```

Exit codes differ here: `1` is also used for wrong arguments, `2` only for a missing or empty database or a wrong `saf.yaml`.

### saf-cli memory

| Command | What it does | Options |
| --- | --- | --- |
| `memory purge-expired` | Delete what has reached its end: messages, summaries, marks for duplicates. Run it once a day | `--tenant`, `--db` (needed); `--now TIME`: count from another time, with time zone; `--marks-days N` (default 30); `--blob-dir FOLDER`: store for large texts, if you use one |

```console
$ saf-cli memory purge-expired --tenant demo --db saf_mcp.sqlite
{"blob_files": null, "blob_refs": 0, "case_summaries": 0, "errors": [], "message_dag": 0, "ok": true, "tenant_id": "demo", "ticket_shadow": 0}
```

A later `--now` deletes more and cannot be undone. What is deleted when: [stored data](stored-data.md).

### saf-cli gdpr

Delete the data of one person from the stores of this program. **It does not touch the helpdesk itself.** Delete there first, and read
[what a deletion removes](stored-data.md).

| Command | What it does | Options |
| --- | --- | --- |
| `gdpr delete-subject` | Delete one person | `--subject REF` (needed): the helpdesk's id of the person, no name |
| `gdpr repeat-erasures` | After a restored backup: delete everybody on the list again | One is needed: `--since TIME`: start of the backup minus one hour, or `--all` |

Options of both:

| Option | Meaning |
| --- | --- |
| `--tenant`, `--db` | Needed |
| `--dry-run` | Only count. This is the default |
| `--confirm` | Really delete. Cannot be undone; needs `--erasure-copy` |
| `--erasure-copy FILE` | Second copy of the list of deletions, in another folder than the database |
| `--replies-db FILE` | Also the store of customer replies (`saf_replies.sqlite`) |
| `--attachments-dir FOLDER` | Also downloaded files (`saf_attachments`) |
| `--staging-file FILE` | Also lines in this test file. Can be repeated |
| `--blob-dir FOLDER` | Also large texts, if you use such a store |

```console
$ saf-cli gdpr delete-subject --tenant demo --db saf_mcp.sqlite --subject person_1
{"audit_entry_hash": null, …, "counts": {"case_summaries": 0, "customer_facts": 0, "feedback_events": 0, "knowledge_chunks": 0, "message_dag": 0, "ticket_shadow": 0}, "dry_run": true, "errors": [], "ok": true, …}
```

Exit `1`: refused, or not everything could be cleaned up; repeat the command.

### saf-cli spend

| Command | What it does | Options |
| --- | --- | --- |
| `spend today` | Used, reserved and left today (UTC) for paid model calls of automatic runs. It only reads | `--tenant`, `--config` (needed), with [`llm.daily_limit`](configuration.md#llmdaily_limit) |

```console
$ saf-cli spend today --tenant demo --config saf.yaml
{"all_tenants": "0.000000", "currency": "USD", "day": "2027-01-01", "left": "2.000000", "limit": "2.000000", …, "used": "0.000000", "warning": false}
```

Exit `0` or `2`. The chat with Claude is not counted: the server calls no model.

### saf-cli evals

Measures the quality with recorded or made-up cases. It needs the package `saf-evals`, which is part of a checkout of this
repository; without it the answer is `saf-evals is not installed` with exit code 2. What each tier checks and how two people label
answers: [evals package](../packages/evals/README.md).

| Command | What it does | Options |
| --- | --- | --- |
| `evals run` | Run one or more tiers | See below |
| `evals label` | A person labels the cases in the terminal | `--by ID` (needed), `--folder` (default `state/judge-labels`), `--cases FILE` (default `fixtures/judge_cases_v1.jsonl`) |
| `evals compare` | Compare the labels of two people | Two label files (needed), `--show`: print the cases with other labels, `--agreed FILE` (default `state/judge-labels/agreed.json`), `--cases` |
| `evals calibration-input` | Put agreed labels and the judge's report into one file | Two label files, `--judge-report FILE`, `--out FILE` (needed), `--agreed`, `--cases` |

| Option of `evals run` | Meaning | Default |
| --- | --- | --- |
| `--fixtures FILE` | The cases, one JSON object in each line | needed |
| `--tier LIST` | With commas: `code`, `trajectory`, `judge`, `calibration`, `stratification` | `code` |
| `--knowledge FILE` | Articles for the check of access rights | – |
| `--observed FILE` | Recorded runs, as `ticket-sim --agent core` writes them | – |
| `--trajectories FILE` | Recorded orders of steps | – |
| `--calibration FILE` | Labels of people and judge | – |
| `--acl-scope SCOPE` | One more access scope. Can be repeated | – |
| `--ref-time TIME` | Time at which articles must be valid | – |
| `--knowledge-visibility public\|internal` | What the search may find | as `core.knowledge_visibility` |
| `--judge-family`, `--generator-family` | Model family of the judge and of the writer. Needed for `judge`; the same family is refused | – |
| `--allow-live-judge` | Allow a real model. **It may cost money** | off: a fake judge |
| `--judge-config FILE` | `saf.yaml` whose `llm` section is the judge | – |

```console
$ uv run saf-cli evals run --fixtures fixtures/generic_suite_v1.jsonl
{"ok": true, "tiers": {"code": {"cases": [{"case_id": "gen_01_clean_connection", "checks": {"acl_prefilter": "PASS", "grounding": "SKIP", …
```

This example runs in the folder `support-agent-core`. Exit `0`: all tiers passed, `1`: one failed, `2`: wrong arguments or files.

## ticket-sim

Puts made-up tickets into a connector's emulator or test system, lets the program work on them, checks the result and removes
everything again.

| Command | What it does |
| --- | --- |
| `ticket-sim seed` | Make the tickets |
| `ticket-sim run` | Work on them |
| `ticket-sim verify` | Check what is in the tickets |
| `ticket-sim cleanup` | Remove them |
| `ticket-sim all` | All four steps |

| Option | Meaning | Default |
| --- | --- | --- |
| `--adapter NAME` | The connector, for example `osticket` or `hubspot` | needed |
| `--backend NAME` | Its test backend | `emulator` |
| `--fixtures FILE` | The tickets, one JSON object in each line. Needed for `seed` and `all` | – |
| `--knowledge FILE`, `--crm FILE` | Articles; customers and companies | – |
| `--audit FILE` | Accepted for older calls, not used | – |
| `--config FILE` | Settings of the connector's test backend | – |
| `--set KEY=VALUE` | One more setting of the connector. Can be repeated | – |
| `--agent smoke\|core` | `smoke`: write one fixed note. `core`: the real automatic run | `smoke` |
| `--agent-config FILE` | `saf.yaml` for `--agent core` | – |
| `--llm fake\|config` | `fake`: no model. `config`: the [`llm`](configuration.md#llm) section of `--agent-config`; **may cost money** | `fake` |
| `--run-id ID` | Name of this run | made from the time |
| `--manifest FILE` | List of what an earlier run made, for `verify` and `cleanup` | by `--run-id` |
| `--state-dir FOLDER` | Where the lists and the database lie | `state` |
| `--db FILE` | Database | `sim.db` in `--state-dir` |
| `--gdpr-delete-contacts` | `cleanup` also deletes the contacts for good, if the connector can | off |
| `--allow-live-sandbox`, `--allow-live` | Allow a real **test** system; the connector checks that it is one | off |

Run in `adapter-osticket`:

```console
$ uv run ticket-sim all --adapter osticket --fixtures ../support-agent-core/fixtures/generic_suite_v1.jsonl
{
  …
  "command": "all",
  "run": {
    "gen_01_clean_connection": "SUCCEEDED",
    …
    "gen_10_occ_race": "STALE_CONTEXT_ABORT"
  },
  "run_id": "run_1798832278",
  "seconds": 1.116,
  "seeded": 39,
  "verify": {
    "failed": {},
    "passed": 22
  }
}
```

`STALE_CONTEXT_ABORT` is right here: this case changes the ticket during the work, and the program must not write then.

Exit codes: `0` passed, `1` a check failed, `2` wrong arguments or settings, `3` a step or the connector failed.

## Programs for development

They belong to `saf-testkit`, which is never part of an installation. Start them in a checkout with `uv run`. How they work:
[testkit](../packages/testkit/README.md).

### saf_testkit.affected

`python -m saf_testkit.affected` shows or runs the tests that your change can affect.

| Option | Meaning | Default |
| --- | --- | --- |
| `--run` | Run them. Without it: only show them, with a reason each | off |
| `--base COMMIT` | Compare with this commit or branch | `origin/main` |
| `--repo FOLDER` | Whose tests | this folder |
| `--changed-repo FOLDER` | A change in another checkout, tested with the tests here | – |
| `--parts N` | Processes side by side | `6` |

```console
$ uv run python -m saf_testkit.affected --base HEAD
1 changed files; 15 of 313 test files
…
  tests/test_error_guide.py: uses …
```

Exit `0` passed or shown, `2` the comparison is not possible, otherwise the code of pytest.

### saf_testkit.check

`python -m saf_testkit.check` runs every local check before a pull request and stores the result.

| Option | Meaning | Default |
| --- | --- | --- |
| `--repo FOLDER` | Which repository | this folder |
| `--base COMMIT` | Compare with | `origin/main` |
| `--reason TEXT` | Why old tests were deleted or changed | – |
| `--parts N` | Processes side by side | `6` |
| `--install` | Let git ask for a passed result before each push | – |
| `--before-push` | Git starts this, not you | – |

Exit `0` passed, `1` failed, `2` not possible.

### saf_testkit.protections

`python -m saf_testkit.protections` removes the most important protections from a copy, one at a time. The named test must fail then.

| Option | Meaning | Default |
| --- | --- | --- |
| `--list` | Only show them | off |
| `--only NAME` | Only this one | all |
| `--repo FOLDER` | Which repository | this one |

```console
$ uv run python -m saf_testkit.protections --list
the approval is for this text: packages/core/tests/test_h07_replies.py::test_h07_tc_15_one_changed_character_cancels
…
```

Exit `0` all noticed, `1` one was not noticed, `2` wrong name or list.

### Programs that a connector starts

They use a helpdesk or an emulator, so the connectors have the command for them. With a real Claude they use your own subscription and need
[`CLAUDE_CODE_OAUTH_TOKEN`](configuration.md#environment-variables).

| Program | Options |
| --- | --- |
| The guided demo, `saf_testkit.guided.app` | `--check`: only look. `--list`: ticket sets and scenes. `--load`: send and read all tickets, no Claude. `--cleanup`: remove what an earlier demo left. `--acceptance`: all scenes with a real Claude and a judge. `--checked`: did the present texts pass? `--tickets SET`, `--limit N`, `--scene NAME` (repeat), `--model` |
| The search questions, `saf_testkit.search_run` | `--out FOLDER` (needed). `--real`: a real Claude, needs `--max-sessions N`. `--usage-ceiling` (default `0.8`), `--model`, `--only NAME…` |
| `python -m saf_testkit.guided.judge_faults` | `--model`. Shows whether the judge of the demo finds planted mistakes. Uses a real Claude |

## Scripts

Start them in the folder `support-agent-core` with `uv run python scripts/…`. Exit `0` passed, `1` failed, unless the table says more.

| Script | What it does | Arguments |
| --- | --- | --- |
| `scripts/check_release.py` | Broken links, missing files, open fields | `--root FOLDER`, `--strict-publish`: open fields are errors |
| `scripts/check_repo_boundaries.py` | Licences, borders between repositories, no helpdesk names in the core | `--root FOLDER`, `--workspace FOLDER` with the neighbours, `--need-private-names`: an error if the local list of names is missing |
| `scripts/check_connectors.py` | All tests of the connectors with this core | `--only NAME` (repeat), `--minutes N` for each (default 90), `--allow-dirty`: also without a commit, behind `--` arguments for pytest |
| `scripts/check_clean_install.py` | Build the packages, install them in an empty folder and write a first note | Folders of the connectors (needed), `--keep FOLDER` |
| `scripts/build_packages.py` | Build the packages and `saf-packages.txt` | An empty folder (needed). Exit `2` without it |
| `scripts/audit_dependencies.py` | Look for known holes in the locked packages. Needs the internet. Exit `2`: could not look | `--project FOLDER` |
| `scripts/release_evidence.py` | Did the slow tests run for this version? | `--root FOLDER` (needed) |
| `scripts/run_counted_tests.py` | Used by `check_connectors.py`, not by you | File for the count, then arguments for pytest |

```console
$ uv run python scripts/check_release.py
{
  "ok": true,
  "status": "READY",
  "errors": [],
  "owner_required": [],
  "slow_tests": []
}
```

"READY" says only that the files are in order, not that a release exists.
