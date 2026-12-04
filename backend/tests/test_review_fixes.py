# backend/tests/test_review_fixes.py
"""Regression tests for the findings of an external code review:
incomplete final answers, misleading 'cross-checked' status, ordering edge
cases in comparison, unenforced step dependencies, and unidentified results."""
import json

import pytest
import sympy as sp

from app.models.schemas import SolutionPlan, Step
from app.services import pipeline
from app.services.comparison import values_match
from app.services.plan_validation import validate_plan_structure
from app.services.symbolic_engine import execute_plan
from app.services.verifier import VerificationResult, confidence_status, verify_plan_execution


def make_plan(exprs, final=None, expected=None, ids=None, deps=None):
    steps = []
    for i, e in enumerate(exprs):
        steps.append(Step(step_id=(ids[i] if ids else i + 1), description_latex="s", sympy_expr=e,
                          operation_type="t", depends_on=(deps[i] if deps else [])))
    return SolutionPlan(problem_type="algebra", is_solvable=True, steps=steps,
                        final_answer_variable=final, expected_final_answer_sympy=expected)


TWO_VALUES = ["w, l = symbols('w l', positive=True)",
              "solution = solve((Eq(l, w + 3), Eq(2*(l + w), 26)), (l, w))",
              "length_val = solution[l]"]  # width_val is never assigned


# ---- Issue 1: every declared final variable must resolve --------------------------

def test_partially_resolved_multipart_answer_is_a_hard_failure():
    plan = execute_plan(make_plan(TWO_VALUES, final="length_val, width_val", expected="(8, 5)"))
    assert plan.unresolved_final_vars == ["width_val"]
    verification = verify_plan_execution(plan)
    assert not verification.is_valid and verification.hard_failure
    assert "width_val" in verification.reason
    assert plan.self_check_status is None  # no comparison against a partial answer


def test_completely_missing_final_variable_is_a_hard_failure():
    plan = execute_plan(make_plan(["a = 2 + 3"], final="not_defined"))
    assert plan.unresolved_final_vars == ["not_defined"]
    assert verify_plan_execution(plan).hard_failure


def test_fully_resolved_answers_have_nothing_missing():
    plan = execute_plan(make_plan(TWO_VALUES + ["width_val = solution[w]"], final="length_val, width_val",
                                  expected="(8, 5)"))
    assert plan.unresolved_final_vars == []
    assert verify_plan_execution(plan).is_valid


def test_no_declared_variable_is_still_allowed():
    plan = execute_plan(make_plan(["x = symbols('x')", "solve(Eq(x + 1, 3), x)"], final=None))
    assert plan.unresolved_final_vars == [] and verify_plan_execution(plan).is_valid


def test_partial_answer_triggers_repair_and_the_repaired_plan_wins(monkeypatch):
    monkeypatch.setattr(pipeline, "parse_problem_to_plan",
                        lambda t: make_plan(TWO_VALUES, final="length_val, width_val", expected="(8, 5)"))
    seen = {}

    def fake_repair(problem, failed, error):
        seen["error"] = error
        return make_plan(TWO_VALUES + ["width_val = solution[w]"], final="length_val, width_val", expected="(8, 5)")

    monkeypatch.setattr(pipeline, "repair_plan", fake_repair)
    plan, verification = pipeline.solve_with_repair("garden")
    assert verification.is_valid and plan.repair_attempts == 1
    assert [a.value for a in plan.final_answers] == ["8", "5"]
    assert "width_val" in seen["error"]


# ---- Issue 2: no claim must never be labelled 'cross-checked' ----------------------

def _executed(expected):
    return execute_plan(make_plan(["a = 2 + 3"], final="a", expected=expected))


def test_status_cross_checked_only_when_a_claim_matched():
    plan = _executed("5")
    assert confidence_status(plan, verify_plan_execution(plan)) == "cross_checked"


