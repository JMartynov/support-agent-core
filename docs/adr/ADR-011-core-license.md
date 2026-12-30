# ADR-011 — Licence of support-agent-core

- **Status:** Accepted by the owner on 2026-12-27.
- **Date:** 2026-12-21
- **Decide again:** when a part with another licence is to be taken into the core.

## Context

The core is planned as a public, free repository. It talks to the GPL-2.0 `osticket-ai-bridge` only over
HTTP/JSON, through the `adapter-osticket` plugin.

## Decision

License the core under **MIT** (the specification's recommendation): it is compatible with GPL-2.0 and simple for
users. Apache-2.0 is the alternative the specification names (explicit patent grant). The adapter plugin
repositories (`saf-adapter-hs`, `adapter-osticket`) use the same licence as the core.

## Consequences

- `LICENSE` in this repository is MIT; every package declares `license = { text = "MIT" }`.
- A lawyer may review the HTTP boundary between the MIT core and the GPL-2.0 bridge
  (owner step). This ADR is not legal advice.
- If the owner chooses Apache-2.0, `LICENSE`, the package metadata and `scripts/check_repo_boundaries.py` change together.
