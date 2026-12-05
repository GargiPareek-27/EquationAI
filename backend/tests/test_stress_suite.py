# backend/tests/test_stress_suite.py
"""Suite separation, preregistration and repair-reason logging."""
import json

import pytest

from evaluation import prereg
from evaluation import run_baseline as rb
from evaluation import run_evaluation as ev
from app.models.schemas import SolutionPlan, Step


@pytest.fixture(autouse=True)
def _back_to_dev_suite():
    yield
    rb.configure_suite("dev")


@pytest.fixture
def prereg_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(prereg, "DOCS_DIR", str(tmp_path))
    return tmp_path


# ---- two suites that can never mix ------------------------------------------------

def test_suites_use_separate_problems_results_and_reports():
    assert len(ev.SUITES["dev"]["problems"]) == 43 and len(ev.SUITES["stress"]["problems"]) == 40
    assert len({ev.SUITES[n]["results"] for n in ev.SUITES}) == 2
    assert len({ev.SUITES[n]["report"] for n in ev.SUITES}) == 2
    assert len({rb.BASELINE_FILES[n] for n in rb.BASELINE_FILES}) == 2


def test_configure_suite_points_both_harnesses_at_the_same_suite():
    rb.configure_suite("stress")
    assert ev.SUITE_NAME == rb.SUITE_NAME == "stress"
    assert ev.TEST_PROBLEMS is rb.TEST_PROBLEMS is ev.SUITES["stress"]["problems"]
    assert ev.RESULTS_FILE.endswith("evaluation_results_stress.json")
    assert rb.BASELINE_FILE.endswith("baseline_results_stress.json")


def test_unknown_suite_is_rejected():
    with pytest.raises(SystemExit):
        ev.configure_suite("nope")


def test_each_suite_has_its_own_configuration_hash():
    dev_meta = ev.current_meta()
    ev.configure_suite("stress")
    stress_meta = ev.current_meta()
    ev.configure_suite("dev")
    assert dev_meta["suite_sha"] != stress_meta["suite_sha"]
    assert "suite" not in dev_meta and stress_meta["suite"] == "stress"   # dev metadata is unchanged


def test_stress_results_are_not_reused_by_the_dev_suite():
    ev.configure_suite("stress")
    stress_result = {"run_meta": ev.current_meta()}
    ev.configure_suite("dev")
    assert not ev.is_current(stress_result)


# ---- preregistration -----------------------------------------------------------------

def test_matching_run_is_reported_as_matching(prereg_dir):
    prereg.register("stress", "engine", ev.current_meta())
    text = "\n".join(prereg.status_lines("stress", "engine", [ev.current_meta()]))
    assert "matches the configuration registered" in text


def test_changing_the_prompt_after_registration_is_flagged(prereg_dir, monkeypatch):
    prereg.register("stress", "engine", ev.current_meta())
    monkeypatch.setattr(ev, "MATH_PARSER_SYSTEM_PROMPT", ev.MATH_PARSER_SYSTEM_PROMPT + " tuned afterwards")
    text = "\n".join(prereg.status_lines("stress", "engine", [ev.current_meta()]))
    assert "DIFFERS" in text and "prompt_sha" in text and "must not be presented as a clean held-out result" in text


def test_missing_registration_means_results_cannot_be_called_held_out(prereg_dir):
    text = "\n".join(prereg.status_lines("stress", "engine", [ev.current_meta()]))
    assert "none found" in text and "cannot be presented as held-out" in text


def test_a_mixed_configuration_run_never_matches(prereg_dir):
    prereg.register("stress", "engine", ev.current_meta())
    other = {**ev.current_meta(), "prompt_sha": "000000000000"}
    assert "DIFFERS" in "\n".join(prereg.status_lines("stress", "engine", [ev.current_meta(), other]))


def test_preregistration_is_immutable(prereg_dir, monkeypatch):
    prereg.register("stress", "engine", ev.current_meta())
    prereg.register("stress", "engine", ev.current_meta())   # identical: fine (idempotent)
    monkeypatch.setattr(ev, "MATH_PARSER_SYSTEM_PROMPT", ev.MATH_PARSER_SYSTEM_PROMPT + " changed")
    with pytest.raises(SystemExit):
        prereg.register("stress", "engine", ev.current_meta())


