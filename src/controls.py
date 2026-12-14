_SUM_TOLERANCE = 1e-12


def _to_finite_real(value: object, label: str) -> float:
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


def _normalize_symbol(symbol: object) -> str:
    """Require a non-empty string instrument key and strip surrounding whitespace."""
    if not isinstance(symbol, str):
        raise ValueError("position symbol must be a non-empty string")
    normalized = symbol.strip()
    if not normalized:
        raise ValueError("position symbol must be a non-empty string")
    return normalized


def _parse_non_negative_limit(
    limits: dict[str, object], key: str
) -> float | None:
    """Parse an optional non-negative limit value from a limits mapping."""
    if key not in limits or limits[key] is None:
        return None
    value = _to_finite_real(limits[key], key)
    if value < 0:
        raise ValueError(f"{key} must be non-negative")
    return value


def validate_proposal(
    proposal: dict[str, object],
    max_position: float = 0.05,
    max_gross: float = 1.0,
) -> dict[str, object]:
    """Validate proposal structure and accumulate position/gross limit breaches."""
    max_pos_limit = _to_finite_real(max_position, "max_position")
    if max_pos_limit < 0:
        raise ValueError("max_position must be non-negative")
    max_gross_limit = _to_finite_real(max_gross, "max_gross")
    if max_gross_limit < 0:
        raise ValueError("max_gross must be non-negative")

    if not isinstance(proposal, dict):
        raise ValueError("proposal must be a dict")
    if "cash" not in proposal or "positions" not in proposal:
        raise ValueError("proposal must include 'cash' and 'positions'")

    cash = _to_finite_real(proposal["cash"], "cash")
    if cash < 0:
        raise ValueError("cash must be non-negative")

    raw_positions = proposal["positions"]
    if not isinstance(raw_positions, dict):
        raise ValueError("positions must be a dict")

    normalized_positions: dict[str, float] = {}
    for raw_symbol, raw_weight in raw_positions.items():
        symbol = _normalize_symbol(raw_symbol)
        if symbol in normalized_positions:
            raise ValueError(f"duplicate position symbol after normalization: {symbol!r}")
        normalized_positions[symbol] = _to_finite_real(
            raw_weight, f"position {symbol}"
        )

    errors: list[str] = []
    for symbol, weight in normalized_positions.items():
        if weight < 0:
            errors.append(
                f"position {symbol} weight {weight} must be non-negative"
            )
        if weight > max_pos_limit:
            errors.append(
                f"position {symbol} weight {weight} exceeds max_position {max_pos_limit}"
            )

    gross = sum(abs(weight) for weight in normalized_positions.values())
    if gross > max_gross_limit + _SUM_TOLERANCE:
        errors.append(
            f"gross exposure {gross} exceeds max_gross {max_gross_limit}"
        )

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "positions": normalized_positions,
    }


def check_risk_limits(
    portfolio: dict[str, object],
    limits: dict[str, object],
) -> dict[str, object]:
    """Evaluate portfolio weights and cash against optional risk guardrails."""
    if not isinstance(portfolio, dict):
        raise ValueError("portfolio must be a dict")
    if not isinstance(limits, dict):
        raise ValueError("limits must be a dict")
    if "positions" not in portfolio or not isinstance(portfolio["positions"], dict):
        raise ValueError("portfolio must include a positions dict")
    if len(portfolio["positions"]) == 0:
        raise ValueError("portfolio positions must not be empty")

    normalized_positions: dict[str, float] = {}
    for raw_symbol, raw_weight in portfolio["positions"].items():
        symbol = _normalize_symbol(raw_symbol)
        if symbol in normalized_positions:
            raise ValueError(f"duplicate position symbol after normalization: {symbol!r}")
        weight = _to_finite_real(raw_weight, f"position {symbol}")
        if weight < 0:
            raise ValueError(f"position {symbol} weight must be non-negative")
        normalized_positions[symbol] = weight

    gross = sum(normalized_positions.values())

    if "cash" in portfolio:
        explicit_cash = True
        cash = _to_finite_real(portfolio["cash"], "cash")
    else:
        explicit_cash = False
        raw_cash = 1.0 - gross
        cash = 0.0 if abs(raw_cash) < _SUM_TOLERANCE else raw_cash

    max_pos_limit = _parse_non_negative_limit(limits, "max_position")
    max_gross_limit = _parse_non_negative_limit(limits, "max_gross")
    min_cash_limit = _parse_non_negative_limit(limits, "min_cash")

    violations: list[str] = []
    if cash < 0:
        violations.append(f"cash {cash} must not be negative")

    if max_pos_limit is not None:
        for symbol, weight in normalized_positions.items():
            if weight > max_pos_limit:
                violations.append(
                    f"position {symbol} weight {weight} exceeds max_position {max_pos_limit}"
                )

    if max_gross_limit is not None and gross > max_gross_limit + _SUM_TOLERANCE:
        violations.append(
            f"gross exposure {gross} exceeds max_gross {max_gross_limit}"
        )

    if min_cash_limit is not None:
        threshold = min_cash_limit if explicit_cash else min_cash_limit - _SUM_TOLERANCE
        if cash < threshold:
            violations.append(
                f"cash {cash} is below min_cash {min_cash_limit}"
            )

    return {
        "passed": len(violations) == 0,
        "violations": violations,
        "metrics": {
            "max_position": max(normalized_positions.values()),
            "gross_exposure": gross,
            "cash": cash,
            "position_count": len(normalized_positions),
        },
    }


def route_decision(state: dict[str, object]) -> str:
    """Route a proposal through risk, compliance, and human approval gates."""
    if not isinstance(state, dict):
        raise ValueError("state must be a dict")

    required_flags = ("risk_passed", "compliance_passed", "human_approved")
    for key in required_flags:
        if key not in state or not isinstance(state[key], bool):
            raise ValueError(f"state[{key!r}] must be a boolean")

    if not state["risk_passed"]:
        return "risk_rejected"
    if not state["compliance_passed"]:
        return "compliance_rejected"
    if not state["human_approved"]:
        return "awaiting_human_approval"
    return "paper_execute"


# ponytail: keep these controls import-free over float weights until wired into a currency-denominated Decimal ledger and paper-execution adapter.
