# Data Model

The model preserves evidence, provenance, and auditability rather than overwriting observations. Names below describe the target model; today only the `Holding` dataclass in `src/portfolio_snapshot.py` and the pure validation dicts in `src/controls.py` exist in code.

## Core entities

### Source *(Proposed)*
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

### Market & News Evidence *(Proposed)*
- `evidence_id`, `source_id`, `ticker` (nullable for macro), `category` (`news`, `filing`, `macro`, `fx`, `quote`).
- `title`, `url`, `published_at`, `fetched_at`, `summary_hash`, `raw_excerpt`.
- Treated strictly as untrusted input for research agents; every claim in an agent brief must link back to `evidence_id`.

### Committee Run & Proposal *(Proposed)*
- `run_id`, `thread_id` (LangGraph SQLite checkpointer thread), `started_at`, `completed_at`.
- `mode` (`advisory`, `paper`, `live`), `status` (`running`, `risk_rejected`, `compliance_rejected`, `awaiting_human_approval`, `approved`, `rejected`, `failed`).
- `agent_briefs`: structured per-role outputs (Household CFO, Macro & News, Fundamental, Skeptic, Portfolio Manager) and `evidence_ids` cited.
- `proposal_payload`: structured `{"cash": ..., "positions": ...}` or `No Action` plus `risk_result` and `compliance_result` from `src/controls.py`.
- `human_approved` (strict boolean or null while pending), `decided_by`, `decided_at`.

### Execution Record *(Proposed)*
- `execution_id`, `proposal_id`, `decision_id`, `client_order_id` (idempotency key).
- `account_mode` (`ibkr_paper`, `ibkr_live`), `broker_order_id`, `instrument_id`, `side`, `quantity`, `order_type`, `limit_price`.
- `status` (`submitted`, `filled`, `cancelled`, `rejected`, `failed`), `filled_qty`, `avg_fill_price`, `submitted_at`, `updated_at`.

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
