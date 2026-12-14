# Job 017 — Deterministic paper-trading controls

Status: **Core controls implemented and verified** in `src/controls.py` with `tests/check_controls.py` (originally designed and audited in Taskboard job #17, 3/3 tasks APPROVED). **Phase 1 integration implemented on mocked data:** `src/controls.py` remains 100% import-free and is now wired into `deterministic_gate_node` (`src/graph_nodes.py`), alongside `evaluate_compliance` (`src/compliance.py`), the deterministic paper-execution stub `execute_paper_orders` (`src/paper_executor.py`), `human_approval_node` (`interrupt()` strict boolean validation), and the `SqliteSaver`-backed minimal (`src/graph_minimal.py`) and 5-agent committee (`src/agents.py`, `src/graph_committee.py`) workflows on synthetic fixtures (`src/fixtures.py`). Live IBKR `ib_async` broker execution, persistent SQLite audit ledger tables, live data connectors, and Finance Hermes / Telegram wiring remain **Proposed / unimplemented (Phase 2–4)**.

## Why this exists

`DECISIONS.md` (2026-10-05) excludes autonomous execution unless it arrives as a separately authorized scope change with risk controls. Job #17 is that scope change, limited to one slice: the LLM proposes a portfolio, deterministic Python decides whether it may proceed, and a human has the final gate. Nothing is sent to a broker.

## Control chain

```text
LLM proposal
   -> validate_proposal      (shape and limits)
   -> check_risk_limits      (risk guardrails)
   -> compliance gate        (external result)
   -> route_decision         (ordering and precedence)
   -> human approval         (boolean in state, not prose)
   -> paper fill
```

A step may reject and send the proposal back. Risk precedes compliance, and compliance precedes human approval, so an unsafe proposal cannot be waved through by approving it early.

## Contracts

### `validate_proposal(proposal, max_position=0.05, max_gross=1.0)`

Returns `{'ok': bool, 'errors': list[str], 'positions': dict}`.

- `ValueError` for a malformed proposal, missing `cash`/`positions`, non-real `cash` (bool excluded), negative cash, non-dict `positions`, or a non-real weight.
- Business breaches accumulate instead of raising: a negative weight, any weight above `max_position`, or gross exposure above `max_gross`. Every breach is reported.
- The default concentration cap is literally `0.05`; an explicit limit is honoured exactly.
- Returns a fresh normalized copy of the weights and never mutates the input.

### `check_risk_limits(portfolio, limits)`

Returns `{'passed': bool, 'violations': list[str], 'metrics': dict}`.

- Enforces `max_position`, `max_gross`, and `min_cash` only when supplied.
- Malformed input, non-dict/empty positions, and non-numeric or negative weights raise `ValueError`.
- A negative cash weight is a violation, not an exception.
- All violated rules are reported at once; inputs are not mutated.

### `route_decision(state)`

Returns one of `risk_rejected`, `compliance_rejected`, `awaiting_human_approval`, `paper_execute`.

- `risk_passed`, `compliance_passed`, and `human_approved` are required strict booleans; missing or non-boolean values raise `ValueError`.
- Precedence is risk, then compliance, then human approval.

All three are import-free, pure functions with no I/O.

## Decisions taken during audit

- **2026-11-29 — the spec wins over the workaround.** The first `validate_proposal` submission passed its own checks while treating the default cap as `0.5`. The auditor rejected it because both `0.5` weights breach the specified `0.05` default. The human fund manager kept `0.05`, the contradictory check was replaced with a `0.05` boundary case, and the compatibility shim was removed rather than redefining the default.
- **2026-11-29 — report every breach, not the first one.** A rejected proposal should explain all of its problems in one pass.
- **2026-11-29 — fresh copies.** Every returned structure is new, so callers cannot mutate the caller's state through the result.

## Audit trail

| Task | Function | Outcome |
| --- | --- | --- |
| #55 | `validate_proposal` | rejected once (spec/check contradiction), revised, APPROVED |
| #56 | `check_risk_limits` | APPROVED |
| #57 | `route_decision` | APPROVED |

A passing check output alone did not decide any of these; the auditor traced the code against the spec each time.

## Not done (Phase 2–4 Remaining)

Phase 1 has wired `src/controls.py` (`validate_proposal`, `check_risk_limits`, `route_decision`) into LangGraph (`src/graph_nodes.py`, `src/graph_minimal.py`, `src/graph_committee.py`), `src/compliance.py`, and the offline `src/paper_executor.py` stub with `SqliteSaver` checkpoints on synthetic data. Still unimplemented: live `AI_Finance_automation` / News / SEC / FRED connectors, live LLM provider adapter wiring, Finance Hermes Bot MCP/webhook/Telegram approval bridge, persistent SQLite audit/execution ledger tables beyond LangGraph checkpointing, and live/paper IBKR `ib_async` broker execution.

## Next step

Keep `src/controls.py` unchanged and 100% import-free as Phase 2–4 add live read-only connectors (`AI_Finance_automation`, IBKR Paper `readonly=true`, News/SEC/FRED), the Finance Hermes Bot Telegram approval bridge, and the `ib_async` paper-execution adapter replacing the Phase 1 stub.
