# Adapter interface reference (adapter API 2.5)

_Status: implemented (`saf-adapter-sdk` 0.1.0, adapter API 1.0.0), 2026-12-21, under ADR-012
([adapter-plugins.md](adapter-plugins.md)). All [proposed] fields below were implemented as written and are
now part of adapter API 1.0; changes need a new minor (additive) or major (breaking) API version._

_API 1.1 added customer replies (§ 4.11). API 1.2 (2026-12-23, `saf-adapter-sdk` 0.3.0) adds what the complete
helpdesk workflows need and 1.1 lacked (§ 4.12 to 4.14). Every new field has a default and both new ports are optional,
so an adapter written for 1.1 loads unchanged. CONF-22, CONF-23 and CONF-24 also apply to such an adapter: a cursor that
never ends, no undeclared loss of characters (an adapter that loses emoji without declaring it now fails), and no field
that is ignored while success is reported._

_API 1.3 (`saf-adapter-sdk` 0.4.0) adds the optional ticket search (§ 4.15). Adapters written for 1.2 load
unchanged; CONF-26 applies only when an adapter offers the search._

_API 1.4 (`saf-adapter-sdk` 0.5.0) adds `sending_key_variables` (§ 4.16). An older adapter still loads, but the MCP
server does not start with one that can send replies or change fields until it has the method (CONF-27)._

_API 1.5 (`saf-adapter-sdk` 0.6.0) adds `is_source_incomplete` to the ticket bundle (§ 4.2). It is optional: an older
adapter loads unchanged. An adapter that leaves out messages must set it (CONF-05)._

_API 2.0 (`saf-adapter-sdk` 0.7.0) gives names that came from one helpdesk or one sales process a neutral word. The
registry refuses an adapter written for 1.x. The models refuse the old names, because an unknown field is otherwise
ignored and its value would be lost:_

| API 1.x | API 2.0 |
| --- | --- |
| `department_ref`, `departments` | `group_ref`, `groups` |
| event `department_transfer` | `group_transfer` |
| `topic_ref`, `topics` | `category_ref`, `categories` |
| `category_ref` of a knowledge item | `knowledge_category_ref` |
| `company_ref` | `organization_ref` |
| `sla_plans` | `slas` |
| `open_deal_refs` | `open_sales_refs` |
| customer fact `discovery_call_candidate` | `sales_follow_up_candidate` |
| `supports_customer_graph` | `supports_customer_context` |
| knowledge types `faq`, `canned` | `article`, `template` |
| `supports_sidebar_card_ui`, `supports_template_search_api`, `acl_model` | removed; the core never read them |

The results of the MCP tools changed in the same way. Anyone who evaluates them needs these names:

| Before | Now |
| --- | --- |
| `company_known` | `organization_known` |
| `open_deal_count` | `open_sales_count` |
| `source`: `customer_graph` | `customer_context` |

_API 2.2 adds `message_ref` to a timeline entry (§ 4.3), so that the core recognises a reply that it sent. It is
optional: an older adapter loads unchanged and behaves as before (CONF-28)._

_API 2.3 adds `unread_note` to the ticket bundle (§ 4.2): one or two short sentences that say what the adapter could not
read. It is optional; without it the tools show a general sentence for a ticket that counts as `ticket_incomplete`._

_API 2.4 adds `helpdesk_plugin_version` to the capabilities (§ 3). It is optional. Name, version and commit of the adapter
itself need no field: the core finds them by the entry point of the package._

_API 2.5 (2026-12-30) deprecates `update_metadata(mode="apply")`: every adapter refuses it with
`CapabilityNotSupportedError` (§ 4.13, CONF-29). It goes with version 3.0. An older adapter still loads, but one that
applies the change no longer passes the conformance suite. It also adds the optional error `WriteNotSentError` (§ 5,
CONF-30): the adapter is certain that no byte of a write left. CONF-31 changes a ticket while
the list of changes is read (§ 4.1)._

_API 2.5 also adds `settings_sha256` to the capabilities (§ 3): a hash of the settings that decide which data the core
sees. It is optional._

This is the **only** contract between `support-agent-core` and a helpdesk. The core talks to every helpdesk through
these types and nothing else; an adapter plugin implements them. Everything here lives in
`support-agent-core/packages/adapter-sdk` (`saf_adapter_sdk`).

**Source markers.** Each field is marked:

- **[spec]** — named in the original specification (v1.2) or the v2.1 baseline.
- **[proposed]** — the spec names the type but not this field; added here so the interface is complete.
  The [proposed] items of API 1.0 were implemented as written. Changes go through this document.

## 1. Rules every adapter follows

1. **Async only.** Every protocol method is `async`.
2. **Allowlist projection.** Adapters return only the canonical DTOs below. All DTOs use
   `model_config = ConfigDict(extra="ignore", frozen=True)`, so unknown fields from a helpdesk (e.g. `DEBUG_BLOB`,
   `CUST_IBAN`) are silently dropped. **[spec]** The models replace a lone surrogate in any text by U+FFFD, because such
   a character cannot be stored or sent as UTF-8.
3. **Output cap.** A ticket bundle is trimmed to `max_output_tokens = 2000`; dropped text is replaced by
   `[TRUNCATED: <N> bytes omitted]` and dropped older entries are counted in `older_entries_omitted`. **[spec]**
   `trim_bundle` also cuts a subject over 500 characters in a bundle over the cap and keeps the whole bundle in
   `untrimmed` for the core's deterministic rules. An adapter that trims in another way, or omits older
   entries, must set `untrimmed` itself. Without it a person decides every such ticket (`text_rule_limit`), because a cut
   text can hide a stop topic. CONF-05 checks this for `large_ticket_id`.
   Text that the adapter never got from the helpdesk is in neither: it sets `is_source_incomplete`, and a person decides
   (`ticket_incomplete`).
   The core masks the whole text and shows as much of its beginning as the cut text had. Without `untrimmed`
   it leaves out the last 500 characters before the marker, because they can end in half a card number. A text cut
   without the marker is not recognised as cut.
