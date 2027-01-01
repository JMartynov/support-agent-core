# All settings

Every setting, file and environment variable of the core, taken from the code. A test compares the names in the tables with the
program. How the settings work together, with a commented example: [connect Claude](mcp-configs/README.md#2-configure-safyaml).

## The files

| File | What it holds | Named in | A change works |
| --- | --- | --- | --- |
| `saf.yaml` | Everything below. Never a key | `--config` or `SAF_CONFIG` | After a restart of the server, which means: start Claude again |
| Policy files | Topics, words and statuses: [your rules](#policy-file) | `core.policy_files` | After a restart |
| Kill switch file | [Switch the AI off](#kill-switch-file) | `core.kill_switch_file` | At once, for the next step |
| Rubric file | Free text for the model of automatic runs | `core.rubric_file` | After a restart |
| Known problems | [Problems that the search in files knows](#known-problems-file) | `mcp.attachments.known_problems_file` | After a restart |
| Approvers | Who may approve. Made by [`register`](cli.md#approvers), never by hand | `approver_file` of each function | At the next command |

`saf-cli` reads `saf.yaml` at every call.

**Paths.** A relative path in `core`, `mcp`, `customer_replies`, `ticket_changes`, `picture_release`, `human_cases` and
`article_drafts` starts at the folder of `saf.yaml`. A path in `adapter.settings` belongs to the connector and starts at the folder in
which the program was started: write the full path there. `llm.daily_limit.database` must be a full path.

**Mistakes.** An unknown name inside a section stops the start with exit code 2, for example
`saf-mcp-server: invalid mcp section: tenant_idd`. **An unknown section is not noticed:** if you write `coree:`, the program uses the
defaults of `core`. Check the names of the sections yourself.

**The smallest `saf.yaml`:**

```yaml
adapter:
  plugin: osticket        # or hubspot
  settings: {}            # see the page of your connector
mcp:
  tenant_id: my_team
  acl_scopes: [support]
```

| Section | For | Default |
| --- | --- | --- |
| [`adapter`](#adapter) | Which helpdesk | Needed |
| [`mcp`](#mcp) | The server for Claude | Needed for the server |
| [`core`](#core) | Rules, limits, switch | See there |
| [`customer_replies`](#customer_replies) | Replies that a person approves | Off |
| [`ticket_changes`](#ticket_changes) | Ticket changes that a person approves | Off |
| [`picture_release`](#picture_release) | One picture for Claude | Off |
| [`human_cases`](#human_cases) | List of tickets that need a person | Off |
| [`article_drafts`](#article_drafts) | A correction in the chat becomes a draft article | Off |
| [`llm`](#llm) | Models for automatic runs. **The server for Claude does not use it** | None |

## adapter

| Setting | Meaning | Type | Default |
| --- | --- | --- | --- |
| `plugin` | Name of the installed connector: `osticket` or `hubspot`. The variable `SAF_ADAPTER_PLUGIN` replaces it | text | none, needed |
| `settings` | Given to the connector as it is | mapping | `{}` |

All settings of the connectors: [osTicket](https://github.com/JMartynov/adapter-osticket/blob/main/docs/configuration.md),
[HubSpot](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/configuration.md).

## mcp

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `tenant_id` | A name for your helpdesk. One for each helpdesk. Claude cannot choose it | text, 1 to 128 characters | needed |
| `acl_scopes` | Access scopes. A ticket or article with another scope is not found | list of texts | `[]` |
| `staff_ref` | Your staff id in the helpdesk: for "my tickets" and the audit trail. No name, no e-mail address | letters, digits, `_ . : -` | none |
| `database` | Ledger, audit trail and index of the articles | path | `saf_mcp.sqlite` |
| `token_env` | HTTP only: name of the variable with the token | capital letters, digits, `_` | `SAF_MCP_TOKEN` |
| `allowed_origins` | HTTP only: more web origins that may call. This computer always may | list | `[]` |
| `allowed_hosts` | HTTP only: more host names. Needed with `--host 0.0.0.0` | list, `name` or `name:port` | `[]` |
| `knowledge_refresh_min` | After so many minutes the articles are read again | 1 to 1440 | `15` |
| `handover_draft` | The hand-over note also shows the draft reply that nobody approved | true, false | `false` |
| `max_handover_notes` | Hand-over notes for one state of a ticket and one reason | 1 to 20 | `5` |
| `test_ticket_allowlist` | For tests: only these ticket ids can be opened. `[]` refuses all | list of ids in quotes | not set: no limit |
| `colleague_recent_min` | Show a hint if a colleague wrote in the last minutes | 1 to 10080 | `60` |
| `company_rules` | Your own working rules for Claude | [see below](#mcpcompany_rules), at most 30 | `[]` |
| `attachments` | Reading attached files | [see below](#mcpattachments) | off |
| `support_chat` | Discussing a ticket with Claude | [see below](#mcpsupport_chat) | off |
| `ticket_search` | Finding and counting tickets | [see below](#mcpticket_search) | off |
| `sources` | Internal sources of your own | [see below](#mcpsources) | `{}` |

### mcp.attachments

The connector needs its own switch for downloads, too. Contents of files go to the model; names in them are not masked.

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `enabled` | Adds the tool `open_ticket_file` | true, false | `false` |
| `folder` | Where the files are kept | path | `saf_attachments` |
| `keep_days` | Then they are deleted | 1 to 30 | `7` |
| `closed_statuses` | Status ids of closed tickets: their files are deleted and not downloaded again | list of ids in quotes | `[]` |
| `known_problems_file` | [List of known problems](#known-problems-file) | path | none |
| `hide_passwords` | Try to hide passwords and keys in what is shown. It can miss some | true, false | `false` |

### mcp.support_chat

The section switches the chat on, also if it is empty: `support_chat: {}`. More: [support chat](support-chat.md).

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `stages` | Status id of the helpdesk → stage of the work: `intake`, `first_response`, `waiting_on_us`, `technical_investigation`, `waiting_on_customer`, `closing` | mapping, ids in quotes | `{}`: who wrote last decides |
| `write_only_to_open_ticket` | Notes and replies only on the ticket that the chat is open for | true, false | `true` |
| `attachments` | Old place of `mcp.attachments`. Only one of the two may be there | as there | – |
| `company_rules` | Old place of `mcp.company_rules`. Only one of the two may be there | as there | – |

### mcp.company_rules

A list. What the rules can and cannot do: [company rules](mcp-configs/README.md#2-configure-safyaml).

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `id` | Short name, each only once | small letter first, then small letters, digits, `-`, `_`; at most 40 | needed |
| `text` | The rule, one line, no personal data and no secret | at most 300 characters | needed |
| `stages` | Only in these stages | names from `support_chat.stages` | all stages |

30 rules of 300 characters each do not fit. All rules together may have about 1,300 characters when all tools are on, a little more with
fewer tools. If they are longer, the server does not start (exit code 2): `the rules are too long for one tool result`. The message says by
how much.

### mcp.ticket_search

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `enabled` | Adds the tool `find_tickets`, if the connector can search | true, false | `false` |
| `max_per_minute` | Searches and counts per minute of this server | 1 to 120 | `20` |
| `waiting_limit_min` | Who waits longer comes first when you ask "what next?" | 1 to 525600 | none |

### mcp.sources

A mapping: the name that Claude sees → the source. A name has small letters, digits and `_`, at most 40 characters. A source is a plugin
of your own. A source that is named but not installed stops the start.

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `plugin` | Name of the installed plugin (entry point group `saf.sources`) | small letters, digits, `_` | needed |

All other names in the entry go to the plugin.

## core

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `policy_files` | [Your rules](#policy-file). Files are joined; for the same value the later file wins | list of paths | `[]` |
| `kill_switch_file` | [Switch the AI off](#kill-switch-file) | path | none: AI on |
| `rubric_file` | Text with quality rules for the model of automatic runs. If the file is missing, the start ends with a traceback (`FileNotFoundError`) | path | none |
| `knowledge_visibility` | What the search may find at most | `public`, `internal` | `internal` |
| `budget_max_reads` | Automatic run: reads for one ticket | 1 or more | `8` |
| `budget_max_writes` | Automatic run: writes for one ticket | 0 or more | `1` |
| `budget_wall_clock_sec` | Automatic run: longest time in seconds | above 0 | `60` |
| `max_investigation_rounds` | Automatic run: how often the model may ask for more | 0 or more | `3` |
| `credential_redaction_kinds` | Found secrets of these kinds give the ticket to a person | list of names | `MONGODB_URI`, `PRIVATE_KEY`, `TOKEN` |
| `memory` | Short summaries of earlier tickets | see below | off |

`tenant_id`, `acl_scopes`, `database` and `staff_ref` are accepted here for older files but not used: write them under `mcp`.

### core.memory

What it keeps and how to delete it: [memory of earlier tickets](mcp-configs/README.md#6-the-tools).

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `enabled` | Keep summaries and show them for the same customer | true, false | `false` |
| `keep_days` | Days from the last summary | 1 to 365 | `30` |

### Policy file

An unknown name stops the start and the message proposes the right one. Names that begin with `x_` are for your own remarks. Words
are regular expressions (search patterns); a pattern that could run for very long is refused at the start.

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `version` | For you; not used | number | `1` |
| `topics` | Topic → `{risk: LOW, MEDIUM or HIGH}` | mapping | `{}`. Risk `MEDIUM` if left out |
| `stop_topics_high` | Topics that always go to a person | list | `billing_refund`, `licensing_transfer`, `access_reset`, `gdpr_delete` |
| `topic_keywords` | Topic → words that show it. `customer_replies` needs words for every stop topic | mapping of lists | `{}` |
| `topic_flags` | Topic → labels for the person who reads the result | mapping of lists | `{}` |
| `mandatory_fields` | Topic → facts that a ticket needs. Missing ones are named | mapping of lists | `{}` |
| `field_patterns` | Fact → pattern that finds it in the text | mapping | added to `os`, `ram`, `client_version`, `error_id`, `error_code` |
| `wait_markers` | Words with which a customer asks us to wait | list | English words such as "vacation", "out of office", "back on" |
| `waiting_staff_statuses` | Statuses in which the customer waits for us | list of ids | `waiting_on_l2`, `waiting_on_staff`, `escalated` |
| `waiting_client_statuses` | Statuses in which we wait for the customer | list of ids | `waiting_on_customer`, `waiting_on_client`, `pending_customer` |
| `not_waiting_statuses` | Statuses in which nobody waits | list of ids | `closed`, `resolved`, `archived` |
| `cluster_rule` | When similar tickets count as one incident | see below | see below |

`cluster_rule`:

| Name | Meaning | Allowed values | Default |
| --- | --- | --- | --- |
| `min_tickets` | So many similar tickets | 2 or more | `3` |
| `window_min` | In so many minutes | above 0 | `120` |
| `distinct_companies` | Only if they come from different companies | true, false | `true` |
| `duplicate_window_hours` | Hours in which a similar ticket counts as a probable duplicate | above 0 | `24` |

Example:

```yaml
topics:
  connection: {risk: LOW}
topic_keywords:
  connection: [cannot connect, connection]
  billing_refund: [refund]
waiting_staff_statuses: ["1"]
not_waiting_statuses: ["3"]
```

### Kill switch file

```yaml
default: {ai_enabled: true}
tenants:
  my_team: {ai_enabled: true, customer_replies_enabled: false, ticket_changes_enabled: false}
```

| Name | Meaning | If it is missing |
| --- | --- | --- |
| `default.ai_enabled` | For every tenant without an own entry | off |
| `tenants.<id>.ai_enabled` | For this tenant | as `default` |
| `tenants.<id>.customer_replies_enabled` | Customer replies may be prepared and sent | off |
| `tenants.<id>.ticket_changes_enabled` | Ticket changes may be proposed and made | off |

If the file is named but missing or damaged, the AI is off. What still works then: [runbook](runbook.md#switch-the-ai-off).

### Known problems file

```yaml
problems:
  - id: disk_full
    meaning: The disk of the server is full.
    all_of: ["No space left on device"]
    status: confirmed
```

`all_of`: 1 to 5 plain texts that must all be in the file. `status`: `proposed` (default, shown as a possible cause) or `confirmed`. At
most 100 problems and 256 KiB.

## customer_replies

How to switch it on, with everything else that it needs: [customer replies](customer-replies.md).

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `enabled` | Claude can prepare replies | true, false | `false` |
| `test_targets_only` | Send only to test recipients. `false` stops the start in this version | `true` | `true` |
| `max_risk` | Highest risk of a topic that may get a reply | `LOW`, `MEDIUM` | `LOW` |
| `languages` | Languages that your `topic_keywords` cover. A message in another language goes to a person | `en`, `de`, `fr`, `es`, `it`, `pt`, `nl`, `pl` | `[en]` |
| `allowed_domains` | Domains and IP addresses that a reply may name without a cited public article | list | `[]` |
| `harmless_names` | Product names that look like a password, such as "AcmeDB" | at most 50 | `[]` |
| `database` | Prepared texts and approvals | path | `saf_replies.sqlite` |
| `approver_file` | Who may approve | path | `saf_approvers.json` |
| `review_ttl_sec` | So long a person may read before the approval | 60 to 900 | `900` |
| `approval_ttl_sec` | So long an approval is valid | 30 to 900 | `120` |
| `draft_ttl_sec` | So long a prepared reply waits | 300 to 86400 | `14400` (4 hours) |
| `retention_days` | Then the rows are deleted | 1 to 365 | `30` |
| `max_checked_chars` | So much of a conversation is checked; a longer one goes to a person | 1000 to 200000 | `40000` |
| `scripted_approver` | For automatic tests only | see below | off |

`scripted_approver` is only for tests with made-up tickets:

| Name | Meaning | Default |
| --- | --- | --- |
| `enabled` | `saf-cli reply test-approve` works | `false` |
| `confirm_doubtful_on_emulator` | It may also confirm marked passages, on an emulator | `false` |
| `confirm_data_validation_on_test_account` | It may confirm one kind of marked passage on a test account | `false` |

## ticket_changes

How to switch it on: [ticket changes](ticket-changes.md).

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `enabled` | Claude can propose changes | true, false | `false` |
| `fields` | What may be proposed | `status_ref`, `priority_ref`, `group_ref`, `assigned_staff_ref` | `[]` |
| `test_targets_only` | Only on test systems. `false` stops the start in this version | `true` | `true` |
| `database` | Proposals and approvals | path | `saf_changes.sqlite` |
| `approver_file` | Who may approve | path | `saf_approvers.json` |
| `review_ttl_sec` | So long a person may read before the approval | 60 to 900 | `900` |
| `approval_ttl_sec` | So long an approval is valid | 30 to 900 | `120` |
| `draft_ttl_sec` | So long a proposal waits | 300 to 86400 | `14400` |
| `retention_days` | Then the rows are deleted | 1 to 365 | `30` |

## picture_release

How to use it: [release a picture](release-a-picture.md).

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `enabled` | A person can release one picture for Claude | true, false | `false` |
| `test_targets_only` | Only tickets of a test system | `true` | `true` |
| `database` | Releases, without pictures | path | `saf_pictures.sqlite` |
| `approver_file` | Who may release | path | `saf_approvers.json` |
| `release_ttl_sec` | So long Claude can open the picture | 60 to 3600 | `900` |
| `review_ttl_sec` | So long a person may look before the release | 60 to 900 | `900` |
| `retention_days` | Then the rows are deleted | 1 to 365 | `30` |
| `scripted_release` | For automatic tests only: `saf-cli picture test-release` works | true, false | `false` |

## human_cases

How to use it: [runbook](runbook.md#store-the-cases-and-tell-a-person).

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `enabled` | `saf-cli case` works | true, false | `false` |
| `tell_by` | How a person hears of a new case | `nothing`, `ticket_note`: an internal note in the ticket | `nothing` |
| `database` | The list | path | `saf_cases.sqlite` |
| `most_told_per_run` | At most so many notes for each `case update` | 1 to 100 | `10` |
| `retention_days` | Closed cases are deleted then | 1 to 365 | `90` |

## article_drafts

How to use it: [article drafts](article-drafts.md).

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `enabled` | Claude can store a correction as a draft article | true, false | `false` |
| `approver_file` | Who may approve articles | path | that of `customer_replies` |

## llm

Only for automatic runs (`ticket-sim --agent core --llm config`), the judge of `saf-cli evals` and `saf-cli spend`. **Claude in the chat
does not need it, and the MCP server does not read it.** Examples and the rules for paid calls:
[core package](../packages/core/README.md).

There are two forms. With `tiers`, several models are tried in order:

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `tiers` | `fast` and `reasoning`, each a list of [models](#llmtiers) | mapping | needed |
| `tier_by_purpose` | Which tier for `investigate`, `triage`, `draft`, `handoff` | mapping | the first two `fast`, the others `reasoning` |
| `paid_calls` | May a model that costs money be called? | `refused`, `allowed_with_daily_limit`, `allowed_without_limit` | `refused` |
| `daily_limit` | [Most money for a day](#llmdaily_limit) | mapping | none |
| `pricing` | Your prices: `pricing_version`, `currency` (`USD`, `EUR`) and `models` | mapping | none |
| `enforce_eu_or_local_only` | Refuse every host that is not listed | true, false | `false` |
| `eu_hosts` | Hosts that count as in the EU. Your statement; the program cannot check it | list | `[]` |
| `local_hosts` | Hosts that cost nothing. Never name a proxy to a paid model | list | `[]` |
| `retry_after_budget_sec` | So long it waits once if a provider asks for it | 0 to 30 | `2` |

A model in `pricing.models` is named `provider/model` and has `input_per_1m` and `output_per_1m`, and if the provider has them
`cached_input_per_1m` and `cache_write_per_1m`: the price for a million tokens.

Without `tiers`, `llm` itself describes one model with `provider` (`anthropic`, `openai_compatible`, `ollama`), `model`, `base_url`,
`api_key_env`, `auth_mode` and `key_header` as in the next table, and may have `paid_calls`, `daily_limit`, `pricing` and `local_hosts`.

### llm.tiers

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `provider` | Kind of the service | `anthropic`, `openai_compatible`, `gemini`, `ollama` | needed |
| `model` | Name of the model | text, at most 128 characters | needed |
| `base_url` | Address | address | needed, except for `anthropic` and `ollama` |
| `api_key_env` | **Name** of the variable with the key. A key in the file is refused | text | none |
| `region` | Label for the records | letters, digits, `_ . -` | `default` |
| `auth_mode` | Only keys are accepted, no sign-in of a subscription | `api_key` | `api_key` |
| `key_header` | `openai_compatible`: how the key is sent | `authorization`, `api-key` | `authorization` |
| `path` | `gemini`: another path, with `{model}` in it | begins with `/` | none |

### llm.daily_limit

| Setting | Meaning | Type and allowed values | Default |
| --- | --- | --- | --- |
| `amount` | For each tenant and day (UTC) | number in quotes, such as `"5.00"` | needed |
| `amount_all_tenants` | For all tenants together | number in quotes | as `amount` |
| `currency` | As in `pricing` | `USD`, `EUR` | needed |
| `database` | Full path; one file for all programs that share the money | full path | needed |
| `warn_at_percent` | One line in the log from here on | 1 to 100 | `80` |
| `max_input_bytes` | A larger request is refused | 1000 to 1000000 | `200000` |

## Environment variables

Keys are never in a file of this project. They are in the environment of the program that needs them.

| Variable | Used by | Meaning |
| --- | --- | --- |
| `SAF_CONFIG` | server, `saf-cli` | Path of `saf.yaml` if `--config` is missing |
| `SAF_ADAPTER_PLUGIN` | server, `saf-cli` | Replaces `adapter.plugin` |
| `SAF_AI_ENABLED` | server, automatic runs | Can only switch the AI **off**: every value except `1`, `true`, `yes`, `on` does it |
| `SAF_MCP_TOKEN` | server with HTTP | The token, at least 32 characters. Another name with `mcp.token_env` |
| The names in `api_key_env` | automatic runs, judge | Keys of model providers |
| The keys of the helpdesk | connector | See the page of your connector. **The key that sends replies or changes tickets must not be in the environment of the server:** it does not start then |
| `SUPPORT_AGENT_HOME` | `support-agent` | Folder for its files instead of `support-agent` in your user folder |
| `SUPPORT_AGENT_COMMAND`, `SUPPORT_AGENT_HELPDESK` | `support-agent` | Set by the installers and by the program itself, not by you |
| `SAF_SIM_SECRET_ENVS` | `ticket-sim` | Names of variables, with commas, that hold secrets |
| `SAF_TEST_MODE` | `ticket-sim` | `1`: `cleanup` also deletes the audit trail of the test tenant |
| `CLAUDE_CODE_OAUTH_TOKEN` | testkit | Your subscription token from `claude setup-token`, only for tests with a real Claude |
| `SAF_EVALS_LIVE_JUDGE_CONFIG` | tests of `saf-evals` | `saf.yaml` of a real judge. May cost money |
| `SAF_AFFECTED_MODULES` | testkit | Set by `saf_testkit.affected`, not by you |
