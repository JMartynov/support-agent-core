# saf-core

Headless agent core: a thin FSM over the adapter SDK. It has no knowledge of any helpdesk; the adapter is
loaded by name from `saf.yaml` (`adapter.plugin` + opaque `adapter.settings`, ADR-012).

| Module | What it does |
| --- | --- |
| `fsm/` | `AgentRunner`: INGEST → NORMALIZE → DEDUP_BASIC → CHECK_KILL_SWITCH → INVESTIGATE → PROPOSE → GROUNDING_VERIFY → POLICY_GATE → EXECUTE_WITH_LEDGER (→ RECONCILE) → AUDIT_LOG |
| `guardrails/` | normalisation, PII stripping, prompt boundaries / injection signal, SLA math (no LLM math), grounding |
| `policy/` | deterministic gate: AUTO_INTERNAL_NOTE, HITL_PAUSE or BLOCK |
| `knowledge/` | FTS5 search with tenant/status/date/visibility/ACL pre-filter; Curated KB Review Queue (`review_queue.py`: PII-masked `feedback_events`, candidates only as `draft` `approved_solution`, approval with a passphrase, reject/deprecate); `article_drafts.py`: a correction in the chat becomes a draft |
| `memory/` | `trust.py` (`TrustLevel`, `merge_taint`, stored-injection guard), `MemoryManager` over `message_dag` (branching, cycle-safe path), `case_summaries` (PII-stripped, taint-labelled) and `customer_facts` (key allowlist, live data wins), sliding TTL, purge and GDPR erasure |
| `gateway/` | read allowlist, session cache, hard budget (8 reads, 1 write, 60 s), idempotent note write; LoopCutoff (`loop_warning` on the 3rd identical read), OCC version check before the write (`STALE_CONTEXT_ABORT`), echo suppression (`echo_filter.py`), dead-letter queue (`dlq.py`), `RateLimiter` port + `InProcessTokenBucketLimiter` (backpressure, `daily_quota`) + `ConcurrencyGuard`, `CircuitBreaker` (`egress_adapter_cb` per adapter/tenant) |
| `reliability/` | `ExecutionLedger` (PENDING before every write, lease, `payload_hash`, checkpoints), `WriteReconciler` (Read-after-Timeout, branch A/B), `AuditTrailWriter` (hash chain, Zero-PII guard); `restore.py` notices that the database is an older copy (mark in `<database>.last-write`). Then the first note about an older message is preceded by a search for an earlier note of any workflow version (`gateway/own_notes.py`); an error of the search stops the write |
| `llm_router/` | `LLMClient` protocol, OpenAI-compatible, Anthropic, Ollama, `FakeLLMClient`; API keys only; `llm_provider_cb` per (provider, model) around every configured client; `LLMRouter` (tiers, fallback chain, `AI_UNAVAILABLE`), `ChatUpstream`s (Anthropic, OpenAI-compatible, Gemini, Ollama, fake), `pricing.py`, `prompt_layout.py` (prefix caching), `kill_switch.py` (`OrgKillSwitch`, hot reload) |
| `telemetry/` | Zero-PII span recorder with GenAI attribute names |

Minimal configuration:

```yaml
adapter:
  plugin: <adapter name>      # required; no default
  settings: {}                # passed to the plugin unchanged
core:
  acl_scopes: [l1_support]
  policy_files: [policies.yaml]
  kill_switch_file: kill_switch.yaml   # missing file = AI off
  rubric_file: rubric.md
llm: {provider: ollama, model: <local model>}   # on this computer; a paid model needs paid_calls, see below
```

LLM router — an `llm` block with `tiers` builds an `LLMRouter` instead of a single client:

```yaml
llm:
  paid_calls: refused                   # default: only this computer and local_hosts are called
  enforce_eu_or_local_only: true        # only eu_hosts, loopback and local_hosts
  eu_hosts: [llm-eu.example.test]       # explicit allowlist; nothing is inferred from a URL
  local_hosts: [ollama]                 # e.g. the Docker service name of Ollama; never a proxy to a paid model
  retry_after_budget_sec: 2             # Retry-After of a 429 honoured once per upstream within this
  tier_by_purpose: {investigate: fast, triage: fast, draft: reasoning, handoff: reasoning}
  tiers:
    fast:
      - {provider: ollama, model: <local model>, base_url: http://ollama:11434}
    reasoning:   # primary first; backup regions of the same model are tried before other models
      - {provider: openai_compatible, model: <model>, region: eu, base_url: https://llm-eu.example.test/v1, api_key_env: <ENV NAME>}
      - {provider: openai_compatible, model: <model>, region: eu2, base_url: https://llm-eu2.example.test/v1, api_key_env: <ENV NAME>}
      - {provider: anthropic, model: <model>, region: eu, base_url: https://<eu endpoint>, api_key_env: <ENV NAME>}
  pricing:                              # optional; the core ships no prices
    pricing_version: <your version label>
    currency: EUR                       # USD or EUR; no exchange rates are applied
    models:
      openai_compatible/<model>: {input_per_1m: <rate>, output_per_1m: <rate>, cached_input_per_1m: <rate>}
```

**Paid calls are blocked**. A model that is neither on this computer nor on a host
in `local_hosts` counts as paid: it is never called, not as a fallback either, and the program says so at start. In the
example above only Ollama is called. If no other model is left, notes are written without AI (`paid_calls_refused`), as
with the kill switch. Only another value of `paid_calls` opens it; that is a decision of the owner. `local_hosts` is
your statement that a host costs nothing. Never name a proxy there: a program that passes calls on to a paid model is not
noticed. Cloud models of Ollama (names ending in `:cloud` or `-cloud`) count as paid on every host. The
engineer's own Claude in the chat is not a call of this program and is not affected.

**Daily limit for money** ([ADR-014](../../docs/adr/ADR-014-daily-money-limit.md), not in use until the owner decides). With
`paid_calls: allowed_with_daily_limit` the highest possible cost of each request is reserved before it is sent, and nothing is
sent when the money of the day does not cover it:

```yaml
llm:
  paid_calls: allowed_with_daily_limit
  daily_limit:
    amount: "<amount>"              # for each tenant and UTC day; in quotes, because a number with a point is refused
    amount_all_tenants: "<amount>"  # all tenants of this database together; default: the same as amount
    currency: EUR                   # must be the currency of llm.pricing; no conversion
    database: <full path>           # one file for every process that shares the budget; a relative path is refused
    warn_at_percent: 80             # one line in the log for each tenant, day and process
    max_input_bytes: 200000         # a larger request is refused
```

`llm.pricing` needs `input_per_1m` and `output_per_1m` above zero for every paid model, also in the block with a single
`provider`, and `cache_write_per_1m` for `anthropic`. Anything missing stops the start. The day changes at midnight UTC.
Without money the run writes its note without AI (`daily_limit_reached`). If the limit cannot be checked, nothing is called
and a person gets the ticket (`daily_limit_not_checked`). Set a limit at the provider as well: ADR-014 lists what this one
cannot see. Today's state, read only:

```bash
saf-cli spend today --tenant <tenant_id> --config saf.yaml   # used, reserved, left and the limits
```

Providers: `anthropic` (`x-api-key` only; consumer OAuth tokens such as `sk-ant-oat…` and any `auth_mode` other than
`api_key` are refused with `UnsupportedAuthModeError`), `openai_compatible` (`key_header: authorization|api-key`),
`gemini` (`x-goog-api-key`, optional `path` with `{model}`), `ollama` (local, never priced). Keys come only from the
environment variable named in `api_key_env`; any credential in the file (`api_key`, `oauth…`, tokens) is refused with
`UnsupportedAuthModeError`. A `base_url` must not carry a query string, a fragment or port 0. When every candidate fails or
its breaker is OPEN, the run degrades to `degraded_mode=ai_unavailable` / `error_code=AI_UNAVAILABLE`: SLA timers,
knowledge links and the missing-field checklist still go into an internal note marked `HITL_PAUSE` (`ai_unavailable`).
Costs (`estimated_cost_usd`, `currency`, `pricing_version`) are written to `workflow_runs` and the `saf.llm` span; they
stay `NULL` for local or unpriced models.

