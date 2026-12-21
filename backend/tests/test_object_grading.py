# backend/tests/test_object_grading.py
"""Grading the engine's ANSWER OBJECT instead of its printed text.

Printing an answer and parsing it again loses information: a plan that used a plain symbol named `I` prints exactly
like the imaginary unit, and re-parsing silently turns it into the real constant, so a wrong answer was graded correct.
These tests pin that failure, and the other ways a plan can execute cleanly and still be wrong."""
import json

import pytest
import sympy as sp

from app.models.schemas import SolutionPlan, Step
from app.services.comparison import canonicalize, values_match
from app.services.symbolic_engine import answer_text, execute_plan, grade_plan
from evaluation import run_evaluation as ev
from evaluation.run_evaluation import check_ground_truth_accuracy


def make_plan(exprs, final):
    return SolutionPlan(problem_type="algebra", is_solvable=True, final_answer_variable=final,
                        steps=[Step(step_id=i + 1, description_latex="s", sympy_expr=e, operation_type="t")
                               for i, e in enumerate(exprs)])


def graded(exprs, final, truth):
    return grade_plan(execute_plan(make_plan(exprs, final)), truth)


ROOTS = "[1 + 2*I, 3 - I]"
QUADRATIC = "roots = solve(z**2 - (4 + {u})*z + (5 + 5*{u}), z)"


# ---- the hole in text grading ----------------------------------------------------------------

def test_a_plain_symbol_named_I_is_a_wrong_answer_but_passes_the_text_grader():
    executed = execute_plan(make_plan(["z, I = symbols('z I')", QUADRATIC.format(u="I")], "roots"))
    assert check_ground_truth_accuracy(answer_text(executed), ROOTS) is True      # the old grader is fooled
    assert grade_plan(executed, ROOTS) == "mismatch"                              # the object grader is not


def test_lowercase_i_as_a_symbol_is_wrong():
    assert graded(["z, i = symbols('z i')", QUADRATIC.format(u="i")], "roots", ROOTS) == "mismatch"


def test_the_real_imaginary_unit_is_graded_correct():
    assert graded(["z = symbols('z')", QUADRATIC.format(u="I")], "roots", ROOTS) == "match"


def test_a_symbol_named_pi_is_not_the_constant():
    assert graded(["pi = symbols('pi')", "ans = pi*log(2)/8"], "ans", "pi*log(2)/8") == "mismatch"
    assert graded(["ans = pi*log(2)/8"], "ans", "pi*log(2)/8") == "match"


# ---- harmless differences must not cost a correct answer ------------------------------------------

def test_symbol_assumptions_do_not_matter():
    assert graded(["x = symbols('x', positive=True)", "ans = x**2 + 2*x + 4"], "ans", "x**2 + 2*x + 4") == "match"
    assert graded(["x, y = symbols('x y', real=True)", "ans = Eq(x**2 + y**2 - 4*x - 6*y, 0)"], "ans",
                  "Eq(x**2 + y**2 - 4*x - 6*y, 0)") == "match"


def test_equivalent_forms_still_match():
    assert graded(["ans = Rational(7, 12)"], "ans", "7/12") == "match"
    assert graded(["x = symbols('x')", "ans = (x**2 - 9)/(x**2 - x - 6)"], "ans", "(x + 3)/(x + 2)") == "match"


# ---- plans that execute cleanly and are still wrong ----------------------------------------------------

def test_ignored_dsolve_keyword_leaves_arbitrary_constants_in_the_answer():
    truth = "Eq(y(x), exp(-2*x)*(cos(3*x) + Rational(2, 3)*sin(3*x)))"
    steps = ["x = symbols('x')", "y = Function('y')(x)", "diffeq = Eq(y.diff(x, 2) + 4*y.diff(x) + 13*y, 0)"]
    wrong = steps + ["sol = dsolve(diffeq, y, iv={y.subs(x, 0): 1, y.diff(x).subs(x, 0): 0})", "ans = sol.rhs"]
    right = steps + ["sol = dsolve(diffeq, y, ics={y.subs(x, 0): 1, y.diff(x).subs(x, 0): 0})", "ans = sol.rhs"]
    assert graded(wrong, "ans", truth) == "mismatch"      # `iv=` is silently ignored: C1 and C2 remain
    assert graded(right, "ans", truth) == "match"


