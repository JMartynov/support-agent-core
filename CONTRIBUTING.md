# Contributing to support-agent-core

- One ticket = one branch `feat/T-XX-<slug>` = one pull request; stay inside the ticket's allowed paths.
- Write the failing tests first (see the ticket's TC table), then the code.
- Install the hooks once: `pre-commit install`.
- Never commit secrets, real customer data, `.env` files or database files.
- Every pull request gets one independent review and at most one check of the
  difference, then a human decides.
- While you work, run only the tests that your change affects: `uv run python -m saf_testkit.affected --run`.

## Setup

```bash
uv sync --frozen
uv run python -m saf_testkit.affected --run   # affected tests
uv run pytest -q                              # full suite
uv run python scripts/check_repo_boundaries.py
```

## Adding an adapter

Adapters are plugins in their own repositories (ADR-012): implement the interface in
[docs/adapter-interface.md](docs/adapter-interface.md), register the `saf.adapters` entry point and pass
Conformance Suite v1. The core never imports or names a concrete adapter. See [docs/adapter-plugins.md](docs/adapter-plugins.md).
