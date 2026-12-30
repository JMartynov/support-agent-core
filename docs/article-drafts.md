# From a correction to an article

**Off by default.** When it is on, an engineer who corrects Claude in the chat can turn the correction into a draft article.
The search does not find it until a person has approved it in a terminal window of their own.

**Status:** tested with the fake adapter. Not tested: a real model and a real helpdesk.

## Switch it on

1. In `saf.yaml`:

   ```yaml
   article_drafts:
     enabled: true
     # approver_file: saf_approvers.json   (default: the file of customer_replies)
   ```

2. An approver, once: `saf-cli kb register --approver <staff id> --config <saf.yaml>`.
   The first approver has every right. Everybody else needs the
   [right](customer-replies.md#what-an-approver-may-do) `approve_articles`, also those who approve customer replies
   already: `saf-cli kb register --approver <staff id> --by <approver> --may approve_articles --config <saf.yaml>`, or
   `saf-cli kb rights` with the same options for somebody who is registered. `rights` replaces the whole list.
3. `mcp.acl_scopes` must name at least one scope if tickets have none.

## Use it

1. Say what is right and ask for it: "The port is 8443, not 443. Make an article of this."
2. Claude shows title, text, scope and language. Read them. Nothing is stored before you agree.
3. An approver runs in their own terminal:

   ```bash
   saf-cli kb approve --id <draft id> --approver <staff id> --reviewer <role> --effective-from <date>T00:00:00Z --config <saf.yaml>
   ```

   The screen shows the whole text, who will see it, language, dates, product version and the file for tests. The passphrase approves it, nothing stops it.
4. From then on `search_knowledge` finds it.

Refuse a draft with `saf-cli kb reject`, withdraw an article with `saf-cli kb deprecate`. Both only take something away, so
they need no passphrase.

## What the approver has to look for

- **Is it right?** It comes from a chat, and nobody has checked it. It can also hold a hidden instruction.
- **Names of people and companies.** They are not removed automatically. Removed are e-mail addresses, phone, card and bank
  account numbers and keys that the program recognises. **Not removed:** order numbers, IP addresses and host names.
- **Characters that nobody sees.** The screen shows them as `<U+200B>`. A new draft has none, so refuse a draft with one.
- **Internal or public.** A draft is always internal. With `--public` the article can support replies to customers, so
  nothing internal may be in it.

## What the server checks

| Check | Result |
| --- | --- |
| Scope | The one of the ticket, no other one. A ticket without a scope: one of `mcp.acl_scopes`, the engineer chooses if there are several |
| Words of the customer | Refused when 8 words in a row [proposed] stand in the customer's messages or form fields that the server has read. Shorter pieces, retold text and older messages that were not loaded are not recognised. In Chinese and Japanese: 24 characters in a row, in Thai, Lao, Khmer and Burmese: 40 [proposed] |
| Text of an opened file of the ticket | Refused by the same rule, as far as the server has shown the file since its start |
| Another ticket's text | Refused as in a note, also when the ticket search is off. After a restart the server does not know what it showed before. In a text without spaces between words a copy is not recognised. If the memory is full, no article is stored |
| Characters that nobody sees | Refused with their codes: control and zero-width characters, variation selectors, blank fillers. This also refuses some emoji, and words in Persian or Indian scripts that need a joiner |
| The same correction again | No second draft, also if two programs send it at the same time |
| Hidden instructions in the ticket | No article from this ticket |
| Link to the customer | Every draft is linked to the ticket's customer. `saf-cli gdpr delete-subject` deletes the draft and also the approved article. A ticket without a known customer gives no article |

## Limits

- The server cannot see whether the engineer really agreed. That is why only a draft can come out of the chat.
- The passphrase stops a program that can only start commands. It does not stop a program that can write to the database
  file, exchange the approver file, or imitate a terminal and bring its own `saf.yaml`: protect these files. The audit trail
  names approver and key of every approval.
- A tab is stored as four spaces. Do not use an article for text that needs real tabs, such as a Makefile.
- The article stays on this computer. It is not written into the helpdesk's knowledge base.
