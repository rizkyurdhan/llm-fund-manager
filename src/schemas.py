import operator
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, TypedDict


class EvidenceItem(TypedDict):
    evidence_id: str
    source_id: str
    ticker: str | None
    category: Literal["news", "filing", "macro", "fx", "quote"]
    title: str
    url: str
    published_at: str
    fetched_at: str
    summary_hash: str
    raw_excerpt: str
    status: Literal["ok", "partial", "failed"]


class HouseholdContext(TypedDict):
    as_of: str
    reporting_currency: str
    liquid_cash_usd: str
    liquid_cash_idr: str
    monthly_surplus_idr: str
    liquidity_floor_usd: str
    investable_budget_usd: str
    non_ibkr_holdings: list[dict[str, object]]
    planned_illiquid_sales: list[dict[str, object]]
    status: Literal["ok", "partial", "failed"]


class PortfolioContext(TypedDict):
    account_id: str
    account_mode: Literal["paper", "live"]
    account_type: Literal["cash", "margin"]
    base_currency: str
    cash_balance_usd: str
    total_equity_usd: str
    buying_power_usd: str
    as_of: str
    positions: dict[str, dict[str, object]]
    status: Literal["ok", "partial", "failed"]


class RiskPolicy(TypedDict):
    policy_id: str
    max_position: float
    max_gross: float
    min_cash: float
    max_order_notional_usd: str
    daily_notional_cap_usd: str
    restricted_tickers: list[str]
    allowed_instrument_types: list[str]
    trading_window_open: bool
    kill_switch: bool
    max_revisions: int


class ClaimCitation(TypedDict):
    evidence_id: str
    url: str
    published_at: str
    claim: str


class HouseholdCFOBrief(TypedDict):
    status: Literal["ok", "failed"]
    investable_budget_usd: str
    liquidity_floor_usd: str
    cash_constraints: list[str]
    excluded_illiquid_items: list[str]
    summary: str
    error: str | None


class MacroNewsBrief(TypedDict):
    status: Literal["ok", "failed"]
    regime: str
    fx_usd_idr_note: str
    key_risks: list[str]
    citations: list[ClaimCitation]
    summary: str
    error: str | None


class FundamentalBrief(TypedDict):
    status: Literal["ok", "failed"]
    candidates: list[dict[str, object]]
    citations: list[ClaimCitation]
    summary: str
    error: str | None


class SkepticReview(TypedDict):
    status: Literal["ok", "failed"]
    challenges: list[str]
    concentration_and_fx_risks: list[str]
    do_nothing_case: str
    recommend_no_action: bool
    citations: list[ClaimCitation]
    error: str | None


class OrderIntent(TypedDict):
    symbol: str
    side: Literal["BUY", "SELL"]
    instrument_type: str
    order_type: str
    quantity: str
    limit_price: str | None
    notional_usd: str
    account_type: str
    client_order_id: str | None


class Proposal(TypedDict):
    proposal_id: str
    action: Literal["propose", "no_action"]
    cash: float
    positions: dict[str, float]
    order_intents: list[OrderIntent]
    rationale_summary: str
    citations: list[ClaimCitation]
    evidence_ids: list[str]


class RiskCheckResult(TypedDict):
    passed: bool
    validation_ok: bool
    validation_errors: list[str]
    violations: list[str]
    metrics: dict[str, float]


class ComplianceCheckResult(TypedDict):
    passed: bool
    violations: list[str]
    checks: dict[str, bool]


class PaperExecutionResult(TypedDict):
    executed: bool
    status: Literal[
        "filled_paper",
        "rejected",
        "blocked_kill_switch",
        "skipped_no_action",
        "skipped_not_approved",
    ]
    orders: list[dict[str, object]]
    total_notional_usd: str
    errors: list[str]
    executed_at: str | None


class FundState(TypedDict):
    run_id: str
    thread_id: str
    workflow_mode: Literal["minimal", "committee"]
    household_context: HouseholdContext
    portfolio_context: PortfolioContext
    evidence: list[EvidenceItem]
    policy: RiskPolicy
    daily_notional_used_usd: str
    cfo_brief: HouseholdCFOBrief | None
    macro_brief: MacroNewsBrief | None
    fundamental_brief: FundamentalBrief | None
    skeptic_review: SkepticReview | None
    proposal: Proposal | None
    decision_memo: str | None
    revision_count: int
    revision_feedback: list[str]
    risk_result: RiskCheckResult | None
    compliance_result: ComplianceCheckResult | None
    risk_passed: bool
    compliance_passed: bool
    human_approved: bool
    approval_metadata: dict[str, object] | None
    route: str
    execution_result: PaperExecutionResult | None
    status: str
    errors: Annotated[list[dict[str, object]], operator.add]
    audit_log: Annotated[list[dict[str, object]], operator.add]


_MAX_DECIMAL_ABS_EXPONENT = 30


def parse_decimal(
    value: object,
    label: str = "value",
    *,
    allow_negative: bool = True,
    allow_zero: bool = True,
) -> Decimal:
    """Parse a finite Decimal from Decimal, int (excluding bool), or string."""
    if isinstance(value, (bool, float)) or value is None:
        raise ValueError(f"{label} must be a decimal string, int, or Decimal")
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{label} must be a non-empty decimal string")
        try:
            parsed = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"{label} is not a valid decimal: {value!r}") from exc
    else:
        raise ValueError(f"{label} must be a decimal string, int, or Decimal")

    if parsed.is_nan() or parsed.is_infinite() or parsed.is_snan():
        raise ValueError(f"{label} must be finite")
    if abs(parsed.adjusted()) > _MAX_DECIMAL_ABS_EXPONENT:
        raise ValueError(f"{label} magnitude out of bounds")
    if not allow_negative and parsed < Decimal("0"):
        raise ValueError(f"{label} must be non-negative")
    if not allow_zero and parsed == Decimal("0"):
        raise ValueError(f"{label} must be non-zero")
    return parsed


def parse_finite_float(value: object, label: str = "value") -> float:
    """Validate a finite int/float (excluding bool) and normalize -0.0 to 0.0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite real number")
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise ValueError(f"{label} must be a finite real number") from exc
    if numeric != numeric or numeric == float("inf") or numeric == float("-inf"):
        raise ValueError(f"{label} must be a finite real number")
    return 0.0 if numeric == 0 else numeric


def normalize_non_empty_str(value: object, label: str = "value") -> str:
    """Require a string that is non-empty after stripping surrounding whitespace."""
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a non-empty string")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{label} must be a non-empty string")
    return normalized


def clamp_max_revisions(value: object) -> int:
    """Validate an integer revision budget and clamp it into [0, 1]."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("max_revisions must be an int")
    if value < 0:
        return 0
    if value > 1:
        return 1
    return value
