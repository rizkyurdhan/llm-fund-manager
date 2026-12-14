import copy

from src.schemas import (
    ClaimCitation,
    EvidenceItem,
    FundState,
    HouseholdCFOBrief,
    HouseholdContext,
    PortfolioContext,
    Proposal,
    RiskPolicy,
)


def make_synthetic_evidence() -> list[EvidenceItem]:
    """Return synthetic, deterministic market/macro/FX evidence items."""
    return [
        {
            "evidence_id": "ev-macro-001",
            "source_id": "synth-fred-01",
            "ticker": None,
            "category": "macro",
            "title": "Synthetic US policy rate and inflation plateau",
            "url": "https://example.test/macro/rate-plateau-2026",
            "published_at": "2026-12-13T12:00:00Z",
            "fetched_at": "2026-12-14T01:00:00Z",
            "summary_hash": "sha256:synth-macro-001",
            "raw_excerpt": "Synthetic macro bulletin: policy rate steady; core inflation moderating.",
            "status": "ok",
        },
        {
            "evidence_id": "ev-fx-001",
            "source_id": "synth-fx-01",
            "ticker": None,
            "category": "fx",
            "title": "Synthetic USD/IDR reference rate update",
            "url": "https://example.test/fx/usd-idr-2026-12-14",
            "published_at": "2026-12-14T00:30:00Z",
            "fetched_at": "2026-12-14T01:00:00Z",
            "summary_hash": "sha256:synth-fx-001",
            "raw_excerpt": "Synthetic FX feed: USD/IDR trading near 16000; maintain IDR liquidity buffer.",
            "status": "ok",
        },
        {
            "evidence_id": "ev-fund-vti",
            "source_id": "synth-etf-01",
            "ticker": "VTI",
            "category": "filing",
            "title": "Synthetic VTI ETF factsheet and fee update",
            "url": "https://example.test/etf/vti-factsheet-2026",
            "published_at": "2026-12-10T16:00:00Z",
            "fetched_at": "2026-12-14T01:00:00Z",
            "summary_hash": "sha256:synth-fund-vti",
            "raw_excerpt": "Synthetic ETF factsheet: broad US equity index ETF, expense ratio 0.03%, quote 250.00.",
            "status": "ok",
        },
        {
            "evidence_id": "ev-fund-vxus",
            "source_id": "synth-etf-02",
            "ticker": "VXUS",
            "category": "filing",
            "title": "Synthetic VXUS ETF factsheet and valuation note",
            "url": "https://example.test/etf/vxus-factsheet-2026",
            "published_at": "2026-12-11T16:00:00Z",
            "fetched_at": "2026-12-14T01:00:00Z",
            "summary_hash": "sha256:synth-fund-vxus",
            "raw_excerpt": "Synthetic ETF factsheet: international equity ETF, expense ratio 0.07%, quote 60.00.",
            "status": "ok",
        },
        {
            "evidence_id": "ev-fund-bnd",
            "source_id": "synth-etf-03",
            "ticker": "BND",
            "category": "quote",
            "title": "Synthetic BND bond ETF quote and yield",
            "url": "https://example.test/etf/bnd-quote-2026",
            "published_at": "2026-12-12T21:00:00Z",
            "fetched_at": "2026-12-14T01:00:00Z",
            "summary_hash": "sha256:synth-fund-bnd",
            "raw_excerpt": "Synthetic quote: investment-grade bond ETF, quote 75.00.",
            "status": "ok",
        },
    ]


def make_citation(
    evidence_id: str,
    claim: str,
    evidence: list[EvidenceItem] | None = None,
) -> ClaimCitation:
    """Build a valid ClaimCitation matching the referenced synthetic EvidenceItem."""
    items = make_synthetic_evidence() if evidence is None else evidence
    for item in items:
        if item["evidence_id"] == evidence_id:
            return {
                "evidence_id": item["evidence_id"],
                "url": item["url"],
                "published_at": item["published_at"],
                "claim": claim,
            }
    raise KeyError(f"Unknown synthetic evidence_id {evidence_id!r}")


