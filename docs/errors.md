# When something goes wrong

What the messages of the MCP server and of Claude mean, and what helps. For emergencies (switch the AI off, a leaked key, a damaged
database) go straight to the [runbook](runbook.md). You know what you see, but no code? [Troubleshooting](troubleshooting.md).

## The three most useful things to know

1. **An error does not write to a customer.** Claude cannot send a reply. A person approves each one in another program.
2. **"Unknown outcome" is the one error that must not be repeated by hand.** The note may already be there. See [below](#a-note-was-it-written-or-not).
3. **Claude shows a code in capital letters.** Search this page for it. The code never holds text of a ticket.

## The program does not start

| You see | Why | What helps |
| --- | --- | --- |
| **adapter plugin … is not installed** | `adapter.plugin` in `saf.yaml` names a connector that is not in this Python environment | Install the connector, or correct the name. The message lists what is there |
| **implements SDK API major …** or **needs adapter API …** | Connector and core come from versions that do not fit | Install both from the same release |
| **no adapter configured** | `saf.yaml` has no `adapter`, or another file was read | Check the path that you start with |
| **mcp.… is empty** | A line in `saf.yaml` has a name but no value. The program does not guess | Write what the message says, or remove the line |
| **not started: … is set in this server's environment** | A key that can send replies is visible to the server that Claude uses | Remove the variable there. Set it only for the person who approves |
| **refusing to listen on …** | The server should be reachable from other computers | Use `127.0.0.1`. Otherwise read the [guide](mcp-configs/README.md) first |

## Claude cannot open a ticket

| Code | Why | What helps |
| --- | --- | --- |
| `NOT_FOUND` | It does not exist, or the account of the agent may not see it. The two are not told apart on purpose | Look at the number. Check the departments or groups of the account |
| `TICKET_NOT_IN_TEST_ALLOWLIST` | The setup allows only chosen test tickets | Add it to `mcp.test_ticket_allowlist` if it is really for the test |
| `TICKET_NOT_CONFIRMED` | The number that you typed is also the internal id of another ticket | Tell Claude which one you mean |
| `OTHER_TICKET_IS_OPEN` | Claude works on one ticket at a time, so that nothing lands in the wrong one | Say "work on ticket … now" |
| `OTHER_TICKET_ID` | The ticket was merged with another one | Use the id in the message |
| `TICKET_UNREADABLE` | The helpdesk answered, but the ticket has a form that the connector does not understand | Read it in the helpdesk, and [report it](#reporting-an-error) |
| `AI_SWITCHED_OFF` | Somebody used the emergency switch | Ask why. [Runbook](runbook.md) |

## The connection to the helpdesk

| Code | Why | What helps |
| --- | --- | --- |
| `RATE_LIMITED` | The helpdesk, or our own limit, asks to wait | Wait a minute. If it comes daily, look at the limits in `saf.yaml` |
| `ADAPTER_ERROR` with `AuthError` | The key is wrong, has ended, or lacks a right | The error guide of your connector: [osTicket](https://github.com/JMartynov/adapter-osticket/blob/main/docs/errors.md), [HubSpot](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/errors.md) |
| `ADAPTER_ERROR` with `TransientNetworkError` | No connection, or a fault of the helpdesk | Open the helpdesk in a browser. Then try again |
| `EGRESS_CIRCUIT_OPEN`, `CIRCUIT_OPEN` | Too many errors in a row, so the program pauses instead of making it worse | Solve the cause. It tries again by itself |
| `INTERNAL_ERROR` | We did not think of this | [Report it](#reporting-an-error) |
| `NAMES_UNAVAILABLE` | The helpdesk does not tell the names of groups or persons now | Work with the ids, or try later |
| `KNOWLEDGE_SYNC_FAILED`, `ARTICLE_SEARCH_FAILED` | The articles could not be read. This is **not** the same as "no article found" | Look at the connection, then ask again |
| `GATEWAY_ERROR` | A protection rule stopped the call, without a more exact name | [Report it](#reporting-an-error) |

## A note: was it written or not?

| Code or state | Is it in the ticket? | What to do |
| --- | --- | --- |
| `UNKNOWN_OUTCOME`, `WRITE_OUTCOME_UNKNOWN`, `AMBIGUOUS` | **Nobody knows yet** | Do not write it again. Look into the ticket, then follow the [runbook](runbook.md) |
| `STALE…` | No | Somebody changed the ticket meanwhile. Let Claude read it again |
| `WRONG_CONTENT` | No | A field was missing or wrong. Claude normally corrects it by itself |
| `OWN_NOTE_NOT_CHECKED` | No | The ticket could not be read completely, so an earlier note may be hidden. Look into the ticket first |
| `OWN_NOTE_UNCLEAR` | An earlier one, perhaps | Somebody changed a note of the agent. A person has to look whether it is the same |
| `CORRELATION_ID_MISSING` | No | Claude did not read the ticket before. Say "read the ticket first" |
| `SWITCHED_OFF` | No | The AI was switched off during the work |
| `PASSWORD_FROM_FILE` | No | The text holds a password that Claude saw in an attached file. Let Claude write it without the password |
| `WRITE_NOT_STORED` | No | The program looked and the note is not there. Claude may try again |
| `WRITE_IN_PROGRESS` | Not known yet | Another window writes the same note now. Wait a minute, then let Claude repeat the same call: it only checks |
| `WRITE_NOT_CONFIRMED` | No | The helpdesk answered that it stored nothing. Check the rights of the agent's account |
| `UNEXPECTED_WRITE_ERROR` | **Nobody knows yet** | Look into the ticket before anything else |
| `WRITE_BLOCKED_AMBIGUOUS` | **Nobody knows**, and the program will not send it again | Look into the ticket, then follow the [runbook](runbook.md#2-it-is-unclear-whether-something-was-written) |
| `IDEMPOTENCY_PAYLOAD_MISMATCH` | An earlier one, with another text | For this state of the ticket a different note was already started. Let Claude read the ticket again |
| `LAST_WRITE_NOT_RECORDED` | No | The file `<database>.last-write` could not be written. Check free space and rights of the folder |
| `LEDGER_ERROR` | Look at the message | The local list of writes could not be used. Check the database and the disk |
| `AUDIT_WRITE_FAILED`, `AUDIT_ZERO_PII_VIOLATION` | Perhaps | The record of the work could not be stored, or would have held personal data. Look into the ticket and [report it](#reporting-an-error) |

The states of an answer, such as `HITL_PAUSE`, `QUEUED` or `DRY_RUN`: [tools](tools.md#write_note).

States of customer replies, such as `SENT` or `AMBIGUOUS`: [customer replies, section 3](customer-replies.md#3-what-the-states-mean).

## Files of a ticket

| You see | Why | What helps |
| --- | --- | --- |
| `ATTACHMENTS_OFF` | Reading files is off after the installation | Switch it on in `saf.yaml` only if customers agreed |
| `TICKET_CLOSED` | Files of closed tickets are deleted from this computer | Open the file in the helpdesk |
| `NOT_DOWNLOADED` | The file was not opened yet, or deleted again | Ask Claude to open it |
| **password protected**, **an archive inside an archive**, **damaged** | The program opens only simple ZIP and GZ files | Ask the customer for the log as plain text |
| **PDF**, **Office**, **programs** | Not supported, or never opened for safety | Read it yourself and tell Claude what matters |
| **an image is present; it was not opened** | Pictures often show personal data | [Release one picture](release-a-picture.md), if that is switched on |
| **larger than the limit** | Protects the computer | Ask for the part of the log around the error |
| `ATTACHMENT_REFUSED`, `PICTURE_REFUSED` | One of the reasons above; the message names it | See above |

## Searching

| Code | Why | What helps |
| --- | --- | --- |
| `TICKET_SEARCH_OFF` | Not switched on, or the helpdesk connection has none | See `saf.yaml` |
| `INVALID_FILTER`, `FILTER_NOT_SUPPORTED` | Two filters do not go together | The message says which |
| `STATUS_UNKNOWN`, `STATUS_AMBIGUOUS`, `STAFF_UNKNOWN` | The name is unknown or fits more than once | Use a name from the list in the message |
| `SEARCH_TEXT_REFUSED` | The helpdesk did not accept the words | Fewer and rarer words |
| `RESULT_TOO_LARGE` | The answer would fill Claude's memory | Ask for fewer results |
| `CURSOR_UNKNOWN` | The next page of an old search | Search again |
| `COUNT_NOT_IN_A_TEST` | During a test the program may not count foreign tickets | List them instead |
| `CUSTOMER_UNCLEAR` | The ticket has several customers | Look in the helpdesk whose tickets you need |
| `OTHER_TICKETS_NOT_READ`, `OTHER_TICKETS_NOT_OFFERED` | The other tickets of the customer could not be read, or this helpdesk connection cannot list them | Look in the helpdesk |
| `STAFF_REF_MISSING` | You asked for "my tickets", but the program does not know who you are | Set `mcp.staff_ref`, or name the person |
| `SEARCH_LIMIT` | Too many searches in a minute | Wait a moment |

## Limits of one piece of work

| Code | Why | What helps |
| --- | --- | --- |
| `TOOL_BUDGET_EXCEEDED`, `RUN_TIME_LIMIT` | The work took too many steps or too long, so it was ended. This protects against endless loops | Ask for a smaller step |
| `TOOL_NOT_ALLOWED` | The model asked for another ticket, another tool or another argument than this work allows | On purpose, and no setting changes it. Start the work again from the right ticket |
| `NO_PARTS` | Claude asked for nothing | It normally corrects this by itself |

## Other sources, such as a log research tool

| Code | Why | What helps |
| --- | --- | --- |
| `SOURCE_TIMEOUT` | The source took too long | Ask a narrower question |
| `SOURCE_FAILED` | The source itself reports an error | The message says what |
| `NOT_SUPPORTED` | This source cannot examine files | Ask it a question without a file |

## Automatic runs and models

The chat with Claude never shows these. They belong to runs with a model from the section [`llm`](configuration.md#llm).

| Code | Why | What helps |
| --- | --- | --- |
| `AI_UNAVAILABLE` | No model answered. The note is written without AI and a person gets the ticket | [Runbook](runbook.md#5-the-model-does-not-answer) |
| `LLM_CIRCUIT_OPEN` | Too many errors of this model, so it is left alone for a while | Solve the cause at the provider. It tries again by itself |
| `PAID_CALLS_REFUSED` | The model costs money, and that is not allowed | On purpose. See `paid_calls` in the [settings](configuration.md#llm) |
| `DAILY_LIMIT_REACHED` | The money of the day is used up | Wait until midnight UTC, or change the limit |
| `DAILY_LIMIT_NOT_CHECKED` | The limit could not be read, so nothing was called | Check `llm.daily_limit.database` |
| `UNSUPPORTED_AUTH_MODE` | A key stands in the file, or a subscription sign-in was named | Write only the name of a variable into `api_key_env` |
| `DATA_RESIDENCY_VIOLATION` | The host of a model is not in your lists | Correct `eu_hosts` or `local_hosts`, or the address |
| `TICKET_PARSE_ERROR` | A ticket could not be read, so the run was set aside | Look at the ticket, then [`saf-cli dlq replay`](cli.md#saf-cli-dlq) |

## The program `support-agent`

`support-agent doctor` names what it found. `support-agent doctor --fix` repairs what is safe. The codes are also in the log.

| Code | Why | What helps |
| --- | --- | --- |
| `settings_missing`, `settings_broken`, `settings_lost` | The settings of the setup are not there, damaged or not complete | `support-agent setup` |
| `policy_missing`, `policy_broken` | The file with your rules is missing or has an error | `doctor --fix`, or correct the named line |
| `switch_missing`, `switch_broken` | The emergency switch cannot be read, so the AI is off | `doctor --fix`, or correct the file |
| `workspace_changed` | The folder for Claude is not as the setup made it | `doctor --fix` |
| `claude_missing` | Claude Code is not installed. Only a warning | Install [Claude Code](https://code.claude.com/docs/en/setup) |
| `claude_too_old` | Claude Code is older than 2.1.295 | Update it |
| `no_test_ticket` | No ticket is chosen for the test. Only a warning | `support-agent setup` |
| `ticket_not_read` | The server runs, but the test ticket cannot be read | Look at number and key, then `support-agent setup` |
| `tools_missing`, `server_error` | The server answers, but tools are missing or it refuses requests | Install the package again. Your settings stay |
| `server_silent`, `server_stopped` | The server does not answer or ended at once | The line below the code says why |

More codes come from the connector: [osTicket](https://github.com/JMartynov/adapter-osticket/blob/main/docs/errors.md),
[HubSpot](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/errors.md).

## What `refused` means

`saf-cli` answers `{"ok": false, "refused": ["…"]}` when it does not do something. Nothing was sent or changed by that call. The words
for replies are explained in [customer replies](customer-replies.md), those for articles in [article drafts](article-drafts.md), those
for pictures in [release a picture](release-a-picture.md). The others:

| Word | What to do |
| --- | --- |
| `needs_an_interactive_terminal`, `terminal_too_narrow` | Open a terminal of your own, at least 80 characters wide. A script cannot do this |
| `customer_replies_not_configured`, `ticket_changes_not_configured`, `picture_release_not_configured`, `human_cases_not_configured` | Switch the function on in [`saf.yaml`](configuration.md), if you want it. Or you named another file |
| `ticket_changes_off` | The switch file does not allow it for this tenant: [kill switch file](configuration.md#kill-switch-file) |
| `adapter_has_no_customer_replies`, `adapter_has_no_ticket_changes`, `adapter_downloads_no_files` | The connector cannot do it, or its own switch is off |
| `unknown_reply`, `unknown_change`, `release_not_found`, `no_open_case_with_this_id` | The id is wrong or the row was deleted. Use the command `list` |
| `reply_not_prepared`, `change_not_prepared`, `no_longer_sending`, `no_longer_applying` | It is already sent, withdrawn or ended. Look at its state |
| `reply_not_ambiguous`, `change_not_ambiguous` | `resolve` is only for the state `AMBIGUOUS` |
| `another_reply_unsettled`, `another_change_unsettled` | An earlier one in this ticket is open. Settle it first with `check` or `resolve` |
| `no_approval`, `approval_not_valid`, `approval_already_used`, `change_differs_from_approval` | The approval does not belong to this state. Approve again |
| `settings_changed`, `settings_not_readable`, `draft_changed`, `article_changed`, `target_changed` | Something changed while you read. Start the command again and read again |
| `system_unknown`, `person_without_a_name`, `status_without_a_name` | The helpdesk does not say which system, person or status it is, so you could not check it. Make the change in the helpdesk |
| `no_field_is_switched_on`, `nothing_to_change` | No allowed field in `ticket_changes.fields`, or the ticket already has these values |
| `helpdesk_not_available` | No connection. Try again later |
| `not_confirmed`, `not_approved`, `stopped_without_an_answer` | You did not confirm. Nothing happened |
| `no_note_to_settle`, `not_a_ticket_of_this_note` | There is no open note for this ticket. Check number and tenant |
| `note_is_younger_than_5_minutes` | Wait. The note can still arrive |
| `somebody_has_taken_it_already` | Another person looks at this case |
| `use_the_command_of_the_list_it_closes_the_case` | This case ends by itself when you run the command that `case list` shows |
| `by_must_be_an_opaque_staff_id` | Give a staff id, not a name or an address |
| `approver_not_registered`, `approver_not_authenticated` | The id is not in the file, or the passphrase was wrong |
| `existing_approver_needed` | Add `--by` with a registered approver who is present |
| `first_approver_gets_every_right` | Leave out `--may` for the first approver |
| `unknown_right`, `rights_not_named`, `rights_already_confirmed` | Check `--may`: [the rights](customer-replies.md#what-an-approver-may-do) |
| `passphrases_differ` | You typed two different ones. Start again |
| `scripted_approver_off`, `scripted_release_off` | This command is only for automatic tests |
| `not_released`, `release_ended`, `file_not_in_this_ticket` | No valid release for this file. Release it again |
| `not_a_reply_store` | The file is not a store of replies. Check the path |

## Switched off on purpose

`CUSTOMER_REPLIES_OFF` and `TICKET_CHANGES_OFF` are no faults. Both functions are off after the installation.
Before you switch them on, read [customer replies](customer-replies.md) and [ticket changes](ticket-changes.md).

## Reporting an error

1. Note the code, what you asked, and the versions (`pip list`, lines with `saf`).
2. Open an [issue](https://github.com/JMartynov/support-agent-core/issues/new/choose).
3. **Look through the text before you send it.** Never send a key, a password, an address of a server, a name of a customer or the text of a
   real ticket. Try to show the error with an invented ticket.

A security problem never goes into an issue: [SECURITY.md](../SECURITY.md).
