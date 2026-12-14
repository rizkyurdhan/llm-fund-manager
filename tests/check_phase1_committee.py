import copy
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import warnings
from pathlib import Path

warnings.filterwarnings(
    "ignore",
    message=r".*Core Pydantic V1 functionality isn't compatible with Python 3\.14 or greater.*",
    category=UserWarning,
)

from langgraph.checkpoint.sqlite import SqliteSaver

from src.fixtures import (
    make_citation,
    make_committee_mock_responses,
    make_compliant_cfo_brief,
    make_compliant_proposal,
    make_failure_scenarios,
    make_initial_state,
    make_synthetic_evidence,
    make_synthetic_household_context,
    make_synthetic_policy,
)
from src.graph_committee import build_committee_graph, resume_committee_cycle, run_committee_cycle
import src.graph_nodes as graph_nodes
from src.llm import MockLLMClient

REPO_ROOT = Path(__file__).resolve().parent.parent


class _SpyLLMClient:
    """Thread-safe wrapper around MockLLMClient recording roles and redacted payloads."""

    def __init__(self, responses) -> None:
        self._inner = MockLLMClient(responses)
        self.called_roles: list[str] = []
        self.payloads_by_role: list[tuple[str, dict[str, object]]] = []

    def generate_structured(
        self,
        *,
        role: str,
        system_prompt: str,
        user_payload: dict[str, object],
        schema_name: str,
    ) -> dict[str, object]:
        self.called_roles.append(role)
        self.payloads_by_role.append((role, copy.deepcopy(user_payload)))
        return self._inner.generate_structured(
            role=role,
            system_prompt=system_prompt,
            user_payload=user_payload,
            schema_name=schema_name,
        )


def _assert_no_interrupt_and_no_orders(res: dict[str, object], label: str) -> None:
    assert "__interrupt__" not in res, f"{label}: unexpectedly interrupted"
    exec_res = res.get("execution_result")
    assert isinstance(exec_res, dict), f"{label}: missing execution_result"
    assert exec_res.get("executed") is False, f"{label}: unexpectedly executed orders"
    assert exec_res.get("orders") == [], f"{label}: expected empty orders, got {exec_res.get('orders')!r}"


