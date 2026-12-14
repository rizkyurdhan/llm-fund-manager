from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from decimal import Decimal

from src.llm import LLMClient, index_valid_evidence, redact_for_llm, validate_citations
from src.schemas import (
    EvidenceItem,
    FundState,
    FundamentalBrief,
    HouseholdCFOBrief,
    MacroNewsBrief,
    Proposal,
    SkepticReview,
    normalize_non_empty_str,
    parse_decimal,
    parse_finite_float,
)

_CFO_SYSTEM_PROMPT = (
    "You are the Household CFO in an investment committee. Validate the investable USD cash "
    "budget and household liquidity floor using only confirmed household data. Never count "
    "unsettled planned illiquid sales (settled=False) as cash, preserve non-IBKR ownership and "
    "unit-link flags, and never invent balances."
)

_MACRO_SYSTEM_PROMPT = (
    "You are the Macro & News Strategist. Assess market regime, interest-rate sensitivity, and "
    "USD/IDR FX risk using only the provided 'ok' evidence items. Every claim must cite an exact "
    "evidence_id, url, and published_at from the provided evidence."
)

_FUNDAMENTAL_SYSTEM_PROMPT = (
    "You are the Fundamental & Valuation Analyst. Evaluate investment candidates, fees, and "
    "product terms using only the provided 'ok' evidence items and current portfolio context. "
    "Every claim must cite an exact evidence_id, url, and published_at from the provided evidence."
)

_SKEPTIC_SYSTEM_PROMPT = (
    "You are the Skeptic / Bear Reviewer. Challenge thesis assumptions across the CFO, Macro, "
    "and Fundamental briefs, highlight concentration, FX, and liquidity risks, state the explicit "
    "'hold cash / do nothing' baseline, and pass exact evidence citations when citing evidence."
)

_PM_SYSTEM_PROMPT = (
    "You are the Portfolio Manager (Lead). Synthesize the CFO, Macro, Fundamental, and Skeptic "
    "briefs (plus any deterministic gate revision_feedback) into a single structured Proposal and "
    "source-cited decision_memo. Emit action='no_action' with empty order_intents if the Skeptic "
    "or evidence warrants abstention."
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


def _fail_safe_no_action(
    *,
    node: str,
    code: str,
    reason: str,
    decision_memo: str,
    extra_updates: dict[str, object] | None = None,
    extra_details: dict[str, object] | None = None,
) -> dict[str, object]:
    error_extra = dict(extra_details) if extra_details else {}
    result: dict[str, object] = {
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
        "errors": [_make_error(node, code, reason, **error_extra)],
        "audit_log": [
            _make_audit(node, "fail_safe_no_action", code=code, reason=reason, **error_extra)
        ],
    }
    if extra_updates:
        result.update(extra_updates)
    return result


def _validate_str_list(value: object, label: str, *, allow_empty: bool = True) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list of strings")
    cleaned: list[str] = []
    for idx, item in enumerate(value):
        cleaned.append(normalize_non_empty_str(item, f"{label}[{idx}]"))
    if not allow_empty and len(cleaned) == 0:
        raise ValueError(f"{label} must not be empty")
    return cleaned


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
            sym_upper = sym.upper()
            if sym in normalized_positions or sym_upper in seen_upper_symbols:
                errors.append(f"duplicate or case-variant symbol {sym!r} in proposal['positions']")
                continue
            seen_upper_symbols.add(sym_upper)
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

    raw_citations = proposal.get("citations")
    cit_ok, cit_errors = validate_citations(raw_citations, valid_evidence_by_id)
    if not cit_ok:
        errors.extend(cit_errors)
    elif action == "propose" and len(valid_evidence_by_id) > 0 and len(raw_citations) == 0:  # type: ignore[arg-type]
        errors.append("proposal with action='propose' requires at least one valid citation")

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
        "citations": list(raw_citations),  # type: ignore[arg-type]
        "evidence_ids": normalized_ev_ids,
    }
    return validated, []


def _failed_cfo_brief(reason: str, liquidity_floor_usd: str = "0") -> HouseholdCFOBrief:
    return {
        "status": "failed",
        "investable_budget_usd": "0",
        "liquidity_floor_usd": liquidity_floor_usd,
        "cash_constraints": [],
        "excluded_illiquid_items": [],
        "summary": "",
        "error": reason,
    }


