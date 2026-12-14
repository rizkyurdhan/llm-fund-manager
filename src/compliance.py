from decimal import Decimal

from src.schemas import (
    ComplianceCheckResult,
    parse_decimal,
    parse_finite_float,
)

_SUM_TOLERANCE = 1e-12
_CASH_SUM_TOLERANCE = 1e-9
_WEIGHT_MATCH_TOLERANCE = 1e-9
_NOTIONAL_TOLERANCE = Decimal("0.01")
_DEFAULT_ALLOWED_INSTRUMENTS = frozenset({"equity", "etf"})
_DISALLOWED_INSTRUMENTS = frozenset(
    {
        "option",
        "options",
        "future",
        "futures",
        "derivative",
        "derivatives",
        "cfd",
        "leveraged_etf",
        "inverse_etf",
        "margin",
        "short",
        "crypto",
    }
)


def _add_violation(
    violations: list[str],
    checks: dict[str, bool],
    check_name: str,
    message: str,
) -> None:
    checks[check_name] = False
    violations.append(f"[{check_name}] {message}")


def _extract_held_positions(
    portfolio_context: dict[str, object],
) -> tuple[dict[str, Decimal], dict[str, set[str]], dict[str, float], list[str]]:
    errors: list[str] = []
    held_qty: dict[str, Decimal] = {}
    held_types: dict[str, set[str]] = {}
    held_weights: dict[str, float] = {}

    raw_positions = portfolio_context.get("positions")
    if not isinstance(raw_positions, dict):
        return (
            held_qty,
            held_types,
            held_weights,
            ["portfolio_context['positions'] must be a dict"],
        )

    total_equity: Decimal | None = None
    if "total_equity_usd" in portfolio_context:
        try:
            total_equity = parse_decimal(
                portfolio_context.get("total_equity_usd"),
                "portfolio_context['total_equity_usd']",
                allow_negative=False,
                allow_zero=False,
            )
        except ValueError:
            total_equity = None

    for raw_key, entry in raw_positions.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            errors.append("portfolio_context['positions'] contains an invalid position key")
            continue
        if not isinstance(entry, dict):
            errors.append(f"portfolio_context['positions'][{raw_key!r}] must be a dict")
            continue

        raw_sym = entry.get("symbol", raw_key)
        if not isinstance(raw_sym, str) or not raw_sym.strip():
            errors.append(f"portfolio position {raw_key!r} has invalid symbol")
            continue
        symbol = raw_sym.strip().upper()

        try:
            qty = parse_decimal(
                entry.get("quantity"),
                f"portfolio position {symbol} quantity",
                allow_negative=False,
                allow_zero=True,
            )
            held_qty[symbol] = held_qty.get(symbol, Decimal("0")) + qty
        except (ValueError, ArithmeticError) as exc:
            errors.append(str(exc))

        raw_itype = entry.get("instrument_type")
        if isinstance(raw_itype, str) and raw_itype.strip():
            held_types.setdefault(symbol, set()).add(raw_itype.strip().lower())

        if "weight" in entry and entry["weight"] is not None:
            try:
                w = parse_finite_float(entry["weight"], f"portfolio position {symbol} weight")
                held_weights[symbol] = held_weights.get(symbol, 0.0) + w
            except ValueError as exc:
                errors.append(str(exc))
        elif "market_value_usd" in entry and total_equity is not None:
            try:
                mv = parse_decimal(
                    entry.get("market_value_usd"),
                    f"portfolio position {symbol} market_value_usd",
                    allow_negative=False,
                    allow_zero=True,
                )
                w = float(mv / total_equity)
                held_weights[symbol] = held_weights.get(symbol, 0.0) + w
            except (ValueError, ArithmeticError) as exc:
                errors.append(str(exc))

    return held_qty, held_types, held_weights, errors


