# Ticket changes after an approval

**Off by default.** When it is on, Claude can propose a new status (closing included), priority, group or person for a
ticket. Nothing changes until an engineer approves exactly this change in a terminal window of their own. Claude has no
tool to approve or to change a ticket.

**Status:** tested with the fake adapter and the emulators of the connectors. Not tested: a real helpdesk. An independent
security review is still needed before anybody switches it on outside a test system.

## Switch it on (test systems)

All of these are needed:

1. `saf.yaml`: the fields that may be proposed.

   ```yaml
   ticket_changes:
     enabled: true
     fields: [status_ref, priority_ref, group_ref, assigned_staff_ref]
     # test_targets_only: true   (default; false is refused, see below)
   ```

2. The emergency switch file (`core.kill_switch_file`): `ticket_changes_enabled: true` in the entry of your tenant.
3. The connector's own list of fields, and what the helpdesk itself asks for (see the connector's documentation).
4. The key that may change tickets, only in the environment of the terminal where you approve. The MCP server refuses to
   start if it finds that key.
5. An approver: `saf-cli change register --approver <staff id>`. Approvers of customer replies are the same people.
   Except for the first one, each needs a [right](customer-replies.md#what-an-approver-may-do) for every field in the
   change, for example `--may change:status_ref` [proposed]. It is checked when approving and again before the change.

**No real helpdesk** [proposed]. This follows from the owner's decision of 2026-12-26 about customer
replies; about ticket changes the owner has not decided. `test_targets_only: false` stops the MCP server and
`saf-cli change` at the start. The approver's command also refuses a target that the connector does not confirm as a test
system. Lifting this needs a decision of the owner about ticket changes and then a change of `LIVE_CHANGES_APPROVED` in
`saf_core/changes/config.py` with its own review. Approving customer replies does not lift it.

## Use it

1. Ask Claude, for example: "Propose to close this ticket and set the priority to low." Claude writes a plan as an
   internal note and stores the proposal. A later message or note on the ticket ends the proposal, so ask for it last.
2. In your own terminal: `saf-cli change list`, then `saf-cli change approve --change-id <id> --approver <staff id>`.
3. The screen shows the ticket, every old and new value (first the id, then the name), whether a status is open or closed,
   "This closes the ticket" if it does, warnings, and whether this is a test system or the
   live helpdesk. Type your passphrase to make the change, or nothing to stop.

**To stop:** the emergency switch file acts at once. It is read again directly before the helpdesk is asked to change
something, also when a person has already approved. `saf.yaml` is read again after the passphrase: if anything in it
changed, nothing is made and you start `approve` again. What was already sent cannot be called back. While the feature is
off, `list`, `check`, `resolve` and `cancel` still work, so that an open outcome can be settled.

A status without a name in the helpdesk cannot be approved. An approval counts only for the installation or portal that
the screen was made for.

The person's name is shown only on this screen. It is never stored, logged, put into a note or given to Claude.

| State | Meaning | What to do |
| --- | --- | --- |
| `PREPARED` | Waits for a person (4 hours) | Approve, or `saf-cli change cancel` |
| `APPLIED` | The helpdesk confirmed the change, or the ticket shows it | Nothing |
| `UNKNOWN` | The answer was lost | `saf-cli change check` in a minute. It only looks |
| `AMBIGUOUS` | The change was not seen in time | Look at the ticket, then `saf-cli change resolve --outcome applied` or `not-applied` |
| `NOT_APPLIED`, `CANCELLED`, `EXPIRED` | Nothing was changed by this proposal | Ask Claude for a new one if needed |

An approval is valid for 2 minutes, for one use, and for exactly the values and the ticket version on the screen. All
fields are changed together or none. Every step is in the audit trail with ids and field names, without names of people.