Kill switch: an `AgentRunner` built from `load_core_settings` re-reads `core.kill_switch_file` (an
`OrgKillSwitch`) whenever the file changes, so the next ticket sees an edit without a restart. A missing or invalid
file means AI off. `SAF_AI_ENABLED=false` (anything but `1/true/yes/on`) switches AI off for every tenant, with or
without a file, and can never switch it on. Without a file the value loaded at start-up applies (AI on).
The MCP server keeps its own watcher and does not read `SAF_AI_ENABLED` yet (follow-up).

Run the core over a simulator suite: `ticket-sim all --adapter <name> --fixtures … --agent core --agent-config saf.yaml`
(`--llm fake` is the default; `--llm config` uses the `llm` block).

Verify a tenant's audit trail: `saf-cli audit verify --tenant <tenant_id> --db <path>` — exit 0 when the hash
chain is intact and no stored record holds raw PII, 1 with the first broken `decision_id` otherwise.

What led to an answer: `saf-cli audit show --tenant <tenant_id> --ticket <id> --db <path>` prints the records of
one ticket. `config_identity`: version and commit of the core and of the connector (with its name), version of the adapter interface and of the plugin in the helpdesk, hashes of rules, settings and fixed prompt, models.
`run_details`: hash of ticket id and version, articles with the hash of their text, model calls in order, fallback,
failed attempts. `not recorded` is shown for older records, for steps that no model wrote (such as an approval by
command, `note absent`, `note settle` or a download) and for the short record after a failed one. Every field of the core settings is in the settings hash except
those in `saf_core.identity.NOT_IN_SETTINGS_HASH`.

A note of an automatic run whose outcome stayed open: `saf-cli note open --tenant <tenant_id> --db <path>` lists each one
with its marker and ticket. A run that crashed left no record, so the tickets of that time are named instead: find the right one and add `--ticket <id>` to `note settle`. Look at the
ticket, then record what you saw. It asks for the last characters of the marker, sends nothing and is audited:

```bash
saf-cli note settle --tenant <tenant_id> --marker <marker> --found --by <staff id> --db <path>     # counts as answered
saf-cli note settle --tenant <tenant_id> --marker <marker> --missing --by <staff id> --db <path>   # may be written again
```

The earliest time is 5 minutes after the last attempt. An open request in your own queue for this note stays there: close
it yourself. Engineer notes from the chat have `saf-cli note absent`, customer replies `saf-cli reply resolve`. **Gap:** no
command settles an open note with a proposal of the agent, or a hand-over note, that was written from the chat (its marker
has 32 characters after `saf-`, maybe with an ending).

Dead-letter queue: a ticket event whose data cannot be parsed or normalised is dead-lettered after 3 failed
runs (`workflow_runs.fsm_state = DEAD_LETTER`, a human is asked through `AgentRunner.human_queue`).
`saf-cli dlq list --tenant <tenant_id> --db <path>` lists metadata only (`run_id`, `external_ticket_id`, `error_code`,
`attempts`, `created_at`); `saf-cli dlq replay --tenant <tenant_id> --run-id <id> --db <path>` resets the counter
(audited) so the next delivery processes the ticket again.

Memory of earlier tickets: `core.memory.enabled: true` keeps a short summary of each finished run (`keep_days`, 30 by
default), without a request to the helpdesk. Only the chat of the MCP server shows it, with the customer's other tickets. Off by
default; a missing or damaged memory stops no ticket.