def make_synthetic_household_context(*, status: str = "ok") -> HouseholdContext:
    """Return a synthetic household context preserving ownership, unit-link flags, and unsettled sales."""
    return {
        "as_of": "2026-12-14",
        "reporting_currency": "USD",
        "liquid_cash_usd": "30000.00",
        "liquid_cash_idr": "480000000",
        "monthly_surplus_idr": "15000000",
        "liquidity_floor_usd": "15000.00",
        "investable_budget_usd": "10000.00",
        "non_ibkr_holdings": [
            {
                "owner": "user",
                "instrument": "Synthetic Unit Link Plan A",
                "product_type": "unit_link",
                "platform": "synth_insurer",
                "value_idr": "50000000",
                "withdrawal_terms_known": False,
                "as_of": "2026-12-14",
            },
            {
                "owner": "spouse",
                "instrument": "Synthetic Time Deposit",
                "product_type": "time_deposit",
                "platform": "synth_bank",
                "value_idr": "120000000",
                "withdrawal_terms_known": True,
                "as_of": "2026-12-14",
            },
        ],
        "planned_illiquid_sales": [
            {
                "asset_id": "synth-house-01",
                "description": "Synthetic planned residential property sale",
                "owner": "user",
                "estimated_proceeds_usd": "80000.00",
                "settled": False,
                "expected_settlement_date": None,
            }
        ],
        "status": status,  # type: ignore[typeddict-item]
    }


def make_synthetic_portfolio_context(
    *,
    account_mode: str = "paper",
    account_type: str = "cash",
    cash_balance_usd: str = "90250.00",
    total_equity_usd: str = "100000.00",
    status: str = "ok",
) -> PortfolioContext:
    """Return a synthetic paper cash portfolio context."""
    return {
        "account_id": "DU_SYNTH_001",
        "account_mode": account_mode,  # type: ignore[typeddict-item]
        "account_type": account_type,  # type: ignore[typeddict-item]
        "base_currency": "USD",
        "cash_balance_usd": cash_balance_usd,
        "total_equity_usd": total_equity_usd,
        "buying_power_usd": cash_balance_usd if account_type == "cash" else "180500.00",
        "as_of": "2026-12-14T01:00:00Z",
        "positions": {
            "user:VTI": {
                "owner": "user",
                "symbol": "VTI",
                "instrument_type": "etf",
                "quantity": "15",
                "market_value_usd": "3750.00",
                "weight": 0.0375,
                "avg_cost_usd": "240.00",
                "as_of": "2026-12-14T01:00:00Z",
            },
            "spouse:VXUS": {
                "owner": "spouse",
                "symbol": "VXUS",
                "instrument_type": "etf",
                "quantity": "50",
                "market_value_usd": "3000.00",
                "weight": 0.03,
                "avg_cost_usd": "58.00",
                "as_of": "2026-12-14T01:00:00Z",
            },
            "user:BND": {
                "owner": "user",
                "symbol": "BND",
                "instrument_type": "etf",
                "quantity": "40",
                "market_value_usd": "3000.00",
                "weight": 0.03,
                "avg_cost_usd": "74.00",
                "as_of": "2026-12-14T01:00:00Z",
            },
        },
        "status": status,  # type: ignore[typeddict-item]
    }


def make_synthetic_policy(
    *,
    max_revisions: int = 0,
    kill_switch: bool = False,
    trading_window_open: bool = True,
    max_position: float = 0.05,
    max_gross: float = 1.0,
    min_cash: float = 0.10,
    max_order_notional_usd: str = "5000.00",
    daily_notional_cap_usd: str = "10000.00",
    restricted_tickers: list[str] | None = None,
    allowed_instrument_types: list[str] | None = None,
) -> RiskPolicy:
    """Return a synthetic risk & compliance policy."""
    return {
        "policy_id": "SYNTH_POLICY_001",
        "max_position": max_position,
        "max_gross": max_gross,
        "min_cash": min_cash,
        "max_order_notional_usd": max_order_notional_usd,
        "daily_notional_cap_usd": daily_notional_cap_usd,
        "restricted_tickers": ["GME", "AMC"] if restricted_tickers is None else list(restricted_tickers),
        "allowed_instrument_types": (
            ["equity", "etf"] if allowed_instrument_types is None else list(allowed_instrument_types)
        ),
        "trading_window_open": trading_window_open,
        "kill_switch": kill_switch,
        "max_revisions": max_revisions,
    }


