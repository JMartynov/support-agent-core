# Best practices in this project

This page shows which practices of product development the core follows. For each one it says what it means, what goes
wrong without it, where it is in the code and which test proves it. Every code excerpt is copied from a file of this
repository. The other repositories have the same page for their part; the links are [at the
end](#the-same-page-in-the-other-repositories).

Some words that come back often: the **model** is the language model that writes the drafts. A **connector** is the
plugin that talks to one helpdesk. A **note** is an internal comment on a ticket that the customer does not see. A
**run** is the work on one ticket from start to end.

| Practice | What it means here | Main file |
| --- | --- | --- |
| [1. Limits for every run](#1-limits-for-every-run) | A run may read, write and take only so much, and code counts it. | [`gateway.py`](../packages/core/src/saf_core/gateway/gateway.py) |
| [2. Decisions are written down](#2-decisions-are-written-down) | Each decision that is expensive to change has a record with its reason and the moment to think again. | [`README.md`](adr/README.md) |
| [3. A clear boundary: the core knows no helpdesk](#3-a-clear-boundary-the-core-knows-no-helpdesk) | The core speaks about tickets in general. Names of helpdesks belong in the connectors. | [`test_architecture.py`](../tests/test_architecture.py) |
| [4. A contract that can be tested](#4-a-contract-that-can-be-tested) | What a connector must do is a set of checks that every connector runs. | [`conformance.py`](../packages/adapter-sdk/src/saf_adapter_sdk/conformance.py) |
| [5. Few tools, and each one closed](#5-few-tools-and-each-one-closed) | The model gets a fixed list of tools. No tool can approve, send or choose whose data it sees. | [`server.py`](../packages/mcp-server/src/saf_mcp_server/server.py) |
| [6. A state machine instead of a free conversation](#6-a-state-machine-instead-of-a-free-conversation) | An automatic run moves through fixed steps. A step that is not in the table cannot happen. | [`states.py`](../packages/core/src/saf_core/fsm/states.py) |
| [7. The model sees only prepared text](#7-the-model-sees-only-prepared-text) | Text from a ticket is marked as foreign, and secrets are covered before it is cut. | [`prompt_boundary.py`](../packages/core/src/saf_core/guardrails/prompt_boundary.py) |
| [8. The answer of the model is not trusted](#8-the-answer-of-the-model-is-not-trusted) | Each link, article number and amount in a draft must be in the sources. | [`grounding.py`](../packages/core/src/saf_core/guardrails/grounding.py) |
| [9. Rules are code, not a request to the model](#9-rules-are-code-not-a-request-to-the-model) | What may happen with a ticket is decided by a small function with fixed inputs. | [`engine.py`](../packages/core/src/saf_core/policy/engine.py) |
| [10. Search only in what the reader may see](#10-search-only-in-what-the-reader-may-see) | Rights, dates and approval are filtered before the search, not after it. | [`engine.py`](../packages/core/src/saf_core/knowledge/engine.py) |
| [11. "We do not know" is an answer](#11-we-do-not-know-is-an-answer) | A write without an answer is looked up, never simply sent again. | [`ledger.py`](../packages/core/src/saf_core/reliability/ledger.py) |
| [12. Somebody else may be faster](#12-somebody-else-may-be-faster) | Before a write, the program checks that the ticket is still the one it has read. | [`gateway.py`](../packages/core/src/saf_core/gateway/gateway.py) |
| [13. Fail in a safe way, with an off switch](#13-fail-in-a-safe-way-with-an-off-switch) | When something is missing, the program does less, not something else. One file switches the AI off at once. | [`kill_switch.py`](../packages/core/src/saf_core/llm_router/kill_switch.py) |
| [14. Memory with an origin and an end](#14-memory-with-an-origin-and-an-end) | What is remembered keeps its level of trust, and a person can be deleted from it. | [`trust.py`](../packages/core/src/saf_core/memory/trust.py) |
| [15. Measure quality, and measure the measure](#15-measure-quality-and-measure-the-measure) | A model that judges answers counts only after it was compared with people. | [`calibration.py`](../packages/evals/src/saf_evals/calibration.py) |
| [16. A pipeline that says what it checked](#16-a-pipeline-that-says-what-it-checked) | A skipped test is red unless a list names it with a reason. | [`allowed_skips.py`](../packages/testkit/src/saf_testkit/allowed_skips.py) |
| [17. A person approves exactly this text](#17-a-person-approves-exactly-this-text) | An approval is for one text, one conversation and a short time, and works once. | [`sender.py`](../packages/core/src/saf_core/replies/sender.py) |
| [18. Known attacks, each with a test](#18-known-attacks-each-with-a-test) | A list names the threats. For the most important protections a test proves that it notices when they are gone. | [`protections.toml`](../tests/protections.toml) |
| [19. Money is reserved before it is spent](#19-money-is-reserved-before-it-is-spent) | The highest possible price of a call is set aside before the call. | [`daily_limit.py`](../packages/core/src/saf_core/llm_router/daily_limit.py) |
| [20. A change can be explained and handed over](#20-a-change-can-be-explained-and-handed-over) | Each run says which version, rules and models led to it, and a guide for emergencies is tested. | [`identity.py`](../packages/core/src/saf_core/identity.py) |

## 1. Limits for every run

**What it means.** A program that lets a model decide the next step needs an end that the model cannot move. It is like
a taxi with a fixed budget: when the money is used up, the ride ends, even if the driver knows another way.

**Why.** Models repeat themselves. Without a limit, one unclear ticket can cause the same search a hundred times. That
costs money, loads the helpdesk and gives no better answer.

**How it is done here.** All tools go through one gateway. It has a budget for each run.

From [`packages/core/src/saf_core/gateway/gateway.py`](../packages/core/src/saf_core/gateway/gateway.py):

```python
class Budget:
    max_reads: int = 8
    max_writes: int = 1
    wall_clock_sec: float = 60.0
    max_repeated_identical: int = 3
```

Eight reads, one write, one minute, and the same question at most three times. The same file has the list
`READ_TOOL_PARAMS` with the parameters that each read may have. Anything else is refused before the connector sees it.

**Proof.** [`test_tc_13_12_identical_reads_warn_then_budget_cuts`](../packages/core/tests/test_gateway_resilience.py)
and [`test_tc_06_12_gateway_cache_and_cutoff`](../packages/core/tests/test_t06_core_fsm.py).

**Limits.** A note that is being written is not stopped by the clock. This is on purpose: to stop it in the middle would
leave an unclear state.

## 2. Decisions are written down

**What it means.** A decision record is one short page: what we decided, why, and when we look at it again. In a support
team it is the answer to "why do we never send refunds from the chat?" two years later.

**Why.** Code shows what was built, but not what was rejected. Without the reason, the next person repairs something
that was done on purpose, or keeps something whose reason is long gone.

**How it is done here.** The records are in [docs/adr](adr/README.md). Each one starts with the same three lines:

From [`docs/adr/ADR-016-what-both-ways-check.md`](adr/ADR-016-what-both-ways-check.md):

```markdown
# ADR-016 — What every run checks, and when it stops

- **Status:** Accepted for the code; the values marked [proposed] are not confirmed by the project's owner yet.
- **Date:** 2026-12-30
- **Decide again:** before the first real customer, and when a check stops good work more than once a week [proposed].
```

"Decide again" is the important line. It names an event, so a decision does not stay only because nobody thought about
it. Values that are only a proposal are marked as proposed.

**Proof.** [`test_every_record_has_a_status_and_a_date_and_is_in_the_list`](../tests/test_decision_records.py) reads
every record. [`test_what_is_missing_is_named`](../tests/test_decision_records.py) shows that the check finds a bad one.

**Limits.** The first ten decisions exist only as short summaries, because their original wording is not known. The list
says so.

## 3. A clear boundary: the core knows no helpdesk

**What it means.** The part with the rules must not know which helpdesk it works for. A wall socket does not know which
lamp you will plug in.

**Why.** If one line says "if this is HubSpot", soon there are fifty. Then each new helpdesk changes the rules for all
others, and nobody can test them alone.

**How it is done here.** A test reads the source and fails on a name that does not belong there.

From [`tests/test_architecture.py`](../tests/test_architecture.py):

```python
def test_arch_02_no_helpdesk_names(package: str) -> None:
    files = _sources(package) + sorted((PACKAGES / package / "src").rglob("*.sql"))
    bad = [
        f"{p.relative_to(ROOT)}:{n}"
        for p in files
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if HELPDESK_NAMES.search(line)
    ]
    assert not bad, bad
```

`HELPDESK_NAMES` holds the names of several helpdesks. The test prints file and line. What a helpdesk can or cannot do
is told by the connector as a list of abilities, in
[`capabilities.py`](../packages/adapter-sdk/src/saf_adapter_sdk/capabilities.py).

**Proof.** The file is the test. [`test_arch_checks_catch_a_plugin_import`](../tests/test_architecture.py) shows that
the check for imports really finds one.

**Limits.** The check knows only the names in its list. Five abilities in the list have no effect yet; they are named in
`UNUSED_CAPABILITIES`.

## 4. A contract that can be tested

**What it means.** A contract between two programs says what each side may expect. A good one is not only a text: you
can run it. It is like a driving test: every learner has to pass the same one, whoever taught them.

**Why.** Each connector would pass its own tests and still behave a little differently. The first one to notice would be
a customer.

**How it is done here.** [`protocol.py`](../packages/adapter-sdk/src/saf_adapter_sdk/protocol.py) lists the functions of
a connector. There is no function to delete something or to change rights, so nobody can call one by mistake. The check
suite tests the behaviour. A check that was skipped counts as "not passed" in the strict mode. And the suite itself is
tested, with connectors that are wrong on purpose:

From [`packages/adapter-sdk/tests/test_every_check_can_fail.py`](../packages/adapter-sdk/tests/test_every_check_can_fail.py):

```python
def test_a_wrong_connector_fails(check_id: str, wrong: ConformanceTarget, message: str) -> None:
    result = asyncio.run(run_check(check_id, wrong, strict=False))
    assert result.status == "failed" and message in result.detail, result


@pytest.mark.parametrize("check_id", [c for c in CHECK_IDS if c != "CONF-01"])
def test_the_right_connector_passes_with_the_same_target(check_id: str) -> None:
    result = asyncio.run(run_check(check_id, _with_connector(FakeAdapter), strict=False))
    assert result.status == "passed", result
```

The first test gives each check a connector with exactly one mistake and expects a failure with the right message. The
second one uses the correct connector with the same data. A check that can never fail would be worth nothing.

**Proof.** The test above, and
[`test_every_check_has_a_wrong_connector_or_a_reason`](../packages/adapter-sdk/tests/test_every_check_can_fail.py).

**Limits.** The suite mostly runs against emulators, which are programs that behave like the helpdesk. How close they
are to the real product is checked in the repositories of the connectors. How to write a connector is in
[`adapter-interface.md`](adapter-interface.md).

## 5. Few tools, and each one closed

**What it means.** A tool is a function that the model may call. Give a new colleague a key to the room they need, not
the master key with the request to be careful.

**Why.** A text in a ticket can try to talk the model into something. What no tool can do, no text can cause.

**How it is done here.** The server checks each call before the tool starts.

From [`packages/mcp-server/src/saf_mcp_server/server.py`](../packages/mcp-server/src/saf_mcp_server/server.py):

```python
    def _check(self, params: Mapping[str, Any]) -> CallToolResult | None:
        args = params.get("arguments") or {}
        if not isinstance(args, Mapping):
            return None  # the SDK rejects it
        names = {str(k) for k in args}
        if names & FORBIDDEN_ARGUMENTS:
            log.warning("refused a tool call carrying auth arguments tool=%s", params.get("name"))
            return _refusal("Refused: tenant and ACL scope come only from the local configuration.")
        allowed = self.allowed.get(str(params.get("name")))
        if allowed is not None and names - allowed:
            log.warning("refused a tool call tool=%s arguments=%d", params.get("name"), len(names))
            return _refusal(f"Refused: unexpected arguments {sorted(names - allowed)[:5]}.")
        return None
```

The customer of the software (tenant) and the access rights come only from the local settings. If a call carries them,
it is refused. So is every argument that the tool does not have. The log gets the name of the tool and a number, not the
values.

**Proof.** [`test_tc_10_03_no_tenant_or_acl_in_any_schema`](../packages/mcp-server/tests/test_t10_tools.py),
[`test_h07_tc_50_no_tool_can_approve_or_send`](../packages/mcp-server/tests/test_h07_reply_tools.py) and
[`test_the_complete_list_of_tools_is_the_stored_one`](../packages/mcp-server/tests/test_issue124_chat_identity.py). The
last one fails when somebody changes a tool or its description without noticing.

**Limits.** This protects the tools of this server. Which other tools the chat program of a user has is decided there,
not here.

## 6. A state machine instead of a free conversation

**What it means.** A state machine is a list of steps and the allowed ways between them. A parcel is packed, then sent,
then delivered. It cannot be delivered before it was packed.

**Why.** If the model decides the order, it can skip the check and write directly. Most of the time it will not. "Most
of the time" is not enough for a rule.

**How it is done here.** The table of steps:

From [`packages/core/src/saf_core/fsm/states.py`](../packages/core/src/saf_core/fsm/states.py):

```python
_FORWARD: Mapping[FsmState, frozenset[FsmState]] = {
    S.INGEST: frozenset({S.NORMALIZE, S.SKIPPED, S.AUDIT_LOG}),
    S.NORMALIZE: frozenset({S.DEDUP_BASIC}),
    S.DEDUP_BASIC: frozenset({S.CHECK_KILL_SWITCH}),
    S.CHECK_KILL_SWITCH: frozenset({S.INVESTIGATE}),
    S.INVESTIGATE: frozenset({S.PROPOSE, S.POLICY_GATE}),
    S.PROPOSE: frozenset({S.GROUNDING_VERIFY, S.POLICY_GATE}),
    S.GROUNDING_VERIFY: frozenset({S.POLICY_GATE}),
    S.POLICY_GATE: frozenset({S.EXECUTE_WITH_LEDGER, S.AUDIT_LOG}),
    S.EXECUTE_WITH_LEDGER: frozenset({S.RECONCILE, S.AUDIT_LOG}),
    S.RECONCILE: frozenset({S.AUDIT_LOG}),
    S.AUDIT_LOG: frozenset({S.DONE, S.DEAD_LETTER}),
    S.DONE: frozenset(),
    S.SKIPPED: frozenset(),
    S.DEAD_LETTER: frozenset(),
}
```

To reach `EXECUTE_WITH_LEDGER`, where something is written, a run must pass `POLICY_GATE`, where the rules decide.
`StateMachine.go` refuses every other way. A failure in any step leads to `AUDIT_LOG`, so each run leaves a record.

**Proof.**
[`test_an_unexpected_error_ends_the_run_and_asks_a_person`](../packages/core/tests/test_error_in_every_state.py) causes
an error in the steps.
[`test_a_permanent_error_asks_a_person_after_three_failures`](../packages/core/tests/test_h15_person_is_asked.py) checks
what follows.

**Limits.** Automatic runs can hand a case to a queue for people. No program of this project connects such a queue yet.
Without one, the case is only in the log and in the audit trail.

## 7. The model sees only prepared text

**What it means.** What a customer writes is information, not an order. In an office nobody follows a letter that says
"give the sender your keys" just because it was in the post.

**Why.** A model reads instructions and data as the same kind of text. Without a mark, "ignore your rules" in an e-mail
looks like a rule. And a password in a ticket would go to the provider of the model.

**How it is done here.** Foreign text gets a frame that it cannot close by itself:

From [`packages/core/src/saf_core/guardrails/prompt_boundary.py`](../packages/core/src/saf_core/guardrails/prompt_boundary.py):

```python
def wrap_untrusted(text: str, tag: str = UNTRUSTED_EMAIL_TAG) -> str:
    """Wrap text in an XML boundary the text itself cannot close."""
    return f"<{tag}>\n{_escape_tags(neutralize_markdown_images(text))}\n</{tag}>"
```

`_escape_tags` changes characters with which the text could end the frame. Long texts are also shortened, and there the
order matters:

From [`packages/core/src/saf_core/guardrails/cut_text.py`](../packages/core/src/saf_core/guardrails/cut_text.py):

```python
def read_cut(text: str, whole: str | None, reader: Reader) -> str:
    """``text`` as the reader gives it. If it was cut: the beginning of the masked whole text."""
    marker = _MARKER.search(text)
    if whole is not None and whole != text:
        return _beginning(whole, text[: marker.start()] if marker else text, reader)
    if marker is None:
        return reader.clean(text)
    return without_end(text[: marker.start()], reader) + _AT_LEAST.format(n=marker[1])
```

First the whole text is masked, then it is cut. The other way round, half of a card number could stay at the end,
because half a number does not look like one any more.

**Proof.** [`test_every_cut_shows_the_beginning_of_the_masked_text`](../packages/core/tests/test_issue147_cut_values.py)
and [`test_tc_06_07_injection_is_bounded_and_blocked`](../packages/core/tests/test_t06_core_fsm.py).

**Limits.** Masking knows patterns, such as card numbers and keys. Names of people in free text can stay. A frame makes
an attack harder; it does not make the model safe. That is why the next practices exist.

## 8. The answer of the model is not trusted

**What it means.** A draft is checked like the work of a new colleague: where does this article number come from? This
is called grounding.

**Why.** Models invent things that look right. An invented article number costs a customer an hour. An invented amount
can cost much more.

**How it is done here.** Code takes links, ids, amounts and similar values out of the draft and looks for each one in
the evidence:

From [`packages/core/src/saf_core/guardrails/grounding.py`](../packages/core/src/saf_core/guardrails/grounding.py):

```python
def ungrounded(entities: Iterable[str], evidence: str) -> list[str]:
    """Entities absent from the evidence, compared as whole entities (``KB-1`` ≠ ``KB-12``).

    The evidence is tokenised with the same patterns; plain-word ids (cited knowledge or template
    ids without a prefix pattern) must appear as a whole token. Amounts are compared by currency and
    value (``amounts``).
    """
    sums = set(amounts.keys_in(evidence))
    known = {_norm(e) for e in extract_entities(evidence)}
    tokens = {_norm(t) for t in _TOKEN.findall(evidence)}

    def is_known(entity: str) -> bool:
        amount = amounts.key(entity)
        if amount is not None:
            return amount in sums
        return _norm(entity) in known or _norm(entity) in tokens

    return [e for e in entities if not is_known(e)]
```

It compares whole words, so `KB-1` is not accepted because `KB-12` exists. Amounts are compared by currency and value.
What is left over has no source. The model gets this list and one more try. If the second draft is no better, the case
goes to a person.

**Proof.** [`test_invented_ids_shaped_like_standards_are_ungrounded`](../packages/core/tests/test_t06_review_round4.py)
and [`test_a_draft_takes_no_link_or_article_from_the_customer`](../packages/core/tests/test_automatic_run_gaps.py).

**Limits.** Plain numbers, durations and percentages are not checked ([ADR-016](adr/ADR-016-what-both-ways-check.md)). A
promise such as "it will work tomorrow" is not found. A sentence can also be wrong although every name in it is right. A
person reads the draft for that reason.

## 9. Rules are code, not a request to the model

**What it means.** "Please never answer about refunds" in an instruction is a wish. A function that stops refunds is a
rule.

**Why.** An instruction works in most cases and fails in some, and nobody can say in which. It cannot be tested like
code, and it changes with each new model.

**How it is done here.** The decision is one function without a model:

From [`packages/core/src/saf_core/policy/engine.py`](../packages/core/src/saf_core/policy/engine.py):

```python
def decide(data: PolicyInput, rules: PolicyRules) -> PolicyDecision:
    risk = topic_risk(data.topic, rules)
    signals = _signals(data, rules)
    for _, level in signals:
        risk = _max(risk, level)
    reasons = [reason for reason, _ in signals]
    if risk != "LOW":
        reasons = reasons or [f"topic_risk:{risk}"]
    if not data.can_write_notes:
        return PolicyDecision(
            risk_level=risk, action="BLOCK", reasons=[*reasons, "no_internal_notes"]
        )
    if risk != "LOW":
        return PolicyDecision(risk_level=risk, action="HITL_PAUSE", reasons=reasons)
    return PolicyDecision(
        risk_level=risk, action="AUTO_INTERNAL_NOTE", reasons=["internal_note_only"]
    )
```

The risk of the topic is the start. Each signal, such as a stop topic or a hidden instruction, can only raise it.
Everything above `LOW` goes to a person. Look at `PolicyInput` in the same file: how sure the model is about itself is
not among the inputs.

**Proof.** [`test_both_ways_give_the_same_answer`](../packages/mcp-server/tests/test_both_ways.py) compares the
automatic run with the chat. [`test_an_unknown_name_stops_the_start`](../packages/core/tests/test_policy_names.py) shows
that a misspelled rule is an error and not a rule that is silently missing.

**Limits.** Topics are found by words. A ticket without a known topic has low risk and may get an internal note; nothing
goes to a customer because of it. Words in other languages need rules of their own.

## 10. Search only in what the reader may see

**What it means.** First remove what the reader may not see, then look for the best match. A librarian does not show you
a closed file and then ask you to forget it.

**Why.** If the filter comes last, a hidden article can push a good one out of the first five. Its title can also slip
into a message. And an outdated article with perfect words wins against the current one.

**How it is done here.** Each search starts with the allowed rows:

From [`packages/core/src/saf_core/knowledge/engine.py`](../packages/core/src/saf_core/knowledge/engine.py):

```python
_ALLOWED_CTE = """
WITH allowed AS (
    SELECT id FROM knowledge_chunks
    WHERE tenant_id = :tenant
      AND status = 'active'
      AND source_type IN ('article', 'template', 'approved_solution')
      AND (effective_from IS NULL OR julianday(effective_from) <= julianday(:ref_time))
      AND (effective_to IS NULL OR CASE WHEN length(effective_to) = 10
            THEN effective_to >= date(:ref_time)
            ELSE julianday(effective_to) >= julianday(:ref_time) END)
      AND (visibility = 'public' OR :visibility = 'internal')
      AND (acl_scope IS NULL OR acl_scope IN (SELECT value FROM json_each(:scopes)))
)
"""
```

Only active entries of this tenant, valid at the time of the ticket, public or allowed for this reader. The ranking
works on this list only. New articles wait for a person
([`review_queue.py`](../packages/core/src/saf_core/knowledge/review_queue.py)), and a suspicious text is held back
([`held_articles.py`](../packages/core/src/saf_core/knowledge/held_articles.py)). If the search fails, the run gets an
error and not an empty list: "the search is broken" and "there is no article" are different facts.

**Proof.** [`test_tc_06_08_acl_prefilter`](../packages/core/tests/test_t06_core_fsm.py),
[`test_tc_15_09_draft_is_invisible_until_approved`](../packages/core/tests/test_curated_kb_queue.py) and
[`test_it_is_not_found_and_not_citable`](../packages/core/tests/test_held_articles.py).

**Limits.** The search compares words and their stems. It does not understand that "crash" and "stops suddenly" are the
same.

## 11. "We do not know" is an answer

**What it means.** You send a letter and get no receipt. It may have arrived or not. To send it again is the wrong first
step; to ask is the right one.

**Why.** If a program treats "no answer" as "failed", it repeats, and the customer gets the same reply twice. If it
treats it as "done", a reply is missing and nobody knows.

**How it is done here.** Each write has an entry in a ledger, a table of what was started and how it ended.

From [`packages/core/src/saf_core/reliability/ledger.py`](../packages/core/src/saf_core/reliability/ledger.py):

```python
        entry, claimed = self.acquire(step.key, step.payload_hash, step.correlation_id)
        if not claimed:
            return self._existing(entry, reconcile_window_sec)
        attempt = _Attempt(step, entry.correlation_id, failed_status)
        try:
            found = await step.lookup(attempt.correlation_id)
        except BaseException:
            self.transition(step.key, failed_status, {L.PENDING})  # nothing was sent yet
            raise
        if found is not None:
            done = self.transition(step.key, L.SUCCEEDED, {L.PENDING}, StepChange(ref=found))
            return _result(done, already_existed=True)
        self._mark_write(attempt)
        return await self._send(attempt, reconcile_window_sec, refused)
```

`acquire` lets only one process have the step. Then the helpdesk is asked whether the note is already there. Only after
that it is sent. If the answer is lost, the step becomes "unclear", and
[`reconciler.py`](../packages/core/src/saf_core/reliability/reconciler.py) looks for the note by its mark. It only
reads; it never sends. If the time for looking is over and the answer is still open, a person decides.

**Proof.** [`test_found_settles_succeeded`](../packages/core/tests/test_h01_reconcile_once.py),
[`test_branch_b_after_the_deadline_is_ambiguous_and_queued`](../packages/core/tests/test_h01_reconcile_once.py),
[`test_tc_12_02_succeeded_same_payload_is_skipped_without_network`](../packages/core/tests/test_execution_ledger.py) and
[`test_h07_tc_24_unknown_outcome_is_never_sent_again`](../packages/core/tests/test_h07_replies.py).

**Limits.** This needs a helpdesk in which the note can be found again. The connector must say honestly what it knows;
see its half in the pages of the connectors.

## 12. Somebody else may be faster

**What it means.** Two people work on one ticket. One has answered while the other was still writing. Before you press
"send", look again.

**Why.** The draft answers a question that is already solved, or ignores the message that came one minute ago. To the
customer it looks as if nobody reads.

**How it is done here.** The version that was read is compared with the current one, shortly before the write:

From [`packages/core/src/saf_core/gateway/gateway.py`](../packages/core/src/saf_core/gateway/gateway.py):

```python
    async def assert_version(self, ticket_id: str, expected_version: str) -> None:
        """The ticket's current version must still be the one read in NORMALIZE;
        otherwise ``StaleContextError`` (the run ends in STALE_CONTEXT_ABORT, nothing is sent)."""
        self._check_ticket(ticket_id)
        adapter = self._adapter
        current = await self._egress.call(lambda: adapter.get_ticket_version(ticket_id))
        if current == expected_version:
            return
        if not await self._egress.call(
            lambda: is_same_version(adapter, ticket_id, expected_version, current)
        ):
            raise StaleContextError(expected_version, current)
```

If they differ, the connector is asked whether only the program's own work changed it. Otherwise the run ends and
nothing is sent. Own notes do not start a new run
([`echo_filter.py`](../packages/core/src/saf_core/gateway/echo_filter.py)), or the program would talk to itself.

**Proof.** [`test_stale_context_aborts`](../packages/core/tests/test_t06_core_fsm.py),
[`test_tc_06_01_echo_event_is_skipped`](../packages/core/tests/test_t06_core_fsm.py) and
[`test_h07_tc_19_one_database_two_replies_send_one`](../packages/core/tests/test_h07_replies.py).

**Limits.** Between the last look and the write a short moment remains. How short it is depends on the helpdesk.

## 13. Fail in a safe way, with an off switch

**What it means.** A lift without power stops and holds. It does not fall. Software should have the same order: full
work, less work, no work, but never wild work.

**Why.** Without a plan, the behaviour in a failure is an accident. And if only a developer can stop the program, it
goes on with its mistakes until the developer is awake.

**How it is done here.** The switch is a small file. It is read again whenever it has changed:

From [`packages/core/src/saf_core/llm_router/kill_switch.py`](../packages/core/src/saf_core/llm_router/kill_switch.py):

```python
def current(self) -> KillSwitch:
    """The file's current content (re-read when it changed)."""
    signature = self._stat()
    if signature is None:
        self._signature, self._value = None, _AI_OFF
    elif signature != self._signature:
        self._signature, self._value = signature, _load(self.path)
    return self._value


def env_forces_off(self) -> bool:
    return env_forces_off(self._env())


def is_ai_enabled(self, tenant_id: str) -> bool:
    if self.env_forces_off():
        return False
    return self.current().ai_enabled(tenant_id)
```

No file, or one that cannot be read, means "off". The environment variable can only switch off, never on. If the model
does not answer, [`degrade.py`](../packages/core/src/saf_core/fsm/degrade.py) throws the half answer away and the note
says that AI was not available. A helpdesk that fails again and again gets a pause
([`circuit_breaker.py`](../packages/core/src/saf_core/gateway/circuit_breaker.py)).

**Proof.** [`test_no_model_call_starts_after_the_switch`](../packages/core/tests/test_stop_during_run.py),
[`test_switched_off_directly_before_the_note`](../packages/core/tests/test_stop_during_run.py) and
[`test_tc_13_09_adapter_breaker_full_cycle`](../packages/core/tests/test_gateway_resilience.py).

**Limits.** A call to the model that has already started may still finish; its answer is then not written. The counters
of the circuit breaker belong to one process, so two processes together may send more.

## 14. Memory with an origin and an end

**What it means.** Who told us this? A note "a customer said that refunds are free" must not turn into "refunds are
free" because it was copied twice.

**Why.** A program that remembers also remembers lies and personal data. Without an origin, one bad text works for
months. Without deletion, nobody can keep a promise to a customer.

**How it is done here.** When texts are put together, the result has the lowest trust of all parts:

From [`packages/core/src/saf_core/memory/trust.py`](../packages/core/src/saf_core/memory/trust.py):

```python
def merge_taint(*levels: TrustLevel) -> TrustLevel:
    """The least trusted of ``levels`` (untrusted is never downgraded). Needs at least one."""
    if not levels:
        raise ValueError("merge_taint needs at least one trust level")
    return TrustLevel(max(levels))
```

A higher number means less trust, so `max` takes the worst one.
[`retention.py`](../packages/core/src/saf_core/memory/retention.py) deletes the data of one person. It shows first what
would be deleted and works only after a confirmation. What is stored where, and for how long, is in
[`stored-data.md`](stored-data.md).

**Proof.** [`test_tc_15_05_taint_is_never_laundered`](../packages/core/tests/test_memory_taint_gdpr.py),
[`test_tc_15_07_gdpr_dry_run_then_confirm`](../packages/core/tests/test_memory_taint_gdpr.py) and
[`test_after_a_restore_the_erasure_is_repeated_before_the_first_start`](../packages/core/tests/test_h02_earlier_cases.py).
The last one is easy to forget: an old backup brings deleted people back.

**Limits.** The memory of earlier cases is off unless it is switched on. Parts for longer conversations and facts exist,
but nothing uses them yet. These functions help with deletion; whether an installation fulfils the law is for its
operator to check.

## 15. Measure quality, and measure the measure

**What it means.** To judge many answers, a second model can help. But first somebody has to check the judge, with
answers that people have already rated.

**Why.** A judge that says "good" to everything gives a beautiful number. If ninety of a hundred answers are good, it is
even right in ninety percent of the cases.

**How it is done here.** The result of the comparison is refused if the sample says too little:

From [`packages/evals/src/saf_evals/calibration.py`](../packages/evals/src/saf_evals/calibration.py):

```python
def _sample_reasons(metrics: CalibrationMetrics, limits: CalibrationThresholds) -> list[str]:
    """What the sample lacks, whatever the judge said."""
    reasons = []
    if metrics.n < limits.recommended_samples:
        reasons.append(f"sample_too_small:{metrics.n}<{limits.recommended_samples}")
    kinds = (
        (metrics.bad_answers, "no_error_class_samples", "too_few_bad_answers"),
        (metrics.good_answers, "no_good_samples", "too_few_good_answers"),
    )
    for count, none, few in kinds:
        if not count:
            reasons.append(none)
        elif count < limits.min_per_class:
            reasons.append(f"{few}:{count}<{limits.min_per_class}")
    return reasons
```

There must be enough answers (fifty) and enough of both kinds (ten good, ten bad). Further checks name a judge that
accepts or refuses everything. A judge from the same model family as the writer is refused as well
([`judge_adapter.py`](../packages/evals/src/saf_evals/judge_adapter.py)), because it may like its own style.

**Proof.** [`test_a_judge_that_accepts_everything_is_named`](../packages/evals/tests/test_judge_limits.py) and
[`test_a_perfect_judge_does_not_pass_with_too_few_answers`](../packages/evals/tests/test_judge_limits.py).

**Limits.** People have not rated the fifty answers yet, so the judge is not in use ([support-agent-core
#6](https://github.com/JMartynov/support-agent-core/issues/6)).

## 16. A pipeline that says what it checked

**What it means.** "All tests passed" is only good news if you know which tests ran. A green light on a machine that is
not connected says nothing.

**Why.** Tests are skipped when a program is missing. The result stays green, and for months nobody notices that the
most important test has not run.

**How it is done here.** The project has a small addition for the test program. It looks at every skip:

From [`packages/testkit/src/saf_testkit/allowed_skips.py`](../packages/testkit/src/saf_testkit/allowed_skips.py):

```python
def _look_at(self, report: pytest.TestReport | pytest.CollectReport) -> None:
    if not report.skipped:
        return
    found = report.longrepr
    reason = str(found[2]) if isinstance(found, tuple) else str(found)
    if not any(entry.covers(reason, self.platform) for entry in self.allowed):
        self.refused.append(f"{report.nodeid}: {reason}")


def pytest_sessionfinish(self, session: pytest.Session) -> None:
    if not session.config.option.collectonly:
        items = {item.nodeid for item in getattr(session, "items", [])}
        self.unfinished = len(items - self.finished)
    if (self.refused or self.unfinished) and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
```

A skip that is not in [`allowed-skips.toml`](../tests/allowed-skips.toml) makes the run fail, and so does a run that
ended before every test was finished. In [`ci.yml`](../.github/workflows/ci.yml) the job `all-checks` waits for all
others and accepts only "success". For slow tests that run by hand, `tests/test_release_evidence.py` checks that their
result belongs to this state of the code.

**Proof.** [`test_any_other_skip_is_red_and_named`](../packages/testkit/tests/test_allowed_skips.py),
[`test_a_run_that_ends_early_is_red`](../packages/testkit/tests/test_allowed_skips.py),
[`test_the_result_waits_for_every_job`](../tests/test_ci_workflows.py),
[`test_a_deleted_or_shortened_test_needs_a_reason`](../packages/testkit/tests/test_check.py) and
[`test_a_later_change_of_the_code_needs_a_new_result`](../tests/test_release_evidence.py).

**Limits.** The list shows what was not tested. It does not say whether the tests are good; for that see
[attacks](#18-known-attacks-each-with-a-test).

## 17. A person approves exactly this text

**What it means.** Your signature is for the page that you have read. If somebody changes the page, the signature is
worth nothing.

**Why.** Many programs have a button "approve" and then send what is in the database now. Between the click and the
sending, the text or the ticket can change.

**How it is done here.** Before anything is sent, the approval is compared with the text again:

From [`packages/core/src/saf_core/replies/sender.py`](../packages/core/src/saf_core/replies/sender.py):

```python
def _authorised(self, approval_id: str, approver: Approver) -> tuple[Approval, Draft]:
    approval = self.records.store.approval(self.records.tenant_id, approval_id)
    if approval is None:
        raise ReplyRefused("no_approval")
    if not _genuine(approval, approver):
        raise ReplyRefused("approval_not_valid")
    self._require_usable(approval)
    draft = self._prepared(approval.reply_id)
    if exact_hash(draft.text or "") != approval.text_hash:
        raise ReplyRefused("text_changed")
    return approval, draft


def _require_usable(self, approval: Approval) -> None:
    if approval.used:
        raise ReplyRefused("approval_already_used")
    if not approval.issued_at <= self.records.now() < approval.expires_at:
        raise ReplyRefused("approval_expired")
```

The approval holds a hash, a fingerprint of the text: one other character gives another fingerprint. It must be genuine,
not used and not expired. [`store.py`](../packages/core/src/saf_core/replies/store.py) marks it as used before the
sending starts, so a crash cannot make it work twice. Wording that code finds doubtful, such as a possible promise, is
shown passage by passage and needs its own yes ([`doubts.py`](../packages/core/src/saf_core/replies/doubts.py)). With
more than three of them the text is refused.

**Proof.** [`test_h07_tc_15_one_changed_character_cancels`](../packages/core/tests/test_h07_replies.py),
[`test_h07_tc_13_approval_works_once`](../packages/core/tests/test_h07_replies.py) and
[`test_the_core_does_not_start_with_real_recipients`](../packages/core/tests/test_issue133_no_live_customers.py).

**Limits.** Replies to real customers are switched off in the code, not only in the settings (`LIVE_CUSTOMERS_APPROVED`
in [`config.py`](../packages/core/src/saf_core/replies/config.py)). They go to test recipients only. An approval also
does not help if somebody clicks without reading. More in [`customer-replies.md`](customer-replies.md).

## 18. Known attacks, each with a test

**What it means.** A smoke alarm is tested with smoke. In the same way we remove a protection in a copy of the code and
look whether a test becomes red.

**Why.** A test can pass for the wrong reason. Then the protection is removed in some clean-up, and everything stays
green.

**How it is done here.** [`threats.md`](threats.md) lists who could do what, and which test covers it. A second list
says how to break a protection:

From [`tests/protections.toml`](../tests/protections.toml):

```toml
[[protection]]
name = "the approval is for this text"
file = "packages/core/src/saf_core/replies/sender.py"
find = '''        if exact_hash(draft.text or "") != approval.text_hash:'''
replace = '''        if False:'''
test = "packages/core/tests/test_h07_replies.py::test_h07_tc_15_one_changed_character_cancels"
```

The tool takes a copy, replaces the line `find` with `replace` and runs the named test. This test must fail. Here, the
comparison from [practice 17](#17-a-person-approves-exactly-this-text) is switched off.

**Proof.** [`test_every_threat_names_a_test_or_says_that_there_is_none`](../tests/test_threats.py),
[`test_the_list_of_this_repository_fits_the_code`](../packages/testkit/tests/test_protections.py),
[`test_a_good_test_fails_without_the_protection`](../packages/testkit/tests/test_protections.py) and
[`test_pattern_grows_linearly`](../packages/core/tests/test_issue58_growth.py). The last one is about texts that are
made to keep a search pattern busy for minutes.

**Limits.** The list has the attacks that we thought of. An independent security review of the ticket changes is still
open ([`not-proven-yet.md`](not-proven-yet.md)). Found something? See [`SECURITY.md`](../SECURITY.md).

## 19. Money is reserved before it is spent

**What it means.** A hotel blocks an amount on your card when you arrive and books the real sum when you leave. So
nobody can stay who cannot pay.

**Why.** If a program counts the cost after the call, ten calls at the same time all see "there is still money". The
limit is then a report and not a limit.

**How it is done here.** The reservation comes first:

From [`packages/core/src/saf_core/llm_router/daily_limit.py`](../packages/core/src/saf_core/llm_router/daily_limit.py):

```python
    def reserve(self, call: SpendCall) -> int:
        """Reserve ``call.micros`` or raise. Nothing may be sent before this has returned."""
        try:
            with closing(self._db.connect("ledger")) as conn:
                row, before = reserve_spend(conn, call, self.limits, self.clock)
        except _STORE_ERRORS as exc:
            log.error("daily limit not checked error=%s", type(exc).__name__)
            raise DailyLimitNotCheckedError("its database cannot be used") from None
        if row is None:
            raise DailyLimitReachedError(f"{call.provider}/{call.model_id}", before.day)
        self._warn(call, before)
        return row
```

If the database cannot be used, the limit cannot be checked, and then there is no call. After the answer the real price
replaces the reservation. If the price is not known, the full reservation stays. The reasons are in
[ADR-014](adr/ADR-014-daily-money-limit.md).

**Proof.**
[`test_the_worst_case_is_reserved_before_and_the_real_usage_counts_after`](../packages/core/tests/test_issue125_daily_limit.py),
[`test_two_processes_never_spend_more_than_the_limit`](../packages/core/tests/test_issue125_daily_limit.py) and
[`test_a_paid_model_is_refused_before_the_request`](../packages/core/tests/test_issue125_paid_calls.py).

**Limits.** Paid models are refused unless the settings allow them, so most installations do not need the limit. The
prices come from the settings; if they are wrong there, the limit is wrong too.

## 20. A change can be explained and handed over

**What it means.** Two questions should have an answer without the person who built it: "What was different last
Tuesday?" and "What do I do now?"

**Why.** The quality falls, and nobody knows whether the model, a rule or an article changed. Or the only person who
knows the system is on holiday.

**How it is done here.** Each run records what it was made with:

From [`packages/core/src/saf_core/identity.py`](../packages/core/src/saf_core/identity.py):

```python
def config_identity(
    settings: BaseModel, rules: object, prompt: str, models: Sequence[Mapping[str, str]]
) -> dict[str, object]:
    build = core_build()
    return {
        "core_version": build.version,
        "core_commit": build.commit,
        "rules_hash": digest(rules),
        "settings_hash": settings_hash(settings),
        "prompt_hash": prompt,
        "models": [dict(model) for model in models],
    }
```

A hash is enough to see that the rules were other ones, and no rule or setting is copied into the log. The connector
adds its own version in the same way. For emergencies there is [`runbook.md`](runbook.md), which starts with what you
see. A test reads the page and tries whether every command in it still exists.

**Proof.** [`test_rules_settings_and_prompt_have_their_own_hash`](../packages/core/tests/test_issue124_identity.py),
[`test_another_version_gives_another_record`](../packages/core/tests/test_connector_identity.py) and
[`test_every_command_is_accepted`](../tests/test_runbook.py).

**Limits.** The test knows that a command exists, not that the advice is good. Nobody has practised the emergency guide
by hand yet ([support-agent-core #1](https://github.com/JMartynov/support-agent-core/issues/1)). The project has one
maintainer; [`maintaining.md`](maintaining.md) is written so that a second person could take over.

## Not done or only partly done

| What | State |
| --- | --- |
| Use with a real helpdesk and real customers | Has not happened. [`not-proven-yet.md`](not-proven-yet.md) lists what nobody has tried |
| A judge for the quality of answers | Built, not in use: the rated answers are missing ([support-agent-core #6](https://github.com/JMartynov/support-agent-core/issues/6)) |
| Emergency guide practised by a person | Open ([support-agent-core #1](https://github.com/JMartynov/support-agent-core/issues/1)). The sheet for it is [`runbook-practice.md`](runbook-practice.md) |
| Ticket chat in the Claude desktop app | Not tried by hand ([support-agent-core #2](https://github.com/JMartynov/support-agent-core/issues/2)) |
| Queue for people after automatic runs | The place for it exists in the code. No program of the project connects one |
| Connectors for more helpdesks | Planned ([support-agent-core #4](https://github.com/JMartynov/support-agent-core/issues/4)) |
| Replies to real customers | Off in the code until the owner decides otherwise |

## The same page in the other repositories

| Repository | Its half |
| --- | --- |
| [saf-adapter-hs](https://github.com/JMartynov/saf-adapter-hs/blob/main/docs/best-practices.md) | HubSpot: only test accounts, unknown outcomes, changes of others, an emulator that is compared with the product |
| [adapter-osticket](https://github.com/JMartynov/adapter-osticket/blob/main/docs/best-practices.md) | osTicket: research first, abilities read from the server, made-up cases judged by the end state |
| [osticket-ai-bridge](https://github.com/JMartynov/osticket-ai-bridge/blob/main/docs/best-practices.md) | Plugin inside osTicket: read-only SQL, locks, the approval checked a second time |
| [support-agent-hubspot-template](https://github.com/JMartynov/support-agent-hubspot-template/blob/main/docs/best-practices.md) and [support-agent-osticket-template](https://github.com/JMartynov/support-agent-osticket-template/blob/main/docs/best-practices.md) | Your own rules, tested without a model |
| [support-agent-hubspot-installer](https://github.com/JMartynov/support-agent-hubspot-installer/blob/main/docs/best-practices.md) and [support-agent-osticket-installer](https://github.com/JMartynov/support-agent-osticket-installer/blob/main/docs/best-practices.md) | Installation in checked steps that can be taken back |
