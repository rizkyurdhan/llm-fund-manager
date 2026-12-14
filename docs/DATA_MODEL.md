# Data Model

The model preserves evidence, provenance, and auditability rather than overwriting observations. In code today, Phase 0 provides `Holding` (`src/portfolio_snapshot.py`) and pure validation dicts (`src/controls.py`), and Phase 1 implements JSON-serializable `TypedDict` state & brief schemas (`src/schemas.py`) plus synthetic offline fixtures (`src/fixtures.py`) persisted across `interrupt()` pauses via LangGraph `SqliteSaver` (`langgraph-checkpoint-sqlite`). Persistent SQLite ledger/registry tables beyond LangGraph checkpointing and live upstream connectors remain **Proposed**.

## Core entities

### Source *(Proposed — Phase 2/4 SQLite ledger)*
- `source_id`: stable internal identifier.
- `kind`: statement, spreadsheet, receipt, ERPNext export, `AI_Finance_automation` snapshot, IBKR report, SEC filing, news article, or macro series.
- `provider`: source system name.
- `external_id`: Drive file ID, ERPNext identifier, IBKR flex/exec ID, or canonical URL.
- `period_start`, `period_end`: source coverage dates where applicable.
- `retrieved_at`, `checksum`, `status`: provenance and extraction state (`ok`, `partial`, `failed`).

### Account *(Proposed)*
- `account_id`: stable internal identifier.
- `owner_id`: legal owner or household entity.
- `institution`, `account_type`, `currency`, `mode` (`household`, `ibkr_paper`, `ibkr_live`).
- `external_id`: encrypted or redacted outside private storage.
- `status`: active, closed, or unknown.

### Holding snapshot *(`Holding` in `src/portfolio_snapshot.py`; SQLite persistence Proposed)*
- `snapshot_id`, `account_id`, `owner_id`.
- `instrument_id`, `product_type`, `platform`.
- `quantity` and `unit_price` when confirmed.
- `value`, `currency`, `valuation_at`, `imported_at`.
- `source_id`, `source_row_id`, `confidence`.

A ticker is not an identity. The account, owner, product, and source row remain part of the identity.

### Cash transaction *(Proposed — consumed read-only from `AI_Finance_automation` / IBKR Flex)*
- `transaction_id`, `account_id`, `owner_id`, `source_id`, `source_row_id`.
- `posted_at`, `amount`, `currency`, `direction`.
- `classification`: deposit, withdrawal, transfer, expense, income, fee, debt payment, investment purchase/sale, refund, or unknown.
- `counterparty_account_id` for confirmed transfers.
- `status`, `correction_of`, `notes`.

### Policy and decision *(Proposed)*
- `policy_id`, effective date, author, risk limits (`max_position`, `max_gross`, `min_cash`), approval status.
- `decision_id`, `report_id` / `proposal_id`, reviewer, decision, authorization channel (`telegram_hermes`, `cli`), authorization timestamp, and scope.

### Market & News Evidence *(`EvidenceItem` & `ClaimCitation` in `src/schemas.py`; live ingestion & SQLite ledger Proposed)*
- `evidence_id`, `source_id`, `ticker` (nullable for macro), `category` (`news`, `filing`, `macro`, `fx`, `quote`).
- `title`, `url`, `published_at`, `fetched_at`, `summary_hash`, `raw_excerpt`, `status` (`ok`, `partial`, `failed`).
- Treated strictly as untrusted input for research agents; `validate_citations` (`src/llm.py`) enforces that every cited `evidence_id` resolves to an `"ok"` item with exact `url` match and non-empty `published_at`.

### Committee Run & Proposal *(`FundState` & `Proposal` in `src/schemas.py` with `SqliteSaver` checkpoints; SQLite ledger tables Proposed)*
- `run_id`, `thread_id` (LangGraph SQLite checkpointer thread), `workflow_mode` (`minimal`, `committee`).
- `status` (`running`, `no_action`, `risk_rejected`, `compliance_rejected`, `awaiting_human_approval`, `approved`, `rejected`, `executed_paper`, `blocked_kill_switch`, `failed`) and `route`.
- Agent outputs: `cfo_brief` (`HouseholdCFOBrief`), `macro_brief` (`MacroNewsBrief`), `fundamental_brief` (`FundamentalBrief`), `skeptic_review` (`SkepticReview`), `proposal` (`Proposal` with `action="propose"|"no_action"`, `cash`, `positions`, `order_intents`, `citations`, `evidence_ids`), `decision_memo`.
- Deterministic gate & approval: `risk_result` (`RiskCheckResult`), `compliance_result` (`ComplianceCheckResult`), `risk_passed`, `compliance_passed`, `human_approved` (strict boolean), `approval_metadata`.
- Append-only state logs: `errors`, `audit_log`.

### Execution Record *(`PaperExecutionResult` in `src/schemas.py` / `src/paper_executor.py` stub; IBKR `ib_async` & SQLite ledger Proposed)*
- Phase 1 stub output: `executed`, `status` (`filled_paper`, `rejected`, `blocked_kill_switch`, `skipped_no_action`, `skipped_not_approved`), `orders` (with deterministic `client_order_id`, `broker_order_id="PAPER-..."`, `account_mode="paper"`, `account_type="cash"`, `order_type="LMT"`, `quantity`, `limit_price`, `notional_usd`), `total_notional_usd`, `errors`, `executed_at`.
- Target Phase 4 broker ledger fields: `execution_id`, `proposal_id`, `decision_id`, `client_order_id` (idempotency key), `account_mode` (`ibkr_paper`, `ibkr_live`), `broker_order_id`, `instrument_id`, `side`, `quantity`, `order_type`, `limit_price`, `status` (`submitted`, `filled`, `cancelled`, `rejected`, `failed`), `filled_qty`, `avg_fill_price`, `submitted_at`, `updated_at`.

## Invariants

- Money is finite and non-negative at field boundaries unless a signed amount is explicitly required; real money and order quantities use `Decimal` or integer minor units (`src/controls.py` operates on normalized finite `float` weights with `bool` excluded).
- Every balance and transaction has a currency and date.
- Every imported row has source and row identity; re-importing the same source row is idempotent.
- Corrections append history rather than erase the prior observation.
- Owners and accounts cannot be inferred from instrument names.
- Failed extraction or failed LLM/API calls stay failed, never silently zeroed or converted into trades.
- Transfers between owned accounts do not become household expenses or investment returns.
- Snapshot totals are not investment performance without dated cash-flow history.
- Every execution record must link back to a `Committee Run & Proposal` that passed `route_decision(...) == "paper_execute"` (or authorized live equivalent) with explicit boolean human approval.

## Privacy

Public fixtures use synthetic IDs and values. Real source IDs, account numbers, tax IDs, statements, Telegram user IDs, and household plans remain in ignored paths (`PLANNING.md`, `data/`, `reports/`, `.env`) or private systems.
