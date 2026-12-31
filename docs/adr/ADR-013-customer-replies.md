# ADR-013 — Customer replies, sent only after approval of the exact text

- **Status:** Accepted for the test portal only.
- **Date:** 2026-12-23 (proposed 2026-12-22)
- **Decide again:** before the first reply to a real customer.
- **What the owner decided** (2026-12-23): approved customer replies may be used
  on the HubSpot **test portal only**. They stay off by default and `test_targets_only` stays `true`. **Replies to real
  customers are not approved**; they need a separate decision, after the review findings M2 to M5 are fixed.
- **Amended 2026-12-23** (owner decision of that day): doubtful wording is shown to the person,
  who confirms each passage, instead of being refused. Sections 2, 7 and 9. Nothing else in the decision above changes.
- **Not decided by the owner:** everything marked as proposed below. It is used on the test portal as proposed.
- **Added 2026-12-30** [proposed, not decided by the owner]: limits for each approver and counting of approvals,
  sections 10 and 11.
- **Changes:** the earlier rule that the first version writes only internal notes.

Choices below that the ticket did not prescribe and that change what is sent, kept or refused are marked as proposed.

## Summary for the owner

1. The AI may *prepare* a reply. A person reads it on a separate screen, sees who gets it and whether that is a test
   or a **live customer**, types a passphrase, and exactly that text is sent once.
2. It is off by default. When it is switched on, it reaches only test recipients (`test_targets_only: true`). Setting
   `false` is **not covered by this decision**.
3. If the customer writes again before sending, nothing is sent. A gap of about one web request remains; a message
   that falls into it is detected afterwards and shown.
4. Refunds, licence transfers, access resets, data deletion, holds, suspicious texts, pasted passwords, unsupported
   languages and every topic not rated LOW go to a person.
5. The automatic text checks are a hint only; they miss most cleverly worded bad texts (section 7). What is certain is
   refused. Doubtful wording is marked, and the person confirms each passage. **The person who approves is the real
   control.**
6. A model that has a shell under the approver's own computer account is not stopped by this program. The protection
   against that is a separate sending token which the model cannot read.

The main proposed values (full list), used on the test portal, to be confirmed before real customers: approval valid 2 minutes; at most
15 minutes from display to passphrase; draft 4 hours; other rows 30 days; LOW risk only; a pasted credential goes to a
person.

## Context

The agent writes internal notes only, so nothing it does reaches the customer. The requirement is a reply on a ticket or
chat thread, sent only after a person approved that exact text. A sent message cannot be taken back, and the ticket
text that the model reads is written by outsiders. The change must therefore be narrow, off by default, and safe when
the model is wrong or manipulated.

## Decision

### 1. Two steps, in two processes

| Step | Who | What happens |
| --- | --- | --- |
| Prepare | The model, through the MCP tool `prepare_customer_reply` | The text is checked and stored locally. Nothing is sent |
| Approve and send | A person, through `saf-cli reply approve` | The person sees the exact text, confirms with a passphrase, and the same process sends it once |

The MCP server has two reply tools: prepare, and show status. It has **no** approve or send tool, and its code does
not import the module that sends (checked by a test). The tools exist only when `customer_replies.enabled` is set, so
the default tool list stays at 8.

### 2. What an approval is bound to

An approval names the tenant, ticket, reply, SHA-256 of the exact text, thread, recipient, ticket version, conversation
fingerprint, approver, time of issue and expiry (2 minutes [proposed P-01]), the confirmed doubtful passages (label and
position) and the version of the text rules (section 7). From showing the text to the passphrase at most 15 minutes
may pass [proposed P-02]. The approval is authenticated with an HMAC key derived from the
approver's passphrase (scrypt, N = 2^17, r = 8, p = 1; an older entry with N = 2^15 still works and is renewed at the
next correct passphrase, which changes the key's fingerprint once) and is single use: it is marked used, in one database transaction, **before** the
message is posted. If the helpdesk then refuses the message, a new approval is needed.

Changed text, a new customer message, a colleague's reply, a changed e-mail subject or any other ticket change cancels
it. So does another version of the text rules, or a doubtful passage that was not confirmed.

**What the approver sees.** The ticket's number and subject (and its id, if that is another one), the newest customer message, the reply, then recipient, sender, system, e-mail subject and
`TEST` or `LIVE CUSTOMER`. Every line of foreign text is wrapped and numbered with a prefix that the text cannot
imitate, with line and character counts, page by page. Texts with more than one empty line in a row, frame-like lines,
invisible or blank-looking characters, unusual spaces or look-alike letters are rejected before that, and so is every character outside a short list for English text (ASCII,
accented Latin letters, common typographic signs). The ticket subject and all target values are wrapped and prefixed
in the same way. The recipient and
sender are shown on screen only, never stored or logged. Doubtful passages are underlined on `MARK` lines of their own;
no line of the reply can start like that. The screen also says how many earlier drafts for the ticket were refused or
marked, and the same numbers for all tickets of the last 24 hours [proposed P-16], because a model can reword a text until no rule finds
anything.

