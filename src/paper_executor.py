from datetime import datetime, timezone
from decimal import Decimal

from src.controls import route_decision
from src.schemas import PaperExecutionResult, parse_decimal

_NOTIONAL_TOLERANCE = Decimal("0.01")
_BASE_ELIGIBLE_INSTRUMENTS = frozenset({"equity", "etf"})


def _result(
    *,
    executed: bool,
    status: str,
    orders: list[dict[str, object]] | None = None,
    total_notional_usd: str = "0",
    errors: list[str] | None = None,
    executed_at: str | None = None,
) -> PaperExecutionResult:
    return {
        "executed": executed,
        "status": status,  # type: ignore[typeddict-item]
        "orders": [] if orders is None else orders,
        "total_notional_usd": total_notional_usd,
        "errors": [] if errors is None else errors,
        "executed_at": executed_at,
    }


def _extract_held_quantities(
    portfolio_context: dict[str, object],
) -> tuple[dict[str, Decimal], list[str]]:
    held_qty: dict[str, Decimal] = {}
    errors: list[str] = []
    raw_positions = portfolio_context.get("positions")
    if not isinstance(raw_positions, dict):
        return held_qty, ["portfolio_context['positions'] must be a dict"]

    for raw_key, entry in raw_positions.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            errors.append("portfolio_context['positions'] contains an invalid key")
            continue
        if not isinstance(entry, dict):
            errors.append(f"portfolio_context['positions'][{raw_key!r}] must be a dict")
            continue
        raw_sym = entry.get("symbol", raw_key)
        if not isinstance(raw_sym, str) or not raw_sym.strip():
            errors.append(f"portfolio position {raw_key!r} missing valid symbol")
            continue
        sym = raw_sym.strip().upper()
        try:
            qty = parse_decimal(
                entry.get("quantity"),
                f"portfolio position {sym} quantity",
                allow_negative=False,
                allow_zero=True,
            )
            held_qty[sym] = held_qty.get(sym, Decimal("0")) + qty
        except (ValueError, ArithmeticError) as exc:
            errors.append(str(exc))
            continue

    return held_qty, errors


