# saf-testkit

Development tools for end-to-end tests: a real Claude session works against `saf-mcp-server`, and the connector that uses
these tools grades what it did. **Not part of the product.** No product package may import or require this package, and it
names no helpdesk system or product; `scripts/check_repo_boundaries.py` reports both.

| Module | What it does |
| --- | --- |
| `driver.py` | Runs one session: starts the Claude Code CLI bundled with `claude-agent-sdk`, feeds the trace, ends the process tree on every stop |
| `environment.py`, `policy.py` | Before a session: refuses variables that could route or bill the model elsewhere, other credentials than the subscription token, other models, and machine-level managed settings |
| `billing.py`, `overage.py` | During a session: stops when extra paid usage is used, possible or not ruled out, or when the billing state is not verified by the second model response |
| `private_dir.py`, `proctree.py` | The private folder of a session (it may hold server secrets) and the end of all its processes |
| `events.py`, `trace.py`, `models.py`, `health.py` | CLI lines to a trace without account ids; checks of the MCP server, the permission mode and the exact tool list |
| `verdicts.py` | The status of a run: billing stops first, then errors, then the checks |
| `guided/` | The guided demo on a live helpdesk: menu, workspace for Claude Code, shared scenes, unattended run with a judge, and the check that every tool and workflow has a scene |
| `sessions.py`, `session_view.py` | The sessions of an acceptance run, scripted or real, one at a time: the billing is judged after each, the second reader's too, and no other session starts after a stop, a pause, or a session that was cancelled or failed. What a session did, read from its trace |
| `usage.py`, `identity.py` | The most sessions, the estimated cost and the usage ceiling of a run; saved before and after every session, so that a killed run goes on counting. A paused run goes on only with the same settings, commits and data; new files that git does not ignore count as a change |
| `reader.py` | The second reader: a session without tools that reads one reply and fills in a form. It can also answer the caller's own questions about the text. A finding, a doubt or a missing answer is REVIEW, never a pass |
| `results.py`, `report.py`, `masking.py` | Checks, stages, scenarios and the run; a page for people, JUnit for CI, and JSON, which always agree with the exit code. What is missing or unknown is never a pass |
| `search_questions.py`, `search_checks.py`, `search_run.py` | 19 questions of an engineer about finding tickets and the next work, asked on a connector's emulator through the MCP server. Tickets, numbers and access are checked by program; a number that no tool gave is REVIEW |
| `affected/` | Selects and runs the tests that a change can affect; see below |
| `check/` | All local checks with one command and a stored result; the question before a push; see below |
| `fake_api.py`, `samples.py` | Offline tests: a fake Messages API on 127.0.0.1 and hand-made events |

## Tests that a change affects

```bash
uv run python -m saf_testkit.affected                # the test files, with one reason each
uv run python -m saf_testkit.affected --run          # run them, 6 processes side by side (--parts N)
uv run python -m saf_testkit.affected --changed-repo ../support-agent-core   # a change there, tests here
```

It compares the checkout with `origin/main` (`--base`): commits, uncommitted changes and new files.

- **Selected:** changed test files; tests that reach a changed module through imports, helper modules, conftest fixtures, or
  a string that names a package, a command, an entry point or a script; for a data file, the tests that reach the code
  naming it or its folder; for a text, only code that reads it. `always` in `[tool.saf-affected]` of `pyproject.toml` lists
  the safety tests that always run. A test that reads source files by a pattern (`rglob("*.py")`) belongs to every Python
  file.
- **Longest first:** `--run` keeps the time of each test file in the git folder and starts the longest files first. A file
  without a known time is estimated from its size.
- **Tests that check every module one by one** get the affected modules in `SAF_AFFECTED_MODULES`. The growth test
  `test_issue58_growth.py` then measures only their patterns. Without the variable, as in a full run, it measures all.