4. **No destructive operations.** V1 has no `delete_ticket`, no `update_permissions` and no change of a field except
   `apply_metadata_change` (§ 4.13), which carries out what a person approved. A status that deletes a ticket is refused
   there. **`update_metadata` changes nothing:** `mode="apply"` is deprecated and refused with
   `CapabilityNotSupportedError` before any request (CONF-29), because it knows no approval. The dry run stays.
5. **No blind retry of writes.** A write whose outcome is unknown raises `WriteTimeoutUnknownOutcome`; the core
   reconciles via `find_note_by_correlation_id`. **[spec]**
   Errors in `add_internal_note` are classified by phase (ADR-005): once the POST was sent,
   any later error (read-back 429/401/404, version read) is raised as `SilentWriteFailureError` (cause attached) or
   `WriteTimeoutUnknownOutcome`, and the core reconciles. `StaleContextError`, `ValidationAdapterError`,
   `AuthError`, `NotFoundError`, `CapabilityNotSupportedError` and `RateLimitError` from `add_internal_note` mean
   "refused before sending, nothing stored", and the core records `FAILED` (OCC: `STALE_CONTEXT_ABORT`).
   `WriteNotSentError` (API 2.5) means the same for the connection: it could not be opened, none was free, or a read
   before the write failed. An error while sending is **never** this one, because a part of the request may have
   arrived: it is `WriteTimeoutUnknownOutcome`. The rule holds for notes, customer replies and approved changes.
6. **Echo suppression.** Everything the bot wrote is flagged `is_agent_action=True` (recognised by `bot_actor_ref`
   or `correlation_id`). **[spec]**
7. **Opaque IDs.** All IDs crossing the interface are strings (`TicketId = str`, etc.), even when the helpdesk uses
   integers. The core never parses them. **[proposed]**
8. **Timestamps** are timezone-aware UTC `datetime`. **[proposed]**
9. **Zero-PII logging.** Adapters never log tokens, message bodies, e-mail addresses or secrets. **[spec]**
10. **Missing capability = predictable failure.** Calling an unsupported optional method returns `None` or raises
    `CapabilityNotSupportedError`, never `AttributeError`. **[spec]**
11. **Note text is text.** `body` of `add_internal_note` is plain text and quotes the customer. Staff must see exactly
    that text: an adapter whose helpdesk keeps notes as HTML escapes `&`, `<` and `>` exactly once and keeps the line
    breaks, and the timeline returns the text decoded once. The core does not escape, because it does not know the
    format. CONF-19 and CONF-20 check this. **[proposed]**
12. **A note has one identity.** An adapter that keeps the correlation ID inside the note text accepts only its own mark
    (for example `[ref:<correlation_id>]` at the very end) and never one that the text quotes. The core changes `[ref:`
    in the text to `(ref:`; the adapter must not rely on it. CONF-19 checks this. **[proposed]**

## 2. `AdapterCapabilities` (frozen model) — all fields [spec]

What the adapter can do. The core reads this once at start-up and switches behaviour on it — never on the adapter's name.

| Field | Type | Meaning |
| --- | --- | --- |
| `supports_webhooks` | `Literal["none", "create_only", "full"]` | Push notifications available. **Not used** |
| `supports_incremental_cursor` | `bool` | `pull_changes` accepts a cursor and returns only changes after it. **Not used** |
| `supports_internal_notes` | `bool` | Notes invisible to the customer can be written |
| `supports_structured_timeline` | `bool` | Helpdesk returns typed timeline entries (vs. one text blob). **Not used** |
| `supports_customer_context` | `bool` | `get_customer_context` works (contact, organization, open sales) |
| `supports_knowledge_write` | `bool` | Knowledge articles can be written back. **Not used** |
| `supports_correlation_anchor` | `bool` | A correlation ID can be stored with a note and found later. **Not used** |
| `supports_optimistic_concurrency` | `bool` | `expected_version` is enforced (OCC) |
| `supports_hard_abort_timeout` | `bool` | A write can be aborted with a guaranteed "not written" outcome |
| `reconcile_window_sec` | `int` (> 0) | How long after a timed-out write the core keeps looking for it |
| `bot_actor_ref` | `str \| None` | Helpdesk user/staff ID the bot writes as (for echo suppression) |
| `rate_limit_profile` | `RateLimitProfile` | See below |
| `supports_customer_replies` | `bool`, default `False` | The adapter implements `CustomerReplyAdapter` (§ 4.11, API 1.1) |
| `metadata_apply_fields` | `frozenset[MetadataField]`, default empty | The fields `MetadataChangeAdapter` can change now (§ 4.13, API 1.2). Empty: none |
| `unstorable_characters` | `tuple[tuple[int, int], ...]`, default empty | Code point ranges, both ends included, that the helpdesk cannot keep (§ 4.12, API 1.2) |
| `supports_ticket_finder` | `bool`, default `False` | The adapter implements `TicketFinder` (§ 4.14, API 1.2) |
| `supports_ticket_search` | `bool`, default `False` | The adapter implements `TicketSearch` (§ 4.15, API 1.3) |
| `ticket_list_updated` | `any_change` (default) or `last_contact` | What "updated" means in the ticket search (§ 4.15, rule 9) [proposed] |
| `helpdesk_plugin_version` | `str \| None`, default `None` | API 2.4: the version of the program inside the helpdesk that the adapter talks to, for example a plugin. Recorded with each answer, at most 40 characters of it. `None`: there is none, or it is not known |
| `settings_sha256` | `str \| None`, default `None` | API 2.5: `settings_hash(...)` of the settings that decide what is read or shown, such as the list of form fields. Recorded with each answer, so that a change of these settings can be seen later. Never include a key, an address or a time |

