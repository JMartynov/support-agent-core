# ADR-014 — A daily limit for paid model calls

- **Status:** Proposed. The code exists; no configuration uses it.
- **Date:** 2026-12-26
- **Decide again:** before the first paid model call.
- **Decided by the owner:** paid model calls are refused by default, and a limit comes before the first paid call
  (2026-12-24).
- **Not decided by the owner:** the amount, the use of the new setting, and everything marked as proposed below, with a
  number from the list of open proposals.

## Context

Each run has limits, but a thousand runs have none. A mail loop at night could open 2,000 tickets, and each would stay
inside its own limit. Until now every call that may cost money is refused, or, with one setting, allowed without a limit.

## Decision

`llm.paid_calls` gets a third value. The default `refused` and `allowed_without_limit` stay as they are.

| Value | A model that may cost money |
| --- | --- |
| `refused` (default) | is never called |
| `allowed_with_daily_limit` | is called only after the highest possible cost of this call was reserved |
| `allowed_without_limit` | is called; `llm.daily_limit` next to it stops the start, because it would protect nothing |

1. **At start** the program refuses `allowed_with_daily_limit` without a complete `daily_limit`, without a price above
   zero for each paid model, with two different currencies, or with a database it cannot open.
2. **Before each request** the worst case is written to the table `model_spend`. The sums are read and the row is written
   in one `BEGIN IMMEDIATE` transaction with `synchronous=FULL`. A retry and a fallback are requests of their own.
   This happens in a worker thread. A run that is cancelled during it sends nothing, and a reservation that is written
   stays; a settlement that was started is finished.
3. **The worst case** is every byte of the request counted as one token, plus 500 tokens for what the provider adds
   [proposed P-24], at the highest input price of the model (plain, cached, cache written), plus the maximum length of
   the answer at the output price. A request above 200,000 bytes is refused [proposed P-23].
4. **After the answer** the token counts of the provider replace the reservation, also when they are higher. If they are
   missing or make no sense, or after a timeout, an error or a crash, the full reservation stays for the day
   [proposed P-26]. Every HTTP error counts too, although many providers do not charge for them.
5. **The day** is the UTC day. It never goes back: a clock that is moved back stays in the latest day in the table.
6. **Two limits:** one for each tenant and one for all tenants of the database together. Without a value of its own the
   second is the same as the first [proposed P-25], so that many tenants are not many budgets.
7. **No money left:** the next model of the chain is tried, for example a local one. If none may be called, the run writes its
   note without AI, with the flag `daily_limit_reached`, and its one audit record has the code `DAILY_LIMIT_REACHED`.
   Nothing is repeated.
8. **The limit cannot be checked:** no call. The flag is `daily_limit_not_checked`, and a person gets the ticket
   [proposed P-27], because something is broken. This also holds when another model of the chain had no money left.
9. **Warning:** one line in the log for each tenant, day and process at 80 % [proposed P-22].

Amounts are whole millionths of the currency in the configuration (`Decimal` there). There is no conversion.

## What the limit cannot do

- It counts what this program knows. Wrong prices in the configuration give a wrong limit. Fees for each request, taxes,
  higher prices for long texts or for a region must be part of the configured price.
- It trusts the provider's token counts and that the provider keeps the maximum length of the answer. If an answer costs
  more than reserved, it is counted afterwards, but that money is already spent.
- One database is one budget. Another database, a deleted one or a restored older copy is another budget. The same key in
  another program is not seen at all.
- A clock that is moved **forward** starts the next day early. Back at the right time, no further budget follows until
  that day is over.
- A higher amount in the configuration counts after a restart, on the same day. Processes with different amounts each
  use their own.
- `local_hosts` is a statement of the operator. A listed proxy to a paid model is not noticed.
- The engineer's own Claude in the chat is not a call of this program.

The limit at the provider (a budget or prepaid credit for the key) therefore stays necessary as the second barrier.

## Considered options

| Option | Why not |
| --- | --- |
| Add up the costs in `workflow_runs` | They are known only after the call, are missing for failed calls and are stored as floating point numbers |
| A counter in memory | Lost at a restart, not shared by processes |
| Only the limit at the provider | Not every provider has a hard one; it stays as the second barrier |
| A limit for each requester | Punishes a customer with many reports during an outage (left out in the issue) |

## Consequences

- Good: the money of a day is a known number, also with parallel runs and after a crash.
- Bad: reservations are higher than real costs, and failed calls count in full. During an outage of the provider the
  budget can be used up without an answer. Then notes are written without AI until midnight UTC.
- The database schema becomes version 3. An older program refuses the database afterwards; make a backup first.
- Rows of `model_spend` cannot be deleted. They contain the tenant, the model and amounts, no ticket and no person.
- A cloud model through Ollama cannot be used with the limit: that request has no maximum for the answer.
- The live judge of the evals names no tenant and is refused with this setting.

## Confirmation

`packages/storage-sqlite/tests/test_model_spend.py` and `packages/core/tests/test_issue125_daily_limit.py`: threads and
separate processes at the limit, a process that dies during a call, unknown usage, a locked, damaged and deleted
database, a clock that is moved back. `test_issue125_paid_calls.py`: the default stays refused.