- **Everything runs**, and the reason is printed: `pyproject.toml`, lock files, the root conftest, pytest and CI files, this
  tool, `everything` in `[tool.saf-affected]` (the adapter contract), a deleted or renamed file (except a test file), a file that cannot be read,
  a missing checkout, a change that no test is known to reach, or **a test that imports a helper which pytest finds, but
  this tool does not** (add the helper's folder to `pythonpath` of pytest).
- **`[tool.saf-affected.only]`** names slow test files with the only files that their cases depend on. They run when one of
  these changes, and in every full run.
- **A deleted test file** is named in a note.
- **Known limits:** only the source is read. A name that a package only passes on (`from saf_core import X`) leads to the
  module of `X`; that importing the package also runs its other modules does not count. A module whose name is put
  together at run time is not found; a file is found only if its folder is named. Not followed either: a fixture that a
  conftest only imports or loads with `pytest_plugins`, and a name that a package binds again (`p = wrap(p)`). A change of installed packages is not seen. The daily
  full run is there for such gaps; when it finds one, correct the rule in the same fix.

## All local checks

```bash
uv run python -m saf_testkit.check                       # commands of the repository and the affected tests
uv run python -m saf_testkit.check --reason "..."        # why existing tests were deleted or changed
uv run python -m saf_testkit.check --repo ../other       # another repository
uv run python -m saf_testkit.check --install             # once: ask for a passed result before each push
```

- **What runs** is in `[tool.saf-check]` of `pyproject.toml`: `commands`, and `affected_tests = false` for a repository
  without Python tests. A repository without `pyproject.toml` uses the same keys in `saf-check.toml`. The commands run
  side by side and without a shell; on Windows only programs that end in `.exe` are found.
- **Which code is tested:** the packages of this checkout come first on `PYTHONPATH`, also when the environment has another
  checkout installed. For `--repo` start the command with the Python of the other repository's environment.
- **The result** lies in the git folder, not in the project: commit, content, time, each step, skipped tests, changed old
  tests with the reason. It belongs to the content: another commit message with the same content needs no second run.
  Changes without a commit, and a comparison with another `--base`, are checked, but nothing is stored.
- **Existing tests:** a deleted test file, or one that lost lines, fails the check without `--reason`. Added lines do not.
- **Before a push** git asks for a passed result of exactly this content. `--install` never replaces a hook that something
  else wrote, for example pre-commit. `git push --no-verify` leaves the question out: it is a reminder, not a protection. Only a
  required check on the server protects a branch.
- A result says nothing about a base that has moved on since: update the branch before the merge.

## Billing rules

- Only the owner's Claude subscription, with the token from `claude setup-token` in `CLAUDE_CODE_OAUTH_TOKEN`. An API key,
  another provider or `--bare` is refused.
- This is for test runs that a person starts. The product itself must not use a subscription sign-in in background workers.
- Known limit: the billing state is first known after the first model response, so one response is always made before the
  guards on the event stream can act.
- `Sessions.check()` must succeed before a real session, and needs `Budget(max_sessions=...)` and a progress file. The
  maximum cannot be raised after it.
- `Budget.usage_ceiling` is 0.80 unless the caller sets it. At 1.0 a run pauses only when the subscription refuses at its
  limit; the guards against paid use stay the same.
- The cost figure is the CLI's estimate. A session that was cancelled or gave no result counts with a cost of 0, so
  `max_sessions` is the limit to rely on.
- The tests of this package never call a real model.

## Licence of the Claude SDK

`claude-agent-sdk` is MIT by its package metadata, which also says that use of the SDK is governed by Anthropic's
Commercial Terms of Service. The licence of the Claude Code CLI bundled in it has not been assessed.

## What a connector provides

`AgentRun` takes everything that differs between connectors: the server configuration (`config`), its environment
(`server_env`), its secrets (`server_secrets`, only in a private file), the expected tools (`server_tools`,
`support_chat`), the prompts and the form of the final answer.

For a whole acceptance run the connector also provides the scenarios with their required checks, the prompts, the script of
the scripted Claude (`Job.script`), its text checks for `reader.scripted_form`, and the settings, repositories and data files
for `identity.run_identity`. The report says that all customers and texts are made up, so use it only with made-up data.
**Synthetic data only:** the report and `progress.json` hold whole drafts, notes and answers of the model. Never use them for
real tickets.

`report.write` masks the secrets that it is given, in all three files; `markdown` and `junit` alone mask nothing. `Progress`
masks the secrets that it is given in `progress.json`. A secret is also found in other letter case, broken over a line, or
with Markdown, invisible characters or other hyphens inside. It is **not** found when it is encoded, spelled out, given in
part, or shorter than six characters and changed. The page shows invisible characters and direction marks as their code, for
example `[U+202E]`; the JSON files keep them as they are.

## Are the most important tests still good?

`python -m saf_testkit.protections` takes seven protections out of a copy, one at a time, and expects the named test to fail
([list](../../tests/protections.toml)). Run it by hand before a release; it takes a few minutes.