def _failed_macro_brief(reason: str) -> MacroNewsBrief:
    return {
        "status": "failed",
        "regime": "",
        "fx_usd_idr_note": "",
        "key_risks": [],
        "citations": [],
        "summary": "",
        "error": reason,
    }


def _failed_fundamental_brief(reason: str) -> FundamentalBrief:
    return {
        "status": "failed",
        "candidates": [],
        "citations": [],
        "summary": "",
        "error": reason,
    }


def _failed_skeptic_review(reason: str) -> SkepticReview:
    return {
        "status": "failed",
        "challenges": [],
        "concentration_and_fx_risks": [],
        "do_nothing_case": "",
        "recommend_no_action": True,
        "citations": [],
        "error": reason,
    }


def make_household_cfo_node(llm_client: LLMClient) -> Callable[[FundState], dict[str, object]]:
    """Build the parallel Household CFO specialist node (writes only cfo_brief + append-only logs)."""

    def household_cfo_node(state: FundState) -> dict[str, object]:
        hh = state.get("household_context")
        if not isinstance(hh, dict) or hh.get("status") == "failed":
            reason = "household_context is missing or failed"
            return {
                "cfo_brief": _failed_cfo_brief(reason),
                "errors": [_make_error("household_cfo", "invalid_household_context", reason)],
                "audit_log": [_make_audit("household_cfo", "specialist_failed", reason=reason)],
            }

        try:
            hh_budget = parse_decimal(
                hh.get("investable_budget_usd"),
                "household_context['investable_budget_usd']",
                allow_negative=False,
                allow_zero=True,
            )
            hh_floor = parse_decimal(
                hh.get("liquidity_floor_usd"),
                "household_context['liquidity_floor_usd']",
                allow_negative=False,
                allow_zero=True,
            )
            hh_liquid = parse_decimal(
                hh.get("liquid_cash_usd"),
                "household_context['liquid_cash_usd']",
                allow_negative=False,
                allow_zero=True,
            )
        except ValueError as exc:
            reason = f"invalid household_context numeric field: {exc}"
            return {
                "cfo_brief": _failed_cfo_brief(reason),
                "errors": [_make_error("household_cfo", "invalid_household_context", reason)],
                "audit_log": [_make_audit("household_cfo", "specialist_failed", reason=reason)],
            }

        raw_payload: dict[str, object] = {
            "run_id": state.get("run_id"),
            "thread_id": state.get("thread_id"),
            "household_context": hh,
            "portfolio_context": state.get("portfolio_context"),
            "policy": state.get("policy"),
        }
        redacted_payload = redact_for_llm(raw_payload)

        try:
            raw_response = llm_client.generate_structured(
                role="household_cfo",
                system_prompt=_CFO_SYSTEM_PROMPT,
                user_payload=redacted_payload,
                schema_name="HouseholdCFOBrief",
            )
        except Exception as exc:
            reason = f"household_cfo LLM call failed: {type(exc).__name__}: {exc}"
            return {
                "cfo_brief": _failed_cfo_brief(reason, str(hh_floor)),
                "errors": [_make_error("household_cfo", "llm_error", reason)],
                "audit_log": [_make_audit("household_cfo", "specialist_failed", code="llm_error", reason=reason)],
            }

        if not isinstance(raw_response, dict):
            reason = "household_cfo LLM returned non-dict payload"
            return {
                "cfo_brief": _failed_cfo_brief(reason, str(hh_floor)),
                "errors": [_make_error("household_cfo", "malformed_llm_response", reason)],
                "audit_log": [_make_audit("household_cfo", "specialist_failed", code="malformed_llm_response", reason=reason)],
            }

        if raw_response.get("status") != "ok":
            err_msg = raw_response.get("error") or f"status={raw_response.get('status')!r}"
            reason = f"household_cfo returned non-ok status: {err_msg}"
            return {
                "cfo_brief": _failed_cfo_brief(reason, str(hh_floor)),
                "errors": [_make_error("household_cfo", "specialist_status_failed", reason)],
                "audit_log": [_make_audit("household_cfo", "specialist_failed", code="specialist_status_failed", reason=reason)],
            }

        validation_errors: list[str] = []
        cfo_budget: Decimal | None = None
        cfo_floor: Decimal | None = None
        try:
            cfo_budget = parse_decimal(
                raw_response.get("investable_budget_usd"),
                "cfo_brief['investable_budget_usd']",
                allow_negative=False,
                allow_zero=True,
            )
        except ValueError as exc:
            validation_errors.append(str(exc))

        try:
            cfo_floor = parse_decimal(
                raw_response.get("liquidity_floor_usd"),
                "cfo_brief['liquidity_floor_usd']",
                allow_negative=False,
                allow_zero=True,
            )
        except ValueError as exc:
            validation_errors.append(str(exc))

        cash_constraints: list[str] = []
        try:
            cash_constraints = _validate_str_list(
                raw_response.get("cash_constraints"),
                "cfo_brief['cash_constraints']",
                allow_empty=True,
            )
        except ValueError as exc:
            validation_errors.append(str(exc))

        excluded_illiquid_items: list[str] = []
        try:
            excluded_illiquid_items = _validate_str_list(
                raw_response.get("excluded_illiquid_items"),
                "cfo_brief['excluded_illiquid_items']",
                allow_empty=True,
            )
        except ValueError as exc:
            validation_errors.append(str(exc))

        summary = ""
        try:
            summary = normalize_non_empty_str(raw_response.get("summary"), "cfo_brief['summary']")
        except ValueError as exc:
            validation_errors.append(str(exc))

        sales = hh.get("planned_illiquid_sales")
        has_unsettled_sales = isinstance(sales, list) and any(
            isinstance(item, dict) and item.get("settled") is False for item in sales
        )

        if cfo_budget is not None:
            if cfo_budget > hh_budget:
                if has_unsettled_sales:
                    validation_errors.append(
                        f"investable_budget_usd {cfo_budget} exceeds household_context {hh_budget} "
                        "(unsettled planned_illiquid_sales cannot be counted as cash)"
                    )
                else:
                    validation_errors.append(
                        f"investable_budget_usd {cfo_budget} exceeds household_context {hh_budget}"
                    )
            if has_unsettled_sales and cfo_budget > hh_liquid:
                validation_errors.append(
                    f"investable_budget_usd {cfo_budget} exceeds liquid_cash_usd {hh_liquid} "
                    "while unsettled planned_illiquid_sales exist"
                )

        if cfo_floor is not None and cfo_floor < hh_floor:
            validation_errors.append(
                f"liquidity_floor_usd {cfo_floor} is below household_context {hh_floor}"
            )

        if validation_errors:
            reason = "; ".join(validation_errors)
            return {
                "cfo_brief": _failed_cfo_brief(reason, str(hh_floor)),
                "errors": [_make_error("household_cfo", "cfo_validation_failed", reason)],
                "audit_log": [
                    _make_audit(
                        "household_cfo",
                        "specialist_failed",
                        code="cfo_validation_failed",
                        reason=reason,
                    )
                ],
            }

        assert cfo_budget is not None and cfo_floor is not None
        validated_brief: HouseholdCFOBrief = {
            "status": "ok",
            "investable_budget_usd": str(raw_response["investable_budget_usd"]).strip(),
            "liquidity_floor_usd": str(raw_response["liquidity_floor_usd"]).strip(),
            "cash_constraints": cash_constraints,
            "excluded_illiquid_items": excluded_illiquid_items,
            "summary": summary,
            "error": None,
        }
        return {
            "cfo_brief": validated_brief,
            "audit_log": [
                _make_audit(
                    "household_cfo",
                    "specialist_completed",
                    investable_budget_usd=validated_brief["investable_budget_usd"],
                    liquidity_floor_usd=validated_brief["liquidity_floor_usd"],
                )
            ],
        }

    return household_cfo_node


