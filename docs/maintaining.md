# Maintaining and releasing

For the person who releases the four repositories. Nobody has released with this page yet
([not proven yet](not-proven-yet.md)).

## Setup

- Clone `support-agent-core`, `saf-adapter-hs`, `adapter-osticket` and `osticket-ai-bridge` into one folder. Needed: `uv`,
  Docker (osTicket tests), PHP or Docker (plugin).
- Protect `main` in each repository: a pull request, and the check `all-checks`.
- A key for runs with a real model belongs into the protected GitHub environment `real-model` with you as reviewer, never
  into the secrets of the whole repository.
- **A second person** needs the role "Maintain" in all four repositories. Today there is only one maintainer.

## When all tests are needed

| When | What runs |
| --- | --- |
| While you work | `python -m saf_testkit.affected --run` |
| Before each pull request | `python -m saf_testkit.check` |
| The adapter interface changed | All tests of both connectors: `python scripts/check_connectors.py` |
| Before each release | Everything, and the slow tests below |

## Slow tests before a release

`release-evidence.toml` of each repository names its slow tests. In this order:

1. Merge everything that belongs to the release, also the new version number and `CHANGELOG.md`.
2. Run the slow tests on exactly that commit of `main`.
3. Write suite, commit, result and date into the file and merge only this change. For the connectors name in `note` which
   commits of them were tested.

After step 2 only this file and `CHANGELOG.md` may still change: the release job stops at a missing, failed or older result,
and when the list of required suites has changed since the tests.

| Repository | Suite | Command |
| --- | --- | --- |
| Core | all tests | `uv run pytest -q` |
| Core | protections taken out | `uv run python -m saf_testkit.protections` |
| Core | connectors with this core | `uv run python scripts/check_connectors.py` |
| The others | See their `release-evidence.toml` | See their README |

A failed run counts, too: write it down. Find the reason before you repeat it. A passed run of the same code after it needs
the reason as `note`.

## Order

1. **Plugin** `osticket-ai-bridge`. An older connector works with a newer plugin.
2. **Core**.
3. **Connectors.** Write the tag of the released core into `core-version.txt`. The release job tests with exactly that core
   and stops without it. If the connector uses something new of the interface, raise `SAF_SDK_API_MIN` in its module.

For each, after the slow tests:

```bash
git tag v0.1.0 && git push origin v0.1.0
```

The job builds the packages and makes a **draft**. Read it, install it in an empty folder, then publish it on GitHub.
A change of the adapter interface also needs a new version of `saf-adapter-sdk`; a test compares both.

## Way back

- **A draft is wrong:** delete the draft and the tag, correct, use the same number again.
- **A published release is wrong:** never replace its files. Mark it as "pre-release" with one sentence about the problem and
  release the next number. Installations go back as the [runbook, section 9](runbook.md#go-back) says.
- **A key was published:** replace it first, then clean up ([runbook, section 4](runbook.md#4-a-key-has-leaked)).
