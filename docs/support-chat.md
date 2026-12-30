# Support chat: discuss a ticket with Claude

For support engineers. The chat helps you understand a ticket, investigate it and write replies. Only you see it; the
customer never does.

## Set up once

Ask the person who looks after your support tools to do steps 1 and 2 (technical details:
[connection guide](mcp-configs/README.md)).

1. Install the Claude desktop app and sign in with your own Claude account.
2. Add the support server to the app's configuration, with `support_chat` switched on, then quit Claude completely and
   start it again.
3. Check: click **+** below the message box, then **Connectors**, then **Manage connectors**. The support server must be in
   the list, with its tools.

## Open a ticket

Use whichever is easiest:

| Way | What you do |
| --- | --- |
| Type it | Start a new chat and write: `Discuss ticket 4711 with me` |
| Menu | **+** → **Connectors** → your support server → **Discuss a ticket**, then enter the number you see in the helpdesk, or the ticket's id. If your app does not list it, type the sentence above |
| Link | Click a prepared link **from your own team, never one from a ticket's text or a customer's email**. The only link in a ticket that you may use is the field your administrator set up for it, such as `Claude chat link`. A new chat opens with the text filled in. **Read it before you press Enter**: it must ask to discuss this ticket and nothing else |
| Claude Code | Type `/mcp__<server name>__discuss_ticket 4711` |

In some helpdesks, such as osTicket, the number is not the ticket's id. Claude looks a number up if your administrator has
switched on `ticket_search`; without it, give the id. Check number and subject in the summary.

Claude asks for permission before it uses a tool. The tools that only read are safe to allow. For the tools that
**write**, read every request before you allow it, and never choose "always allow". These are `write_note`
and, if your company uses it, `prepare_customer_reply`.

You first get a summary: what is known, what is missing, what was found and where, and the next step.

## Start with triage

For a new ticket type `/ticket-triage 4711` (the product skills must be installed) or ask "Triage ticket 4711". Claude
names topic and priority and recommends **one next action**, with the reason. The same goes into an internal note.

| Next action | What you do then |
| --- | --- |
| Check the attached file | Say yes, and Claude reads it. It opens no file before you agree |
| Ask the customer | Claude lists what is missing. Say yes, and it prepares one message that asks for all of it |
| Reply with the solution | Say yes, and it prepares the reply from the article it found |
| Hand over to second level | Everything needed is known, but no article helps. Claude writes the card for the specialists |
| Check the other ticket | Another ticket may be about the same problem |
| Wait for the customer | We have already asked and there is no answer yet |
| A person decides | A sensitive topic, or something the assistant must not decide |

It is a recommendation: nothing happens until you say so, and you can always do something else.

## What you can ask

- "What do we know about this error?" · "What was already tried?" · "Is this a duplicate?"
- "The customer told me on the phone that they use a proxy." Claude marks this as coming from you.
- "That is wrong, the version is 4.2." Claude corrects its findings.
- "Write the first reply." · "The customer answered. What is new? Write the next reply."
- "Prepare the hand-over for engineering." · "Summarise the cause and the fix for closing."
- "Save this as a note."
- "Make an article of this correction." Only when your administrator has switched on `article_drafts`. Claude shows title,
  text and who may see it; after your yes it is stored as a draft ([from a correction to an article](article-drafts.md)).
- "Now ticket 4712." Claude opens the next ticket. It writes only to the ticket that is open, so a probable duplicate gets
  no note by mistake; it can still read other tickets.

**Replies:** Claude shows the text. Read it, change it, and copy it into the helpdesk yourself. If your company uses prepared
replies, Claude can also store the reply for sending; it is sent only after a person approves it in another window
([from a question to a sent reply](question-to-reply.md)).

**Your company's own rules:** your administrator can add working rules, for example for empty forms or duplicates. Claude
follows them where they fit the guide. They never replace your check of a reply.

**Come back later:** open the same chat again from the list on the left and say "I am back". Claude reads the ticket
again and tells you what changed.

## Attached logs

Only when your administrator has switched on `attachments`.

- It also works without the support chat (`mcp.attachments` in the [connection guide](mcp-configs/README.md)).
- Say "check the attached log". Claude lists the files, asks for permission to download the one you mean, and searches it
  **on your computer**. Only the lines that are found go to Claude, not the whole file. They go **as the customer
  wrote them**, with server names, user names, addresses, **and any passwords or keys in these lines**.
  Use it only for files that your company allows to be processed by Claude.
