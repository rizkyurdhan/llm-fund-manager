import ast
from pathlib import Path

from src.controls import check_risk_limits, route_decision, validate_proposal


def _assert_value_error(fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError(f"expected ValueError from {fn.__name__}({args!r}, {kwargs!r})")


def _check_import_free() -> None:
    controls_path = Path(__file__).resolve().parent.parent / "src" / "controls.py"
    tree = ast.parse(controls_path.read_text(encoding="utf-8"))
    imports = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    assert not imports, f"src/controls.py must be import-free, found {imports!r}"


def _check_validate_proposal() -> None:
    boundary = {"cash": 0.9, "positions": {"AAPL": 0.05, "MSFT": 0.05}}
    res = validate_proposal(boundary)
    assert res == {
        "ok": True,
        "errors": [],
        "positions": {"AAPL": 0.05, "MSFT": 0.05},
    }

    twenty_positions = {f"SYM{i:02d}": 0.05 for i in range(20)}
    full_book = validate_proposal({"cash": 0.0, "positions": twenty_positions})
    assert full_book["ok"] is True
    assert full_book["errors"] == []
    assert len(full_book["positions"]) == 20

    # Audit regression: two 0.5 weights violate the 0.05 default but pass explicit 0.5.
    concentrated = {"cash": 0.0, "positions": {"AAPL": 0.5, "MSFT": 0.5}}
    default_res = validate_proposal(concentrated)
    assert default_res["ok"] is False
    assert len(default_res["errors"]) == 2
    assert any("AAPL" in err for err in default_res["errors"])
    assert any("MSFT" in err for err in default_res["errors"])

    explicit_res = validate_proposal(concentrated, max_position=0.5)
    assert explicit_res["ok"] is True
    assert explicit_res["errors"] == []

    empty_res = validate_proposal({"cash": 1.0, "positions": {}})
    assert empty_res == {"ok": True, "errors": [], "positions": {}}

    # Accumulate negative weight, multiple max_position breaches, and max_gross breach.
    multi_breach = {
        "cash": 0.0,
        "positions": {"NEG": -0.02, "BIG1": 0.6, "BIG2": 0.6},
    }
    multi_res = validate_proposal(multi_breach)
    assert multi_res["ok"] is False
    assert len(multi_res["errors"]) == 4
    assert any("NEG" in err for err in multi_res["errors"])
    assert any("BIG1" in err for err in multi_res["errors"])
    assert any("BIG2" in err for err in multi_res["errors"])
    assert any("gross" in err.lower() for err in multi_res["errors"])

    # Fresh copy, int->float normalization, key trimming, -0.0 normalization, non-mutation.
    original_positions = {" AAPL ": 0, "MSFT": -0.0}
    proposal = {"cash": 1, "positions": original_positions}
    copy_res = validate_proposal(proposal, max_position=1.0, max_gross=2.0)
    assert copy_res["ok"] is True
    assert copy_res["positions"] == {"AAPL": 0.0, "MSFT": 0.0}
    assert isinstance(copy_res["positions"]["AAPL"], float)
    assert str(copy_res["positions"]["MSFT"]) == "0.0"
    assert copy_res["positions"] is not original_positions
    copy_res["positions"]["EXTRA"] = 0.5
    assert proposal == {"cash": 1, "positions": {" AAPL ": 0, "MSFT": -0.0}}

    # Malformed inputs raise ValueError.
    for bad_proposal in (
        None,
        [],
        "proposal",
        {"cash": 0.5},
        {"positions": {}},
        {"cash": True, "positions": {}},
        {"cash": "0.5", "positions": {}},
        {"cash": None, "positions": {}},
        {"cash": float("nan"), "positions": {}},
        {"cash": float("inf"), "positions": {}},
        {"cash": -0.01, "positions": {}},
        {"cash": 1.0, "positions": []},
        {"cash": 1.0, "positions": {"AAPL": True}},
        {"cash": 1.0, "positions": {"AAPL": "0.05"}},
        {"cash": 1.0, "positions": {"AAPL": None}},
        {"cash": 1.0, "positions": {"AAPL": float("nan")}},
        {"cash": 1.0, "positions": {"AAPL": float("-inf")}},
        {"cash": 1.0, "positions": {"": 0.01}},
        {"cash": 1.0, "positions": {"   ": 0.01}},
        {"cash": 1.0, "positions": {123: 0.01}},
        {"cash": 1.0, "positions": {"AAPL": 0.01, " AAPL ": 0.02}},
    ):
        _assert_value_error(validate_proposal, bad_proposal)

    for bad_limit in (-0.1, True, "0.05", float("nan"), float("inf")):
        _assert_value_error(validate_proposal, {"cash": 1.0, "positions": {}}, max_position=bad_limit)
        _assert_value_error(validate_proposal, {"cash": 1.0, "positions": {}}, max_gross=bad_limit)


def _check_risk_limits() -> None:
    portfolio = {"cash": 0.2, "positions": {"AAPL": 0.05, "MSFT": 0.05}}
    limits = {"max_position": 0.05, "max_gross": 0.5, "min_cash": 0.2}
    res = check_risk_limits(portfolio, limits)
    assert res["passed"] is True
    assert res["violations"] == []
    assert res["metrics"] == {
        "max_position": 0.05,
        "gross_exposure": 0.1,
        "cash": 0.2,
        "position_count": 2,
    }

    # Optional limits: empty or None limits do not trigger breaches.
    high_exposure = {"cash": 0.0, "positions": {"AAPL": 0.8, "MSFT": 0.6}}
    assert check_risk_limits(high_exposure, {})["passed"] is True
    assert (
        check_risk_limits(
            high_exposure,
            {"max_position": None, "max_gross": None, "min_cash": None},
        )["passed"]
        is True
    )
    single_limit_res = check_risk_limits(high_exposure, {"min_cash": 0.1})
    assert single_limit_res["passed"] is False
    assert len(single_limit_res["violations"]) == 1

    # Explicit negative cash is a violation, even with empty limits.
    neg_cash_res = check_risk_limits({"cash": -0.05, "positions": {"AAPL": 0.05}}, {})
    assert neg_cash_res["passed"] is False
    assert len(neg_cash_res["violations"]) == 1
    assert "cash" in neg_cash_res["violations"][0].lower()

    # Derived cash (1.0 - gross): >1.0 gross yields negative derived cash violation;
    # 20 x 0.05 derives 0.0 cleanly without a false negative-cash violation.
    over_gross = check_risk_limits({"positions": {"AAPL": 0.6, "MSFT": 0.6}}, {})
    assert over_gross["passed"] is False
    assert len(over_gross["violations"]) == 1
    assert over_gross["metrics"]["cash"] < 0

    twenty_positions = {f"SYM{i:02d}": 0.05 for i in range(20)}
    twenty_res = check_risk_limits(
        {"positions": twenty_positions},
        {"max_position": 0.05, "max_gross": 1.0, "min_cash": 0.0},
    )
    assert twenty_res["passed"] is True
    assert twenty_res["violations"] == []
    assert twenty_res["metrics"]["cash"] == 0.0
    assert twenty_res["metrics"]["position_count"] == 20

    # Accumulate all violations together.
    multi_viol = check_risk_limits(
        {"cash": -0.1, "positions": {"BIG1": 0.6, "BIG2": 0.5}},
        {"max_position": 0.2, "max_gross": 0.8, "min_cash": 0.1},
    )
    assert multi_viol["passed"] is False
    # Expect: negative cash + BIG1 + BIG2 + gross + min_cash = 5 violations.
    assert len(multi_viol["violations"]) == 5

    # Non-mutation and fresh returned structures.
    raw_portfolio = {"cash": 0.5, "positions": {" AAPL ": 0.1}}
    raw_limits = {"max_position": 0.2}
    copy_res = check_risk_limits(raw_portfolio, raw_limits)
    copy_res["violations"].append("mutated")
    copy_res["metrics"]["cash"] = 999.0
    assert raw_portfolio == {"cash": 0.5, "positions": {" AAPL ": 0.1}}
    assert raw_limits == {"max_position": 0.2}

    # Malformed inputs raise ValueError.
    for bad_portfolio in (
        None,
        [],
        {},
        {"cash": 1.0},
        {"positions": []},
        {"positions": {}},
        {"positions": {"AAPL": -0.01}},
        {"positions": {"AAPL": True}},
        {"positions": {"AAPL": "0.05"}},
        {"positions": {"AAPL": None}},
        {"positions": {"AAPL": float("nan")}},
        {"positions": {"AAPL": float("inf")}},
        {"positions": {"": 0.05}},
        {"positions": {123: 0.05}},
        {"positions": {"AAPL": 0.05, " AAPL ": 0.05}},
        {"cash": True, "positions": {"AAPL": 0.05}},
        {"cash": "0.1", "positions": {"AAPL": 0.05}},
        {"cash": None, "positions": {"AAPL": 0.05}},
        {"cash": float("nan"), "positions": {"AAPL": 0.05}},
        {"cash": float("-inf"), "positions": {"AAPL": 0.05}},
    ):
        _assert_value_error(check_risk_limits, bad_portfolio, {})

    valid_portfolio = {"cash": 0.5, "positions": {"AAPL": 0.05}}
    for bad_limits in (None, [], "limits"):
        _assert_value_error(check_risk_limits, valid_portfolio, bad_limits)
    for limit_key in ("max_position", "max_gross", "min_cash"):
        for bad_val in (-0.1, True, "0.1", float("nan"), float("inf")):
            _assert_value_error(check_risk_limits, valid_portfolio, {limit_key: bad_val})


def _check_route_decision() -> None:
    expected_table = {
        (False, False, False): "risk_rejected",
        (False, False, True): "risk_rejected",
        (False, True, False): "risk_rejected",
        (False, True, True): "risk_rejected",
        (True, False, False): "compliance_rejected",
        (True, False, True): "compliance_rejected",
        (True, True, False): "awaiting_human_approval",
        (True, True, True): "paper_execute",
    }
    for (risk_passed, compliance_passed, human_approved), expected in expected_table.items():
        state = {
            "risk_passed": risk_passed,
            "compliance_passed": compliance_passed,
            "human_approved": human_approved,
            "extra_note": "ignored",
        }
        snapshot = dict(state)
        assert route_decision(state) == expected
        assert state == snapshot

    for bad_state in (
        None,
        [],
        {},
        {"risk_passed": True, "compliance_passed": True},
        {"risk_passed": False, "compliance_passed": 1, "human_approved": True},
        {"risk_passed": False, "compliance_passed": True, "human_approved": "true"},
        {"risk_passed": False, "compliance_passed": True},
        {"risk_passed": 0, "compliance_passed": True, "human_approved": True},
        {"risk_passed": True, "compliance_passed": None, "human_approved": True},
    ):
        _assert_value_error(route_decision, bad_state)


def _check_end_to_end_chain() -> None:
    approved_proposal = {"cash": 0.9, "positions": {"VTI": 0.05, "VXUS": 0.05}}
    validated = validate_proposal(approved_proposal)
    assert validated["ok"] is True
    risk = check_risk_limits(
        {"cash": approved_proposal["cash"], "positions": validated["positions"]},
        {"max_position": 0.05, "max_gross": 1.0, "min_cash": 0.1},
    )
    assert risk["passed"] is True
    assert (
        route_decision(
            {
                "risk_passed": validated["ok"] and risk["passed"],
                "compliance_passed": True,
                "human_approved": True,
            }
        )
        == "paper_execute"
    )

    rejected_proposal = {"cash": 0.0, "positions": {"VTI": 0.5, "VXUS": 0.5}}
    bad_validated = validate_proposal(rejected_proposal)
    assert bad_validated["ok"] is False
    bad_risk = check_risk_limits(
        {"cash": rejected_proposal["cash"], "positions": bad_validated["positions"]},
        {"max_position": 0.05, "max_gross": 1.0, "min_cash": 0.1},
    )
    assert bad_risk["passed"] is False
    assert (
        route_decision(
            {
                "risk_passed": bad_validated["ok"] and bad_risk["passed"],
                "compliance_passed": True,
                "human_approved": True,
            }
        )
        == "risk_rejected"
    )


def check() -> None:
    _check_import_free()
    _check_validate_proposal()
    _check_risk_limits()
    _check_route_decision()
    _check_end_to_end_chain()


if __name__ == "__main__":
    check()
    print("paper trading controls checks passed")
