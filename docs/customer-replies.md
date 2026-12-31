# Customer replies: runbook for the approver

_Design and limits: [ADR-013](adr/ADR-013-customer-replies.md) (accepted for the test portal only). Off by default.
Replies to real customers are not approved: with `test_targets_only: false` the program does not start._

The model can prepare a reply. Only you can approve it. Approving shows you the exact text, asks for your passphrase
and sends that text once. The guide for support engineers, with the set-up of Claude, is
[from a question to a sent reply](question-to-reply.md).

## 1. Set up (once per installation)

`saf.yaml`:

```yaml
customer_replies:
  enabled: true
  database: saf_replies.sqlite        # prepared texts and approvals; keep it private
  approver_file: saf_approvers.json   # salted verifiers, no passphrases
  # test_targets_only: true           # false is refused, see below
  # allowed_domains: []               # web addresses a reply may name besides cited articles
  # harmless_names: [AcmeDB]          # product names that look like a password; exact names, at most 50
  # languages: [en]                   # keep it: see "Languages" below
  # max_risk: LOW                     # or MEDIUM
  # approval_ttl_sec: 120             # 30 to 900
  # review_ttl_sec: 900               # 60 to 900, from display to passphrase
  # draft_ttl_sec: 14400              # 300 to 86400
  # retention_days: 30                # ids and hashes
```

**No real customers** (owner decision of 2026-12-26). `test_targets_only: false` stops the MCP server and
`saf-cli reply` at the start, also while `enabled` is `false`. The sender checks it again: it refuses a recipient that the
adapter does not confirm as a test target, and tells the adapter to refuse it too. No setting lifts this. It needs a new
decision of the owner and then a change of `LIVE_CUSTOMERS_APPROVED` in `saf_core/replies/config.py` with its own review.
**What a test target is, the connector's own list says** (`test_recipients` in its settings). Whoever may edit that list
decides who can get a reply, and the core cannot tell a test address from a customer's. Keep only your own test addresses there.

Kill-switch file, per tenant (a missing file or key means off):

```yaml
tenants:
  my_tenant:
    ai_enabled: true
    customer_replies_enabled: true
```

**Languages**. Only English is on by default. The wording checks read English and German. The German rules
have the same levels as the English ones: a password value, a request for login data, a promise, a claimed action, advice
to weaken security, another customer's name, internal details, advice to delete data, and the built-in stop topics. They
know common wordings only, fewer than the English rules, so an unusual German sentence can pass without a question. Your
own `topic_keywords` must still cover each language that you add. The German rules were reviewed on 2026-12-26 by Claude
at the owner's request, not by a native speaker, and with made-up sentences only. German stays off by default; read
German replies with extra care. For the other languages (`fr`, `es`, `it`, `pt`, `nl`, `pl`) there are no wording rules.
A reply in one of them is marked as a whole, "The program cannot check the wording in this language", and only you
control these points [proposed]. In an English or German reply, a sentence of three words or more that looks like another
language is marked the same way, whatever is switched on. This is a word list, not a language detector: it can miss one,
and it does not look at one or two words, menu paths or code.

The policy file needs `topic_keywords` for the stop topics (refund, licence transfer, access reset, GDPR deletion);
start-up is refused without them. The adapter must support customer replies; see its own documentation for its
settings.

**Updating the program:** stop every running MCP server and approval command first, update, then start them again. A new
version extends the reply database at its first start, and an older process that is still running can no longer read it.

Then register yourself in your own terminal. Use an opaque staff id, not a name or e-mail address:

```bash
saf-cli reply register --approver staff_12 --config saf.yaml
saf-cli reply register --approver staff_15 --by staff_12 --may approve_replies --config saf.yaml   # every further one
```

Write down the key fingerprint that is printed. It is shown with the registration date at every approval; if it differs,
stop and tell your administrator. Every registration is recorded in the audit trail.

### What an approver may do

[proposed] The first approver gets every right; fewer cannot be chosen there. Everybody else gets only what `--may` names, once for each right, and only
what the person behind `--by` has. Without `--may` they are registered but can approve nothing.

