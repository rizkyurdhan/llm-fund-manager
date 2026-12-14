# Architecture

## Status

Phase 1 (Minimal LangGraph Core & Mocked 5-Agent Committee) is implemented on offline synthetic data. **Implemented today:** deterministic portfolio snapshot calculations ([`src/portfolio_snapshot.py`](../src/portfolio_snapshot.py)), pure import-free Job 017 paper-trading controls ([`src/controls.py`](../src/controls.py)), Phase 1 typed state schemas ([`src/schemas.py`](../src/schemas.py)), pluggable LLM interface with offline mock, redaction, and citation validation ([`src/llm.py`](../src/llm.py)), deterministic compliance and paper-execution stubs ([`src/compliance.py`](../src/compliance.py), [`src/paper_executor.py`](../src/paper_executor.py)), synthetic offline fixtures ([`src/fixtures.py`](../src/fixtures.py)), minimal vertical slice ([`src/graph_nodes.py`](../src/graph_nodes.py), [`src/graph_minimal.py`](../src/graph_minimal.py)) and 5-agent committee ([`src/agents.py`](../src/agents.py), [`src/graph_committee.py`](../src/graph_committee.py)) `StateGraph` workflows backed by `langgraph-checkpoint-sqlite` (`SqliteSaver`), their verification checks, and Docker baseline-check packaging. **Proposed / unimplemented:** live `AI_Finance_automation` read connector, live IBKR `ib_async` Gateway connector, live News/SEC/FRED API tools, live LLM provider adapter wiring beyond the pluggable `LLMClient` interface, Finance Hermes Bot MCP/webhook/Telegram loop, and persistent SQLite audit/ledger tables beyond LangGraph checkpointing.

## System boundary

```text
                        ┌────────────────────────────────────┐
                        │     YOU (Final Decision Maker)     │
                        │     Telegram / CLI (Proposed)      │
                        └─────────────────▲──────────────────┘
                                          │ Approve / Reject / Q&A
                        ┌─────────────────▼──────────────────┐
                        │   Dedicated Finance Hermes Bot     │
                        │  (Telegram + Webhook + MCP — P3)   │
                        └─────────────────▲──────────────────┘
                                          │ Proposals, Briefings, Decisions
┌─────────────────────────────────────────▼──────────────────────────────────────────┐
│                  llm-fund-manager (LangGraph Runtime — Phase 1)                    │
│                                                                                    │
│  1. DATA & CONTEXT TOOLS (Phase 1: src/fixtures.py; Phase 2 Live: Proposed)        │
│     • AI_Finance_automation  -> household cash, ERPNext balances, non-IBKR assets  │
│     • IBKR API (ib_async)    -> live/paper positions, buying power, quotes         │
│     • Reliable News/Info API -> ticker news, SEC EDGAR filings, FRED macro/FX      │
│                                                                                    │
│  2. NON-DETERMINISTIC AGENT TEAM (Implemented on Mocked Data / Pluggable LLM)      │
│     • Minimal slice (src/graph_minimal.py): research_and_propose                   │
│     • 5-agent committee (src/agents.py, src/graph_committee.py):                   │
│       CFO + Macro/News + Fundamental (parallel) -> Skeptic -> Portfolio Manager    │
│                                                                                    │
│  3. DETERMINISTIC CONTROL & HUMAN GATE (Implemented — Phase 1)                     │
│     • validate_proposal -> check_risk_limits -> evaluate_compliance -> route_decision │
│     • LangGraph SqliteSaver checkpointer pauses at interrupt() for human approval  │
│                                                                                    │
│  4. PAPER STUB & LIVE BROKER EXECUTION (Stub Implemented; IBKR & Ledger Proposed)  │
│     • Resumes ONLY on strict boolean human_approved=True                           │
│     • Phase 1: src/paper_executor.py deterministic stub (cash/LMT/notional caps)   │
│     • Phase 4 (Proposed): IBKR Paper/Live adapter + persistent SQLite audit ledger │
└────────────────────────────────────────────────────────────────────────────────────┘
```

`llm-fund-manager` does not replace `AI_Finance_automation`, ERPNext, or IBKR as systems of record for accounting or brokerage settlement.

## Components

