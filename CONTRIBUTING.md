# Contributing to support-agent-core

Thank you for looking at this project. It is maintained by one person, so an answer can take a while.

## How to propose a change

1. Open an issue first and describe the problem. For a small correction, such as a typing mistake, a pull request is enough.
2. Create a branch from `main` with a short name, for example `fix/empty-subject`.
3. Write a test that fails without your change, then the code.
4. Run the checks below.
5. Open one pull request for one change. Say what you tested and what you did not test.

**Security problems never go into an issue:** see [SECURITY.md](SECURITY.md).

**Never commit** secrets, real customer data, `.env` files or database files. Tests use made-up data only.

## Licence of contributions

By opening a pull request you offer your contribution under the licence of this repository. Sign off each commit
(`git commit -s`) to confirm the [Developer Certificate of Origin](https://developercertificate.org/): you may submit this code,
and your employer or others with rights to it agree. Check generated code for copied parts before you submit it.

## Setup and checks

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --frozen
uv run python -m saf_testkit.affected --run   # while you work: only the tests that your change affects
uv run python -m saf_testkit.check            # before a pull request: these tests, lint, types and repository boundaries
```

The second command stores its result for this content. A deleted or shortened test needs `--reason "..."`. Once in a clone,
`uv run python -m saf_testkit.check --install` makes git ask for a passed result before each push
([details](packages/testkit/README.md#all-local-checks)).

`uv run pytest -q` runs all tests and takes much longer. One test needs Docker.

In the automatic checks a skipped test makes the run red, unless `tests/allowed-skips.toml` allows its reason.

[pre-commit](https://pre-commit.com) runs the quick checks before each commit. It is not part of `uv sync`: install it as
its page describes, then once in this folder:

```bash
pre-commit install
```

Every change of the packages can also break a connector. Clone the connectors next to this folder and run in each of them:

```bash
uv run python -m saf_testkit.affected --changed-repo ../support-agent-core --run
```

After a change of the adapter interface run all their tests: `uv run python scripts/check_connectors.py`.

## Review

- **A small change:** one independent review, and one check of the corrections.
- **A change to writing, sending, access rights or deletion:** review in rounds, until a round finds nothing.
- The same kind of mistake is found twice: look for all other places of this kind before the next round.
- A finding is still disputed after two rounds: the maintainer decides.

## Updates of actions, images and packages

GitHub proposes newer versions of the pinned actions once a month. Such a proposal is only a hint: the maintainer reads what
changed, makes the change in an own commit and closes the proposal.

How to release: [docs/maintaining.md](docs/maintaining.md).

**Look for newer versions by hand before each release**, because nothing reports them: the gitleaks image in the workflows,
the version of `uv` in `audit.yml`, the hooks in `.pre-commit-config.yaml`. Known holes in Python packages are found by the
weekly audit.

## Decisions

Decisions for all repositories of the project are in [docs/adr](docs/adr/README.md). A change that contradicts one of them
needs a new or changed record first.

## Adding an adapter

Adapters are plugins in their own repositories (ADR-012): implement the interface in
[docs/adapter-interface.md](docs/adapter-interface.md), register the `saf.adapters` entry point and pass
Conformance Suite v1. The core never imports or names a concrete adapter. See [docs/adapter-plugins.md](docs/adapter-plugins.md).