| Right | Allows |
| --- | --- |
| `approve_replies` | Approve and send replies without a marked passage |
| `confirm:<label>` | Also confirm this kind of marked passage; the labels are in [section 2](#2-approve-a-reply). `confirm:every`: all kinds, also those of later versions |
| `change:<field>` | Approve a change of `status_ref`, `priority_ref`, `group_ref` or `assigned_staff_ref`. `change:every`: all fields |
| `release_pictures` | Release a picture for Claude |
| `approve_articles` | Approve a [draft article](article-drafts.md) |
| `register_others` | Register and remove approvers, and give the rights that this person has |
| `all` | All of these |

Which person needs which right is your decision. No right opens a stop topic or a real customer.

```bash
saf-cli reply approvers --config saf.yaml                                           # who may do what, as the file says
saf-cli reply rights --approver staff_15 --by staff_12 --may approve_replies --may confirm:claimed_action --config saf.yaml
saf-cli reply unregister --approver staff_15 --by staff_12 --config saf.yaml        # works without staff_15
```

`rights` **replaces** the whole list. It asks for both passphrases, because only the key of `staff_15` can sign their rights. To
take rights away from somebody who is absent, use `unregister`. The same commands exist under `saf-cli change`,
`saf-cli picture` and `saf-cli kb`, for the same file. All changes are in the audit trail.

**At least one approver must always have every right** (`nobody_left_with_every_right`). Before that person leaves, give
all rights to somebody else. Two people with every right are safer than one: nobody can restore a lost passphrase. If the
only one loses it, the technical owner moves the approver file away and everybody registers again.

If you may not approve a text, the window says what is missing and who may, before it asks for a passphrase.

**After an update from a version without rights,** an old entry allows nothing (`approver_rights_not_confirmed`). Each
person confirms their entry once and names what they need. **The first one must keep every right:**

```bash
saf-cli reply confirm-rights --approver staff_12 --may all --config saf.yaml
```

**Make the approver file writable for the technical owner only.** The program notices if somebody changes another
person's rights by hand. It does **not** stop an approver who can write the file from giving themselves more
([details](adr/ADR-013-customer-replies.md#10-limits-for-each-approver-proposed)).

`approver_had_rights_before`: the audit trail says that this entry had rights already. Possible causes:

- Somebody removed the rights from the file. Find out who changed it.
- An old approver file (version 1) was put back from a backup.
- The program was stopped while it saved the confirmation.
- The same entry is a copy in a second approver file, for example one for replies and one for articles, and was confirmed there.

Another approver who has these rights gives them again with `rights --by`. **If there is nobody,** the technical owner moves
the approver file away, and everybody registers again.

`approver_file_not_writable`: nothing was changed. The file is read-only, or open in another program. Try again after that.
`audit_trail_not_found`: `mcp.database` in `saf.yaml` names a database that does not exist, or its folder is missing; `confirm-rights` does not create
it. `audit_trail_not_available`: the database is damaged or from a newer version, or a command that only
records, such as `register`, finds no folder for it.

### Keep the sending credential away from the model

This is the most important step. A model with a shell under your account can read what you can read.

1. Give the adapter's **sending** credential its own environment variable, and set it only in the terminal where you
   approve. Do not set it where Claude Code or the MCP server runs, and do not write it into a file they can read, nor into
   a command: [how to enter it](question-to-reply.md#enter-the-keys).
2. Give the normal credential no permission to send.
3. Better: approve under another operating-system account or on another machine, with `saf.yaml` and the approver
   file read-only for the model's account.
4. Deny `saf-cli reply` in the Claude Code permission settings. This prevents accidents, not attacks.

## 2. Approve a reply

```bash
saf-cli reply list    --config saf.yaml [--ticket ID]
saf-cli reply approve --config saf.yaml --reply-id REPLY_ID --approver staff_12
```

Long texts are shown page by page. Only lines that start with `REPLY` are sent.

Before you type the passphrase, check:

- **Target, From, To, System**: `LIVE CUSTOMER` means a real person receives this. "test portal confirmed by the owner"
  means that only the configuration says so: check the portal id yourself;
- **Ticket** (the number you see in the helpdesk), **Topic** and the newest customer message are the ones you expect.
  `Ticket id` is shown only if the internal id differs from the number;
- the text answers that message and is correct;
- it names no other customer, no internal detail, and promises nothing you cannot keep. The automatic checks find
  patterns only and are a hint, not a protection: of 24 new bad sentences they refused 8, marked 1 and missed 15, and they
  caught 1 of 20 evasive ones written by an independent reviewer;
- the ticket's own form fields in the helpdesk. The automatic checks read only the values that the connector sends, and before sending they read the conversation again, but not the fields;
- the names of the attachments. A stop topic is found there only as a separate word (`refund.pdf`, `my_refund.pdf`,
  `myRefund.pdf`). Names such as `myrefund.pdf` or `r.e.f.u.n.d.pdf` are **not** detected.

**The window must be at least 80 columns wide**, otherwise the command refuses (`terminal_too_narrow`,
`terminal_width_unknown`): in a narrow window a text could imitate the lines of the screen.

**Doubtful passages.** Wording that may be a problem is underlined with `^` on a line that starts with `MARK`. Before the
passphrase you are asked about each passage on its own, with the rows around it (the same words are asked once, with all
places): read it, then type the number shown to confirm it. Any other answer
stops; nothing is sent and the draft stays. There is no way to confirm all at once.

| Label | What to check |
| --- | --- |
| `unsupported_promise` | Does it promise money, a price, a licence, access, a date or a fix that nobody has approved? A plain "I can't promise a refund." is not marked; it is when other words in the text may take it back |
| `asks_for_credentials` | Could the customer read it as a request for a password, a key, or the data of a card or bank account? Is there a password in it, also an ordinary word? |
| `names_another_customer` | Does it name another customer or person? |
| `mentions_credential` | It speaks about login data. Is there really no password, PIN or key in it? |
| `claimed_action` | Did a person really do this, or can you really answer at that time? If you do not know, reject the reply |
| `vpn_off_for_a_test` | The customer is asked to make one test without the VPN. Is that allowed there, and does the reply say to use the VPN again? [proposed] |
| `risk_named_with_advice` | It names a dangerous step or work on the customer's computer, and the text goes on. Can the customer read it as advice to do that step? [proposed] |
| `says_it_is_an_ai` | It says that an AI wrote the reply. Should this customer read that? You are the one who sends it [proposed] |
| `skips_data_validation` | Is it only about the content of imported documents, and not about a certificate, a connection or a sign-in? If the reply cites an article about it: does it say the same as the article? |
| `data_deletion_from_article` | The customer is told to delete data, in the words of a cited article. Is it right for this customer, and is there a backup? |

**Refused, also when an engineer would agree**, in English and German: trust every certificate, the root
role or full permissions, listening on `0.0.0.0` or access for everyone, a password in plain text, SELinux switched
off, a VPN switched off for good, remote access to the customer's computer, and deleting a table or a backup. As with
the other rules, a cited article with the same sentence changes this: the advice is then allowed, and the deletion is
a question. Harmless neighbours pass: "Which role does the user have?", "Is the VPN connected?", "The log folder can
be deleted." So do advice towards the safe setting ("your own address instead of `0.0.0.0`"), a warning ("It is dangerous
to trust all certificates", "If you delete the table, the data cannot be restored"), a table that is taken out of a
diagram or a query, and "Before you delete the table, make a backup".

Such a sentence passes **only as a whole**. If anything follows ("..., and the import works", "...; do it for this test",
"Do it now."), it is a question for the engineer, and what the older rules refuse (deleting a database or a collection)
stays refused. For those older rules no other sentence may follow either, only the end of the reply ("If you
have any questions, please let us know. Kind regards, ..."). A new line counts as a new sentence, also without a full
stop, unless it only wraps the text. A wrapped line that starts with a capital letter can count as a new sentence, so a
correct reply can be refused: write each sentence on one line. An order to confirm ("Please confirm the dialog",
"Click Yes") in the next two sentences takes a warning back.
A warning or prohibition is a question too if it is limited ("in production", "permanently") or if one of the next two
sentences names a test, local or internal system. After a safe setting, "and restart the server", "save the file",
"reconnect" or "try again" pass, at most two of them. "Set bindIp to 127.0.0.1 instead of `0.0.0.0` and restart the server"
passes these rules, but the reply is still refused: an older rule (`unlisted_address`) does not allow the address
`0.0.0.0`.

These rules know common wordings only, and all sentences below are made up, so expect more misses and more false alarms in
real replies:

| Sentences | Risky ones found | Harmless ones stopped |
| --- | --- | --- |
| Second set, by the author of the rules, written before them | 86 of 88 | 3 of 84 |
| Independent review, before its fixes | 99 of 168 | 15 of 168 (13 by older rules) |
| The same sentences after the fixes | 156 of 168 | 13 of 168 (all by older rules) |
| Targeted sentences of the review, before and after | 10, then 20 of 20 | 146, then 24 of 273 (15 by older rules) |
| Third set, by the author of the rules, after the fixes | 77 of 80 | 3, now 1 of 80 |
| Second independent review, before and after its fixes | 74, then 79 of 80 | 14, then 1 of 80 |
| Its targeted sentences, before and after | 22, then 92 of 93 | 8, then 0 of 19 |

The rules were changed with the sentences of the review, so these are **no longer independent**: only the numbers before
the fixes say something about new sentences. For the second set one-time tests without a VPN count as found. They were
refused when it was measured and are now a question.

Known limits:

- **Not found:** a result without advice ("Once the firewall is open to everyone, ..."), "the server is bound to
  `0.0.0.0`", German "Der Port sollte für alle geöffnet werden", "Done, the
  setting is changed on our server", a customer named only in passing ("for the Adventure Works team", "Wie Contoso ..."),
  a request in two sentences ("Which card did you use? Please tell me its number."), and "log in as admin with sunflower
  as the password".
- **Refused although it can be right:** "Add a user with full access rights", "Delete the table only if you have a
  backup".
- **A question although it is harmless:** any sentence about TeamViewer or AnyDesk on the customer's side ("If you use
  AnyDesk, the shortcut may not work"), "Remove the table from the list", and "Do you want to delete the table or only
  close it?".
- **Refused by older rules although harmless:** "Bitte löschen Sie die Collection nicht, sondern benennen Sie sie um",
  "Entfernen Sie den Filter und aktualisieren Sie die Ansicht der Collection", and "If you delete the collection, you
  cannot restore it without a backup".
- **Older rules do not know warnings:** "It is dangerous to disable the firewall" is refused, and "Enter your user name and
  your password" is a question.
- **Makers of software are no customers:** if MongoDB, Oracle, Microsoft or another listed maker is a customer, its name is
  not marked by these rules.

If you are not sure, do not confirm: edit or reject the reply. **No mark does not mean that a text is good.** The screen
also shows how many other drafts were refused or marked, for this ticket and for all tickets in the last 24 hours. A high number means that the text may have been
reworded until no rule found anything: read it with more care.

An empty passphrase stops without sending. To change the text:

```bash
saf-cli reply edit   --reply-id REPLY_ID --text-file better.txt   # new draft, same checks, not approved
saf-cli reply reject --reply-id REPLY_ID --reason wrong_answer    # short label, no names
saf-cli reply status --reply-id REPLY_ID
```

Delete the text file afterwards.

## 3. What the states mean

| State | Meaning | What to do |
| --- | --- | --- |
| `PREPARED` | Stored locally, nothing sent | Approve, cancel or let it expire |
| `SENT` | The helpdesk accepted the message | Nothing. `delivery` shows what the helpdesk reports; accepted is not proof of delivery |
| `DELIVERY_FAILED` | Stored in the helpdesk, which reports a failed delivery | Contact the customer another way |
| `SENDING`, `UNKNOWN` | It may have been sent | **Do not send it by hand.** Run `saf-cli reply check` after a minute |
| `AMBIGUOUS` | Not found in time | Look at the ticket in the helpdesk, then `saf-cli reply resolve --outcome delivered` or `not-delivered` |
| `NOT_SENT`, `CANCELLED`, `EXPIRED` | Nothing was sent | Prepare a new reply if needed |

`reason` with `SENT`: `somebody_wrote_meanwhile` (read the ticket and answer again if needed) or
`text_changed_by_helpdesk` (check what the customer got).

While a reply is `SENDING`, `UNKNOWN` or `AMBIGUOUS`, no other reply can be sent for that ticket.

Common refusals: `conversation_changed`, `new_message`, `ticket_version_changed`, `ticket_changed` (the
helpdesk answered with another ticket, for example after a merge): read the ticket again and prepare a new reply; `approval_expired`, `review_expired` (start again); `doubt_not_confirmed` (a marked passage was not confirmed: approve
again, edit or reject); `too_many_doubts` (more than 3 marked passages, or one wording in more than 3
places: change the text); `rules_changed` (the program was
updated: approve again); `internal_article_text` (a passage is copied
from an internal article: say it in other words, or make the article public); `not_a_test_target` (see
`test_targets_only`); `approver_file_unreadable`; `approver_file_from_newer_version` or
`approval_from_newer_version` (a newer version of the program wrote it: update this one, never delete the version);
`approver_may_not:…` (this right is missing: ask one of the persons that the window names); `cannot_give:…` (you do not have it
yourself); `approver_rights_not_confirmed` (see [the rights](#what-an-approver-may-do)); `approver_rights_not_valid` (the entry was
changed by hand, or its key was renewed in another window: start again, and if it stays, tell the technical owner, look
into the audit trail, and use `unregister` and `register`); `nobody_left_with_every_right`, `approver_had_rights_before`,
`approver_file_not_writable`, `audit_trail_not_found` and `audit_trail_not_available` (see [the rights](#what-an-approver-may-do));
`unusual_characters`
(only English letters and common signs are allowed); `in_progress` (another process is sending it; run `check` later);
`reply_store_key_missing_or_damaged` (see section 6); `customer_replies_off` (switch is off); `needs_an_interactive_terminal`.

Exit codes: 0 done, 1 refused or not provably sent, 2 usage, configuration or helpdesk error.

**Unattended runs:** a sent reply (`SENT`, `DELIVERY_FAILED`) is no new message for them. The customer's answer, a message of a colleague
(also with the same text) or a message that crossed the reply still gets its own run and note. This needs a connector
that names the reference of the message (adapter API 2.2) and the **same database** for replies and runs. Otherwise, or
while the outcome is not known, or if a person recorded the outcome with `reply resolve`, a reply causes one more
internal note, and never a loop. A reply does not replace the note: if the message that you answered has no note of the
agent yet, the next unattended run still writes that one note.

## 4. Stop everything

Set `customer_replies_enabled: false` for the tenant. It is read again immediately before each send. Internal notes
keep working. `saf-cli reply cancel --reply-id …` withdraws one reply.

**The approver file** has format version 2 (`"$version": 2`). An older program refuses it. A key that this program does not
know, in an entry or at the top level with a `$` in front, stays when the file is saved, but has no effect. A later format
has a higher version, and this program refuses the whole file. So a further limit for an approver needs a new version; an
older program must not ignore it.

If a passphrase may be known to someone else, let another approver remove your entry with `unregister`, register again, and
replace the sending credential. The other person needs `register_others`. If
your entry is the only one with every right, they need every right (`all`) first: give it with `rights`, or register somebody with
`--may all`. Otherwise the removal is refused (`nobody_left_with_every_right`).

## 5. Test runs without a person

`saf-cli reply test-approve --reply-id …` needs `customer_replies.scripted_approver.enabled: true`, and the adapter
must confirm a test system **and** a recipient on its test allowlist. Everything else is refused. Never enable it in
an installation that handles real customers.

A reply with a marked passage is refused here (`doubtful_wording_needs_a_person`), on a test account too, with one exception below. For runs
against the adapter's emulator only, the script can confirm it:

```yaml
customer_replies:
  scripted_approver:
    enabled: true
    confirm_doubtful_on_emulator: true   # default false; no effect unless the adapter proves the emulator
```

For an unattended test on a test account, `confirm_data_validation_on_test_account: true` (default `false`, owner's decision
of 2026-12-27) lets the script confirm `skips_data_validation` only, and only if a cited public article supports it. While
it is on, a person cannot approve (`unattended_test_only`). Somebody must still look at such a reply.

The result then shows `stages.doubts_confirmed_by: test_script` (`stages` describes the approval that was used to send), and the audit trail `confirmed_by_test_script:<count>`.

It opens no window. `test-approve`, `reject`, `edit`, `status`, `check` and `list` print JSON; refusals go to standard
error as `{"ok": false, "refused": [...]}`. `doubtful` lists the labels of marked passages. `stages` holds `prepared`, `approved`, `approved_by`, `doubts_confirmed_by`, `sent`, `delivery` and
`finished`.

## 6. Data kept

The reply text is stored locally until the reply is settled, cancelled or 4 hours old. Ids and hashes are deleted after
30 days, except for a reply that is `SENDING`, `UNKNOWN` or `AMBIGUOUS`: it stays until you settle it. Expired data is removed at the next start or use, so schedule `saf-cli reply purge` (for example hourly).
Next to the database lies its key file (`saf_replies.sqlite.key`); keep both private and do not back them up together.

If the key file is lost or damaged, the program refuses to open the database: a new key could no longer find a
customer's rows, so an erasure would wrongly report nothing. Restore the key file. If that is impossible, first settle
the open replies by looking at the tickets in the helpdesk, then delete the database (this removes all stored replies).

Erase one customer: `saf-cli gdpr delete-subject … --replies-db saf_replies.sqlite` (first without, then with
`--erasure-copy FILE --confirm`; the file is the second copy of the list of erasures, see section 7 of the
[runbook](runbook.md)). An entry `customer_replies:…` under `errors` means that nothing was erased here:
`reply_unsettled` (settle the reply first), a missing key, or a file that is not a reply store.
**File-name limit:** the command notices a forgotten reply database only if it has the default name
`saf_replies.sqlite` and lies next to `--db`. With another name or folder it says nothing, so always pass `--replies-db`.
Logs and the audit trail hold neither the text nor addresses.