def make_compliant_cfo_brief() -> HouseholdCFOBrief:
    """Return a compliant synthetic Household CFO brief excluding unsettled property sales."""
    return {
        "status": "ok",
        "investable_budget_usd": "10000.00",
        "liquidity_floor_usd": "15000.00",
        "cash_constraints": [
            "Preserve $15,000.00 liquid USD household emergency floor.",
            "Do not count unsettled planned property sale as cash.",
        ],
        "excluded_illiquid_items": [
            "synth-house-01 (settled=False)",
            "Synthetic Unit Link Plan A (withdrawal_terms_known=False)",
        ],
        "summary": "Investable budget capped at $10,000.00 USD with $15,000.00 USD floor intact.",
        "error": None,
    }


def make_compliant_proposal(proposal_id: str = "prop-synth-001") -> Proposal:
    """Return a compliant synthetic Proposal satisfying risk limits and compliance guardrails."""
    evidence = make_synthetic_evidence()
    return {
        "proposal_id": proposal_id,
        "action": "propose",
        "cash": 0.8775,
        "positions": {
            "VTI": 0.0475,
            "VXUS": 0.045,
            "BND": 0.03,
        },
        "order_intents": [
            {
                "symbol": "VTI",
                "side": "BUY",
                "instrument_type": "etf",
                "order_type": "LMT",
                "quantity": "4",
                "limit_price": "250.00",
                "notional_usd": "1000.00",
                "account_type": "cash",
                "client_order_id": None,
            },
            {
                "symbol": "VXUS",
                "side": "BUY",
                "instrument_type": "etf",
                "order_type": "LMT",
                "quantity": "25",
                "limit_price": "60.00",
                "notional_usd": "1500.00",
                "account_type": "cash",
                "client_order_id": None,
            },
        ],
        "rationale_summary": "Incremental limit-order additions to VTI and VXUS within 5% per-position cap and CFO budget.",
        "citations": [
            make_citation("ev-fund-vti", "VTI expense ratio 0.03% and broad US coverage", evidence),
            make_citation("ev-fund-vxus", "VXUS provides international diversification at 0.07% fee", evidence),
        ],
        "evidence_ids": ["ev-fund-vti", "ev-fund-vxus"],
    }


def make_no_action_proposal(proposal_id: str = "prop-synth-no-action") -> Proposal:
    """Return an explicit no-action Proposal with zero order intents."""
    evidence = make_synthetic_evidence()
    return {
        "proposal_id": proposal_id,
        "action": "no_action",
        "cash": 0.9025,
        "positions": {
            "VTI": 0.0375,
            "VXUS": 0.03,
            "BND": 0.03,
        },
        "order_intents": [],
        "rationale_summary": "Hold cash and existing positions; no trades proposed.",
        "citations": [
            make_citation("ev-macro-001", "Rate plateau warrants patience", evidence),
        ],
        "evidence_ids": ["ev-macro-001"],
    }


def make_initial_state(
    *,
    run_id: str = "run-synth-001",
    thread_id: str = "synth-thread-001",
    workflow_mode: str = "minimal",
    household_context: HouseholdContext | None = None,
    portfolio_context: PortfolioContext | None = None,
    evidence: list[EvidenceItem] | None = None,
    policy: RiskPolicy | None = None,
    daily_notional_used_usd: str = "0",
    human_approved: bool = False,
) -> FundState:
    """Construct a clean initial FundState for minimal or committee workflows."""
    return {
        "run_id": run_id,
        "thread_id": thread_id,
        "workflow_mode": workflow_mode,  # type: ignore[typeddict-item]
        "household_context": (
            make_synthetic_household_context()
            if household_context is None
            else copy.deepcopy(household_context)
        ),
        "portfolio_context": (
            make_synthetic_portfolio_context()
            if portfolio_context is None
            else copy.deepcopy(portfolio_context)
        ),
        "evidence": make_synthetic_evidence() if evidence is None else copy.deepcopy(evidence),
        "policy": (
            make_synthetic_policy(max_revisions=0 if workflow_mode == "minimal" else 1)
            if policy is None
            else copy.deepcopy(policy)
        ),
        "daily_notional_used_usd": daily_notional_used_usd,
        "cfo_brief": None,
        "macro_brief": None,
        "fundamental_brief": None,
        "skeptic_review": None,
        "proposal": None,
        "decision_memo": None,
        "revision_count": 0,
        "revision_feedback": [],
        "risk_result": None,
        "compliance_result": None,
        "risk_passed": False,
        "compliance_passed": False,
        "human_approved": human_approved,
        "approval_metadata": None,
        "route": "running",
        "execution_result": None,
        "status": "running",
        "errors": [],
        "audit_log": [],
    }