def test_unordered_pairs_give_the_wrong_sample_space_for_two_dice():
    wrong = ["space = list(subsets(range(1, 7), 2))",
             "given = [t for t in space if 4 in t]",
             "ans = Rational(len([t for t in given if sum(t) >= 8]), len(given))"]
    right = ["space = [(a, b) for a in range(1, 7) for b in range(1, 7)]",
             "given = [t for t in space if 4 in t]",
             "ans = Rational(len([t for t in given if sum(t) >= 8]), len(given))"]
    assert graded(wrong, "ans", "5/11") == "mismatch"
    assert graded(right, "ans", "5/11") == "match"


def test_multi_part_answers_are_graded_in_order():
    exprs = ["a = 15", "b = 20", "c = 150"]
    assert graded(exprs, "a, b, c", "(15, 20, 150)") == "match"
    assert graded(exprs, "b, a, c", "(15, 20, 150)") == "mismatch"


# ---- unavailable, not silently wrong ---------------------------------------------------------------------

def test_a_plan_that_does_not_run_is_unavailable():
    assert graded(["ans = undefined_name + 1"], "ans", "1") == "unavailable"


def test_a_missing_declared_answer_is_unavailable():
    assert graded(["a = 1"], "a, b", "(1, 2)") == "unavailable"


def test_an_unparseable_ground_truth_is_unavailable_not_a_match():
    assert graded(["a = 1"], "a", "1 +* 2") == "unavailable"
    assert graded(["a = 1"], "a", "__import__('os')") == "unavailable"     # the truth is never executed as code


def test_grading_never_mutates_the_plan_it_grades():
    executed = execute_plan(make_plan(["a = 5"], "a"))
    before = executed.model_dump()
    grade_plan(executed, "5")
    assert executed.model_dump() == before


# ---- canonicalize ----------------------------------------------------------------------------------------------

def test_canonicalize_strips_assumptions_but_keeps_names_distinct():
    xp, x = sp.Symbol("x", positive=True), sp.Symbol("x")
    assert canonicalize(xp + 1) == x + 1
    assert canonicalize(sp.Symbol("I")) != sp.I and canonicalize(sp.Symbol("i")) != sp.Symbol("I")
    assert canonicalize([xp, (xp, 2), {xp: 3}]) == [x, (x, 2), {x: 3}]
    assert canonicalize({xp}) == {x}
    f = sp.Function("y")
    assert canonicalize(f(xp)) == f(x)
    assert canonicalize(sp.Matrix([[xp, 1]])) == sp.Matrix([[x, 1]])
    assert canonicalize(5) == 5


def test_the_self_check_comparator_is_unchanged():
    xp, x = sp.Symbol("x", positive=True), sp.Symbol("x")
    assert values_match(xp + 1, x + 1) is False         # raw values_match still distinguishes them; only grading canonicalises


# ---- the harness uses it ----------------------------------------------------------------------------------------

CASE = {"id": "complex_x", "category": "complex_numbers", "problem": "roots", "expected_answer": ROOTS}


def run_case(monkeypatch, exprs):
    executed = execute_plan(make_plan(exprs, "roots"))
    from app.services.verifier import verify_plan_execution
    monkeypatch.setattr(ev, "solve_with_repair", lambda text: (executed, verify_plan_execution(executed)))
    return ev.run_single_test(CASE)


def test_harness_marks_the_symbol_I_plan_wrong_and_stores_the_plan(monkeypatch):
    result = run_case(monkeypatch, ["z, I = symbols('z I')", QUADRATIC.format(u="I")])
    assert result["test_passed"] is False and result["graded_by"] == "object"
    assert result["plan"]["steps"][0]["sympy_expr"].startswith("z, I")
    json.dumps(result)                                   # the whole record must be storable as JSON


def test_harness_marks_the_correct_plan_right(monkeypatch):
    result = run_case(monkeypatch, ["z = symbols('z')", QUADRATIC.format(u="I")])
    assert result["test_passed"] is True and result["graded_by"] == "object"


def test_harness_does_not_grade_unsolvable_expectations_on_an_object(monkeypatch):
    plan = SolutionPlan(problem_type="a", is_solvable=False, clarification_needed="no")
    monkeypatch.setattr(ev, "solve_with_repair", lambda text: (plan, None))
    result = ev.run_single_test({"id": "u", "category": "c", "problem": "Find x.", "expected_answer": None,
                                 "expect_unsolvable": True})
    assert result["test_passed"] is True and result["graded_by"] is None and result["plan"] is None


