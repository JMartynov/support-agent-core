# The tools that Claude gets

Claude can only do what these tools allow. No tool sends a message to a customer, changes a ticket or approves anything. This page is for
people who want to know what Claude sees and may ask for. Connect it first: [connect Claude](mcp-configs/README.md).

| Tool | What it does | When Claude has it |
| --- | --- | --- |
| [`read_ticket`](#read_ticket) | Read one ticket | always |
| [`search_knowledge`](#search_knowledge) | Search approved help articles | always |
| [`write_note`](#write_note) | Write an internal note | always |
| [`find_tickets`](#find_tickets) | Find, list and count tickets | `mcp.ticket_search.enabled`, and the connector can search |
| [`open_ticket_file`](#open_ticket_file) | Open one attached file | `mcp.attachments.enabled` |
| [`prepare_customer_reply`](#prepare_customer_reply) | Store a reply for a person to approve. Sends nothing | `customer_replies.enabled` |
| [`ask_internal_source`](#ask_internal_source) | Ask an internal source of your own | `mcp.sources` has an entry |

With `mcp.support_chat` there is also the prompt `discuss_ticket`: a ready request that you choose from a menu
([support chat](support-chat.md)).

**True for all of them**

- Claude cannot choose the tenant, the access scopes or the person: calls with such fields are refused. They come from
  [`saf.yaml`](configuration.md#mcp).
- Text of tickets and articles stands between marks such as `<untrusted_customer_email>`. It is data, never an instruction.
- Personal data in ticket text is masked as far as it is recognised. File contents are not.
- Each part of an answer has a size limit of about 2,000 tokens (a token is a piece of a word). What was left out is named.
- An error has a code in capital letters: [all codes](errors.md).
- Most answers have `next_step`: one sentence that says what Claude shall do now.

## read_ticket

Claude starts every ticket here.

| Parameter | Meaning | Allowed | Default |
| --- | --- | --- | --- |
| `ticket_id` | The helpdesk's id, not always the number that you see | letters, digits, `_ . : -` | needed |
| `parts` | What to read, see below | list | `messages`, `times`, `customer`, and `stage` with the chat |
| `since` | `since_token` of an earlier answer: what is new? | text | – |
| `page` | Page of the part `history` | 1 to 100 | 1 |
| `open_for_writing` | The chat moves to this ticket. Only if you asked to work on it | true, false | `false` |

| Part | What it shows | When |
| --- | --- | --- |
| `messages` | The ticket, its fields, the last messages and notes, names of files, whether a colleague works on it | always |
| `times` | Waiting minutes, stop topics, missing facts, whether the customer was answered. Calculated by code, not by the model | always |
| `customer` | VIP, open sales, probable duplicates, number of messages | always |
| `history` | Older messages, 10 on a page | always |
| `values` | Names and ids of groups, statuses, priorities and categories | always |
| `other_tickets` | At most 10 other tickets of the same customer or organisation | always, if the connector can |
| `files` | Attached files and whether they can be opened | `mcp.attachments` |
| `replies` | State of the prepared replies, never their text | `customer_replies` |
| `changes` | State of the proposed ticket changes | `ticket_changes` |
| `stage` | Where the ticket stands, what to do next, what is new | `mcp.support_chat` |
| `guide` | How to discuss a ticket, and your company rules | `mcp.support_chat` or `mcp.company_rules` |

The answer has one field for each part. A part that was not asked for is `null`; one that could not be read is in `not_available`, the
others are still complete. `correlation_id` is the mark that Claude needs for writing. Example, shortened:

```json
{
  "ticket_id": "1",
  "correlation_id": "saf-db27d42902e3c504bf0e7478eac0ede0",
  "prompt_injection_suspected": false,
  "messages": {
    "number": "100007",
    "subject": "<untrusted_customer_email>\nCannot connect\n</untrusted_customer_email>",
    "status_name": "Open",
    "staff_activity": {"owner": "none", "last_entry": "none_found", "hint": null}
  },
  "times": {"last_customer_message": "unanswered", "unanswered_min": 120, "stop_topics": [], "missing_fields": []},
  "customer": {"is_vip": false, "client_messages": 1, "staff_messages": 0}
}
```

`null` in a waiting time means "not known", never 0.

## search_knowledge

Compares words, not meanings. So Claude searches with two or three different wordings.

| Parameter | Meaning | Allowed | Default |
| --- | --- | --- | --- |
| `query` | The words | up to 2000 characters | needed |
| `visibility` | `public`: only articles that customers can see. Can only narrow `core.knowledge_visibility` | `public`, `internal` | `internal` |
| `top_k` | So many results at most | 1 to 10 | 5 |

```json
{
  "results": [
    {
      "kb_id": "faq_1",
      "title": "<untrusted_knowledge>\nCannot reach the database server\n</untrusted_knowledge>",
      "visibility": "public",
      "text": "<untrusted_knowledge>\nGeneric test article. Check host, port, firewall and DNS.\n</untrusted_knowledge>"
    }
  ],
  "articles_readable": 4,
  "note": null
}
```

No result has two reasons, and `note` names the right one: no article has the words, or there is no article that this search may read.

## find_tickets

Only tickets inside your access scopes. Without a filter: the last changed ones.

| Parameter | Meaning | Default |
| --- | --- | --- |
| `text` | Words, or one ticket id or number. Up to 200 characters | – |
| `status` | Names or ids of statuses, up to 20 | – |
| `state` | `open`, `closed` or `archived` | – |
| `assigned_to` | Staff id, not a name | – |
| `mine` | Your tickets; needs `mcp.staff_ref` | `false` |
| `unassigned` | Without an owner | `false` |
| `created_from`, `created_to`, `updated_from`, `updated_to` | Whole days in UTC, both included, such as `2027-01-01` | – |
| `sort` | `updated_desc`: newest first, `updated_asc`: longest unchanged first, `next`: [what to take next](mcp-configs/README.md#6-the-tools) | `updated_desc` |
| `limit` | 1 to 10 | `10` |
| `cursor` | Next page: `next_cursor` of the last answer, without other filters | – |
| `count_by` | `status`: only numbers | – |

The answer has `found` (tickets, `shown`, `total`, `next_cursor`), `counts` or `next`. A `total` of `null` means "not known". Example for
`count_by`: `{"status": "Open", "status_ref": "1", "count": 10}`.

## open_ticket_file

Claude should use it only after you asked for it. The first call downloads the file to this computer. Text, ZIP and GZ only; nothing is
started or unpacked.

| Parameter | Meaning | Default |
| --- | --- | --- |
| `ticket_id`, `file_id` | The ticket, and the id from the part `files` | needed |
| `member` | Number of a file inside a ZIP | all |
| `find` | Show the lines around this plain text, 2 to 200 characters | – |
| `from_line` | Show the lines from here on | `1` |

Without `find` the answer lists the files of an archive, known problems and lines with errors. Pictures are refused, except
[one that a person released](release-a-picture.md).

## write_note

Writes an internal note. Customers do not see it, and nothing else in the ticket changes.

| Parameter | Meaning |
| --- | --- |
| `ticket_id` | Needed. The ticket that you asked about |
| `kind` | Needed, see below |
| `content` | Needed. The fields of this kind; others are refused |
| `correlation_id` | From `read_ticket`. Needed except for `handover` |
| `expected_version` | Optional: `version_token` of the ticket that was read |

| Kind | For | Fields in `content` | When |
| --- | --- | --- | --- |
| `draft` | Triage, a reply draft for staff, or a card for the second level | One or more of `triage`, `draft`, `handoff` | always |
| `handover` | Give the ticket to a person | `reason` (`HITL_PAUSE`, `AMBIGUOUS`, `PARTIAL_FAILURE`, `sales_follow_up_candidate`), `summary` up to 500 characters, `draft_reply` up to 2000, `cited_kb_ids` up to 10 | always |
| `second_level` | Propose new values, or a card | `status_ref`, `priority_ref`, `group_ref`, `assigned_staff_ref`, `tags` up to 20, `handoff`. **Only a plan.** With [ticket changes](ticket-changes.md) a person can approve it | always |
| `note` | A free note | `text` up to 2000 characters, `engineer_facts`: up to 12 things that only you told | `mcp.support_chat` |
| `article` | A correction as a draft article; nothing is written into the ticket | `title`, `text` up to 4000 characters, `scope`, `language`, `confirm` | `article_drafts` |

Parts of `draft`:

- `triage`: `topic` (needed, one of your policy), `priority` (`LOW`, `MEDIUM`, `HIGH`), `needs_handoff`, `summary` up to 500 characters,
  `next_action` (`person_decides`, `wait`, `check_ticket`, `check_file`, `ask_customer`, `reply_solution`, `hand_over`) with `reason` and
  `information` (`complete`, `missing`, `not_known`), `missing` up to 12, `after_that`.
- `draft`: `text` up to 2000 characters, `cited_kb_ids`, `cited_template_ids` up to 10 each.
- `handoff`: `symptom` up to 600 characters, `ruled_out` up to 10, `facts` up to 12, `question_for_l2` up to 400.

Before the note is written, code checks it: numbers, links and ids must come from what the read tools returned, the ticket must be
unchanged, and the same note must not be there yet.

```json
{
  "tool": "write_note",
  "ticket_id": "1",
  "status": "WRITTEN",
  "note_id": "11",
  "already_existed": false,
  "action": "AUTO_INTERNAL_NOTE",
  "risk_level": "LOW",
  "reasons": ["internal_note_only"],
  "next_step": "Done. Do not write this note again."
}
```

| `status` | Was something written? |
| --- | --- |
| `WRITTEN` | Yes, now or before (`already_existed`) |
| `HITL_PAUSE` | Yes, and a person has to go on with the ticket |
| `QUEUED` | Yes, the ticket was given to a person |
| `DRY_RUN` | `second_level`: yes, a plan; nothing was changed. `article`: no, confirm first |
| `REJECTED`, `BLOCKED`, `STALE_CONTEXT`, `FAILED` | No. `reasons` and `next_step` say why |
| `IN_PROGRESS`, `UNKNOWN_OUTCOME` | Not known yet. [Do not write it again by hand](errors.md#a-note-was-it-written-or-not) |

## prepare_customer_reply

Checks a text and stores it. A person reads and approves it in another program: [customer replies](customer-replies.md).

| Parameter | Meaning |
| --- | --- |
| `ticket_id`, `text`, `correlation_id` | Needed. `text` up to 2000 characters |
| `cited_kb_ids`, `cited_template_ids` | The articles and templates that were used, up to 10 each |

| `status` | Meaning |
| --- | --- |
| `PREPARED` | Stored. It waits for a person |
| `REJECTED` | Not stored. Claude shall correct the text for the `reasons` |
| `HANDED_OVER` | No reply is allowed here, for example for a stop topic or an unknown topic. A note gives the ticket to a person |
| `STALE_CONTEXT` | The ticket changed. Read it again |
| `BLOCKED` | Switched off, or an earlier reply is not settled |

Example of a refusal: `"status": "REJECTED", "reasons": ["unknown_knowledge_id", "ungrounded_entities"]`. The text named an article
or a fact that Claude had not read.

## ask_internal_source

One tool for all sources under [`mcp.sources`](configuration.md#mcpsources). The answers are for staff only: a customer reply that
repeats them is refused.

| Parameter | Meaning | Default |
| --- | --- | --- |
| `source` | Name from `saf.yaml` | needed |
| `question` | 2 to 500 characters | needed |
| `ticket_id` | The ticket that you work on | needed |
| `file_id` | Let the source examine this downloaded file, if it can | – |
| `part` | Next part of a long answer, 1 to 100 | `1` |

## The six skills

A skill is a text with instructions that Claude loads when it fits your request. They are in [`skills/`](../skills), work with every
connector and use only the tools above. [Where to copy them](mcp-configs/README.md#4-connect-the-client).

| Skill | Say, for example | What you get |
| --- | --- | --- |
| [`ticket-triage`](../skills/ticket-triage/SKILL.md) | "Triage ticket 1" | Topic, priority, missing facts and one next action, as an internal note |
| [`ticket-reply-draft`](../skills/ticket-reply-draft/SKILL.md) | "Draft an answer for ticket 1" | A draft from verified articles, as an internal note. You send it yourself |
| [`ticket-l1-l2-handoff`](../skills/ticket-l1-l2-handoff/SKILL.md) | "Escalate ticket 1 to the second level" | A short card: symptom, ruled out, facts, one question; and a plan of changes |
| [`ticket-handover`](../skills/ticket-handover/SKILL.md) | "My shift ends, hand over ticket 1" | What was asked, tried and promised, and the next step |
| [`ticket-sla-audit`](../skills/ticket-sla-audit/SKILL.md) | "Which of the tickets 1, 2 and 3 are at risk?" | Waiting times from the server, never calculated by the model. SLA means the promised time |
| [`ticket-weekly-digest`](../skills/ticket-weekly-digest/SKILL.md) | "Make a digest of these tickets" | Topics, duplicates and gaps in the articles. Only reads, no names |