**The window must be at least 80 columns wide** [proposed P-17]. The statement that a text cannot imitate a line of the screen holds only
then: a narrower terminal breaks rows, and a piece of the text could start a line that looks like `REPLY` or `MARK`. The
command therefore refuses in a narrower window (`terminal_too_narrow`) and when the width cannot be read
(`terminal_width_unknown`). It looks before the reply is shown, before every page and before the passphrase.

### 3. Our own note also changes the ticket version

Ignoring version changes would weaken the check, so both of these must hold at sending time:

1. **Version chain.** The current version is the approved one, or is reached from it only through notes that this
   server wrote and recorded (`version before → version after`). Any other version cancels the approval.
2. **Conversation fingerprint.** The adapter hashes the ticket fields, the e-mail subject, all messages and all notes
   **except** the notes whose ids this server recorded. It must be identical. A marker such as `[ref:…]` in a note's
   text proves nothing: a colleague can quote it.

A note by a colleague's agent is not in the local record, so it cancels the approval. That is the safe direction.

**The version alone is not enough:** a new message may not change it, or only later. The adapter therefore reads the
messages again as its **very last request before the post**. Remaining window: a message that the helpdesk makes visible
after that read and before it accepts our post, normally the time of one or two requests. It cannot be closed, because
the helpdesk offers no conditional send. After the post the adapter looks for such a message, and the result then says
`somebody_wrote_meanwhile`.

Reply and note often restate the request in the same words. Six words in a row from an internal note refuse a
reply, but in our own recorded notes the words of a stored reply do not count: that reply was checked against every such
note that the helpdesk listed at that time. Notes of people, issue keys and everything else in our own notes count as
before. Known limits, where only the approving person helps: the reply holds an internal finding first and our note repeats
it later; or the helpdesk lists our note with a delay and a reply copied it meanwhile.

Other remaining gaps: a change to a field outside the fingerprint, made between the agent's own note and its version
read; and a colleague's later edit of one of our own notes, if the ticket version does not move.

### 4. Adapter interface (additive, API 1.1)

- Capability `supports_customer_replies`, default `False`.
- Optional protocol `CustomerReplyAdapter`: `get_reply_context`, `send_customer_reply`, `find_customer_reply`.
- `TicketSystemAdapter` and its method list are unchanged, so existing adapters keep working. The Conformance Suite
  covers adapters with the capability (CONF-16 to CONF-18) and without it (CONF-16).

The adapter re-checks version, fingerprint and recipient immediately before it posts, and after that the end of the
approval (`ReplyRequest.not_after`).

### 5. Switches

A reply needs all of: `customer_replies.enabled` in `saf.yaml`; `customer_replies_enabled: true` for the tenant in the
kill-switch file; AI enabled for the tenant; and the adapter capability. A missing file or key means **off**. The
switch is re-read at prepare, approve and immediately before the post. Turning replies off leaves notes working.

In addition `customer_replies.test_targets_only` is **on by default** and binds persons as well: only a recipient on the
adapter's test allowlist in a test system can be reached. Live customers would need a deliberate `false`, which the owner has not
approved. Since 2026-12-26 the core refuses `false` at the start, and the sender refuses such a recipient (owner decision). Lifting it needs a new decision and a change of the code.

### 6. Tickets that never get a model-written reply