def execute_paper_orders(
    state: dict[str, object],
    executed_order_ids: set[str] | None = None,
) -> PaperExecutionResult:
    """Defense-in-depth deterministic paper execution stub with atomic batch validation and idempotency."""
    if not isinstance(state, dict):
        return _result(
            executed=False,
            status="rejected",
            errors=["state must be a dict"],
        )

    policy = state.get("policy")
    if isinstance(policy, dict) and policy.get("kill_switch") is True:
        return _result(
            executed=False,
            status="blocked_kill_switch",
            errors=["execution blocked: policy kill_switch is active"],
        )

    # Strict explicit boolean human_approved required (prose/truthy values rejected)
    human_approved = state.get("human_approved")
    if type(human_approved) is not bool or human_approved is not True:
        return _result(
            executed=False,
            status="skipped_not_approved",
            errors=["execution skipped: human_approved must be strict boolean True"],
        )

    if not isinstance(policy, dict):
        return _result(
            executed=False,
            status="rejected",
            errors=["policy must be a dict"],
        )

    kill_switch = policy.get("kill_switch")
    if type(kill_switch) is not bool:
        return _result(
            executed=False,
            status="rejected",
            errors=["policy['kill_switch'] must be a boolean"],
        )

    # Gate precedence via src/controls.route_decision
    risk_passed = state.get("risk_passed")
    compliance_passed = state.get("compliance_passed")
    if type(risk_passed) is not bool or type(compliance_passed) is not bool:
        return _result(
            executed=False,
            status="rejected",
            errors=["risk_passed and compliance_passed must be strict booleans"],
        )

    try:
        decision = route_decision(
            {
                "risk_passed": risk_passed,
                "compliance_passed": compliance_passed,
                "human_approved": human_approved,
            }
        )
    except ValueError as exc:
        return _result(
            executed=False,
            status="rejected",
            errors=[str(exc)],
        )

    if decision != "paper_execute":
        return _result(
            executed=False,
            status="rejected",
            errors=[f"gate route_decision returned {decision!r}, expected 'paper_execute'"],
        )

    # Proposal inspection
    proposal = state.get("proposal")
    if proposal is None:
        return _result(
            executed=False,
            status="skipped_no_action",
            errors=["no proposal present (No Action)"],
        )
    if not isinstance(proposal, dict):
        return _result(
            executed=False,
            status="rejected",
            errors=["proposal must be a dict"],
        )

    action = proposal.get("action")
    raw_intents = proposal.get("order_intents")
    if action == "no_action":
        if isinstance(raw_intents, list) and len(raw_intents) > 0:
            return _result(
                executed=False,
                status="rejected",
                errors=["proposal with action='no_action' contains non-empty order_intents"],
            )
        return _result(
            executed=False,
            status="skipped_no_action",
            errors=[],
        )

    if action != "propose":
        return _result(
            executed=False,
            status="rejected",
            errors=[f"invalid proposal action {action!r}"],
        )

    if not isinstance(raw_intents, list):
        return _result(
            executed=False,
            status="rejected",
            errors=["proposal['order_intents'] must be a list"],
        )

    if len(raw_intents) == 0:
        return _result(
            executed=False,
            status="skipped_no_action",
            errors=["no order_intents to execute"],
        )

    portfolio_context = state.get("portfolio_context")
    if not isinstance(portfolio_context, dict):
        return _result(
            executed=False,
            status="rejected",
            errors=["portfolio_context must be a dict"],
        )

    errors: list[str] = []

    raw_proposal_id = proposal.get("proposal_id")
    if not isinstance(raw_proposal_id, str) or not raw_proposal_id.strip():
        errors.append("proposal['proposal_id'] must be a non-empty string")
        proposal_id = ""
    else:
        proposal_id = raw_proposal_id.strip()

    if portfolio_context.get("account_mode") != "paper":
        errors.append(
            f"account_mode must be 'paper', got {portfolio_context.get('account_mode')!r}"
        )
    if portfolio_context.get("account_type") != "cash":
        errors.append(
            f"account_type must be 'cash', got {portfolio_context.get('account_type')!r}"
        )
    if portfolio_context.get("status") == "failed":
        errors.append("portfolio_context status is 'failed'")

    if policy.get("trading_window_open") is not True:
        errors.append("trading_window_open must be True")

    # Eligible instrument types & restricted tickers
    allowed_types = set(_BASE_ELIGIBLE_INSTRUMENTS)
    if "allowed_instrument_types" in policy:
        raw_allowed = policy.get("allowed_instrument_types")
        if not isinstance(raw_allowed, list):
            errors.append("policy['allowed_instrument_types'] must be a list")
            allowed_types = set()
        else:
            policy_allowed = {
                item.strip().lower()
                for item in raw_allowed
                if isinstance(item, str) and item.strip()
            }
            allowed_types = allowed_types.intersection(policy_allowed)

    raw_restricted = policy.get("restricted_tickers", [])
    if not isinstance(raw_restricted, list):
        errors.append("policy['restricted_tickers'] must be a list")
        restricted_set: set[str] = set()
    else:
        restricted_set = {
            item.strip().upper()
            for item in raw_restricted
            if isinstance(item, str) and item.strip()
        }

    # Parse cash & cap decimals
    try:
        cash_balance_usd = parse_decimal(
            portfolio_context.get("cash_balance_usd"),
            "portfolio_context['cash_balance_usd']",
            allow_negative=False,
            allow_zero=True,
        )
    except ValueError as exc:
        cash_balance_usd = None
        errors.append(str(exc))

    try:
        max_order_notional = parse_decimal(
            policy.get("max_order_notional_usd"),
            "policy['max_order_notional_usd']",
            allow_negative=False,
            allow_zero=True,
        )
    except ValueError as exc:
        max_order_notional = None
        errors.append(str(exc))

    try:
        daily_cap = parse_decimal(
            policy.get("daily_notional_cap_usd"),
            "policy['daily_notional_cap_usd']",
            allow_negative=False,
            allow_zero=True,
        )
    except ValueError as exc:
        daily_cap = None
        errors.append(str(exc))

    try:
        daily_used = parse_decimal(
            state.get("daily_notional_used_usd", "0"),
            "daily_notional_used_usd",
            allow_negative=False,
            allow_zero=True,
        )
    except ValueError as exc:
        daily_used = None
        errors.append(str(exc))

    held_qty_by_symbol, pos_errors = _extract_held_quantities(portfolio_context)
    errors.extend(pos_errors)

    prior_ids = executed_order_ids if executed_order_ids is not None else set()
    batch_order_ids: set[str] = set()
    sell_qty_by_symbol: dict[str, Decimal] = {}
    total_buy_notional = Decimal("0")
    total_batch_notional = Decimal("0")
    prepared_orders: list[dict[str, object]] = []

    for idx, raw_intent in enumerate(raw_intents):
        if not isinstance(raw_intent, dict):
            errors.append(f"order_intents[{idx}] must be a dict")
            continue

        raw_sym = raw_intent.get("symbol")
        if not isinstance(raw_sym, str) or not raw_sym.strip():
            errors.append(f"order_intents[{idx}] missing valid symbol")
            symbol = ""
        else:
            symbol = raw_sym.strip().upper()

        side = raw_intent.get("side")
        if side not in {"BUY", "SELL"}:
            errors.append(f"order_intents[{idx}] invalid side {side!r}")

        if symbol and symbol.upper() in restricted_set:
            errors.append(f"order_intents[{idx}] targets restricted ticker {symbol!r}")

        if raw_intent.get("account_type") != "cash":
            errors.append(
                f"order_intents[{idx}] account_type must be 'cash', got {raw_intent.get('account_type')!r}"
            )

        if raw_intent.get("order_type") != "LMT":
            errors.append(
                f"order_intents[{idx}] order_type must be 'LMT', got {raw_intent.get('order_type')!r}"
            )

        raw_itype = raw_intent.get("instrument_type")
        if not isinstance(raw_itype, str) or not raw_itype.strip():
            errors.append(f"order_intents[{idx}] missing instrument_type")
            instrument_type = ""
        else:
            instrument_type = raw_itype.strip().lower()
            if instrument_type not in allowed_types:
                errors.append(
                    f"order_intents[{idx}] instrument_type {raw_itype!r} is not eligible"
                )

        try:
            qty = parse_decimal(
                raw_intent.get("quantity"),
                f"order_intents[{idx}]['quantity']",
                allow_negative=False,
                allow_zero=False,
            )
        except ValueError as exc:
            qty = None
            errors.append(str(exc))

        try:
            lmt_price = parse_decimal(
                raw_intent.get("limit_price"),
                f"order_intents[{idx}]['limit_price']",
                allow_negative=False,
                allow_zero=False,
            )
        except ValueError as exc:
            lmt_price = None
            errors.append(str(exc))

        try:
            declared_notional = parse_decimal(
                raw_intent.get("notional_usd"),
                f"order_intents[{idx}]['notional_usd']",
                allow_negative=False,
                allow_zero=False,
            )
        except ValueError as exc:
            declared_notional = None
            errors.append(str(exc))

        # Deterministic client_order_id & idempotency
        raw_coid = raw_intent.get("client_order_id")
        if raw_coid is None or (isinstance(raw_coid, str) and not raw_coid.strip()):
            if proposal_id and symbol and side in {"BUY", "SELL"}:
                client_order_id = f"{proposal_id}-{idx}-{symbol}-{side}"
            else:
                client_order_id = ""
                errors.append(f"order_intents[{idx}] cannot derive client_order_id")
        elif isinstance(raw_coid, str):
            client_order_id = raw_coid.strip()
        else:
            client_order_id = ""
            errors.append(f"order_intents[{idx}] client_order_id must be a string or None")

        if client_order_id:
            if client_order_id in prior_ids or client_order_id in batch_order_ids:
                errors.append(
                    f"order_intents[{idx}] duplicate client_order_id {client_order_id!r}"
                )
            else:
                batch_order_ids.add(client_order_id)

        if qty is not None and lmt_price is not None:
            try:
                expected_notional = qty * lmt_price
                if declared_notional is not None:
                    if abs(expected_notional - declared_notional) > _NOTIONAL_TOLERANCE:
                        errors.append(
                            f"order_intents[{idx}] notional_usd {declared_notional} mismatches quantity*limit_price {expected_notional}"
                        )
                if max_order_notional is not None and expected_notional > max_order_notional:
                    errors.append(
                        f"order_intents[{idx}] notional {expected_notional} exceeds max_order_notional_usd {max_order_notional}"
                    )
                total_batch_notional += expected_notional
                if side == "BUY":
                    total_buy_notional += expected_notional
            except ArithmeticError as exc:
                expected_notional = None
                errors.append(f"order_intents[{idx}] arithmetic overflow/error: {exc}")
        else:
            expected_notional = None

        if side == "SELL" and symbol and qty is not None:
            try:
                sell_qty_by_symbol[symbol] = sell_qty_by_symbol.get(symbol, Decimal("0")) + qty
            except ArithmeticError as exc:
                errors.append(f"order_intents[{idx}] sell quantity overflow/error: {exc}")

        if (
            symbol
            and side in {"BUY", "SELL"}
            and qty is not None
            and lmt_price is not None
            and expected_notional is not None
            and client_order_id
        ):
            prepared_orders.append(
                {
                    "client_order_id": client_order_id,
                    "broker_order_id": f"PAPER-{client_order_id}",
                    "account_mode": "paper",
                    "account_type": "cash",
                    "symbol": symbol,
                    "side": side,
                    "instrument_type": instrument_type,
                    "order_type": "LMT",
                    "quantity": str(qty),
                    "limit_price": str(lmt_price),
                    "filled_qty": str(qty),
                    "avg_fill_price": str(lmt_price),
                    "notional_usd": f"{expected_notional:.2f}",
                    "status": "filled_paper",
                }
            )

    for sym, sell_qty in sell_qty_by_symbol.items():
        held_qty = held_qty_by_symbol.get(sym, Decimal("0"))
        if sell_qty > held_qty:
            errors.append(
                f"cumulative SELL quantity {sell_qty} for {sym!r} exceeds held quantity {held_qty}"
            )

    if cash_balance_usd is not None and total_buy_notional > cash_balance_usd:
        errors.append(
            f"total BUY notional {total_buy_notional} exceeds cash_balance_usd {cash_balance_usd}"
        )

    if daily_used is not None and daily_cap is not None:
        try:
            projected_daily = daily_used + total_batch_notional
            if projected_daily > daily_cap:
                errors.append(
                    f"daily notional {projected_daily} exceeds daily_notional_cap_usd {daily_cap}"
                )
        except ArithmeticError as exc:
            errors.append(f"daily notional arithmetic overflow/error: {exc}")

    if errors:
        return _result(
            executed=False,
            status="rejected",
            orders=[],
            total_notional_usd="0",
            errors=errors,
            executed_at=None,
        )

    if executed_order_ids is not None:
        executed_order_ids.update(batch_order_ids)

    executed_at = datetime.now(timezone.utc).isoformat()
    return _result(
        executed=True,
        status="filled_paper",
        orders=prepared_orders,
        total_notional_usd=f"{total_batch_notional:.2f}",
        errors=[],
        executed_at=executed_at,
    )
