# Team Roster (Phase 1 Implemented on Mocked Data)

Status: **Phase 1 implemented on mocked/synthetic data with a pluggable `LLMClient` (`src/llm.py`) and `SqliteSaver` checkpointer (`src/graph_minimal.py`, `src/graph_committee.py`).** The 5-agent committee nodes (`src/agents.py`), shared LangGraph gate/approval nodes (`src/graph_nodes.py`), deterministic Risk & Compliance controls (`src/controls.py`, `src/compliance.py`), and deterministic paper-execution stub (`src/paper_executor.py`) are implemented. Live `AI_Finance_automation` connectors, live News/SEC/FRED API tools, live LLM provider adapters, Finance Hermes Bot / Telegram webhook / MCP bridge, and IBKR `ib_async` execution remain **Proposed / Unimplemented (Phase 2–4)**.

## Mission

`llm-fund-manager` coordinates a non-deterministic team of AI fund and financial manager agents in LangGraph to research, debate, and propose portfolio actions while keeping every capital allocation guardrail deterministic and every final financial decision with the human user via Telegram (dedicated Finance Hermes Bot).

## Committee Roster

### 1. Household CFO (`make_household_cfo_node` in `src/agents.py` — Implemented on Mocked Data)
- **Inputs (read-only):** Summary context (`HouseholdContext`; synthetic fixtures in Phase 1, `AI_Finance_automation` exports or read-only ERPNext context in Phase 2) covering household cash reserves, monthly surplus, liabilities, non-IBKR assets, and `planned_illiquid_sales`.
- **Responsibility:** Establish the investable cash budget, IDR/USD household liquidity floor, and personal cash constraints before any position change is proposed; deterministic post-validation fails safe to `No Action` if unsettled sales (`settled=False`) are counted as cash or exceed `household_context["investable_budget_usd"]`.
- **Boundary:** Never posts to ERPNext or modifies accounting journals; `AI_Finance_automation` remains the separate accounting/reconciliation agent.

### 2. Macro & News Strategist (`make_macro_news_strategist_node` in `src/agents.py` — Implemented on Mocked Data)
- **Inputs (read-only):** Structured `EvidenceItem` records (synthetic in Phase 1; ticker/macro news APIs, FRED macro/rates data, USD/IDR FX rates, and central-bank releases in Phase 2).
- **Responsibility:** Assess market regime, interest-rate/FX sensitivity, and event risks affecting current holdings or watchlist instruments.
- **Requirement:** Every claim must pass `validate_citations` (`src/llm.py`) against an `"ok"` `evidence_id` with exact `url` match and non-empty `published_at`.

### 3. Fundamental & Valuation Analyst (`make_fundamental_analyst_node` in `src/agents.py` — Implemented on Mocked Data)
- **Inputs (read-only):** Structured `EvidenceItem` records and `PortfolioContext` (synthetic in Phase 1; SEC EDGAR filings, fundamentals APIs, ETF factsheets/fee schedules, and IBKR holdings in Phase 2).
- **Responsibility:** Evaluate business quality, valuation, expense ratios, and product terms; propose buy, trim, or hold candidates with cited evidence validated by `validate_citations`.

### 4. Skeptic / Bear Reviewer (`make_skeptic_reviewer_node` in `src/agents.py` — Implemented on Mocked Data)
- **Inputs (read-only):** Briefs from Agents 1–3 (`cfo_brief`, `macro_brief`, `fundamental_brief`) plus current `PortfolioContext` and `EvidenceItem`s.
- **Responsibility:** Fan-in reviewer that short-circuits to fail-safe `No Action` if any specialist brief failed; otherwise challenges thesis assumptions, surfaces hidden concentration, FX, liquidity, or correlation risks, states the explicit *"hold cash / do nothing"* baseline (`recommend_no_action`), and passes citation validation.

### 5. Portfolio Manager — Lead (`make_portfolio_manager_node` in `src/agents.py` — Implemented on Mocked Data)
- **Inputs (read-only):** Briefs from Agents 1–4 plus `PortfolioContext`, `RiskPolicy`, and any `revision_feedback` from `deterministic_gate_node`.
- **Responsibility:** Synthesize the committee debate into a single structured `Proposal` (`cash`, target `positions` weights, `order_intents`, or explicit `action="no_action"`) and a concise, source-cited `decision_memo`.