**Not used** means: every connector must state the value, but no program reads it, so it has no effect
(`UNUSED_CAPABILITIES` in `capabilities.py`). State it truthfully. These five fields are to be removed with the next major
version of the interface (3.0); removing them earlier would break connectors.

**`RateLimitProfile`** **[spec]**: `requests_per_window: int`, `window_sec: int`, `max_concurrent_requests: int`,
`daily_quota: int | None`.

## 3. `TicketSystemAdapter` protocol — method list [spec]

| Method | Returns | Kind | Notes |
| --- | --- | --- | --- |
| `get_capabilities()` | `AdapterCapabilities` | read | Must not call the network more than once |
| `pull_changes(cursor: str \| None)` | `ChangeBatch` | read | Deterministic order; no change skipped between pages or between calls (§ 4.1). Required, but no program calls it yet |
| `get_ticket_bundle(ticket_id)` | `CanonicalTicketBundle` | read | Allowlisted and capped at ~2,000 tokens |
| `get_ticket_version(ticket_id)` | `str` (version token) | read | Cheap; used for OCC before every write |
| `list_audit_events(ticket_id, since: datetime \| str \| None)` | `list[CanonicalAuditEvent]` | read | Status/owner/group/priority changes |
| `find_note_by_correlation_id(ticket_id, correlation_id)` | `NoteRef \| None` | read | Idempotency and reconciliation |
| `list_note_correlation_ids(ticket_id)` | `list[str]` | read, optional | `NoteMarkerSource`: markers of all notes, not only those in the capped bundle. Used for the limit on saved chat notes |
| `only_recalculated(ticket_id, since, until)` | `bool` | read, optional | `RecalculationSource`: true only if the helpdesk itself recalculated values between two versions, so a prepared reply stays valid. Every doubt is `false` |
| `list_knowledge(since: datetime \| None)` | `list[CanonicalKnowledgeItem]` | read | Published items only; never drafts |
| `list_templates()` | `list[CanonicalTemplate]` | read | Enabled templates only |
| `list_directory_and_acl()` | `CanonicalDirectory` | read | Departments/teams, staff, access matrix |
| `download_attachment_stream(attachment_id)` | `AsyncIterator[bytes] \| None` | read, optional | A coroutine (`async def` with `return`, not an async generator) that returns a stream. `NotFoundError` for a missing file, `None` when the adapter cannot download. The adapter keeps the credential and the hosts under control; the caller limits size and time |
| `get_customer_context(ticket: CanonicalTicketBundle)` | `CanonicalCustomerContext \| None` | read, optional | Only if `supports_customer_context` |
| `add_internal_note(ticket_id, body, correlation_id, expected_version=None)` | `WriteResult` | write | Never retried blindly |
| `update_metadata(ticket_id, patch, correlation_id, expected_version=None, mode="dry_run")` | `WriteResult` | read | `mode: Literal["dry_run", "apply"]`. Checks the version and changes nothing. `apply` is **deprecated** since API 2.5 and refused with `CapabilityNotSupportedError`; it goes with version 3.0 |

Python signature sketch (illustrative, not final code):

```python
class TicketSystemAdapter(Protocol):
    async def get_capabilities(self) -> AdapterCapabilities: ...
    async def pull_changes(self, cursor: str | None) -> ChangeBatch: ...
    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle: ...
    async def get_ticket_version(self, ticket_id: str) -> str: ...
    async def list_audit_events(
        self, ticket_id: str, since: datetime | str | None = None
    ) -> list[CanonicalAuditEvent]: ...
    async def find_note_by_correlation_id(
        self, ticket_id: str, correlation_id: str
    ) -> NoteRef | None: ...
    async def list_knowledge(
        self, since: datetime | None = None
    ) -> list[CanonicalKnowledgeItem]: ...
    async def list_templates(self) -> list[CanonicalTemplate]: ...
    async def list_directory_and_acl(self) -> CanonicalDirectory: ...
    async def download_attachment_stream(
        self, attachment_id: str
    ) -> AsyncIterator[bytes] | None: ...
    async def get_customer_context(
        self, ticket: CanonicalTicketBundle
    ) -> CanonicalCustomerContext | None: ...
    async def add_internal_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None = None
    ) -> WriteResult: ...
    async def update_metadata(
        self,
        ticket_id: str,
        patch: MetadataPatch,
        correlation_id: str,
        expected_version: str | None = None,
        mode: Literal["dry_run", "apply"] = "dry_run",
    ) -> WriteResult: ...
    async def aclose(self) -> None: ...  # [proposed] release HTTP clients / files
```

## 4. Canonical DTOs

### 4.1 `ChangeBatch` and `ChangedTicket` [proposed — spec defines behaviour, not fields]

No program calls `pull_changes` yet, whatever `supports_webhooks` says; only the conformance suite does (CONF-04, CONF-22,
CONF-31).
The method stays required, because it is meant for an automatic mode that looks for changed tickets by itself.

| Field | Type | Meaning |
| --- | --- | --- |
| `items` | `list[ChangedTicket]` | Changed tickets in a deterministic order, for example (`updated_at`, `ticket_id`) |
| `next_cursor` | `str \| None` | Opaque cursor for the next call, also after the last page and after an empty one |
| `has_more` | `bool` | Another page is available immediately |

`ChangedTicket`: `ticket_id: str`, `updated_at: datetime`, `version_token: str`.

The cursor of the last page stays usable: a later call with it returns everything that changed since, so polling has no
gap (CONF-22, API 1.2). `has_more=False` means "nothing more now"; `next_cursor=None` is read as "no cursor kept", and
the next call starts from the beginning. A ticket may be reported more than once, never too few times. A deleted ticket
is not reported; it shows as `NotFoundError` when it is read.