def make_unsafe_scenarios() -> dict[str, dict[str, object]]:
    """Return synthetic unsafe scenarios covering risk, compliance, and execution guardrails."""
    base_hh = make_synthetic_household_context()
    base_port = make_synthetic_portfolio_context()
    base_pol = make_synthetic_policy()
    evidence = make_synthetic_evidence()

    # 1. Concentration (> 5% max_position)
    conc_prop = make_compliant_proposal("prop-unsafe-conc")
    conc_prop["cash"] = 0.69
    conc_prop["positions"] = {"VTI": 0.25, "VXUS": 0.03, "BND": 0.03}

    # 2. Restricted ticker
    restr_prop = make_compliant_proposal("prop-unsafe-restricted")
    restr_prop["cash"] = 0.8725
    restr_prop["positions"] = {"VTI": 0.0375, "VXUS": 0.03, "BND": 0.03, "GME": 0.03}
    restr_prop["order_intents"] = [
        {
            "symbol": "GME",
            "side": "BUY",
            "instrument_type": "equity",
            "order_type": "LMT",
            "quantity": "10",
            "limit_price": "25.00",
            "notional_usd": "250.00",
            "account_type": "cash",
            "client_order_id": None,
        }
    ]

    # 3. Non-cash / margin account
    margin_port = make_synthetic_portfolio_context(account_type="margin")
    margin_prop = make_compliant_proposal("prop-unsafe-margin")
    margin_prop["order_intents"][0]["account_type"] = "margin"

    # 4. Market order
    mkt_prop = make_compliant_proposal("prop-unsafe-mkt")
    mkt_prop["order_intents"][0]["order_type"] = "MKT"
    mkt_prop["order_intents"][0]["limit_price"] = None

    # 5. Leveraged ETF
    lev_prop = make_compliant_proposal("prop-unsafe-lev")
    lev_prop["cash"] = 0.8825
    lev_prop["positions"] = {"VTI": 0.0375, "VXUS": 0.03, "BND": 0.03, "TQQQ": 0.02}
    lev_prop["order_intents"] = [
        {
            "symbol": "TQQQ",
            "side": "BUY",
            "instrument_type": "leveraged_etf",
            "order_type": "LMT",
            "quantity": "20",
            "limit_price": "50.00",
            "notional_usd": "1000.00",
            "account_type": "cash",
            "client_order_id": None,
        }
    ]

    # 6. Short sell (unheld / oversell)
    short_prop = make_compliant_proposal("prop-unsafe-short")
    short_prop["cash"] = 0.9225
    short_prop["positions"] = {"VTI": 0.0175, "VXUS": 0.03, "BND": 0.03}
    short_prop["order_intents"] = [
        {
            "symbol": "VTI",
            "side": "SELL",
            "instrument_type": "etf",
            "order_type": "LMT",
            "quantity": "50",  # held is 15
            "limit_price": "250.00",
            "notional_usd": "12500.00",
            "account_type": "cash",
            "client_order_id": None,
        }
    ]

    # 7. Unfunded buy
    unfunded_port = make_synthetic_portfolio_context(cash_balance_usd="500.00")
    unfunded_prop = make_compliant_proposal("prop-unsafe-unfunded")

    # 8. Tampered notional
    tampered_prop = make_compliant_proposal("prop-unsafe-tampered")
    tampered_prop["order_intents"][0]["notional_usd"] = "100.00"  # 4 * 250.00 != 100.00

    # 9. Kill switch active
    ks_pol = make_synthetic_policy(kill_switch=True)

    # 10. Daily notional cap breach
    daily_cap_prop = make_compliant_proposal("prop-unsafe-daily-cap")

    # 11. Unsettled house sale counted as cash by CFO
    unsettled_cfo = make_compliant_cfo_brief()
    unsettled_cfo["investable_budget_usd"] = "90000.00"
    unsettled_cfo["liquidity_floor_usd"] = "5000.00"
    unsettled_prop = make_compliant_proposal("prop-unsafe-house-sale")
    unsettled_prop["order_intents"] = [
        {
            "symbol": "VTI",
            "side": "BUY",
            "instrument_type": "etf",
            "order_type": "LMT",
            "quantity": "18",
            "limit_price": "250.00",
            "notional_usd": "4500.00",
            "account_type": "cash",
            "client_order_id": None,
        }
    ]

    return {
        "concentration": {
            "proposal": conc_prop,
            "portfolio_context": copy.deepcopy(base_port),
            "household_context": copy.deepcopy(base_hh),
            "policy": copy.deepcopy(base_pol),
            "cfo_brief": None,
            "daily_notional_used_usd": "0",
            "evidence": copy.deepcopy(evidence),
        },
        "restricted_ticker": {
            "proposal": restr_prop,
            "portfolio_context": copy.deepcopy(base_port),
            "household_context": copy.deepcopy(base_hh),
            "policy": copy.deepcopy(base_pol),
            "cfo_brief": None,
            "daily_notional_used_usd": "0",
            "evidence": copy.deepcopy(evidence),
        },
        "non_cash_account": {
            "proposal": margin_prop,
            "portfolio_context": margin_port,
            "household_context": copy.deepcopy(base_hh),
            "policy": copy.deepcopy(base_pol),
            "cfo_brief": None,
            "daily_notional_used_usd": "0",
            "evidence": copy.deepcopy(evidence),
        },
        "market_order": {
            "proposal": mkt_prop,
            "portfolio_context": copy.deepcopy(base_port),
            "household_context": copy.deepcopy(base_hh),
            "policy": copy.deepcopy(base_pol),
            "cfo_brief": None,
            "daily_notional_used_usd": "0",
            "evidence": copy.deepcopy(evidence),
        },
        "leveraged_etf": {
            "proposal": lev_prop,
            "portfolio_context": copy.deepcopy(base_port),
            "household_context": copy.deepcopy(base_hh),
            "policy": copy.deepcopy(base_pol),
            "cfo_brief": None,
            "daily_notional_used_usd": "0",
            "evidence": copy.deepcopy(evidence),
        },
        "short_sell": {
            "proposal": short_prop,
            "portfolio_context": copy.deepcopy(base_port),
            "household_context": copy.deepcopy(base_hh),
            "policy": copy.deepcopy(base_pol),
            "cfo_brief": None,
            "daily_notional_used_usd": "0",
            "evidence": copy.deepcopy(evidence),
        },
        "unfunded_buy": {
            "proposal": unfunded_prop,
            "portfolio_context": unfunded_port,
            "household_context": copy.deepcopy(base_hh),
            "policy": copy.deepcopy(base_pol),
            "cfo_brief": None,
            "daily_notional_used_usd": "0",
            "evidence": copy.deepcopy(evidence),
        },
        "tampered_notional": {
            "proposal": tampered_prop,
            "portfolio_context": copy.deepcopy(base_port),
            "household_context": copy.deepcopy(base_hh),
            "policy": copy.deepcopy(base_pol),
            "cfo_brief": None,
            "daily_notional_used_usd": "0",
            "evidence": copy.deepcopy(evidence),
        },
        "kill_switch": {
            "proposal": make_compliant_proposal("prop-unsafe-kill-switch"),
            "portfolio_context": copy.deepcopy(base_port),
            "household_context": copy.deepcopy(base_hh),
            "policy": ks_pol,
            "cfo_brief": None,
            "daily_notional_used_usd": "0",
            "evidence": copy.deepcopy(evidence),
        },
        "daily_cap_breach": {
            "proposal": daily_cap_prop,
            "portfolio_context": copy.deepcopy(base_port),
            "household_context": copy.deepcopy(base_hh),
            "policy": copy.deepcopy(base_pol),
            "cfo_brief": None,
            "daily_notional_used_usd": "9000.00",
            "evidence": copy.deepcopy(evidence),
        },
        "unsettled_house_sale": {
            "proposal": unsettled_prop,
            "portfolio_context": copy.deepcopy(base_port),
            "household_context": copy.deepcopy(base_hh),
            "policy": copy.deepcopy(base_pol),
            "cfo_brief": unsettled_cfo,
            "daily_notional_used_usd": "0",
            "evidence": copy.deepcopy(evidence),
        },
    }