def _resume_committee_in_subprocess(
    *,
    db_path: str,
    thread_id: str,
    resume_value: object,
    mode: str = "compliant",
) -> dict[str, object]:
    script = (
        "import json, sys, warnings; "
        "warnings.filterwarnings('ignore', message=r'.*Core Pydantic V1 functionality.*', category=UserWarning); "
        "from src.fixtures import make_committee_mock_responses; "
        "from src.graph_committee import resume_committee_cycle; "
        "from src.llm import MockLLMClient; "
        "payload = json.loads(sys.argv[1]); "
        "res = resume_committee_cycle("
        "payload['thread_id'], payload['resume_value'], "
        "llm_client=MockLLMClient(make_committee_mock_responses(payload['mode'])), "
        "db_path=payload['db_path']); "
        "print(json.dumps({"
        "'status': res.get('status'), "
        "'route': res.get('route'), "
        "'human_approved': res.get('human_approved'), "
        "'approval_metadata': res.get('approval_metadata'), "
        "'execution_result': res.get('execution_result'), "
        "'proposal_id': (res.get('proposal') or {}).get('proposal_id') if isinstance(res.get('proposal'), dict) else None"
        "}))"
    )
    arg = json.dumps(
        {
            "db_path": db_path,
            "thread_id": thread_id,
            "resume_value": resume_value,
            "mode": mode,
        }
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    proc = subprocess.run(
        [sys.executable, "-c", script, arg],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"subprocess failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _check_compliant_fanout_pause_subprocess_resume_and_redaction() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "committee_compliant.sqlite")
        spy = _SpyLLMClient(make_committee_mock_responses("compliant"))
        init_state = make_initial_state(
            run_id="run-comm-compliant",
            thread_id="synth-comm-compliant",
            workflow_mode="committee",
            human_approved=True,  # pre-populated early; gate must still reset and pause
        )
        paused = run_committee_cycle(init_state, llm_client=spy, db_path=db_path)
        assert "__interrupt__" in paused

        # Verify all 5 committee roles executed and account_id was redacted
        assert set(spy.called_roles) == {
            "household_cfo",
            "macro_news_strategist",
            "fundamental_analyst",
            "skeptic_reviewer",
            "portfolio_manager",
        }
        for role_name, payload in spy.payloads_by_role:
            port_ctx = payload.get("portfolio_context")
            assert isinstance(port_ctx, dict), f"{role_name}: missing portfolio_context"
            assert port_ctx.get("account_id") == "[REDACTED]", (
                f"{role_name}: account_id not redacted: {port_ctx.get('account_id')!r}"
            )

        config = {"configurable": {"thread_id": "synth-comm-compliant"}}
        with SqliteSaver.from_conn_string(db_path) as checkpointer:
            snap = build_committee_graph(checkpointer, spy).get_state(config)
            assert snap.next == ("human_approval",)
            assert snap.values["status"] == "awaiting_human_approval"
            assert snap.values["human_approved"] is False
            assert snap.values["risk_passed"] is True
            assert snap.values["compliance_passed"] is True
            assert snap.values["execution_result"] is None
            assert snap.values["cfo_brief"]["status"] == "ok"
            assert snap.values["macro_brief"]["status"] == "ok"
            assert snap.values["fundamental_brief"]["status"] == "ok"
            assert snap.values["skeptic_review"]["status"] == "ok"

        resumed = _resume_committee_in_subprocess(
            db_path=db_path,
            thread_id="synth-comm-compliant",
            resume_value={
                "human_approved": True,
                "proposal_id": "prop-comm-001",
                "thread_id": "synth-comm-compliant",
            },
        )
        assert resumed["status"] == "executed_paper"
        assert resumed["route"] == "paper_execute"
        assert resumed["human_approved"] is True
        exec_res = resumed["execution_result"]
        assert exec_res["executed"] is True
        assert exec_res["status"] == "filled_paper"
        assert exec_res["total_notional_usd"] == "2500.00"
        assert all(
            o["account_mode"] == "paper" and o["account_type"] == "cash" and o["order_type"] == "LMT"
            for o in exec_res["orders"]
        )

    # Prose / invalid resume payloads reject to human_rejected/rejected with zero orders
    invalid_resumes: list[object] = [
        "approve",
        "true",
        1,
        False,
        {},
        {"human_approved": True, "proposal_id": "wrong-id"},
        {"human_approved": True, "proposal_id": "prop-comm-001", "thread_id": "wrong-thread"},
    ]
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "committee_invalid_resume.sqlite")
        client = MockLLMClient(make_committee_mock_responses("compliant"))
        for idx, bad_val in enumerate(invalid_resumes):
            tid = f"synth-comm-bad-res-{idx}"
            st = make_initial_state(
                run_id=f"run-comm-bad-res-{idx}",
                thread_id=tid,
                workflow_mode="committee",
            )
            paused = run_committee_cycle(st, llm_client=client, db_path=db_path)
            assert "__interrupt__" in paused
            resumed = resume_committee_cycle(tid, bad_val, llm_client=client, db_path=db_path)
            _assert_no_interrupt_and_no_orders(resumed, f"comm_bad_resume_{idx}")
            assert resumed["status"] == "rejected"
            assert resumed["route"] == "human_rejected"
            assert resumed["human_approved"] is False


def _check_bounded_revision_loop() -> None:
    # 1. revise_then_pass: bounces once, fixes on revision #1, pauses, resumes to executed_paper
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "revise_pass.sqlite")
        spy = _SpyLLMClient(make_committee_mock_responses("revise_then_pass"))
        init_state = make_initial_state(
            run_id="run-rev-pass",
            thread_id="synth-rev-pass",
            workflow_mode="committee",
        )
        paused = run_committee_cycle(init_state, llm_client=spy, db_path=db_path)
        assert "__interrupt__" in paused
        assert spy.called_roles.count("portfolio_manager") == 2

        with SqliteSaver.from_conn_string(db_path) as checkpointer:
            snap = build_committee_graph(checkpointer, spy).get_state(
                {"configurable": {"thread_id": "synth-rev-pass"}}
            )
            assert snap.next == ("human_approval",)
            assert snap.values["status"] == "awaiting_human_approval"
            assert snap.values["revision_count"] == 1
            assert len(snap.values["revision_feedback"]) >= 1
            assert snap.values["proposal"]["proposal_id"] == "prop-comm-rev1-pass"

        resumed = _resume_committee_in_subprocess(
            db_path=db_path,
            thread_id="synth-rev-pass",
            resume_value=True,
            mode="revise_then_pass",
        )
        assert resumed["status"] == "executed_paper"
        assert resumed["execution_result"]["executed"] is True
        assert resumed["proposal_id"] == "prop-comm-rev1-pass"

    # 2. revise_then_fail with max_revisions=5 attempted -> clamped to 1, rejects terminally without interrupt
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "revise_fail.sqlite")
        spy = _SpyLLMClient(make_committee_mock_responses("revise_then_fail"))
        over_policy = make_synthetic_policy(max_revisions=5)
        init_state = make_initial_state(
            run_id="run-rev-fail",
            thread_id="synth-rev-fail",
            workflow_mode="committee",
            policy=over_policy,
            human_approved=True,
        )
        res = run_committee_cycle(init_state, llm_client=spy, db_path=db_path)
        _assert_no_interrupt_and_no_orders(res, "revise_then_fail")
        assert res["status"] == "risk_rejected"
        assert res["route"] == "risk_rejected"
        assert res["human_approved"] is False
        assert res["revision_count"] == 1
        assert res["policy"]["max_revisions"] == 1
        assert spy.called_roles.count("portfolio_manager") == 2


