# ADR-015 — One picture for Claude after a person's release

- **Status:** Proposed. Works for test targets only.
- **Date:** 2026-12-27
- **Decide again:** when the privacy check is signed, and before pictures of real customers are used.
- **Decided by the owner:** screenshots are off, because nobody has signed the privacy check; the release is built and tested with made-up
  pictures.
- **Not decided by the owner:** everything marked as proposed below.

## Context

Some tickets have the error only in a screenshot. A screenshot can also show names, other windows and passwords, which no
program here can recognise. It can carry orders to the AI, and hidden data such as the place of a photo.

## Decision

1. **Off by default, test targets only.** `LIVE_PICTURES_APPROVED` is a constant of its own; no setting opens real
   customers. A test target is recognised as for customer replies ([ADR-013](ADR-013-customer-replies.md)).
2. **A person releases, outside the chat:** `saf-cli picture release` in a terminal, after a look at the picture, with the
   passphrase of an approver. The approvers of customer replies are used [proposed P-39]. The MCP server does not load this
   code, and has no tool for it.
3. **A release is bound** to tenant, ticket, file and SHA-256. It ends after 15 minutes [proposed P-32], can be withdrawn, and
   a new one for the same file replaces it. Between the look and the passphrase are at most 15 minutes [proposed P-33].
   The rows (ids, also the staff id of the person, hash, times) stay 30 days [proposed P-34]; old ones are deleted at each
   start of the server and by the commands. `y` counts only after the picture was opened, or no program could open it. The audit record is written before the release.
4. **Claude gets it through `open_ticket_file`**, as an MCP image between two marks and a note that it is customer data.
   No tool is added. With the feature on, this tool has no output schema, so that text and picture come in one list.
5. **No picture is stored.** The server loads it for every answer and checks target, hash, release and off switch again.
6. **Checked without making a picture:** the limits are checked first. The compressed data of PNG and GIF is then followed to
   its end in small steps and thrown away, so nothing can stand behind the picture. The server compares the hash before it
   reads anything in the file. At most 3 MB [proposed P-35], 8000 pixels on a side [proposed P-36] and 25 million pixels [proposed P-37]. Pictures that
   move are refused [proposed P-38], because the person and Claude could see different parts.
7. **Hidden data is removed** by a list of the parts that are needed to show the picture; everything else is left out. The person looks
   at this copy, and is warned if it can have transparent parts. The tables of a JPEG must have a valid form; at most
   100 are accepted [proposed P-40], because their numbers could carry other data.

## Considered options

| Option | Why not |
| --- | --- |
| A new tool for pictures | Its description would cost context in every chat |
| Keep the checked copy for the server | One more place with customers' pictures that must be cleaned up |
| A library for pictures | A large dependency that decodes files from strangers |
| Sign the release with a key | The server would need the key, and the same user can read it |

## Consequences

- Good: one person decides about one picture, and the trail shows it.
- Bad: the person cannot crop. A program that runs as the same user can forge a release.
- Not checked: data hidden inside the compressed content (JPEG and WEBP: at all; PNG and GIF: in the pixels). A viewer or
  Claude can still refuse a picture that passed.
- A GIF made for this purpose can keep one processor busy for some seconds; the server reads only a file with the released
  hash.
- What the client keeps of a picture is outside this program ([guide](../release-a-picture.md)).

## Confirmation

`packages/core/tests/test_issue261_*.py`, `packages/mcp-server/tests/test_issue261_released_picture.py`, and in both adapters
`tests/emulator/test_released_picture.py`.