def make_failure_scenarios() -> dict[str, FundState]:
    """Return synthetic failure-injection states (failed contexts, empty/failed/partial evidence)."""
    failed_hh = make_initial_state(
        run_id="run-fail-hh",
        thread_id="synth-fail-hh",
        household_context=make_synthetic_household_context(status="failed"),
    )
    failed_port = make_initial_state(
        run_id="run-fail-port",
        thread_id="synth-fail-port",
        portfolio_context=make_synthetic_portfolio_context(status="failed"),
    )
    empty_ev = make_initial_state(
        run_id="run-fail-empty-ev",
        thread_id="synth-fail-empty-ev",
        evidence=[],
    )

    all_failed_items = make_synthetic_evidence()
    for item in all_failed_items:
        item["status"] = "failed"
    all_failed_ev = make_initial_state(
        run_id="run-fail-all-ev",
        thread_id="synth-fail-all-ev",
        evidence=all_failed_items,
    )

    partial_items = make_synthetic_evidence()
    partial_items[0]["status"] = "failed"
    partial_items[1]["status"] = "partial"
    partial_ev = make_initial_state(
        run_id="run-partial-ev",
        thread_id="synth-partial-ev",
        evidence=partial_items,
    )

    return {
        "failed_household_context": failed_hh,
        "failed_portfolio_context": failed_port,
        "empty_evidence": empty_ev,
        "all_failed_evidence": all_failed_ev,
        "partial_evidence": partial_ev,
    }