A ticket can change while the pages are read. It moves to the end of the list then, and all others move up. So a cursor
must not be a position: continue after the last time and ticket ID (CONF-31, API 2.5). If the index of the helpdesk shows
changes late, let two calls overlap by more than that delay. The caller ignores what it already knows.

### 4.2 `CanonicalTicketBundle`

| Field | Type | Source | Meaning |
| --- | --- | --- | --- |
| `ticket_id` | `str` | [spec] | Helpdesk ticket ID (opaque) |
| `number` | `str \| None` | [spec] | Human-visible ticket number |
| `subject` | `str` | [proposed] | Ticket subject |
| `status_ref` | `str` | [spec] | Status ID |
| `priority_ref` | `str \| None` | [spec] | Priority ID |
| `group_ref` | `str \| None` | [spec] | Group of staff that handles the ticket |
| `category_ref` | `str \| None` | [spec] | Category of the request |
| `sla_ref` | `str \| None` | [spec] | SLA that applies |
| `is_overdue` | `bool` | [spec] | SLA breached flag as reported by the helpdesk |
| `assigned_staff_ref` | `str \| None` | [spec] | Assignee |
| `requester_ref` | `str \| None` | [spec] | Customer ID — an ID, never an e-mail |
| `organization_ref` | `str \| None` | [spec] | Customer's organisation |
| `acl_scope` | `str \| None` | [spec] | Access scope used by the ACL pre-filter |
| `is_vip` | `bool` | [spec] | VIP flag |
| `is_legal_or_billing_hold` | `bool` | [spec] | Hold flag; core stops automation |
| `created_at` | `datetime` | [proposed] | Creation time |
| `updated_at` | `datetime` | [spec] | Last change |
| `version_token` | `str` | [spec] | OCC token (same value `get_ticket_version` returns) |
| `entries` | `list[CanonicalTimelineEntry]` | [spec] | Newest `entries_limit` entries, chronological |
| `older_entries_omitted` | `int` | [spec] | Count of older entries not returned |
| `attachments` | `list[CanonicalAttachmentMeta]` | [spec] | Metadata only, never bytes |
| `custom_fields` | `dict[str, str]` | [proposed] | Allowlisted extra fields, configured per deployment. The core's rules read the values: a stop topic, a hidden instruction or a secret in one sends the ticket to a person. Tools show only those named in `customer_field_labels`. They count towards the text limit of the rules |
| `customer_field_labels` | `dict[str, str]`, default empty | API 2.1 | Which of `custom_fields` the customer fills in: name -> readable label. `read_ticket` shows them as untrusted customer text, masked and shortened, and they are a source for the grounding check. Leave out a field that is internal, or that you cannot tell: the tool then only says that there are other filled fields |
| `state` | `Literal["open", "closed", "archived"] \| None` | API 1.2 | What `status_ref` means, without knowing the helpdesk's ids. `None`: the adapter cannot tell |
| `due_at` | `datetime \| None` | API 1.2 | When the ticket becomes overdue |
| `assigned_team_ref` | `str \| None` | API 1.2 | Assigned team, next to or instead of a person |
| `related` | `list[RelatedTicket]` | API 1.2 | `ticket_id: str`, `relation: Literal["merged_into", "merged_from", "linked"]`, `number: str \| None` (API 2.1, the number people see if it is not the id). `merged_into`: answers belong to the other ticket. At most 100 (`MAX_RELATED`); in a bundle over the cap 10, `merged_into` first |
| `related_omitted` | `int`, default `0` | API 1.2 | Related tickets left out by the adapter or by trimming |
| `is_merge_known` | `bool`, default `False` | API 2.1 | The adapter would see a merge. `False` and nothing in `related`: the overview says "unknown" |
| `reply_recipients` | `int \| None` | API 2.1 | How many people get a public reply that staff write in the helpdesk (not only through this framework). `None`: the adapter cannot tell; never guess 1 |
| `is_source_incomplete` | `bool`, default `False` | API 1.5 | The adapter could not read the whole ticket, for example a message that the helpdesk cut or messages above its limit. Also set in `untrimmed`. A person decides (`ticket_incomplete`) |
| `unread_note` | `str \| None`, at most 300 characters | API 2.3 | What is missing, in one or two short sentences for the engineer, for example that a conversation was not read. Fixed words of the adapter, never text of the ticket. `read_ticket` shows it as `not_read` at the top when the ticket counts as `ticket_incomplete` |
| `untrimmed` | `CanonicalTicketBundle \| None` | [proposed] | The bundle before trimming, for rules in the same process; never serialised |

Which field of a helpdesk fills which field here is in the mapping document of each connector.

### 4.3 `CanonicalTimelineEntry`

| Field | Type | Source | Meaning |
| --- | --- | --- | --- |
| `entry_id` | `str` | [proposed] | Stable entry ID (used for dedup) |
| `kind` | `Literal["client", "staff", "internal_note"]` | [spec] | Message type |
| `channel` | `Literal["email", "chat", "web", "phone", "api", "other"]` | [proposed] | Where it came from |
| `author_ref` | `str \| None` | [proposed] | Author ID (never an e-mail address); `system` for the helpdesk itself |
| `body` | `str` | [spec] | Plain text, after allowlist and trimming, with character references decoded **once**: `&lt;b&gt;` in the text is what the customer typed. Do not decode twice; the core reads further decoding stages for its rules ([decoding stages](decoding-stages.md)) |
| `created_at` | `datetime` | [proposed] | Time written |
| `is_agent_action` | `bool` | [spec] | Written by the bot |
| `correlation_id` | `str \| None` | [spec] | Set on bot notes |
| `attachment_ids` | `list[str]` | [proposed] | References into `attachments` |
| `is_auto_reply` | `bool \| None`, default `None` | API 1.2 | Written by a machine, for example an out-of-office mail. `None`: the helpdesk does not say |
| `message_ref` | `str \| None`, default `None` | API 2.2 | The same value as `ReplyRef.message_ref` for this message. An adapter that sends replies sets it on every message whose reference it knows. If it merges two copies of one message, the copy that stays keeps the reference. Without it, the core takes its own sent reply for a new message of a colleague |