def test_status_computed_unchecked_when_there_was_no_claim():
    plan = _executed(None)
    verification = verify_plan_execution(plan)
    assert verification.is_valid
    assert "no independent claim" in verification.reason
    assert confidence_status(plan, verification) == "computed_unchecked"


def test_status_warning_when_the_claim_disagreed():
    plan = _executed("6")
    assert confidence_status(plan, verify_plan_execution(plan)) == "warning"


def test_status_is_none_for_hard_failures_and_unsolvable():
    plan = execute_plan(make_plan(["a = undefined_name"], final="a"))
    assert confidence_status(plan, verify_plan_execution(plan)) is None
    assert confidence_status(plan, None) is None


def test_router_exposes_the_status(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.rate_limiter import limiter
    from app.routers import solve as solve_router

    limiter.reset()
    plan = _executed(None)
    monkeypatch.setattr(solve_router, "solve_with_repair", lambda t: (plan, verify_plan_execution(plan)))
    body = TestClient(app).post("/api/solve", json={"problem_text": "2+3"}).json()
    assert body["verification_status"] == "computed_unchecked"
    limiter.reset()


# ---- Issue 3: ordering and matrix shape ---------------------------------------------

@pytest.mark.parametrize("a,b,expected", [
    ((8, 5), [5, 8], False),                  # tuple vs list: order matters
    ((8, 5), [8, 5], True),
    ([5, 8], [8, 5], True),                   # list vs list: several roots, order-free
    ({5, 8}, (8, 5), True),                   # sets are unordered
    (sp.Matrix([1, 2]), sp.Matrix([[1, 2]]), False),   # column vs row
    (sp.Matrix([[1, 2], [3, 4]]), sp.Matrix([[1, 2], [3, 4]]), True),
    (sp.Matrix([[1, 2], [3, 4]]), sp.Matrix([[1, 3], [2, 4]]), False),   # transpose
    (sp.Matrix([1, 2]), (1, 2), True),        # a vector against a plain tuple
])
def test_ordering_and_shape(a, b, expected):
    assert values_match(a, b) is expected


# ---- Issue 4: step dependencies are enforced -----------------------------------------

def test_well_formed_plan_has_no_problems():
    plan = make_plan(["a = 1", "b = a + 1", "c = b + 1"], deps=[[], [1], [1, 2]], final="c")
    assert validate_plan_structure(plan) == []


@pytest.mark.parametrize("kwargs,fragment", [
    (dict(exprs=["a = 1", "b = 2"], ids=[1, 1]), "used more than once"),
    (dict(exprs=["a = 1", "b = a"], deps=[[], [9]]), "does not exist"),
    (dict(exprs=["a = 1", "b = a"], deps=[[], [2]]), "depends on itself"),
    (dict(exprs=["a = b", "b = 1"], deps=[[2], []]), "does not come before"),
    (dict(exprs=["a = 1", "  "]), "empty sympy_expr"),
    (dict(exprs=["a = 1"], final="__import__('os')"), "final_answer_variable"),
    (dict(exprs=["a = 1"], final="a b-c"), "final_answer_variable"),
])
def test_structure_problems_are_reported(kwargs, fragment):
    exprs = kwargs.pop("exprs")
    problems = validate_plan_structure(make_plan(exprs, **kwargs))
    assert any(fragment in p for p in problems), problems


def test_circular_dependencies_are_rejected():
    plan = make_plan(["a = b", "b = a"], deps=[[2], [1]])
    assert validate_plan_structure(plan)


def test_malformed_plan_is_repaired_without_being_executed(monkeypatch):
    bad = make_plan(["a = 1", "b = a + 1"], deps=[[], [7]], final="b", expected="2")
    good = make_plan(["a = 1", "b = a + 1"], deps=[[], [1]], final="b", expected="2")
    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: bad)
    monkeypatch.setattr(pipeline, "repair_plan", lambda *a: good)
    executed = []
    real = pipeline.execute_plan
    monkeypatch.setattr(pipeline, "execute_plan", lambda p: executed.append(p) or real(p))
    plan, verification = pipeline.solve_with_repair("p")
    assert verification.is_valid and plan.repair_attempts == 1
    assert len(executed) == 1 and executed[0] is good  # the malformed plan never ran