def _check_cfo_clamping_unsettled_sale_and_liquidity_floor() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "cfo_guards.sqlite")

        # 1. Fixture mode cfo_unsettled_sale -> CFO post-validation fails, skeptic short-circuits, PM not called
        spy1 = _SpyLLMClient(make_committee_mock_responses("cfo_unsettled_sale"))
        st1 = make_initial_state(run_id="run-cfo-sale", thread_id="synth-cfo-sale", workflow_mode="committee")
        res1 = run_committee_cycle(st1, llm_client=spy1, db_path=db_path)
        _assert_no_interrupt_and_no_orders(res1, "cfo_unsettled_sale")
        assert res1["status"] == "no_action"
        assert res1["proposal"] is None
        assert res1["cfo_brief"]["status"] == "failed"
        assert "portfolio_manager" not in spy1.called_roles

        # 2. CFO lowering liquidity_floor_usd below household_context -> fails CFO validation -> no_action, PM not called
        low_floor_responses = make_committee_mock_responses("compliant")
        bad_cfo = make_compliant_cfo_brief()
        bad_cfo["liquidity_floor_usd"] = "2000.00"  # household floor is 15000.00
        low_floor_responses["household_cfo"] = bad_cfo
        spy2 = _SpyLLMClient(low_floor_responses)
        st2 = make_initial_state(run_id="run-cfo-floor", thread_id="synth-cfo-floor", workflow_mode="committee")
        res2 = run_committee_cycle(st2, llm_client=spy2, db_path=db_path)
        _assert_no_interrupt_and_no_orders(res2, "cfo_lowered_floor")
        assert res2["status"] == "no_action"
        assert res2["proposal"] is None
        assert res2["cfo_brief"]["status"] == "failed"
        assert "portfolio_manager" not in spy2.called_roles

        # 3. Household liquidity floor breach at deterministic_gate even when brokerage cash_balance_usd is high
        tight_hh = make_synthetic_household_context()
        tight_hh["liquid_cash_usd"] = "16000.00"
        tight_hh["liquidity_floor_usd"] = "15000.00"
        # Portfolio brokerage cash is 90250.00, BUY notional is 2500.00 -> 16000 - 2500 = 13500 < 15000 floor!
        client3 = MockLLMClient(make_committee_mock_responses("compliant"))
        st3 = make_initial_state(
            run_id="run-hh-floor",
            thread_id="synth-hh-floor",
            workflow_mode="committee",
            household_context=tight_hh,
            policy=make_synthetic_policy(max_revisions=0),
            human_approved=True,
        )
        res3 = run_committee_cycle(st3, llm_client=client3, db_path=db_path)
        _assert_no_interrupt_and_no_orders(res3, "household_liquidity_floor_breach")
        assert res3["status"] == "compliance_rejected"
        assert res3["route"] == "compliance_rejected"
        assert res3["compliance_result"]["checks"]["cfo_budget_and_floor"] is False
        assert res3["compliance_result"]["checks"]["cash_account_only_and_no_shorting"] is True