def evaluate_compliance(
    proposal: dict[str, object],
    portfolio_context: dict[str, object],
    policy: dict[str, object],
    cfo_brief: dict[str, object] | None = None,
    daily_notional_used_usd: str | Decimal = "0",
    household_context: dict[str, object] | None = None,
) -> ComplianceCheckResult:
    """Evaluate all Phase 1 deterministic compliance rules in a single pass without mutating inputs."""
    checks: dict[str, bool] = {
        "kill_switch_and_mode": True,
        "action_and_intent_integrity": True,
        "restricted_tickers": True,
        "instrument_eligibility": True,
        "cash_account_only_and_no_shorting": True,
        "limit_orders_only": True,
        "trading_window": True,
        "order_and_daily_notional_limits": True,
        "cfo_budget_and_floor": True,
    }
    violations: list[str] = []

    if not isinstance(proposal, dict):
        _add_violation(violations, checks, "action_and_intent_integrity", "proposal must be a dict")
        return {"passed": False, "violations": violations, "checks": checks}
    if not isinstance(portfolio_context, dict):
        _add_violation(violations, checks, "kill_switch_and_mode", "portfolio_context must be a dict")
        return {"passed": False, "violations": violations, "checks": checks}
    if not isinstance(policy, dict):
        _add_violation(violations, checks, "kill_switch_and_mode", "policy must be a dict")
        return {"passed": False, "violations": violations, "checks": checks}

    # 1. Kill switch & mode
    kill_switch = policy.get("kill_switch")
    if type(kill_switch) is not bool:
        _add_violation(violations, checks, "kill_switch_and_mode", "policy['kill_switch'] must be a boolean")
    elif kill_switch is True:
        _add_violation(violations, checks, "kill_switch_and_mode", "kill_switch is active")

    account_mode = portfolio_context.get("account_mode")
    if account_mode != "paper":
        _add_violation(
            violations,
            checks,
            "kill_switch_and_mode",
            f"account_mode must be 'paper' in Phase 1, got {account_mode!r}",
        )

    if portfolio_context.get("status") == "failed":
        _add_violation(
            violations,
            checks,
            "kill_switch_and_mode",
            "portfolio_context status is 'failed'",
        )

    # 7. Trading window
    trading_window_open = policy.get("trading_window_open")
    if type(trading_window_open) is not bool or trading_window_open is not True:
        _add_violation(
            violations,
            checks,
            "trading_window",
            f"trading_window_open must be True, got {trading_window_open!r}",
        )

    # Parse held positions (case-insensitive symbol normalization)
    held_qty_by_symbol, held_types_by_symbol, held_weights_by_symbol, pos_errors = _extract_held_positions(
        portfolio_context
    )
    for err in pos_errors:
        _add_violation(violations, checks, "cash_account_only_and_no_shorting", err)

    # Parse proposal positions & cash (case-insensitive symbol normalization)
    normalized_prop_positions: dict[str, float] = {}
    raw_prop_positions = proposal.get("positions")
    if not isinstance(raw_prop_positions, dict):
        _add_violation(
            violations,
            checks,
            "action_and_intent_integrity",
            "proposal['positions'] must be a dict",
        )
    else:
        for raw_sym, raw_weight in raw_prop_positions.items():
            if not isinstance(raw_sym, str) or not raw_sym.strip():
                _add_violation(
                    violations,
                    checks,
                    "action_and_intent_integrity",
                    "proposal['positions'] contains an empty or non-string symbol",
                )
                continue
            sym = raw_sym.strip().upper()
            if sym in normalized_prop_positions:
                _add_violation(
                    violations,
                    checks,
                    "action_and_intent_integrity",
                    f"duplicate symbol {sym!r} in proposal['positions']",
                )
                continue
            try:
                weight = parse_finite_float(raw_weight, f"proposal['positions'][{sym!r}]")
            except ValueError as exc:
                _add_violation(violations, checks, "cash_account_only_and_no_shorting", str(exc))
                continue
            normalized_prop_positions[sym] = weight

    # Cash & weight invariants
    account_type = portfolio_context.get("account_type")
    if account_type != "cash":
        _add_violation(
            violations,
            checks,
            "cash_account_only_and_no_shorting",
            f"portfolio account_type must be 'cash', got {account_type!r}",
        )

    try:
        prop_cash = parse_finite_float(proposal.get("cash"), "proposal['cash']")
    except ValueError as exc:
        prop_cash = None
        _add_violation(violations, checks, "cash_account_only_and_no_shorting", str(exc))

    if prop_cash is not None and prop_cash < 0.0:
        _add_violation(
            violations,
            checks,
            "cash_account_only_and_no_shorting",
            f"proposal['cash'] {prop_cash} must be non-negative",
        )

    for sym, weight in normalized_prop_positions.items():
        if weight < 0.0:
            _add_violation(
                violations,
                checks,
                "cash_account_only_and_no_shorting",
                f"negative target weight {weight} for {sym} is disallowed (no shorting)",
            )

    gross_weight = sum(abs(w) for w in normalized_prop_positions.values())
    if gross_weight > 1.0 + _SUM_TOLERANCE:
        _add_violation(
            violations,
            checks,
            "cash_account_only_and_no_shorting",
            f"gross weight {gross_weight} exceeds 1.0 (leverage disallowed in cash account)",
        )
    if prop_cash is not None and prop_cash + gross_weight > 1.0 + _CASH_SUM_TOLERANCE:
        _add_violation(
            violations,
            checks,
            "cash_account_only_and_no_shorting",
            f"cash + gross weight ({prop_cash + gross_weight}) exceeds 1.0",
        )

    # 2. Action and intent integrity
    action = proposal.get("action")
    if action not in {"propose", "no_action"}:
        _add_violation(
            violations,
            checks,
            "action_and_intent_integrity",
            f"proposal['action'] must be 'propose' or 'no_action', got {action!r}",
        )

    raw_intents = proposal.get("order_intents")
    if not isinstance(raw_intents, list):
        _add_violation(
            violations,
            checks,
            "action_and_intent_integrity",
            "proposal['order_intents'] must be a list",
        )
        intents: list[object] = []
    else:
        intents = raw_intents

    if action == "no_action" and len(intents) > 0:
        _add_violation(
            violations,
            checks,
            "action_and_intent_integrity",
            "proposal with action='no_action' must not include order_intents",
        )

    if action == "propose" and isinstance(raw_intents, list) and len(intents) == 0:
        target_nonzero = {
            sym: w
            for sym, w in normalized_prop_positions.items()
            if abs(w) > _WEIGHT_MATCH_TOLERANCE
        }
        current_nonzero = {
            sym: w
            for sym, w in held_weights_by_symbol.items()
            if abs(w) > _WEIGHT_MATCH_TOLERANCE
        }
        weights_differ = set(target_nonzero.keys()) != set(current_nonzero.keys()) or any(
            abs(target_nonzero[sym] - current_nonzero[sym]) > _WEIGHT_MATCH_TOLERANCE
            for sym in target_nonzero
        )
        if weights_differ:
            _add_violation(
                violations,
                checks,
                "action_and_intent_integrity",
                "propose with changed target weights requires order_intents",
            )

    # 3. Restricted tickers policy parsing
    raw_restricted = policy.get("restricted_tickers", [])
    restricted_set: set[str] = set()
    if not isinstance(raw_restricted, list):
        _add_violation(
            violations,
            checks,
            "restricted_tickers",
            "policy['restricted_tickers'] must be a list",
        )
    else:
        for item in raw_restricted:
            if not isinstance(item, str):
                _add_violation(
                    violations,
                    checks,
                    "restricted_tickers",
                    "policy['restricted_tickers'] contains a non-string entry",
                )
                continue
            cleaned = item.strip().upper()
            if cleaned:
                restricted_set.add(cleaned)

    for sym in normalized_prop_positions:
        if sym in restricted_set:
            _add_violation(
                violations,
                checks,
                "restricted_tickers",
                f"restricted ticker {sym!r} in proposal['positions']",
            )

    # 4. Allowed instrument types policy parsing
    if "allowed_instrument_types" in policy:
        raw_allowed = policy.get("allowed_instrument_types")
        if not isinstance(raw_allowed, list):
            _add_violation(
                violations,
                checks,
                "instrument_eligibility",
                "policy['allowed_instrument_types'] must be a list",
            )
            allowed_types: set[str] = set()
        else:
            allowed_types = set()
            for item in raw_allowed:
                if not isinstance(item, str) or not item.strip():
                    _add_violation(
                        violations,
                        checks,
                        "instrument_eligibility",
                        "policy['allowed_instrument_types'] contains an invalid entry",
                    )
                    continue
                lowered = item.strip().lower()
                if lowered not in _DISALLOWED_INSTRUMENTS:
                    allowed_types.add(lowered)
    else:
        allowed_types = set(_DEFAULT_ALLOWED_INSTRUMENTS)

    for sym in normalized_prop_positions:
        for held_itype in sorted(held_types_by_symbol.get(sym, set())):
            if held_itype in _DISALLOWED_INSTRUMENTS or held_itype not in allowed_types:
                _add_violation(
                    violations,
                    checks,
                    "instrument_eligibility",
                    f"position {sym!r} has ineligible instrument_type {held_itype!r}",
                )

    # 8. Parse notional caps
    try:
        max_order_notional = parse_decimal(
            policy.get("max_order_notional_usd"),
            "policy['max_order_notional_usd']",
            allow_negative=False,
            allow_zero=True,
        )
    except ValueError as exc:
        max_order_notional = None
        _add_violation(violations, checks, "order_and_daily_notional_limits", str(exc))

    try:
        daily_notional_cap = parse_decimal(
            policy.get("daily_notional_cap_usd"),
            "policy['daily_notional_cap_usd']",
            allow_negative=False,
            allow_zero=True,
        )
    except ValueError as exc:
        daily_notional_cap = None
        _add_violation(violations, checks, "order_and_daily_notional_limits", str(exc))

    try:
        daily_used = parse_decimal(
            daily_notional_used_usd,
            "daily_notional_used_usd",
            allow_negative=False,
            allow_zero=True,
        )
    except ValueError as exc:
        daily_used = None
        _add_violation(violations, checks, "order_and_daily_notional_limits", str(exc))

    try:
        cash_balance_usd = parse_decimal(
            portfolio_context.get("cash_balance_usd"),
            "portfolio_context['cash_balance_usd']",
            allow_negative=False,
            allow_zero=True,
        )
    except ValueError as exc:
        cash_balance_usd = None
        _add_violation(violations, checks, "cash_account_only_and_no_shorting", str(exc))

    # Scan order intents
    sell_qty_by_symbol: dict[str, Decimal] = {}
    total_buy_notional = Decimal("0")
    total_batch_notional = Decimal("0")

    for idx, raw_intent in enumerate(intents):
        if not isinstance(raw_intent, dict):
            _add_violation(
                violations,
                checks,
                "action_and_intent_integrity",
                f"order_intents[{idx}] must be a dict",
            )
            continue

        raw_sym = raw_intent.get("symbol")
        if not isinstance(raw_sym, str) or not raw_sym.strip():
            _add_violation(
                violations,
                checks,
                "action_and_intent_integrity",
                f"order_intents[{idx}] missing valid symbol",
            )
            sym = ""
        else:
            sym = raw_sym.strip().upper()

        side = raw_intent.get("side")
        if side not in {"BUY", "SELL"}:
            _add_violation(
                violations,
                checks,
                "action_and_intent_integrity",
                f"order_intents[{idx}] invalid side {side!r}",
            )

        if sym:
            in_target = sym in normalized_prop_positions
            in_held = sym in held_qty_by_symbol
            if not in_target and not in_held:
                _add_violation(
                    violations,
                    checks,
                    "action_and_intent_integrity",
                    f"order_intents[{idx}] symbol {sym!r} is an orphan ticker not in proposal or held positions",
                )
            if side == "BUY":
                target_w = normalized_prop_positions.get(sym, 0.0)
                if not in_target or target_w <= 0.0:
                    _add_violation(
                        violations,
                        checks,
                        "action_and_intent_integrity",
                        f"order_intents[{idx}] cannot BUY {sym!r} with target weight {target_w}",
                    )
            if side == "SELL":
                if held_qty_by_symbol.get(sym, Decimal("0")) <= Decimal("0"):
                    _add_violation(
                        violations,
                        checks,
                        "action_and_intent_integrity",
                        f"order_intents[{idx}] cannot SELL unheld symbol {sym!r}",
                    )

            if sym in restricted_set:
                _add_violation(
                    violations,
                    checks,
                    "restricted_tickers",
                    f"order_intents[{idx}] targets restricted ticker {sym!r}",
                )

        # Instrument eligibility
        raw_itype = raw_intent.get("instrument_type")
        if not isinstance(raw_itype, str) or not raw_itype.strip():
            _add_violation(
                violations,
                checks,
                "instrument_eligibility",
                f"order_intents[{idx}] missing instrument_type",
            )
        else:
            itype = raw_itype.strip().lower()
            if itype in _DISALLOWED_INSTRUMENTS or itype not in allowed_types:
                _add_violation(
                    violations,
                    checks,
                    "instrument_eligibility",
                    f"order_intents[{idx}] instrument_type {raw_itype!r} is ineligible",
                )

        # Cash account type per order
        intent_acct_type = raw_intent.get("account_type")
        if intent_acct_type != "cash":
            _add_violation(
                violations,
                checks,
                "cash_account_only_and_no_shorting",
                f"order_intents[{idx}] account_type must be 'cash', got {intent_acct_type!r}",
            )

        # Limit orders only
        order_type = raw_intent.get("order_type")
        if order_type != "LMT":
            _add_violation(
                violations,
                checks,
                "limit_orders_only",
                f"order_intents[{idx}] order_type must be 'LMT', got {order_type!r}",
            )

        try:
            lmt_price = parse_decimal(
                raw_intent.get("limit_price"),
                f"order_intents[{idx}]['limit_price']",
                allow_negative=False,
                allow_zero=False,
            )
        except ValueError as exc:
            lmt_price = None
            _add_violation(violations, checks, "limit_orders_only", str(exc))

        try:
            qty = parse_decimal(
                raw_intent.get("quantity"),
                f"order_intents[{idx}]['quantity']",
                allow_negative=False,
                allow_zero=False,
            )
        except ValueError as exc:
            qty = None
            _add_violation(violations, checks, "order_and_daily_notional_limits", str(exc))

        try:
            declared_notional = parse_decimal(
                raw_intent.get("notional_usd"),
                f"order_intents[{idx}]['notional_usd']",
                allow_negative=False,
                allow_zero=False,
            )
        except ValueError as exc:
            declared_notional = None
            _add_violation(violations, checks, "order_and_daily_notional_limits", str(exc))

        expected_notional: Decimal | None = None
        if qty is not None and lmt_price is not None:
            try:
                expected_notional = qty * lmt_price
                if declared_notional is not None:
                    if abs(expected_notional - declared_notional) > _NOTIONAL_TOLERANCE:
                        _add_violation(
                            violations,
                            checks,
                            "order_and_daily_notional_limits",
                            f"order_intents[{idx}] notional_usd {declared_notional} mismatches quantity*limit_price {expected_notional}",
                        )
                if max_order_notional is not None and expected_notional > max_order_notional:
                    _add_violation(
                        violations,
                        checks,
                        "order_and_daily_notional_limits",
                        f"order_intents[{idx}] notional {expected_notional} exceeds max_order_notional_usd {max_order_notional}",
                    )
                total_batch_notional += expected_notional
            except ArithmeticError as exc:
                expected_notional = None
                _add_violation(
                    violations,
                    checks,
                    "order_and_daily_notional_limits",
                    f"order_intents[{idx}] arithmetic overflow/error: {exc}",
                )
        elif declared_notional is not None:
            try:
                if max_order_notional is not None and declared_notional > max_order_notional:
                    _add_violation(
                        violations,
                        checks,
                        "order_and_daily_notional_limits",
                        f"order_intents[{idx}] declared notional {declared_notional} exceeds max_order_notional_usd {max_order_notional}",
                    )
                total_batch_notional += declared_notional
            except ArithmeticError as exc:
                _add_violation(
                    violations,
                    checks,
                    "order_and_daily_notional_limits",
                    f"order_intents[{idx}] arithmetic overflow/error: {exc}",
                )

        if side == "SELL" and sym and qty is not None:
            try:
                sell_qty_by_symbol[sym] = sell_qty_by_symbol.get(sym, Decimal("0")) + qty
            except ArithmeticError as exc:
                _add_violation(
                    violations,
                    checks,
                    "cash_account_only_and_no_shorting",
                    f"order_intents[{idx}] sell quantity overflow/error: {exc}",
                )

        if side == "BUY":
            buy_amt = expected_notional if expected_notional is not None else declared_notional
            if buy_amt is not None:
                try:
                    total_buy_notional += buy_amt
                except ArithmeticError as exc:
                    _add_violation(
                        violations,
                        checks,
                        "cash_account_only_and_no_shorting",
                        f"order_intents[{idx}] buy notional overflow/error: {exc}",
                    )

    # Cumulative SELL <= held quantity
    for sym, sell_qty in sell_qty_by_symbol.items():
        held_qty = held_qty_by_symbol.get(sym, Decimal("0"))
        if sell_qty > held_qty:
            _add_violation(
                violations,
                checks,
                "cash_account_only_and_no_shorting",
                f"cumulative SELL quantity {sell_qty} for {sym!r} exceeds held quantity {held_qty}",
            )

    # Total BUY notional <= cash_balance_usd
    if cash_balance_usd is not None and total_buy_notional > cash_balance_usd:
        _add_violation(
            violations,
            checks,
            "cash_account_only_and_no_shorting",
            f"total BUY notional {total_buy_notional} exceeds cash_balance_usd {cash_balance_usd}",
        )

    # Daily notional cap
    if daily_used is not None and daily_notional_cap is not None:
        try:
            projected_daily = daily_used + total_batch_notional
            if projected_daily > daily_notional_cap:
                _add_violation(
                    violations,
                    checks,
                    "order_and_daily_notional_limits",
                    f"daily notional {projected_daily} exceeds daily_notional_cap_usd {daily_notional_cap}",
                )
        except ArithmeticError as exc:
            _add_violation(
                violations,
                checks,
                "order_and_daily_notional_limits",
                f"daily notional arithmetic overflow/error: {exc}",
            )

    # 9. CFO budget & household liquidity floor
    cfo_budget: Decimal | None = None
    cfo_floor: Decimal | None = None
    if cfo_brief is not None:
        if not isinstance(cfo_brief, dict):
            _add_violation(violations, checks, "cfo_budget_and_floor", "cfo_brief must be a dict")
        else:
            if cfo_brief.get("status") != "ok":
                _add_violation(
                    violations,
                    checks,
                    "cfo_budget_and_floor",
                    f"cfo_brief status must be 'ok', got {cfo_brief.get('status')!r}",
                )
            try:
                cfo_budget = parse_decimal(
                    cfo_brief.get("investable_budget_usd"),
                    "cfo_brief['investable_budget_usd']",
                    allow_negative=False,
                    allow_zero=True,
                )
            except ValueError as exc:
                _add_violation(violations, checks, "cfo_budget_and_floor", str(exc))

            try:
                cfo_floor = parse_decimal(
                    cfo_brief.get("liquidity_floor_usd"),
                    "cfo_brief['liquidity_floor_usd']",
                    allow_negative=False,
                    allow_zero=True,
                )
            except ValueError as exc:
                _add_violation(violations, checks, "cfo_budget_and_floor", str(exc))

            if cfo_budget is not None and total_buy_notional > cfo_budget:
                _add_violation(
                    violations,
                    checks,
                    "cfo_budget_and_floor",
                    f"total BUY notional {total_buy_notional} exceeds CFO investable_budget_usd {cfo_budget}",
                )

    if household_context is not None:
        if not isinstance(household_context, dict):
            _add_violation(
                violations,
                checks,
                "cfo_budget_and_floor",
                "household_context must be a dict",
            )
        else:
            if household_context.get("status") == "failed":
                _add_violation(
                    violations,
                    checks,
                    "cfo_budget_and_floor",
                    "household_context status is 'failed'",
                )
            try:
                hh_budget = parse_decimal(
                    household_context.get("investable_budget_usd"),
                    "household_context['investable_budget_usd']",
                    allow_negative=False,
                    allow_zero=True,
                )
            except ValueError as exc:
                hh_budget = None
                _add_violation(violations, checks, "cfo_budget_and_floor", str(exc))

            try:
                hh_floor = parse_decimal(
                    household_context.get("liquidity_floor_usd"),
                    "household_context['liquidity_floor_usd']",
                    allow_negative=False,
                    allow_zero=True,
                )
            except ValueError as exc:
                hh_floor = None
                _add_violation(violations, checks, "cfo_budget_and_floor", str(exc))

            try:
                hh_liquid_cash = parse_decimal(
                    household_context.get("liquid_cash_usd"),
                    "household_context['liquid_cash_usd']",
                    allow_negative=False,
                    allow_zero=True,
                )
            except ValueError as exc:
                hh_liquid_cash = None
                _add_violation(violations, checks, "cfo_budget_and_floor", str(exc))

            if cfo_budget is not None and hh_budget is not None and cfo_budget > hh_budget:
                _add_violation(
                    violations,
                    checks,
                    "cfo_budget_and_floor",
                    f"cfo_brief investable_budget_usd {cfo_budget} exceeds household_context {hh_budget}",
                )
            if cfo_floor is not None and hh_floor is not None and cfo_floor < hh_floor:
                _add_violation(
                    violations,
                    checks,
                    "cfo_budget_and_floor",
                    f"cfo_brief liquidity_floor_usd {cfo_floor} is below household_context {hh_floor}",
                )

            effective_floor = cfo_floor if cfo_floor is not None else hh_floor
            if hh_liquid_cash is not None and effective_floor is not None:
                try:
                    remaining_cash = hh_liquid_cash - total_buy_notional
                    if remaining_cash < effective_floor:
                        _add_violation(
                            violations,
                            checks,
                            "cfo_budget_and_floor",
                            f"household liquid_cash_usd {hh_liquid_cash} minus BUY notional {total_buy_notional} breaches liquidity floor {effective_floor}",
                        )
                except ArithmeticError as exc:
                    _add_violation(
                        violations,
                        checks,
                        "cfo_budget_and_floor",
                        f"household liquidity floor arithmetic overflow/error: {exc}",
                    )
            if cfo_budget is None and hh_budget is not None and total_buy_notional > hh_budget:
                _add_violation(
                    violations,
                    checks,
                    "cfo_budget_and_floor",
                    f"total BUY notional {total_buy_notional} exceeds household_context investable_budget_usd {hh_budget}",
                )

    return {
        "passed": len(violations) == 0,
        "violations": violations,
        "checks": checks,
    }
