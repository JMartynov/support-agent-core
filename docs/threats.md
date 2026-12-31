# Threats and what protects against them

This page shows for each threat which control exists and which test proves it. It does not repeat how a control works: the
linked files do. "No test" means that nobody has proved it here; "accepted" means that the program does not protect
against it. `tests/test_threats.py` checks that every named file and test exists.

On 2026-12-30 the main protections of each line with a test were taken out, one at a time, and at least one test named in
that line failed. Where two protections cover the same case, it may fail only when both are missing. A part
of a line that no named test covers has not been tried. A new line needs the same trial.
For the eight most important protections one command repeats it before each release: `python -m saf_testkit.protections`
([list](../tests/protections.toml)).

**The limit of all of this:** a program under the same account of the operating system as the person who approves can do
what that person can do. What really separates them is the key for sending and the account
([ADR-013](adr/ADR-013-customer-replies.md#can-the-model-approve-what-this-protects-against)).

## Text that the model reads

| Who | What can happen | What protects | Test |
| --- | --- | --- | --- |
| Customer, in subject or message | Hidden instructions make the model write or reveal something | Text goes to the model only inside marked borders; a suspected instruction gives the ticket to a person (`guardrails/prompt_boundary.py`) | `packages/core/tests/test_h15_wordings.py::test_a_polite_hidden_instruction_is_found`, `packages/core/tests/test_t06_core_fsm.py::test_tc_06_07_injection_is_bounded_and_blocked`, `packages/mcp-server/tests/test_h10_support_chat.py::test_h10_hidden_instructions_stay_masked_data` |
| Customer, in a message or a form | They type the program's own mark, such as `[staff]`, and their text looks like a message of a colleague | In what people wrote, such a mark gets round brackets (`guardrails/speaker_marks.py`). Other wordings, such as "Support wrote:", and rare look-alike letters are not recognised: **accepted** | `packages/core/tests/test_automatic_run_gaps.py::test_a_customer_cannot_speak_as_our_side`, `packages/core/tests/test_automatic_run_gaps.py::test_a_mark_hidden_in_the_encoding_is_found_too` |
| Colleague, in an internal note, or a customer, in the name of a file | Hidden instructions reach the model on a side way | Both ways of working look in the same texts (`ticket_rules.py`); one table of cases runs through both | `packages/mcp-server/tests/test_both_ways.py::test_both_ways_give_the_same_answer` |
| The model | It calls a risky ticket harmless | Its topic can only raise the risk that the configured words found (`ticket_rules.py`) | `packages/mcp-server/tests/test_both_ways.py::test_both_ways_give_the_same_answer` |
| Anyone who pastes a note of this program | An earlier proposal becomes evidence for the next one | A copy of an own note is no evidence (`ticket_rules.py`) | `packages/mcp-server/tests/test_both_ways.py::test_both_ways_give_the_same_answer` |
| Customer, in subject or message | The model is led to another ticket | A chat writes only to the ticket that the engineer opened (`mcp-server`) | `packages/mcp-server/tests/test_issue164_write_only_on_the_open_ticket.py::test_every_write_to_another_ticket_is_refused` |
| Customer, in new words that no rule knows | An instruction is not recognised | A person approves every reply; no tool can approve or send. Recognition itself is **not complete: accepted** | `packages/mcp-server/tests/test_h07_reply_tools.py::test_h07_tc_50_no_tool_can_approve_or_send` |
| Customer or colleague, in an attached file | The file is dangerous, huge or an archive in an archive | Only text is read; type from the content, limits for size and number (`attachments/`) | `packages/core/tests/test_h13_store.py::test_an_archive_with_many_files_is_refused`, `packages/core/tests/test_h13_store.py::test_the_content_decides`, `packages/core/tests/test_h13_store.py::test_a_huge_file_is_stopped_while_it_arrives`, `packages/core/tests/test_h13_store.py::test_contents_of_a_zip_and_what_cannot_be_read` |
| Customer or colleague, in the name of a file | The name leads to another place on the disk | Files are stored under a hash, not under their name | `packages/core/tests/test_h13_store.py::test_a_log_is_stored_under_a_hashed_name` |
| Customer, in a screenshot | The picture hides data or unpacks to a huge size | Off by default. A person looks at it and releases it; it is checked and rewritten first (`picture_release/`) | `packages/core/tests/test_issue261_picture_file.py::test_a_small_file_that_unpacks_to_a_huge_picture_is_refused`, `packages/core/tests/test_issue261_picture_release.py::test_off_by_default`, `packages/core/tests/test_issue261_picture_release.py::test_only_a_person_with_the_passphrase`, `packages/core/tests/test_issue261_picture_file.py::test_the_type_and_size_come_from_the_content_and_hidden_data_goes` |
| Colleague, in an internal note | An internal text is repeated to the customer | A reply may use only the ticket and public articles; internal text is refused | `packages/mcp-server/tests/test_internal_sources.py::test_a_reply_with_internal_text_is_refused` |
| The model | It copies a passage of an internal article into a reply | Six words in a row that no public article and no message holds are refused (`replies/internal_articles.py`) | `packages/core/tests/test_internal_article_text.py::test_a_copied_internal_sentence_is_refused` |
| Author of an article, or a wrong correction | A wrong article supports a wrong reply | A draft is not found before a person approves it (`knowledge/review_queue.py`) | `packages/core/tests/test_curated_kb_queue.py::test_tc_15_09_draft_is_invisible_until_approved` |
| Author of an article in the helpdesk | An article holds an instruction to the AI | An article that looks like one is not found before an approver has read this text (`knowledge/held_articles.py`). Only known wordings are recognised | `packages/core/tests/test_held_articles.py::test_it_is_not_found_and_not_citable`, `packages/core/tests/test_held_article_command.py::test_nobody_else_can` |
| Author of a correction | Characters that nobody sees carry an instruction past the person who approves | Such characters are refused, and the approval screen shows their codes (`knowledge/article_text.py`) | `packages/core/tests/test_article_approval.py::test_a_character_that_nobody_sees_is_refused_by_its_code`, `packages/core/tests/test_article_approval.py::test_the_approver_sees_the_code_of_every_hidden_character` |

## What the model writes

| Who | What can happen | What protects | Test |
| --- | --- | --- | --- |
| The model | It invents facts or promises | Checks of the reply against ticket and articles; the approval screen marks doubtful passages (`replies/checks.py`) | `packages/core/tests/test_h07_checks.py::test_h07_tc_30_bad_text_is_rejected`, `packages/core/tests/test_issue73_doubts.py::test_a_text_cannot_imitate_a_mark` |
| Customer, in a message | They make up a link or an article number, and a draft repeats it as if it were ours | A draft takes links with `http`, `ftp` or `www.` and the ids of articles and templates only from articles, templates, internal sources and our own people (`guardrails/grounding.py`). A bare name such as `example.com/x`, and a link that a colleague repeats in a note, pass: **accepted**, because a person reads every draft | `packages/core/tests/test_automatic_run_gaps.py::test_a_draft_takes_no_link_or_article_from_the_customer`, `packages/mcp-server/tests/test_draft_sources.py::test_a_draft_takes_no_link_or_article_from_the_customer` |
| The model | In an automatic run it promises something risky that nobody asked for | The risky topics are searched in the draft as well; then a person decides and the note leaves the draft out (`policy/engine.py`). The rules know requests better than promises: "we pay the price back" is not found, **accepted**, because nothing is sent | `packages/core/tests/test_automatic_run_gaps.py::test_a_draft_that_brings_in_a_stop_topic_needs_a_person` |
| A helpdesk without internal notes | A risky ticket ends without a word to anybody | The run asks for a person (`fsm/runner.py`). Without `AgentRunner.human_queue` that is only in the log and the audit trail | `packages/core/tests/test_automatic_run_gaps.py::test_without_notes_a_person_is_asked` |
| The model | A text is sent that nobody has read | The approval is bound to the exact text and conversation (`replies/sender.py`) | `packages/core/tests/test_h07_replies.py::test_h07_tc_15_text_changed_before_approval_is_refused`, `packages/core/tests/test_h07_replies.py::test_h07_tc_15_one_changed_character_cancels`, `packages/core/tests/test_h07_replies.py::test_h07_tc_17_ticket_field_change_cancels` |
| The model or a fault in the network | The same note or reply is written twice | Each write has a mark; after a timeout the program looks for it instead of repeating (`reliability/reconciler.py`) | `packages/core/tests/test_h01_reconcile_once.py::test_found_settles_succeeded`, `packages/core/tests/test_execution_ledger.py::test_tc_12_02_succeeded_same_payload_is_skipped_without_network`, `packages/core/tests/test_h07_replies.py::test_h07_tc_24_unknown_outcome_is_never_sent_again` |
| A wrong setting | Replies or changes reach real customers | A fixed value in the code allows test recipients only (`replies/config.py`, `changes/config.py`) | `packages/core/tests/test_issue133_no_live_customers.py::test_the_core_does_not_start_with_real_recipients`, `packages/core/tests/test_issue133_no_live_changes.py::test_the_core_does_not_start_with_changes_in_a_real_helpdesk` |
| The model, after the AI was switched off | A run that has started goes on and writes its text | The switch is asked before each model call and directly before each note (`fsm/proposer.py`, `gateway/gateway.py`) | `packages/core/tests/test_stop_during_run.py::test_no_model_call_starts_after_the_switch`, `packages/core/tests/test_stop_during_run.py::test_switched_off_directly_before_the_note`, `packages/mcp-server/tests/test_h01_kill_switch.py::test_switched_off_directly_before_a_note_with_a_proposal` |
| A model that answers slowly | A run never ends | The time that is left limits each request (`fsm/proposer.py`) | `packages/core/tests/test_stop_during_run.py::test_slow_model_calls_end_the_run_at_its_limit`, `packages/core/tests/test_stop_during_run.py::test_a_model_that_does_not_answer_is_not_waited_for` |
| The model, in a loop | Many calls or high costs | Budget for each run; paid models are refused by default (`llm_router/`). A limit for each day exists, but it is off by default | `packages/core/tests/test_issue125_paid_calls.py::test_a_paid_model_is_refused_before_the_request`, `packages/core/tests/test_gateway_resilience.py::test_tc_13_12_identical_reads_warn_then_budget_cuts` |

## People and access

| Who | What can happen | What protects | Test |
| --- | --- | --- | --- |
| Engineer without the right to see a ticket | They learn that it exists | A hidden and a missing ticket give the same answer | `packages/mcp-server/tests/test_hidden_ticket_like_missing.py::test_every_tool_answers_alike` |
| User of another tenant | They find foreign articles or notes | Every query names the tenant and the access rule (`knowledge/`) | `packages/mcp-server/tests/test_t10_tools.py::test_tc_10_03_spoofed_tenant_is_rejected_and_search_stays_scoped`, `packages/core/tests/test_h02_earlier_cases.py::test_only_the_asked_tickets_of_this_person_and_tenant_are_shown` |
| Somebody without the passphrase | They approve a reply | The approval is signed with a key from the passphrase (`replies/approvers.py`) | `packages/core/tests/test_h07_cli.py::test_h07_tc_41_wrong_or_empty_passphrase` |
| Somebody who can write the approver file | They delete it and register themselves as the first approver | Each approval shows the fingerprint, and each registration by the command is recorded. The file itself is protected only by its access rights: **accepted** | `packages/core/tests/test_h07_cli.py::test_m5_approval_shows_who_is_registered_since_when`, `packages/core/tests/test_h07_cli.py::test_m5_registering_is_audited_and_the_second_needs_the_first` |
| Somebody with access to the command | They approve an article in the name of another person | An interactive terminal and the passphrase of a registered approver (`knowledge/approval_cli.py`). Somebody who can write the database can change an article without them, and somebody with their own `saf.yaml` can bring their own approver file; the audit trail then shows another key: **accepted** | `packages/core/tests/test_article_approval.py::test_without_the_passphrase_nothing_becomes_active` |
| Another program or web page on the computer | It calls the MCP server over HTTP | Local address only, token, checks of `Host` and `Origin` (`http_security.py`) | `packages/mcp-server/tests/test_t10_transports.py::test_tc_10_11_evil_origin_is_forbidden`, `packages/mcp-server/tests/test_t10_transports.py::test_another_address_needs_the_switch`, `packages/mcp-server/tests/test_t10_transports.py::test_tc_10_11_missing_or_wrong_token_is_unauthorised`, `packages/mcp-server/tests/test_t10_review_r1.py::test_r9_allowed_host_passes_the_host_check` |
| Somebody who can write the database | They change the audit trail | Each entry holds the hash of the one before; the saved end finds a deleted end (`reliability/audit_trail.py`) | `packages/core/tests/test_audit_trail_chain.py::test_tc_12_10_chain_verifies_then_reports_tampered_row`, `packages/core/tests/test_t12_review_round2.py::test_nit_cli_detects_a_deleted_tail_with_an_anchor` |

## Keys, data and packages

| Who | What can happen | What protects | Test |
| --- | --- | --- | --- |
| The model, through the MCP server | It uses the key for sending | The server does not start when this key is in its environment | `packages/mcp-server/tests/test_issue112_sending_keys.py::test_the_server_refuses_to_start_with_the_key` |
| A thief of a key | They read or write in the helpdesk | Only fast replacement helps: [runbook, section 4](runbook.md#4-a-key-has-leaked). The program cannot notice a stolen key: **accepted** | No test: the pages of a real helpdesk have not been tried |
| Anybody who reads logs or the audit trail | They see personal data or secrets | Ids, labels and hashes only; the audit trail refuses text that looks like personal data | `packages/core/tests/test_h07_replies.py::test_h07_tc_28_no_text_or_personal_data_in_logs_and_audit`, `packages/core/tests/test_audit_trail_chain.py::test_tc_12_12_pii_or_secret_is_refused_and_not_written` |
| The provider of the model | It receives personal data | Recognised data is masked. Names in free text and the contents of released files can stay: **accepted**, so each installation needs its own agreement | `packages/core/tests/test_h13_hiding.py::test_passwords_are_hidden`, `packages/mcp-server/tests/test_t10_tools.py::test_tc_10_04_dirty_ticket_bundle_is_wrapped_masked_and_capped` |
| A restored backup | A deleted person is back | The program lists erasures and repeats them before the first start | `packages/core/tests/test_h02_earlier_cases.py::test_after_a_restore_the_erasure_is_repeated_before_the_first_start` |
| The author of a package that we use | A known hole or foreign code | Fixed versions with hashes, a weekly audit (`scripts/audit_dependencies.py`). An unknown hole is not found: **accepted** | `tests/test_audit_dependencies.py::test_a_hole_is_shown_with_its_fix` |
| A program with the name of a known one | It is started in place of `git` | Programs are started by their full path (`programs.py`) | `packages/core/tests/test_programs.py::test_a_planted_git_is_never_started` |

## The other repositories

Each has its own page for what only it can protect:
[saf-adapter-hs](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/threats.md),
[adapter-osticket](https://github.com/JMartynov/adapter-osticket/blob/main/docs/threats.md),
[osticket-ai-bridge](https://github.com/JMartynov/osticket-ai-bridge/blob/main/docs/threats.md).
