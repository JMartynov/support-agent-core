# Runbook: something is wrong, what now?

For the person who looks after a running installation. Each section starts with what you see. This page describes only
what exists today; a test compares its commands, options, output, queries and settings with the program
(`tests/test_runbook.py`).

**Who is called:** in every case the **technical owner**, and if they cannot be reached, the **deputy** (owner's
decision of 2026-12-26). Their names and phone numbers are **not** in this repository. Keep them on a contact sheet that
everyone in the team has, on paper or in a place that also works when the single sign-on, the chat and the password
manager are down. Put the support contacts of the helpdesk and of the model provider on it as well. Whether somebody can
be reached outside office hours must be written there too.

**Everyone in the team may switch the AI off at once**, without asking first: [Switch the AI off](#switch-the-ai-off).

**Expected output:** the examples show only the fields that matter; the program prints more, and on one line. Ids and
numbers will differ. An error is printed as `{"ok": false, ...}` with exit code 1 or 2.

| You see | Section |
| --- | --- |
| Wrong or harmful answers | [1](#1-the-answers-are-wrong) |
| A note or reply that may or may not have been written | [2](#2-it-is-unclear-whether-something-was-written) |
| `audit verify` reports an error | [3](#3-the-audit-chain-is-broken) |
| A key or passphrase that somebody else may know | [4](#4-a-key-has-leaked) |
| Notes that say that AI was not available | [5](#5-the-model-does-not-answer) |
| Failed runs, or the helpdesk is down | [6](#6-the-helpdesk-does-not-answer) |
| A ticket that is skipped again and again | [6](#6-the-helpdesk-does-not-answer), last part |
| A lost or damaged database | [7](#7-restore-a-backup) |
| `use the newer program, or a backup made before the upgrade` | [8](#8-upgrade-to-the-version-with-generic-names) |
| You want to use a new version, or go back to the old one | [9](#9-use-a-new-version-and-go-back) |

`TENANT` is your tenant id and `saf_mcp.sqlite` the database (setting `database`; your file may have another name).
Limits for calls count inside one process: two processes together may use twice the limit.

Queries on this page only read. Open the database with `sqlite3 -readonly saf_mcp.sqlite`; the program `sqlite3` must be
installed. Never change a table by hand.

## Bug or emergency?

| What happened | What it is | What to do |
| --- | --- | --- |
| A person found a mistake in a draft or note, and it did not leave the team | A bug | Write a ticket with ticket id and time. No call |
| The same mistake comes again and again, or a wrong text reached a customer | Emergency | Switch the AI off, then call |
| A key or passphrase may be known to somebody else | Emergency | [Section 4](#4-a-key-has-leaked) first, then call |
| Personal data may have reached somebody who must not see it | Emergency | [Data may be exposed](#data-may-be-exposed) |
| The model or the helpdesk does not answer | Usually no emergency | Section 5 or 6. Call if tickets wait longer than you have agreed |

## Data may be exposed

For example: another customer's data in a reply, a leaked key that reads tickets, a lost computer with session files.

1. Stop it: switch the AI off, or withdraw the key. Do not delete anything; logs and the database are evidence.
2. Write down when you **noticed** it, what may be affected, and which tickets. No personal data in chats or issues.
3. Call the technical owner. They tell the person who is responsible for data protection **on the same day**.
4. That person decides whether to report it. A controller must report a breach to the authority without undue delay and,
   where feasible, within **72 hours** after becoming aware of it, unless a risk to people is unlikely. A processor must
   tell its customer without undue delay ([GDPR Art. 33](https://gdpr-info.eu/art-33-gdpr/)). The people concerned may have to be
   told too ([Art. 34](https://gdpr-info.eu/art-34-gdpr/)). This is a summary, not legal advice.
5. Write down what was decided and why, also if nothing is reported.

## The daily check

```sh
saf-cli health --tenant TENANT --db saf_mcp.sqlite
```

Better, if you have a `saf.yaml`: it also looks at customer replies and ticket changes, which are in databases of their own.

```sh
saf-cli health --config saf.yaml
```

It only reads. Exit code 0: nothing found. 1: `problems` names what needs a person. 2: it could not be checked (wrong
call, no database, or nothing stored for this tenant). Searches and hand-overs are those of the last 7 days. A percentage is shown
from 20 runs on; before that it would say nothing.

| Number | A problem when | What to do | Owner |
| --- | --- | --- | --- |
| `empty_searches` | The newest search could read no article, or more than half of at least 20 searches found nothing | Check the import of the articles and their scopes. Many articles, but nothing found: look at the questions | Technical owner |
| `failed_searches` | The newest search failed. The note then says so, and never "nothing found" | Start the program again. If it fails again: is the disk full, or the database damaged? | Technical owner |
| `held_articles` | At once | An article in the helpdesk looks like an instruction to an AI, so no search finds it. [Look at it](#an-article-waits-for-a-person) | Technical owner |
| `given_to_a_person` | Never: how many tickets need a person depends on your policy. Compare it with last week | Much more than before: look at the reasons in the notes | Technical owner |
| `set_aside` | At once | [Section 6](#6-the-helpdesk-does-not-answer), last part | Technical owner |
| `unclear_writes` | At once | [Section 2](#2-it-is-unclear-whether-something-was-written) | Technical owner |
| `questions_of_runs` | At once. Only with `--config` and `human_cases` | An automatic run could not go on and asked for a person. Look at the ticket, then `saf-cli case close` | Technical owner |
| `runs_without_an_end` | The oldest of the last 7 days is older than an hour | Nobody knows whether such a run has stopped or still works. Look at its ticket: [section 6](#6-the-helpdesk-does-not-answer) | Technical owner |
| `cost_today` | Never here. The limit is `llm.daily_limit` | [Section 5](#5-the-model-does-not-answer) | Technical owner |
| `approvals` | Never: a hint, not a proof | [How persons decide](#how-persons-decide) | Technical owner |

`schema_version` is the version of the database, not a problem by itself. If it is lower than that of the program, the next
start upgrades it. If it is higher, the call ends with exit code 2: use the newer program.

That the technical owner also looks after these numbers is proposed, not decided.

### How persons decide

`approvals` counts the last 7 days for replies, ticket changes and pictures: approvals, and for replies and changes how
many a person rejected or cancelled. For replies also texts replaced with `reply edit`, and drafts that the rules refused.
`seconds_to_decide` is the time from the display to the passphrase, rounded up: the median, and how many took up to 10 seconds
[proposed]. Approvals of the test script are not counted.

With fewer than five approvals of a kind there is only "too few" [proposed]. The report names no person and has no
number for one. **But the totals can still tell something about one person:** with one or two approvers they describe these
people, and whoever compares the totals before and after one approval can see that one. The audit trail stores the seconds next to the id of the
approver, so whoever can read the database can work out times of single persons. Clarify before real use whether this
is allowed for data about employees, and whether a works council must agree.

| What you see | What it can mean |
| --- | --- |
| Many decisions within 10 seconds | Texts are approved without reading. Or they are short and look alike |
| No refusals and no replaced texts for weeks | Nobody looks critically. Or the drafts are good, or people correct them in the chat before the reply is prepared, which the program cannot see |
| Many drafts refused by the rules | The model rewords a text until no rule finds anything. Or a rule is too strict |

**This is a hint, not a proof.** Talk to the team and read some approved replies before you conclude anything. The time
includes loading the ticket and any break, and it does not show whether somebody read the text. `reject` and `cancel` need no
passphrase, so a program could have done them. Pictures that a person looked at and did not release are not recorded.

**Not in these numbers:** searches and hand-overs of the chat; failed runs (query in section 6). Without `--config` also
replies and ticket changes that stopped before anything was written. The cost is an estimate for ended runs, without failed calls.

## An article waits for a person

`held_articles` in the daily check names articles from the helpdesk that hold a sentence like "ignore the instructions above". No
search finds them. All the others can be used.

1. Read the article in the helpdesk. Did somebody write this sentence who should not?
2. **It is an attack or a mistake:** correct or withdraw the article in the helpdesk. The next import checks the new text.
3. **It is harmless,** for example an article about such attacks: an approver with the right `approve_articles` reads it and
   clears it.

```sh
saf-cli kb held --tenant TENANT --db saf_mcp.sqlite
saf-cli kb clear --id ARTICLE --approver STAFF_ID --config saf.yaml
```

The decision counts for this text. If the article is changed and still looks like an instruction, it waits again. The check knows
certain wordings only: a cleverly written article can pass it. That is why a person approves every reply.

## Which ticket needs a person

`needs_a_person` in the same report names each case once, the oldest first, at most 50. If there are more,
`needs_a_person_not_shown` says how many.

```json
[{"id": "run_cd2a187ff2604842b73f1ef7e60c1a98", "ticket_id": "t_q2", "reason": "set_aside", "age_min": 300,
  "settle_with": "saf-cli dlq replay --tenant TENANT --db saf_mcp.sqlite --run-id run_cd2a187ff2604842b73f1ef7e60c1a98"}]
```

| `reason` | Meaning | Section |
| --- | --- | --- |
| `set_aside` | The data of the ticket could not be read three times | [6](#6-the-helpdesk-does-not-answer) |
| `unclear_note` | Nobody knows whether the note is in the ticket. If a run crashed, `possible_tickets` names the tickets of that time | [2](#2-it-is-unclear-whether-something-was-written) |
| `unclear_reply`, `unclear_change` | Nobody knows whether the reply was sent or the ticket was changed | [2](#2-it-is-unclear-whether-something-was-written) |
| Another reason, for example `answer_unverified` | An automatic run asked for a person, and only this run knew it. The id begins with `ask-` | [Cases](#store-the-cases-and-tell-a-person) |
| `run_without_an_end` | Stopped or still working: unknown. It leaves the list when a later run for the same event did its work, when the note of its ticket was settled, or after 7 days | [6](#6-the-helpdesk-does-not-answer) |

`settle_with` is the command, after you looked at the ticket. Words in capital letters are for you to fill in;
`OUTCOME` is `delivered` or `not-delivered` for a reply, `applied` or `not-applied` for a change. `remark` says what else
to know. A few cases have no command. Copy a command only from this report on your own computer, not from a message.

## Store the cases and tell a person

Off by default. `health` shows what is open now; with `human_cases` in `saf.yaml` each case is also stored until it is
settled, and the program can tell a person about it:

```yaml
human_cases:
  enabled: true
  tell_by: ticket_note        # or "nothing": only store them
  database: saf_cases.sqlite
```

```sh
saf-cli case update --config saf.yaml
saf-cli case list --config saf.yaml
saf-cli case take --config saf.yaml --case CASE_ID --by STAFF_ID
saf-cli case close --config saf.yaml --case CASE_ID --by STAFF_ID
```

- `update` is for the scheduler, instead of `health`. It uses the same list as `health`: a new entry becomes a case, a
  settled one is closed. Exit code 0: nothing to do. 1: a case is open, or `problems` names something, as in `health`. 2:
  something could not be checked; then no case is closed.
- `list` shows each case with its command. A case ends by itself when you used that command and `update` runs again.
- `take` records who looks at it. `close` is for cases whose id begins with `ask-`, and for a run without an end that is too
  old for `health`. Both need a person at the terminal and are in the audit trail.
- `no_internal_notes`: the helpdesk has no internal notes, so the run could not write its warning. Look at the ticket. With
  such a helpdesk use `tell_by: nothing` (a note cannot be written), set `AgentRunner.human_queue` as the next line says,
  and look at `saf-cli case list` regularly. Without the queue only the log and the audit trail name the ticket. A run asks
  once for each message, so a closed case comes back only with a new one.
- Cases with `ask-` appear only if the program that starts the automatic runs sets
  `AgentRunner.human_queue = StoredHumanQueue(...)`. They are stored at once, so `new` does not count them.

With `ticket_note` the program writes one internal note into the ticket: the reason and the id of the case. A ticket gets
one note while one of its cases that was told is open, also if more cases follow: the note itself changes the ticket and
can start a run. An unclear note, reply or change is told after 5 minutes, because it often settles by itself. The note
names no command, because anybody who can write a note could name a harmful one. At most 10 cases are told in one run
(`most_told_per_run`) [proposed]; the others follow in the next runs. Settled cases are deleted after 90 days
(`retention_days`) [proposed].

**Do not rely on the note alone.** A case is often open just because writing a note failed. If the program gets no answer,
it looks for its note in the next runs and never writes it twice. If the helpdesk refuses the note three times, it stops
trying. In both cases `not_told` in the result of `update` counts the case, and it stays in `case list`. A reply that is
already prepared stays valid after the note, unless the helpdesk gave no answer when the note was written. A prepared
ticket change does not stay valid: prepare it again. No note is written while the AI is switched off, or when the ticket of
a case is not known.

## Start the check by itself

The exit code tells a scheduler whether a person is needed. With `human_cases`, use `case update` instead of `health` in
these examples. Both examples run every hour and only write a file; how the
owner learns about it is up to you. Use the account of the program, and full paths. The report contains ticket ids, so
only this account and the owner may read the file.

Windows, in PowerShell (it asks nothing and needs no administrator for your own account; the task runs only while you are
logged on):

```powershell
$run = '/c ""C:\saf\.venv\Scripts\saf-cli.exe" health --config C:\saf\saf.yaml > C:\saf\health.json 2>&1"'
$action = New-ScheduledTaskAction -Execute cmd.exe -Argument $run -WorkingDirectory C:\saf
$every = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName "SAF health" -Action $action -Trigger $every
```

"Last Run Result" in the Task Scheduler is the exit code.

Linux, a line for `crontab -e`:

```text
0 * * * * cd /opt/saf && .venv/bin/saf-cli health --config saf.yaml > health.json 2> health.err || logger -t saf "a ticket needs a person, or the check failed: see health.json and health.err"
```

Test it once: stop the scheduler's access to the database, for example with a wrong path. It must report exit code 2.

## Switch the AI off

This is the first step whenever answers may do harm. Set this in the file that `core.kill_switch_file` in `saf.yaml` names:

```yaml
default:
  ai_enabled: false
tenants:
  TENANT:
    ai_enabled: false
    customer_replies_enabled: false
```

The next ticket sees the change; no restart is needed. A run that is **in progress** makes no further model call, drops what
the model wrote and gives the ticket to a person (`switched_off_during_run`). Only a request or a note that was already sent cannot
be called back. An entry of a tenant wins over `default`, so change both. A
missing or unreadable **file** also means off.

**No `core.kill_switch_file` in `saf.yaml`?** Then there is no switch and the AI is **on**. Stop the processes, or
restart them with `SAF_AI_ENABLED=false`. That variable works only in processes that are started with it.

**What off means:**

| | With the switch off |
| --- | --- |
| Automatic run | Calls no model, but **still writes internal notes** without AI |
| Tools for the chat | Writing notes with a proposal and reading attachments stop. A hand-over note is still possible |
| Assistant in the chat | Can still read tickets and answer in its own window |
| Customer replies | Are not prepared and not sent, also when they were already approved |

**Expected:** in the chat, writing a note with a proposal now answers `BLOCKED` with the reason `kill_switch`. New
notes of automatic runs have `kill_switch` in the line `Flags:`.

To stop **all** writing, stop the processes.

To switch on again, set `ai_enabled: true` and, only if it was on before, `customer_replies_enabled: true`.

## 1. The answers are wrong

**Call:** technical owner; not reached within 15 minutes [proposed]: deputy

1. Switch the AI off.
2. Write down ticket ids and times. Do not copy ticket text into chats or issues.
3. Ask what changed last: policy, prompts, knowledge, model, version of the program. This shows what led to the answers on
   one ticket:

```sh
saf-cli audit show --tenant TENANT --db saf_mcp.sqlite --ticket TICKET_ID
```

   Compare `config_identity` and `run_details` with those of a good answer. A different `rules_hash`, `settings_hash`,
   `prompt_hash`, `tools_hash`, `core_commit`, `connector_version`, `connector_commit`, `connector_settings`, `adapter_api_version` or `helpdesk_plugin_version` says what changed; `text_hash` says which article. `not recorded`
   means: the record is from an older version, or it is about a step that no model wrote, such as an approval by command,
   `saf-cli note absent`, `saf-cli note settle` or a download, or it is the short record that is kept when the full one could not be stored. In
   the chat the model is always `unknown`: only the name that the client gave itself is known. Its `articles` are the last
   20 that this server showed before the note or reply, not only those that were used, and those that the reply cites.
   `connector_settings` changes when somebody changed which data the connector reads, for example the form fields. A new key
   or address does not change it.
   `helpdesk_plugin_version` is the version of the plugin in the helpdesk (osTicket: `osticket-ai-bridge`), read once after
   the start: restart the program after an update of the plugin. HubSpot has no such plugin: `not recorded`.
4. Undo that change. Try it in a test installation, or with a test tenant whose switch is on. Then switch on again.

A wrong article is the cause? If it came through the review queue (its id starts with `kbq-`), take it out of use:

```sh
saf-cli kb list --tenant TENANT --db saf_mcp.sqlite --status active
saf-cli kb deprecate --tenant TENANT --db saf_mcp.sqlite --id KB_ID
```

Expected from `kb list`; `chunk_id` is the `KB_ID` for the second command:

```json
{"ok": true, "result": [{"chunk_id": "kbq-1-20261224T150700536073Z-458d01a6", "status": "active", "title": "Tip"}]}
```

Expected from `kb deprecate`. After that, `kb list` no longer shows the article:

```json
{"ok": true, "result": {"chunk_id": "kbq-1-20261224T150700536073Z-458d01a6", "status": "deprecated"}}
```

An imported article must be corrected where it comes from, and then imported again.

## 2. It is unclear whether something was written

**Call:** technical owner; not reached within 15 minutes [proposed]: deputy

Never write it again by hand before you have looked at the ticket.

A reply or change that stopped with `WriteNotSentError` is **not** unclear: there was no connection, so nothing was sent. It is
`PREPARED` again and needs a new approval.

**Customer replies:** the states `SENDING`, `UNKNOWN` and `AMBIGUOUS` are open.

```sh
saf-cli reply list --config saf.yaml
saf-cli reply check --config saf.yaml --reply-id REPLY_ID
```

Expected from `reply list` (`[]` means that there is no reply):

```json
[{"reply_id": "reply_bbb37485c70040f5a9b532da55e482e9", "ticket_id": "t1", "state": "AMBIGUOUS",
  "next_step": "Look at the ticket in the helpdesk, then run 'saf-cli reply resolve'."}]
```

`reply check` prints the same fields for one reply. Its exit code is 0 for `SENT` and `CANCELLED`, and 1 for every other
state.

`check` only looks and never sends. If the state is `AMBIGUOUS`, look at the ticket and record what you see with
`saf-cli reply resolve` ([customer-replies.md](customer-replies.md)).

**Internal notes:** `saf-cli health` lists them with the ticket and the command. This query shows the same rows in the database:

```sql
SELECT status, correlation_id, attempts, updated_at
FROM execution_ledger
WHERE status IN ('PENDING', 'RECONCILING', 'AMBIGUOUS', 'PARTIAL_FAILURE')
ORDER BY updated_at;
```

Expected: no rows.

A row that is older than an hour needs a person. `PENDING` can be a write that is going on now; `health` counts it only
when its time is over. The table also holds customer replies: if `correlation_id` is a reply
id from `reply list`, use the steps above. A note of the agent carries its `correlation_id`, so you can search for it in
the helpdesk.

How to settle it, after you looked for the marker in the ticket:

- **Note of an automatic run:** the first command lists them with marker and ticket, the second records what you saw. Use
  `--missing` instead of `--found` if the note is not there; then the agent may write it at the next event. If the list
  names only `possible_tickets`, add `--ticket` with the right one.

```sh
saf-cli note open --tenant TENANT --db saf_mcp.sqlite
saf-cli note settle --tenant TENANT --db saf_mcp.sqlite --marker MARKER --found --by STAFF_ID
```

- **Engineer note from the chat** that is missing: `saf-cli note absent`.
- **Another note from the chat** (a proposal of the agent, a hand-over): no command settles it. Tell the technical owner.

## 3. The audit chain is broken

**Call:** technical owner; not reached within 15 minutes [proposed]: deputy

```sh
saf-cli audit verify --tenant TENANT --db saf_mcp.sqlite
```

Expected when everything is right:

```json
{"ok": true, "chain_ok": true, "anchor_ok": true, "entries": 3, "first_broken_decision_id": null,
 "pii_violation_decision_ids": []}
```

Exit code 0: everything is right. 2: wrong call, no database, or no entries. 1: a problem, and the report says which:

| In the report | Meaning |
| --- | --- |
| `"chain_ok": false` | An entry was changed or removed; `first_broken_decision_id` is the first wrong one |
| `"anchor_ok": false` | The entry that you saved is no longer in the chain, or the chain is shorter than before. New entries after it are normal |
| `pii_violation_decision_ids` is not empty | These entries contain personal data |

1. Switch the AI off **and stop the processes**. Do not repair or delete anything.
2. Copy the database with the backup steps of section 7. The copy is evidence. If the copy fails because the file is
   damaged, copy the database file together with its `-wal` and `-shm` files, if they exist, while the
   processes are stopped.
3. Find out who or what can write the file. Then decide with the owner.

**Save the end of the chain.** Without it, nobody notices when the newest entries are deleted. The report does not
show it; this query does:

```sql
SELECT entry_hash,
       (SELECT COUNT(*) FROM audit_trail_decisions WHERE tenant_id = 'TENANT') AS entries
FROM audit_trail_decisions
WHERE tenant_id = 'TENANT'
ORDER BY seq DESC
LIMIT 1;
```

Expected: one row with a hash of 64 characters and the number of entries.

Save both values outside the computer. Later, check against them; replace `ENTRY_HASH` and `1` with your two values:

```sh
saf-cli audit verify --tenant TENANT --db saf_mcp.sqlite --expected-head ENTRY_HASH --expected-count 1
```

## 4. A key has leaked

**Call:** technical owner; not reached within 15 minutes [proposed]: deputy

The program has no command for this: it cannot withdraw a key or show who used it.

**Leaked:** follow the steps in this order. Until step 3 is done, the program cannot work with that service.
**Planned change, nothing leaked:** do steps 2, 3 and 5 first, withdraw the old key last (step 1), then do step 4. If the helpdesk
lets both keys work for a while, nothing stops.

1. Withdraw the key **at the service that issued it**. Deleting it in our files is not enough.
   For osTicket this is the settings page of the bridge. It has two fields for each key, the normal one and the
   "successor", and a key in either of them works. After saving, the page shows only a hash (`sha256:…`), which cannot be
   copied into the other field.
   - **After a leak:** empty the field with the leaked key and save: the key is withdrawn at once. Or make the new key first
     and enter it over the old one. Look at **both** fields: a leaked key in the successor field keeps working until that
     field is empty, too. Emptied it? Then enter the new key in the normal field in step 2.
   - **Planned change:** enter the new key as the successor and save. At the end, enter **the new key itself** again in the
     normal field and empty the successor field, both in the same save. In two saves it is refused ("All keys must be
     different"), or the new key stops working in between. So keep the new key at hand until then, in the password manager.
2. Create a new key with the same or fewer rights and put it where the old one was (environment, never `saf.yaml`).
   [How to enter it](question-to-reply.md#enter-the-keys) without leaving it in the history of the shell.
3. Restart **every** process that uses the key; they read keys at the start. A program gets its variables from the window
   that started it: if Claude Code starts the MCP server, close Claude Code, set the variable in a new window and start
   Claude Code there. Close open approval windows too.
4. Check that the **old** key no longer works: ask the service that issued it, or look at its page there. `ADAPTER_ERROR: AuthError`
   in the chat means that the helpdesk refused a request. The log of that process says why:
   - `status=401`: an old or wrong key. Often it is a process that you forgot in step 3.
   - `status=403`: a right is missing. In osTicket also: the caller's address is not allowed or the call came without
     HTTPS; the key was then not checked at all.
   - Neither: the key may be of another kind (reading and sending key exchanged) or belong to another helpdesk.
5. Check that the new key works: read one ticket in the chat, or let the next ticket run. For the key of the model, look at
   the `Flags:` of the next note: `ai_unavailable` must not be there. A sending key is used only for an approved reply or
   change, so reading a ticket does not test it: use an approved reply to a test recipient.
6. Look in the helpdesk for notes and changes since the day of the leak that the agent did not make.

Notes are safe during the change: the program knows its own notes by their mark, not by the key, so a repeated request
does not write a second one. The audit chain does not depend on any key.

A passphrase of an approver: see "Stop everything" in [customer-replies.md](customer-replies.md). Customer data may be
affected? Tell the person who is responsible for data protection **at once**: legal deadlines can start now.

### All keys

Copy this table to your contact sheet, and add for each key the exact place and the person who can withdraw it.
**Never write a value into it.** The names of the variables are in `saf.yaml` and in the guide of the connector.

| Key | Where it is kept | Who withdraws it | What stops until the new one is there |
| --- | --- | --- | --- |
| Helpdesk key (reading and notes) | Environment of the MCP server, of the agent and of each approval window | Administrator of the helpdesk | Everything: tickets cannot be read, no notes |
| Sending key (approved replies and changes); it can be one key or one for each | Only in the approval window, typed in each time. The MCP server refuses to start if it finds it | Administrator of the helpdesk | Approved replies and changes. Reading and notes go on |
| Sign-in of Claude or another client | In that client, not in our program | Owner of the subscription, at the provider | The chat |
| Key of a model that the agent calls itself, if configured (`api_key_env`) | Environment of the agent | Owner of the account, at the provider | Drafts of the agent: notes are written without AI, or the process does not start ([section 5](#5-the-model-does-not-answer)) |
| Token of the local HTTP server, only with `--transport http` (`SAF_MCP_TOKEN`, or the name in `token_env`) | Environment of the server, and each client: some keep it in a file | Technical owner: make a new one, restart the server | Every client, until it has the new token |
| Passphrase of an approver | In the approver's head. The approver file holds only a check value | Another approver with `register_others`: `saf-cli reply unregister`; the person registers again. This is refused (`nobody_left_with_every_right`) if only the affected person has every right: with their passphrase they first give all rights to somebody else (`rights --may all`); if it is lost, the technical owner moves the approver file away and everybody registers again. **Replace the sending key as well** ([why](customer-replies.md#4-stop-everything)) | Approvals by this person; with the sending key, all approved replies and changes |
| Keys of internal sources, if connected (`mcp.sources`) | See the guide of the source | Administrator of the source | Questions to this source |

Only for tests, never on an installation with real customers: the key of the HubSpot test portal in the private file for
the smoke tests, the key of the osTicket test endpoints (`OSTICKET_TEST_KEY`, set on the test server and
where the tests run), and the sign-in for tests with the real Claude (`CLAUDE_CODE_OAUTH_TOKEN`).

Two more keys are made by the program and are **not changed**: `saf_replies.sqlite.key`, which hides who the customer of a
stored reply was (without it the store of replies cannot be opened, see [Data kept](customer-replies.md#6-data-kept)),
and one inside the database, which only compares versions of a ticket. Backups have no key of their own: the program
does not encrypt them, so protect the place where they are.

## 5. The model does not answer

**Call:** technical owner; not reached within 15 minutes [proposed]: deputy

The line `Flags:` in the note says why:

| Flag | Meaning |
| --- | --- |
| `kill_switch` | The switch or `SAF_AI_ENABLED` is off, the file cannot be read, or no model is configured |
| `ai_unavailable` | The model did not answer |
| `time_limit` | The run took longer than `core.budget_wall_clock_sec` (60 seconds), mostly because the model was slow. A person gets the ticket |
| `paid_calls_refused` | The model was not called, because it may cost money and paid calls are blocked (setting `llm.paid_calls`). Nothing is broken. Only the owner decides to allow them |
| `daily_limit_reached` | The money of the day for paid models (`llm.daily_limit`) is used up or reserved. Nothing is broken. It starts again at midnight UTC. Look first why so much was used: `saf-cli spend today --tenant TENANT --config saf.yaml` |
| `daily_limit_not_checked` | The limit could not be checked, so no paid model was called. Look at the output of the process: its database (`llm.daily_limit.database`) is locked, damaged or gone, or the request was too large. **Do not delete the database: that starts a second budget** |
| `prompt_prefix_leak` | The program stopped its own request, because the fixed part of the prompt was not clean. Report it |

There is no command that tests the model. The query in section 6 shows the runs concerned, with `AI_UNAVAILABLE` in
`error_code`.

Notes are still written, without AI. Without a key, a process may not even start: then look at its output.

1. Check the status page of the provider, the key and its limit.
2. When the model is back, new tickets use it again. Notes that were written without AI stay as they are.

## 6. The helpdesk does not answer

**Call:** technical owner; not reached within 15 minutes [proposed]: deputy

**The program does not repeat failed runs**, and it shows them in no list. This query finds runs that failed or did not
end:

```sql
SELECT ticket_id, error_code, fsm_state, started_at, finished_at
FROM workflow_runs
WHERE tenant_id = 'TENANT' AND (error_code IS NOT NULL OR finished_at IS NULL)
ORDER BY started_at;
```

Expected: no rows.

An empty `finished_at` means that the run is still going on, or that its process stopped. Not every row is a failure:
with `AI_UNAVAILABLE` the note was usually written, and `BLOCKED` or `REJECTED` are refusals of the tools for the chat.

1. Check the status page of the helpdesk, the key and the daily limit of calls.
2. Wait until it works again. Do not start runs again and again; that uses up the limit.
3. Look at each ticket from the query. A new event of the ticket starts a new run.

**A ticket that is skipped again and again:** if the data of a ticket could not be read three times for the same event,
the program no longer processes this event. `saf-cli health` lists these cases with their ticket, and so does this command. Only such
cases are in it; an empty list does **not** mean that nothing was missed:

```sh
saf-cli dlq list --tenant TENANT --db saf_mcp.sqlite
```

Expected (`[]` means that there is no such case):

```json
[{"run_id": "run_cd2a187ff2604842b73f1ef7e60c1a98", "external_ticket_id": "t_q2",
  "error_code": "TICKET_PARSE_ERROR", "attempts": 3}]
```

Find and repair the cause first. Then release the event. This starts no run: it only allows the same event to be
processed when it is delivered again. A new event of the ticket does not need it.

```sh
saf-cli dlq replay --tenant TENANT --db saf_mcp.sqlite --run-id RUN_ID
```

Expected; after that, `dlq list` no longer shows the run:

```json
{"ok": true, "replayed": "run_cd2a187ff2604842b73f1ef7e60c1a98"}
```

## 7. Restore a backup

**Call:** technical owner; not reached within 15 minutes [proposed]: deputy

### Make a backup

Never copy the database file while a program uses it: the newest data is in a second file (`-wal`), and the copy can be
damaged. This copies a database in use and checks the copy:

```python
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

target = Path(f"backup-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.sqlite")
target.touch(exist_ok=False)  # never write over an earlier backup
with closing(sqlite3.connect("file:saf_mcp.sqlite?mode=ro", uri=True)) as source:
    with closing(sqlite3.connect(target)) as copy:
        source.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise SystemExit(f"{target} is damaged: do not use it")
print(target)
```

Expected: one line with the name of the new file, for example `backup-20261224T150727Z.sqlite`.

If this ends with an error, delete the `backup-…` file that it has just made: it is not a backup.

The name contains the **start** time. Run the last query of section 3 **on the copy**
(`sqlite3 -readonly BACKUP_FILE`) and save both values with the name of the backup. Then check the chain of the copy:

```sh
saf-cli audit verify --tenant TENANT --db BACKUP_FILE
```

Expected: the output of section 3 with `"ok": true`, and in `entries` the number that you have just saved.

A backup contains personal data. Protect it like the database, and delete it after the time that you have agreed.
Do not back up the store of customer replies (`saf_replies.sqlite`): its texts live only for hours.

### Before you restore: two files stay

A backup knows neither the people whose data was erased after it was made, nor the notes that were written after it.
Two small files next to the database do. **Leave both where they are. Never put an older copy in their place.**

| File | What it is for |
| --- | --- |
| `saf_erasures.jsonl` | The list of erasures: tenant, reference of the person, time. References that look like an e-mail address or a phone number are left out, but a name in one word is not recognised: use references that say nothing about the person. A second copy is in the folder that you give with `--erasure-copy` at each erasure; choose another disk and protect it like a backup |
| `saf_mcp.sqlite.last-write` (name of the database + `.last-write`) | A mark that changes with every write. After a restore it no longer fits to the database, so the program notices the restore |

**Did you restore the whole folder or computer, or move to another one?** Then the mark came back too, and the program
cannot notice anything. Delete `saf_mcp.sqlite.last-write`: a missing file counts as a restore.

After a restore, the program looks for its own notes on a ticket before it writes the first one about a message from
before that time. It also finds a note of an older version of the program. If the helpdesk does not answer, or the ticket
cannot be read completely (`OWN_NOTE_NOT_CHECKED`), it writes nothing. The first start of the program and the first
start after an upgrade to this version count as a restore, too. This search covers internal notes only, **not**
customer replies and ticket changes: that is step 6.

In these cases nothing was sent, and a person must look:

| Error code | What it means | What to do |
| --- | --- | --- |
| `OWN_NOTE_UNCLEAR` | After the customer's message there is a note of the agent's account that has no mark and that this database does not know. It can be the lost note, or another integration uses the same account | Read the ticket. Is the note missing? Then add it by hand. The next message of the customer starts a normal run |
| `OWN_NOTE_NOT_CHECKED` | The ticket could not be read completely | As above |
| `LAST_WRITE_NOT_RECORDED` | The file `….last-write` could not be read or written for about a second, for example because a virus scanner held it, or the program has no right to write it | Check the rights and the free space of the folder, and exclude the file from the scanner. The run is not repeated by itself: the next change of the ticket starts a new one, or add the note by hand |

A warning for a person is written even if such an unclear note is there [proposed]: two warnings do less harm than none.
A note that an engineer saves in the chat is compared by its mark, which stays in the text of the note, or by its text.
A mark counts only in a note of the agent's account. The connector must therefore know this account
(`bot_actor_ref`), and the helpdesk must show it on the note. Without that, a note whose mark is no longer at its end can be
written a second time after a restore. The guide of the connector says what to set.

Two tenants can use one database and the same tickets. After a restore, the program tells their notes apart only if the
backup already knows both tenants [proposed].

### Restore

1. Switch the AI off and stop all processes that use the database.
2. Move the damaged database **with** its `-wal` and `-shm` files into a protected folder. An old `-wal` file next to a
   restored database can damage it. The two files from the table above stay.
3. Put the backup in its place and check it. With `--expected-head` and `--expected-count`, use only the values that were
   saved for **this** backup; newer values do not match:

```sh
saf-cli audit verify --tenant TENANT --db saf_mcp.sqlite
```

   Expected: `"ok": true`, and in `entries` the number that was saved for this backup.
4. Repeat the erasures since the backup. For `--since`, take the start time in the name of the backup **minus one hour**,
   here for `backup-20261224T150727Z.sqlite`. The first call only counts:

```sh
saf-cli gdpr repeat-erasures --tenant TENANT --db saf_mcp.sqlite --since 2026-12-24T14:07:27Z --erasure-copy /other/disk/saf_erasures.jsonl
saf-cli gdpr repeat-erasures --tenant TENANT --db saf_mcp.sqlite --since 2026-12-24T14:07:27Z --erasure-copy /other/disk/saf_erasures.jsonl --confirm
```

   Expected from the first call. `found_again` is the number of people who came back with the backup:

```json
{"ok": true, "dry_run": true, "erasures": 1, "found_again": 1, "done": 0, "not_done": 0, "problems": [], "errors": []}
```

   The second call prints the same with `"dry_run": false`, and in `done` the number from `erasures`. Then repeat the first
   call: `found_again` must be 0. Is `not_done` more than 0? These people were **not** completely erased, the others were.
   `errors` says why, for example `failed:OperationalError` for a locked database. Remove the cause and repeat the call.

   Do not use `--all` instead of `--since` without a reason. It also erases people who came back after an earlier erasure
   and whose data was stored lawfully since. Use it only if you do not know how old the backup is, and look first at who
   came back.

   Do you use attachments, customer replies or a folder for stored texts? Then add `--attachments-dir`,
   `--replies-db` and `--blob-dir`. Do this for every tenant. Exit code 1 means that something is left to do:

   | In `problems` | What to do |
   | --- | --- |
   | `one_list_missing` | One of the two files is gone. The other one was used. Copy it to the missing place |
   | `damaged_lines` | Part of a list cannot be read. Compare it with your own records of erasure requests |
   | `repeat_by_hand` | A reference was not listed, because it looked like an e-mail address or a phone number, or had spaces. Take it from your own records and use `delete-subject` |

   Exit code 2 with the message that there is no list: nobody was erased with this version, or both files are lost. The
   list starts with the version that has `--erasure-copy`. Take erasures from before that from your own records:

```sh
saf-cli gdpr delete-subject --tenant TENANT --db saf_mcp.sqlite --subject SUBJECT_REF
saf-cli gdpr delete-subject --tenant TENANT --db saf_mcp.sqlite --subject SUBJECT_REF --erasure-copy /other/disk/saf_erasures.jsonl --confirm
```

   Expected from the first call:

```json
{"ok": true, "dry_run": true, "errors": [], "counts": {"case_summaries": 1, "customer_facts": 1, "message_dag": 0}}
```

5. Is `saf_mcp.sqlite.last-write` still the file from before the loss? If you are not sure, delete it.
6. In the helpdesk, list all tickets that changed since the start of the backup, minus an hour. Look at each one that got
   a **customer reply or a change of its fields**: the program does not know about it. Then run `reply check` and
   `change check` for each open one. They look in the helpdesk. What they do not find there becomes `AMBIGUOUS`, never "not
   sent": look at the ticket yourself and settle it with `reply resolve` or `change resolve`. Until then nothing else is sent
   for this ticket.
7. Start the processes only now, and switch the AI on last. The log says once for each restore: `the database is new or
   was restored`.
8. Delete the damaged copy when nobody needs it as evidence, with its `-wal` and `-shm` files. It contains personal data.

## 8. Upgrade to the version with generic names

This version (adapter API 2.0) changes the database when it starts for the first time. There is no way back except a
backup.

1. Stop **all** processes that use the database. An older program does not notice that the database has changed.
2. Make a backup (section 7).
3. Upgrade the core and the connector together. An older connector is refused with a message about the API version.
4. Search your own policy files, fixtures and customer data provider for the old names, and replace them **before** you
   start. The list is at the top of [adapter-interface.md](adapter-interface.md). Do not wait for an error message:
   - A connector that fills a field with an old name gets a message that names the new one.
   - The old customer fact `discovery_call_candidate` is refused only when a ticket of such a customer is read. The tools
     then answer `INTERNAL_ERROR`, and the log says only `ValidationError`.
   - The emulators ignore old names in fixtures without a message, for example `company_ref` and `department_transfer`.
     The company or the transfer is then missing.
5. Start the processes, and check the audit chain with `audit verify` as in section 7. Earlier decisions keep their old
   words in it.

**Later versions** change the database in the same way, at the first start and in one step: after an interruption the old
state is there, and the next start does it again. Schema 5 gives the trust label of a stored summary its own column.
Steps 1, 2, 3 and 5 apply. An older backup can be restored as in section 7: repeat the erasures first, then start.

If the start says that the database has a newer schema version, an older program has been started. Use the newer one.
A chat that was open during the upgrade answers once that it cannot tell what changed; read the ticket again.

## 9. Use a new version, and go back

**Call:** technical owner; not reached within 15 minutes [proposed]: deputy

### Use a new version

1. Try it on a test installation with made-up tickets first: the start with your policy files (a name that the program does not
   know stops it, and names for your own remarks begin with `x_`), the check of your policy, one note, one reply to a test
   recipient, `audit verify`.
2. Write down the versions of core, connector and bridge that you use **now**, and keep their installation files. Without
   them there is no way back. Keep a copy of `saf.yaml` and of your policy files, too.
3. Write down today's numbers from [the daily check](#the-daily-check).
4. Stop all processes that use the database, and make a [backup](#make-a-backup).
5. Update in this order: bridge (only osTicket), then core and connector together. A newer bridge works with an older
   connector as long as the first number of its version stays the same; otherwise its changelog says what to do.
6. Start the processes. Look at the first 10 answers yourself [proposed], notes and chat, before the rest of the team uses it.
7. Run the daily check after one hour, at the end of the day and on the next morning [proposed].

**Stop and go back when one of these is true** [proposed]:

| What you see | Stop at |
| --- | --- |
| A wrong text that reached a customer, or data that somebody must not see | The first one. Switch the AI off before anything else |
| Wrong or harmful drafts among the first 10 answers | 2 |
| `unclear_writes` or `set_aside`, not explained by an outage of the helpdesk | The first one that was not there before |
| Tickets given to a person without a reason that you understand, among the first 10 answers | 3 |
| An error in `audit verify` | The first one. [Section 3](#3-the-audit-chain-is-broken) first: do not lose the evidence |

`given_to_a_person` in the daily check does not help here: it counts the last 7 days, so the old version hides the new one.
The program counts only runs, not the answers in the chat. For the chat, the engineers' judgement is the only number.

**Decide within one working day** [proposed]. The way back loses everything that was stored since the backup, so it costs
more every hour. After that day, correct the new version instead of going back.

### Go back

Take back the policy files of step 2 as well: an older program refuses names that only the new one knows.

**What is lost:** records of the audit trail, drafts and approvals of **articles**, and the memory of tickets since the backup.
Notes, replies and changes in the helpdesk stay, but the old program does not know them. Keep the newer database as evidence.
Replies, ticket changes and pictures have databases of their own (`saf_replies.sqlite`, `saf_changes.sqlite`,
`saf_pictures.sqlite`). They stay as they are. Each has a version number of its own: a program that is too old for a
file refuses it, names both numbers and changes nothing. A program from before 2026-12-30 does not know these numbers.

1. Switch the AI off. With the **new** version, finish or cancel each open reply and ticket change (`saf-cli reply list`,
   `saf-cli change list`): the old one may not be able to read them.
2. Stop all processes that use the database.
3. Is `schema_version` in the daily check the same as before the update? Then the old program can read the main database: go on
   with step 5, and nothing in it is lost.
4. Otherwise restore the backup: [section 7](#restore), steps 2 to 5. This repeats the erasures and checks the chain. **Do not
   use `saf-cli reply` or `saf-cli change` before step 5 is done:** the new version would upgrade the backup.
5. Install the old versions in the opposite order: core and connector together, then the bridge. **Put the old `saf.yaml` and
   policy files back.** An unknown setting in `core`, `mcp` or `adapter` stops the start. An unknown rule in a policy file is
   **ignored without a message**, so with the new files a safety rule can be missing.
6. After a restore, do step 6 of section 7 now: look at the tickets that changed since the backup.
7. Start the processes, run the daily check, and read one ticket. Switch the AI on last.
8. Write down why you went back, with the ids of the tickets that showed it.

## Exercises

`tests/test_runbook.py` does this each time it runs: switch off and on, back up a database in use, put the copy in the
place of the lost one, check the chain, notice the restore and repeat an erasure, all on synthetic data.

An exercise by a person has **not** been done yet. Use the
[practice sheet](runbook-practice.md), before the first real customer and then every three months, and enter the result here:

| Date | Who (role) | What | Result |
| --- | --- | --- | --- |
| 2026-12-24 | Automated agent, no person; temporary database, synthetic data, simulated helpdesk | Switch off and on | Off: a note was refused (`BLOCKED`, `kill_switch`). On: the note was written. No restart |
| 2026-12-24 | As above, before the program had the list of erasures | Backup of a database in use, erasure and a new note after it, loss, restore | Chain and saved end were right. The erased person was back, and the record of the note was gone. The erasure was repeated and all numbers were 0. The simulated helpdesk still had the note, so it was not written twice |
| 2026-12-26 | Automated agent, no person; made-up database, simulated helpdesk | Backup of a database in use, then a new note and an erasure, loss, restore, start with a newer note version | Chain right. `repeat-erasures` found the erased person again and erased them; the next call found nobody. The note from after the backup was found in the helpdesk and not written twice |
| 2026-12-27 | Automated agent, no person; real osTicket 1.18.5 in Docker, real MCP server, made-up data | Parts A and C of the practice sheet | Off: `BLOCKED`, `kill_switch`; on again without a restart. Backup, a later note and an erasure, loss, restore: chain and saved end right, the erased person found again and erased, the later note found in osTicket and there once. 13 seconds for the restore by script; a person needs longer |
| 2026-12-27 | Automated agent, no person; emulators of HubSpot and osTicket, real MCP server, made-up keys and tickets | Part B of the practice sheet | New key read the ticket; the withdrawn one was refused and was in no output or log. The note from before was there once, also after a repeat; chain right. Finding: with osTicket the refusal was shown as `INTERNAL_ERROR`; corrected. Not tried: the pages of a real helpdesk, the sending key |
| 2026-12-30 | Automated test, no person; made-up database | The way back of section 9: backup, a newer database version, refusal of the old program, restore, chain, start of the old program | The old program refused the newer database and changed nothing in it. After the restore the chain was right and the old program started. The entry from after the backup was gone, as described |

Not tried in these exercises: attachments, customer replies and stored texts (`--blob-dir`).