def test_structure_errors_exhaust_repairs_into_a_hard_failure(monkeypatch):
    bad = make_plan(["a = 1"], deps=[[5]])
    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: bad)
    monkeypatch.setattr(pipeline, "repair_plan", lambda *a: bad)
    _, verification = pipeline.solve_with_repair("p")
    assert verification.hard_failure and "Invalid plan structure" in verification.reason


# ---- Issue 5: results identify what produced them --------------------------------------

def test_results_record_their_configuration_and_stale_ones_are_detected(monkeypatch):
    from evaluation import run_evaluation as ev
    meta = ev.current_meta()
    assert {"model", "prompt_sha", "suite_sha", "engine_version", "max_repairs", "temperature"} <= set(meta)
    assert ev.is_current({"run_meta": meta})
    assert not ev.is_current({})                                    # legacy result, no metadata
    assert not ev.is_current({"run_meta": {**meta, "prompt_sha": "000000000000"}})
    monkeypatch.setattr(ev, "MATH_PARSER_SYSTEM_PROMPT", ev.MATH_PARSER_SYSTEM_PROMPT + " changed")
    assert not ev.is_current({"run_meta": meta})                    # editing the prompt invalidates old results


def test_resume_reruns_stale_results_and_keeps_current_ones(tmp_path, monkeypatch, capsys):
    from evaluation import run_evaluation as ev
    cases = ev.TEST_PROBLEMS[:2]
    monkeypatch.setattr(ev, "TEST_PROBLEMS", cases)      # patch first: the suite hash is part of the metadata
    monkeypatch.setattr(ev, "DELAY_BETWEEN_CALLS_SECONDS", 0)
    path = tmp_path / "r.json"
    monkeypatch.setattr(ev, "RESULTS_FILE", str(path))
    monkeypatch.setattr(ev, "REPORT_FILE", str(tmp_path / "EVAL.md"))
    stored = {
        cases[0]["id"]: {"id": cases[0]["id"], "category": "c", "status": "COMPLETED", "test_passed": True,
                         "needs_manual_review": False, "run_meta": ev.current_meta()},
        cases[1]["id"]: {"id": cases[1]["id"], "category": "c", "status": "COMPLETED", "test_passed": True,
                         "needs_manual_review": False},   # legacy: no run_meta
    }
    path.write_text(json.dumps(stored))
    ran = []
    monkeypatch.setattr(ev, "run_single_test", lambda c: ran.append(c["id"]) or {
        "id": c["id"], "category": "c", "status": "COMPLETED", "test_passed": True, "needs_manual_review": False,
        "is_solvable": True, "self_check_status": None, "run_meta": ev.current_meta()})
    ev.run_evaluation()
    assert ran == [cases[1]["id"]]
    assert "will be re-run" in capsys.readouterr().out


def test_changing_the_suite_invalidates_stored_results(monkeypatch):
    from evaluation import run_evaluation as ev
    before = ev.current_meta()
    monkeypatch.setattr(ev, "TEST_PROBLEMS", ev.TEST_PROBLEMS[:-1])
    assert not ev.is_current({"run_meta": before})


def test_summary_counts_only_real_claims_as_agreement():
    from evaluation.run_evaluation import build_report
    base = {"category": "c", "status": "COMPLETED", "is_solvable": True, "test_passed": True,
            "needs_manual_review": False}
    results = {
        "arith_01": {**base, "id": "arith_01", "self_check_status": "match"},
        "arith_02": {**base, "id": "arith_02", "self_check_status": None},
        "rate_01": {**base, "id": "rate_01", "self_check_status": "mismatch"},
    }
    report = build_report(results)
    assert "| LLM self-check agreed with engine | 1 / 2 |" in report
    assert "| Computed with no claim to compare | 1 |" in report