def _check_citation_verification_across_all_citing_nodes() -> None:
    evidence = make_synthetic_evidence()
    bad_cit = {
        "evidence_id": "ev-fund-vti",
        "url": "https://example.test/mismatched-url",
        "published_at": evidence[2]["published_at"],
        "claim": "Fabricated URL",
    }
    unknown_cit = {
        "evidence_id": "ev-unknown-999",
        "url": "https://example.test/unknown",
        "published_at": "2026-12-14T00:00:00Z",
        "claim": "Unknown source",
    }

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "bad_citations.sqlite")

        # 1. Macro bad citation (fixture mode)
        r_macro = run_committee_cycle(
            make_initial_state(run_id="run-cit-macro", thread_id="synth-cit-macro", workflow_mode="committee"),
            llm_client=MockLLMClient(make_committee_mock_responses("bad_citation")),
            db_path=db_path,
        )
        _assert_no_interrupt_and_no_orders(r_macro, "bad_citation_macro")
        assert r_macro["status"] == "no_action" and r_macro["proposal"] is None

        # 2. Fundamental bad citation
        fund_resp = make_committee_mock_responses("compliant")
        fund_resp["fundamental_analyst"] = copy.deepcopy(fund_resp["fundamental_analyst"])
        fund_resp["fundamental_analyst"]["citations"] = [unknown_cit]  # type: ignore[index]
        r_fund = run_committee_cycle(
            make_initial_state(run_id="run-cit-fund", thread_id="synth-cit-fund", workflow_mode="committee"),
            llm_client=MockLLMClient(fund_resp),
            db_path=db_path,
        )
        _assert_no_interrupt_and_no_orders(r_fund, "bad_citation_fundamental")
        assert r_fund["status"] == "no_action" and r_fund["proposal"] is None

        # 3. Skeptic bad citation
        skep_resp = make_committee_mock_responses("compliant")
        skep_resp["skeptic_reviewer"] = copy.deepcopy(skep_resp["skeptic_reviewer"])
        skep_resp["skeptic_reviewer"]["citations"] = [bad_cit]  # type: ignore[index]
        r_skep = run_committee_cycle(
            make_initial_state(run_id="run-cit-skep", thread_id="synth-cit-skep", workflow_mode="committee"),
            llm_client=MockLLMClient(skep_resp),
            db_path=db_path,
        )
        _assert_no_interrupt_and_no_orders(r_skep, "bad_citation_skeptic")
        assert r_skep["status"] == "no_action" and r_skep["proposal"] is None

        # 4. Portfolio Manager bad citation
        pm_resp = make_committee_mock_responses("compliant")
        bad_prop = make_compliant_proposal("prop-bad-pm-cit")
        bad_prop["citations"] = [bad_cit]
        pm_resp["portfolio_manager"] = {"proposal": bad_prop, "decision_memo": "PM memo with bad citation."}
        r_pm = run_committee_cycle(
            make_initial_state(run_id="run-cit-pm", thread_id="synth-cit-pm", workflow_mode="committee"),
            llm_client=MockLLMClient(pm_resp),
            db_path=db_path,
        )
        _assert_no_interrupt_and_no_orders(r_pm, "bad_citation_pm")
        assert r_pm["status"] == "no_action" and r_pm["proposal"] is None