### 6. Risk & Compliance Officer (Deterministic Python — Implemented for Phase 1)
- **Implemented today:** `src/controls.py` (`validate_proposal`, `check_risk_limits`, `route_decision`), `src/compliance.py` (`evaluate_compliance`), and `deterministic_gate_node` in `src/graph_nodes.py`.
- **Proposed additions (Phase 2–4):** Live account/symbol feeds and persistent SQLite audit ledger tables beyond LangGraph checkpoints.
- **Responsibility:** Validate proposal schema and limits, enforce cash-account/limit-order/notional/CFO-budget/instrument-eligibility/restricted-ticker rules, accumulate all breaches, bounce an unsafe proposal back to the Portfolio Manager at most once (`0 <= max_revisions <= 1`), and enforce strict gating precedence: `risk_passed -> compliance_passed -> human_approved`.

### External Back-Office Boundary
- **`AI_Finance_automation`:** Separate project/agent owning Drive `Keuangan (Finance)` statement parsing, ERPNext journal entries, and monthly bank/card reconciliation. `llm-fund-manager` consumes its output read-only.

### Optional Future Role
- **Technical / Execution Timing Analyst:** Deferred until active swing trading is explicitly added to scope.

## Full Role Mapping & Incremental Rollout

The 5-agent committee + deterministic gate maps cleanly onto a full fund roster while keeping the initial implementation lean:

| Target Fund Role | Mapped Component | Rollout Stage |
| --- | --- | --- |
| **Investment Manager / CIO** | Portfolio Manager (Lead) + Human Decision Maker (final authority) | Phase 1 implemented (mocked data); Telegram loop Phase 3 |
| **Research Analysts** (Fundamental, Macro, News/Sentiment, optional Technical) | Macro & News Strategist + Fundamental & Valuation Analyst (`src/agents.py`) | Phase 1 implemented (mocked data); live APIs Phase 2 |
| **Portfolio Construction** | Portfolio Manager (Lead) (`src/agents.py`) | Phase 1 implemented (mocked data) |
| **Risk Manager** | Skeptic / Bear Reviewer (`src/agents.py`) + deterministic `src/controls.py` | Phase 1 implemented (mocked data) |
| **Compliance** | Deterministic `src/controls.py` precedence + `src/compliance.py` (`evaluate_compliance`) | Phase 1 implemented |
| **Execution Agent** | Paper stub (`src/paper_executor.py`) now; IBKR `ib_async` adapter (`127.0.0.1:4002` paper first) later | Stub Phase 1; IBKR `ib_async` Phase 4 |
| **Performance / Accounting** | Household CFO (`src/agents.py`) on `HouseholdContext` now; `AI_Finance_automation` live connector later | Stub/synthetic Phase 1; live connector Phase 2 |

- **Implemented Phase 1 graphs:** Both the minimal vertical slice (`src/graph_minimal.py`: `prepare_context -> research_and_propose -> deterministic_gate -> human_approval -> paper_execute`) and the 5-agent committee (`src/graph_committee.py`) run end-to-end on synthetic fixtures (`src/fixtures.py`) with `SqliteSaver` checkpointing.

## LangGraph Execution Flow & Failure Semantics

```text
[Household CFO] + [Macro & News Strategist] + [Fundamental Analyst]   (parallel)
                                  |
                                  v
                       [Skeptic / Bear Reviewer]
                                  |
                                  v
                       [Portfolio Manager (Lead)]
                                  |
                                  v
          [Deterministic Risk & Compliance Gate: src/controls.py + src/compliance.py]
              |-- fails risk/compliance --> (max 1x revision or reject)
              v
          [LangGraph interrupt() -> awaiting_human_approval]
              |---> (Phase 3 Proposed: Dedicated Finance Hermes Bot / Telegram)
              |<--- resumes ONLY on strict boolean human_approved=True
                                  |
                                  v
     [Paper Execution Stub (src/paper_executor.py); IBKR Paper Phase 4 Proposed]
```

- **Provider choice:** `src/llm.py` provides `LLMConfig` (`LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_TIMEOUT_SECONDS`), `LLMClient`, `MockLLMClient`, and `build_llm_client`; live provider adapter wiring remains unselected/unimplemented until Phase 2.
- **Fail-safe on LLM or data failure:** An LLM error, timeout, malformed output, invalid citation, or missing/failed critical input clears any prior proposal (`proposal = None`), records structured errors, and routes to `no_action` (`skipped_no_action`)—it never triggers automatic liquidation or invented numbers.
- **Human finality:** Prose cannot trigger execution. `human_approval_node` (`src/graph_nodes.py`) accepts only strict boolean `True` (or a dict with strict boolean `human_approved=True` and matching `proposal_id`/`thread_id`); Telegram integration via the dedicated Finance Hermes Bot is Phase 3.
