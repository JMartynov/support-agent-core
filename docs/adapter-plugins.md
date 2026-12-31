# Adapter plugins (ADR-012)

_Status: **Accepted** on 2026-12-21 by the project owner. This changes the original specification, which placed
`saf-adapter-hs` and `adapter-osticket` inside this repository._

## Decision

`support-agent-core` contains **only the adapter interface** and the generic tooling around it. Every helpdesk
adapter is a **separate plugin repository** that implements the same interface and is installed next to the core.

| Repository | Contains |
| --- | --- |
| `support-agent-core` | `packages/adapter-sdk` (the interface), `storage-sqlite`, `core`, `mcp-server`, `evals`, generic `ticket-sim` harness |
| [`saf-adapter-hs`](https://github.com/JMartynov/saf-adapter-hs) | Live HubSpot connector (CRM v3 + Conversations) **and** a HubSpot emulator fed from a JSONL file or a SQLite database |
| [`adapter-osticket`](https://github.com/JMartynov/adapter-osticket) | osTicket connector (HTTP client to `osticket-ai-bridge`) **and** a bridge emulator fed from a JSONL file or a SQLite database |
| `osticket-ai-bridge` | Unchanged: the PHP plugin inside osTicket (GPL-2.0) that `adapter-osticket` calls |

Future adapters (osTicket 2.0, FreeScout, Znuny, Zammad) are new `adapter-<system>` repositories.

## Why

- The core stays small and system-neutral: no HubSpot or osTicket code, no `if system == ...` branches (ADR-002).
- Each adapter can be versioned, tested and released on its own, and customers install only what they use.
- Adapter-specific dependencies and secrets handling stay out of the core.
- A new helpdesk is supported by adding a repository, without changing the core.

## The interface (in `support-agent-core/packages/adapter-sdk`)

It contains:

- `TicketSystemAdapter` protocol (all async): `get_capabilities`, `pull_changes`, `get_ticket_bundle`,
  `get_ticket_version`, `list_audit_events`, `find_note_by_correlation_id`, `list_knowledge`, `list_templates`,
  `list_directory_and_acl`, optional `download_attachment_stream` and `get_customer_context`, writes
  `add_internal_note` and `update_metadata`. No delete or permission-change methods.
- `AdapterCapabilities` and `RateLimitProfile`.
- Canonical allowlist DTOs (Pydantic v2, `extra="ignore"`, frozen) and the ~2,000-token output cap.
- Typed errors (`TransientNetworkError`, `WriteTimeoutUnknownOutcome`, `RateLimitError`, `StaleContextError`,
  `AuthError`, `ValidationAdapterError`, `NotFoundError`, `CapabilityNotSupportedError`).
- `FakeAdapter` (in-memory, for core unit tests) and the reusable **Conformance Suite v1**, which every plugin must pass.
- Full field-by-field reference: [adapter-interface.md](adapter-interface.md).

Added by this decision:

- **Plugin registry** `saf_adapter_sdk.registry`:
  - `load_adapter(name: str, config: Mapping[str, Any]) -> TicketSystemAdapter`
  - `list_adapters() -> list[AdapterInfo]`
  - Raises `AdapterNotInstalledError` when no plugin with that name is installed, and
    `IncompatibleAdapterError` when the plugin's SDK major version differs from the core's.
- **SDK API version** constant `SDK_API_VERSION` (semantic version). Plugins declare which major version they
  implement; the core refuses a mismatch instead of failing at runtime.

## How a plugin registers (Python entry points)

Each adapter package declares entry points in its `pyproject.toml`. Installing the package (with `uv` or `pip`) is
all that is needed for the core to find it.

```toml
[project]
name = "saf-adapter-hs"
dependencies = ["saf-adapter-sdk>=1,<2", "httpx", "pydantic>=2"]

[project.entry-points."saf.adapters"]
hubspot = "saf_adapter_hs.adapter:create_adapter"

[project.entry-points."saf.sim_backends"]
hubspot = "saf_adapter_hs.emulator.sim_backend:create_sim_backend"
```

| Entry-point group | Factory signature | Used by |
| --- | --- | --- |
| `saf.adapters` | `create_adapter(config: Mapping[str, Any]) -> TicketSystemAdapter` | core FSM, MCP server, ticket-sim |
| `saf.sim_backends` | `create_sim_backend(config: Mapping[str, Any]) -> SimBackend` | generic `ticket-sim` CLI in core |

The core selects an adapter only by name from its configuration file (`adapter.plugin: hubspot`); see [Zero adapter knowledge in the core](#zero-adapter-knowledge-in-the-core).

## Zero adapter knowledge in the core

The core is **adapter-agnostic**. It does not know which adapters exist, which one is used, or how any helpdesk works.

Rules (enforced by tests, see below):

1. **No concrete adapter anywhere in core code.** No import of `saf_adapter_hs`, `saf_adapter_osticket` or any
   other plugin; no adapter names (`"hubspot"`, `"osticket"`, …) in core source; no `if adapter == ...` branches.
   The core changes behaviour only on `AdapterCapabilities`.
2. **No default adapter.** The core ships with no adapter and never falls back to one. If the configuration names no
   adapter, start-up fails with `AdapterConfigError` ("no adapter configured").
3. **Adapter chosen only by configuration.** The plugin name and its settings come from the configuration file
   (or the environment), never from code.
4. **Adapter settings are opaque to the core.** The core passes the `settings` block to the plugin factory unchanged
   and does not validate it; the plugin validates it with its own model.
5. **Core dependencies exclude plugins.** `support-agent-core` packages never list an adapter plugin as a dependency
   (only dev/test extras may install a plugin, and only for integration tests).
6. **`FakeAdapter` is a test fixture,** registered only in the test environment, never through the core's own entry points.

### Configuration file

The core reads `saf.yaml` (path from `--config` or `SAF_CONFIG`). Format:

```yaml
adapter:
  plugin: hubspot              # name of an installed plugin (entry point in group "saf.adapters"); required
  settings:                    # passed unchanged to the plugin's create_adapter(config); validated by the plugin
    mode: emulator             # plugin-specific, e.g. emulator | live
    data_file: fixtures/generic_suite_v1.jsonl
    token_env: HUBSPOT_SANDBOX_TOKEN   # secrets are referenced by env var name, never written in the file
```

- `SAF_ADAPTER_PLUGIN` overrides `adapter.plugin`; `SAF_ADAPTER_SETTINGS_FILE` may point to a separate settings file.
- Secrets never appear in `saf.yaml`; plugins read them from the environment variable named in their settings.
- `saf adapters list` prints installed plugins (`list_adapters()`), so an operator can see what is available.

## Compliance tests

Three test layers keep the core agnostic and every adapter aligned with the interface.

### 1. Core architecture tests (in `support-agent-core`, run on every PR)

| ID | Test | Fails when |
| --- | --- | --- |
| ARCH-01 | Import boundary: walk the import graph of `packages/core`, `mcp-server`, `evals`, `ticket-sim` (e.g. with `import-linter` or an AST scan) | Any module imports a package matching `saf_adapter_*` other than `saf_adapter_sdk` |
| ARCH-02 | Name scan of core source and default config | Strings such as `hubspot`, `osticket`, `api.hubapi.com`, `ai-bridge` appear outside tests and docs |
| ARCH-03 | Dependency check of every core `pyproject.toml` | A runtime dependency on an adapter plugin |
| ARCH-04 | Start-up with no `adapter.plugin` | Core starts instead of raising `AdapterConfigError` |
| ARCH-05 | Start-up with an unknown plugin name | Anything other than `AdapterNotInstalledError` listing the installed plugins |
| ARCH-06 | Plugin built for another SDK major version | Loaded instead of `IncompatibleAdapterError` |
| ARCH-07 | Settings pass-through | Core alters or validates the `settings` block |
| ARCH-08 | Swap test: run the same core test suite with two different dummy plugins selected only via config | Any result depends on which plugin is loaded beyond its capabilities |

### 2. Conformance Suite v1 (shipped in `saf_adapter_sdk.conformance`, run by every plugin)

Each plugin repository runs the suite in its CI against its **emulator** (and, optionally, against a live test system).
It is a pytest plugin: the adapter repo supplies one fixture that returns `create_adapter(config)` plus a seeded data set.

| ID | Checks |
| --- | --- |
| CONF-01 | Plugin is discoverable via `saf.adapters`, reports `sdk_api_major` equal to the SDK's |
| CONF-02 | `get_capabilities()` returns a valid `AdapterCapabilities`; `reconcile_window_sec > 0`; `helpdesk_plugin_version`, if there is one, has 1 to 40 letters, digits, spaces or `.+_()-` |
| CONF-03 | Every method in the protocol exists and is `async`; no extra destructive methods (`delete_*`, `update_permissions`) |
| CONF-04 | `pull_changes` pagination is deterministic and loses no ticket updated in the same second |
| CONF-05 | `get_ticket_bundle` returns only allowlisted fields, ≤ 2,000 tokens, correct `older_entries_omitted`; a trimmed bundle keeps the whole one in `untrimmed`; missing text is reported with `is_source_incomplete` (`incomplete_ticket_id`, optional; without it, the passed check says that this was not checked) |
| CONF-06 | Unknown helpdesk fields (`DEBUG_BLOB`, `CUST_IBAN`) never appear in any DTO |
| CONF-07 | `get_ticket_version` changes after a write; `StaleContextError` on a stale `expected_version` (if OCC supported) |
| CONF-08 | `add_internal_note` + `find_note_by_correlation_id`: a repeated write with the same correlation ID returns `already_existed=True`, never a second note |
| CONF-09 | Bot notes come back with `is_agent_action=True` (echo suppression via `bot_actor_ref`) |
| CONF-10 | Injected write timeout raises `WriteTimeoutUnknownOutcome` and the adapter does not retry the POST |
| CONF-11 | 429 raises `RateLimitError` with `retry_after_sec` |
| CONF-12 | `list_knowledge` returns no drafts, never `source_type="closed_ticket"`, honours `acl_scope` |
| CONF-13 | Optional methods behave per capability: `None` or `CapabilityNotSupportedError`, never `AttributeError` |
| CONF-14 | Errors are only the typed `AdapterError` subclasses |
| CONF-15 | Zero-PII: captured logs contain no token, e-mail address or message body |
| CONF-16 | Customer replies (API 1.1, optional). Without the capability: no reply methods, or `CapabilityNotSupportedError`. With it: a stable context without addresses; an own note named in `own_notes` changes the version but not `context_token`; a note not named there changes it; the note's `entry_id` in the context is the returned `note_id`; `number` names the ticket as the bundle does |
| CONF-17 | With the capability: a reply is stored once and unchanged, found again, not repeated, and refused with `StaleContextError` after the conversation changed |
| CONF-18 | With the capability: fault `reply_timeout_after_commit` raises `WriteTimeoutUnknownOutcome`, and exactly one message is stored and found |
| CONF-19 | The text of a note (placeholders in angle brackets, tags, entities) comes back unchanged. A correlation mark quoted in the text neither hides the note's own mark nor counts as a written note |
| CONF-20 | Staff see the note text as it was written: as the helpdesk keeps the note, no tag, comment or entity of the text takes effect, and the line breaks stay. In a note kept as HTML the adapter itself may add only `<br>`, `<p>`, `<div>` and `<pre>`, without attributes |
| CONF-21 | Attachment download (optional): a missing file is `NotFoundError`; an existing one arrives complete and in order. An adapter without it returns `None` or raises `CapabilityNotSupportedError` |
| CONF-22 | The cursor of the last page and of an empty page stays usable: a later change is returned with it (API 1.2) |
| CONF-23 | A character the helpdesk cannot keep is declared in `unstorable_characters`; a note keeps the text around it and reports `text_changed`; a customer reply with it is refused (API 1.2; applies to every adapter) |
| CONF-24 | With `metadata_apply_fields`: a plan writes nothing and names every other field in `refused`; applying such a field is refused; a change is refused after the approval ended, with another old value and for an older version; a finished change is not planned again. Without it: no methods, or `CapabilityNotSupportedError` (API 1.2) |
| CONF-25 | With `supports_ticket_finder`: a ticket is found by its number, an unknown number is `None`; the list holds a known other ticket of the customer, only tickets of the same customer or organisation, each marked correctly, not the ticket itself, and respects the limit. Without it: no methods, or `CapabilityNotSupportedError` (API 1.2) |
| CONF-26 | With `supports_ticket_search`: the example ticket is found and agrees with its bundle (with `ticket_list_updated: last_contact`, "updated" is the last contact in the bundle); a ticket outside the scopes appears in no page, total or count, also not with a cursor of a wider search; pages are complete, without repeats, in the asked order and within the limit; each filter works or raises `CapabilityNotSupportedError`; an unknown text finds nothing and `searched_fields` is named; the counts agree with the list. Without it: no methods, or `CapabilityNotSupportedError` (API 1.3) |
| CONF-27 | With the methods for customer replies or field changes: `sending_key_variables()` names the environment variables of the keys for it, so that the MCP server can refuse to start with one (API 1.4) |
| CONF-28 | With the capability for customer replies: after a reply, exactly one `staff` entry of the bundle has the `message_ref` that the sending returned. An adapter that sets `message_ref` on no message passes (API 2.2) |
| CONF-29 | `update_metadata` with `mode="apply"` is refused and changes nothing; a dry run changes nothing (API 2.5) |
| CONF-30 | Without a connection for the write, a note and a reply raise `WriteNotSentError`; nothing is stored and nothing is sent again (API 2.5, optional; needs `not_sent_config`) |
| CONF-31 | A ticket that changes between two pages of `pull_changes` hides no other ticket, and its change arrives (API 2.5; needs `changes_config`) |

A plugin that uses something of a newer interface names it next to `SAF_SDK_API_MAJOR`: `SAF_SDK_API_MIN = "2.5"`. An older
core refuses it at the start, and the message names both versions. Cores from before 2.5 do not know this name.

`update_metadata(mode="apply")` knows no approval, so it is deprecated and goes with version 3.0. `WriteNotSentError` is the
only error of the connection that means "certainly not sent"; when in doubt the outcome is unknown.

A plugin that supports customer replies ([ADR-013](adr/ADR-013-customer-replies.md)) sets
`ConformanceTarget.reply_ticket_id` to a ticket with a conversation. Its sending credential must come from a separate
setting, so that it can be kept away from the model.

Every plugin sets `ConformanceTarget.stored_note`: a function that reads a note as the helpdesk keeps it and says whether
staff see that value as text or as HTML (`StoredNote`). Without it CONF-20 fails in strict mode.

A plugin that downloads attachments sets `ConformanceTarget.attachment` to the id and content of one in its emulator.

A plugin that names `metadata_apply_fields` sets `ConformanceTarget.metadata_change` to a change that is possible on
`ticket_id` and new to it. Without it CONF-24 fails in strict mode.

A plugin with `supports_ticket_finder` sets `ConformanceTarget.same_customer_ticket_id` to another ticket of the customer
of `ticket_id`. Without it CONF-25 fails in strict mode.

A plugin with `supports_ticket_search` sets `ConformanceTarget.search` (`SearchExample`): scopes, a text, a visible ticket
that the text finds, and a ticket that it would find in another scope. Without it CONF-26 fails in strict mode.

A plugin is **compliant** only when all applicable CONF tests pass; the suite prints a compliance report
(`saf-conformance-report.json`) that the plugin's CI uploads as an artifact. A plugin release is blocked otherwise.

### 3. Plugin-specific tests (in each adapter repo)

Mapping, emulator fault injection, live-system guards and end-to-end `ticket-sim` runs — listed in each adapter
repo's docs.

## Emulators

Every adapter repository ships an **emulator**: a local stand-in for the real system that speaks the same API
shape as the live system, so the adapter code under test is exactly the code that runs in production.

- **Data source:** tickets, threads, notes, knowledge, templates, ACL and (for HubSpot) the CRM graph are loaded from
  a **JSONL fixture file** or a **SQLite database file**. The emulator keeps its state in memory
  or in that SQLite file, so a run can be inspected afterwards.
- **Fault injection:** at least `write_timeout_after_commit`, `occ_version_bump`, `silent_200_no_persist`, HTTP 429
  with `Retry-After`, 5xx, and search-index lag.
- **No network:** CI runs only against emulators; live systems need an explicit flag (`--allow-live-sandbox` for
  HubSpot, `--allow-test-endpoint` for non-local osTicket) and the existing fail-closed guards.

## The generic `ticket-sim` harness (stays in core)

`packages/ticket-sim` keeps the CLI, the fixture schema, run manifests and the seed → run → verify → cleanup flow.
System-specific work is delegated to the plugin's `SimBackend`:

```
SimBackend (protocol, defined in adapter-sdk)
  seed(fixtures, run_id) -> RunManifest
  verify(manifest, expectations) -> VerifyReport
  cleanup(manifest) -> CleanupReport
  adapter() -> TicketSystemAdapter
```

```bash
# emulator (CI default, no network)
uv run ticket-sim all --adapter hubspot --backend emulator --fixtures fixtures/generic_suite_v1.jsonl
# live HubSpot sandbox (owner token, guards apply)
uv run ticket-sim all --adapter hubspot --backend live --allow-live-sandbox --config <private-config>/hubspot_sandbox.yaml
```

## Setup program (optional)

A connector can offer a class for the program `support-agent` (package `saf-setup`,
[ADR-017](adr/ADR-017-setup-program.md)):

```toml
[project.entry-points."saf.setups"]
myhelpdesk = "saf_adapter_myhelpdesk.setup:Setup"
```

The class fulfils `HelpdeskSetup` in `saf_adapter_sdk/setup.py`. The rules:

- No method writes to the helpdesk.
- `examine` returns findings and raises no error for an expected problem, such as a wrong key or no connection.
- A finding's `code` goes to the log, so it is a fixed word. `text` and `advice` are for the person and hold no key.
- A key leaves the computer only to an address with HTTPS, or to the computer itself.
- `settled` binds the access to exactly the helpdesk that was examined.

## Versioning and installation

- `saf-adapter-sdk` is versioned with semantic versioning; plugins pin a range, now `>=0.7,<2`.
- In development, plugins take the SDK from a checkout of `support-agent-core` next to them.
- End users install the core and the plugin they need from the files of a release, as the
  [quick start](../README.md#quick-start) shows. The packages are not on a package index.

## Licensing

Adapters talk to the core only through the Python interface. They are planned under the same licence as the core
(MIT, ADR-011). `adapter-osticket` talks to the GPL-2.0 `osticket-ai-bridge` only over HTTP/JSON, as before.

