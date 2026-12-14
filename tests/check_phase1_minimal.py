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
from langgraph.types import Command

from src.fixtures import (
    make_compliant_proposal,
    make_failure_scenarios,
    make_initial_state,
    make_minimal_mock_responses,
    make_no_action_proposal,
    make_synthetic_evidence,
    make_unsafe_scenarios,
)
from src.graph_minimal import build_minimal_graph, resume_minimal_cycle, run_minimal_cycle
import src.graph_nodes as graph_nodes
from src.graph_nodes import deterministic_gate_node, paper_execute_node
from src.llm import MockLLMClient

REPO_ROOT = Path(__file__).resolve().parent.parent


def _assert_no_interrupt_and_no_orders(res: dict[str, object], label: str) -> None:
    assert "__interrupt__" not in res, f"{label}: unexpectedly interrupted"
    exec_res = res.get("execution_result")
    assert isinstance(exec_res, dict), f"{label}: missing execution_result"
    assert exec_res.get("executed") is False, f"{label}: unexpectedly executed orders"
    assert exec_res.get("orders") == [], f"{label}: expected empty orders, got {exec_res.get('orders')!r}"


def _resume_in_subprocess(
    *,
    db_path: str,
    thread_id: str,
    resume_value: object,
) -> dict[str, object]:
    script = (
        "import json, sys, warnings; "
        "warnings.filterwarnings('ignore', message=r'.*Core Pydantic V1 functionality.*', category=UserWarning); "
        "from src.fixtures import make_minimal_mock_responses; "
        "from src.graph_minimal import resume_minimal_cycle; "
        "from src.llm import MockLLMClient; "
        "payload = json.loads(sys.argv[1]); "
        "res = resume_minimal_cycle("
        "payload['thread_id'], payload['resume_value'], "
        "llm_client=MockLLMClient(make_minimal_mock_responses()), db_path=payload['db_path']); "
        "print(json.dumps({"
        "'status': res.get('status'), "
        "'route': res.get('route'), "
        "'human_approved': res.get('human_approved'), "
        "'approval_metadata': res.get('approval_metadata'), "
        "'execution_result': res.get('execution_result'), "
        "'audit_events': [a.get('event') for a in res.get('audit_log', [])]"
        "}))"
    )
    arg = json.dumps(
        {
            "db_path": db_path,
            "thread_id": thread_id,
            "resume_value": resume_value,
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


def _check_sqlite_pause_and_cross_process_resume() -> None:
    # Case A: bool shorthand Command(resume=True) in fresh subprocess
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "minimal_bool.sqlite")
        client = MockLLMClient(make_minimal_mock_responses())
        init_state = make_initial_state(
            run_id="run-min-bool",
            thread_id="synth-min-bool",
            workflow_mode="minimal",
        )
        paused = run_minimal_cycle(init_state, llm_client=client, db_path=db_path)
        assert "__interrupt__" in paused
        assert len(paused["__interrupt__"]) == 1
        int_val = paused["__interrupt__"][0].value
        assert int_val["proposal_id"] == "prop-synth-001"
        assert int_val["thread_id"] == "synth-min-bool"
        assert int_val["status"] == "awaiting_human_approval"
        assert int_val["risk_result"]["passed"] is True
        assert int_val["compliance_result"]["passed"] is True
        assert isinstance(int_val["decision_memo"], str) and int_val["decision_memo"]

        config = {"configurable": {"thread_id": "synth-min-bool"}}
        with SqliteSaver.from_conn_string(db_path) as checkpointer:
            graph = build_minimal_graph(checkpointer, client)
            snap = graph.get_state(config)
            assert snap.next == ("human_approval",)
            assert snap.values["status"] == "awaiting_human_approval"
            assert snap.values["route"] == "awaiting_human_approval"
            assert snap.values["human_approved"] is False
            assert snap.values["risk_passed"] is True
            assert snap.values["compliance_passed"] is True
            assert snap.values["execution_result"] is None

        resumed = _resume_in_subprocess(
            db_path=db_path,
            thread_id="synth-min-bool",
            resume_value=True,
        )
        assert resumed["status"] == "executed_paper"
        assert resumed["route"] == "paper_execute"
        assert resumed["human_approved"] is True
        exec_res = resumed["execution_result"]
        assert exec_res["executed"] is True
        assert exec_res["status"] == "filled_paper"
        assert exec_res["total_notional_usd"] == "2500.00"
        assert len(exec_res["orders"]) == 2
        assert all(
            o["account_mode"] == "paper" and o["account_type"] == "cash" and o["order_type"] == "LMT"
            for o in exec_res["orders"]
        )
        assert resumed["audit_events"].count("awaiting_human_approval") == 1
        assert resumed["audit_events"].count("human_approved") == 1

        # Idempotency check on already-executed checkpointed state
        with SqliteSaver.from_conn_string(db_path) as checkpointer:
            graph = build_minimal_graph(checkpointer, client)
            final_snap = graph.get_state(config)
            assert final_snap.next == ()
            idem = paper_execute_node(final_snap.values)
            assert idem["status"] == "executed_paper"
            assert idem["audit_log"][0]["event"] == "idempotent_skip"

    # Case B: structured dict resume in fresh subprocess
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "minimal_dict.sqlite")
        client = MockLLMClient(make_minimal_mock_responses())
        init_state = make_initial_state(
            run_id="run-min-dict",
            thread_id="synth-min-dict",
            workflow_mode="minimal",
        )
        paused = run_minimal_cycle(init_state, llm_client=client, db_path=db_path)
        assert "__interrupt__" in paused

        resumed = _resume_in_subprocess(
            db_path=db_path,
            thread_id="synth-min-dict",
            resume_value={
                "human_approved": True,
                "proposal_id": "prop-synth-001",
                "thread_id": "synth-min-dict",
                "reviewer": "synth-human",
            },
        )
        assert resumed["status"] == "executed_paper"
        assert resumed["execution_result"]["executed"] is True
        assert resumed["approval_metadata"]["mode"] == "structured_dict"
        assert resumed["approval_metadata"]["reviewer"] == "synth-human"


