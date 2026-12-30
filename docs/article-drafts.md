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

2. An approver, once: `saf-cli kb register --approver <staff id> --config <saf.yaml>`. Whoever is registered for customer
   replies in the same file is an approver already.
3. `mcp.acl_scopes` must name at least one scope if tickets have none.

## Use it

1. Say what is right and ask for it: "The port is 8443, not 443. Make an article of this."
2. Claude shows title, text and scope. Read them. Nothing is stored before you agree.
3. An approver runs in their own terminal:

   ```bash
   saf-cli kb approve --id <draft id> --approver <staff id> --reviewer <role> --effective-from <date>T00:00:00Z --config <saf.yaml>
   ```

   The screen shows the whole text and who will see it. The passphrase approves it, nothing stops it.
4. From then on `search_knowledge` finds it.

Refuse a draft with `saf-cli kb reject`, withdraw an article with `saf-cli kb deprecate`. Both only take something away, so
they need no passphrase.

## What the approver has to look for

- **Is it right?** It comes from a chat, and nobody has checked it. It can also hold a hidden instruction.
- **Names of people and companies.** E-mail addresses, phone and card numbers and keys are removed automatically; names in
  free text are not.
- **Internal or public.** A draft is always internal. With `--public` the article can support replies to customers, so
  nothing internal may be in it.

## What the server checks

| Check | Result |
| --- | --- |
| Scope | The one of the ticket, no other one. A ticket without a scope: one of `mcp.acl_scopes`, the engineer chooses if there are several |
| Words of the customer | Refused when 8 words in a row [proposed] stand in the customer's messages or form fields that the server has read. Shorter pieces, retold text and older messages that were not loaded are not recognised |
| Another ticket's text | Refused as in a note |
| Hidden instructions in the ticket | No article from this ticket |
| Link to the customer | Every draft is linked to the ticket's customer. `saf-cli gdpr delete-subject` deletes the draft and also the approved article. A ticket without a known customer gives no article |

## Limits

- The server cannot see whether the engineer really agreed. That is why only a draft can come out of the chat.
- The passphrase stops a program that can only start commands. It does not stop a program that can write to the database
  file, exchange the approver file, or imitate a terminal and bring its own `saf.yaml`: protect these files. The audit trail
  names approver and key of every approval.
- The article stays on this computer. It is not written into the helpdesk's knowledge base.
