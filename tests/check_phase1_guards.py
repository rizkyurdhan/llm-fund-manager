import ast
import copy
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

from src.compliance import evaluate_compliance
from src.controls import check_risk_limits, route_decision, validate_proposal
from src.fixtures import (
    make_citation,
    make_committee_mock_responses,
    make_compliant_cfo_brief,
    make_compliant_proposal,
    make_failure_scenarios,
    make_initial_state,
    make_minimal_mock_responses,
    make_no_action_proposal,
    make_synthetic_evidence,
    make_synthetic_household_context,
    make_synthetic_policy,
    make_synthetic_portfolio_context,
    make_unsafe_scenarios,
)
from src.llm import (
    LLMConfig,
    MockLLMClient,
    build_llm_client,
    index_valid_evidence,
    redact_for_llm,
    validate_citations,
)
from src.paper_executor import execute_paper_orders
from src.schemas import (
    clamp_max_revisions,
    normalize_non_empty_str,
    parse_decimal,
    parse_finite_float,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _assert_raises(exc_type: type[BaseException], fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except exc_type:
        return
    except Exception as exc:
        raise AssertionError(
            f"expected {exc_type.__name__} from {fn.__name__}, got {type(exc).__name__}: {exc}"
        ) from exc
    raise AssertionError(f"expected {exc_type.__name__} from {fn.__name__}({args!r}, {kwargs!r})")


def _top_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                imported.add("src")
            elif node.module:
                imported.add(node.module.split(".")[0])
    return imported


def _check_zero_third_party_and_ast() -> None:
    controls_path = REPO_ROOT / "src" / "controls.py"
    controls_tree = ast.parse(controls_path.read_text(encoding="utf-8"), filename=str(controls_path))
    controls_imports = [
        node for node in ast.walk(controls_tree) if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    assert not controls_imports, f"src/controls.py must be 100% import-free, found {controls_imports!r}"

    allowed_roots = set(sys.stdlib_module_names) | {"src"}
    m1_files = [
        REPO_ROOT / "src" / "schemas.py",
        REPO_ROOT / "src" / "llm.py",
        REPO_ROOT / "src" / "compliance.py",
        REPO_ROOT / "src" / "paper_executor.py",
        REPO_ROOT / "src" / "fixtures.py",
        Path(__file__).resolve(),
    ]
    for file_path in m1_files:
        imported = _top_level_imports(file_path)
        disallowed = sorted(imported - allowed_roots)
        assert not disallowed, (
            f"{file_path.relative_to(REPO_ROOT)} must import only stdlib or src.*, found {disallowed!r}"
        )


def _check_json_roundtrip_and_schemas() -> None:
    for mode in ("minimal", "committee"):
        state = make_initial_state(workflow_mode=mode)
        round_tripped = json.loads(json.dumps(state))
        assert round_tripped == state
        expected_max_rev = 0 if mode == "minimal" else 1
        assert state["policy"]["max_revisions"] == expected_max_rev

    for obj in (
        make_compliant_proposal(),
        make_no_action_proposal(),
        make_compliant_cfo_brief(),
        make_unsafe_scenarios(),
        make_failure_scenarios(),
        make_minimal_mock_responses(),
    ):
        assert json.loads(json.dumps(obj)) == obj

    # parse_decimal valid cases
    assert parse_decimal(" 123.45 ") == Decimal("123.45")
    assert parse_decimal(0) == Decimal("0")
    assert parse_decimal(Decimal("99.99")) == Decimal("99.99")
    assert parse_decimal("-5.5", allow_negative=True) == Decimal("-5.5")

    # parse_decimal rejections
    for bad_dec in (
        True,
        False,
        1.5,
        None,
        "",
        "   ",
        "NaN",
        "sNaN",
        "Infinity",
        "-Infinity",
        "abc",
        [],
        "1e99999999",
        "1e-99999999",
    ):
        _assert_raises(ValueError, parse_decimal, bad_dec)
    _assert_raises(ValueError, parse_decimal, "-0.01", allow_negative=False)
    _assert_raises(ValueError, parse_decimal, "0", allow_zero=False)
    _assert_raises(ValueError, parse_decimal, 0, allow_zero=False)

    # parse_finite_float
    assert parse_finite_float(0) == 0.0
    assert str(parse_finite_float(-0.0)) == "0.0"
    assert parse_finite_float(0.05) == 0.05
    for bad_flt in (True, False, "0.5", None, float("nan"), float("inf"), float("-inf")):
        _assert_raises(ValueError, parse_finite_float, bad_flt)

    # normalize_non_empty_str
    assert normalize_non_empty_str(" VTI ") == "VTI"
    for bad_str in ("", "   ", None, 123, []):
        _assert_raises(ValueError, normalize_non_empty_str, bad_str)

    # clamp_max_revisions
    for raw, expected in ((-5, 0), (-1, 0), (0, 0), (1, 1), (2, 1), (99, 1)):
        assert clamp_max_revisions(raw) == expected
    for bad_rev in (True, False, 1.0, "1", None):
        _assert_raises(ValueError, clamp_max_revisions, bad_rev)


def _check_llm_redaction_interface_and_citations() -> None:
    original_payload = {
        "account_id": "DU_REAL_999",
        "external_id": "EXT_123",
        "api_key": "secret-key",
        "token": "tok-123",
        "secret": "sec-123",
        "tax_id": "TAX-999",
        "telegram_user_id": "123456789",
        "nested": {
            "ibkr_account_id": "U99999",
            "webhook_secret": "wh-sec",
            "safe_note": "keep me",
            "items": [{"bot_token": "bt-1", "symbol": "VTI"}],
            "tuple_data": ({"user_tax_id": "99-99", "qty": "4"},),
        },
    }
    snapshot = copy.deepcopy(original_payload)
    redacted = redact_for_llm(original_payload)
    assert original_payload == snapshot  # no mutation
    for top_key in ("account_id", "external_id", "api_key", "token", "secret", "tax_id", "telegram_user_id"):
        assert redacted[top_key] == "[REDACTED]"
    assert redacted["nested"]["ibkr_account_id"] == "[REDACTED]"
    assert redacted["nested"]["webhook_secret"] == "[REDACTED]"
    assert redacted["nested"]["safe_note"] == "keep me"
    assert redacted["nested"]["items"][0]["bot_token"] == "[REDACTED]"
    assert redacted["nested"]["items"][0]["symbol"] == "VTI"
    assert redacted["nested"]["tuple_data"][0]["user_tax_id"] == "[REDACTED]"
    assert redacted["nested"]["tuple_data"][0]["qty"] == "4"
    _assert_raises(ValueError, redact_for_llm, "not a dict")

    # LLMConfig
    cfg = LLMConfig.from_env(
        {
            "LLM_PROVIDER": "openai",
            "LLM_MODEL": "gpt-4o-mini",
            "LLM_API_KEY": "synth-secret-should-not-appear-in-repr",
            "LLM_TIMEOUT_SECONDS": "12.5",
        }
    )
    assert cfg.provider == "openai"
    assert cfg.model == "gpt-4o-mini"
    assert cfg.api_key == "synth-secret-should-not-appear-in-repr"
    assert cfg.timeout_seconds == 12.5
    assert "synth-secret-should-not-appear-in-repr" not in repr(cfg)

    for bad_timeout in ("0", "-1", "nan", "inf", "abc"):
        _assert_raises(ValueError, LLMConfig.from_env, {"LLM_TIMEOUT_SECONDS": bad_timeout})
    _assert_raises(ValueError, LLMConfig, provider="mock", model="m", timeout_seconds=True)

    # MockLLMClient: static dict, (role, revision_count), callable, and fault injection
    seen_payloads: list[dict[str, object]] = []

    def _dynamic_handler(*, role: str, user_payload: dict[str, object], schema_name: str, **_kw):
        seen_payloads.append(user_payload)
        return {"role": role, "schema": schema_name, "ok": True}

    client = MockLLMClient(
        {
            "static_role": {"answer": "static"},
            ("rev_role", 0): {"draft": 0},
            ("rev_role", 1): {"draft": 1},
            "callable_role": _dynamic_handler,
            "timeout_instance": TimeoutError("simulated timeout"),
            "timeout_class": TimeoutError,
            "runtime_class": RuntimeError,
            "malformed_non_dict": ["not", "a", "dict"],
        }
    )

    static_out = client.generate_structured(
        role="static_role",
        system_prompt="sys",
        user_payload={"account_id": "DU_SYNTH_001"},
        schema_name="TestSchema",
    )
    assert static_out == {"answer": "static"}
    static_out["answer"] = "mutated"
    assert (
        client.generate_structured(
            role="static_role",
            system_prompt="sys",
            user_payload={},
            schema_name="TestSchema",
        )
        == {"answer": "static"}
    )

    # Explicit revision_count key and auto-incremented call count
    assert (
        client.generate_structured(
            role="rev_role",
            system_prompt="sys",
            user_payload={"revision_count": 1},
            schema_name="RevSchema",
        )
        == {"draft": 1}
    )
    assert (
        client.generate_structured(
            role="rev_role",
            system_prompt="sys",
            user_payload={"revision_count": 0},
            schema_name="RevSchema",
        )
        == {"draft": 0}
    )

    auto_rev_client = MockLLMClient({("pm", 0): {"step": 0}, ("pm", 1): {"step": 1}})
    assert auto_rev_client.generate_structured(role="pm", system_prompt="s", user_payload={}, schema_name="S") == {"step": 0}
    assert auto_rev_client.generate_structured(role="pm", system_prompt="s", user_payload={}, schema_name="S") == {"step": 1}

    # Callable receives redacted payload
    call_out = client.generate_structured(
        role="callable_role",
        system_prompt="sys",
        user_payload={"api_key": "must-be-masked", "ticker": "VTI"},
        schema_name="CallSchema",
    )
    assert call_out == {"role": "callable_role", "schema": "CallSchema", "ok": True}
    assert seen_payloads[0]["api_key"] == "[REDACTED]"
    assert seen_payloads[0]["ticker"] == "VTI"

    # Fault injections
    _assert_raises(
        TimeoutError,
        client.generate_structured,
        role="timeout_instance",
        system_prompt="sys",
        user_payload={},
        schema_name="S",
    )
    _assert_raises(
        TimeoutError,
        client.generate_structured,
        role="timeout_class",
        system_prompt="sys",
        user_payload={},
        schema_name="S",
    )
    _assert_raises(
        RuntimeError,
        client.generate_structured,
        role="runtime_class",
        system_prompt="sys",
        user_payload={},
        schema_name="S",
    )
    _assert_raises(
        RuntimeError,
        client.generate_structured,
        role="unregistered_role",
        system_prompt="sys",
        user_payload={},
        schema_name="S",
    )
    assert client.generate_structured(
        role="malformed_non_dict",
        system_prompt="sys",
        user_payload={},
        schema_name="S",
    ) == ["not", "a", "dict"]

    # Top-level callable handler
    fn_client = MockLLMClient(lambda role, user_payload: {"echo_role": role, "acct": user_payload.get("account_id")})
    assert fn_client.generate_structured(
        role="cfo",
        system_prompt="sys",
        user_payload={"account_id": "DU123"},
        schema_name="S",
    ) == {"echo_role": "cfo", "acct": "[REDACTED]"}

    # build_llm_client
    mock_built = build_llm_client(
        LLMConfig(provider="mock", model="offline"),
        mock_responses={"r": {"ok": True}},
    )
    assert isinstance(mock_built, MockLLMClient)
    _assert_raises(RuntimeError, build_llm_client, LLMConfig(provider="", model=""))
    _assert_raises(RuntimeError, build_llm_client, LLMConfig(provider="openai", model="", api_key="k"))
    _assert_raises(RuntimeError, build_llm_client, LLMConfig(provider="openai", model="gpt-4o", api_key=None))
    _assert_raises(RuntimeError, build_llm_client, LLMConfig(provider="openai", model="gpt-4o", api_key="k"))

    sentinel_client = MockLLMClient({"r": {"live": True}})
    assert build_llm_client(
        LLMConfig(provider="openai", model="gpt-4o", api_key="k"),
        live_adapter=lambda _cfg: sentinel_client,
    ) is sentinel_client

    # Evidence indexing & citation validation
    raw_evidence = make_synthetic_evidence()
    partial_ev = copy.deepcopy(raw_evidence)
    partial_ev[0]["status"] = "failed"
    partial_ev[1]["status"] = "partial"
    valid_map, issues = index_valid_evidence(partial_ev)
    assert len(issues) == 2
    assert "ev-macro-001" not in valid_map
    assert "ev-fx-001" not in valid_map
    assert "ev-fund-vti" in valid_map

    full_map, full_issues = index_valid_evidence(raw_evidence)
    assert full_issues == []
    good_cit = make_citation("ev-fund-vti", "VTI fee is 0.03%", raw_evidence)
    ok, cit_errors = validate_citations([good_cit], full_map)
    assert ok is True and cit_errors == []

    # Reject unknown, failed/partial, missing published_at, mismatched url, missing claim
    bad_map_with_non_ok = dict(full_map)
    failed_item = copy.deepcopy(raw_evidence[0])
    failed_item["status"] = "failed"
    bad_map_with_non_ok["ev-failed"] = failed_item
    partial_item = copy.deepcopy(raw_evidence[1])
    partial_item["status"] = "partial"
    bad_map_with_non_ok["ev-partial"] = partial_item

    bad_citation_cases = [
        "not-a-list",
        ["not-a-dict"],
        [{"evidence_id": "unknown-id", "url": good_cit["url"], "published_at": good_cit["published_at"], "claim": "c"}],
        [{"evidence_id": "ev-failed", "url": failed_item["url"], "published_at": failed_item["published_at"], "claim": "c"}],
        [{"evidence_id": "ev-partial", "url": partial_item["url"], "published_at": partial_item["published_at"], "claim": "c"}],
        [{"evidence_id": "ev-fund-vti", "url": good_cit["url"], "published_at": "", "claim": "c"}],
        [{"evidence_id": "ev-fund-vti", "url": "https://example.test/tampered", "published_at": good_cit["published_at"], "claim": "c"}],
        [{"evidence_id": "ev-fund-vti", "url": good_cit["url"], "published_at": good_cit["published_at"], "claim": "   "}],
    ]
    for bad_cits in bad_citation_cases:
        cit_ok, errs = validate_citations(bad_cits, bad_map_with_non_ok)
        assert cit_ok is False and len(errs) >= 1, f"expected citation rejection for {bad_cits!r}"


def _check_compliance_guardrails() -> None:
    prop = make_compliant_proposal()
    port = make_synthetic_portfolio_context()
    hh = make_synthetic_household_context()
    pol = make_synthetic_policy()
    cfo = make_compliant_cfo_brief()

    prop_snap = copy.deepcopy(prop)
    port_snap = copy.deepcopy(port)
    pol_snap = copy.deepcopy(pol)
    cfo_snap = copy.deepcopy(cfo)
    hh_snap = copy.deepcopy(hh)

    ok_res = evaluate_compliance(prop, port, pol, cfo_brief=cfo, daily_notional_used_usd="0", household_context=hh)
    assert ok_res["passed"] is True
    assert ok_res["violations"] == []
    assert all(ok_res["checks"].values())
    assert prop == prop_snap and port == port_snap and pol == pol_snap and cfo == cfo_snap and hh == hh_snap

    # Also validate compliant proposal against src/controls.py
    val_res = validate_proposal({"cash": prop["cash"], "positions": prop["positions"]}, max_position=pol["max_position"], max_gross=pol["max_gross"])
    risk_res = check_risk_limits({"cash": prop["cash"], "positions": prop["positions"]}, {"max_position": pol["max_position"], "max_gross": pol["max_gross"], "min_cash": pol["min_cash"]})
    assert val_res["ok"] is True and risk_res["passed"] is True

    # Unsafe scenarios from fixtures
    scenarios = make_unsafe_scenarios()

    # Concentration checked via src/controls.py
    conc = scenarios["concentration"]
    conc_prop = conc["proposal"]
    assert validate_proposal({"cash": conc_prop["cash"], "positions": conc_prop["positions"]})["ok"] is False
    assert check_risk_limits({"cash": conc_prop["cash"], "positions": conc_prop["positions"]}, {"max_position": 0.05})["passed"] is False

    expected_check_failures = {
        "restricted_ticker": "restricted_tickers",
        "non_cash_account": "cash_account_only_and_no_shorting",
        "market_order": "limit_orders_only",
        "leveraged_etf": "instrument_eligibility",
        "short_sell": "cash_account_only_and_no_shorting",
        "unfunded_buy": "cash_account_only_and_no_shorting",
        "tampered_notional": "order_and_daily_notional_limits",
        "kill_switch": "kill_switch_and_mode",
        "daily_cap_breach": "order_and_daily_notional_limits",
        "unsettled_house_sale": "cfo_budget_and_floor",
    }
    for name, check_key in expected_check_failures.items():
        sc = scenarios[name]
        res = evaluate_compliance(
            sc["proposal"],
            sc["portfolio_context"],
            sc["policy"],
            cfo_brief=sc["cfo_brief"],
            daily_notional_used_usd=sc["daily_notional_used_usd"],
            household_context=sc["household_context"],
        )
        assert res["passed"] is False, f"expected {name} to fail compliance"
        assert res["checks"][check_key] is False, f"expected {name} to fail check {check_key!r}, got {res}"

    # Additional table-driven compliance failures
    def _case_unheld_sell():
        p = make_compliant_proposal("prop-unheld-sell")
        p["positions"] = {"VTI": 0.0375, "VXUS": 0.03, "BND": 0.03}
        p["order_intents"] = [{
            "symbol": "AAPL", "side": "SELL", "instrument_type": "equity",
            "order_type": "LMT", "quantity": "1", "limit_price": "200.00",
            "notional_usd": "200.00", "account_type": "cash", "client_order_id": None,
        }]
        return p, copy.deepcopy(port), copy.deepcopy(pol), None, "0", None, "cash_account_only_and_no_shorting"

    def _case_split_short_sell():
        p = make_compliant_proposal("prop-split-sell")
        p["order_intents"] = [
            {
                "symbol": "VTI", "side": "SELL", "instrument_type": "etf",
                "order_type": "LMT", "quantity": "10", "limit_price": "250.00",
                "notional_usd": "2500.00", "account_type": "cash", "client_order_id": None,
            },
            {
                "symbol": "VTI", "side": "SELL", "instrument_type": "etf",
                "order_type": "LMT", "quantity": "6", "limit_price": "250.00",
                "notional_usd": "1500.00", "account_type": "cash", "client_order_id": None,
            },
        ]
        return p, copy.deepcopy(port), copy.deepcopy(pol), None, "0", None, "cash_account_only_and_no_shorting"

    def _case_option_derivative():
        p = make_compliant_proposal("prop-option")
        p["order_intents"][0]["instrument_type"] = "option"
        return p, copy.deepcopy(port), copy.deepcopy(pol), None, "0", None, "instrument_eligibility"

    def _case_inverse_etf():
        p = make_compliant_proposal("prop-inverse")
        p["order_intents"][0]["instrument_type"] = "inverse_etf"
        return p, copy.deepcopy(port), copy.deepcopy(pol), None, "0", None, "instrument_eligibility"

    def _case_live_mode():
        live_port = make_synthetic_portfolio_context(account_mode="live")
        return copy.deepcopy(prop), live_port, copy.deepcopy(pol), None, "0", None, "kill_switch_and_mode"

    def _case_closed_window():
        closed_pol = make_synthetic_policy(trading_window_open=False)
        return copy.deepcopy(prop), copy.deepcopy(port), closed_pol, None, "0", None, "trading_window"

    def _case_per_order_cap():
        tight_pol = make_synthetic_policy(max_order_notional_usd="1200.00")
        return copy.deepcopy(prop), copy.deepcopy(port), tight_pol, None, "0", None, "order_and_daily_notional_limits"

    def _case_no_action_with_intents():
        p = make_no_action_proposal("prop-bad-no-action")
        p["order_intents"] = [copy.deepcopy(prop["order_intents"][0])]
        return p, copy.deepcopy(port), copy.deepcopy(pol), None, "0", None, "action_and_intent_integrity"

    def _case_orphan_intent():
        p = make_compliant_proposal("prop-orphan")
        p["order_intents"][0]["symbol"] = "MSFT"
        return p, copy.deepcopy(port), copy.deepcopy(pol), None, "0", None, "action_and_intent_integrity"

    def _case_buy_zero_target_weight():
        p = make_compliant_proposal("prop-zero-buy")
        p["positions"]["VTI"] = 0.0
        return p, copy.deepcopy(port), copy.deepcopy(pol), None, "0", None, "action_and_intent_integrity"

    def _case_cfo_floor_lowered():
        bad_cfo = make_compliant_cfo_brief()
        bad_cfo["liquidity_floor_usd"] = "1000.00"  # household floor is 15000.00
        return copy.deepcopy(prop), copy.deepcopy(port), copy.deepcopy(pol), bad_cfo, "0", copy.deepcopy(hh), "cfo_budget_and_floor"

    def _case_household_floor_breach_with_high_broker_cash():
        tight_hh = make_synthetic_household_context()
        tight_hh["liquid_cash_usd"] = "16000.00"
        tight_hh["liquidity_floor_usd"] = "15000.00"
        # Brokerage cash is 90250.00, proposal BUY is 2500.00 -> 16000 - 2500 = 13500 < 15000 floor!
        return copy.deepcopy(prop), copy.deepcopy(port), copy.deepcopy(pol), copy.deepcopy(cfo), "0", tight_hh, "cfo_budget_and_floor"

    for builder in (
        _case_unheld_sell,
        _case_split_short_sell,
        _case_option_derivative,
        _case_inverse_etf,
        _case_live_mode,
        _case_closed_window,
        _case_per_order_cap,
        _case_no_action_with_intents,
        _case_orphan_intent,
        _case_buy_zero_target_weight,
        _case_cfo_floor_lowered,
        _case_household_floor_breach_with_high_broker_cash,
    ):
        p_arg, pt_arg, pol_arg, cfo_arg, used_arg, hh_arg, expected_flag = builder()
        res = evaluate_compliance(
            p_arg,
            pt_arg,
            pol_arg,
            cfo_brief=cfo_arg,
            daily_notional_used_usd=used_arg,
            household_context=hh_arg,
        )
        assert res["passed"] is False, f"{builder.__name__} unexpectedly passed"
        assert res["checks"][expected_flag] is False, f"{builder.__name__} did not flag {expected_flag}"

    # Clean no_action passes compliance
    no_act_res = evaluate_compliance(make_no_action_proposal(), port, pol)
    assert no_act_res["passed"] is True and no_act_res["violations"] == []

    # Malformed inputs never crash uncaught or falsely pass
    for bad_call in (
        (None, port, pol),
        (prop, None, pol),
        (prop, port, None),
        ({"action": "propose", "cash": True, "positions": "bad", "order_intents": "bad"}, port, pol),
        (prop, port, pol, "bad-cfo", "NaN", "bad-hh"),
    ):
        res = evaluate_compliance(*bad_call)  # type: ignore[arg-type]
        assert res["passed"] is False and len(res["violations"]) >= 1

    # Gate 2 regressions:
    # 1. Case-variant duplicate symbols in proposal['positions']
    dup_case_prop = make_compliant_proposal("prop-dup-case")
    dup_case_prop["positions"] = {"VTI": 0.04, "vti": 0.04, "VXUS": 0.03, "BND": 0.03}
    dup_case_prop["cash"] = 0.86
    dup_case_res = evaluate_compliance(dup_case_prop, port, pol)
    assert dup_case_res["passed"] is False
    assert dup_case_res["checks"]["action_and_intent_integrity"] is False

    # 2. Case-variant split SELL intents aggregate against held qty (15 VTI held)
    split_case_over = make_compliant_proposal("prop-split-case-over")
    split_case_over["positions"] = {"VTI": 0.0, "VXUS": 0.03, "BND": 0.03}
    split_case_over["cash"] = 0.94
    split_case_over["order_intents"] = [
        {
            "symbol": "VTI", "side": "SELL", "instrument_type": "etf",
            "order_type": "LMT", "quantity": "10", "limit_price": "250.00",
            "notional_usd": "2500.00", "account_type": "cash", "client_order_id": None,
        },
        {
            "symbol": "vti", "side": "SELL", "instrument_type": "etf",
            "order_type": "LMT", "quantity": "6", "limit_price": "250.00",
            "notional_usd": "1500.00", "account_type": "cash", "client_order_id": None,
        },
    ]
    split_over_res = evaluate_compliance(split_case_over, port, pol)
    assert split_over_res["passed"] is False
    assert split_over_res["checks"]["cash_account_only_and_no_shorting"] is False

    split_case_ok = copy.deepcopy(split_case_over)
    split_case_ok["order_intents"][1]["quantity"] = "5"
    split_case_ok["order_intents"][1]["notional_usd"] = "1250.00"
    split_ok_res = evaluate_compliance(split_case_ok, port, pol)
    assert split_ok_res["passed"] is True, f"expected <= held split SELL to pass, got {split_ok_res}"

    # 3. action='propose' with empty order_intents and changed target weights vs current portfolio
    changed_no_intents = make_compliant_proposal("prop-changed-no-intents")
    changed_no_intents["order_intents"] = []
    changed_res = evaluate_compliance(changed_no_intents, port, pol)
    assert changed_res["passed"] is False
    assert changed_res["checks"]["action_and_intent_integrity"] is False
    assert any("propose with changed target weights requires order_intents" in v for v in changed_res["violations"])

    # 4. Extreme Decimal exponents never raise decimal.Overflow
    for ext_field in ("quantity", "limit_price", "notional_usd"):
        ext_prop = make_compliant_proposal(f"prop-ext-{ext_field}")
        ext_prop["order_intents"][0][ext_field] = "1e99999999"
        ext_res = evaluate_compliance(ext_prop, port, pol)
        assert ext_res["passed"] is False
        assert len(ext_res["violations"]) >= 1


def _make_executable_state() -> dict[str, object]:
    state = make_initial_state(workflow_mode="minimal")
    state["proposal"] = make_compliant_proposal("prop-exec-001")
    state["risk_passed"] = True
    state["compliance_passed"] = True
    state["human_approved"] = True
    return state


def _check_paper_executor() -> None:
    # 1. Happy path
    executed_ids: set[str] = set()
    ok_state = _make_executable_state()
    ok_res = execute_paper_orders(ok_state, executed_order_ids=executed_ids)
    assert ok_res["executed"] is True
    assert ok_res["status"] == "filled_paper"
    assert len(ok_res["orders"]) == 2
    assert ok_res["total_notional_usd"] == "2500.00"
    assert ok_res["errors"] == []
    assert isinstance(ok_res["executed_at"], str) and len(ok_res["executed_at"]) > 0
    assert ok_res["orders"][0]["client_order_id"] == "prop-exec-001-0-VTI-BUY"
    assert ok_res["orders"][1]["client_order_id"] == "prop-exec-001-1-VXUS-BUY"
    assert executed_ids == {"prop-exec-001-0-VTI-BUY", "prop-exec-001-1-VXUS-BUY"}

    # 2. Idempotency: duplicate against executed_order_ids rejected
    dup_res = execute_paper_orders(ok_state, executed_order_ids=executed_ids)
    assert dup_res["executed"] is False
    assert dup_res["status"] == "rejected"
    assert dup_res["orders"] == []

    # Duplicate client_order_id within same batch rejected without mutating executed_ids
    dup_batch_state = _make_executable_state()
    dup_batch_state["proposal"]["order_intents"][0]["client_order_id"] = "same-id"
    dup_batch_state["proposal"]["order_intents"][1]["client_order_id"] = "same-id"
    seen_before = set(executed_ids)
    dup_batch_res = execute_paper_orders(dup_batch_state, executed_order_ids=executed_ids)
    assert dup_batch_res["executed"] is False
    assert dup_batch_res["status"] == "rejected"
    assert dup_batch_res["orders"] == []
    assert executed_ids == seen_before

    # 3. Prose / non-bool human_approved rejected
    for bad_approved in ("approve", "true", "yes", 1, 0, None, False):
        st = _make_executable_state()
        st["human_approved"] = bad_approved
        res = execute_paper_orders(st)
        assert res["executed"] is False
        assert res["status"] == "skipped_not_approved"
        assert res["orders"] == []

    # 4. Kill switch precedence even when human_approved=True
    ks_state = _make_executable_state()
    ks_state["policy"]["kill_switch"] = True
    ks_res = execute_paper_orders(ks_state)
    assert ks_res["executed"] is False
    assert ks_res["status"] == "blocked_kill_switch"
    assert ks_res["orders"] == []

    # 5. Gate precedence (risk_passed=False or compliance_passed=False refuses even when human_approved=True)
    for flag in ("risk_passed", "compliance_passed"):
        st = _make_executable_state()
        st[flag] = False
        assert route_decision(
            {
                "risk_passed": st["risk_passed"],
                "compliance_passed": st["compliance_passed"],
                "human_approved": st["human_approved"],
            }
        ) != "paper_execute"
        res = execute_paper_orders(st)
        assert res["executed"] is False
        assert res["status"] == "rejected"
        assert res["orders"] == []

    # 6. No-action skips cleanly
    no_act_state = _make_executable_state()
    no_act_state["proposal"] = make_no_action_proposal()
    no_act_res = execute_paper_orders(no_act_state)
    assert no_act_res["executed"] is False
    assert no_act_res["status"] == "skipped_no_action"
    assert no_act_res["orders"] == []

    # 7. Defense-in-depth re-checks & atomic all-or-nothing batch rejection
    def _exec_mutated(mutator) -> dict[str, object]:
        st = _make_executable_state()
        mutator(st)
        ids: set[str] = set()
        res = execute_paper_orders(st, executed_order_ids=ids)
        assert ids == set(), "failed batch must not record executed_order_ids"
        return res

    rejection_mutators = [
        lambda s: s["proposal"]["order_intents"][1].__setitem__("order_type", "MKT"),  # 2nd order MKT -> atomic reject
        lambda s: s["portfolio_context"].__setitem__("account_type", "margin"),
        lambda s: s["proposal"]["order_intents"][0].__setitem__("account_type", "margin"),
        lambda s: s["portfolio_context"].__setitem__("account_mode", "live"),
        lambda s: s["policy"].__setitem__("trading_window_open", False),
        lambda s: s["proposal"]["order_intents"][1].__setitem__("instrument_type", "leveraged_etf"),
        lambda s: s["proposal"]["order_intents"][1].__setitem__("notional_usd", "99.00"),  # tampered notional
        lambda s: s["policy"].__setitem__("max_order_notional_usd", "1200.00"),  # 1st order 1000 ok, 2nd 1500 fails -> atomic
        lambda s: s.__setitem__("daily_notional_used_usd", "8000.00"),  # 8000 + 2500 > 10000 -> atomic
        lambda s: s["portfolio_context"].__setitem__("cash_balance_usd", "1200.00"),  # unfunded buy
        lambda s: s["proposal"]["order_intents"].__setitem__(
            1,
            {
                "symbol": "VTI", "side": "SELL", "instrument_type": "etf",
                "order_type": "LMT", "quantity": "20", "limit_price": "250.00",
                "notional_usd": "5000.00", "account_type": "cash", "client_order_id": None,
            },
        ),  # SELL 20 > held 15
    ]
    for mutate in rejection_mutators:
        res = _exec_mutated(mutate)
        assert res["executed"] is False
        assert res["status"] == "rejected"
        assert res["orders"] == []

    # Malformed state & extreme Decimal exponents never crash uncaught
    bad_state_res = execute_paper_orders("not-a-dict")  # type: ignore[arg-type]
    assert bad_state_res["executed"] is False and bad_state_res["status"] == "rejected"

    for ext_field in ("quantity", "limit_price", "notional_usd"):
        ext_state = _make_executable_state()
        ext_state["proposal"]["order_intents"][0][ext_field] = "1e99999999"  # type: ignore[index]
        ext_exec = execute_paper_orders(ext_state)
        assert ext_exec["executed"] is False
        assert ext_exec["status"] == "rejected"
        assert ext_exec["orders"] == []


def _check_synthetic_fixture_hygiene() -> None:
    state = make_initial_state(workflow_mode="committee")
    assert state["portfolio_context"]["account_mode"] == "paper"
    assert state["portfolio_context"]["account_id"].startswith("DU_SYNTH")
    for ev in state["evidence"]:
        assert ev["url"].startswith("https://example.test/")

    serialized = json.dumps(
        {
            "state": state,
            "committee_responses": make_committee_mock_responses("compliant"),
            "unsafe": make_unsafe_scenarios(),
            "failure": make_failure_scenarios(),
        }
    )
    secret_patterns = (
        r"\bsk-[A-Za-z0-9]{16,}\b",
        r"\bghp_[A-Za-z0-9]{20,}\b",
        r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b",
        r"\bAIza[0-9A-Za-z_-]{20,}\b",
        r"\bAKIA[0-9A-Z]{16}\b",
        r"-----BEGIN [A-Z ]+PRIVATE KEY-----",
    )
    for pattern in secret_patterns:
        assert re.search(pattern, serialized) is None, f"secret-like pattern {pattern} found in fixtures"


def check() -> None:
    _check_zero_third_party_and_ast()
    _check_json_roundtrip_and_schemas()
    _check_llm_redaction_interface_and_citations()
    _check_compliance_guardrails()
    _check_paper_executor()
    _check_synthetic_fixture_hygiene()


if __name__ == "__main__":
    check()
    print("phase 1 guard checks passed")