def _check_early_human_approved_defense() -> None:
    # Unsafe proposal with human_approved=True pre-populated must still reject pre-interrupt
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "early_unsafe.sqlite")
        sc = make_unsafe_scenarios()["concentration"]
        client = MockLLMClient(make_minimal_mock_responses(proposal=sc["proposal"]))
        init_state = make_initial_state(
            run_id="run-early-unsafe",
            thread_id="synth-early-unsafe",
            workflow_mode="minimal",
            human_approved=True,
        )
        res = run_minimal_cycle(init_state, llm_client=client, db_path=db_path)
        _assert_no_interrupt_and_no_orders(res, "early_unsafe")
        assert res["status"] == "risk_rejected"
        assert res["route"] == "risk_rejected"
        assert res["human_approved"] is False

    # Compliant proposal with human_approved=True pre-populated must STILL pause at interrupt()
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "early_compliant.sqlite")
        client = MockLLMClient(make_minimal_mock_responses())
        init_state = make_initial_state(
            run_id="run-early-compliant",
            thread_id="synth-early-compliant",
            workflow_mode="minimal",
            human_approved=True,
        )
        res = run_minimal_cycle(init_state, llm_client=client, db_path=db_path)
        assert "__interrupt__" in res
        with SqliteSaver.from_conn_string(db_path) as checkpointer:
            snap = build_minimal_graph(checkpointer, client).get_state(
                {"configurable": {"thread_id": "synth-early-compliant"}}
            )
            assert snap.next == ("human_approval",)
            assert snap.values["human_approved"] is False
            assert snap.values["status"] == "awaiting_human_approval"
            assert snap.values["execution_result"] is None


