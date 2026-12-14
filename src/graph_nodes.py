from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from decimal import Decimal
import math
import sqlite3
import threading

from langgraph.types import interrupt

from src.compliance import evaluate_compliance
from src.controls import check_risk_limits, route_decision, validate_proposal
from src.llm import LLMClient, index_valid_evidence, redact_for_llm, validate_citations
from src.paper_executor import execute_paper_orders
from src.schemas import (
    ComplianceCheckResult,
    EvidenceItem,
    FundState,
    PaperExecutionResult,
    Proposal,
    RiskCheckResult,
    clamp_max_revisions,
    normalize_non_empty_str,
    parse_decimal,
    parse_finite_float,
)

_WEIGHT_TOLERANCE = 1e-9
_PAPER_EXEC_LOCK = threading.Lock()

_RESEARCH_PROPOSAL_SYSTEM_PROMPT = (
    "You are a conservative portfolio research and proposal assistant operating under strict "
    "deterministic risk and compliance guardrails. Use only the provided 'ok' evidence items, "
    "cite every claim with exact evidence_id, url, and published_at, never invent numbers or "
    "account identifiers, and emit action='no_action' with empty order_intents if evidence is "
    "insufficient or no safe trade is justified."
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _make_error(node: str, code: str, message: str, **extra: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "node": node,
        "code": code,
        "message": message,
        "timestamp": _now_iso(),
    }
    if extra:
        entry.update(extra)
    return entry


def _make_audit(node: str, event: str, **details: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "node": node,
        "event": event,
        "timestamp": _now_iso(),
    }
    if details:
        entry.update(details)
    return entry


def _no_action_execution_result(errors: list[str] | None = None) -> PaperExecutionResult:
    return {
        "executed": False,
        "status": "skipped_no_action",
        "orders": [],
        "total_notional_usd": "0",
        "errors": [] if errors is None else list(errors),
        "executed_at": None,
    }


def _rejected_execution_result(errors: list[str] | None = None) -> PaperExecutionResult:
    return {
        "executed": False,
        "status": "rejected",
        "orders": [],
        "total_notional_usd": "0",
        "errors": [] if errors is None else list(errors),
        "executed_at": None,
    }


def _fail_safe_no_action(
    *,
    node: str,
    code: str,
    reason: str,
    decision_memo: str,
    errors: list[dict[str, object]] | None = None,
    audit_log: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    err_list = list(errors) if errors is not None else []
    err_list.append(_make_error(node, code, reason))
    aud_list = list(audit_log) if audit_log is not None else []
    aud_list.append(_make_audit(node, "fail_safe_no_action", code=code, reason=reason))
    return {
        "proposal": None,
        "decision_memo": decision_memo,
        "risk_result": None,
        "compliance_result": None,
        "risk_passed": False,
        "compliance_passed": False,
        "human_approved": False,
        "approval_metadata": None,
        "route": "no_action",
        "status": "no_action",
        "errors": err_list,
        "audit_log": aud_list,
    }


def _validate_household_context(hh: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(hh, dict):
        return ["household_context must be a dict"]

    status = hh.get("status")
    if status not in {"ok", "partial"}:
        errors.append(f"household_context status is {status!r}")

    for field in ("as_of", "reporting_currency"):
        try:
            normalize_non_empty_str(hh.get(field), f"household_context[{field!r}]")
        except ValueError as exc:
            errors.append(str(exc))

    for field in ("liquid_cash_usd", "liquidity_floor_usd", "investable_budget_usd"):
        try:
            parse_decimal(
                hh.get(field),
                f"household_context[{field!r}]",
                allow_negative=False,
                allow_zero=True,
            )
        except ValueError as exc:
            errors.append(str(exc))

    if "liquid_cash_idr" in hh:
        try:
            parse_decimal(
                hh.get("liquid_cash_idr"),
                "household_context['liquid_cash_idr']",
                allow_negative=False,
                allow_zero=True,
            )
        except ValueError as exc:
            errors.append(str(exc))

    if "monthly_surplus_idr" in hh:
        try:
            parse_decimal(
                hh.get("monthly_surplus_idr"),
                "household_context['monthly_surplus_idr']",
                allow_negative=True,
                allow_zero=True,
            )
        except ValueError as exc:
            errors.append(str(exc))

    if "non_ibkr_holdings" in hh and not isinstance(hh.get("non_ibkr_holdings"), list):
        errors.append("household_context['non_ibkr_holdings'] must be a list")

    if "planned_illiquid_sales" in hh:
        sales = hh.get("planned_illiquid_sales")
        if not isinstance(sales, list):
            errors.append("household_context['planned_illiquid_sales'] must be a list")
        else:
            for idx, item in enumerate(sales):
                if not isinstance(item, dict):
                    errors.append(f"household_context['planned_illiquid_sales'][{idx}] must be a dict")
                elif "settled" in item and type(item["settled"]) is not bool:
                    errors.append(
                        f"household_context['planned_illiquid_sales'][{idx}]['settled'] must be a bool"
                    )

    return errors


def _validate_portfolio_context(port: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(port, dict):
        return ["portfolio_context must be a dict"]

    status = port.get("status")
    if status not in {"ok", "partial"}:
        errors.append(f"portfolio_context status is {status!r}")

    for field in ("account_id", "as_of", "base_currency"):
        try:
            normalize_non_empty_str(port.get(field), f"portfolio_context[{field!r}]")
        except ValueError as exc:
            errors.append(str(exc))

    try:
        parse_decimal(
            port.get("total_equity_usd"),
            "portfolio_context['total_equity_usd']",
            allow_negative=False,
            allow_zero=False,
        )
    except ValueError as exc:
        errors.append(str(exc))

    for field in ("cash_balance_usd", "buying_power_usd"):
        try:
            parse_decimal(
                port.get(field),
                f"portfolio_context[{field!r}]",
                allow_negative=False,
                allow_zero=True,
            )
        except ValueError as exc:
            errors.append(str(exc))

    positions = port.get("positions")
    if not isinstance(positions, dict):
        errors.append("portfolio_context['positions'] must be a dict")
    else:
        for raw_key, entry in positions.items():
            if not isinstance(raw_key, str) or not raw_key.strip():
                errors.append("portfolio_context['positions'] contains an empty or non-string key")
                continue
            if not isinstance(entry, dict):
                errors.append(f"portfolio_context['positions'][{raw_key!r}] must be a dict")
                continue
            raw_sym = entry.get("symbol", raw_key)
            if not isinstance(raw_sym, str) or not raw_sym.strip():
                errors.append(f"portfolio position {raw_key!r} missing non-empty symbol")
            try:
                parse_decimal(
                    entry.get("quantity"),
                    f"portfolio position {raw_key!r} quantity",
                    allow_negative=False,
                    allow_zero=True,
                )
            except ValueError as exc:
                errors.append(str(exc))
            if "market_value_usd" in entry:
                try:
                    parse_decimal(
                        entry.get("market_value_usd"),
                        f"portfolio position {raw_key!r} market_value_usd",
                        allow_negative=False,
                        allow_zero=True,
                    )
                except ValueError as exc:
                    errors.append(str(exc))
            if "weight" in entry:
                try:
                    weight = parse_finite_float(
                        entry.get("weight"),
                        f"portfolio position {raw_key!r} weight",
                    )
                    if weight < 0.0:
                        errors.append(f"portfolio position {raw_key!r} weight must be non-negative")
                except ValueError as exc:
                    errors.append(str(exc))

    return errors


def _validate_proposal_payload(
    proposal: object,
    valid_evidence_by_id: Mapping[str, EvidenceItem],
) -> tuple[Proposal | None, list[str]]:
    """Validate LLM-emitted Proposal structure, numeric fields, and citations."""
    errors: list[str] = []
    if not isinstance(proposal, dict):
        return None, ["proposal must be a dict"]

    try:
        proposal_id = normalize_non_empty_str(proposal.get("proposal_id"), "proposal['proposal_id']")
    except ValueError as exc:
        proposal_id = ""
        errors.append(str(exc))

    action = proposal.get("action")
    if action not in {"propose", "no_action"}:
        errors.append(f"proposal['action'] must be 'propose' or 'no_action', got {action!r}")

    try:
        cash = parse_finite_float(proposal.get("cash"), "proposal['cash']")
    except ValueError as exc:
        cash = 0.0
        errors.append(str(exc))

    raw_positions = proposal.get("positions")
    normalized_positions: dict[str, float] = {}
    seen_upper_symbols: set[str] = set()
    if not isinstance(raw_positions, dict):
        errors.append("proposal['positions'] must be a dict")
    else:
        for raw_sym, raw_w in raw_positions.items():
            if not isinstance(raw_sym, str) or not raw_sym.strip():
                errors.append("proposal['positions'] contains an empty or non-string symbol")
                continue
            sym = raw_sym.strip()
            upper_sym = sym.upper()
            if sym in normalized_positions or upper_sym in seen_upper_symbols:
                errors.append(f"duplicate symbol {sym!r} in proposal['positions']")
                continue
            seen_upper_symbols.add(upper_sym)
            try:
                normalized_positions[sym] = parse_finite_float(
                    raw_w, f"proposal['positions'][{sym!r}]"
                )
            except ValueError as exc:
                errors.append(str(exc))

    raw_intents = proposal.get("order_intents")
    if not isinstance(raw_intents, list):
        errors.append("proposal['order_intents'] must be a list")
        intents: list[dict[str, object]] = []
    else:
        intents = []
        for idx, item in enumerate(raw_intents):
            if not isinstance(item, dict):
                errors.append(f"proposal['order_intents'][{idx}] must be a dict")
                continue
            for str_field in ("symbol", "side", "instrument_type", "order_type", "account_type"):
                val = item.get(str_field)
                if not isinstance(val, str) or not val.strip():
                    errors.append(f"order_intents[{idx}][{str_field!r}] must be a non-empty string")
            for dec_field in ("quantity", "notional_usd"):
                try:
                    parse_decimal(
                        item.get(dec_field),
                        f"order_intents[{idx}][{dec_field!r}]",
                        allow_negative=True,
                        allow_zero=True,
                    )
                except ValueError as exc:
                    errors.append(str(exc))
            lmt_price = item.get("limit_price")
            if lmt_price is not None:
                try:
                    parse_decimal(
                        lmt_price,
                        f"order_intents[{idx}]['limit_price']",
                        allow_negative=True,
                        allow_zero=True,
                    )
                except ValueError as exc:
                    errors.append(str(exc))
            intents.append(dict(item))

    if action == "no_action" and isinstance(raw_intents, list) and len(raw_intents) > 0:
        errors.append("proposal with action='no_action' must have empty order_intents")

    try:
        rationale_summary = normalize_non_empty_str(
            proposal.get("rationale_summary"),
            "proposal['rationale_summary']",
        )
    except ValueError as exc:
        rationale_summary = ""
        errors.append(str(exc))

    cit_ok, cit_errors = validate_citations(proposal.get("citations"), valid_evidence_by_id)
    if not cit_ok:
        errors.extend(cit_errors)

    raw_ev_ids = proposal.get("evidence_ids")
    normalized_ev_ids: list[str] = []
    if not isinstance(raw_ev_ids, list):
        errors.append("proposal['evidence_ids'] must be a list")
    else:
        for idx, ev_id in enumerate(raw_ev_ids):
            if not isinstance(ev_id, str) or not ev_id.strip():
                errors.append(f"proposal['evidence_ids'][{idx}] must be a non-empty string")
                continue
            ev_key = ev_id.strip()
            if ev_key not in valid_evidence_by_id:
                errors.append(
                    f"proposal['evidence_ids'][{idx}] references unknown/non-ok evidence_id {ev_key!r}"
                )
            else:
                normalized_ev_ids.append(ev_key)

    if errors:
        return None, errors

    validated: Proposal = {
        "proposal_id": proposal_id,
        "action": action,  # type: ignore[typeddict-item]
        "cash": cash,
        "positions": normalized_positions,
        "order_intents": intents,  # type: ignore[typeddict-item]
        "rationale_summary": rationale_summary,
        "citations": list(proposal["citations"]),  # type: ignore[index]
        "evidence_ids": normalized_ev_ids,
    }
    return validated, []


def _current_portfolio_weights(portfolio_context: Mapping[str, object]) -> dict[str, float]:
    weights: dict[str, float] = {}
    raw_positions = portfolio_context.get("positions")
    if not isinstance(raw_positions, dict):
        return weights
    for raw_key, entry in raw_positions.items():
        if not isinstance(entry, dict):
            continue
        raw_sym = entry.get("symbol", raw_key)
        if not isinstance(raw_sym, str) or not raw_sym.strip():
            continue
        sym = raw_sym.strip()
        try:
            w = parse_finite_float(entry.get("weight", 0.0), f"portfolio weight {sym}")
        except ValueError:
            continue
        weights[sym] = weights.get(sym, 0.0) + w
    return weights


def _weights_match_current(
    target_positions: Mapping[str, float],
    portfolio_context: Mapping[str, object],
) -> bool:
    current = _current_portfolio_weights(portfolio_context)
    all_symbols = set(target_positions.keys()) | set(current.keys())
    for sym in all_symbols:
        target_w = target_positions.get(sym, 0.0)
        current_w = current.get(sym, 0.0)
        if not math.isclose(target_w, current_w, rel_tol=0.0, abs_tol=_WEIGHT_TOLERANCE):
            return False
    return True


def prepare_context_node(state: FundState) -> dict[str, object]:
    """Validate household/portfolio/evidence/policy inputs and reset approval/gate flags."""
    base_resets: dict[str, object] = {
        "human_approved": False,
        "approval_metadata": None,
        "risk_passed": False,
        "compliance_passed": False,
        "risk_result": None,
        "compliance_result": None,
        "execution_result": None,
    }

    hh = state.get("household_context")
    port = state.get("portfolio_context")
    policy = state.get("policy")
    raw_evidence = state.get("evidence")

    context_errors: list[str] = []
    context_errors.extend(_validate_household_context(hh))
    context_errors.extend(_validate_portfolio_context(port))

    if not isinstance(policy, dict):
        context_errors.append("policy must be a dict")
        normalized_policy = None
    else:
        normalized_policy = dict(policy)
        try:
            raw_max_rev = normalized_policy.get("max_revisions", 0)
            clamped_max_rev = clamp_max_revisions(raw_max_rev)
            normalized_policy["max_revisions"] = clamped_max_rev
        except ValueError as exc:
            context_errors.append(str(exc))

    try:
        parse_decimal(
            state.get("daily_notional_used_usd", "0"),
            "daily_notional_used_usd",
            allow_negative=False,
            allow_zero=True,
        )
    except ValueError as exc:
        context_errors.append(str(exc))

    if context_errors:
        reason = "; ".join(context_errors)
        fail = _fail_safe_no_action(
            node="prepare_context",
            code="invalid_context",
            reason=reason,
            decision_memo=f"NO ACTION: missing or invalid context ({reason}).",
        )
        fail.update(base_resets)
        fail["route"] = "no_action"
        fail["status"] = "no_action"
        fail["proposal"] = None
        return fail

    valid_evidence, evidence_issues = index_valid_evidence(raw_evidence)
    node_errors: list[dict[str, object]] = []
    node_audit: list[dict[str, object]] = []

    for issue in evidence_issues:
        node_errors.append(
            _make_error(
                "prepare_context",
                "evidence_item_excluded",
                str(issue.get("reason", "evidence item excluded")),
                source_id=issue.get("source_id", ""),
                evidence_id=issue.get("evidence_id", ""),
                item_status=issue.get("status", "failed"),
            )
        )
        node_audit.append(
            _make_audit(
                "prepare_context",
                "evidence_item_excluded",
                source_id=issue.get("source_id", ""),
                evidence_id=issue.get("evidence_id", ""),
                item_status=issue.get("status", "failed"),
                reason=issue.get("reason", ""),
            )
        )

    if len(valid_evidence) == 0:
        reason = "no valid 'ok' evidence items available"
        return {
            **base_resets,
            **_fail_safe_no_action(
                node="prepare_context",
                code="missing_evidence",
                reason=reason,
                decision_memo=f"NO ACTION: {reason}.",
                errors=node_errors,
                audit_log=node_audit,
            ),
        }

    assert normalized_policy is not None
    if isinstance(policy, dict) and policy.get("max_revisions") != normalized_policy["max_revisions"]:
        node_audit.append(
            _make_audit(
                "prepare_context",
                "policy_max_revisions_clamped",
                original=policy.get("max_revisions"),
                clamped=normalized_policy["max_revisions"],
            )
        )

    node_audit.append(
        _make_audit(
            "prepare_context",
            "context_validated",
            ok_evidence_count=len(valid_evidence),
            excluded_evidence_count=len(evidence_issues),
        )
    )

    return {
        **base_resets,
        "policy": normalized_policy,
        "route": "ok",
        "status": "running",
        "errors": node_errors,
        "audit_log": node_audit,
    }


def make_research_and_propose_node(
    llm_client: LLMClient,
) -> Callable[[FundState], dict[str, object]]:
    """Build the minimal R1 research + proposal node around a pluggable LLMClient."""

    def research_and_propose_node(state: FundState) -> dict[str, object]:
        valid_evidence, _ = index_valid_evidence(state.get("evidence"))
        if len(valid_evidence) == 0:
            return _fail_safe_no_action(
                node="research_and_propose",
                code="no_valid_evidence",
                reason="no 'ok' evidence items available for research_and_propose",
                decision_memo="NO ACTION: no valid market/macro evidence available.",
            )

        raw_payload: dict[str, object] = {
            "run_id": state.get("run_id"),
            "thread_id": state.get("thread_id"),
            "household_context": state.get("household_context"),
            "portfolio_context": state.get("portfolio_context"),
            "evidence": list(valid_evidence.values()),
            "policy": state.get("policy"),
            "daily_notional_used_usd": state.get("daily_notional_used_usd", "0"),
            "revision_count": state.get("revision_count", 0),
            "revision_feedback": state.get("revision_feedback", []),
        }
        redacted_payload = redact_for_llm(raw_payload)

        try:
            raw_response = llm_client.generate_structured(
                role="research_proposal",
                system_prompt=_RESEARCH_PROPOSAL_SYSTEM_PROMPT,
                user_payload=redacted_payload,
                schema_name="ResearchProposalOutput",
            )
        except Exception as exc:
            return _fail_safe_no_action(
                node="research_and_propose",
                code="llm_error",
                reason=f"research_proposal LLM call failed: {type(exc).__name__}: {exc}",
                decision_memo=f"NO ACTION: research_proposal agent error ({type(exc).__name__}).",
            )

        if not isinstance(raw_response, dict):
            return _fail_safe_no_action(
                node="research_and_propose",
                code="malformed_llm_response",
                reason="research_proposal LLM returned non-dict payload",
                decision_memo="NO ACTION: research_proposal returned malformed non-dict output.",
            )

        raw_memo = raw_response.get("decision_memo")
        if not isinstance(raw_memo, str) or not raw_memo.strip():
            return _fail_safe_no_action(
                node="research_and_propose",
                code="missing_decision_memo",
                reason="research_proposal response missing non-empty decision_memo",
                decision_memo="NO ACTION: research_proposal response missing decision_memo.",
            )
        decision_memo = raw_memo.strip()

        validated_proposal, prop_errors = _validate_proposal_payload(
            raw_response.get("proposal"),
            valid_evidence,
        )
        if validated_proposal is None:
            reason = "; ".join(prop_errors)
            return _fail_safe_no_action(
                node="research_and_propose",
                code="invalid_proposal_or_citations",
                reason=reason,
                decision_memo=f"NO ACTION: research_proposal output failed validation ({reason}).",
            )

        if validated_proposal["action"] == "no_action":
            return {
                "proposal": None,
                "decision_memo": decision_memo,
                "risk_passed": False,
                "compliance_passed": False,
                "human_approved": False,
                "approval_metadata": None,
                "route": "no_action",
                "status": "no_action",
                "audit_log": [
                    _make_audit(
                        "research_and_propose",
                        "llm_abstained_no_action",
                        proposal_id=validated_proposal["proposal_id"],
                    )
                ],
            }

        if len(valid_evidence) > 0 and len(validated_proposal["citations"]) == 0:
            reason = "proposal with action='propose' must include at least one valid citation when evidence is present"
            return _fail_safe_no_action(
                node="research_and_propose",
                code="missing_citations",
                reason=reason,
                decision_memo=f"NO ACTION: {reason}.",
            )

        return {
            "proposal": validated_proposal,
            "decision_memo": decision_memo,
            "route": "ok",
            "status": "running",
            "audit_log": [
                _make_audit(
                    "research_and_propose",
                    "proposal_drafted",
                    proposal_id=validated_proposal["proposal_id"],
                    order_count=len(validated_proposal["order_intents"]),
                )
            ],
        }

    return research_and_propose_node


def deterministic_gate_node(state: FundState) -> dict[str, object]:
    """Run pure risk + deterministic compliance controls and enforce bounded revisions / gate routing."""
    base_reset = {
        "human_approved": False,
        "approval_metadata": None,
    }

    proposal = state.get("proposal")
    policy = state.get("policy")
    portfolio_context = state.get("portfolio_context")

    if proposal is None:
        return {
            **base_reset,
            "risk_result": None,
            "compliance_result": None,
            "risk_passed": False,
            "compliance_passed": False,
            "route": "no_action",
            "status": "no_action",
            "audit_log": [_make_audit("deterministic_gate", "no_proposal_no_action")],
        }

    if not isinstance(proposal, dict):
        return _fail_safe_no_action(
            node="deterministic_gate",
            code="malformed_proposal",
            reason="proposal is not a dict",
            decision_memo="NO ACTION: malformed proposal passed to deterministic gate.",
        )

    action = proposal.get("action")
    raw_intents = proposal.get("order_intents")

    if action == "no_action":
        if not isinstance(raw_intents, list) or len(raw_intents) > 0:
            return _fail_safe_no_action(
                node="deterministic_gate",
                code="malformed_no_action_with_orders",
                reason="proposal with action='no_action' contains non-empty or invalid order_intents",
                decision_memo="NO ACTION: malformed no_action proposal contained order_intents.",
            )
        return {
            **base_reset,
            "risk_result": None,
            "compliance_result": None,
            "risk_passed": False,
            "compliance_passed": False,
            "route": "no_action",
            "status": "no_action",
            "audit_log": [
                _make_audit(
                    "deterministic_gate",
                    "explicit_no_action",
                    proposal_id=proposal.get("proposal_id"),
                )
            ],
        }

    if action != "propose":
        return _fail_safe_no_action(
            node="deterministic_gate",
            code="invalid_proposal_action",
            reason=f"invalid proposal action {action!r}",
            decision_memo=f"NO ACTION: invalid proposal action {action!r}.",
        )

    if not isinstance(policy, dict) or not isinstance(portfolio_context, dict):
        return _fail_safe_no_action(
            node="deterministic_gate",
            code="missing_gate_context",
            reason="policy and portfolio_context must be dicts",
            decision_memo="NO ACTION: missing policy or portfolio_context at deterministic gate.",
        )

    positions = proposal.get("positions")
    if isinstance(positions, dict) and isinstance(raw_intents, list):
        if len(positions) == 0 and len(raw_intents) == 0:
            return {
                **base_reset,
                "risk_result": None,
                "compliance_result": None,
                "risk_passed": False,
                "compliance_passed": False,
                "route": "no_action",
                "status": "no_action",
                "audit_log": [
                    _make_audit(
                        "deterministic_gate",
                        "empty_positions_and_orders_no_action",
                        proposal_id=proposal.get("proposal_id"),
                    )
                ],
            }

    try:
        max_revisions = clamp_max_revisions(policy.get("max_revisions", 0))
    except ValueError:
        max_revisions = 0

    raw_rev_count = state.get("revision_count", 0)
    revision_count = raw_rev_count if type(raw_rev_count) is int and raw_rev_count >= 0 else 0
    revision_feedback = list(state.get("revision_feedback") or [])

    max_position = policy.get("max_position", 0.05)
    max_gross = policy.get("max_gross", 1.0)
    min_cash = policy.get("min_cash", 0.10)

    val_ok = False
    val_errors: list[str] = []
    risk_violations: list[str] = []
    risk_metrics: dict[str, float] = {}

    if isinstance(positions, dict) and len(positions) == 0:
        val_errors.append("empty target positions with non-empty order_intents")
        risk_violations.append("empty target positions with non-empty order_intents")
        risk_passed = False
    else:
        try:
            val_res = validate_proposal(
                proposal,
                max_position=max_position,  # type: ignore[arg-type]
                max_gross=max_gross,  # type: ignore[arg-type]
            )
            val_ok = bool(val_res["ok"])
            val_errors = list(val_res["errors"])  # type: ignore[arg-type]
        except ValueError as exc:
            val_ok = False
            val_errors = [str(exc)]

        limits_passed = False
        try:
            limits_res = check_risk_limits(
                {"cash": proposal.get("cash"), "positions": proposal.get("positions")},
                {
                    "max_position": max_position,
                    "max_gross": max_gross,
                    "min_cash": min_cash,
                },
            )
            limits_passed = bool(limits_res["passed"])
            risk_violations.extend(limits_res["violations"])  # type: ignore[arg-type]
            risk_metrics = dict(limits_res["metrics"])  # type: ignore[arg-type]
        except ValueError as exc:
            limits_passed = False
            risk_violations.append(str(exc))

        non_leverage_ok = True
        try:
            cash_val = parse_finite_float(proposal.get("cash"), "proposal['cash']")
            pos_sum = 0.0
            if isinstance(positions, dict):
                seen_upper_pos: set[str] = set()
                for sym, w in positions.items():
                    if isinstance(sym, str) and sym.strip():
                        upper_sym = sym.strip().upper()
                        if upper_sym in seen_upper_pos:
                            val_ok = False
                            dup_msg = f"duplicate case-variant symbol {sym.strip()!r} in proposal['positions']"
                            if dup_msg not in val_errors:
                                val_errors.append(dup_msg)
                            if dup_msg not in risk_violations:
                                risk_violations.append(dup_msg)
                        seen_upper_pos.add(upper_sym)
                    pos_sum += parse_finite_float(w, f"proposal['positions'][{sym!r}]")
            if cash_val + pos_sum > 1.0 + _WEIGHT_TOLERANCE:
                non_leverage_ok = False
                risk_violations.append(
                    f"cash + positions ({cash_val + pos_sum}) exceeds 1.0 (cash-account non-leverage invariant)"
                )
        except ValueError as exc:
            non_leverage_ok = False
            risk_violations.append(str(exc))

        risk_passed = bool(val_ok and limits_passed and non_leverage_ok)

    risk_result: RiskCheckResult = {
        "passed": risk_passed,
        "validation_ok": val_ok,
        "validation_errors": val_errors,
        "violations": risk_violations,
        "metrics": risk_metrics,
    }

    compliance_result: ComplianceCheckResult = evaluate_compliance(
        proposal,
        portfolio_context,
        policy,
        cfo_brief=state.get("cfo_brief"),
        daily_notional_used_usd=state.get("daily_notional_used_usd", "0"),
        household_context=state.get("household_context"),
    )
    compliance_passed = bool(compliance_result["passed"])

    if (
        risk_passed
        and compliance_passed
        and isinstance(raw_intents, list)
        and len(raw_intents) == 0
        and isinstance(positions, dict)
        and _weights_match_current(positions, portfolio_context)
    ):
        return {
            **base_reset,
            "risk_result": risk_result,
            "compliance_result": compliance_result,
            "risk_passed": risk_passed,
            "compliance_passed": compliance_passed,
            "route": "no_action",
            "status": "no_action",
            "audit_log": [
                _make_audit(
                    "deterministic_gate",
                    "hold_only_no_action",
                    proposal_id=proposal.get("proposal_id"),
                )
            ],
        }

    if not (risk_passed and compliance_passed):
        breaches: list[str] = []
        breaches.extend(val_errors)
        for msg in risk_violations:
            if msg not in breaches:
                breaches.append(msg)
        breaches.extend(compliance_result["violations"])

        if revision_count < max_revisions:
            new_rev = revision_count + 1
            revision_feedback.extend(breaches)
            return {
                **base_reset,
                "risk_result": risk_result,
                "compliance_result": compliance_result,
                "risk_passed": risk_passed,
                "compliance_passed": compliance_passed,
                "revision_count": new_rev,
                "revision_feedback": revision_feedback,
                "route": "revise",
                "status": "running",
                "audit_log": [
                    _make_audit(
                        "deterministic_gate",
                        "revision_requested",
                        proposal_id=proposal.get("proposal_id"),
                        revision_count=new_rev,
                        breaches=breaches,
                    )
                ],
            }

        decision = route_decision(
            {
                "risk_passed": risk_passed,
                "compliance_passed": compliance_passed,
                "human_approved": False,
            }
        )
        assert decision in {"risk_rejected", "compliance_rejected"}
        return {
            **base_reset,
            "risk_result": risk_result,
            "compliance_result": compliance_result,
            "risk_passed": risk_passed,
            "compliance_passed": compliance_passed,
            "route": decision,
            "status": decision,
            "audit_log": [
                _make_audit(
                    "deterministic_gate",
                    decision,
                    proposal_id=proposal.get("proposal_id"),
                    breaches=breaches,
                )
            ],
        }

    decision = route_decision(
        {
            "risk_passed": True,
            "compliance_passed": True,
            "human_approved": False,
        }
    )
    assert decision == "awaiting_human_approval"
    return {
        **base_reset,
        "risk_result": risk_result,
        "compliance_result": compliance_result,
        "risk_passed": True,
        "compliance_passed": True,
        "route": "awaiting_human_approval",
        "status": "awaiting_human_approval",
        "audit_log": [
            _make_audit(
                "deterministic_gate",
                "awaiting_human_approval",
                proposal_id=proposal.get("proposal_id"),
            )
        ],
    }


def human_approval_node(state: FundState) -> dict[str, object]:
    """Pause at LangGraph interrupt() and validate strict explicit boolean human approval on resume."""
    risk_passed = state.get("risk_passed")
    compliance_passed = state.get("compliance_passed")
    assert (
        route_decision(
            {
                "risk_passed": risk_passed,
                "compliance_passed": compliance_passed,
                "human_approved": False,
            }
        )
        == "awaiting_human_approval"
    )

    proposal = state.get("proposal")
    if not isinstance(proposal, dict) or not isinstance(proposal.get("proposal_id"), str):
        raise ValueError("human_approval_node requires a valid proposal with proposal_id")

    proposal_id = proposal["proposal_id"].strip()
    thread_id = state.get("thread_id")

    payload: dict[str, object] = {
        "proposal_id": proposal_id,
        "thread_id": thread_id,
        "status": "awaiting_human_approval",
        "proposal": proposal,
        "risk_result": state.get("risk_result"),
        "compliance_result": state.get("compliance_result"),
        "decision_memo": state.get("decision_memo"),
    }

    resume_val = interrupt(payload)

    approved = False
    invalid_reason: str | None = None
    metadata: dict[str, object] = {
        "proposal_id": proposal_id,
        "thread_id": thread_id,
        "decided_at": _now_iso(),
    }

    if type(resume_val) is bool:
        approved = resume_val
        metadata["mode"] = "bool_shorthand"
        metadata["human_approved"] = approved
    elif isinstance(resume_val, dict):
        raw_flag = resume_val.get("human_approved")
        raw_prop_id = resume_val.get("proposal_id")
        has_thread = "thread_id" in resume_val
        raw_thread_id = resume_val.get("thread_id")

        if type(raw_flag) is not bool:
            invalid_reason = (
                f"resume payload 'human_approved' must be strict bool, got {type(raw_flag).__name__}"
            )
        elif not isinstance(raw_prop_id, str) or not raw_prop_id.strip():
            invalid_reason = "resume payload missing non-empty 'proposal_id'"
        elif raw_prop_id.strip() != proposal_id:
            invalid_reason = (
                f"resume payload proposal_id {raw_prop_id!r} does not match {proposal_id!r}"
            )
        elif has_thread and (
            not isinstance(raw_thread_id, str) or raw_thread_id.strip() != thread_id
        ):
            invalid_reason = (
                f"resume payload thread_id {raw_thread_id!r} does not match {thread_id!r}"
            )
        else:
            approved = raw_flag
            metadata["mode"] = "structured_dict"
            metadata["human_approved"] = approved
            if isinstance(resume_val.get("reviewer"), str) and resume_val["reviewer"].strip():
                metadata["reviewer"] = resume_val["reviewer"].strip()
    else:
        invalid_reason = (
            f"resume value must be strict bool or dict, got {type(resume_val).__name__}"
        )

    if invalid_reason is not None:
        metadata["human_approved"] = False
        metadata["invalid_reason"] = invalid_reason
        return {
            "human_approved": False,
            "approval_metadata": metadata,
            "route": "human_rejected",
            "status": "rejected",
            "errors": [
                _make_error(
                    "human_approval",
                    "invalid_resume_payload",
                    invalid_reason,
                    proposal_id=proposal_id,
                )
            ],
            "audit_log": [
                _make_audit(
                    "human_approval",
                    "human_rejected_invalid_payload",
                    proposal_id=proposal_id,
                    reason=invalid_reason,
                )
            ],
        }

    if approved is True:
        decision = route_decision(
            {
                "risk_passed": risk_passed,
                "compliance_passed": compliance_passed,
                "human_approved": True,
            }
        )
        if decision == "paper_execute":
            return {
                "human_approved": True,
                "approval_metadata": metadata,
                "route": "paper_execute",
                "status": "approved",
                "audit_log": [
                    _make_audit(
                        "human_approval",
                        "human_approved",
                        proposal_id=proposal_id,
                        thread_id=thread_id,
                    )
                ],
            }

    return {
        "human_approved": False,
        "approval_metadata": metadata,
        "route": "human_rejected",
        "status": "rejected",
        "audit_log": [
            _make_audit(
                "human_approval",
                "human_rejected",
                proposal_id=proposal_id,
                thread_id=thread_id,
            )
        ],
    }


def _claim_paper_orders_sqlite(
    checkpointer: object,
    *,
    client_order_ids: list[str],
    thread_id: object,
    proposal_id: object,
) -> bool:
    """Atomically claim client_order_ids in SQLite; return False if any ID was already claimed."""
    conn = getattr(checkpointer, "conn", None)
    if conn is None:
        return True

    db_file = ""
    cp_lock = getattr(checkpointer, "lock", None)
    try:
        if cp_lock is not None:
            with cp_lock:
                rows = conn.execute("PRAGMA database_list").fetchall()
        else:
            rows = conn.execute("PRAGMA database_list").fetchall()
        for row in rows:
            if len(row) >= 3 and row[1] == "main":
                db_file = str(row[2] or "")
                break
    except sqlite3.Error:
        db_file = ""

    claimed_at = _now_iso()
    thread_str = str(thread_id or "")
    prop_str = str(proposal_id or "")

    if db_file:
        with _PAPER_EXEC_LOCK:
            claim_conn = sqlite3.connect(db_file, timeout=30.0, isolation_level=None)
            try:
                claim_conn.execute("BEGIN IMMEDIATE")
                claim_conn.execute(
                    "CREATE TABLE IF NOT EXISTS paper_executed_orders ("
                    "client_order_id TEXT PRIMARY KEY, "
                    "thread_id TEXT, "
                    "proposal_id TEXT, "
                    "claimed_at TEXT)"
                )
                for coid in client_order_ids:
                    claim_conn.execute(
                        "INSERT INTO paper_executed_orders "
                        "(client_order_id, thread_id, proposal_id, claimed_at) "
                        "VALUES (?, ?, ?, ?)",
                        (coid, thread_str, prop_str, claimed_at),
                    )
                claim_conn.execute("COMMIT")
                return True
            except sqlite3.IntegrityError:
                try:
                    claim_conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                return False
            finally:
                claim_conn.close()

    # In-memory SqliteSaver fallback
    lock = cp_lock if cp_lock is not None else _PAPER_EXEC_LOCK
    with lock:
        try:
            conn.execute("SAVEPOINT paper_claim_sp")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS paper_executed_orders ("
                "client_order_id TEXT PRIMARY KEY, "
                "thread_id TEXT, "
                "proposal_id TEXT, "
                "claimed_at TEXT)"
            )
            for coid in client_order_ids:
                conn.execute(
                    "INSERT INTO paper_executed_orders "
                    "(client_order_id, thread_id, proposal_id, claimed_at) "
                    "VALUES (?, ?, ?, ?)",
                    (coid, thread_str, prop_str, claimed_at),
                )
            conn.execute("RELEASE SAVEPOINT paper_claim_sp")
            return True
        except sqlite3.IntegrityError:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT paper_claim_sp")
                conn.execute("RELEASE SAVEPOINT paper_claim_sp")
            except sqlite3.Error:
                pass
            return False


def make_paper_execute_node(
    checkpointer: object = None,
) -> Callable[[FundState], dict[str, object]]:
    """Build paper_execute_node with atomic checkpointer-backed duplicate-execution protection."""
    in_memory_claimed: set[str] = set()
    in_memory_lock = threading.Lock()

    def _paper_execute_node(state: FundState) -> dict[str, object]:
        existing = state.get("execution_result")
        if isinstance(existing, dict) and existing.get("executed") is True:
            return {
                "route": "paper_execute",
                "status": "executed_paper",
                "audit_log": [
                    _make_audit(
                        "paper_execute",
                        "idempotent_skip",
                        reason="execution_result already executed=True",
                    )
                ],
            }

        result = execute_paper_orders(dict(state))
        if result["executed"] is True:
            client_order_ids = [
                str(order["client_order_id"])
                for order in result["orders"]
                if isinstance(order, dict) and order.get("client_order_id")
            ]
            proposal = state.get("proposal")
            proposal_id = proposal.get("proposal_id") if isinstance(proposal, dict) else ""

            if checkpointer is not None and hasattr(checkpointer, "conn"):
                claimed = _claim_paper_orders_sqlite(
                    checkpointer,
                    client_order_ids=client_order_ids,
                    thread_id=state.get("thread_id"),
                    proposal_id=proposal_id,
                )
            else:
                with in_memory_lock:
                    if any(coid in in_memory_claimed for coid in client_order_ids):
                        claimed = False
                    else:
                        in_memory_claimed.update(client_order_ids)
                        claimed = True

            if not claimed:
                dup_msg = "duplicate execution prevented: order already executed"
                dup_result = _rejected_execution_result([dup_msg])
                return {
                    "execution_result": dup_result,
                    "route": "rejected",
                    "status": "rejected",
                    "errors": [_make_error("paper_execute", "duplicate_execution", dup_msg)],
                    "audit_log": [
                        _make_audit(
                            "paper_execute",
                            "duplicate_execution_prevented",
                            proposal_id=proposal_id,
                            client_order_ids=client_order_ids,
                        )
                    ],
                }

        if result["executed"] is True:
            status = "executed_paper"
            route = "paper_execute"
        elif result["status"] == "skipped_no_action":
            status = "no_action"
            route = "no_action"
        elif result["status"] == "blocked_kill_switch":
            status = "blocked_kill_switch"
            route = "blocked_kill_switch"
        else:
            status = "rejected"
            route = result["status"]

        node_errors: list[dict[str, object]] = []
        for err in result["errors"]:
            node_errors.append(_make_error("paper_execute", result["status"], err))

        return {
            "execution_result": result,
            "route": route,
            "status": status,
            "errors": node_errors,
            "audit_log": [
                _make_audit(
                    "paper_execute",
                    result["status"],
                    executed=result["executed"],
                    order_count=len(result["orders"]),
                    total_notional_usd=result["total_notional_usd"],
                )
            ],
        }

    return _paper_execute_node


def paper_execute_node(state: FundState) -> dict[str, object]:
    """Execute paper order intents deterministically with idempotency protection."""
    return make_paper_execute_node(None)(state)


def no_action_node(state: FundState) -> dict[str, object]:
    """Terminal No Action node clearing proposal/flags and recording skipped_no_action."""
    existing_memo = state.get("decision_memo")
    decision_memo = (
        existing_memo.strip()
        if isinstance(existing_memo, str) and existing_memo.strip()
        else "NO ACTION: no trades proposed or executed."
    )
    err_messages = [
        str(item.get("message", ""))
        for item in (state.get("errors") or [])
        if isinstance(item, dict) and item.get("message")
    ]
    return {
        "proposal": None,
        "decision_memo": decision_memo,
        "risk_passed": False,
        "compliance_passed": False,
        "human_approved": False,
        "approval_metadata": None,
        "route": "no_action",
        "status": "no_action",
        "execution_result": _no_action_execution_result(err_messages),
        "audit_log": [_make_audit("no_action", "terminal_no_action")],
    }


def rejected_terminal_node(state: FundState) -> dict[str, object]:
    """Terminal rejection node preserving rejection route/status and ensuring zero execution."""
    raw_route = state.get("route")
    if raw_route == "risk_rejected":
        route = "risk_rejected"
        status = "risk_rejected"
    elif raw_route == "compliance_rejected":
        route = "compliance_rejected"
        status = "compliance_rejected"
    elif raw_route == "revise":
        if not state.get("risk_passed"):
            route = "risk_rejected"
            status = "risk_rejected"
        else:
            route = "compliance_rejected"
            status = "compliance_rejected"
    else:
        route = "human_rejected"
        status = "rejected"

    reasons: list[str] = []
    risk_result = state.get("risk_result")
    if isinstance(risk_result, dict):
        for key in ("validation_errors", "violations"):
            vals = risk_result.get(key)
            if isinstance(vals, list):
                reasons.extend(str(v) for v in vals)
    compliance_result = state.get("compliance_result")
    if isinstance(compliance_result, dict):
        vals = compliance_result.get("violations")
        if isinstance(vals, list):
            reasons.extend(str(v) for v in vals)
    approval_meta = state.get("approval_metadata")
    if isinstance(approval_meta, dict) and approval_meta.get("invalid_reason"):
        reasons.append(str(approval_meta["invalid_reason"]))
    if not reasons and route == "human_rejected":
        reasons.append("Proposal was not approved by human decision.")

    return {
        "human_approved": False,
        "route": route,
        "status": status,
        "execution_result": _rejected_execution_result(reasons),
        "audit_log": [
            _make_audit("rejected_terminal", status, route=route, reason_count=len(reasons))
        ],
    }