def make_macro_news_strategist_node(llm_client: LLMClient) -> Callable[[FundState], dict[str, object]]:
    """Build the parallel Macro & News Strategist node (writes only macro_brief + append-only logs)."""

    def macro_news_strategist_node(state: FundState) -> dict[str, object]:
        valid_evidence, _ = index_valid_evidence(state.get("evidence"))
        if len(valid_evidence) == 0:
            reason = "no valid 'ok' evidence items available for macro_news_strategist"
            return {
                "macro_brief": _failed_macro_brief(reason),
                "errors": [_make_error("macro_news_strategist", "no_valid_evidence", reason)],
                "audit_log": [_make_audit("macro_news_strategist", "specialist_failed", code="no_valid_evidence", reason=reason)],
            }

        raw_payload: dict[str, object] = {
            "run_id": state.get("run_id"),
            "thread_id": state.get("thread_id"),
            "household_context": state.get("household_context"),
            "portfolio_context": state.get("portfolio_context"),
            "evidence": list(valid_evidence.values()),
            "policy": state.get("policy"),
        }
        redacted_payload = redact_for_llm(raw_payload)

        try:
            raw_response = llm_client.generate_structured(
                role="macro_news_strategist",
                system_prompt=_MACRO_SYSTEM_PROMPT,
                user_payload=redacted_payload,
                schema_name="MacroNewsBrief",
            )
        except Exception as exc:
            reason = f"macro_news_strategist LLM call failed: {type(exc).__name__}: {exc}"
            return {
                "macro_brief": _failed_macro_brief(reason),
                "errors": [_make_error("macro_news_strategist", "llm_error", reason)],
                "audit_log": [_make_audit("macro_news_strategist", "specialist_failed", code="llm_error", reason=reason)],
            }

        if not isinstance(raw_response, dict):
            reason = "macro_news_strategist LLM returned non-dict payload"
            return {
                "macro_brief": _failed_macro_brief(reason),
                "errors": [_make_error("macro_news_strategist", "malformed_llm_response", reason)],
                "audit_log": [_make_audit("macro_news_strategist", "specialist_failed", code="malformed_llm_response", reason=reason)],
            }

        if raw_response.get("status") != "ok":
            err_msg = raw_response.get("error") or f"status={raw_response.get('status')!r}"
            reason = f"macro_news_strategist returned non-ok status: {err_msg}"
            return {
                "macro_brief": _failed_macro_brief(reason),
                "errors": [_make_error("macro_news_strategist", "specialist_status_failed", reason)],
                "audit_log": [_make_audit("macro_news_strategist", "specialist_failed", code="specialist_status_failed", reason=reason)],
            }

        validation_errors: list[str] = []
        regime = ""
        fx_note = ""
        summary = ""
        key_risks: list[str] = []

        try:
            regime = normalize_non_empty_str(raw_response.get("regime"), "macro_brief['regime']")
        except ValueError as exc:
            validation_errors.append(str(exc))

        try:
            fx_note = normalize_non_empty_str(
                raw_response.get("fx_usd_idr_note"),
                "macro_brief['fx_usd_idr_note']",
            )
        except ValueError as exc:
            validation_errors.append(str(exc))

        try:
            key_risks = _validate_str_list(
                raw_response.get("key_risks"),
                "macro_brief['key_risks']",
                allow_empty=True,
            )
        except ValueError as exc:
            validation_errors.append(str(exc))

        try:
            summary = normalize_non_empty_str(raw_response.get("summary"), "macro_brief['summary']")
        except ValueError as exc:
            validation_errors.append(str(exc))

        raw_citations = raw_response.get("citations")
        cit_ok, cit_errors = validate_citations(raw_citations, valid_evidence)
        if not cit_ok:
            validation_errors.extend(cit_errors)
        elif len(raw_citations) == 0:  # type: ignore[arg-type]
            validation_errors.append("macro_brief['citations'] requires >= 1 valid citation when evidence is present")

        if validation_errors:
            reason = "; ".join(validation_errors)
            return {
                "macro_brief": _failed_macro_brief(reason),
                "errors": [_make_error("macro_news_strategist", "macro_validation_failed", reason)],
                "audit_log": [_make_audit("macro_news_strategist", "specialist_failed", code="macro_validation_failed", reason=reason)],
            }

        validated_brief: MacroNewsBrief = {
            "status": "ok",
            "regime": regime,
            "fx_usd_idr_note": fx_note,
            "key_risks": key_risks,
            "citations": list(raw_citations),  # type: ignore[arg-type]
            "summary": summary,
            "error": None,
        }
        return {
            "macro_brief": validated_brief,
            "audit_log": [
                _make_audit(
                    "macro_news_strategist",
                    "specialist_completed",
                    regime=regime,
                    citation_count=len(validated_brief["citations"]),
                )
            ],
        }

    return macro_news_strategist_node


