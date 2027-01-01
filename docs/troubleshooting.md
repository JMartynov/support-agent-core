# Troubleshooting

Find what you see, then follow the line. Codes in capital letters are explained in [errors](errors.md). **An emergency** (switch the AI
off, a leaked key, a damaged database) belongs to the [runbook](runbook.md).

Commands are for a checkout, in the folder of the connector. `saf.yaml` stands for the path of your file.

## First: two checks

1. Start the server yourself. It shows why Claude cannot start it:

   ```bash
   uv run saf-mcp-server --config saf.yaml
   ```

   Good: one line that begins with "Support Agent Framework MCP server", and it waits. End it with Ctrl+C. Otherwise it ends with a
   sentence: look for it below.
2. Ask for everything that needs a person:

   ```bash
   uv run saf-cli health --config saf.yaml
   ```

   Good: `"ok": true` and empty lists in `problems` and `needs_a_person`. Before Claude has written its first note, the answer is
   `nothing stored for tenant`.

With the program `support-agent`, `support-agent doctor --fix` does the checks and repairs what is safe.

## Installing

| You see | Cause | What to do | It works when |
| --- | --- | --- | --- |
| `uv: command not found`, or PowerShell does not know `uv` | uv is missing, or the terminal is older than its installation | [Install uv](installation.md#1-what-you-need) and open a new terminal | `uv --version` shows a number |
| `uv sync --frozen` cannot find `../support-agent-core` | The core does not lie next to the connector, or has another name | [The folders](installation.md#4-the-folders) | `uv sync --frozen` ends without an error |
| `uv sync --frozen` cannot replace a file (Windows) | Claude still runs the server and holds the file | Close Claude completely, then repeat | as above |
| `saf-evals is not installed` | Only a checkout of the core has it | Run `saf-cli evals` in the folder `support-agent-core` | The command answers |

## The server does not start

| You see | Cause | What to do |
| --- | --- | --- |
| `saf.yaml needs an 'mcp' section with tenant_id` | No file was named, or it has no section `mcp` | Add `--config`, or [the section](configuration.md#mcp) |
| `invalid mcp section: …`, `invalid core settings`, `invalid … adapter settings: …` | A name is misspelled or a value is not allowed. The message names the place, or how many errors there are | Compare with [all settings](configuration.md) |
| `mcp.company_rules: the rules are too long for one tool result, by about … characters` | All rules together are too long | Shorten or remove some, at least by this number: [the limit](configuration.md#mcpcompany_rules) |
| `invalid policy files: … unknown key` | A misspelled rule. It would be a rule that is switched off | The message proposes the right name |
| `adapter plugin … is not installed` | The server runs in an environment without your connector | Start it in the folder of the connector, or correct `adapter.plugin` |
| `customer_replies needs topic_keywords for every stop topic` | Replies are on, but the program could not recognise sensitive tickets | Add words for each named topic to the [policy file](configuration.md#policy-file) |
| `not started: … is set in this server's environment` | The key for sending is where Claude's server can see it | Remove the variable there. Only the approver's terminal may have it |
| `environment variable SAF_MCP_TOKEN is not set` | HTTP needs a token | [Make one](mcp-configs/README.md#3-choose-a-transport) |
| `FileNotFoundError` after many lines | `core.rubric_file` names a file that is not there | Correct the path, or remove the line |

It works when the server waits, as in the first check. Then start Claude again.

## Claude does not show the tools

| You see | Cause | What to do | It works when |
| --- | --- | --- | --- |
| The server is missing in `claude mcp list` | It was added for another folder or user | Add it with `--scope user` ([quick start](quick-start.md#4-connect-claude-code)) | It is in the list |
| The server is there but not connected | It does not start | The first check above, with exactly the path from the list | The list says connected |
| It worked, and after an update it does not | The first start after `uv sync --frozen` takes longer than Claude waits, or a setting is new | Start the server once by hand, then Claude again | as above |
| `find_tickets`, `open_ticket_file` or `prepare_customer_reply` is missing | It is off by default | [When Claude has which tool](tools.md) | After a restart of Claude |
| A change in `saf.yaml` has no effect | The file is read at the start | Restart Claude. Check that you changed the file that the list shows | – |
| A whole section has no effect, without a message | The name of the **section** is misspelled; that is not noticed | Compare with [the sections](configuration.md#the-files) | – |
| Each skill is there twice | Old copies with other names | [Remove the old ones](mcp-configs/README.md#5-product-skills) | – |

## Claude cannot find or open a ticket

| You see | Cause | What to do |
| --- | --- | --- |
| `NOT_FOUND`, but you can open it in the helpdesk | Wrong id, or `mcp.acl_scopes` does not contain the scope of the ticket | In osTicket the number is not the id: say "find ticket …". Otherwise the administrator looks into the [log of the server](mcp-configs/README.md#6-the-tools) |
| `TICKET_NOT_IN_TEST_ALLOWLIST` | The setup allows only chosen tickets | Add the id to `mcp.test_ticket_allowlist`, if it is for the test |
| `OTHER_TICKET_IS_OPEN` | A chat writes to one ticket at a time | Say "work on ticket … now" |
| "My tickets" does not work | `mcp.staff_ref` is missing or is not your id in the helpdesk | Correct it and restart Claude |
| `ADAPTER_ERROR`, `RATE_LIMITED` | Key, connection or limit of the helpdesk | [The connection to the helpdesk](errors.md#the-connection-to-the-helpdesk) |

It works when `read_ticket` shows the subject that you see in the helpdesk.

## Claude finds no article

| You see | Cause | What to do |
| --- | --- | --- |
| "There is no article that this search may read" | The helpdesk has no published article, or your scopes do not include it | Check the articles and `mcp.acl_scopes` |
| "Nothing found. Articles that this search may read: 4" | The search compares words, not meanings | Ask with the words of the article, or [add search words](cli.md#saf-cli-kb) with `kb words` |
| A new article is not found | The list is renewed every 15 minutes | Wait, or lower `mcp.knowledge_refresh_min` |
| An article is missing and `saf-cli kb held` shows it | It looks like an attack on the model | A person [looks at it](runbook.md#an-article-waits-for-a-person) |
| `KNOWLEDGE_SYNC_FAILED` | The articles could not be read | Check key and connection |

It works when the same question to Claude names the article.

## The note is missing or strange

| You see | Cause | What to do |
| --- | --- | --- |
| `UNKNOWN_OUTCOME` | The connection broke while writing. The note may be there | **Do not write it again by hand.** [What to do](runbook.md#2-it-is-unclear-whether-something-was-written) |
| `STALE_CONTEXT` | Somebody changed the ticket meanwhile | "Read the ticket again, then save the note" |
| `"already_existed": true` | The same note is there already | Nothing |
| Sentences are missing in a hand-over | They named a number, link or id that is not in the ticket or an article | Add them by hand, if they are right |
| `REJECTED` with `ungrounded_entities` | The same, in a draft | Tell Claude where the fact comes from, or leave it out |
| `AI_SWITCHED_OFF`, `SWITCHED_OFF` | The emergency switch is off, or its file is missing | Ask who switched it off. [Kill switch file](configuration.md#kill-switch-file) |

It works when `write_note` answers `WRITTEN` and you see the note in the helpdesk.

## A reply is not sent

| You see | Cause | What to do |
| --- | --- | --- |
| `CUSTOMER_REPLIES_OFF` | Off after the installation | [Customer replies](customer-replies.md#1-set-up-once-per-installation) |
| `HANDED_OVER` with `topic_unknown` | No topic of your policy fits, so a person must answer | Add the topic and its words to the [policy file](configuration.md#policy-file) |
| `REJECTED` with `unknown_knowledge_id` | Claude cited an article that it had not found | "Search for the article first" |
| `needs_an_interactive_terminal` | The approval was started by a script or by Claude | Open a terminal of your own |
| `not_a_test_target` | This version sends to test recipients only | On purpose. Use a test recipient |
| `SENDING`, `UNKNOWN`, `AMBIGUOUS` | Nobody knows yet whether it arrived | `saf-cli reply check`, then [what the states mean](customer-replies.md#3-what-the-states-mean). Do not send it by hand first |

Any other word behind `refused`: [what it means](errors.md#what-refused-means).

## A command of saf-cli does not work

| You see | Cause | What to do |
| --- | --- | --- |
| `cannot read …: FileNotFoundError`, or with `health` `the configuration cannot be used: AdapterConfigError` | Wrong path of `saf.yaml`. With `health` also an error in the file | Give the full path, or go into its folder. The start of the server names an error in the file |
| `database not found` | `--db`, or the database in `saf.yaml`, does not exist. The server makes the file at its first start | Correct the path, or start the server once |
| `no audit entries for tenant`, `nothing stored for tenant`, `no record of this ticket` | Nothing was recorded yet: only writing makes a record, not reading. Or `--tenant` is wrong, or `--db` is another existing database | Let Claude save a note first. Use `mcp.tenant_id` of `saf.yaml` |
| `the configuration has no llm.daily_limit` | `spend` needs a limit | Nothing to do, if you use only the chat |
| Exit code 1 without an error | There is something for you to do, for example an open case | Read the answer: [exit codes](cli.md#saf-cli) |

## Still not solved?

[Report it](errors.md#reporting-an-error), without keys and without text of real tickets. A security problem: [SECURITY](../SECURITY.md).