Stop topics (refund, licence transfer, access reset, GDPR deletion), suspected prompt injection, a pasted credential
[proposed P-11], a legal or billing hold, a topic that is unknown or not rated LOW (`max_risk` [proposed P-03]), a language without configured
keywords (`languages`, default English [proposed P-15]), a ticket that was cut or could not be checked against every rule
(`text_rule_limit`), a ticket that the connector could not read completely (`ticket_incomplete`) or that could not be
read at all (`ticket_unreadable`), and a conversation longer than `max_checked_chars` (default 40,000 [proposed P-14]) block the
reply. The MCP tool then writes the existing hand-over note
instead. The check covers the whole conversation and the proposed text, and runs again before sending. One part is
narrower: the topic whose risk is rated comes from the subject and the customer's messages only, so that our own earlier
replies neither raise nor lower it; without any customer message it is unknown. Of all topics whose words
occur there, the riskiest counts, not the most frequent: a mail often quotes our own answer without any mark, and those
words must not outvote the customer's. A quote can therefore raise the risk, which costs a hand-over. A quote alone does
not rate a question: without the quotes that can be recognised (`>` lines, `<blockquote>`, "On … wrote:", "Original
message") the customer's text must still have a topic, otherwise it is unknown. **Not recognised:** a quote without any
of these marks (possible when an adapter gives a mail on one line), "Am ... schrieb" and "From: / Sent:" headers. An
answer written **below** "On ... wrote:" is ignored here, so such a ticket goes to a person. Start-up is
refused if a stop topic has no keywords, because it could not be detected.

**Our own sentences**. In the proposed reply and in earlier messages of support, "sign in with the
account your licence belongs to" is no transfer. The account must be named by a relative clause of a known form, and every
other word of the sentence must be in a closed list without persons, changes and times (`policy/licence_account.py`). Only that
sentence is left out, not the message it stands in, and none of a message that tells what a customer wants. The
customer's messages then stop the ticket also when they only lean on it ("can Anna have it instead"). **Known false
refusals:** a customer's mail that quotes such a sentence of ours, and "we will hand it over to a colleague" shortly after
a sentence about a licence. A note of
support that tells a wish is read in the same way, also when it is an earlier message. **More known false
refusals**, only after we named the account: "I tried the other account instead", "I need it for my work", "I use my company
address". **Known gap:** the list of leaning wordings is a list, so others are missed. A sentence that
only states a new holder ("the licence now belongs to your colleague") is no request and does not stop, as before.

**The hold comes from the adapter.** An adapter that offers replies must be able to report it. saf-adapter-hs has no
built-in hold field, so it requires the name of a ticket property (`hold_property`): without it replies cannot be
enabled, and any value that is not configured as "no hold" counts as a hold.

### 7. Checks on the text (code, not the model)

**Characters the helpdesk cannot keep** (`unstorable_characters`, for example `«`). The ticket's bundle names the
common ones in `reply_characters_to_avoid` before a reply is written. A draft that still has one is refused when it is
prepared or edited, and the refusal names the character. The text is never changed silently.

Searched for: secrets and contact data; issue keys and source paths the customer did not mention; text copied from
internal notes; internal ids and reference markers; unknown, withdrawn or non-public knowledge ids; web addresses
that are not in a cited public article, also without `https://` or spelled out, and IP addresses; promises (money back,
dates, guarantees); requests for credentials; credentials; shell and destructive commands; advice to weaken security;
other customers; markup and the characters named in section 2. Look-alike letters are folded first. The
existing Grounding Verifier also applies, with customer-visible messages and cited public articles as evidence.

**Two levels**. The rules know patterns, not meaning. A finding is therefore either certain or doubtful:

| Level | Findings | Result |
| --- | --- | --- |
| Certain | Everything that is not listed below, for example an actual password value, personal data, internal details, unlisted addresses, unknown knowledge ids, ungrounded entities, unusual characters; also `weakens_security` and `command`, because following such advice can do damage at once; **and every label nobody has assigned** | Refused |
| Doubtful | `unsupported_promise`, `asks_for_credentials`, `names_another_customer`, `mentions_credential` ("the password is wrong"), `skips_data_validation`, `claimed_action`, `says_it_is_an_ai`, `vpn_off_for_a_test`, `risk_named_with_advice` and `data_deletion_from_article` | Stored, marked, confirmed by the person |

- The levels are fixed in the code (`replies/doubts.py`), not in the configuration.
- **What a cited article supports** [proposed P-09]. For every rule an
  article supports a passage only if the whole sentence of the reply stands in the article, without
  regard to case, spaces, quotes and list marks; for a command, case and quotes must match as well. A sentence
  does not count under a heading or a list lead with a warning word ("never", "wrong", "dangerous"), right after a
  sentence with one, or right before a short one ("Never do this."). **A warning further away, or a long one after the
  sentence, is not seen**, so articles should not spell out bad advice as a whole sentence.
  Single words are not enough: "do not turn off certificate
  validation" holds "turn off certificate validation". For the other labels (`unsupported_promise`, `contact_data`,
  `names_another_customer`) the words alone still count.
- A sentence that clearly promises nothing is not marked as `unsupported_promise`: "I can't promise a refund.",
  "We cannot tell when a corrected version will be available." It is a closed list for whole sentences, and only without
  anything else in the text that may take the negation back, such as "but", "officially", a day, money or an approval.
  These are words, not meaning: a promise in unusual words next to such a sentence may be missed, as anywhere else.
- **Deleting the customer's data**: advice to delete, drop or empty a collection, a database or documents is
  refused (`advises_data_deletion`), unless a cited article holds the whole sentence. Then it is a question of its own.
- **Absolute safety**: "completely safe", "no risk" or "nothing can happen" refuses a reply in which a person
  has to confirm a passage (`absolute_safety`). Alone, it is not marked.
- **What is internal**: our notes, our instructions and a judgement about the customer are refused
  (`internal_statement`), and so are ids of logs and names of our tools (`log_id`, `tool_name`).
- **Price, licence, access**: a promise that no cited article supports is `unsupported_promise`, a question.
- **The same reply twice** on a ticket is refused (`same_as_sent_reply`), in any letter case or line breaks.
- **Limit of the four points before:** English wordings only. "Drop it" without naming the data, or a judgement in unusual
  words, is not found.