def make_fundamental_analyst_node(llm_client: LLMClient) -> Callable[[FundState], dict[str, object]]:
    """Build the parallel Fundamental Analyst node (writes only fundamental_brief + append-only logs)."""

    def fundamental_analyst_node(state: FundState) -> dict[str, object]:
        valid_evidence, _ = index_valid_evidence(state.get("evidence"))
        if len(valid_evidence) == 0:
            reason = "no valid 'ok' evidence items available for fundamental_analyst"
            return {
                "fundamental_brief": _failed_fundamental_brief(reason),
                "errors": [_make_error("fundamental_analyst", "no_valid_evidence", reason)],
                "audit_log": [_make_audit("fundamental_analyst", "specialist_failed", code="no_valid_evidence", reason=reason)],
            }

        raw_payload: dict[str, object] = {
            "run_id": state.get("run_id"),
            "thread_id": state.get("thread_id"),
            "household_context": state.get("household_context"),
            "portfolio_context": state.get("portfolio_context"),
            "evidence": list(valid_evidence.values()),
            "policy": state.get("policy"),
        }
        redacted_payload = redact_for_llm(raw_payload)

        try:
            raw_response = llm_client.generate_structured(
                role="fundamental_analyst",
                system_prompt=_FUNDAMENTAL_SYSTEM_PROMPT,
                user_payload=redacted_payload,
                schema_name="FundamentalBrief",
            )
        except Exception as exc:
            reason = f"fundamental_analyst LLM call failed: {type(exc).__name__}: {exc}"
            return {
                "fundamental_brief": _failed_fundamental_brief(reason),
                "errors": [_make_error("fundamental_analyst", "llm_error", reason)],
                "audit_log": [_make_audit("fundamental_analyst", "specialist_failed", code="llm_error", reason=reason)],
            }

        if not isinstance(raw_response, dict):
            reason = "fundamental_analyst LLM returned non-dict payload"
            return {
                "fundamental_brief": _failed_fundamental_brief(reason),
                "errors": [_make_error("fundamental_analyst", "malformed_llm_response", reason)],
                "audit_log": [_make_audit("fundamental_analyst", "specialist_failed", code="malformed_llm_response", reason=reason)],
            }

        if raw_response.get("status") != "ok":
            err_msg = raw_response.get("error") or f"status={raw_response.get('status')!r}"
            reason = f"fundamental_analyst returned non-ok status: {err_msg}"
            return {
                "fundamental_brief": _failed_fundamental_brief(reason),
                "errors": [_make_error("fundamental_analyst", "specialist_status_failed", reason)],
                "audit_log": [_make_audit("fundamental_analyst", "specialist_failed", code="specialist_status_failed", reason=reason)],
            }

        validation_errors: list[str] = []
        raw_candidates = raw_response.get("candidates")
        candidates: list[dict[str, object]] = []
        if not isinstance(raw_candidates, list):
            validation_errors.append("fundamental_brief['candidates'] must be a list of dicts")
        else:
            for idx, item in enumerate(raw_candidates):
                if not isinstance(item, dict):
                    validation_errors.append(f"fundamental_brief['candidates'][{idx}] must be a dict")
                else:
                    candidates.append(dict(item))

        summary = ""
        try:
            summary = normalize_non_empty_str(
                raw_response.get("summary"),
                "fundamental_brief['summary']",
            )
        except ValueError as exc:
            validation_errors.append(str(exc))

        raw_citations = raw_response.get("citations")
        cit_ok, cit_errors = validate_citations(raw_citations, valid_evidence)
        if not cit_ok:
            validation_errors.extend(cit_errors)
        elif len(raw_citations) == 0:  # type: ignore[arg-type]
            validation_errors.append(
                "fundamental_brief['citations'] requires >= 1 valid citation when evidence is present"
            )

        if validation_errors:
            reason = "; ".join(validation_errors)
            return {
                "fundamental_brief": _failed_fundamental_brief(reason),
                "errors": [_make_error("fundamental_analyst", "fundamental_validation_failed", reason)],
                "audit_log": [_make_audit("fundamental_analyst", "specialist_failed", code="fundamental_validation_failed", reason=reason)],
            }

        validated_brief: FundamentalBrief = {
            "status": "ok",
            "candidates": candidates,
            "citations": list(raw_citations),  # type: ignore[arg-type]
            "summary": summary,
            "error": None,
        }
        return {
            "fundamental_brief": validated_brief,
            "audit_log": [
                _make_audit(
                    "fundamental_analyst",
                    "specialist_completed",
                    candidate_count=len(candidates),
                    citation_count=len(validated_brief["citations"]),
                )
            ],
        }

    return fundamental_analyst_node


