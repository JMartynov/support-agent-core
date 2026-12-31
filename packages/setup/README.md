# saf-setup

Connects one helpdesk with Claude Code on one computer, finds problems and repairs what is safe to repair.

| Command | What it does |
| --- | --- |
| `support-agent setup` | First asks whether Claude shall guide the setup. Then connects, writes the settings and tries everything once |
| `support-agent connect` | Only the part that a person types: the access and the choice of test tickets |
| `support-agent doctor` | Examines settings, helpdesk, folder for Claude and MCP server; `--fix` repairs what is safe |
| `support-agent start` | Opens Claude in this terminal |
| `support-agent log` | Shows the log: steps and codes, no key, address or ticket text |
| `support-agent undo` | Removes the key and the files of the setup; notes in tickets stay |

## With or without Claude

Both ways use the same program and lead to the same installation; `--with-claude` and `--without-claude` skip the question.

- **Without Claude**, the program asks a few questions in the terminal.
- **With Claude**, Claude Code opens with three tools: look at the state, repair what is safe, open the window for the access.
  It explains the steps and the problems. It gets states, error codes and the numbers of the chosen tickets, but no key, no
  address of the helpdesk and no text of a ticket. It uses the person's own Claude account.

If Claude Code is missing, or ends before the helpdesk is connected, the program goes on without it.

Everything lies in `~/support-agent/<helpdesk>`, or in `SUPPORT_AGENT_HOME`. For VS Code or a JetBrains IDE, open its folder
`workspace`.

The package needs a connector that offers a setup class ([guide](../../docs/adapter-plugins.md#setup-program-optional)).
Design: [ADR-017](../../docs/adr/ADR-017-setup-program.md).
