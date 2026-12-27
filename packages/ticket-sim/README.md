# saf-ticket-sim

Generic ticket simulator harness over adapter plugins (T-05). Skeleton created by T-02.

`ticket-sim run|all --agent core --agent-config saf.yaml [--llm fake|config]` runs the saf-core FSM (T-06) over the
seeded tickets instead of the smoke note. Install with the `agent` extra. Per-case details are written to
`<state-dir>/run_agent_<run_id>.json` (ids, actions, topics, flags and the `config_identity` of the program that ran; no ticket text).