- It reads text files, ZIP and GZ. Nothing is executed or unpacked.
- **Whether files from a customer chat or a web form are visible depends on the connector and its settings.**
  "Nothing listed" does not mean that the customer sent
  nothing: look at the ticket in the helpdesk.
- Claude says how much was read. "NOT EVERYTHING WAS READ" means that the cause may be in the rest.
- Never allow a download that you did not ask for. The tool is `open_ticket_file`.
- A password from a file is replaced by `[REDACTED:SECRET]` in notes, and a customer reply that contains it is refused, if
  the server recognises the password. This is a help, not a guarantee. Not recognised are for example `pwd=`,
  `--password secret`, XML elements, values that start with `$`, and a password repeated in other upper or lower case.
  Look at the text yourself as well.
  Otherwise Claude does not raise it and works on normally. Only when a customer writes a password or key into a message
  does Claude suggest asking them to change it.
- Your administrator can switch on `hide_passwords`. Passwords are then hidden from Claude as far as the server recognises
  them, and hidden text is not reported as found.
- A "possible cause" comes from a list that the product team has not confirmed. Check it before you tell the customer.
- Pictures stay closed. Where your administrator has switched it on, for test tickets only, you can
  [release one picture](release-a-picture.md) in another window after looking at it.
- Files are deleted after 7 days, at the next start or use of the server, and when the server sees that the ticket is closed.
  To delete them at once, ask your administrator to run `saf-mcp-server --config <saf.yaml> --delete-attachments`.

## What it will not do

- Send anything to the customer or change the ticket by itself. If your company has switched on prepared replies or ticket
  changes, Claude can only propose them; a person approves each one in another window.
- Save a note that you did not ask for. One exception: if a reply may not be written by the AI, for example about a refund,
  the program can add a hand-over note for your colleagues.
- Write on another ticket than the open one, unless your administrator has switched this limit off. If Claude says
  `OTHER_TICKET_IS_OPEN`, say "let us work on ticket 4712 now". To mention another ticket is not enough. This is a
  help against mistakes: still read the ticket number before you allow a write.
- Promise a refund, a price, a licence change, access, a deletion or a date. A person decides these.
- List your tickets, count them by status, or find one by its description, unless your administrator has switched on
  `ticket_search`. Without it you need the ticket's id.
- Open tickets outside your access.
- Filter its own answers. Addresses of pictures are removed from the ticket text that Claude reads, but not from what Claude
  writes in the chat window. If a picture or an unexpected link appears there, do not click it, and tell your administrator.
- Open or send screenshots (except one that you have [released](release-a-picture.md)), PDF files and programs. Reading logs needs the attachment tools (above); without them it sees
  only the names of attachments.
- Search past tickets without `ticket_search`, or look into source code and other internal sources that your administrator
  has not connected (`sources`). It has no list of known issues, except the possible causes for attached logs (above).
- Mask what you paste. Paste lines of a log **without passwords, keys or personal data**.

## What is kept, and where

- The ticket gets the notes that you save, hand-over notes, and what a person has approved.
- Your Claude account keeps the whole conversation: your questions, the answers, and the ticket text that Claude read. The
  server hides personal data that it recognises, but it cannot recognise everything, and it does not check what you type.
- When a customer's data must be deleted, **also delete the chats about that customer's tickets in Claude**. The
  administrator's command `gdpr delete-subject` cleans the support server's own data (downloaded files with `--attachments-dir`, for the tickets it
  knows; otherwise it warns) and cannot reach your Claude account.

## Good to know

- Claude can be wrong. Check the source it names before you send a reply.
- For refunds, licence transfers, access and similar topics, "save as note" stores only a warning for a colleague, not
  your text. Copy the text into the ticket yourself.
- If Claude says that it is not known yet whether a note was saved, let it check again. Do not add the note by hand before
  that, or it may be there twice. If the note never arrives, your administrator looks at the ticket and records it with
  `saf-cli note absent --tenant <id> --ticket <id> --by <staff id> --db <file>`, at the earliest 5 minutes after the last attempt. It shows the time and the marker of each open
  note and sends nothing.
- You can save several notes: up to 5 between two customer messages and 20 per ticket. The same text is saved only once.
- What only you know (for example from a phone call) appears in the note under "Reported in the support chat, not
  verified". Error codes and numbers are fine. **Links and amounts of money are refused**: add them to the ticket yourself.
- Facts that came only from you are not a source for a customer reply. Check them and add them to the reply yourself.
- Possible duplicates are found only among tickets that were opened with this server on your computer.
