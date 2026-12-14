# LLM Fund Manager

Multi-agent AI fund and financial management team orchestrated with LangGraph, paired with deterministic Python risk controls and explicit human decision-making through Telegram (dedicated Finance Hermes Bot). Uses [virattt/ai-hedge-fund](https://github.com/virattt/ai-hedge-fund) as a conceptual source reference via [opensrc](https://github.com/vercel-labs/opensrc).

## Status

Phase 0 charter alignment complete. **Implemented today:** stdlib-only portfolio snapshot calculations (`src/portfolio_snapshot.py`), deterministic Job 017 paper-trading controls (`src/controls.py`), their synthetic checks (`tests/check_portfolio_snapshot.py`, `tests/check_controls.py`), Docker check packaging, and Phase 0 specs/scaffolding (`docs/TEAM_ROSTER.md`, `docs/IBKR_SETUP.md`, `pyproject.toml`, `.env.example`). **Proposed / unimplemented:** LangGraph agent committee, SQLite checkpointer/audit store, `AI_Finance_automation` read connector, IBKR `ib_async` adapter, News/Market API tools, Finance Hermes MCP/webhook loop, and paper/live execution. Household records belong in private `AI_Finance_automation` systems, Obsidian, and ignored local files, never in this public repository.

## Proposed architecture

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
│  1. READ-ONLY INPUTS (Proposed)                                                    │
│     • AI_Finance_automation  -> household cash, ERPNext balances, non-IBKR assets  │
│     • IBKR API (ib_async)    -> paper/live positions, buying power, quotes         │
│     • Reliable News/Info API -> ticker news, SEC EDGAR filings, FRED macro/FX      │
│                                                                                    │
│  2. AGENT COMMITTEE (LangGraph StateGraph — Proposed)                              │
│     • Household CFO + Macro/News + Fundamental -> Skeptic -> Portfolio Manager     │
│                                                                                    │
│  3. DETERMINISTIC GATE & HUMAN INTERRUPT                                           │
│     • src/controls.py (validate_proposal -> check_risk_limits -> route_decision)   │
│     • LangGraph SQLite checkpointer pauses at interrupt() for Telegram decision    │
│                                                                                    │
│  4. AUTHORIZED EXECUTION & AUDIT LOG (Proposed)                                    │
│     • Resumes ONLY on explicit boolean human_approved=True                         │
│     • IBKR Paper execution first; live IBKR locked until explicitly unlocked       │
└────────────────────────────────────────────────────────────────────────────────────┘
```

- **Separation from `AI_Finance_automation`:** `AI_Finance_automation` continues to own Drive (`Keuangan (Finance)`) statement ingestion, receipt parsing, ERPNext journal posting, and monthly reconciliation. `llm-fund-manager` consumes its financial summaries read-only rather than duplicating bookkeeping.
- **Deterministic controls first:** `src/controls.py` remains pure, import-free Python enforcing schema validation, position/gross/cash limits, and strict `risk -> compliance -> human_approved` precedence.
- **Fail-safe behavior:** LLM errors, timeouts, or missing upstream data result in an explicit missing-memo / `No Action` state—never automatic liquidation or unapproved orders.
- **Untrusted external data:** News articles, SEC filings, Drive/ERPNext exports, and LLM outputs are treated as untrusted data and can never alter risk limits or bypass human approval.

## Phased roadmap

- **Phase 0 (Current):** Charter reset, `docs/TEAM_ROSTER.md`, `docs/IBKR_SETUP.md`, `pyproject.toml`, `.env.example`, and passing baseline checks.
- **Phase 1:** LangGraph committee `StateGraph` with SQLite checkpointer, `src/controls.py` gate node, and `interrupt()` pause/resume on mocked inputs.
- **Phase 2:** Live read-only connectors for News/Market APIs (SEC EDGAR, FRED, Finnhub/FMP), IBKR Gateway Paper (`127.0.0.1:4002`, `readonly=true`), and `AI_Finance_automation` exports/ERPNext read-only.
- **Phase 3:** `llm-fund-manager` MCP server + signed webhook connected to a dedicated Finance Hermes Bot on Telegram for interactive Q&A and approve/reject decisions.
- **Phase 4:** Idempotent IBKR Paper execution and full audit trail, followed by explicit gating criteria before any live IBKR unlock.

## Verification and deployment

Run the implemented deterministic checks locally:

```bash
PYTHONPATH=. python3 tests/check_portfolio_snapshot.py
PYTHONPATH=. python3 tests/check_controls.py
```

Or run both checks in Docker (requires local `docker`):

```bash
mkdir -p data reports
LOCAL_UID=$(id -u) LOCAL_GID=$(id -g) docker compose build
LOCAL_UID=$(id -u) LOCAL_GID=$(id -g) docker compose run --rm fund-manager
```

Keep private records in ignored `PLANNING.md`, `data/`, `reports/`, and `.env` paths; they are bind-mounted or stored locally and are intentionally excluded from the Docker image and Git. Docker is not a backup—maintain encrypted off-computer backups for private state.

## Source reference

```bash
npx --yes opensrc fetch virattt/ai-hedge-fund
npx --yes opensrc path virattt/ai-hedge-fund
```

Inspected on 2026-09-17: upstream commit [`fc1bf250ead209ae5f02c39c3d0062c4bb554505`](https://github.com/virattt/ai-hedge-fund/tree/fc1bf250ead209ae5f02c39c3d0062c4bb554505), package version `2.2.0`.

`opensrc` is a development tool, not a runtime dependency. Its cache does not retain `.git`; nine reviewed files were verified using Git blob hashes against that commit's GitHub tree. Fetching `main` later may return different code: reverify before attributing changes to this revision.

| Reviewed upstream file | Applicable lesson / boundary |
| --- | --- |
| `hedge_fund/fund/spec.py` | Validated, serializable mandate. |
| `hedge_fund/pipeline/run_cycle.py` | Separate stages; upstream directly submits broker orders and can target a flat book on abstention. Do not copy unattended execution or auto-liquidation. |
| `hedge_fund/pipeline/models.py` | Self-contained decision record with input policy and output details. |
| `hedge_fund/portfolio/construction.py` | Conviction normalization can allocate a full gross target to one weak signal. Do not use LLM confidence as capital allocation. |
| `hedge_fund/risk/limits.py` | Deterministic position/gross limits and recorded clamp events; these are not drawdown guarantees. |
| `hedge_fund/risk/test_limits.py` | Check limit invariants and explainability; reference tests inspected, not executed. |
| `hedge_fund/signals/llm_agent.py` | Distinguish data failure from LLM abstention; cache and validate responses. |
| `pyproject.toml` | Upstream depends on Pydantic, LangChain providers, numerical libraries, and Textual. Optional dependencies here are scoped separately in `pyproject.toml`. |
| `LICENSE` | MIT, copyright 2024 Virat Singh. Preserve notice if code is copied later. |

## Documentation

- [AGENTS.md](AGENTS.md): working rules for coding agents.
- [Handoff](docs/HANDOFF.md): Phase 0 status, locked boundaries, open decisions, and Phase 1 starting guide.
- [Team roster](docs/TEAM_ROSTER.md): proposed LangGraph committee roles, data inputs, and failure semantics.
- [IBKR setup](docs/IBKR_SETUP.md): IB Gateway Paper + Read-Only configuration and `ib_async` test snippet.
- [PRD](docs/PRD.md): product goals, scope, phased milestones, and requirements.
- [Architecture](docs/ARCHITECTURE.md): components, data flow, trust boundaries, and ceilings.
- [Data model](docs/DATA_MODEL.md): entities, provenance, committee/execution records, and invariants.
- [Operations](docs/OPERATIONS.md): local/Docker checks, `.env.example`, phased rollout, backup, and recovery.
- [Security](docs/SECURITY.md): credential isolation, Telegram/Hermes controls, prompt-injection defenses, and threat response.
- [Decisions](docs/DECISIONS.md): historical and realigned architecture decisions with rationale.
- [Job 017 paper-trading controls](docs/JOB-017-PAPER-TRADING-CONTROLS.md): audited contracts and current implementation status for `src/controls.py`.
- [pyproject.toml](pyproject.toml) and [.env.example](.env.example): package metadata, optional dependency groups, and environment placeholders.
- `PLANNING.md`: private, ignored local household baseline. Not distributed with this repository.
- Obsidian: private project journal and source links; no automatic bidirectional synchronization promised.