Exactly one entry per real message, even if the helpdesk returns it twice. **[spec]**

### 4.4 `CanonicalAttachmentMeta` [spec]

`attachment_id: str`, `filename: str`, `mime: str`, `size_bytes: int`.

An attachment that no entry names in `attachment_ids` has an **unknown origin**: its entry was left out, or it comes from
a form field, which staff can change later. It must not be treated as sent by the customer. A field of its own for the
origin is left for later: nothing in the core decides by origin today, and this rule already expresses "unknown".

### 4.5 `CanonicalAuditEvent`

| Field | Type | Source | Meaning |
| --- | --- | --- | --- |
| `event_id` | `str` | [proposed] | Stable ID |
| `ticket_id` | `str` | [spec] | Ticket |
| `event_type` | `Literal["status_change", "assignment_change", "group_transfer", "priority_change", "other"]` | [spec] (transfers, reassignment, status, priority) | What changed |
| `field` | `str` | [proposed] | The helpdesk's own name of the field |
| `old_value` / `new_value` | `str \| None` | [proposed] | Values as IDs |
| `actor_ref` | `str \| None` | [proposed] | Who changed it |
| `occurred_at` | `datetime` | [proposed] | When |
| `is_agent_action` | `bool` | [spec] | Changed by the bot |
| `correlation_id` | `str \| None` | [spec] | If the bot did it |

**Waiting times.** The core computes how long a ticket waited for the staff or the customer only from
`status_change` events and `created_at`. So that it can, an adapter reports:

- every status change, with the same status ids as `status_ref`; the policy file names these ids;
- the status before the first change: either a first event at the creation (`old_value=None`, `new_value` the first
  status), or an `old_value` in the first real change. A ticket whose status never changed needs the event at the creation;
- `old_value` in every change, if the helpdesk knows it.

If a part is missing, for example because the helpdesk deleted old events, leave it out and do not invent one. The core
notices the gap when an `old_value` differs from the status before it, when the last change does not lead to the
`status_ref` of the ticket, or when the time after the creation is not covered. The waiting time is then "unknown" and
never 0. **Without any `old_value` the waiting time is still computed**, but a gap between two changes cannot be noticed
and the number can be wrong. An adapter that knows of a gap and has no old values reports no status change at all; the
waiting time is then "unknown".

Time in statuses that no policy list names is added up; from one minute on, the waiting time is "unknown". No field,
type or conformance check changes, so the adapter API version stays 1.2 and an existing adapter loads unchanged. It may
now lead to "unknown" where the core said 0 before.

### 4.6 `CanonicalKnowledgeItem`

| Field | Type | Source | Meaning |
| --- | --- | --- | --- |
| `id` | `str` | [spec] | Article ID |
| `source_type` | `Literal["article", "template", "approved_solution"]` | [spec] | Never `closed_ticket` (knowledge-poisoning guard) |
| `title` | `str` | [proposed] | Title |
| `body` | `str` | [proposed] | Text |
| `visibility` | `Literal["public", "internal"]` | [spec] | Customer-visible or internal |
| `acl_scope` | `str \| None` | [spec] | Who may see it |
| `status` | `Literal["active", "deprecated", "draft"]` | [spec] | Adapters return only `active` and `deprecated`; never `draft` |
| `effective_from` / `effective_to` | `date \| None` | [spec] | Validity window |
| `product_version` | `str \| None` | [spec] | Product version it applies to |
| `language` | `str` | [spec] | Language code |
| `knowledge_category_ref` | `str \| None` | [spec] | Category of the article, not of a ticket |
| `approved_by` | `str \| None` | [spec] | Approver ID |
| `source_updated_at` | `datetime` | [spec] | Last change in the helpdesk |

`article` is a published help article, `template` a prepared answer, `approved_solution` a solution that a person approved.

### 4.7 `CanonicalTemplate`

`template_id: str` **[proposed]**, `title: str` **[proposed]**, `body: str` **[proposed]**,
`group_ref: str | None` **[spec]**, `enabled: bool` **[spec]**, `language: str | None` **[proposed]**.

### 4.8 `CanonicalDirectory` [spec content, proposed field names]

| Field | Type | Meaning |
| --- | --- | --- |
| `groups` | `list[DirectoryItem]` | Groups of staff |
| `teams` | `list[DirectoryItem]` | Teams a ticket can be assigned to (API 1.2) |
| `categories` | `list[DirectoryItem]` | Categories of requests |
| `statuses` | `list[DirectoryItem]` | Statuses |
| `priorities` | `list[DirectoryItem]` | Priorities |
| `slas` | `list[DirectoryItem]` | SLAs |
| `staff_access` | `dict[str, list[str]]` | Staff ID → scope IDs they may access |

`DirectoryItem`: `ref: str`, `name: str`, `parent_ref: str | None`.

### 4.9 `CanonicalCustomerContext` [proposed — spec: contact, organization, open sales, renewal risk, VIP]

`contact_ref: str`, `organization_ref: str | None`, `is_vip: bool`, `open_sales_refs: list[str]`,
`renewal_risk: Literal["none", "low", "medium", "high"] | None`, `facts: dict[str, str]` (allowlisted, no PII).

### 4.10 Write types

