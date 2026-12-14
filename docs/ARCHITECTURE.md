# Architecture

## Status

Phase 0 charter alignment is in place. **Implemented today:** deterministic portfolio snapshot calculations ([`src/portfolio_snapshot.py`](../src/portfolio_snapshot.py)), deterministic Job 017 paper-trading controls ([`src/controls.py`](../src/controls.py)), their synthetic checks, and Docker packaging for those checks. **Proposed / unimplemented:** LangGraph agent committee, SQLite checkpointer/audit store, `AI_Finance_automation` read connector, IBKR `ib_async` adapter, News/Market API tools, Finance Hermes MCP/webhook loop, and paper/live execution adapters.

## System boundary

```text
                        ┌────────────────────────────────────┐
                        │     YOU (Final Decision Maker)     │
                        │              Telegram              │
                        └─────────────────▲──────────────────┘
                                          │ Approve / Reject / Q&A
                        ┌─────────────────▼──────────────────┐
                        │   Dedicated Finance Hermes Bot     │
                        │   (Telegram Bot + Webhook + MCP)   │
                        └─────────────────▲──────────────────┘
                                          │ Proposals, Briefings, Decisions
┌─────────────────────────────────────────▼──────────────────────────────────────────┐
│                        llm-fund-manager (LangGraph Runtime)                        │
│                                                                                    │
│  1. DATA & CONTEXT TOOLS (Read-Only Inputs — Proposed)                             │
│     • AI_Finance_automation  -> household cash, ERPNext balances, non-IBKR assets  │
│     • IBKR API (ib_async)    -> live/paper positions, buying power, quotes         │
│     • Reliable News/Info API -> ticker news, SEC EDGAR filings, FRED macro/FX      │
│                                                                                    │
│  2. NON-DETERMINISTIC AGENT TEAM (LangGraph StateGraph — Proposed)                 │
│     • CFO + Macro/News + Fundamental (parallel) -> Skeptic -> Portfolio Manager    │
│     • Produces structured Proposal + sourced Rationale                             │
│                                                                                    │
│  3. DETERMINISTIC CONTROL & HUMAN GATE (src/controls.py + LangGraph interrupt)     │
│     • validate_proposal -> check_risk_limits -> compliance -> route_decision       │
│     • LangGraph SQLite checkpointer pauses at interrupt() -> awaiting Telegram     │
│                                                                                    │
│  4. AUTHORIZED EXECUTION & AUDIT LOG (Proposed)                                    │
│     • Resumes ONLY when Telegram/Hermes returns explicit human_approved=True       │
│     • IBKR Paper execution first -> IBKR Live only after explicit unlock           │
│     • Audit log: sources, agent briefs, risk metrics, human decision, order fill   │
└────────────────────────────────────────────────────────────────────────────────────┘
```

`llm-fund-manager` does not replace `AI_Finance_automation`, ERPNext, or IBKR as systems of record for accounting or brokerage settlement.

## Components

- **Portfolio & control core *(Implemented)*:** `src/portfolio_snapshot.py` (ownership/instrument `Decimal` snapshots) and `src/controls.py` (import-free, pure deterministic proposal validation, risk limits, and strict gating precedence).
- **Read-only upstream connectors *(Proposed)*:**
  - `AI_Finance_automation` connector reading validated household cash, monthly surplus, liabilities, and non-IBKR holdings from exports or read-only ERPNext endpoints.
  - `IBKR` adapter (`ib_async` over local IB Gateway) reading positions, cash, and quotes (`127.0.0.1:4002` paper default).
  - Market & news tools (SEC EDGAR, FRED, Finnhub/FMP, on-demand web search) returning structured, URL-cited records.
- **LangGraph committee *(Proposed)*:** stateful multi-agent graph (`docs/TEAM_ROSTER.md`) backed by a SQLite checkpointer (`langgraph-checkpoint-sqlite`) so runs survive pauses and restarts across human review.
- **Hermes / Telegram bridge *(Proposed)*:** lightweight MCP server exposing read-only portfolio/proposal inspection plus explicit `approve_proposal` / `reject_proposal` actions, paired with signed outbound webhooks to notify the dedicated Finance Hermes Bot whenever a run hits `interrupt()`.
- **Execution & audit store *(Proposed)*:** SQLite ledger storing committee runs, evidence citations, deterministic risk outputs, human authorization metadata, and idempotent IBKR paper/live order records.
- **Docker runtime *(Baseline implemented for checks)*:** `Dockerfile` and `compose.yaml` run with a read-only root filesystem, dropped Linux capabilities, `no-new-privileges`, `tmpfs` `/tmp`, and explicit `./data` and `./reports` host mounts.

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