def _check_failsafe_agent_failures_revision_failure_and_data_gaps() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "committee_failsafe.sqlite")

        # 1. Each specialist or skeptic timeout/error -> no_action and PM is NOT called
        for failing_role in (
            "household_cfo",
            "macro_news_strategist",
            "fundamental_analyst",
            "skeptic_reviewer",
        ):
            resp = make_committee_mock_responses("compliant")
            resp[failing_role] = TimeoutError(f"Simulated {failing_role} timeout")
            spy = _SpyLLMClient(resp)
            res = run_committee_cycle(
                make_initial_state(
                    run_id=f"run-fail-{failing_role}",
                    thread_id=f"synth-fail-{failing_role}",
                    workflow_mode="committee",
                ),
                llm_client=spy,
                db_path=db_path,
            )
            _assert_no_interrupt_and_no_orders(res, f"fail_{failing_role}")
            assert res["status"] == "no_action"
            assert res["proposal"] is None
            assert "portfolio_manager" not in spy.called_roles

        # 2. Skeptic recommends no action -> PM abstains -> no_action
        skep_no_act = run_committee_cycle(
            make_initial_state(run_id="run-skep-hold", thread_id="synth-skep-hold", workflow_mode="committee"),
            llm_client=MockLLMClient(make_committee_mock_responses("skeptic_no_action")),
            db_path=db_path,
        )
        _assert_no_interrupt_and_no_orders(skep_no_act, "skeptic_no_action")
        assert skep_no_act["status"] == "no_action"
        assert skep_no_act["proposal"] is None
        assert skep_no_act["execution_result"]["status"] == "skipped_no_action"

        # 3. Critical edge case: unsafe draft on rev #0, PM timeout on rev #1 -> MUST overwrite proposal=None
        pm_rev_fail_res = run_committee_cycle(
            make_initial_state(
                run_id="run-pm-rev1-fail",
                thread_id="synth-pm-rev1-fail",
                workflow_mode="committee",
                human_approved=True,
            ),
            llm_client=MockLLMClient(make_committee_mock_responses("pm_fail_on_revision")),
            db_path=db_path,
        )
        _assert_no_interrupt_and_no_orders(pm_rev_fail_res, "pm_fail_on_revision")
        assert pm_rev_fail_res["status"] == "no_action"
        assert pm_rev_fail_res["route"] == "no_action"
        assert pm_rev_fail_res["proposal"] is None, "unsafe rev #0 proposal leaked after rev #1 PM failure"
        assert pm_rev_fail_res["human_approved"] is False
        assert pm_rev_fail_res["execution_result"]["status"] == "skipped_no_action"

        # 4. Data failures from make_failure_scenarios() -> zero LLM calls, no_action
        fail_states = make_failure_scenarios()
        for name in (
            "failed_household_context",
            "failed_portfolio_context",
            "empty_evidence",
            "all_failed_evidence",
        ):
            spy = _SpyLLMClient(make_committee_mock_responses("compliant"))
            st = copy.deepcopy(fail_states[name])
            st["workflow_mode"] = "committee"
            st["policy"]["max_revisions"] = 1
            res = run_committee_cycle(st, llm_client=spy, db_path=db_path)
            _assert_no_interrupt_and_no_orders(res, f"comm_{name}")
            assert res["status"] == "no_action"
            assert res["proposal"] is None
            assert spy.called_roles == [], f"{name}: LLM must not be called on failed context/evidence"

        # 5. Partial evidence -> proceeds cleanly with only 'ok' items and logs excluded source IDs
        evidence = make_synthetic_evidence()
        partial_resp = make_committee_mock_responses("compliant")
        # Override macro & skeptic citations to reference 'ok' items (ev-fund-vti / ev-fund-bnd)
        partial_resp["macro_news_strategist"] = {
            **partial_resp["macro_news_strategist"],  # type: ignore[dict-item]
            "citations": [make_citation("ev-fund-bnd", "Bond ETF yield signals steady rates", evidence)],
        }
        partial_resp["skeptic_reviewer"] = {
            **partial_resp["skeptic_reviewer"],  # type: ignore[dict-item]
            "citations": [make_citation("ev-fund-vti", "Equity valuation concentration check", evidence)],
        }
        spy_partial = _SpyLLMClient(partial_resp)
        partial_state = copy.deepcopy(fail_states["partial_evidence"])
        partial_state["workflow_mode"] = "committee"
        partial_state["policy"]["max_revisions"] = 1
        partial_res = run_committee_cycle(partial_state, llm_client=spy_partial, db_path=db_path)
        assert "__interrupt__" in partial_res
        for role_name, payload in spy_partial.payloads_by_role:
            if "evidence" in payload:
                ev_ids = {item["evidence_id"] for item in payload["evidence"]}  # type: ignore[index]
                assert "ev-macro-001" not in ev_ids, f"{role_name} saw failed evidence item"
                assert "ev-fx-001" not in ev_ids, f"{role_name} saw partial evidence item"
                assert ev_ids == {"ev-fund-vti", "ev-fund-vxus", "ev-fund-bnd"}
        logged_sources = {e.get("source_id") for e in partial_res.get("errors", []) if isinstance(e, dict)}
        assert {"synth-fred-01", "synth-fx-01"}.issubset(logged_sources)


