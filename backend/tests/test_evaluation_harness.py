# backend/tests/test_evaluation_harness.py
"""Offline checks of the evaluation harness: every ground truth in the suite
must be parseable, and every previously 'manual review' case now auto-scores."""
import pytest

from evaluation.run_evaluation import TEST_PROBLEMS, check_ground_truth_accuracy
from app.models.schemas import SolutionPlan, Step
from app.services.symbolic_engine import answer_text, execute_plan


def test_every_problem_has_ground_truth_or_expects_unsolvable():
    for t in TEST_PROBLEMS:
        assert t["expected_answer"] is not None or t.get("expect_unsolvable"), t["id"]


def test_ids_unique():
    ids = [t["id"] for t in TEST_PROBLEMS]
    assert len(ids) == len(set(ids))


def test_ground_truth_strings_are_self_consistent():
    for t in TEST_PROBLEMS:
        if t["expected_answer"]:
            assert check_ground_truth_accuracy(t["expected_answer"], t["expected_answer"]), t["id"]


@pytest.mark.parametrize("answer,expected,ok", [
    ("5", "5", True),
    ("6", "5", False),
    ("{5: 1, 2: 1}", "[5, 2]", True),
    ("(8, 5)", "(8, 5)", True),
    ("(5, 8)", "(8, 5)", False),
    ("Eq(y, 2*x - 1)", "Eq(y, 2*x - 1)", True),
    ("0.272198 (numerically approximated - closed-form not found)", "pi*log(2)/8", True),
    ("(C1 + C2*exp(x))*exp(2*x)", "Eq(y(x), C1*exp(2*x) + C2*exp(3*x))", True),  # live de_02 record
    ("(C1 + C2*exp(x))*exp(2*x)", "Eq(y(x), C1*exp(2*x) + C2*exp(4*x))", False),
    ("ERROR: boom", "5", False),
    (None, "5", False),
    ("__import__('os')", "5", False),
])
def test_check_ground_truth_accuracy(answer, expected, ok):
    assert check_ground_truth_accuracy(answer, expected) is ok


def test_engine_output_scores_against_ground_truth():
    plan = SolutionPlan(
        problem_type="algebra", is_solvable=True, final_answer_variable="length_val, width_val",
        steps=[Step(step_id=i + 1, description_latex="s", sympy_expr=e, operation_type="t") for i, e in enumerate([
            "w, l = symbols('w l', positive=True)",
            "solution = solve((Eq(l, w + 3), Eq(2*(l + w), 26)), (l, w))",
            "length_val = solution[l]", "width_val = solution[w]"])])
    assert check_ground_truth_accuracy(answer_text(execute_plan(plan)), "(8, 5)")


def test_report_is_generated_from_results():
    from evaluation.run_evaluation import build_report
    results = {
        "a": {"id": "arith_01", "category": "arithmetic_word_problem", "status": "COMPLETED", "is_solvable": True,
              "final_result": "15", "test_passed": True, "needs_manual_review": False,
              "self_check_agreed": True, "repair_attempts": 0},
        "b": {"id": "arith_02", "category": "arithmetic_word_problem", "status": "COMPLETED", "is_solvable": True,
              "final_result": "99", "test_passed": False, "needs_manual_review": False,
              "self_check_agreed": False, "repair_attempts": 1},
    }
    report = build_report(results)
    assert "**1 / 2**" in report and "arithmetic_word_problem | 1 / 2" in report
    assert "| arith_02 | NO | - | 1 | 99 |" in report


def test_rescore_regrades_stored_results_without_llm_calls(tmp_path, monkeypatch):
    import json
    from evaluation import run_evaluation as ev
    stored = {"de_02": {"id": "de_02", "category": "differential_equations", "status": "COMPLETED",
                        "is_solvable": True, "test_passed": False, "needs_manual_review": False,
                        "final_result": "(C1 + C2*exp(x))*exp(2*x)", "expected_answer": "old"}}
    path = tmp_path / "results.json"
    path.write_text(json.dumps(stored))
    monkeypatch.setattr(ev, "RESULTS_FILE", str(path))
    monkeypatch.setattr(ev, "REPORT_FILE", str(tmp_path / "EVAL.md"))
    ev.rescore()
    saved = json.loads(path.read_text())
    assert saved["de_02"]["test_passed"] is True
    assert saved["de_02"]["expected_answer"].startswith("Eq(y(x)")