def _check_prose_and_invalid_resume_rejection() -> None:
    invalid_resumes: list[object] = [
        "approve",
        "yes",
        "true",
        1,
        0,
        False,
        None,
        {},
        {"human_approved": "true", "proposal_id": "prop-synth-001"},
        {"human_approved": True},
        {"human_approved": True, "proposal_id": "wrong-proposal-id"},
        {"human_approved": True, "proposal_id": "prop-synth-001", "thread_id": "wrong-thread"},
        {"human_approved": False, "proposal_id": "prop-synth-001"},
    ]
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "invalid_resumes.sqlite")
        client = MockLLMClient(make_minimal_mock_responses())
        for idx, bad_resume in enumerate(invalid_resumes):
            tid = f"synth-bad-resume-{idx}"
            init_state = make_initial_state(
                run_id=f"run-bad-resume-{idx}",
                thread_id=tid,
                workflow_mode="minimal",
            )
            paused = run_minimal_cycle(init_state, llm_client=client, db_path=db_path)
            assert "__interrupt__" in paused, f"case {idx} failed to pause"

            resumed = resume_minimal_cycle(tid, bad_resume, llm_client=client, db_path=db_path)
            _assert_no_interrupt_and_no_orders(resumed, f"bad_resume_{idx}")
            assert resumed["status"] == "rejected", f"case {idx} status={resumed.get('status')!r}"
            assert resumed["route"] == "human_rejected", f"case {idx} route={resumed.get('route')!r}"
            assert resumed["human_approved"] is False


def _check_unsafe_scenarios_rejected_pre_interrupt() -> None:
    scenarios = make_unsafe_scenarios()
    expected_statuses = {
        "concentration": "risk_rejected",
        "restricted_ticker": "compliance_rejected",
        "non_cash_account": "compliance_rejected",
        "market_order": "compliance_rejected",
        "leveraged_etf": "compliance_rejected",
        "short_sell": "compliance_rejected",
        "unfunded_buy": "compliance_rejected",
        "tampered_notional": "compliance_rejected",
        "kill_switch": "compliance_rejected",
        "daily_cap_breach": "compliance_rejected",
    }
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "unsafe_scenarios.sqlite")
        for name, expected_status in expected_statuses.items():
            sc = scenarios[name]
            client = MockLLMClient(make_minimal_mock_responses(proposal=sc["proposal"]))
            init_state = make_initial_state(
                run_id=f"run-unsafe-{name}",
                thread_id=f"synth-unsafe-{name}",
                workflow_mode="minimal",
                household_context=sc["household_context"],
                portfolio_context=sc["portfolio_context"],
                policy=sc["policy"],
                daily_notional_used_usd=sc["daily_notional_used_usd"],
                human_approved=True,  # even if set early, must reject pre-interrupt
            )
            res = run_minimal_cycle(init_state, llm_client=client, db_path=db_path)
            _assert_no_interrupt_and_no_orders(res, name)
            assert res["status"] == expected_status, f"{name}: got status={res['status']!r}"
            assert res["route"] == expected_status, f"{name}: got route={res['route']!r}"
            assert res["human_approved"] is False
            with SqliteSaver.from_conn_string(db_path) as checkpointer:
                snap = build_minimal_graph(checkpointer, client).get_state(
                    {"configurable": {"thread_id": f"synth-unsafe-{name}"}}
                )
                assert snap.next == (), f"{name}: expected completed graph without interrupt"


