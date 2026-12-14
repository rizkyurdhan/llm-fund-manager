# Phase 1 -> Phase 2 Handoff

Date: **2026-12-14**  
Status: **Phase 0 & Phase 1 complete (on mocked/synthetic data with a pluggable LLM interface and SQLite checkpointer).** Deterministic snapshot math, Job #17 controls, Phase 1 typed state schemas, pluggable LLM/redaction/citation interface, deterministic compliance & paper-execution stubs, minimal vertical slice, and the 5-agent committee `StateGraph` backed by `langgraph-checkpoint-sqlite` (`SqliteSaver`) are implemented. Live `AI_Finance_automation` connectors, live News/SEC/FRED API clients, live LLM provider adapters, Finance Hermes/Telegram bridge, SQLite audit ledger tables beyond checkpointing, and IBKR `ib_async` execution remain **Proposed / unimplemented**.

## 1. Implemented Today

- **Phase 0 core (zero third-party dependencies):**
  - `src/portfolio_snapshot.py` + `tests/check_portfolio_snapshot.py`: stdlib-only `Decimal` portfolio snapshot totals by owner, instrument, and platform with Markdown table output.
  - `src/controls.py` + `tests/check_controls.py`: Job #17 pure, 100% import-free deterministic gates (`validate_proposal`, `check_risk_limits`, `route_decision`).
  - `Dockerfile`, `.dockerignore`, `compose.yaml`: hardened container packaging running both zero-dependency baseline check suites (`docker` CLI is not installed on the current host; container checks run only baseline suites).
  - `pyproject.toml` and `.env.example`: core `dependencies = []`, optional Phase 1–3 extras (`agents`, `ibkr`, `mcp`), and public-safe placeholder environment variables.
- **Phase 1 Core & Guardrails (zero third-party dependencies):**
  - `src/schemas.py`: JSON-serializable `TypedDict` state & brief schemas (`FundState`, `Proposal`, `OrderIntent`, `RiskPolicy`, `HouseholdContext`, `PortfolioContext`, `EvidenceItem`, `ClaimCitation`, specialist briefs, gate/execution results) and `Decimal`/float/string validators.
  - `src/llm.py`: pluggable `LLMClient` protocol, `LLMConfig`, offline `MockLLMClient` (with fault/timeout/malformed-payload injection), `build_llm_client` hook, `redact_for_llm`, `index_valid_evidence`, and `validate_citations`.
  - `src/compliance.py`: deterministic `evaluate_compliance` enforcing kill switch, paper-mode, cash-account-only, no-shorting/unfunded-buy, limit-order-only, instrument eligibility, restricted tickers, trading window, order/daily notional caps, and CFO budget/liquidity-floor rules.
  - `src/paper_executor.py`: deterministic `execute_paper_orders` stub re-validating gate precedence, strict boolean `human_approved`, guardrails, atomic batch rejection, and `client_order_id` idempotency.
  - `src/fixtures.py` + `tests/check_phase1_guards.py`: synthetic offline fixtures and guard invariants.
- **Phase 1 LangGraph Workflows (`.venv` `[agents]` extras: `langgraph`, `langgraph-checkpoint-sqlite`, `langchain-core`):**
  - `src/graph_nodes.py` + `src/graph_minimal.py` (`tests/check_phase1_minimal.py`): shared nodes (`prepare_context_node`, `make_research_and_propose_node`, `deterministic_gate_node`, `human_approval_node` via `interrupt()`, `paper_execute_node`, `no_action_node`, `rejected_terminal_node`) and `SqliteSaver`-backed minimal vertical slice (`build_minimal_graph`, `run_minimal_cycle`, `resume_minimal_cycle`).
  - `src/agents.py` + `src/graph_committee.py` (`tests/check_phase1_committee.py`): 5-agent committee (`make_household_cfo_node`, `make_macro_news_strategist_node`, `make_fundamental_analyst_node`, `make_skeptic_reviewer_node`, `make_portfolio_manager_node`) with parallel fan-out, bounded 1x revision loop, citation & CFO checks, and `SqliteSaver`-backed `build_committee_graph` / `run_committee_cycle` / `resume_committee_cycle`.
- Charter and aligned specs: `AGENTS.md`, `README.md`, `docs/TEAM_ROSTER.md`, `docs/IBKR_SETUP.md`, `docs/PRD.md`, `docs/ARCHITECTURE.md`, `docs/DATA_MODEL.md`, `docs/SECURITY.md`, `docs/OPERATIONS.md`, `docs/DECISIONS.md`, `docs/JOB-017-PAPER-TRADING-CONTROLS.md`.

## 2. Locked Boundaries (Do Not Regress)

