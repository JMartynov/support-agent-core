# When something goes wrong

What the messages of the MCP server and of Claude mean, and what helps. For emergencies (switch the AI off, a leaked key, a damaged
database) go straight to the [runbook](runbook.md).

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
| `TOOL_NOT_ALLOWED` | Your rules (`policy.yaml`) do not allow this | On purpose. The person responsible for the rules can change them |
| `NO_PARTS` | Claude asked for nothing | It normally corrects this by itself |

## Other sources, such as a log research tool

| Code | Why | What helps |
| --- | --- | --- |
| `SOURCE_TIMEOUT` | The source took too long | Ask a narrower question |
| `SOURCE_FAILED` | The source itself reports an error | The message says what |
| `NOT_SUPPORTED` | This source cannot examine files | Ask it a question without a file |

## Switched off on purpose

`CUSTOMER_REPLIES_OFF` and `TICKET_CHANGES_OFF` are no faults. Both functions are off after the installation. Before you switch them on, read
[customer replies](customer-replies.md) and [ticket changes](ticket-changes.md).

## Reporting an error

1. Note the code, what you asked, and the versions (`pip list`, lines with `saf`).
2. Open an [issue](https://github.com/JMartynov/support-agent-core/issues/new/choose).
3. **Look through the text before you send it.** Never send a key, a password, an address of a server, a name of a customer or the text of a
   real ticket. Try to show the error with an invented ticket.

A security problem never goes into an issue: [SECURITY.md](../SECURITY.md).