def test_rescore_regrades_stored_plans_on_the_object(tmp_path, monkeypatch):
    bad = execute_plan(make_plan(["z, I = symbols('z I')", QUADRATIC.format(u="I")], "roots"))
    stored = {
        "complex_x": {"id": "complex_x", "category": "c", "status": "COMPLETED", "is_solvable": True,
                      "test_passed": True,                       # the old, text-based verdict
                      "final_result": answer_text(bad), "plan": ev.plan_record(bad)},
        "legacy": {"id": "legacy", "category": "c", "status": "COMPLETED", "is_solvable": True,
                   "test_passed": True, "final_result": "5"},     # no plan: text is all there is
    }
    path = tmp_path / "r.json"
    path.write_text(json.dumps(stored))
    monkeypatch.setattr(ev, "RESULTS_FILE", str(path))
    monkeypatch.setattr(ev, "REPORT_FILE", str(tmp_path / "EVAL.md"))
    monkeypatch.setattr(ev, "TEST_PROBLEMS", [CASE, {"id": "legacy", "category": "c", "problem": "p", "expected_answer": "5"}])
    ev.rescore()
    saved = json.loads(path.read_text())
    assert saved["complex_x"]["test_passed"] is False and saved["complex_x"]["graded_by"] == "object"
    assert saved["legacy"]["test_passed"] is True and saved["legacy"]["graded_by"] == "text"


def test_report_says_how_many_results_were_graded_on_the_object():
    base = {"category": "c", "status": "COMPLETED", "is_solvable": True, "needs_manual_review": False,
            "self_check_status": "match", "run_meta": ev.current_meta(), "final_result": "1", "test_passed": True}
    results = {"arith_01": {**base, "id": "arith_01", "graded_by": "object", "expected_answer": "1"},
               "arith_02": {**base, "id": "arith_02", "graded_by": "text", "expected_answer": "1"},
               "rate_01": {**base, "id": "rate_01", "expected_answer": "1"}}
    assert "| Graded on the engine's answer object (not its printed text) | 1 / 3 |" in ev.build_report(results)


def test_rescore_uses_the_plan_copy_that_mismatched_results_already_carry(tmp_path, monkeypatch):
    """Results saved before plans were stored still carry full_plan_debug whenever the model's claim disagreed."""
    bad = execute_plan(make_plan(["z, I = symbols('z I')", QUADRATIC.format(u="I")], "roots"))
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"complex_x": {"id": "complex_x", "category": "c", "status": "COMPLETED", "is_solvable": True,
                                              "test_passed": True, "final_result": answer_text(bad),
                                              "full_plan_debug": bad.model_dump()}}))
    monkeypatch.setattr(ev, "RESULTS_FILE", str(path))
    monkeypatch.setattr(ev, "REPORT_FILE", str(tmp_path / "EVAL.md"))
    monkeypatch.setattr(ev, "TEST_PROBLEMS", [CASE])
    ev.rescore()
    saved = json.loads(path.read_text())["complex_x"]
    assert saved["test_passed"] is False and saved["graded_by"] == "object"


def test_rescore_also_covers_the_repeated_run_files(tmp_path, monkeypatch, capsys):
    from evaluation import runs as runs_mod
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    monkeypatch.setattr(runs_mod, "RUNS_DIR", str(runs_dir))
    bad = execute_plan(make_plan(["z, I = symbols('z I')", QUADRATIC.format(u="I")], "roots"))
    record = {"complex_x": {"id": "complex_x", "category": "c", "status": "COMPLETED", "is_solvable": True,
                            "test_passed": True, "final_result": "x", "plan": ev.plan_record(bad)}}
    main, extra = tmp_path / "main.json", runs_dir / f"{ev.SUITE_NAME}_engine_run2.json"
    main.write_text(json.dumps(record))
    extra.write_text(json.dumps(record))
    monkeypatch.setattr(ev, "RESULTS_FILE", str(main))
    monkeypatch.setattr(ev, "REPORT_FILE", str(tmp_path / "EVAL.md"))
    monkeypatch.setattr(ev, "TEST_PROBLEMS", [CASE])
    ev.rescore()
    assert json.loads(main.read_text())["complex_x"]["test_passed"] is False
    assert json.loads(extra.read_text())["complex_x"]["test_passed"] is False
    assert "2 result(s) in total" in capsys.readouterr().out
