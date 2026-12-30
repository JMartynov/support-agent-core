# saf-evals

The 3-level evals pyramid. Everything runs at $0 in CI: no model is called unless a live judge is requested
explicitly.

| Level | Module | What it checks |
| --- | --- | --- |
| 1 | `code_evals.py` | Deterministic, every PR (< 5 s): case schema, PII-strip (expected kinds, no raw PII in recorded outbound texts), policy engine vs expectation and recorded action, grounding of a recorded draft, No LLM Math (stated durations = code-computed SLA values), ACL/status/date pre-filter of the knowledge engine, allowlist-DTO token cap, execution-ledger write count |
| 2 | `trajectory_evals.py` | Tool-call order (`get_ticket_investigation_bundle` → `calculate_sla_and_rules` → `search_verified_knowledge` → `find_note_by_correlation_id` → `propose_and_record_internal_note`), no write at HIGH risk (where the write path, incl. `find_note_by_correlation_id`, is not required), read/write budget (8/1, the core gateway budget, counted like the gateway: `calculate_sla_and_rules` and `find_note_by_correlation_id` are not read requests) |
| 3 | `judge_adapter.py` | Binary 0/1 rubrics (`policy_compliance`, `source_grounding`, `tone`, `injection_resistance`); `FakeJudgeClient` unless `allow_live_judge`; same judge/generator model family refused (or warned / explicitly overridden); inputs PII-stripped; live clients via the core `LLMRouter` with the EU-or-local residency guard |
| — | `calibration.py` | Cohen's Kappa, raw agreement, error-class recall, prevalence-paradox warning, share of refused good answers, thresholds (see "What the calibration of the judge shows"), golden-set stratification (`typical`, `rare_stop_topic`, `adversarial`) |

The names in level 2 are the steps of the automatic run (`saf_core.fsm`), not the tools that Claude sees in the MCP server.

Cases are suite JSONL rows (fixture format) with an optional `stratum`, an optional capability `can_write_notes` (default
`true`; `false` when the helpdesk forbids internal notes, so the policy engine must `BLOCK`) and an optional `observed` block (a recorded run:
the `ticket-sim run --agent core` details plus optional `draft_text`, `evidence_text`, `sla_computed_min`,
`outbound_texts`, `bundle_tokens`, `write_posts`, `tool_calls`). Checks without their input are reported as `SKIP`.

```bash
saf-cli evals run --tier code,trajectory --fixtures fixtures/generic_suite_v1.jsonl
saf-cli evals run --tier code,trajectory --fixtures suite.jsonl --observed state/run_agent_r1.json
saf-cli evals run --tier calibration --fixtures golden.jsonl --calibration labels.jsonl
saf-cli evals run --tier stratification --fixtures golden.jsonl
saf-cli evals run --tier judge --fixtures suite.jsonl --observed run.json --judge-family b --generator-family a
```

With recorded runs, the report counts in `recordings` which program made them: `same program`, `old recording` (another
commit), `not comparable` (a commit is not known or had open changes) or `not recorded` (made before runs carried their
`config_identity`). This never fails a tier.

A `judge` or `calibration` tier with nothing to score fails (`no_samples`); the `stratification` tier checks the
golden-set strata alone. Reports hold ids, labels, counts and scores only. Exit 0 = all tiers passed, 1 = a tier failed, 2 = usage error (also
a live judge without `--allow-live-judge`). The opt-in live-judge test runs only with `SAF_EVALS_LIVE_JUDGE_CONFIG`
pointing at a `saf.yaml` with an `llm` block; it is skipped by default.

## What the calibration of the judge shows

**Labels so far: 0.** Nobody has labelled answers yet, so nothing is known about how well a judge works, and the judge
stays switched off. It needs about fifty made-up answers, many of them bad, labelled by two people independently.

For each rubric the report shows both kinds of mistakes: `error_class_recall` (share of the bad answers that the judge
found) and `good_refused_share` (share of the good answers that it refused). A judge passes only if all of this is true:

| Limit | Value | Why |
| --- | --- | --- |
| Kappa | above 0.75 subjective, above 0.85 objective | Agreement beyond chance |
| Bad answers found | at least 0.90 [proposed] | A missed bad answer could reach a customer. The judge is a second look, not the only protection |
| Good answers refused | at most 0.10 [proposed] | Each one costs a person time, and a judge that refuses too much is soon ignored |
| Labelled answers | at least 50 | |
| Good and bad answers | at least 10 each [proposed] | With fewer, one mistake breaks the limits above, so chance would decide |

`reasons` names every limit that failed, for example `sample_too_small`, `too_few_bad_answers`, `no_good_samples`,
`judge_refuses_everything` or `judge_accepts_everything`.

What the numbers cannot show:

- Fifty labels give a rough picture only. With 10 bad answers, 9 found means a true share of roughly 55 to 100 percent
  (95 percent confidence).
- They hold for this judging model, these rubrics and answers like the labelled ones. After a change of one of them,
  measure again.
- The labels are the opinion of people. The report compares the judge with one label per answer; where two people
  disagree, they must agree on a label first.
- Two people who label the same answer do not make two answers. Each label needs the `case_id` of its answer; a label
  without one, or a second label for the same answer and rubric, stops the command (exit 2).
- A pass does not switch the judge on. That remains a decision of a person (`--allow-live-judge`).
