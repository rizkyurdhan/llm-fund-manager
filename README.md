# LLM Fund Manager

Multi-agent AI fund and financial management team orchestrated with LangGraph, paired with deterministic Python risk controls and explicit human decision-making through Telegram (dedicated Finance Hermes Bot). Uses [virattt/ai-hedge-fund](https://github.com/virattt/ai-hedge-fund) as a conceptual source reference via [opensrc](https://github.com/vercel-labs/opensrc).

## Status

Phase 1 (Minimal LangGraph Core & Mocked 5-Agent Committee) complete on synthetic data. **Implemented today:** stdlib-only portfolio snapshot calculations (`src/portfolio_snapshot.py`), pure import-free Job 017 paper-trading controls (`src/controls.py`), Phase 1 typed state schemas and validation helpers (`src/schemas.py`), pluggable LLM client interface with offline mock/redaction/citation validation (`src/llm.py`), deterministic compliance and paper-execution stubs (`src/compliance.py`, `src/paper_executor.py`), synthetic offline fixtures (`src/fixtures.py`), minimal vertical slice (`src/graph_nodes.py`, `src/graph_minimal.py`) and 5-agent committee (`src/agents.py`, `src/graph_committee.py`) LangGraph `StateGraph` workflows backed by `langgraph-checkpoint-sqlite` (`SqliteSaver`), their verification checks (`tests/check_portfolio_snapshot.py`, `tests/check_controls.py`, `tests/check_phase1_guards.py`, `tests/check_phase1_minimal.py`, `tests/check_phase1_committee.py`), Docker baseline-check packaging, and project specs (`docs/TEAM_ROSTER.md`, `docs/IBKR_SETUP.md`, `pyproject.toml`, `.env.example`). **Proposed / unimplemented:** live `AI_Finance_automation` read connector, live News/SEC/FRED API clients, live LLM provider adapter wiring beyond the pluggable `LLMClient` interface, IBKR `ib_async` Gateway paper/live execution adapter, Finance Hermes Bot MCP/webhook/Telegram loop, and SQLite audit/ledger tables beyond LangGraph checkpointing. Household records belong in private `AI_Finance_automation` systems, Obsidian, and ignored local files, never in this public repository.

## Architecture (Phase 1 Implemented on Mocked Data; Phase 2–4 Proposed)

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
│  1. READ-ONLY INPUTS (Phase 1: src/fixtures.py; Phase 2 Live: Proposed)            │
│     • AI_Finance_automation  -> household cash, ERPNext balances, non-IBKR assets  │
│     • IBKR API (ib_async)    -> paper/live positions, buying power, quotes         │
│     • Reliable News/Info API -> ticker news, SEC EDGAR filings, FRED macro/FX      │
│                                                                                    │
│  2. AGENT COMMITTEE (Implemented on Mocked Data / Pluggable LLMClient)             │
│     • Minimal slice (src/graph_minimal.py): research_and_propose                   │
│     • 5-agent committee (src/agents.py, src/graph_committee.py):                   │
│       Household CFO + Macro/News + Fundamental -> Skeptic -> Portfolio Manager     │
│                                                                                    │
│  3. DETERMINISTIC GATE & HUMAN INTERRUPT (Implemented — Phase 1)                   │
│     • src/controls.py (validate_proposal -> check_risk_limits -> route_decision)   │
│     • src/compliance.py (evaluate_compliance) + bounded max-1 revision in gate     │
│     • LangGraph SqliteSaver checkpointer pauses at interrupt() for human decision  │
│                                                                                    │
│  4. PAPER STUB & LIVE BROKER EXECUTION (Stub Implemented; IBKR & Ledger Proposed)  │
│     • Resumes ONLY on strict boolean human_approved=True                           │
│     • Phase 1: deterministic paper stub (src/paper_executor.py)                    │
│     • Phase 4 (Proposed): IBKR Paper execution -> Live IBKR + SQLite audit ledger  │
└────────────────────────────────────────────────────────────────────────────────────┘
```

- **Separation from `AI_Finance_automation`:** `AI_Finance_automation` continues to own Drive (`Keuangan (Finance)`) statement ingestion, receipt parsing, ERPNext journal posting, and monthly reconciliation. `llm-fund-manager` consumes its financial summaries read-only rather than duplicating bookkeeping.
- **Deterministic controls first:** `src/controls.py` remains pure, import-free Python enforcing schema validation, position/gross/cash limits, and strict `risk -> compliance -> human_approved` precedence.
- **Fail-safe behavior:** LLM errors, timeouts, or missing upstream data result in an explicit missing-memo / `No Action` state—never automatic liquidation or unapproved orders.
- **Untrusted external data:** News articles, SEC filings, Drive/ERPNext exports, and LLM outputs are treated as untrusted data and can never alter risk limits or bypass human approval.

## Phased roadmap

- **Phase 0 (Complete):** Charter reset, `docs/TEAM_ROSTER.md`, `docs/IBKR_SETUP.md`, `pyproject.toml`, `.env.example`, and passing baseline checks.
- **Phase 1 (Complete on Mocked Data):** Minimal vertical slice (`src/graph_minimal.py`) and 5-agent committee (`src/agents.py`, `src/graph_committee.py`) `StateGraph` workflows with `langgraph-checkpoint-sqlite` (`SqliteSaver`), pluggable `LLMClient` (`src/llm.py`), deterministic `src/controls.py` + `src/compliance.py` gate (`src/graph_nodes.py`), `interrupt()` pause/resume, and deterministic paper stub (`src/paper_executor.py`) on synthetic fixtures (`src/fixtures.py`).
- **Phase 2 (Proposed):** Live read-only connectors for News/Market APIs (SEC EDGAR, FRED, Finnhub/FMP), IBKR Gateway Paper (`127.0.0.1:4002`, `readonly=true`), `AI_Finance_automation` exports/ERPNext read-only, and live LLM provider adapter wiring.
- **Phase 3 (Proposed):** `llm-fund-manager` MCP server + signed webhook connected to a dedicated Finance Hermes Bot on Telegram for interactive Q&A and approve/reject decisions.
- **Phase 4 (Proposed):** Idempotent IBKR Paper execution (`ib_async`) and persistent SQLite audit/ledger tables, followed by explicit gating criteria before any live IBKR unlock.

## Verification and deployment

Run the zero-dependency baseline and Phase 1 guard checks with standard Python:

```bash
PYTHONPATH=. python3 tests/check_portfolio_snapshot.py
PYTHONPATH=. python3 tests/check_controls.py
PYTHONPATH=. python3 tests/check_phase1_guards.py
```

Provision the local `.venv/` with optional `[agents]` dependencies (`langgraph`, `langgraph-checkpoint-sqlite`, `langchain-core`) and run the Phase 1 LangGraph end-to-end checks:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[agents]"
PYTHONPATH=. .venv/bin/python tests/check_phase1_minimal.py
PYTHONPATH=. .venv/bin/python tests/check_phase1_committee.py
```

Or run the zero-dependency baseline checks in Docker (requires local `docker`; the container currently runs `check_portfolio_snapshot.py` and `check_controls.py` only):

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
- [Handoff](docs/HANDOFF.md): Phase 1 completion status, locked boundaries, open Phase 2–4 decisions, and verification guide.
- [Team roster](docs/TEAM_ROSTER.md): 5-agent LangGraph committee roles (implemented on mocked data), data inputs, and failure semantics.
- [IBKR setup](docs/IBKR_SETUP.md): IB Gateway Paper + Read-Only configuration and `ib_async` test snippet.
- [API setup](docs/API_SETUP.md): step-by-step Phase 2 API key and `.env` configuration guide.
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
