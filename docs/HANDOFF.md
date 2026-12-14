# Phase 0 -> Phase 1 Handoff

Date: **2026-12-14**  
Status: **Phase 0 complete.** Deterministic snapshot math, Job #17 controls, charter realignment, team roster, IBKR setup guide, and project scaffolding are landed and verified. LangGraph orchestration, live API connectors, Finance Hermes/Telegram bridge, and IBKR execution remain unimplemented.

## 1. Implemented & Verified Today

- `src/portfolio_snapshot.py` + `tests/check_portfolio_snapshot.py`: stdlib-only `Decimal` portfolio snapshot totals by owner, instrument, and platform with Markdown table output.
- `src/controls.py` + `tests/check_controls.py`: Job #17 pure, 100% import-free deterministic gates (`validate_proposal`, `check_risk_limits`, `route_decision`).
- `Dockerfile`, `.dockerignore`, `compose.yaml`: hardened container packaging running both deterministic check suites (`docker` CLI not installed in current host check environment; local Python checks verified).
- `pyproject.toml` and `.env.example`: core `dependencies = []`, optional Phase 1–3 extras (`agents`, `ibkr`, `mcp`), and public-safe placeholder environment variables.
- Realigned charter and specs: `AGENTS.md`, `README.md`, `docs/TEAM_ROSTER.md`, `docs/IBKR_SETUP.md`, `docs/PRD.md`, `docs/ARCHITECTURE.md`, `docs/DATA_MODEL.md`, `docs/SECURITY.md`, `docs/OPERATIONS.md`, `docs/DECISIONS.md`, `docs/JOB-017-PAPER-TRADING-CONTROLS.md`.

## 2. Locked Boundaries (Do Not Regress)

- **Pure controls:** `src/controls.py` stays 100% import-free and pure, enforcing strict `risk -> compliance -> human_approved` precedence.
- **Human finality:** execution requires an explicit boolean `human_approved=True` from the allowlisted user (via dedicated Finance Hermes Bot on Telegram or CLI); prose alone never triggers orders.
- **Read-only `AI_Finance_automation` boundary:** `AI_Finance_automation` owns Drive `Keuangan (Finance)` parsing and ERPNext journal writes; `llm-fund-manager` consumes accounting/reconciliation context read-only with isolated credentials.
- **IBKR paper & safety defaults:** IB Gateway connects locally (`127.0.0.1:4002`) in Paper Trading + `IBKR_READONLY=true` first. Phase 4+ execution guardrails restrict trading to a **cash account only** (no margin, options, shorting, derivatives, or leveraged products), **limit orders only**, per-order and daily notional caps, plus a kill switch.
- **Untrusted external data & fail-safe LLM:** news, filings, ERPNext/Drive exports, and LLM outputs are untrusted data. LLM or API failures leave a missing-memo / `No Action` state—never automatic liquidation or conviction-based sizing.
- **Public repo hygiene:** keep real balances, account IDs, credentials, `.env`, `PLANNING.md`, `data/`, `reports/`, and SQLite files out of Git and Docker build context.

## 3. Next Milestone — Phase 1 (Minimal LangGraph Core, Mocked Data)

1. Implement the minimal LangGraph `StateGraph` backed by `langgraph-checkpoint-sqlite`:
   `Market/Context Data -> Research + Portfolio Proposal -> deterministic src/controls.py + compliance gate -> LangGraph interrupt() -> Paper Execution stub`.
2. Verify end-to-end graph invariants with deterministic tests on mocked fixtures:
   - Unsafe proposals are rejected or bounced before human approval even if `human_approved=True` is set early.
   - Compliant proposals pause cleanly at `interrupt()` (`awaiting_human_approval`) and resume only on explicit `human_approved=True`.
   - LLM/API errors fail safe to `No Action` without orders or liquidation.
3. Expand from the verified minimal slice into the 5-agent committee in `docs/TEAM_ROSTER.md` (`Household CFO`, `Macro & News Strategist`, `Fundamental & Valuation Analyst`, `Skeptic / Bear Reviewer`, `Portfolio Manager`).

## 4. Open Decisions & Setup Needed Before Phase 1–2

1. **LLM provider/model:** choose `LLM_PROVIDER`, `LLM_MODEL`, and `LLM_API_KEY` in `.env` for Phase 1.
2. **IBKR Paper Gateway:** complete `docs/IBKR_SETUP.md` (enable Paper Trading in Client Portal, configure macOS IB Gateway on `127.0.0.1:4002` with Read-Only API checked) and verify `ib_async` connectivity.
3. **`AI_Finance_automation` read interface:** confirm whether Phase 2 reads local JSON/DB exports or a read-only ERPNext MCP endpoint, and whether to keep `llm-fund-manager` separate/public or later merge into a private monorepo.
4. **News APIs & Finance Hermes Bot:** pick initial market/news API keys (`FINNHUB_API_KEY`, `FRED_API_KEY`, `SEC_EDGAR_USER_AGENT`, `TAVILY_API_KEY`) and provision the dedicated Finance Hermes Telegram bot (`HERMES_WEBHOOK_URL`, `HERMES_WEBHOOK_SECRET`, `TELEGRAM_ALLOWED_USER_ID`).

## 5. Baseline Verification Commands

```bash
PYTHONPATH=. python3 tests/check_portfolio_snapshot.py
PYTHONPATH=. python3 tests/check_controls.py
python3 -m compileall -q src tests
docker compose run --rm fund-manager   # when Docker is available
```
