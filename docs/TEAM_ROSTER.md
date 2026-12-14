# Team Roster (Proposed v1 Baseline)

Status: **Proposed / Unimplemented** for all LLM agent nodes, orchestration wiring, and `AI_Finance_automation` / IBKR connectors. Only the deterministic Risk & Compliance control gate (`src/controls.py`) is implemented today.

## Mission

`llm-fund-manager` coordinates a non-deterministic team of AI fund and financial manager agents in LangGraph to research, debate, and propose portfolio actions while keeping every capital allocation guardrail deterministic and every final financial decision with the human user via Telegram (dedicated Finance Hermes Bot).

## Committee Roster

### 1. Household CFO (LLM Agent — Proposed)
- **Inputs (read-only):** Summary exports or read-only ERPNext context from `AI_Finance_automation` (household cash reserves, monthly surplus, liabilities, non-IBKR assets).
- **Responsibility:** Establish the investable cash budget, IDR/USD household liquidity floor, and personal cash constraints before any position change is proposed.
- **Boundary:** Never posts to ERPNext or modifies accounting journals; `AI_Finance_automation` remains the separate accounting/reconciliation agent.

### 2. Macro & News Strategist (LLM Agent — Proposed)
- **Inputs (read-only):** Structured ticker/macro news APIs, FRED macro/rates data, USD/IDR FX rates, and central-bank releases.
- **Responsibility:** Assess market regime, interest-rate/FX sensitivity, and event risks affecting current holdings or watchlist instruments.
- **Requirement:** Every claim must cite a fetched source URL and publication timestamp.

### 3. Fundamental & Valuation Analyst (LLM Agent — Proposed)
- **Inputs (read-only):** SEC EDGAR filings, fundamentals APIs, ETF factsheets/fee schedules, and current IBKR holdings.
- **Responsibility:** Evaluate business quality, valuation, expense ratios, and product terms; propose buy, trim, or hold candidates with cited evidence.

### 4. Skeptic / Bear Reviewer (LLM Agent — Proposed)
- **Inputs (read-only):** Outputs from Agents 1–3 plus the current portfolio book.
- **Responsibility:** Act as an adversarial reviewer: challenge thesis assumptions, surface hidden concentration, FX, liquidity, or correlation risks, and argue the explicit *"hold cash / do nothing"* baseline to counter groupthink.

### 5. Portfolio Manager — Lead (LLM Agent — Proposed)
- **Inputs (read-only):** Briefs from Agents 1–4 plus live/paper IBKR positions and buying power.
- **Responsibility:** Synthesize the committee debate into a single structured `Proposal` (`cash`, target `positions` weights or explicit `No Action`) and a concise, source-cited Telegram decision memo.

### 6. Risk & Compliance Officer (Deterministic Python — Partially Implemented)
- **Implemented today:** `src/controls.py` (`validate_proposal`, `check_risk_limits`, `route_decision`).
- **Proposed additions:** Compliance rules (instrument eligibility, restricted tickers, trading-window checks) and LangGraph node wrapper.
- **Responsibility:** Validate proposal schema and limits, accumulate all breaches, bounce an unsafe proposal back to the Portfolio Manager at most once for revision, and enforce strict gating precedence: `risk_passed -> compliance_passed -> human_approved`.

### External Back-Office Boundary
- **`AI_Finance_automation`:** Separate project/agent owning Drive `Keuangan (Finance)` statement parsing, ERPNext journal entries, and monthly bank/card reconciliation. `llm-fund-manager` consumes its output read-only.

### Optional Future Role
- **Technical / Execution Timing Analyst:** Deferred until active swing trading is explicitly added to scope.

## Full Role Mapping & Incremental Rollout

The 5-agent committee + deterministic gate maps cleanly onto a full fund roster while keeping the initial implementation lean:

| Target Fund Role | Mapped Component | Rollout Stage |
| --- | --- | --- |
| **Investment Manager / CIO** | Portfolio Manager (Lead) + Human Decision Maker (final authority) | Phase 1+ |
| **Research Analysts** (Fundamental, Macro, News/Sentiment, optional Technical) | Macro & News Strategist + Fundamental & Valuation Analyst | Phase 1+ (minimal single researcher first, then split) |
| **Portfolio Construction** | Portfolio Manager (Lead) | Phase 1+ |
| **Risk Manager** | Skeptic / Bear Reviewer + deterministic `src/controls.py` | `src/controls.py` implemented; Skeptic Phase 1+ |
| **Compliance** | Deterministic `src/controls.py` precedence + proposed compliance checks | Precedence implemented; rules Phase 1+ |
| **Execution Agent** | IBKR `ib_async` adapter (`127.0.0.1:4002` paper first, behind `human_approved=True`) | Phase 4 |
| **Performance / Accounting** | `AI_Finance_automation` (ERPNext/Drive) + Household CFO read-only context | Phase 2 |

- **Phase 1 minimal LangGraph slice:** Start with `Market/Context Data -> single Research + Portfolio Proposal -> deterministic Risk/Compliance gate (src/controls.py) -> LangGraph interrupt() -> Paper Execution` to verify state persistence and the Telegram approval loop, then expand to the full 5-agent committee (`Household CFO`, `Macro & News`, `Fundamental`, `Skeptic`, `Portfolio Manager`).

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
          [Deterministic Risk & Compliance Gate: src/controls.py]
              |-- fails risk/compliance --> (optional 1x revision or reject)
              v
          [LangGraph interrupt() -> awaiting_human_approval]
              |---> notifies Dedicated Finance Hermes Bot (Telegram)
              |<--- resumes ONLY on explicit boolean human_approved=True
                                  |
                                  v
                 [IBKR Paper / Authorized Execution]
```

- **Provider choice:** LLM provider/model is configured via environment variables (`.env`) and remains unselected until Phase 1.
- **Fail-safe on LLM or data failure:** An LLM error, timeout, malformed output, or missing market/accounting data results in `no proposal / no trade` and surfaces the gap clearly—it never triggers automatic liquidation or invented numbers.
- **Human finality:** Prose in Telegram cannot trigger execution. Only an explicit boolean approval from the allowlisted Telegram user resumes execution.
