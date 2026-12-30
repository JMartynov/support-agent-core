# From a question to a sent reply

For support engineers who work in Claude Desktop or Claude Code: find a ticket, talk about it, let Claude prepare the
reply, approve it yourself. It works the same with HubSpot and osTicket. **Test systems only: replies to real customers are
not approved** ([ADR-013](adr/ADR-013-customer-replies.md)).

You use two windows:

| Window | What happens there |
| --- | --- |
| Claude | Find, read, ask, prepare the reply, ask for its status. Nothing can be sent from here |
| Approval window: a terminal that the approver opens, not Claude | The approver reads the reply, types the passphrase, and it is sent |

## Set up once

Write paths with `/`, also on Windows, and in quotes, because they may contain spaces: `"C:/Users/you/my work/saf.yaml"`.
`<connector>` is the folder of the connector. Keep the order: the approver registers **before** Claude is connected, because
whoever registers first needs nobody's consent.

| Who | Steps |
| --- | --- |
| Administrator | 1: settings and keys |
| Approver (you or a colleague) | 2: register |
| Every engineer | 3 and 4: connect Claude |

1. **Settings and keys.** Switch on finding tickets and replies in `saf.yaml`:

   ```yaml
   mcp:
     ticket_search: {enabled: true}
   customer_replies: {enabled: true}
   ```

   Replies also need the switch and the policy file from the [approver's runbook](customer-replies.md#1-set-up-once-per-installation), and
   the helpdesk's own settings: see the connector's documentation. There are two keys. The **normal key** must not be
   able to send: the administrator creates it without the right to send (the connector's documentation names the rights).
   Claude's server and the approval window need it. The **sending key** is only for the approval window. The server does not start if it
   finds the sending key in its environment.
2. **Register the approver** in the approval window, with a staff id and not a name. The window must be at least 80
   columns wide. This needs no key.

   ```bash
   uv run --directory "<connector>" saf-cli reply register --approver staff_12 --config "<path>/saf.yaml"
   ```

   For every further approver, `--by` names a registered one, who types their passphrase first, and `--may` names what the
   new one [may do](customer-replies.md#what-an-approver-may-do); without it they can approve nothing:

   ```bash
   uv run --directory "<connector>" saf-cli reply register --approver staff_15 --by staff_12 --may approve_replies --config "<path>/saf.yaml"
   ```

3. **Connect Claude** and give its server the normal key. `NORMAL_KEY_NAME` is the name of its variable.

   **Claude Code.** The command stores only the name. Keep the quotes, also around `--`; Windows PowerShell needs them.

   ```bash
   claude mcp add support-agent --scope user -e 'NORMAL_KEY_NAME=${NORMAL_KEY_NAME}' '--' uv run --directory "<connector>" saf-mcp-server --transport stdio --config "<path>/saf.yaml"
   ```

   In each window where you start `claude`, first [enter the key](#enter-the-keys): the normal one, never the sending key.

   **Claude Desktop.** Add this to `claude_desktop_config.json` (Windows: `%APPDATA%\Claude`, macOS:
   `~/Library/Application Support/Claude`), then quit Claude completely and start it again. `command` is the full path of `uv`.

   ```json
   {
     "mcpServers": {
       "support-agent": {
         "command": "<full path of uv>",
         "args": ["run", "--directory", "<connector>", "saf-mcp-server", "--transport", "stdio", "--config", "<path>/saf.yaml"]
       }
     }
   }
   ```

   The administrator decides how the normal key gets there, for example as an `env` entry in this file. A variable of your
   user account may not reach the server. Programs under your account can then read the key. This is acceptable only if the
   normal key cannot send. It can still read tickets and write notes, so keep the file private.

4. **Claude Code only: deny the approval commands** in `~/.claude/settings.json` (Windows: `%USERPROFILE%\.claude\settings.json`).
   Do not replace the file. If it has a `permissions` block or a `deny` list already, add only the two entries to it.

   ```json
   {"permissions": {"deny": ["Bash(*saf-cli reply*)", "PowerShell(*saf-cli reply*)"]}}
   ```

   This prevents accidents, not attacks. For example, it does not catch
   `uv run python -m saf_core.reliability.cli reply approve …`, which does the same.

## Work on a ticket

| Step | Example | What you should see |
| --- | --- | --- |
| Find | "Find the ticket about the connection from the home office." | A list with number and subject. If several fit, say which one you mean |
| Open | "Find ticket 100014 and open it." | Compare the number and the subject with what you wanted |
| Ask | "What did the customer try already?" · "Is there an article about it?" | Answers with their source |
| Prepare | "Write the reply and prepare it for sending." | The text and a reply id. Nothing was sent |
| Approve | In the approval window: [enter the keys](#enter-the-keys), then [approve](#approve) | The reply is shown again, then sent once |
| Status | "Was the reply sent?" | The state from the table below |

**The number.** In osTicket the number that you see is not the internal id. The search knows both,
opening a ticket directly needs the id: say "find ticket 100014 and open it". A number can also be the id of another ticket,
so compare number and subject when a ticket is opened.

## Enter the keys

In every new approval window, enter both keys before you approve. In a window for Claude Code, enter only the normal key. The names are
in the connector's documentation. **Never type a key itself into a command**: the shell keeps a history of commands, which
other programs can read. Never put the sending key into a profile, a file or `setx` either.
These commands ask for the value and do not show it. Only the name of the variable is in the history.

bash or zsh (press Enter, then paste the key and press Enter):

```bash
read -rs SENDING_KEY_NAME && export SENDING_KEY_NAME
```

Windows PowerShell:

```powershell
$env:SENDING_KEY_NAME = [Net.NetworkCredential]::new('', (Read-Host -AsSecureString)).Password
```

Paste at the hidden prompt with a right click (not tried by us). For the normal key, use its name instead of `SENDING_KEY_NAME`.

**Never start Claude or an editor from the approval window**: it would inherit the sending key, and so would every program that it
starts. Close the window when you have finished; the keys are then gone.

## Approve

```bash
uv run --directory "<connector>" saf-cli reply list --config "<path>/saf.yaml"
uv run --directory "<connector>" saf-cli reply approve --reply-id <reply id> --approver staff_12 --config "<path>/saf.yaml"
```

`reply list` shows the ticket's id, not its number, because the number is not stored with the reply. The approval screen shows both.

1. **Read.** A long reply comes in pages: Enter shows the next page, `q` stops. Check **Ticket** (its number), **Topic** (its
   subject), **To** (the recipient) and the text. `Ticket id` appears only if the id differs from the number.
2. **Marked passages.** Doubtful wording is underlined with `^` on a line that starts with `MARK`. You are asked about each
   passage: type the number shown to confirm it. Anything else stops.
3. **Passphrase.** The reply is sent. An empty passphrase stops, and nothing is sent.

You have 15 minutes from the display to the passphrase, and a prepared reply can be approved for 4 hours (standard settings).
If the customer writes in the meantime, the approval is refused: ask Claude to read the ticket again and to prepare a new reply.

To refuse a reply:

```bash
uv run --directory "<connector>" saf-cli reply reject --reply-id <reply id> --reason wrong_answer --config "<path>/saf.yaml"
```

## What Claude can tell you afterwards

| State | Meaning |
| --- | --- |
| `PREPARED` | Waits for a person. It also stays like this if the ticket has changed since; the approval then refuses it |
| `SENT` | The helpdesk accepted it. This does not prove that it arrived |
| `DELIVERY_FAILED` | The helpdesk reports that it could not be delivered |
| `CANCELLED` | Not sent. The reason says why, for example `rejected:wrong_answer` when a person refused it |
| `EXPIRED` | Nobody approved it in time. Not sent |
| `NOT_SENT` | Sending failed. Not sent |
| `SENDING`, `UNKNOWN` | Not known yet. Do not answer by hand; run `reply check` after a minute |
| `AMBIGUOUS` | The program could not find out. Look at the ticket in the helpdesk, then record what you see with `reply resolve` ([runbook](customer-replies.md#3-what-the-states-mean)) |

Claude reads what was stored last. If a delivery fails later, it learns this only after somebody ran `reply check` in the approval
window. It never sends. On osTicket it needs the sending key too:

```bash
uv run --directory "<connector>" saf-cli reply check --reply-id <reply id> --config "<path>/saf.yaml"
uv run --directory "<connector>" saf-cli reply resolve --reply-id <reply id> --outcome delivered --approver staff_12 --config "<path>/saf.yaml"
```

The second command is only for `AMBIGUOUS`; the other outcome is `not-delivered`.

## What protects the approval, and what does not

- Claude's server has no tool that approves or sends, and it does not hold the sending key.
- The approval command needs a real terminal and the passphrase of a registered person. An approval is valid for one text,
  one recipient and one attempt.
- A further approver can be registered only with the passphrase of an existing one, and gets only rights that this one has.

**Not protected:** Claude Code can run programs under your account. The passphrase does not stop a program that reads the
sending key from a file, a variable or the command history, changes `saf.yaml`, replaces the approver file or registers itself before you do. A deny
rule compares only the text of a command and can be bypassed. What does protect: a sending key that this account cannot read,
best with the approval under another account or on another computer
([how](customer-replies.md#keep-the-sending-credential-away-from-the-model)). Never type the passphrase or the key into a
chat, and never into a terminal that Claude opened. The same holds for Claude Desktop as soon as an
extension or another connected server can run programs there.