def make_skeptic_reviewer_node(llm_client: LLMClient) -> Callable[[FundState], dict[str, object]]:
    """Build the Skeptic / Bear Reviewer fan-in node joining all 3 specialist briefs."""

    def skeptic_reviewer_node(state: FundState) -> dict[str, object]:
        specialist_fields = (
            ("household_cfo", state.get("cfo_brief")),
            ("macro_news_strategist", state.get("macro_brief")),
            ("fundamental_analyst", state.get("fundamental_brief")),
        )
        failed_specialists: list[str] = []
        failure_details: list[str] = []
        for role_name, brief in specialist_fields:
            if not isinstance(brief, dict):
                failed_specialists.append(role_name)
                failure_details.append(f"{role_name}: missing brief")
            elif brief.get("status") != "ok":
                failed_specialists.append(role_name)
                err = brief.get("error") or f"status={brief.get('status')!r}"
                failure_details.append(f"{role_name}: {err}")

        if failed_specialists:
            reason = "; ".join(failure_details)
            return _fail_safe_no_action(
                node="skeptic_reviewer",
                code="specialist_brief_failed",
                reason=reason,
                decision_memo=f"NO ACTION: specialist brief failed ({reason}).",
                extra_updates={"skeptic_review": _failed_skeptic_review(reason)},
                extra_details={"failed_specialists": failed_specialists},
            )

        valid_evidence, _ = index_valid_evidence(state.get("evidence"))
        if len(valid_evidence) == 0:
            reason = "no valid 'ok' evidence items available for skeptic_reviewer"
            return _fail_safe_no_action(
                node="skeptic_reviewer",
                code="no_valid_evidence",
                reason=reason,
                decision_memo="NO ACTION: no valid market/macro evidence available for skeptic review.",
                extra_updates={"skeptic_review": _failed_skeptic_review(reason)},
            )

        raw_payload: dict[str, object] = {
            "run_id": state.get("run_id"),
            "thread_id": state.get("thread_id"),
            "household_context": state.get("household_context"),
            "portfolio_context": state.get("portfolio_context"),
            "evidence": list(valid_evidence.values()),
            "policy": state.get("policy"),
            "cfo_brief": state.get("cfo_brief"),
            "macro_brief": state.get("macro_brief"),
            "fundamental_brief": state.get("fundamental_brief"),
        }
        redacted_payload = redact_for_llm(raw_payload)

        try:
            raw_response = llm_client.generate_structured(
                role="skeptic_reviewer",
                system_prompt=_SKEPTIC_SYSTEM_PROMPT,
                user_payload=redacted_payload,
                schema_name="SkepticReview",
            )
        except Exception as exc:
            reason = f"skeptic_reviewer LLM call failed: {type(exc).__name__}: {exc}"
            return _fail_safe_no_action(
                node="skeptic_reviewer",
                code="llm_error",
                reason=reason,
                decision_memo=f"NO ACTION: skeptic_reviewer agent error ({type(exc).__name__}).",
                extra_updates={"skeptic_review": _failed_skeptic_review(reason)},
            )

        if not isinstance(raw_response, dict):
            reason = "skeptic_reviewer LLM returned non-dict payload"
            return _fail_safe_no_action(
                node="skeptic_reviewer",
                code="malformed_llm_response",
                reason=reason,
                decision_memo="NO ACTION: skeptic_reviewer returned malformed non-dict output.",
                extra_updates={"skeptic_review": _failed_skeptic_review(reason)},
            )

        if raw_response.get("status") != "ok":
            err_msg = raw_response.get("error") or f"status={raw_response.get('status')!r}"
            reason = f"skeptic_reviewer returned non-ok status: {err_msg}"
            return _fail_safe_no_action(
                node="skeptic_reviewer",
                code="skeptic_status_failed",
                reason=reason,
                decision_memo=f"NO ACTION: skeptic_reviewer failed ({err_msg}).",
                extra_updates={"skeptic_review": _failed_skeptic_review(reason)},
            )

        validation_errors: list[str] = []
        challenges: list[str] = []
        concentration_and_fx_risks: list[str] = []
        do_nothing_case = ""

        try:
            challenges = _validate_str_list(
                raw_response.get("challenges"),
                "skeptic_review['challenges']",
                allow_empty=False,
            )
        except ValueError as exc:
            validation_errors.append(str(exc))

        try:
            concentration_and_fx_risks = _validate_str_list(
                raw_response.get("concentration_and_fx_risks"),
                "skeptic_review['concentration_and_fx_risks']",
                allow_empty=False,
            )
        except ValueError as exc:
            validation_errors.append(str(exc))

        try:
            do_nothing_case = normalize_non_empty_str(
                raw_response.get("do_nothing_case"),
                "skeptic_review['do_nothing_case']",
            )
        except ValueError as exc:
            validation_errors.append(str(exc))

        recommend_no_action = raw_response.get("recommend_no_action")
        if type(recommend_no_action) is not bool:
            validation_errors.append(
                "skeptic_review['recommend_no_action'] must be a strict bool"
            )

        raw_citations = raw_response.get("citations")
        cit_ok, cit_errors = validate_citations(raw_citations, valid_evidence)
        if not cit_ok:
            validation_errors.extend(cit_errors)

        if validation_errors:
            reason = "; ".join(validation_errors)
            return _fail_safe_no_action(
                node="skeptic_reviewer",
                code="skeptic_validation_failed",
                reason=reason,
                decision_memo=f"NO ACTION: skeptic_reviewer output failed validation ({reason}).",
                extra_updates={"skeptic_review": _failed_skeptic_review(reason)},
            )

        assert type(recommend_no_action) is bool
        validated_review: SkepticReview = {
            "status": "ok",
            "challenges": challenges,
            "concentration_and_fx_risks": concentration_and_fx_risks,
            "do_nothing_case": do_nothing_case,
            "recommend_no_action": recommend_no_action,
            "citations": list(raw_citations),  # type: ignore[arg-type]
            "error": None,
        }
        return {
            "skeptic_review": validated_review,
            "route": "ok",
            "status": "running",
            "audit_log": [
                _make_audit(
                    "skeptic_reviewer",
                    "skeptic_review_completed",
                    recommend_no_action=recommend_no_action,
                    citation_count=len(validated_review["citations"]),
                )
            ],
        }

    return skeptic_reviewer_node