- **Pure controls:** `src/controls.py` stays 100% import-free and pure, enforcing strict `risk -> compliance -> human_approved` precedence.
- **Human finality:** execution requires an explicit boolean `human_approved=True` from the allowlisted user (via dedicated Finance Hermes Bot on Telegram or CLI); prose alone never triggers orders.
- **Read-only `AI_Finance_automation` boundary:** `AI_Finance_automation` owns Drive `Keuangan (Finance)` parsing and ERPNext journal writes; `llm-fund-manager` consumes accounting/reconciliation context read-only with isolated credentials.
- **IBKR paper & safety defaults:** IB Gateway connects locally (`127.0.0.1:4002`) in Paper Trading + `IBKR_READONLY=true` first. Phase 4+ execution guardrails restrict trading to a **cash account only** (no margin, options, shorting, derivatives, or leveraged products), **limit orders only**, per-order and daily notional caps, plus a kill switch.
- **Untrusted external data & fail-safe LLM:** news, filings, ERPNext/Drive exports, and LLM outputs are untrusted data. LLM or API failures leave a missing-memo / `No Action` state—never automatic liquidation or conviction-based sizing.
- **Public repo hygiene:** keep real balances, account IDs, credentials, `.env`, `PLANNING.md`, `data/`, `reports/`, and SQLite files out of Git and Docker build context.

## 3. Next Milestones — Phase 2–4 (Proposed / Unimplemented)

1. **Phase 2 — Live Read-Only Connectors & Provider Adapter:**
   - Implement live LLM provider adapter behind `src/llm.py` (`build_llm_client` / `LLMClient`).
   - Implement read-only `AI_Finance_automation` connector (exports or read-only ERPNext queries), IBKR Gateway Paper read-only `ib_async` adapter (`127.0.0.1:4002`, `IBKR_READONLY=true`), and reliable News/SEC/FRED API evidence clients.
2. **Phase 3 — Dedicated Finance Hermes Bot / Telegram Loop:**
   - Implement `llm-fund-manager` MCP server (`mcp` extra) and signed outbound webhook (`HERMES_WEBHOOK_URL`, `HERMES_WEBHOOK_SECRET`) locked to `TELEGRAM_ALLOWED_USER_ID`.
3. **Phase 4 — IBKR Paper Execution & Persistent SQLite Audit Ledger:**
   - Replace `src/paper_executor.py` stub with idempotent `ib_async` paper order placement behind the same deterministic guardrails and `human_approved=True` gate, backed by persistent SQLite audit/execution tables, followed by explicit gating review before any live IBKR unlock.

## 4. Open Decisions & Setup Needed Before Phase 2–3

Follow [API_SETUP.md](API_SETUP.md) and [IBKR_SETUP.md](IBKR_SETUP.md) to prepare `.env` for Phase 2–3:

1. **Live LLM provider/model:** choose `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` (and optional `LLM_BASE_URL` / `LLM_TIMEOUT_SECONDS`) in `.env` and implement the `live_adapter` hook for `build_llm_client`.
2. **IBKR Paper Gateway:** complete `docs/IBKR_SETUP.md` (enable Paper Trading in Client Portal, configure macOS IB Gateway on `127.0.0.1:4002` with Read-Only API checked) and verify `ib_async` connectivity.
3. **`AI_Finance_automation` read interface:** confirm whether Phase 2 reads local JSON/DB exports (`AI_FINANCE_AUTOMATION_EXPORT_DIR`) or a dedicated read-only ERPNext API (`ERPNEXT_READONLY_URL`, `ERPNEXT_READONLY_API_KEY`, `ERPNEXT_READONLY_API_SECRET`), and whether to keep `llm-fund-manager` separate/public or later merge into a private monorepo.
4. **News APIs & Finance Hermes Bot:** pick initial market/news API keys (`FINNHUB_API_KEY`, `FRED_API_KEY`, `SEC_EDGAR_USER_AGENT`, `TAVILY_API_KEY`) and provision the dedicated Finance Hermes Telegram bot (`HERMES_WEBHOOK_URL`, `HERMES_WEBHOOK_SECRET`, `TELEGRAM_ALLOWED_USER_ID`).

## 5. Verification Commands

Zero-dependency baseline & Phase 1 guard checks (bare `python3`):

```bash
PYTHONPATH=. python3 tests/check_portfolio_snapshot.py
PYTHONPATH=. python3 tests/check_controls.py
PYTHONPATH=. python3 tests/check_phase1_guards.py
python3 -m compileall -q src tests
docker compose run --rm fund-manager   # baseline checks only, when Docker is available
```

Phase 1 LangGraph checks (`.venv` with `[agents]` optional extras):

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[agents]"
PYTHONPATH=. .venv/bin/python tests/check_phase1_minimal.py
PYTHONPATH=. .venv/bin/python tests/check_phase1_committee.py
```