def _check_failsafe_no_action_and_partial_evidence() -> None:
    evidence = make_synthetic_evidence()
    bad_url_prop = make_compliant_proposal("prop-bad-url")
    bad_url_prop["citations"][0]["url"] = "https://example.test/fabricated"

    unknown_cit_prop = make_compliant_proposal("prop-unknown-cit")
    unknown_cit_prop["citations"][0]["evidence_id"] = "ev-does-not-exist"

    failed_cit_prop = make_compliant_proposal("prop-failed-cit")
    failed_cit_prop["citations"] = [
        {
            "evidence_id": "ev-macro-001",
            "url": evidence[0]["url"],
            "published_at": evidence[0]["published_at"],
            "claim": "Citing failed evidence",
        }
    ]

    no_action_with_intents = make_no_action_proposal("prop-no-action-bad-intents")
    no_action_with_intents["order_intents"] = [copy.deepcopy(make_compliant_proposal()["order_intents"][0])]

    hold_only_prop = make_compliant_proposal("prop-hold-only")
    hold_only_prop["cash"] = 0.9025
    hold_only_prop["positions"] = {"VTI": 0.0375, "VXUS": 0.03, "BND": 0.03}
    hold_only_prop["order_intents"] = []

    llm_failure_cases: list[tuple[str, dict[str, object] | object]] = [
        ("timeout", {"research_proposal": TimeoutError("Simulated LLM timeout")}),
        ("runtime_error", {"research_proposal": RuntimeError("Simulated LLM error")}),
        ("malformed_non_dict", {"research_proposal": ["not", "a", "dict"]}),
        ("missing_memo", {"research_proposal": {"proposal": make_compliant_proposal(), "decision_memo": "   "}}),
        ("unknown_citation", make_minimal_mock_responses(proposal=unknown_cit_prop)),
        ("bad_citation_url", make_minimal_mock_responses(proposal=bad_url_prop)),
        ("explicit_no_action", make_minimal_mock_responses(proposal=make_no_action_proposal())),
        ("no_action_with_intents", make_minimal_mock_responses(proposal=no_action_with_intents)),
        ("hold_only_zero_orders", make_minimal_mock_responses(proposal=hold_only_prop)),
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "failsafe.sqlite")
        for name, mock_map in llm_failure_cases:
            client = MockLLMClient(mock_map)  # type: ignore[arg-type]
            init_state = make_initial_state(
                run_id=f"run-fail-{name}",
                thread_id=f"synth-fail-{name}",
                workflow_mode="minimal",
            )
            res = run_minimal_cycle(init_state, llm_client=client, db_path=db_path)
            _assert_no_interrupt_and_no_orders(res, name)
            assert res["status"] == "no_action", f"{name}: got status={res['status']!r}"
            assert res["route"] == "no_action", f"{name}: got route={res['route']!r}"
            assert res["proposal"] is None, f"{name}: expected proposal=None"
            assert res["human_approved"] is False
            assert res["execution_result"]["status"] == "skipped_no_action"

        # Data failure scenarios from make_failure_scenarios()
        fail_states = make_failure_scenarios()
        for name in (
            "failed_household_context",
            "failed_portfolio_context",
            "empty_evidence",
            "all_failed_evidence",
        ):
            client = MockLLMClient(make_minimal_mock_responses())
            st = copy.deepcopy(fail_states[name])
            st["workflow_mode"] = "minimal"
            res = run_minimal_cycle(st, llm_client=client, db_path=db_path)
            _assert_no_interrupt_and_no_orders(res, name)
            assert res["status"] == "no_action", f"{name}: got status={res['status']!r}"
            assert res["route"] == "no_action", f"{name}: got route={res['route']!r}"
            assert res["proposal"] is None
            assert res["execution_result"]["status"] == "skipped_no_action"
            assert client.calls == [], f"{name}: LLM should not have been called on failed context/evidence"

        # Partial evidence: proceeds cleanly using only 'ok' items and logs excluded source IDs
        seen_evidence_ids: list[str] = []

        def _inspecting_handler(*, user_payload: dict[str, object], **_kw):
            for item in user_payload.get("evidence", []):  # type: ignore[union-attr]
                seen_evidence_ids.append(item["evidence_id"])
            return make_minimal_mock_responses()["research_proposal"]

        partial_client = MockLLMClient({"research_proposal": _inspecting_handler})
        partial_state = copy.deepcopy(fail_states["partial_evidence"])
        partial_state["workflow_mode"] = "minimal"
        partial_res = run_minimal_cycle(partial_state, llm_client=partial_client, db_path=db_path)
        assert "__interrupt__" in partial_res
        assert "ev-macro-001" not in seen_evidence_ids
        assert "ev-fx-001" not in seen_evidence_ids
        assert set(seen_evidence_ids) == {"ev-fund-vti", "ev-fund-vxus", "ev-fund-bnd"}

        logged_err_sources = {e.get("source_id") for e in partial_res.get("errors", []) if isinstance(e, dict)}
        assert {"synth-fred-01", "synth-fx-01"}.issubset(logged_err_sources)

        # Citing an excluded failed item from partial_evidence must fail safe to no_action
        bad_partial_client = MockLLMClient(make_minimal_mock_responses(proposal=failed_cit_prop))
        bad_partial_state = copy.deepcopy(fail_states["partial_evidence"])
        bad_partial_state["thread_id"] = "synth-partial-bad-cit"
        bad_partial_res = run_minimal_cycle(bad_partial_state, llm_client=bad_partial_client, db_path=db_path)
        _assert_no_interrupt_and_no_orders(bad_partial_res, "partial_bad_citation")
        assert bad_partial_res["status"] == "no_action"
        assert bad_partial_res["proposal"] is None


