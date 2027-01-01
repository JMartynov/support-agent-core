# support-agent-core

[![tests](https://github.com/JMartynov/support-agent-core/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JMartynov/support-agent-core/actions/workflows/ci.yml) [![licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](docs/installation.md#1-what-you-need)

A free, open-source assistant for support engineers. Claude (or another MCP client) reads a ticket of your existing
helpdesk, looks for the answer in your knowledge base and saves an **internal note**. It works on top of **osTicket**
(1.16.6, 1.17.9, 1.18.1, 1.18.5) and **HubSpot Service Hub** and replaces neither.

- **You stay in control.** Nothing goes to a customer and no ticket changes without a person's approval. Replies are off
  by default, and this version sends them to test recipients only ([ADR-013](docs/adr/ADR-013-customer-replies.md)).
- **Your own model.** You use your own Claude subscription or MCP client. The server itself calls no model.
- **Runs on your computer.** No Docker and no cloud service of ours.

> **Status:** early version. Tested with made-up tickets on test systems, not yet used with a real helpdesk.
> Tested on Windows with Python 3.13 by hand, and on GitHub on Linux (Python 3.11, 3.15) and Windows (3.11).
> Not tested on macOS.
> [What nobody has tried yet](docs/not-proven-yet.md).

## Which problem do you have?

| Problem | How this helps | Start here |
| --- | --- | --- |
| Reading a long ticket takes too much time | "Triage ticket 1": what it is about, what is missing, what to do next | [Support chat](docs/support-chat.md) |
| The answer is in an article, but nobody finds it | Claude searches your articles and drafts an answer from them | [Tools and skills](docs/tools.md) |
| A customer attached a huge log file | "This ticket has a log. What failed?" Off until you switch it on | [Attached files](docs/configuration.md#mcpattachments) |
| A colleague or the second level takes over | A note with what was asked, tried and promised | [The six skills](docs/tools.md#the-six-skills) |
| Which ticket comes next, and who waits too long? | Waiting times and order, calculated by code | [`find_tickets`](docs/tools.md#find_tickets) |
| I am afraid that an AI writes to customers | It has no tool for it. A person approves in another window | [How it works](docs/how-it-works.md#what-protects-what) |
| I must be able to stop it and to explain what it did | One file switches it off at once; every step is recorded | [Runbook](docs/runbook.md#switch-the-ai-off), [`audit`](docs/cli.md#saf-cli-audit) |
| We use another helpdesk | Write a connector with the tests that come with it | [Adapter plugins](docs/adapter-plugins.md) |

## Quick start

You need [Git](https://git-scm.com/), [uv](https://docs.astral.sh/uv/), Python 3.11 or newer (uv fetches it) and
[Claude Code](https://code.claude.com/docs/en/setup). Details: [installation](docs/installation.md). No helpdesk and no key:
the tickets are made up.

> **There is no release yet.** Until then, run it from the source. Here for osTicket; for HubSpot use `saf-adapter-hs` and
> [its guide](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/claude-mcp-quickstart.md).

```bash
git clone https://github.com/JMartynov/support-agent-core
git clone https://github.com/JMartynov/adapter-osticket
cd adapter-osticket
uv sync --frozen
uv run python -m saf_adapter_osticket.emulator seed
claude mcp add support-agent-osticket-emulator --scope user '--' uv run --directory "<path>/adapter-osticket" saf-mcp-server --config "<path>/adapter-osticket/.saf-demo/saf.yaml"
```

Start Claude and write: "Read ticket 1 with the support-agent tools, look for an article about it, and save an internal note with a
draft of the answer." Every step with what you should see: [quick start](docs/quick-start.md).

**When there is a release**, no Git is needed. Put all files of the
[release](https://github.com/JMartynov/support-agent-core/releases) and the `.whl` file of your connector into one new folder:

```bash
uv venv
uv pip install --python .venv -r saf-packages.txt ./saf_adapter_osticket-0.1.0-py3-none-any.whl
```

Compare each file with `SHA256SUMS` first. Take only these files: our package names are **not** on PyPI,
so a package with such a name there is not ours.

To use your own osTicket, install the plugin [osticket-ai-bridge](https://github.com/JMartynov/osticket-ai-bridge) on a test
copy first. osTicket 1.16.6 and 1.18.1 no longer get security fixes; please update them.

## Most used commands

In the folder of the connector. The last three answer only after Claude has saved a first note:

```bash
uv run saf-mcp-server --config .saf-demo/saf.yaml                            # why does the server not start?
uv run saf-cli health --config .saf-demo/saf.yaml                            # does anything need a person?
uv run saf-cli audit show --tenant demo --ticket 1 --db .saf-demo/saf_mcp.sqlite   # what was done in ticket 1?
uv run saf-cli audit verify --tenant demo --db .saf-demo/saf_mcp.sqlite      # did somebody change the records?
```

[All commands](docs/cli.md): approvals, articles, deletion of a person, tests.

## Something does not work

| You see | Do this |
| --- | --- |
| `uv sync --frozen` cannot find `../support-agent-core` | Put both repositories [next to each other](docs/installation.md#4-the-folders) |
| Claude does not show the tools | Start the server by hand with the first command above. It says why it ends |
| `NOT_FOUND`, but the ticket exists | The number is not always the id, or `mcp.acl_scopes` is wrong: [tickets](docs/troubleshooting.md#claude-cannot-find-or-open-a-ticket) |
| `UNKNOWN_OUTCOME` | Do not repeat it by hand. Look into the ticket: [notes](docs/errors.md#a-note-was-it-written-or-not) |
| A change in `saf.yaml` has no effect | Restart Claude |

More: [troubleshooting](docs/troubleshooting.md), [all codes](docs/errors.md). Not there?
[Report it](https://github.com/JMartynov/support-agent-core/issues/new/choose), without keys and without text of real tickets.

## Security and privacy

- **Ticket text goes to the model you connect**, for example to Claude under your own contract with Anthropic. Personal
  data such as e-mail addresses is masked in ticket text first, as far as it is recognised. Contents of attached files are
  off by default and are sent unmasked if you switch them on.
- Logs and the audit trail hold identifiers only, no ticket text.
- The server writes internal notes only, checks for a changed ticket before writing, and writes the same note only once.
- Text of customers is treated as data. Tickets with suspected hidden instructions go to a person.
- The osTicket plugin needs a key, HTTPS and a list of allowed addresses. After installation nobody can call it.

How to report a vulnerability: [SECURITY.md](SECURITY.md).

## Documentation

[Index of all documents](docs/README.md)

| Document | What it covers |
| --- | --- |
| [Installation](docs/installation.md), [quick start](docs/quick-start.md) | What you need, first result, update, remove |
| [How it works](docs/how-it-works.md) | Parts, the way of a ticket, where data is stored |
| [Tools](docs/tools.md), [settings](docs/configuration.md), [commands](docs/cli.md) | Everything to look up |
| [Connect Claude](docs/mcp-configs/README.md) | Claude Code, Claude Desktop, Google Antigravity |
| [Runbook](docs/runbook.md) | Emergencies, backup and restore |
| [Best practices](docs/best-practices.md), [decisions](docs/adr/README.md) | Why it is built this way |
| [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) | How to contribute, how to report a vulnerability |

## Related repositories

| Repository | Role | Licence |
| --- | --- | --- |
| [adapter-osticket](https://github.com/JMartynov/adapter-osticket), [saf-adapter-hs](https://github.com/JMartynov/saf-adapter-hs) | Connect osTicket and HubSpot Service Hub, each with an emulator | MIT |
| [osticket-ai-bridge](https://github.com/JMartynov/osticket-ai-bridge) | The PHP plugin inside osTicket; talks to the rest only over HTTP/JSON | GPL-2.0 |
| Templates for [osTicket](https://github.com/JMartynov/support-agent-osticket-template) and [HubSpot](https://github.com/JMartynov/support-agent-hubspot-template) | Start with your own rules and articles | MIT |
| Installers for [osTicket](https://github.com/JMartynov/support-agent-osticket-installer) and [HubSpot](https://github.com/JMartynov/support-agent-hubspot-installer) | Connect a test copy or test account step by step | MIT |

osTicket is a trademark of Enhancesoft; HubSpot is a trademark of HubSpot, Inc. Other names belong to their owners. They are
used only to say what this software works with. This is an independent project: it is not authorized, endorsed or sponsored
by these companies, nor affiliated with them.

## Disclaimer

This software is given away free of charge, as is and without warranty. The [licence](LICENSE) applies; this text does not limit
the rights that it grants. No support, updates or availability are promised.

The software uses AI. Results can be wrong, incomplete or unsafe and need review by a person before use. It is not designed
for emergencies or for medical, legal, financial or other high-risk decisions. You choose which data goes to an AI provider.
You are responsible for data protection, your accounts and the terms of the connected services.

Anyone may use, change and share it under the MIT licence, privately or in a company.

## Licence

MIT, see [LICENSE](LICENSE) and [ADR-011](docs/adr/ADR-011-core-license.md). The osTicket plugin is a separate program under
GPL-2.0.
