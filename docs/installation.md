# Installation

What you need and how to install it, for this repository and its neighbours. Want to see something work first?
[Quick start](quick-start.md).

> **There is no release yet.** Everything runs from a checkout of the source, as described here.

## All repositories at a glance

| Repository | What it needs | Needs which other repository | Install | Page |
| --- | --- | --- | --- | --- |
| support-agent-core | Python 3.11+, uv, Git | None. To read tickets, one connector | `uv sync --frozen` | This one |
| adapter-osticket | Python 3.11+, uv, Git. For a real osTicket: the plugin in it | `support-agent-core` next to it | `uv sync --frozen` | [installation](https://github.com/JMartynov/adapter-osticket/blob/main/docs/installation.md) |
| saf-adapter-hs | Python 3.11+, uv, Git. For HubSpot: a test account and a key | `support-agent-core` next to it | `uv sync --frozen` | [installation](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/installation.md) |
| osticket-ai-bridge | A server with osTicket 1.16.6, 1.17.9, 1.18.1 or 1.18.5 and PHP 8.1 to 8.4 | None | `sudo php setup.php install` on the server | [installation](https://github.com/JMartynov/osticket-ai-bridge/blob/main/docs/installation.md) |
| support-agent-osticket-template | Python 3.11+, uv, Git, Claude Code | None: it fetches them itself | `uv run kit.py install` | [installation](https://github.com/JMartynov/support-agent-osticket-template/blob/main/docs/installation.md) |
| support-agent-hubspot-template | Python 3.11+, uv, Git, Claude Code | None: it fetches them itself | `uv run kit.py install` | [installation](https://github.com/JMartynov/support-agent-hubspot-template/blob/main/docs/installation.md) |
| support-agent-osticket-installer | To build the package: Python, Git, uv. To use it: Windows 10+, Ubuntu or macOS, internet, Claude Code 2.1.295+ and a test copy of osTicket. macOS: the installation passed on GitHub with made-up data, not used with a helpdesk. Windows 10: not tested | None: the package contains them | `python build.py`, then `install.ps1` or `install.sh` from the package | [installation](https://github.com/JMartynov/support-agent-osticket-installer/blob/main/docs/installation.md) |
| support-agent-hubspot-installer | The same, but with a HubSpot test account instead of osTicket. The same limits for macOS and Windows 10 | None: the package contains them | `python build.py`, then `install.ps1` or `install.sh` from the package | [installation](https://github.com/JMartynov/support-agent-hubspot-installer/blob/main/docs/installation.md) |

**Which one do I take?** To try it with made-up tickets: this page. To start with your own rules: a template. To connect a test copy step by
step: an installer.

## 1. What you need

| Program | Version | Why | Check | Get it | When |
| --- | --- | --- | --- | --- | --- |
| Git | any current one | Fetch the source | `git --version` | [git-scm.com](https://git-scm.com/) | always |
| uv | any current one. The checks on GitHub use the newest, one job 0.13.7 | Installs the packages in the versions of `uv.lock` | `uv --version` | [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/) | always |
| Python | 3.11 or newer | Runs the programs. uv fetches one if it is missing | `python --version` | [python.org](https://www.python.org/downloads/) | always |
| Claude Code | For `support-agent`: 2.1.295 or newer | The client that talks to you | `claude --version` | [code.claude.com](https://code.claude.com/docs/en/setup) | to work with Claude |
| Claude Desktop | not checked | Another client instead of Claude Code | – | [claude.com/download](https://claude.com/download) | optional |

Only for developers:

| Program | Why |
| --- | --- |
| Docker | One test looks for secrets with the image `gitleaks` v8.30.1. Without Docker this test is skipped |
| pre-commit | Quick checks before each commit ([how](../CONTRIBUTING.md#setup-and-checks)) |

Nobody needs Docker or PHP to use the program.

## 2. Operating systems

| System | State |
| --- | --- |
| Windows, Python 3.13 | Used and tested by hand |
| Linux, Python 3.11 | The tests passed on GitHub |
| Linux, Python 3.15 | The tests passed on GitHub |
| Windows, Python 3.11 | The tests passed on GitHub, in two jobs |
| macOS | **Not tested** |

This is the state of **this repository** on 1 January 2027, with made-up data. For the connectors, see their own installation pages.
The badge in the [README](../README.md) shows the newest result for Linux with Python 3.11 only.

## 3. Accounts, keys and rights

| For | You need | Who can give it |
| --- | --- | --- |
| Made-up tickets | Nothing | – |
| Claude | An account with Anthropic. Ticket text goes there | You, or the person who manages Claude at your workplace |
| osTicket | The plugin on a **test copy**, and a reading key | The administrator of osTicket: [guide](https://github.com/JMartynov/osticket-ai-bridge/blob/main/docs/installation.md) |
| HubSpot | A **test account**, and a key with exactly the listed rights | An administrator of HubSpot: [guide](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/installation.md) |
| Replies and ticket changes | A second key that only the approver has | The same person. [Read this first](customer-replies.md) |

## 4. The folders

The connectors look for `support-agent-core` in the folder next to them. So clone everything into one folder:

```text
src/
├── support-agent-core/     always
├── adapter-osticket/       for osTicket
└── saf-adapter-hs/         for HubSpot
```

You need only one of the two connectors. `osticket-ai-bridge` is installed on the server of osTicket; next to the others it is needed
only for development.

## 5. Install

Here for osTicket. For HubSpot write `saf-adapter-hs` instead of `adapter-osticket`.

**Windows PowerShell**

```powershell
mkdir src; cd src
git clone https://github.com/JMartynov/support-agent-core
git clone https://github.com/JMartynov/adapter-osticket
cd adapter-osticket
uv sync --frozen
uv run saf-mcp-server --help
```

**bash (Linux, Git Bash)**

```bash
mkdir src && cd src
git clone https://github.com/JMartynov/support-agent-core
git clone https://github.com/JMartynov/adapter-osticket
cd adapter-osticket
uv sync --frozen
uv run saf-mcp-server --help
```

`--frozen` takes exactly the versions in `uv.lock`. Check after each step:

| After | You should see | If not |
| --- | --- | --- |
| `git clone` | Two folders: `dir` or `ls` | Look at the internet connection |
| `uv sync --frozen` | A list of packages and no error. It makes the folder `.venv` | `support-agent-core` must lie next to this folder, with exactly this name |
| `saf-mcp-server --help` | `usage: saf-mcp-server [-h] [--config CONFIG] …` | [Troubleshooting](troubleshooting.md#installing) |

Next: [quick start](quick-start.md), or your own helpdesk:
[osTicket](https://github.com/JMartynov/adapter-osticket/blob/main/docs/osticket-connector.md),
[HubSpot](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/hubspot-connector.md).

**Only this repository**, to change or test it:

```bash
cd support-agent-core
uv sync --frozen
uv run saf-cli --help
```

There is no connector then, so the server cannot start. How to test a change: [CONTRIBUTING](../CONTRIBUTING.md#setup-and-checks).

**With the files of a release**, when there is one, no Git is needed: [README](../README.md#quick-start).

## 6. Update, go back, remove

**Update.** Close Claude first: it holds the database. Make a [backup](runbook.md#make-a-backup) if you use real settings. Then update both
folders together, because core and connector must fit:

```bash
git -C ../support-agent-core pull
git pull
uv sync --frozen
```

**Go back.** Note the commit before an update (`git rev-parse HEAD` in both folders). To return, run `git checkout COMMIT` in both folders
and `uv sync --frozen` again. A newer database may be refused by an older program:
[runbook, section 9](runbook.md#9-use-a-new-version-and-go-back).

**Remove.** Close Claude, disconnect it with `claude mcp remove NAME`. If you used `support-agent`, run
`support-agent undo` now, while the program is still there. Then delete the folders. This stays on the computer or elsewhere:

| What | How to remove it |
| --- | --- |
| Files next to your `saf.yaml`: databases, downloaded files | Delete them. [What is in them](stored-data.md) |
| Keys in environment variables | Delete the variables, and make the key invalid in the helpdesk |
| `support-agent` in your user folder | `support-agent undo`, before you delete the folders |
| The store of uv with downloaded packages | `uv cache clean`. Other projects use it, too |
| Notes in tickets | They stay. Delete them in the helpdesk |