- **Portfolio, control & compliance core *(Implemented)*:** `src/portfolio_snapshot.py` (ownership/instrument `Decimal` snapshots), `src/controls.py` (import-free, pure deterministic proposal validation, risk limits, and strict gating precedence), `src/compliance.py` (`evaluate_compliance` deterministic rules), and `src/schemas.py` (JSON-serializable `FundState` and validation helpers).
- **Pluggable LLM & offline synthetic fixtures *(Implemented for Phase 1)*:** `src/llm.py` (`LLMClient`, `LLMConfig`, `MockLLMClient`, `build_llm_client`, `redact_for_llm`, `index_valid_evidence`, `validate_citations`) and `src/fixtures.py` (synthetic household/portfolio/evidence/policy fixtures); live provider adapter wiring remains **Proposed**.
- **LangGraph minimal & 5-agent committee workflows *(Implemented on Mocked Data)*:** `src/graph_nodes.py` (`prepare_context_node`, `make_research_and_propose_node`, `deterministic_gate_node`, `human_approval_node`, `paper_execute_node`, `no_action_node`, `rejected_terminal_node`), `src/graph_minimal.py` (`build_minimal_graph`, `run_minimal_cycle`, `resume_minimal_cycle`), `src/agents.py` (5-agent committee nodes), and `src/graph_committee.py` (`build_committee_graph`, `run_committee_cycle`, `resume_committee_cycle`), backed by `langgraph-checkpoint-sqlite` (`SqliteSaver`) for `interrupt()` pause/resume across restarts.
- **Deterministic paper-execution stub *(Implemented for Phase 1)*:** `src/paper_executor.py` (`execute_paper_orders`) enforcing kill switch, strict boolean `human_approved`, `route_decision` precedence, cash-account-only, limit-orders-only, eligible instruments (`equity`/`etf`), per-order/daily notional caps, atomic batch rejection, and `client_order_id` idempotency.
- **Read-only upstream connectors *(Proposed — Phase 2)*:**
  - `AI_Finance_automation` connector reading validated household cash, monthly surplus, liabilities, and non-IBKR holdings from exports or read-only ERPNext endpoints.
  - `IBKR` adapter (`ib_async` over local IB Gateway) reading positions, cash, and quotes (`127.0.0.1:4002` paper default).
  - Market & news tools (SEC EDGAR, FRED, Finnhub/FMP, on-demand web search) returning structured, URL-cited records.
- **Hermes / Telegram bridge *(Proposed — Phase 3)*:** lightweight MCP server exposing read-only portfolio/proposal inspection plus explicit `approve_proposal` / `reject_proposal` actions, paired with signed outbound webhooks to notify the dedicated Finance Hermes Bot whenever a run hits `interrupt()`.
- **IBKR execution & persistent audit ledger *(Proposed — Phase 4)*:** `ib_async` paper/live order submission adapter and dedicated SQLite ledger tables (beyond LangGraph's `SqliteSaver` checkpointing) storing committee runs, evidence citations, deterministic risk outputs, human authorization metadata, and idempotent order records.
- **Docker runtime *(Baseline implemented for checks)*:** `Dockerfile` and `compose.yaml` run with a read-only root filesystem, dropped capabilities, `no-new-privileges`, `tmpfs` `/tmp`, and explicit `./data` and `./reports` host mounts, executing the zero-dependency baseline checks (`tests/check_portfolio_snapshot.py`, `tests/check_controls.py`).

## Trust boundaries

1. **Untrusted data:** external news articles, SEC filings, web search snippets, Drive/ERPNext data, IBKR market strings, and LLM outputs are untrusted data and can never directly execute code, change risk limits, or submit orders.
2. **Cross-project credential isolation:** `AI_Finance_automation` holds ERPNext write credentials for bookkeeping; `llm-fund-manager` holds only read-only accounting access plus IBKR credentials (paper/readonly by default). Credentials never cross services or enter prompts/Git.
3. **Deterministic precedence:** `src/controls.py` runs *before* human approval (`risk -> compliance -> human_approved`) so early approval cannot bypass risk or compliance failures.
4. **Telegram & webhook boundary:** the dedicated Finance Hermes Bot is locked to `TELEGRAM_ALLOWED_USER_ID`, webhooks are authenticated via `HERMES_WEBHOOK_SECRET`, and only an explicit boolean approval resumes `interrupt()`.
5. **Paper vs. live boundary:** IBKR defaults to paper (`4002`) and `readonly=true`; live order submission (`4001`) requires separate explicit configuration and unlock criteria.

## Data flow rules

- Preserve household ownership (`user`, `spouse`, joint) and account identity separately from ticker symbols.
- Keep `AI_Finance_automation` accounting flows (Bank Transactions vs. GL Entries, transfers vs. expenses) separate from IBKR investment returns.
- Record timestamps, source IDs, and URLs for every external evidence item; failed fetches remain failed and never become zero balances.
- Keep current holdings separate from planned illiquid asset sales until confirmed settlement.

## Deliberate ceilings

- Keep `src/controls.py` pure, deterministic, and import-free regardless of LangGraph complexity.
- Start with one SQLite database (for checkpoints and audit logs) and a single process for the LangGraph committee + MCP server; avoid microservices, message brokers, or complex web dashboards until operational needs require them.
- Keep `llm-fund-manager` and `AI_Finance_automation` decoupled via explicit read-only contracts while evaluating a future private monorepo merge.
