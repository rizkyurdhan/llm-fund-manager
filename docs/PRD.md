# Product Requirements

## Product

A multi-agent AI fund and financial management team orchestrated with LangGraph. Specialist agents gather household financial context (`AI_Finance_automation`), IBKR portfolio state, and cited market/news evidence, debate trade-offs, and produce structured proposals gated by deterministic Python controls (`src/controls.py`) before pausing for final human approval via a dedicated Finance Hermes Bot on Telegram.

## Users

- **Primary:** household owner and final decision maker (approving/rejecting proposals via Telegram or CLI).
- **Secondary:** spouse, where ownership and authorization are explicit.
- **Operator:** the same household user managing local/Docker execution, IB Gateway, and private `.env` secrets.

## Goals

- Coordinate a non-deterministic team of AI fund & financial manager agents (`docs/TEAM_ROSTER.md`) using LangGraph with persistent SQLite state.
- Integrate read-only household cash, liabilities, and non-IBKR holdings from `AI_Finance_automation` / ERPNext without duplicating accounting/reconciliation logic.
- Connect to Interactive Brokers (IBKR) via IB Gateway + `ib_async` (read-only and Paper Trading first, live execution only after explicit unlock).
- Ground analyst and strategist memos in reliable, timestamped, URL-cited news, filings, and macro/FX APIs.
- Route proposals through deterministic validation, risk limits, and compliance checks (`src/controls.py`) before pausing for human approval via a dedicated Finance Hermes Bot on Telegram.
- Preserve ownership, provenance, audit logs (agent debate, sources, risk metrics, human decision, execution record), and public/private data separation.

## Non-goals

- Unsupervised autonomous live trading without explicit per-proposal human approval.
- Delegating risk limits, position caps, or capital arithmetic to LLM prose or confidence scores (`conviction` sizing and liquidation-on-abstention remain excluded).
- Rebuilding `AI_Finance_automation`'s Drive statement parser or ERPNext journal posting inside `llm-fund-manager`.
- Treating planned illiquid asset sales as available investable cash prior to confirmed settlement.
- Committing private household balances, account numbers, API keys, or IBKR credentials to Git.

## Functional requirements

1. **Deterministic portfolio & control core:** validate finite numeric values, currencies, ownership, and dates; enforce `validate_proposal`, `check_risk_limits`, and `route_decision` (`risk -> compliance -> human_approved`) in pure Python (`src/portfolio_snapshot.py`, `src/controls.py`), plus Phase 1 deterministic compliance (`src/compliance.py`) and paper-execution guardrails (`src/paper_executor.py`).
2. **LangGraph committee orchestration (Implemented on Mocked Data — Phase 1):** execute the minimal vertical slice (`src/graph_minimal.py`) and 5-agent committee (`src/agents.py`, `src/graph_committee.py`) with a pluggable `LLMClient` (`src/llm.py`) and persistent `SqliteSaver` checkpointer (`langgraph-checkpoint-sqlite`), validate schema/citations, surface missing/stale data as fail-safe `No Action`, and pause via `interrupt()` before execution (`src/graph_nodes.py`).
3. **Read-only `AI_Finance_automation` context (Proposed — Phase 2):** ingest validated household financial summaries (cash reserves, surplus, non-IBKR assets) without altering ERPNext or Drive records (`src/fixtures.py` models `HouseholdContext` synthetically in Phase 1).
4. **IBKR integration (Proposed — Phase 2/4):** read account balances, positions, and quotes via IB Gateway (`127.0.0.1:4002` paper default), support idempotent paper fills after approval, and keep live mode disabled by default. Initial execution guardrails—already enforced deterministically in `src/compliance.py` and the `src/paper_executor.py` stub—restrict trading to a **cash account only** (no margin, options, shorting, derivatives, or leveraged products) using **limit orders only** with per-order notional caps, daily notional caps, and a kill switch.
5. **Reliable market & news tools (Proposed — Phase 2):** fetch timestamped, URL-cited news, SEC filings, and macro/FX data as untrusted evidence (`src/fixtures.py` provides synthetic `EvidenceItem` data in Phase 1; `src/llm.py` enforces citation integrity).
6. **Hermes / Telegram decision loop (Proposed — Phase 3):** expose an MCP interface and outbound webhook for a dedicated Finance Hermes Bot locked to `TELEGRAM_ALLOWED_USER_ID`; reject prose-only execution and require an explicit boolean decision (strict boolean + matching `proposal_id`/`thread_id` validation is implemented in `human_approval_node` in `src/graph_nodes.py`).
7. **Fail-safe semantics (Implemented — Phase 1):** LLM failure, malformed proposals, invalid citations, or missing critical data clear any prior proposal, produce a clear error / `No Action` state, and never trigger orders or liquidation.

## Phased Milestones

- **Phase 0 (Complete):** Charter reset, `docs/TEAM_ROSTER.md`, `docs/IBKR_SETUP.md`, `pyproject.toml`, `.env.example`, and passing baseline checks (`src/portfolio_snapshot.py`, `src/controls.py`).
- **Phase 1 (Complete on Mocked Data):** Minimal vertical slice (`src/graph_minimal.py`) and 5-agent committee (`src/agents.py`, `src/graph_committee.py`) `StateGraph` workflows with `SqliteSaver` checkpointer, pluggable `LLMClient` (`src/llm.py`), `src/controls.py` + `src/compliance.py` gate (`src/graph_nodes.py`), `interrupt()` pause/resume, and deterministic paper stub (`src/paper_executor.py`) on synthetic fixtures (`src/fixtures.py`).
- **Phase 2 (Proposed):** Live read-only connectors for News/Market APIs, IBKR Paper (`readonly=True`), `AI_Finance_automation` exports/ERPNext read-only, and live LLM provider adapter wiring.
- **Phase 3 (Proposed):** `llm-fund-manager` MCP server + signed webhook integrated with a dedicated Finance Hermes Bot on Telegram for end-to-end human approval.
- **Phase 4 (Proposed):** IBKR Paper execution (`ib_async`) with idempotent `client_order_id` tracking and persistent SQLite audit ledger tables, followed by explicit gating criteria before any live IBKR unlock.

## Acceptance criteria (Phase 0 & Phase 1)

- Synthetic baseline checks pass natively (`tests/check_portfolio_snapshot.py`, `tests/check_controls.py`, `tests/check_phase1_guards.py`) with zero third-party dependencies, and remain aligned with `Dockerfile` / `.dockerignore`.
- Phase 1 LangGraph checks pass in `.venv/` (`[agents]` extras: `tests/check_phase1_minimal.py`, `tests/check_phase1_committee.py`), proving `interrupt()` pause/resume across `SqliteSaver` restarts, pre-approval rejection of unsafe proposals, bounded max-1 revision, and fail-safe `No Action`.
- Documentation accurately marks Phase 1 mocked-data implementation vs. Phase 2–4 proposed/unimplemented components.
- `pyproject.toml` and `.env.example` contain no real credentials, account IDs, or household data.

## Constraints

Core calculations (`src/portfolio_snapshot.py`) and control gates (`src/controls.py`) remain pure Python without external dependencies. Orchestration and integration dependencies (`langgraph`, `ib_async`, `mcp`) are scoped as optional dependencies in `pyproject.toml`. Private data belongs in ignored local paths (`PLANNING.md`, `data/`, `reports/`, `.env`) or private services.
