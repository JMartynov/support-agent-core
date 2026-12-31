# What is stored, and when it is deleted

Every table and file that the program writes. A test compares this page with the code: a new table without a line here
makes it fail. Whether an id or a hash is personal data is a legal question. The person responsible for privacy decides it, and
the times marked [proposed].

**Person** means: is it deleted with `saf-cli gdpr delete-subject`?

## In the main database (`saf_mcp.sqlite`)

| Table | What it holds | Deleted after | Person |
| --- | --- | --- | --- |
| `case_summaries` | Masked summary of a ticket, reference of the person | 30 days [proposed] | Yes |
| `message_dag` | Messages of a conversation, reference of the person | 30 days | Yes |
| `customer_facts` | A few permitted facts about a person | With the person | Yes |
| `ticket_shadow` | To find duplicates: ticket number, times, hashes of the person, the organisation and the words. No text | 30 days after the ticket was created [proposed], or `saf-cli memory purge-expired --marks-days` | Yes. The number of a group of similar tickets stays in the rows of others: it comes from the words of its first ticket, not from the person |
| `knowledge_chunks`, `knowledge_fts` | Articles, and drafts made from a ticket | When the helpdesk no longer has the article, or by command | Yes, drafts made from the person's tickets |
| `feedback_events`, `saf_feedback_subjects` | Rating of an answer, and whom it belongs to | With the person | Yes |
| `saf_staging_exports` | Which test file holds lines from a person's ticket | With the person | Yes, the lines too with `--staging-file` |
| `saf_store_versions` | The version of each store, so that an older program refuses a newer one | Never | No |
| `saf_blob_pending` | Names of files that are still to be deleted | When the file is gone | Yes |
| `audit_trail_decisions` | The trail of decisions: ids, labels, counts, hashes | Never: a removed entry would break the chain | No |
| `workflow_runs` | Each run: ticket number, state, costs | No end yet | No: ticket number only |
| `execution_ledger` | Each write: hashes and ids | No end yet: it stops a second write | No: ids and hashes only |
| `held_articles` | Articles that wait for a person, and who decided | When the helpdesk no longer has the article | No: about an article |
| `audit_events` | Not used | - | - |
| `sync_cursors` | Not used | - | - |
| `model_spend` | Costs per day | No end yet | No: no ticket and no person |
| `restore_state` | Mark that shows a restored database | Never | No |
| `chat_token_key` | Key for the marks in the chat | Never | No |

## In databases and files of their own

| Table or file | What it holds | Deleted after | Person |
| --- | --- | --- | --- |
| `reply_drafts`, `reply_approvals`, `own_note_versions`, `reply_refusals` | Prepared replies, approvals, own notes; the person only as a keyed hash | The text after hours, the rest after `retention_days` | Yes, with `--replies-db` |
| `ticket_changes`, `change_approvals` | Proposed changes of ticket fields, who approved them | `retention_days` | No: ticket number and ids only |
| `human_cases` | Tickets that need a person, and who took them | `retention_days` after they are closed | No: ticket number and ids only |
| `picture_releases` | Which picture was released, and by whom | `retention_days` | No: ticket and file number and hash only |
| `saf_attachments` | Downloaded files of customers | `keep_days` | Yes, with `--attachments-dir` |
| `saf_erasures.jsonl` | List of deletions, so that a restore can repeat them | Never: without it, a restored backup brings the person back | It names the person on purpose |

Next to them lie small files without data of customers: `.last-write` (time of the last write), the `.key` file of the
replies and the file of the approvers with its `.lock`. The approvers' ids belong to your staff.

A released picture is copied to `saf_pictures_view/` while a person looks at it. The copy goes when they close the question, or, if
a viewer still holds it, with the next command for pictures or the next deletion of a person. If your store of pictures has
another name or folder, delete `<name>_view/` by hand after a deletion.

The program `support-agent` keeps a folder for each helpdesk (`~/support-agent/<helpdesk>`): settings, the folder for Claude, the
database above and a log with steps and codes, at most 1 MB. The key lies in the password store of the computer, or without one
in `settings/keys.json`. `support-agent undo` removes all of it.

## What you have to do

- Run `saf-cli memory purge-expired --tenant TENANT --db saf_mcp.sqlite` once a day. Nothing else removes old messages and the
  data for duplicates.
- A ticket that is opened again after a deletion is recorded again. Delete it in the helpdesk first.
