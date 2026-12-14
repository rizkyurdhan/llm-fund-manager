# Decisions

## 2026-10-05: Long-term manager, not trading bot *(partially superseded 2026-12-14)*

Historical baseline: the product originally focused strictly on household planning and static Markdown reports, excluding autonomous execution and multi-agent strategy pods.

*Superseded scope note (2026-12-14):* Job 017 (`2026-11-29`) and the Phase 0 charter realignment (`2026-12-14`) authorize a LangGraph multi-agent team and IBKR paper-to-controlled-live execution **only** behind deterministic Python guardrails (`src/controls.py`) and explicit human approval. Conviction-based sizing and liquidation-on-abstention remain permanently excluded.

## 2026-10-05: Python calculates; LLM explains

Financial arithmetic, validation, allocation, risk/compliance gating, and scenario tables remain deterministic Python. LLM output is non-authoritative and cannot alter risk limits or bypass human approval. An LLM failure leaves a missing memo or `No Action` state, never an unintended trade or liquidation.

## 2026-10-05: Standard library and SQLite first *(superseded for agent/integration runtime 2026-12-14)*

Historical baseline: used native Python capabilities before adding external dependencies.

*Superseded runtime note (2026-12-14):* Core financial math (`src/portfolio_snapshot.py`) and deterministic controls (`src/controls.py`) remain pure/import-free Python. The broader orchestration and integration layers will adopt `langgraph`, `langgraph-checkpoint-sqlite`, `ib_async`, and `mcp` (documented as optional dependencies in `pyproject.toml`) to fulfill the multi-agent, IBKR, and Telegram approval mission.

## 2026-10-05: Docker for redeployment

Docker provides a repeatable execution environment. Private data remains in explicit host directories and requires separate encrypted off-computer backups. The current image runs the synthetic calculation and control checks only.

## 2026-10-05: Source registry stays read-only

Drive statements and ERPNext records are evidence, not writable working copies from `llm-fund-manager`. Preserve source IDs, dates, ownership, and correction history.

## 2026-10-05: Public repository, private household data

Architecture, source code, and synthetic checks are public. Household values, plans, account identifiers, tax details, statements, and secrets remain in ignored local paths or private systems.

## 2026-12-14: LangGraph multi-agent fund committee with human finality

`llm-fund-manager` orchestrates a non-deterministic team of specialist AI fund and financial manager agents in LangGraph (`docs/TEAM_ROSTER.md`) to research, debate, and draft portfolio proposals. Every proposal must pass deterministic `src/controls.py` gates and a LangGraph `interrupt()` requiring explicit boolean human approval before any execution.

## 2026-12-14: Read-only integration with `AI_Finance_automation`

`AI_Finance_automation` remains the system handling Google Drive (`Keuangan (Finance)`) ingestion, receipt parsing, ERPNext journal posting, and monthly bank/card reconciliation. `llm-fund-manager` consumes `AI_Finance_automation` outputs (exports or read-only ERPNext queries) rather than duplicating accounting automation. Merging both projects into one private monorepo with isolated Docker services and credential scopes remains an open future option; until then, `llm-fund-manager` stays public-safe and decoupled.

## 2026-12-14: IBKR connection via IB Gateway and `ib_async` (paper-first)

Interactive Brokers integration uses local **IB Gateway** + `ib_async` (`docs/IBKR_SETUP.md`), starting strictly in **Paper Trading + Read-Only** mode (`127.0.0.1:4002`). Paper order submission follows verified read-only operation, and live execution remains locked behind separate explicit authorization, soak testing, and deterministic order guardrails.

## 2026-12-14: Dedicated Finance Hermes Bot for Telegram approvals

Human review and decision-making run through a **separate, dedicated Finance Hermes Agent bot** on Telegram (isolated from general Hermes chat, locked to `TELEGRAM_ALLOWED_USER_ID`, communicating with `llm-fund-manager` via an MCP server and signed outbound webhooks). Only explicit boolean approval from the allowlisted user resumes a paused LangGraph execution thread.

## 2026-12-14: Cited external news and market data stack

Research agents consume structured, timestamped, URL-backed feeds (SEC EDGAR, FRED macro/FX, Finnhub/FMP, and on-demand web search such as Tavily/Brave). All external content is untrusted data that informs sourced memos and can never authorize actions or override policy.