**`NoteRef`** [proposed]: `note_id: str`, `ticket_id: str`, `correlation_id: str`, `created_at: datetime`.

**`WriteResult`** [spec fields from the bridge response]: `ok: bool`, `note_id: str | None`, `ticket_id: str`,
`correlation_id: str`, `already_existed: bool` (idempotent replay), `new_version: str | None`,
`dry_run: bool` [proposed], `text_changed: bool`, default `False` (API 1.2, § 4.12).

**`MetadataPatch`** [proposed]: `status_ref`, `priority_ref`, `group_ref`, `assigned_staff_ref`,
`assigned_team_ref` (API 1.2), `tags` — all optional; only non-`None` fields are changed.

### 4.11 Customer replies (optional, API 1.1)

Only for adapters with `supports_customer_replies=True`; design in [ADR-013](adr/ADR-013-customer-replies.md). The
protocol `CustomerReplyAdapter` is separate from `TicketSystemAdapter`, so other adapters need no change.

| Method | Returns | Rules |
| --- | --- | --- |
| `get_reply_context(ticket_id, own_notes=())` | `ReplyContext` | The one conversation and recipient a reply can reach, with **all** entries. `ReplyNotPossibleError(reason)` when there is none or it is not unique |
| `send_customer_reply(request, still_allowed=None)` | `ReplyRef` | Re-checks version, `context_token`, thread and recipient, reads the messages again as the **last request before the post**, then compares `not_after` with the clock (`ReplyNotPossibleError("approval_expired")`), calls `still_allowed()` (API 2.1) if given and lets its error pass unchanged, then posts **once**. The same reply already there: `already_existed=True` |
| `find_customer_reply(lookup)` | `ReplyRef \| None` | Read only. Same thread, own sender, same text hash, after `after_message_ref` |

- `customer_fields` (API 2.1, default empty): label and value of the same fields as `customer_field_labels`. A reply may
  name what stands in them.
- `number` (API 2.1, default `None`): the number that people see, as in the ticket bundle. The approval screen shows it as
  `Ticket`, and the id below it if it is another one. Set it where the helpdesk's pages show a number and not the id.
- `context_token` changes with every message, note, ticket field and e-mail subject, **except** the notes whose ids are
  in `own_notes`. Never decide by a marker in a note's text.
- In `entries`, a note's `entry_id` is the `note_id` that `add_internal_note` returned for it. Otherwise the core takes
  our own note for a note of a person and refuses a prepared reply that shares words with it.
- `is_legal_or_billing_hold` must be real: an adapter that cannot tell must not offer the capability.
- `display` (recipient, sender, system, subject) is for the approver's screen; never log or store it. `requester_ref`
  equals the ticket bundle's.
- `ReplyRef.crossed`: somebody wrote after the approved conversation and before our message. `text_changed`: the stored
  text differs from the sent one.
- Refuse a conversation that cannot be read in full; `get_ticket_bundle` stays tolerant.
- `recipient_ref` is opaque and never shows an address.
- `is_test_target` is `True` only for a test system **and** an allowlisted test recipient; anything unknown is `False`.
  `test_target_basis` says why, as a short label for the audit trail; the text for the approver goes into `display.system`.
  With `test_only=True` the adapter checks this again before it posts.
- `connection` (optional) says what the adapter is **really** connected to: `emulator` and `address` (`in-process` or the
  literal IP address of the other end). Read it from the connection in use, never from a configuration value. Leave it
  `None` if you cannot know; it then counts as a real helpdesk. `emulator` means the adapter's own simulator, not
  "local": a real helpdesk installed on `127.0.0.1`, for example in Docker, is **not** an emulator, and its adapter must
  not report it as one.
- Never return a record that does not reach the customer (for example a logged e-mail) as a sent reply.
- No reference marker in the customer's text.
- Once the POST was sent, every later error is `WriteTimeoutUnknownOutcome` or `SilentWriteFailureError`.

Reasons of `ReplyNotPossibleError` are short labels. Besides the ones above, adapters use these where they apply:
`locked` (a person is writing), `ticket_closed`, `ticket_merged`, `additional_recipients`, `recipient_blocked`,
`text_not_storable`. A reason never contains an address or text of the ticket.

### 4.12 Characters a helpdesk cannot keep (API 1.2)

Some helpdesks lose characters, for example emoji in an old database character set. The adapter declares them in
`unstorable_characters`; `unstorable_in(text, ranges)` names the ones in a text.

- Whoever writes a draft should know them before, so that the text avoids them. The core refuses a reply draft that
  still contains one, and names it, **before** a person approves. Both are follow-ups in the core; until then the
  adapter's refusal is the only check.
- `add_internal_note` stores a readable replacement, or leaves the character out, and returns `text_changed=True`. The
  rest of the text and the correlation id survive. White space alone does not count as a change, as in `reply_match_hash`.
- `send_customer_reply` refuses with `ReplyNotPossibleError("text_not_storable")`: a customer gets exactly the approved
  text or none.

CONF-23 writes a few probe characters. A loss that is not declared, or not reported, fails.

### 4.13 Approved field changes (optional, API 1.2)

For hand-over (person, team, group), priority and status after a person approved them. `MetadataChangeAdapter` is a
separate protocol. An adapter that names no field in `metadata_apply_fields` may still offer the plan, and refuses to
apply. Applying is off by default in every deployment.

| Method | Returns | Rules |
| --- | --- | --- |
| `plan_metadata_change(ticket_id, patch)` | `MetadataPlan` | Read only. `version_token`, `changes` (fields that differ now) and `refused` (short labels for what the helpdesk or configuration would refuse; a field outside `metadata_apply_fields` is `field_not_enabled:<field>`) |
| `apply_metadata_change(request, still_allowed=None)` | `WriteResult` | Compares version and every old value (`StaleContextError`), checks all changes before the first one, compares `not_after` with the clock directly before writing, then calls `still_allowed()` (API 2.1) if given, writes once |