def _check_gate2_regressions() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = str(Path(tmp_dir) / "gate2_min.sqlite")

        # 1. Case-variant duplicate ticker proposal via run_minimal_cycle -> no_action, and direct gate -> risk_rejected
        dup_prop = make_compliant_proposal("prop-min-dup-case")
        dup_prop["positions"] = {"VTI": 0.04, "vti": 0.04, "VXUS": 0.03, "BND": 0.03}
        dup_prop["cash"] = 0.86
        dup_res = run_minimal_cycle(
            make_initial_state(
                run_id="run-min-dup-case",
                thread_id="synth-min-dup-case",
                workflow_mode="minimal",
                human_approved=True,
            ),
            llm_client=MockLLMClient(make_minimal_mock_responses(proposal=dup_prop)),
            db_path=db_path,
        )
        _assert_no_interrupt_and_no_orders(dup_res, "min_dup_case_llm")
        assert dup_res["status"] == "no_action"
        assert dup_res["proposal"] is None

        gate_state = make_initial_state(workflow_mode="minimal", human_approved=True)
        gate_state["proposal"] = dup_prop
        gate_out = deterministic_gate_node(gate_state)
        assert gate_out["risk_passed"] is False
        assert gate_out["compliance_passed"] is False
        assert gate_out["route"] == "risk_rejected"
        assert gate_out["status"] == "risk_rejected"

        # 2. action='propose' with order_intents=[] and changed target weights -> compliance_rejected pre-interrupt
        changed_prop = make_compliant_proposal("prop-min-changed-empty")
        changed_prop["order_intents"] = []
        changed_res = run_minimal_cycle(
            make_initial_state(
                run_id="run-min-changed-empty",
                thread_id="synth-min-changed-empty",
                workflow_mode="minimal",
                human_approved=True,
            ),
            llm_client=MockLLMClient(make_minimal_mock_responses(proposal=changed_prop)),
            db_path=db_path,
        )
        _assert_no_interrupt_and_no_orders(changed_res, "min_changed_empty_intents")
        assert changed_res["status"] == "compliance_rejected"
        assert changed_res["route"] == "compliance_rejected"

        # 3. action='propose' with citations=[] when valid 'ok' evidence exists -> no_action
        no_cit_prop = make_compliant_proposal("prop-min-empty-cits")
        no_cit_prop["citations"] = []
        no_cit_res = run_minimal_cycle(
            make_initial_state(
                run_id="run-min-empty-cits",
                thread_id="synth-min-empty-cits",
                workflow_mode="minimal",
                human_approved=True,
            ),
            llm_client=MockLLMClient(make_minimal_mock_responses(proposal=no_cit_prop)),
            db_path=db_path,
        )
        _assert_no_interrupt_and_no_orders(no_cit_res, "min_empty_citations")
        assert no_cit_res["status"] == "no_action"
        assert no_cit_res["proposal"] is None

        # 4. Concurrent double-resume via resume_minimal_cycle (barrier-synchronized 2 threads)
        race_tid = "synth-min-race-wrapper"
        race_db = str(Path(tmp_dir) / "race_wrapper.sqlite")
        client = MockLLMClient(make_minimal_mock_responses())
        paused = run_minimal_cycle(
            make_initial_state(run_id="run-race-wrap", thread_id=race_tid, workflow_mode="minimal"),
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
            results_wrap: list[dict[str, object]] = []
            errors_wrap: list[BaseException] = []

            def _worker_wrap() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    results_wrap.append(
                        resume_minimal_cycle(race_tid, True, llm_client=client, db_path=race_db)
                    )
                except BaseException as exc:  # pragma: no cover
                    errors_wrap.append(exc)

            t1 = threading.Thread(target=_worker_wrap)
            t2 = threading.Thread(target=_worker_wrap)
            t1.start()
            t2.start()
            t1.join(timeout=10.0)
            t2.join(timeout=10.0)
            assert not errors_wrap, f"concurrent resume_minimal_cycle errors: {errors_wrap!r}"
            assert len(results_wrap) == 2
            assert len(exec_outcomes) == 1 and exec_outcomes[0]["status"] == "filled_paper", (
                f"expected strictly 1 paper execution call, got {exec_outcomes!r}"
            )
            for r in results_wrap:
                pe_events = [e for e in r["audit_log"] if e.get("node") == "paper_execute"]
                assert len(pe_events) == 1 and pe_events[0]["event"] == "filled_paper"

            with sqlite3.connect(race_db) as conn:
                claimed_rows = conn.execute("SELECT client_order_id FROM paper_executed_orders").fetchall()
                assert len(claimed_rows) == 2

            # 5. Concurrent double-resume calling build_minimal_graph directly (barrier-synchronized 2 threads)
            direct_tid = "synth-min-race-direct"
            direct_db = str(Path(tmp_dir) / "race_direct.sqlite")
            paused_direct = run_minimal_cycle(
                make_initial_state(run_id="run-race-direct", thread_id=direct_tid, workflow_mode="minimal"),
                llm_client=client,
                db_path=direct_db,
            )
            assert "__interrupt__" in paused_direct

            exec_outcomes.clear()
            barrier_direct = threading.Barrier(2)
            results_direct: list[dict[str, object]] = []
            errors_direct: list[BaseException] = []

            def _worker_direct() -> None:
                try:
                    with SqliteSaver.from_conn_string(direct_db) as cp:
                        graph = build_minimal_graph(cp, client)
                        barrier_direct.wait(timeout=5.0)
                        res = graph.invoke(
                            Command(resume=True),
                            config={"configurable": {"thread_id": direct_tid}},
                        )
                        results_direct.append(dict(res))
                except BaseException as exc:  # pragma: no cover
                    errors_direct.append(exc)

            td1 = threading.Thread(target=_worker_direct)
            td2 = threading.Thread(target=_worker_direct)
            td1.start()
            td2.start()
            td1.join(timeout=10.0)
            td2.join(timeout=10.0)
            assert not errors_direct, f"concurrent direct graph invoke errors: {errors_direct!r}"
            assert len(results_direct) == 2
            exec_timestamps = {
                r["execution_result"].get("executed_at")
                for r in results_direct
                if isinstance(r.get("execution_result"), dict)
                and r["execution_result"].get("status") == "filled_paper"  # type: ignore[union-attr]
            }
            assert len(exec_timestamps) == 1, f"expected strictly 1 filled_paper timestamp, got {exec_timestamps!r}"
            with sqlite3.connect(direct_db) as conn:
                claimed_direct = conn.execute("SELECT client_order_id FROM paper_executed_orders").fetchall()
                assert len(claimed_direct) == 2

            # Second thread trying to re-execute the same proposal_id on direct_db is blocked by paper_executed_orders
            dup_tid = "synth-min-dup-claim"
            run_minimal_cycle(
                make_initial_state(run_id="run-dup-claim", thread_id=dup_tid, workflow_mode="minimal"),
                llm_client=client,
                db_path=direct_db,
            )
            dup_res = resume_minimal_cycle(dup_tid, True, llm_client=client, db_path=direct_db)
            assert dup_res["status"] == "rejected"
            assert dup_res["execution_result"]["executed"] is False
            assert dup_res["execution_result"]["orders"] == []
            assert any("duplicate" in err.lower() for err in dup_res["execution_result"]["errors"])
        finally:
            graph_nodes.execute_paper_orders = orig_exec


def check() -> None:
    _check_sqlite_pause_and_cross_process_resume()
    _check_early_human_approved_defense()
    _check_prose_and_invalid_resume_rejection()
    _check_unsafe_scenarios_rejected_pre_interrupt()
    _check_failsafe_no_action_and_partial_evidence()
    _check_gate2_regressions()


if __name__ == "__main__":
    check()
    print("phase 1 minimal vertical slice checks passed")