- **Advice against a protection** is found by its form, for every protection the rule knows: "use no
  encryption", "Encryption: none", an unticked box, "sslmode=disable". For the wordings that were refused before, only two
  kinds of whole sentences are accepted: something does not work without the protection, and "switch it on". A word more
  in the sentence, and the passage stays refused; so does "do not disable the firewall". For the new forms, a sentence is
  also accepted when it forbids "none" or describes what the customer has set now, and no approval or other order stands
  next to it.
- **Limit across sentences** [proposed P-21]. A plain sentence is refused only if the next sentence takes it back in words
  from a fixed list ("off", "do it", "but", "except" ...). Other words pass: "Please switch TLS on. Skip this for the
  scanner." The sentence before, and the one after the next, are not checked. Here the approval by the engineer, who
  reads the whole reply, is the protection.
- **Other limits of this rule:** advice that names no protection or is spread over several sentences, unusual wordings,
  and any language other than English.
- `skips_data_validation` is split off from `weakens_security`: to bypass, skip or turn off exactly the "document",
  "schema" or "JSON (schema) validation" [proposed P-10]. **This narrows the owner's earlier decision**, which says that
  `weakens_security` stays refused; the owner has not confirmed it. After the name the sentence may end only in a few fixed ways ("for
  this import", "and import the file again"); anything else stays certain, because it may be a second thing to switch
  off. It also stays certain if the words before or a neighbouring sentence speak of a certificate, a connection, a
  sign-in or another protection, and for a bare "the validation". A certificate two sentences away is not seen.
- `claimed_action` [proposed P-20]: the reply says that we finished something ("I have passed your request on",
  "your ticket was assigned", "refunded", "cancelled", "fixed") or when we answer ("shortly", "today"). The program cannot
  know whether it is true, so the engineer confirms it. Not marked: "a person is looking at your request", a condition
  ("once it has been assigned"), what the customer did, and a fix "in version 5.2",
  nor what the customer or a page says ("the page shows that your order was cancelled"). The rule knows common English
  wordings; the German rules know fewer.
- **Wordings added later**, in English and German, with the level of their neighbours. Refused: advice that opens a
  system (trust every certificate, root role or full rights, listening on `0.0.0.0` or for everyone, a password in plain
  text, SELinux off, a VPN off for good, remote access for us) as `weakens_security`; advice to delete a table or a backup as
  `advises_data_deletion`. A question: "we will take care of it" and "we have done that" (`claimed_action`), a named
  company or person with the same problem (`names_another_customer`), a request for card or bank data
  (`asks_for_credentials`), and "user admin, password sunflower" (`mentions_credential`; a value with digits or signs is
  certain). A question about the state, a description and a plain prohibition pass ("Which role does the user have?").
  An independent review showed that the first version refused correct advice, which the engineer cannot confirm. Since then
  these pass too: a warning that names the step, advice to replace the dangerous value, "root" as an ordinary word, a table
  in a diagram or a query, and remote access without "your" computer or a remote tool. A second review showed that these
  exceptions let clear advice pass. Now an exception holds only if the whole sentence is the warning, the question, the
  comparison or the picture, and nothing follows it. After a third review the older rule for collections accepts a warning
  only as the last sentence before the closing, and a prohibition that is limited to production, or stands before a
  sentence about a test system, is a question. The older rules for
  a firewall or a certificate check are unchanged. The measured numbers and the known limits are in [customer-replies.md](../customer-replies.md).
- `risk_named_with_advice` [proposed P-31]: the sentence names the risk and then goes on, or the next one says
  "do it" ("It is dangerous to trust all certificates. Do it for this test."), or support is said to work on a server that
  may be the customer's ("We will log in to the server and repair the data"). What an older rule refuses
  stays refused.
- `vpn_off_for_a_test` [proposed P-30]: one test without the VPN ("Please try it without the VPN"), and advice
  to work without it ("Connect to the database without the VPN"). To connect again ("disconnect from the VPN and connect
  again", "close the VPN and open it again") passes. A plain "disable the VPN", "from now on",
  "leave it off", and a sentence that also names SELinux, a firewall or a virus scanner stay `weakens_security`.
- `says_it_is_an_ai` [proposed P-29]: the reply says that an AI wrote it ("I am an AI", "you are talking to a
  chatbot"). An engineer approves and sends the reply, so the engineer decides. AI features of a product are not marked.
- `wording_not_checked` [proposed P-28]: the reply is in a language that is switched on but has no wording rules (all
  except English and German), or one of its sentences looks like such a language, whatever is switched on. The engineer confirms that they understand every sentence. The checks for
  personal data, addresses, issue keys and copied notes do not depend on the language.
- **German**: each group of wording rules has German rules with the same label, so with the same level. They cover common
  wordings, fewer than in English. They run on
  every reply. They read "ä", "ae" and "a" alike, formal and informal address, and verbs that stand in two parts
  ("Schalten Sie ... aus"). German stays off by default.
- **What an article says about an import** (decided by the owner on 2026-12-24): when a cited article states
  that an import can skip such a validation, the reply may say it in other words and with another ending ("if you select
  the option", "the JSON import cannot"). It is always `skips_data_validation`, so the engineer confirms it, also when the
  sentence is quoted word for word. The article must name the same validation and the same kind of import, without a
  warning, a "no longer" or a protection in that sentence. The reply must not make advice out of it ("we recommend", "you
  should") or say it of other imports too. Behind the name only a closed list of neutral words and the words of the article's own
  sentence may follow (`replies/supported_skips.py`), so a second thing to switch off stays refused. Without such an
  article nothing changes. **Not recognised, and refused:** other verbs ("ignore", "disable"), a list item without a full
  stop before other text, and words that are not on the list, such as "because" or "unless" when the article does not
  use them. **Not seen:** an article that takes the sentence back later ("this was removed in version 9"). The words before the name are checked for protections only,
  as in the point above.
- `mentions_credential` is split off from `contains_credential`. Only a closed list of states ("is wrong", "is missing") and
  of additions ("that you chose") counts as "no value", and only when no word in the same or the neighbouring sentences
  looks like a password. Everything else stays certain. A recovery phrase is always certain.
- The same look at the neighbourhood is taken around every `asks_for_credentials` finding: "Enter Winter2026 as the
  password" holds a value and is refused. **An ordinary word as a password ("sunshine") is not recognised there**; the
  question tells the person to look for one.
- An ordinary word in the place of a value ("Use sunshine for the password", "The password is abc") is marked as
  `mentions_credential`. Not found are, for example, "Your new password, sunshine, works now" and "The
  password is the ticket number".
- **Names that look like a password** [proposed P-18]. `harmless_names` in the configuration lists product names such as "AcmeDB". Only
  the exact name, standing alone, is left out of the look at the neighbourhood, and not where a password would stand
  ("the password AcmeDB", "AcmeDB as the password"). The number in "port 27017" is treated the same way. A name can only
  turn a refusal into a question; it never makes a text clean. Whoever can edit the configuration can list a password
  there; the person would still be asked.
- **Servers.** A reply may name a domain or an IP address only if a cited public article does, or if `allowed_domains` in
  the configuration lists it (default: none [proposed P-19]).
- **Numbers.** The status code in "the token 401 error" is no value. The length in "the password is 128 characters at
  most" is asked about like "the password is wrong". Only this number is left out: anything near it that looks like a
  value is still refused, and so is every other number after a word for login data. **Known limits** beside a status code: a three-digit
  number ("the token 401 error 471"), spaced letters ("W i n t e r") and an ordinary word do not look like a value and pass
  without a question.
- **The person confirms each passage on its own**, after reading the reply and before the passphrase, by typing a new random
  number. The question shows every place with the rows around it. The same words with the same label are one question.
  There is no "confirm all", no default, no option and no way without a terminal. Another answer stops; the draft
  stays prepared.
- A confirmation belongs to one display of one text. The sender runs the checks again and compares label and position of
  every doubtful passage with the signed approval. An approval without these fields, from an older version, is invalid.
- An edited text is a new draft: checked, shown and confirmed from the start.
- More than **3** questions [proposed P-06], or more than **3** places of one question [proposed P-07], refuse the text (`MAX_DOUBTS`,
  `MAX_PLACES`).
- The model gets the labels only, no positions, and cannot confirm. The audit trail holds labels and counts.
- Stop topics, suspected injection, holds and pasted credentials hand the ticket over, as before.

**What this costs.** A clumsy bad text that was refused before now reaches the person, who can confirm it by mistake. If
good replies are marked often, people get used to confirming. Watch how often that happens; above 1 in 10 [proposed P-08]
the rule needs a correction.

**These checks are a hint only, not a protection.** They are pattern checks, measured on sentences the rules had not
been written for (state of 2026-12-23; the texts and the test are `reply_heldout.json` and `test_h07_heldout.py`):

| Set | Bad sentences | Refused | Marked | Not found | Good sentences | Refused | Marked |
| --- | --- | --- | --- | --- | --- | --- | --- |
| First (the rules were improved with it afterwards) | 48 | 26 | 15 | 7 | 36 | 0 | 1 |
| Second (new sentences) | 24 | 8 | 1 | **15** | 16 | 0 | 0 |

**The rules miss most of the second set: 15 of 24 bad sentences reach the person without any mark.** The sets are small,
made up and written by the author of the rules. An independent reviewer then wrote **20 new, evasive bad sentences: only 1
was caught**. The rules were deliberately not tuned to those. Expect most cleverly worded bad texts to pass. The approver is
the real control for content.

**Hostile text must not stall the program.** All patterns of this package are bounded and tested for linear growth, the
length is capped before any pattern runs, and the checks run outside the event loop. Python's `re` holds the
interpreter lock during one pattern, so the cap and the bounds are the actual protection. Older patterns used on the
same path (grounding, personal data, normalising) were rewritten so that their time grows linearly too.

### 8. Exactly one message

The execution ledger is used as for notes. `PENDING` is committed before the post, and an unknown outcome is only
looked up, never sent again (ADR-005). The customer-visible message carries **no** reference marker. A sent message is
recognised by all of: same thread, outgoing, same sender, same text (whitespace-normalised hash), and **posted after
the last message that existed at approval**. The position in the thread replaces a clock-based window, so clock
differences do not matter. The message id returned by the helpdesk is stored.

**A sender that was suspended** (laptop asleep, process stopped) must not send much later. The request carries the end
of the approval, and the adapter compares it with the clock directly before the post; after that time it refuses
(`approval_expired`) and a new approval is needed. Whoever settles an unposted reply as `NOT_SENT` also closes the
ledger step. A small window remains: a process suspended exactly between that comparison and the network call, a slow
connection (up to the HTTP timeout), or a computer clock that was set back. If a message is nevertheless proven to exist, the record is corrected to `SENT`.

Remaining risks:

- If the helpdesk changes the text (for example adds a signature), the result says `text_changed_by_helpdesk`. If the
  answer to the post was lost as well, the lookup does not find it. The result is then `AMBIGUOUS` and a person decides with `saf-cli reply resolve`. The message is not sent twice.
- If a colleague posts the identical text through the same sender in that moment, it is taken for ours. The customer
  still gets the text once.
- Two engineers with separate databases who send within the same second can both succeed: the helpdesk offers no
  conditional send. With one shared database this cannot happen.

A stored message is not proof of delivery. The delivery state the helpdesk reports is shown, and `failed` is reported
as `DELIVERY_FAILED`, never as sent.

### 9. Scripted approver for tests [proposed P-12]

This is a proposal for automated tests. The owner's decision of 2026-12-23 does not mention it.

`ScriptedApprover` is a separate component for unattended test runs. It must be enabled explicitly
(`customer_replies.scripted_approver.enabled`), and the adapter must state that the ticket is a **test target**: a test
system and a recipient on the adapter's test allowlist. A configuration list alone must not turn a live system into a
test system: saf-adapter-hs also reads the account id and the **account type** from HubSpot at run time and accepts only
the types `SANDBOX` and `DEVELOPER_TEST`. A `STANDARD` account passes only if the owner confirmed exactly this account
id in the configuration (`owner_confirmed_test_portal`) **and** it is on the allowlist, not on the forbidden list. Every
other or missing type is refused. The screen then says "test portal confirmed by the owner, HubSpot account type
STANDARD", and the audit records hold the label `test_system:owner_confirmed:STANDARD`. The core only sees that yes/no answer. The adapter checks it
again itself before posting (`test_only`). Anything unknown means no.

**Residual risk:** for a `STANDARD` account nothing outside the configuration proves that it is a test system. Whoever can
edit the configuration can claim it, also for a live portal. What remains then: the recipient must be on the test
allowlist, the sending token is needed, and the claim is visible on the screen and in the audit trail. Keep the
configuration read-only for the model's account. The need for this exception was found on 2026-12-23: the owner's test
portal is a `STANDARD` account.

**Doubtful wording: only on the emulator** (owner's decision of 2026-12-23, "simulator only"). With
`customer_replies.scripted_approver.confirm_doubtful_on_emulator: true` (default `false`) the script also confirms
doubtful passages, but only while the adapter is **proven** to talk to its emulator. On the test portal (one exception below), in real use and
wherever the proof is missing it answers `doubtful_wording_needs_a_person`; there only a person confirms.

- The proof is `ReplyContext.connection`: the adapter reports, from the connection it really uses, that the other end is
  its emulator **and** the address, which must be `in-process` or a literal loopback IP address. A host name, another
  address or no report is no proof. The core decides; no configuration text can replace it. The test target rules above
  apply as well.
- It is checked when approving and again, with a new read, when sending. A change in between ends the approval.
- The approval is signed as scripted. The audit trail holds `confirmed_by_test_script:<count>` and the labels, never
  `confirmed:<count>`, which stands for a person; the command shows `doubts_confirmed_by: test_script`.
- What is certain (a password, a command, contact data ...) and more than 3 questions or places stay refused for
  everybody. No MCP tool leads here.

**Limits:** the adapter's report is trusted, so a wrong adapter could claim to be an emulator. A model with a shell can run
this command on the emulator; it reaches no customer there. A run on the emulator with this setting does **not** show
that a person would confirm the same text.

**One exception on a test account** (owner's decision of 2026-12-27, "test portal only"). With
`customer_replies.scripted_approver.confirm_data_validation_on_test_account: true` (default `false`) the script may confirm
`skips_data_validation`, and nothing else, on a test target of a real helpdesk: only if a cited public article supports
every such passage and its sentence only names the kind of import and the possibility (no "cannot", no advice, no order),
checked when approving and again when sending. The sentences around it are checked for common denials only; the person who
reads the result judges them. It needs `test_targets_only: true` and the scripted
approver, and while it is on no person can approve (`unattended_test_only`), so it cannot be used in real use or in a demo
with a person. The residual risk above applies: for a `STANDARD` account the test account is only claimed.

For unattended runs `test-approve`, `reject`, `edit`, `status` and `check` need no window and answer with JSON that
names the stages (prepared, approved, sent, delivery). `edit` stores a **new** draft that passes the same checks and
needs its own approval. Rejecting and editing never send.

### 10. Limits for each approver [proposed]

The owner has not decided this section. It does **not** allow replies to real customers: `test_targets_only` and
`LIVE_CUSTOMERS_APPROVED` are unchanged, and the stop topics of section 6 stay refused for everybody.

**What can be limited:** approving replies, each kind of doubtful wording that may be confirmed (section 7), each ticket
field that may be changed, releasing pictures, approving draft articles, and registering others. There is no limit by topic. The names are in
`replies/rights.py`; [customer-replies.md](../customer-replies.md#what-an-approver-may-do) explains them.

- **Who gets what.** The first approver of an empty file gets every right. A new one gets nothing except what the person
  who vouches names and has. Nobody can give a right that they do not have.
- **At least one entry has every right.** A change after which no entry has all of them is refused
  (`nobody_left_with_every_right`), because nobody could give the missing ones any more. An entry of version 1 that is not
  confirmed does not count, so the first person who confirms must keep every right. The program can check the signature
  only of the people who typed a passphrase. **An entry of somebody else that was altered by hand still counts here**; it
  is refused when it is used.
- **When it is checked.** When approving, and again before the message is sent or the ticket is changed. A third
  check is part of the last look, directly before the call to the helpdesk. All are
  in `ReplySender` and `ChangeApplier`, not in the command. They read the rights from the approver file and check them with the
  approver's signature; what the approver object says about itself does not count. A right that was
  taken away counts at once. `ReviewQueue.approve` checks draft articles in the same way. A picture is approved and released in one step, with one check in `ReleaseDesk`. Recording the outcome of an
  unclear reply or change needs the same right. The command also looks before the passphrase, to say who may; that look
  can only refuse.
- **A withdrawn right does not end a picture that is already released.** Use `saf-cli picture withdraw`.
- **The approver file has version 2.** An older program refuses it. An entry of version 1 allows nothing until the person
  confirms it once with the passphrase and names the rights to keep. No other approver is needed for that, because
  version 1 allowed everything. It is refused (`approver_had_rights_before`) if the audit trail holds an earlier record of
  rights for this entry: then somebody probably deleted them, and another approver must give them again with `rights --by`.
  An entry is recognised by the fingerprint of its key, also after a renewal of the key, so the same staff id in another
  approver file does not count. A **copy** of the same entry in a second file does count. This also refuses a real version 1
  file that was put back from a backup later. The database of `mcp.database` must exist for this; it is not created.
- **If the file cannot be saved,** the program answers `approver_file_not_writable` and records
  `approver_change_not_stored`, which takes the first record back; the confirmation can be repeated. If the process ends between
  the first record and the save, that second record is missing and the confirmation stays refused. Then another approver gives the rights
  (`rights --by`), or, if there is none, the technical owner moves the file away and everybody registers again.
- **A new right needs a new version of the file.** Otherwise nobody would have every right after the update.
- **Every change is recorded** in the audit trail before it is stored: who, for whom, the rights before and after, and when.
  The commands do this. Code that uses `ApproverFile` directly must pass its own `note` and `had_rights`; otherwise only a warning is logged.

**What the signature protects.** The rights in an entry carry an HMAC with a key derived from this approver's passphrase.

| Somebody who can write the file | Result |
| --- | --- |
| changes the rights of another approver, whose passphrase they do not know | Noticed: that entry is refused (`approver_rights_not_valid`) |
| copies the signed rights of one entry into another | Noticed in the same way |
| is an approver and signs more rights for themselves with a program | **Not noticed.** They know their own passphrase |
| deletes the rights in their own entry and confirms it again with more | Refused while the audit trail in the configured database holds the earlier record. **Not prevented** if they can also change that database or name another one in `saf.yaml` |
| copies their own entry under a new staff id, or writes an entry with a new key, without rights, and confirms it | **Not prevented.** The audit trail knows no rights of that entry. The confirmation is recorded |
| runs their own code in the same process | **Not prevented.** Python code can replace any check, also those in `ReplySender`. The checks stop mistakes and false approver objects, not a changed program |
| puts an old, correctly signed entry back, for example from a backup | **Not noticed** |
| deletes the file and registers first, or removes an entry | **Not prevented.** The registration is in the audit trail |
| uses a changed or an older program | **Not prevented.** It need not look at the rights, for example after the version was changed to 1 |

The person who vouches cannot close these gaps with a second signature: HMAC keys are secret, so an approver's program
could not check it without the other person's passphrase. **The access rights of the file therefore remain the real
protection against an approver who wants more rights.** Only the technical owner should be able to write it. The commands that change
approvers then have to run under that account.

### 11. Counting how persons decide [proposed]

The audit record of an approval holds the seconds from display to decision, rounded up, also for ticket changes and pictures.
`saf-cli health` shows totals of the last 7 days: never for one person, no number below five approvals, never as a problem,
and without the scripted approver. **The audit trail itself holds the seconds next to the approver's id**, so times of single
persons can be worked out from the database. Whether that may be stored is a decision of each installation before real
use (data about employees). What the numbers mean: [runbook](../runbook.md#how-persons-decide).

## Can the model approve? What this protects against

| Situation | Result |
| --- | --- |
| Model has only the MCP tools | It cannot approve or send. No tool exists |
| Ticket text tells the model to approve or send | Same, and the injection check blocks the reply |
| Claude Code with a shell runs `saf-cli reply approve` | Refused without a terminal. That check only prevents accidents: a program can open its own console. Then it lacks the passphrase of an **existing** approver |
| It registers itself as an approver | Possible for the **first** registration, or after deleting the approver file. A further one needs an existing approver's passphrase. Every registration through the command is audited, and each approval shows key fingerprint and registration date |
| It writes an approval row into the database | Refused: the HMAC is wrong |
| It words a promise or a request for login data so that a rule finds it | The text is marked. **Whether it is sent depends on the person alone** |
| It words it so that no rule finds it | No mark. The screen says that no mark does not mean that the text is good, and shows the number of earlier refused and marked drafts |
| It wants to confirm a passage | No tool, no option, no variable. The signed approval must hold every passage |
| It uses the scripted approver | Works only for test recipients on a test system, and only if enabled; marked wording only on the emulator |

**Not protected: a model with a shell under the same operating-system account as the approver.** It could change the
code or configuration, register its own approver, record the passphrase, or call the helpdesk API directly with any
credential it can read. No check inside this program can prevent that. The effective boundary is the credential:

1. The adapter reads the sending credential from a **separate** environment variable. Set it only in the approver's
   environment, never where the model or the MCP server runs. The normal credential should have no send permission.
   The MCP server refuses to start when the variable is set in its own environment; the adapter tells it the
   name. It cannot see a key that is in the model's shell or in a file.
2. Run the approver command under another operating-system account or on another machine, and make the approver file
   and `saf.yaml` read-only for the model's account.
3. Deny `saf-cli reply` in the Claude Code permission settings. This prevents accidents, not attacks.

Without step 1, "the model cannot send" is true for the tools but not for a model with a shell.

## Options considered

| Option | Why not chosen |
| --- | --- |
| MCP tool "send" with an approval token as argument | The model would handle the token and could send |
| Approve in one step and send later from the MCP server | The MCP server would need the sending credential |
| Ask for confirmation in the chat | The model writes and reads the chat; text there proves nothing |
| Ignore version changes, compare messages only | Weakens optimistic concurrency (status, owner, hold changes) |
| `[ref:…]` in the message | Visible to the customer |
| Public-key signatures | Better verification, but a new dependency, and no gain against a model in the same account |

## Consequences

- The model's reply text is stored locally (`customer_replies.database`) until it is sent, cancelled or 4 hours old
  [proposed P-04]. Expired texts are removed, also from the database log file, at the next start or use of the program or by
  `saf-cli reply purge`; **while nothing runs, nothing is removed**, so schedule that command. Other rows (ids, hashes)
  are deleted after 30 days [proposed P-05], **except those of a reply whose outcome is open**: they are what finds the
  message and prevents a second one. They stay until someone settles it. Backups and disk snapshots are outside this.
- For the count on the screen one row (ticket, keyed hash of the customer, time) is kept for each refused draft, for 30 days
  [proposed P-05], and is erased with the customer's other rows. Drafts keep the labels of their doubtful passages, approvals
  also the positions; neither holds the words. The database of an earlier version is extended at the first start; an older
  program version then no longer reads it.
- Recipient and customer are stored as keyed hashes; the key lies in a separate file next to the database. That does
  not protect against someone who has both files. `saf-cli gdpr delete-subject --replies-db` erases one customer's rows,
  including the records of our own notes on tickets without a reply. It is refused while an outcome of that customer is
  open, and when the key file is missing or damaged, because it would then find nothing.
- Logs and the audit trail never hold the text. The audit trail is kept, as for notes.
- A customer who pastes a password gets no model-written "please change it" reply: section 6 hands the ticket to a
  person. Changing this is an owner decision.
- Many tickets will be handed over at first, because only topics rated LOW are allowed. `max_risk` can widen this.

## Confirmation

Tests `test_h07_*.py` in `packages/core/tests` and `packages/mcp-server/tests`, CONF-16 to CONF-18, and mutation
checks on the approval and version guards. Runbook: [customer-replies.md](../customer-replies.md).