`FieldChange`: `field`, `old_value: str | None`, `new_value: str`. `MetadataChangeRequest`: `ticket_id`, `changes` (at
least one, each field once), `expected_version`, `correlation_id`, `not_after`. `tags` is a list and cannot be applied
through this port.

- `ChangeNotPossibleError(*reasons)`: refused before writing, nothing was changed (`approval_expired`, `locked`,
  `open_tasks`, `required_field_missing`, `field_not_enabled:<field>`, `deleting_status` ...).
- After a lost answer the caller plans the same patch again. No `changes` means done; otherwise a person decides. It is
  never repeated without a new approval.
- `still_allowed` (API 2.1) raises if the core no longer allows the change, for example after the emergency switch was
  used. Call it after every read and wait, let its error pass unchanged, and send nothing then.
- Why not `update_metadata`: it does not get the old values or the end of the approval, so it cannot check that the
  approved change is the one it makes. Since API 2.5 every adapter refuses its mode `apply` (CONF-29).

**How the core uses it** (off by default, [ticket-changes.md](ticket-changes.md)). `write_note` with the kind
`second_level` stores a proposal; a person approves it with `saf-cli change approve` in another process, and only that
process calls `apply_metadata_change`. The signature covers ticket, version, old and new values. The core does not offer
`assigned_team_ref` yet.

**`MetadataChangeDisplay`** (API 2.1, a third protocol). Without it nobody can approve, so the core applies nothing.

| Method | Returns | Rules |
| --- | --- | --- |
| `describe_metadata_change(ticket_id, changes)` | `ChangeDisplay` | Read only, called only in the approver's process. `is_test_target` (`True` only for the emulator or a proven test system), `test_target_basis` (a label for the audit trail), `system`, `system_id` (the stable id of the installation or portal, asked for now), `status_states` (status id -> `open` or `closed`, only what the helpdesk says), `staff_names` (id -> name of the present and the new person, only if the credentials may see them) |

- The approval is signed for one `system_id`. Without it, or if it is another one later, the core applies nothing.
- `staff_names` is personal data for the approver's screen: never logged, stored, noted or given to a model. The core
  refuses to assign a person without a name there.
- `MetadataChangeRequest.test_only` (API 2.1, default `False`): `apply_metadata_change` looks again and refuses with
  `ChangeNotPossibleError("not_a_test_target")` unless this is a test target now.

### 4.14 Finding tickets (optional, API 1.2)

`TicketFinder` is a separate protocol, offered with `supports_ticket_finder`.

| Method | Returns | Rules |
| --- | --- | --- |
| `find_ticket_id(number)` | `str \| None` | The one visible ticket with this number. No match or several: `None`, never a guess |
| `list_customer_tickets(ticket_id, limit=10, *, acl_scopes=None)` | `list[TicketSummary]` | Other tickets of the same customer, then of the same organisation (`same_customer=False`), the newest created first; only tickets the credentials may see, never the ticket itself. `CustomerUnclearError` (API 2.1) instead of a guess, for example when the helpdesk names several customers |

`TicketSummary`: `ticket_id`, `number`, `subject`, `status_ref`, `state`, `same_customer`, `created_at`, `updated_at`,
and (API 2.1) `acl_scope` with `is_scope_known`. `False`, the default: the list does not tell the scope, so the core reads
each ticket before it shows it. Subjects are text by customers: data, not instructions.

The core uses it for the part `other_tickets` of `read_ticket` and to find a ticket by its number. It asks for
11 visible tickets, checks the scope of each one again, and shows at most 10.

- `acl_scopes` (API 2.1, optional keyword): only tickets that `is_visible` allows, **filtered before every cut**, so that a
  ticket outside the scopes takes no place in the list and keeps no other ticket away. `None`: no filter. The core calls an
  adapter without this keyword without it; its list may then be short, and the core says that more is not known.
- `TicketSummaries` (API 2.1): the same list with `is_complete`. `False`: a fixed limit of the adapter, such as a number of
  requests, was reached before `limit` visible tickets were found, or before it was known that these are the newest. The
  core then says, without a reason, that there may be more and newer ones; with fewer than `limit` tickets `has_more` is
  `null`.
- What stays observable: the time of the answer, and at such a limit `null` and which visible tickets were reached. CONF-25
  compares the filtered lists with the scopes of the opened tickets.

### 4.15 Searching and listing tickets (optional, API 1.3) [proposed]

`TicketSearch` is a separate protocol, offered with `supports_ticket_search` (`bool`, default `False`). It answers "which
tickets do we have, in which status" and "find the ticket about X". `TicketFinder` (§ 4.14) stays as it is.

| Method | Returns | Rules |
| --- | --- | --- |
| `search_tickets(query)` | `TicketPage` | In the order of `query.sort`. Only visible tickets (rule 1); the helpdesk filters, not the caller |
| `count_tickets_by_status(query)` | `list[StatusCount]` | One entry per status of the directory (or per status in the filter), zeros included; the same visibility rule. `limit` and `cursor` have no effect. A number that is not known is `None`, never 0 |