def make_portfolio_manager_node(llm_client: LLMClient) -> Callable[[FundState], dict[str, object]]:
    """Build the Portfolio Manager synthesis node supporting bounded 1x revision and fail-safe clearing."""

    def portfolio_manager_node(state: FundState) -> dict[str, object]:
        required_briefs = (
            ("cfo_brief", state.get("cfo_brief")),
            ("macro_brief", state.get("macro_brief")),
            ("fundamental_brief", state.get("fundamental_brief")),
            ("skeptic_review", state.get("skeptic_review")),
        )
        missing_or_failed: list[str] = []
        for key, brief in required_briefs:
            if not isinstance(brief, dict) or brief.get("status") != "ok":
                missing_or_failed.append(key)
        if missing_or_failed:
            reason = f"missing or failed committee briefs: {', '.join(missing_or_failed)}"
            return _fail_safe_no_action(
                node="portfolio_manager",
                code="missing_committee_briefs",
                reason=reason,
                decision_memo=f"NO ACTION: portfolio_manager cannot proceed ({reason}).",
            )

        valid_evidence, _ = index_valid_evidence(state.get("evidence"))
        if len(valid_evidence) == 0:
            return _fail_safe_no_action(
                node="portfolio_manager",
                code="no_valid_evidence",
                reason="no 'ok' evidence items available for portfolio_manager",
                decision_memo="NO ACTION: no valid market/macro evidence available.",
            )

        raw_rev = state.get("revision_count", 0)
        revision_count = raw_rev if type(raw_rev) is int and raw_rev >= 0 else 0
        revision_feedback = list(state.get("revision_feedback") or [])

        raw_payload: dict[str, object] = {
            "run_id": state.get("run_id"),
            "thread_id": state.get("thread_id"),
            "household_context": state.get("household_context"),
            "portfolio_context": state.get("portfolio_context"),
            "evidence": list(valid_evidence.values()),
            "policy": state.get("policy"),
            "daily_notional_used_usd": state.get("daily_notional_used_usd", "0"),
            "cfo_brief": state.get("cfo_brief"),
            "macro_brief": state.get("macro_brief"),
            "fundamental_brief": state.get("fundamental_brief"),
            "skeptic_review": state.get("skeptic_review"),
            "revision_count": revision_count,
            "revision_feedback": revision_feedback,
        }
        redacted_payload = redact_for_llm(raw_payload)

        try:
            raw_response = llm_client.generate_structured(
                role="portfolio_manager",
                system_prompt=_PM_SYSTEM_PROMPT,
                user_payload=redacted_payload,
                schema_name="Proposal",
            )
        except Exception as exc:
            return _fail_safe_no_action(
                node="portfolio_manager",
                code="llm_error",
                reason=f"portfolio_manager LLM call failed on revision {revision_count}: {type(exc).__name__}: {exc}",
                decision_memo=(
                    f"NO ACTION: portfolio_manager agent error on revision {revision_count} "
                    f"({type(exc).__name__})."
                ),
                extra_details={"revision_count": revision_count},
            )

        if not isinstance(raw_response, dict):
            return _fail_safe_no_action(
                node="portfolio_manager",
                code="malformed_llm_response",
                reason="portfolio_manager LLM returned non-dict payload",
                decision_memo="NO ACTION: portfolio_manager returned malformed non-dict output.",
                extra_details={"revision_count": revision_count},
            )

        if "proposal" in raw_response:
            raw_proposal = raw_response.get("proposal")
            raw_memo = raw_response.get("decision_memo")
            if not isinstance(raw_memo, str) or not raw_memo.strip():
                return _fail_safe_no_action(
                    node="portfolio_manager",
                    code="missing_decision_memo",
                    reason="portfolio_manager response missing non-empty decision_memo",
                    decision_memo="NO ACTION: portfolio_manager response missing decision_memo.",
                    extra_details={"revision_count": revision_count},
                )
            decision_memo = raw_memo.strip()
        elif "proposal_id" in raw_response or "action" in raw_response:
            raw_proposal = raw_response
            raw_memo = raw_response.get("decision_memo") or raw_response.get("rationale_summary")
            if not isinstance(raw_memo, str) or not raw_memo.strip():
                return _fail_safe_no_action(
                    node="portfolio_manager",
                    code="missing_decision_memo",
                    reason="portfolio_manager response missing non-empty decision_memo",
                    decision_memo="NO ACTION: portfolio_manager response missing decision_memo.",
                    extra_details={"revision_count": revision_count},
                )
            decision_memo = raw_memo.strip()
        else:
            return _fail_safe_no_action(
                node="portfolio_manager",
                code="malformed_llm_response",
                reason="portfolio_manager response missing proposal payload",
                decision_memo="NO ACTION: portfolio_manager response missing proposal payload.",
                extra_details={"revision_count": revision_count},
            )

        validated_proposal, prop_errors = _validate_proposal_payload(
            raw_proposal,
            valid_evidence,
        )
        if validated_proposal is None:
            reason = "; ".join(prop_errors)
            return _fail_safe_no_action(
                node="portfolio_manager",
                code="invalid_proposal_or_citations",
                reason=reason,
                decision_memo=f"NO ACTION: portfolio_manager output failed validation ({reason}).",
                extra_details={"revision_count": revision_count},
            )

        if validated_proposal["action"] == "no_action":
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
                "audit_log": [
                    _make_audit(
                        "portfolio_manager",
                        "pm_abstained_no_action",
                        proposal_id=validated_proposal["proposal_id"],
                        revision_count=revision_count,
                    )
                ],
            }

        return {
            "proposal": validated_proposal,
            "decision_memo": decision_memo,
            "route": "ok",
            "status": "running",
            "audit_log": [
                _make_audit(
                    "portfolio_manager",
                    "proposal_drafted",
                    proposal_id=validated_proposal["proposal_id"],
                    order_count=len(validated_proposal["order_intents"]),
                    revision_count=revision_count,
                )
            ],
        }

    return portfolio_manager_node