Memory and GDPR (all output is counts only):

```bash
saf-cli memory purge-expired --tenant t1 --db agent.db [--now 2026-12-22T00:00:00Z] [--blob-dir ./blobs]
saf-cli gdpr delete-subject --tenant t1 --subject subj_pseudo_42 --db agent.db            # dry run
saf-cli gdpr delete-subject --tenant t1 --subject subj_pseudo_42 --db agent.db --confirm --blob-dir ./blobs \
    --erasure-copy /other/disk/saf_erasures.jsonl [--staging-file evals/kb_staging.jsonl]
saf-cli gdpr repeat-erasures --tenant t1 --db agent.db --since 2026-12-24T14:07:27Z --erasure-copy /other/disk/saf_erasures.jsonl --confirm
```

A confirmed erasure is first written to `saf_erasures.jsonl` next to the database and to the copy in another folder
(tenant, opaque reference, time). If one of the two cannot be written, nothing is erased. After a restore,
`repeat-erasures` erases everyone again who was erased since `--since` (the start of the backup minus one hour) ([runbook](../../docs/runbook.md), section 7). A host that calls
`MemoryManager.delete_subject` itself writes the list with `ErasureList.record` first.

`purge-expired` deletes `message_dag`/`case_summaries` rows with `expires_at <= now` (TTL 30 days, renewed on use) and
their blob files. `delete-subject` erases the subject's `message_dag`, `case_summaries`, `customer_facts` and personal
`knowledge_chunks` (and FTS entries, optimised so no tombstoned term remains), the feedback events linked to the subject,
its candidate lines in the `--staging-file`s, and blob files; `audit_trail_decisions` is never touched and gets one
counts-only record. Both refuse (exit 1) when rows reference blobs but `--blob-dir` is missing, so no file is orphaned,
and exit 1 (`ok: false`) when a blob file could not be removed (its name is kept in the database and
retried on the next run, unless a live row references the name again) or was refused, or a staging file could not be cleaned, the audit record could not be written (`audit_write_failed`) or blob
names are still queued under another blob directory (`blobs_queued_other_dirs`). Staging files that approvals
exported a subject's candidates to are recorded and cleaned without `--staging-file`.

Curated knowledge: `saf-cli kb list --status draft|active|deprecated|all`, `saf-cli kb show --id <chunk id>` (masked
body, `acl_scope`, source), `saf-cli kb reject --id <chunk id> --reason <text>`, `saf-cli kb deprecate
--id <chunk id>` — each with `--tenant` and `--db`; a validation failure exits 1.

`saf-cli kb approve --id <chunk id> --approver <staff id> --reviewer <role> --effective-from <iso> --config <saf.yaml> [--public]
[--effective-to <iso>] [--product-version <v>] [--staging-file <jsonl>]` needs a person: an interactive terminal and the
passphrase of a registered approver (`saf-cli kb register`, or the approvers of customer replies). Tenant and database come
from `saf.yaml`. See [from a correction to an article](../../docs/article-drafts.md). Approved solutions only are exported
to the golden staging file.

Search words: `saf-cli kb words --id <article id> --set "no sound, cannot log in" --reviewer <role>` adds what customers
call the problem to any article; without `--set` it shows them. They only help to find the article: they are never shown as
part of it and are no evidence for a reply. A sync from the helpdesk keeps them.

For the other `kb` commands `--id` is the item's chunk id as `kb list` prints it (`kbq-<feedback id>-<timestamp>-<suffix>`), never the
reused numeric row id. Only queue items are touched, and the helpdesk sync never overwrites or deprecates them.

Client-side limits come from the adapter's `rate_limit_profile` (`requests_per_window`, `window_sec`,
`max_concurrent_requests`, `daily_quota`); a distributed limiter can replace the in-process one through
`AgentRunner.rate_limiter` (any object with `async acquire(key)`).