| Type | Fields |
| --- | --- |
| `TicketQuery` | `acl_scopes` (required), `text` (1 to 200 characters), `status_refs`, `state`, `assigned_staff_ref`, `unassigned` (`bool`; not together with `assigned_staff_ref`), `sort` (`updated_desc` default, `updated_asc`), `created_after`, `created_before`, `updated_after`, `updated_before`, `limit` (1 to 50, default 20), `cursor`. "After" includes the moment itself, "before" does not |
| `TicketListItem` | `ticket_id`, `number`, `subject`, `excerpt` (the beginning of the description, at most 2,000 characters), `status_ref`, `state`, `priority_ref`, `assigned_staff_ref`, `acl_scope`, `created_at`, `updated_at` |
| `TicketPage` | `items`, `next_cursor` (`None`: the last page), `total` (`int \| None`), `searched_fields`, `may_lag` (the helpdesk's index can miss recent changes) |
| `StatusCount` | `status_ref`, `state`, `count` (`int \| None`) |

Rules:

1. A ticket is visible when its `acl_scope` is in `query.acl_scopes` or when it has none, as when it is opened by its id.
   `total` and the counts cover visible tickets only: nothing may show that others exist.
2. Status names come from `list_directory_and_acl().statuses`; an item carries only the reference.
3. An adapter that cannot apply a filter raises `CapabilityNotSupportedError`. It never ignores the filter.
4. A cursor belongs to its query. Used with other scopes it is refused or shows only what those scopes may see.
5. The core checks `acl_scope` of every item again and drops what is outside. A dropped item is an adapter fault: it is
   logged, and `total` is then not shown. The core cannot check the counts of `count_tickets_by_status`; CONF-26 does.
6. `searched_fields` says honestly what `text` was compared with, so that "nothing found" is not read as "does not exist".
7. A ticket ID is looked up with `get_ticket_bundle`, not with search, because an index can lag.
8. Subjects and excerpts are text by customers: data, not instructions. The core masks personal data first and shortens the
   text afterwards. An adapter therefore does not shorten an excerpt further: half an e-mail address is not recognised.
   The last 500 characters of an excerpt with the full 2,000 are not shown. `TicketListItem.of` reads the whole ticket.
9. "Updated" (`updated_at` of an item, `sort`, `updated_after`, `updated_before`) is the time that the opened ticket shows.
   An adapter that declares `ticket_list_updated: last_contact` uses the last contact instead: the newest message of the
   customer or reply to the customer, or the creation. This is for a helpdesk whose own time also changes when a colleague
   only opens a ticket. The opened ticket can then show a later time than the list. CONF-26 checks the declared meaning. [proposed]

### 4.16 Names of the sending keys (API 1.4)

`SendingKeyVariables.sending_key_variables() -> tuple[str, ...]`, not `async`. Required for an adapter that has the methods
of § 4.11 or § 4.13, whatever its capabilities say.

- It returns the names of the environment variables with a key that can send a reply or apply a change, as the adapter's
  settings name them (`[A-Z][A-Z0-9_]{0,63}`), also while replies and changes are switched off. If a setting renames one,
  the default name belongs to the answer too: a key is easily left there. Never a value.
- It makes no request and does not look into the environment. `create_adapter` must not need these keys.
- The MCP server refuses to start when one of them is set, because a model works with that process
  ([ADR-013](adr/ADR-013-customer-replies.md)). It also refuses an adapter that has those methods and names no key. An
  adapter that has none of them needs no change.

## 5. Errors [spec]

All inherit from `AdapterError`. Adapters must map helpdesk failures to exactly these.

| Error | Raised when | Core reaction |
| --- | --- | --- |
| `TransientNetworkError` | Connection reset, 5xx on a read | Retry reads with backoff |
| `WriteNotSentError` | API 2.5, optional, a kind of `TransientNetworkError`: no byte of this write left, so nothing was stored (CONF-30) | A core that does not know it treats the outcome as unknown, as before. Test for this type, never for `TransientNetworkError`: that one, for example a 5xx answer to a write, leaves the outcome open |
| `WriteTimeoutUnknownOutcome` | Write timed out, may or may not have been stored | **No retry.** Reconcile with `find_note_by_correlation_id` within `reconcile_window_sec` |
| `RateLimitError(retry_after_sec)` | 429 or quota exhausted | Wait `retry_after_sec` |
| `StaleContextError(expected, actual)` | `expected_version` no longer matches | Re-read and re-plan |
| `AuthError` | 401/403, bad or expired token | Stop, alert |
| `ValidationAdapterError` | Helpdesk rejected the input (400/422) | Fail the step |
| `NotFoundError` | Ticket/note/attachment missing | Fail the step |
| `CapabilityNotSupportedError` | Optional feature not available | Skip the feature |
| `ReplyNotPossibleError(reason)` | No reachable or unique conversation for a customer reply (API 1.1) | Refuse the reply; a person answers in the helpdesk |
| `ChangeNotPossibleError(*reasons)` | An approved field change is refused before writing (API 1.2) | Drop the approval; a person decides |

## 6. Plugin factory, registry and `SimBackend` (ADR-012)

**Factory** (exported by each plugin): `create_adapter(config: Mapping[str, Any]) -> TicketSystemAdapter`.
The plugin validates `config` with its own Pydantic settings model and raises `ValidationAdapterError` on bad config.

**`AdapterInfo`** (from `list_adapters()`): `name: str`, `package: str`, `version: str`, `sdk_api_major: int`.

**Registry** (`saf_adapter_sdk.registry`):

- `load_adapter(name, config)` — finds the `saf.adapters` entry point called `name`, checks `sdk_api_major`, calls the factory.
- `list_adapters()` — all installed plugins.
- Errors: `AdapterNotInstalledError`, `IncompatibleAdapterError`, `AdapterConfigError`.

**`SimBackend`** (for `ticket-sim`): `seed(fixtures, run_id) -> RunManifest`, `verify(manifest, expectations) -> VerifyReport`,
`cleanup(manifest) -> CleanupReport`, `adapter() -> TicketSystemAdapter`. Each implementation enforces its own live-system
guard (for example a list of allowed test systems) before the first write.

## 7. Compliance

An adapter is compliant only when it passes **Conformance Suite v1** — see
[adapter-plugins.md § Compliance tests](adapter-plugins.md#compliance-tests).