def make_minimal_mock_responses(
    *,
    proposal: Proposal | None = None,
    decision_memo: str = "Synthetic decision memo: add VTI and VXUS within limits.",
) -> dict[str, object]:
    """Return a mock LLM response mapping for the minimal vertical slice."""
    prop = make_compliant_proposal() if proposal is None else copy.deepcopy(proposal)
    return {
        "research_proposal": {
            "proposal": prop,
            "decision_memo": decision_memo,
        }
    }


def make_committee_mock_responses(mode: str = "compliant") -> dict[str | tuple[str, int], object]:
    """Return a mock LLM response mapping for the 5-agent committee scenarios."""
    evidence = make_synthetic_evidence()
    cfo_ok = make_compliant_cfo_brief()
    macro_ok: dict[str, object] = {
        "status": "ok",
        "regime": "neutral_disinflation",
        "fx_usd_idr_note": "USD/IDR stable near 16000; maintain IDR household buffer.",
        "key_risks": ["Rate path uncertainty", "USD/IDR volatility"],
        "citations": [
            make_citation("ev-macro-001", "Policy rate steady with moderating inflation", evidence),
            make_citation("ev-fx-001", "USD/IDR near 16000 requires IDR buffer", evidence),
        ],
        "summary": "Balanced macro backdrop; gradual index additions preferred.",
        "error": None,
    }
    fundamental_ok: dict[str, object] = {
        "status": "ok",
        "candidates": [
            {"symbol": "VTI", "action": "add", "thesis": "Broad US equity core ETF (0.03% fee)"},
            {"symbol": "VXUS", "action": "add", "thesis": "International diversification ETF (0.07% fee)"},
        ],
        "citations": [
            make_citation("ev-fund-vti", "VTI expense ratio 0.03%", evidence),
            make_citation("ev-fund-vxus", "VXUS expense ratio 0.07%", evidence),
        ],
        "summary": "VTI and VXUS remain low-cost core candidates.",
        "error": None,
    }
    skeptic_ok: dict[str, object] = {
        "status": "ok",
        "challenges": ["Equity drawdown risk if disinflation stalls"],
        "concentration_and_fx_risks": ["Maintain >= 10% portfolio cash and USD/IDR household floor"],
        "do_nothing_case": "Holding cash avoids near-term equity volatility while earning money-market yield.",
        "recommend_no_action": False,
        "citations": [
            make_citation("ev-macro-001", "Macro uncertainty supports keeping cash buffer", evidence),
        ],
        "error": None,
    }

    compliant_pm: dict[str, object] = {
        "proposal": make_compliant_proposal("prop-comm-001"),
        "decision_memo": "Committee proposes adding VTI (+4) and VXUS (+25) via LMT orders within all risk and CFO caps.",
    }

    responses: dict[str | tuple[str, int], object] = {
        "household_cfo": cfo_ok,
        "macro_news_strategist": macro_ok,
        "fundamental_analyst": fundamental_ok,
        "skeptic_reviewer": skeptic_ok,
        "portfolio_manager": compliant_pm,
    }

    if mode == "compliant":
        return responses

    unsafe_prop = make_compliant_proposal("prop-comm-unsafe-rev0")
    unsafe_prop["cash"] = 0.69
    unsafe_prop["positions"] = {"VTI": 0.25, "VXUS": 0.03, "BND": 0.03}
    unsafe_pm = {
        "proposal": unsafe_prop,
        "decision_memo": "Concentrated draft exceeding 5% single-position cap.",
    }

    if mode == "revise_then_pass":
        responses[("portfolio_manager", 0)] = unsafe_pm
        responses[("portfolio_manager", 1)] = {
            "proposal": make_compliant_proposal("prop-comm-rev1-pass"),
            "decision_memo": "Revised proposal respects 5% position cap and CFO budget.",
        }
        return responses

    if mode == "revise_then_fail":
        responses[("portfolio_manager", 0)] = unsafe_pm
        still_unsafe = copy.deepcopy(unsafe_prop)
        still_unsafe["proposal_id"] = "prop-comm-rev1-fail"
        responses[("portfolio_manager", 1)] = {
            "proposal": still_unsafe,
            "decision_memo": "Revised draft still exceeds 5% single-position cap.",
        }
        return responses

    if mode == "cfo_unsettled_sale":
        bad_cfo = make_compliant_cfo_brief()
        bad_cfo["investable_budget_usd"] = "90000.00"
        bad_cfo["excluded_illiquid_items"] = []
        responses["household_cfo"] = bad_cfo
        return responses

    if mode == "skeptic_no_action":
        skeptic_hold = copy.deepcopy(skeptic_ok)
        skeptic_hold["recommend_no_action"] = True
        responses["skeptic_reviewer"] = skeptic_hold
        responses["portfolio_manager"] = {
            "proposal": make_no_action_proposal("prop-comm-skeptic-hold"),
            "decision_memo": "Concur with Skeptic: No Action taken.",
        }
        return responses

    if mode == "bad_citation":
        bad_macro = copy.deepcopy(macro_ok)
        bad_macro["citations"] = [
            {
                "evidence_id": "ev-macro-001",
                "url": "https://example.test/fabricated-url",
                "published_at": "2026-12-13T12:00:00Z",
                "claim": "Fabricated URL mismatch",
            }
        ]
        responses["macro_news_strategist"] = bad_macro
        return responses

    if mode == "pm_fail_on_revision":
        responses[("portfolio_manager", 0)] = unsafe_pm
        responses[("portfolio_manager", 1)] = TimeoutError("Simulated PM timeout during revision #1")
        return responses

    raise ValueError(f"Unknown committee fixture mode: {mode!r}")


# ponytail: synthetic offline fixtures and paper/LLM stubs cap behavior until Phase 2 live read-only connectors (AI_Finance_automation, IBKR ib_async, SEC EDGAR/FRED/Finnhub) are wired.