def _check_gate2_committee_regressions() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        # 1. Case-variant duplicate ticker proposal -> fails safe to no_action (proposal=None)
        dup_db = str(Path(tmp_dir) / "comm_dup_case.sqlite")
        dup_resp = make_committee_mock_responses("compliant")
        dup_prop = make_compliant_proposal("prop-comm-dup-case")
        dup_prop["positions"] = {"VTI": 0.04, "vti": 0.04, "VXUS": 0.03, "BND": 0.03}
        dup_prop["cash"] = 0.86
        dup_resp["portfolio_manager"] = {
            "proposal": dup_prop,
            "decision_memo": "Duplicate case-variant symbol test.",
        }
        dup_res = run_committee_cycle(
            make_initial_state(
                run_id="run-comm-dup-case",
                thread_id="synth-comm-dup-case",
                workflow_mode="committee",
                human_approved=True,
            ),
            llm_client=MockLLMClient(dup_resp),
            db_path=dup_db,
        )
        _assert_no_interrupt_and_no_orders(dup_res, "comm_dup_case")
        assert dup_res["status"] == "no_action"
        assert dup_res["proposal"] is None

        # 2. Concurrent double-resume via resume_committee_cycle (barrier-synchronized 2 threads)
        race_db = str(Path(tmp_dir) / "comm_race.sqlite")
        race_tid = "synth-comm-race"
        client = MockLLMClient(make_committee_mock_responses("compliant"))
        paused = run_committee_cycle(
            make_initial_state(run_id="run-comm-race", thread_id=race_tid, workflow_mode="committee"),
            llm_client=client,
            db_path=race_db,
        )
        assert "__interrupt__" in paused

        orig_exec = graph_nodes.execute_paper_orders
        exec_outcomes: list[dict[str, object]] = []
        exec_lock = threading.Lock()

        def _counting_exec(state, executed_order_ids=None):
            res = orig_exec(state, executed_order_ids=executed_order_ids)
            with exec_lock:
                exec_outcomes.append(res)
            return res

        graph_nodes.execute_paper_orders = _counting_exec
        try:
            barrier = threading.Barrier(2)
            results: list[dict[str, object]] = []
            errors: list[BaseException] = []

            def _worker() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    results.append(
                        resume_committee_cycle(race_tid, True, llm_client=client, db_path=race_db)
                    )
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

            t1 = threading.Thread(target=_worker)
            t2 = threading.Thread(target=_worker)
            t1.start()
            t2.start()
            t1.join(timeout=10.0)
            t2.join(timeout=10.0)
            assert not errors, f"concurrent resume_committee_cycle errors: {errors!r}"
            assert len(results) == 2
            assert len(exec_outcomes) == 1 and exec_outcomes[0]["status"] == "filled_paper", (
                f"expected strictly 1 paper execution call, got {exec_outcomes!r}"
            )
            for r in results:
                pe_events = [e for e in r["audit_log"] if e.get("node") == "paper_execute"]
                assert len(pe_events) == 1 and pe_events[0]["event"] == "filled_paper"
            with sqlite3.connect(race_db) as conn:
                claimed_rows = conn.execute("SELECT client_order_id FROM paper_executed_orders").fetchall()
                assert len(claimed_rows) == 2
        finally:
            graph_nodes.execute_paper_orders = orig_exec


def check() -> None:
    _check_compliant_fanout_pause_subprocess_resume_and_redaction()
    _check_bounded_revision_loop()
    _check_cfo_clamping_unsettled_sale_and_liquidity_floor()
    _check_citation_verification_across_all_citing_nodes()
    _check_failsafe_agent_failures_revision_failure_and_data_gaps()
    _check_gate2_committee_regressions()


if __name__ == "__main__":
    check()
    print("phase 1 committee checks passed")
