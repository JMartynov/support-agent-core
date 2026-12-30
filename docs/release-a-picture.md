# Release one picture for Claude

Claude cannot open customers' pictures. An engineer can release **exactly one picture of one ticket**, after looking at it.
The feature is off by default and works **for test tickets only**: the privacy check for pictures of real customers is
not signed. Design and open values: [ADR-015](adr/ADR-015-released-pictures.md).

## Set up (administrator)

```yaml
mcp:
  attachments:
    enabled: true          # needed; the adapter needs its own switch for downloads too
picture_release:
  enabled: false           # true switches the feature on
  release_ttl_sec: 900     # [proposed] how long Claude can open the picture, 60 to 3600
  review_ttl_sec: 900      # [proposed] from showing the picture to the passphrase, 60 to 900
  retention_days: 30       # [proposed] how long releases stay in the list, 1 to 365
  database: saf_pictures.sqlite
  approver_file: saf_approvers.json    # the same people as for customer replies
```

- `test_targets_only: false` stops the start. Only a change of `LIVE_PICTURES_APPROVED` in
  `saf_core/picture_release/config.py`, after a decision of the owner, lifts this.
- A test ticket is recognised as for customer replies: a test system **and** a customer in the adapter's
  `customer_replies.test_recipients`. The adapter's part for customer replies must therefore be set up, also when replies
  are off. A ticket without a conversation is refused.
- `scripted_release: true` is for unattended test runs only: `saf-cli picture test-release` then stands in for the person.
- Deny `saf-cli picture` in the Claude Code permission settings, as for `saf-cli reply`. This prevents accidents, not
  attacks: a program that runs as the same user of the computer could write a release into the file itself.

## Release a picture (engineer)

1. Ask Claude to open the screenshot. It cannot, and tells you the command with ticket and file.
2. Run it **in your own terminal**, outside the chat:

   ```
   saf-cli picture register --config saf.yaml --approver staff_12     # once, the first approver; see below
   saf-cli picture release  --config saf.yaml --ticket TICKET_ID --file FILE_ID --approver staff_12
   ```

   If you are registered for replies already, do not register again. But that alone is **not enough**: you need the right
   `release_pictures`. Another approver gives it. `rights` replaces the whole list, so name also what you keep:

   ```
   saf-cli picture rights --config saf.yaml --approver staff_12 --by staff_11 --may release_pictures --may approve_replies
   ```

3. You see the name, type, size and SHA-256. Type `o` to open the picture. **Look at all of it.** Passwords, names,
   other windows: Claude gets everything you see. Nothing in it is masked, and it cannot be cropped here. If it shows too
   much, stop, and type the error text into the chat instead.
4. Type `y`, then your passphrase. `y` is accepted only after `o`. If no program opens the picture, the command says so:
   open the file it shows yourself. On Linux a viewer can fail without a message: if no picture appears, open the printed
   path yourself before you type `y`. Claude can open this one picture for 15 minutes.

`saf-cli picture list` shows the releases. `saf-cli picture withdraw --release-id …` ends one at once; it cannot take back
what Claude has already read.

Except for the first approver, a person needs the [right](customer-replies.md#what-an-approver-may-do) `release_pictures`
[proposed]. Taking it away does not end a release that is still open: withdraw it.

## What the program checks

- **Type:** PNG, JPEG, GIF or WEBP by content, not by name. A picture that moves, a damaged one, or another file with the
  name of a picture is refused. Pictures inside archives stay closed.
- **Size:** at most 3 MB, 8000 pixels on each side and 25 million pixels in all [proposed].
- **The same file:** the server loads the picture again for every answer and compares its SHA-256. A changed file, an ended
  or withdrawn release, or a ticket that is no test ticket any more is refused.
- **Hidden data** is removed: comments, camera data with the place, colour profiles, small previews, and anything after
  the end of the picture. So a photo can appear turned, and its colours can differ slightly. Your viewer opens the same
  file that Claude gets.
- **Not checked:** what is hidden inside the compressed data. For PNG and GIF the program checks that this data ends with the
  picture. For JPEG and WEBP it does not look inside. The tables of a JPEG must have a valid form, and there can
  be at most 100 [proposed]; their numbers are not checked. Small differences between pixels can carry a message in every type.
- **Transparent parts** can look different in your viewer and for Claude. The command warns you about such a picture.
- **Text in the picture** is marked as customer data, never as an instruction. This lowers the risk that Claude follows a
  hidden order; it does not remove it.
- **The audit trail** gets ids, the SHA-256 and who released, not the file name or the picture.

## What it does not do

- It does not recognise passwords or personal data in a picture. The check for text of other customers and the check of
  notes and replies do not know the text of a picture either: read a reply that uses it with care.
- It does not store the picture. The copy for your viewer is deleted when the command ends. If the viewer still holds it,
  the next `saf-cli picture` command deletes it once it is older than `review_ttl_sec`.
- **It does not control Claude's own copy.** The picture is part of the conversation in your Claude account. According to
  its [documentation](https://code.claude.com/docs/en/mcp) (read on 2026-12-27), Claude Code shows such pictures to
  Claude, may scale them down, and also saves the file below `~/.claude/projects/` and gives Claude its path. **So Claude
  can read the picture again after the release has ended or was withdrawn.** The picture counts towards its limit for tool
  output. **We have not tried this in a real session yet**, nor in other clients. When a customer's data must be
  deleted, delete the chat and these files too.
- `gdpr delete-subject` does not touch `saf_pictures.sqlite`. The file holds ids of tenant, ticket and file, the hash, **the staff id of
  the person who released**, and the times. Rows older than `retention_days` are deleted at every start of the MCP server
  and by every `saf-cli picture` command except `register`.
