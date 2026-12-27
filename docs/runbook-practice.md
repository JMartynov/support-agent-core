# Practice sheet: switch off, change a key, restore

For the technical owner or the deputy; take turns. About one hour, before the first real customer and then every three
months. Use a **test installation** with made-up tickets and its own database, never the one that serves customers.
The commands and their expected output are in the [runbook](runbook.md); this sheet only says what to do and what to note.

| | |
| --- | --- |
| Date, start, end | |
| Who (role) | |
| Installation, version of the program | |
| Did you find both phone numbers without the single sign-on? | yes / no |

## A. Switch the AI off (10 minutes)

Let somebody do it who has not done it before. Give them only the runbook.

| Step | Right when | Result, time |
| --- | --- | --- |
| 1. Say "stop" and start a watch. The person switches off with [Switch the AI off](runbook.md#switch-the-ai-off) | Both `ai_enabled` values are `false`, and `customer_replies_enabled` too | |
| 2. In the chat, ask to save a note with a proposal | `BLOCKED`, reason `kill_switch` | |
| 3. Stop the watch | Note the minutes | |
| 4. Is a customer reply prepared? Try to send it. No replies in use: write "not used" | It is not sent | |
| 5. Switch on again, repeat step 2 | The note is written, without a restart | |

## B. Change a key (15 minutes)

Use the key of the **test** helpdesk. Never write a key on this sheet, into a chat or into a command line. This is the
planned change of [section 4](runbook.md#4-a-key-has-leaked): new key first, old key last. After a leak it is the other way round.
osTicket lets two keys work at once. Whether HubSpot does was **not checked**: if not, note how long nothing worked.

| Step | Right when | Result, time |
| --- | --- | --- |
| 1. Save a note on a test ticket. Create a second key with the same or fewer rights; both must work for a while | The rights are compared, one by one | |
| 2. Put it where the old one was, restart every process that uses it | A test ticket can be read | |
| 3. Withdraw the old key at the helpdesk. osTicket: enter the new key itself again in the normal field and empty the successor field, in the same save | The helpdesk shows it as withdrawn, or no longer shows it | |
| 4. Read the test ticket again | It works: the new key is really in use. The note is there **once** | |
| 5. `ADAPTER_ERROR: AuthError` in the chat? Look at the log: with `status=401` a process still has the old key, restart it; with `status=403` a right is missing, or the address is not allowed ([step 4](runbook.md#4-a-key-has-leaked)) | The message is gone | |
| 6. Do you know where every other key is, and who can withdraw it? | Your copy of [All keys](runbook.md#all-keys) is filled in, without values | |

## C. Restore a backup (30 minutes)

| Step | Right when | Result, time |
| --- | --- | --- |
| 1. Save a note on test ticket 1. Make a backup ([section 7](runbook.md#7-restore-a-backup)), save the end of the chain | `audit verify` on the copy: `"ok": true` and the saved number | |
| 2. Save a note on test ticket 2. It is not in the backup | The note is in the helpdesk | |
| 3. Erase a made-up person with `saf-cli gdpr delete-subject … --confirm`, if one is stored | `"ok": true` | |
| 4. Stop the processes. Move the database with its `-wal` and `-shm` files away: this is the "loss" | The two files that must stay are still there | |
| 5. Restore, steps 3 to 7 of section 7 | `audit verify` shows `"ok": true` and the saved number; `found_again` is 0 at the end | |
| 6. Look at test ticket 2 | The note is there **once** | |
| 7. Delete the moved files | They hold personal data on a real installation | |

## Result

| | |
| --- | --- |
| Minutes until the AI was off | |
| Minutes until the restore was finished | |
| What was unclear or wrong in the runbook? | |
| Who corrects it, by when? | |

Enter one line under [Exercises](runbook.md#exercises). A step that failed is a finding, not a failed exercise: correct the
runbook and repeat that part.