def test_engine_and_baseline_are_registered_independently(prereg_dir):
    prereg.register("stress", "engine", ev.current_meta())
    prereg.register("stress", "baseline", rb.baseline_meta())
    assert sorted(prereg.load("stress")["registered"]) == ["baseline", "engine"]


def test_stress_report_states_preregistration_status(prereg_dir):
    ev.configure_suite("stress")
    case = ev.TEST_PROBLEMS[0]
    result = {"id": case["id"], "category": case["category"], "status": "COMPLETED", "is_solvable": True,
              "test_passed": True, "needs_manual_review": False, "self_check_status": "match",
              "run_meta": ev.current_meta(), "final_result": "1"}
    assert "none found" in ev.build_report({case["id"]: result})
    prereg.register("stress", "engine", ev.current_meta())
    report = ev.build_report({case["id"]: result})
    assert "held-out stress test" in report and "matches the configuration registered" in report


def test_dev_report_has_no_preregistration_claim(prereg_dir):
    case = ev.TEST_PROBLEMS[0]
    result = {"id": case["id"], "category": case["category"], "status": "COMPLETED", "is_solvable": True,
              "test_passed": True, "needs_manual_review": False, "self_check_status": "match",
              "run_meta": ev.current_meta(), "final_result": "1"}
    assert "Preregistration" not in ev.build_report({case["id"]: result})


def test_baseline_stress_report_states_preregistration_status(prereg_dir):
    rb.configure_suite("stress")
    case = rb.TEST_PROBLEMS[0]
    engine = {case["id"]: {"id": case["id"], "status": "COMPLETED", "test_passed": True}}
    base = {case["id"]: {"id": case["id"], "status": "COMPLETED", "test_passed": True, "solvable": True,
                         "answer": "1", "run_meta": rb.baseline_meta()}}
    assert "none found" in rb.build_comparison_report(engine, base)
    prereg.register("stress", "baseline", rb.baseline_meta())
    assert "matches the configuration registered" in rb.build_comparison_report(engine, base)


# ---- repair reasons ------------------------------------------------------------------

def _plan(exprs, final="a"):
    return SolutionPlan(problem_type="algebra", is_solvable=True, final_answer_variable=final,
                        steps=[Step(step_id=i + 1, description_latex="s", sympy_expr=e, operation_type="t")
                               for i, e in enumerate(exprs)])


def test_pipeline_records_why_each_repair_happened(monkeypatch):
    from app.services import pipeline
    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: _plan(["a = missing_name + 1"]))
    monkeypatch.setattr(pipeline, "repair_plan", lambda *args: _plan(["a = 2 + 3"]))
    plan, verification = pipeline.solve_with_repair("p")
    assert verification.is_valid and plan.repair_attempts == 1
    assert len(plan.repair_reasons) == 1 and "step 1" in plan.repair_reasons[0]


def test_llm_cannot_prefill_repair_reasons(monkeypatch):
    from app.services import llm_parser
    payload = {"problem_type": "a", "is_solvable": True, "variables": [], "steps": [],
               "repair_reasons": ["forged"], "repair_attempts": 3}
    monkeypatch.setattr(llm_parser, "_call_llm", lambda text, repair_note=None: json.dumps(payload))
    plan = llm_parser.parse_problem_to_plan("p")
    assert plan.repair_reasons == [] and plan.repair_attempts == 0


def test_report_lists_repair_reasons(monkeypatch):
    case = ev.TEST_PROBLEMS[0]
    result = {"id": case["id"], "category": case["category"], "status": "COMPLETED", "is_solvable": True,
              "test_passed": True, "needs_manual_review": False, "self_check_status": "match",
              "repair_attempts": 1, "repair_reasons": ["Execution failed at step 2: ERROR: name 'z' is not defined"],
              "run_meta": ev.current_meta(), "final_result": "1"}
    report = ev.build_report({case["id"]: result})
    assert "Problems that needed a repair" in report and "name 'z' is not defined" in report


def test_existing_dev_results_stay_valid():
    """Results written before suites existed carry no 'suite' key and must not be invalidated."""
    legacy_dev_meta = {k: v for k, v in ev.current_meta().items() if k != "suite"}
    assert ev.is_current({"run_meta": legacy_dev_meta})
