# backend/tests/test_engine_end_to_end.py
"""Plans taken from real runs in evaluation_results.json - the cases that
used to be 'manual review' because of verifier / display limitations."""
from app.models.schemas import SolutionPlan, Step
from app.services.symbolic_engine import answer_text, execute_plan, parse_final_vars
from app.services.verifier import verify_plan_execution


def make_plan(exprs, final_var, expected, units=None):
    return SolutionPlan(
        problem_type="algebra", is_solvable=True,
        steps=[Step(step_id=i + 1, description_latex="s", sympy_expr=e, operation_type="t")
               for i, e in enumerate(exprs)],
        final_answer_variable=final_var, final_answer_units=units,
        expected_final_answer_sympy=expected,
    )


def test_multipart_declared_as_unknowns_resolves_to_values():
    # multipart_01: LLM declared "l, w" (the unknowns). Used to show only "5".
    plan = execute_plan(make_plan(
        ["w, l = symbols('w l', positive=True)",
         "length_eq = Eq(l, w + 3)",
         "perimeter_eq = Eq(2*(l + w), 26)",
         "solution = solve((length_eq, perimeter_eq), (l, w))",
         "length_val = solution[l]",
         "width_val = solution[w]"],
        "l, w", "(8, 5)", "meters"))
    assert [(a.label, a.value) for a in plan.final_answers] == [("l", "8"), ("w", "5")]
    assert answer_text(plan) == "(8, 5)"
    assert plan.self_check_status == "match"
    assert verify_plan_execution(plan).is_valid


def test_multipart_declared_as_value_variables():
    plan = execute_plan(make_plan(
        ["w, l = symbols('w l', positive=True)",
         "solution = solve((Eq(l, w + 3), Eq(2*(l + w), 26)), (l, w))",
         "length_val = solution[l]", "width_val = solution[w]"],
        "length_val, width_val", "(8, 5)"))
    assert [a.value for a in plan.final_answers] == ["8", "5"]
    assert plan.self_check_status == "match"


def test_multipart_swapped_claim_is_flagged():
    plan = execute_plan(make_plan(
        ["w, l = symbols('w l', positive=True)",
         "solution = solve((Eq(l, w + 3), Eq(2*(l + w), 26)), (l, w))",
         "length_val = solution[l]", "width_val = solution[w]"],
        "length_val, width_val", "(5, 8)"))
    assert plan.self_check_status == "mismatch"
    assert not verify_plan_execution(plan).is_valid
    assert not verify_plan_execution(plan).hard_failure


def test_eigenvalues_dict_matches():
    # eigen_01: used to fail with "'Dict' object has no attribute 'evalf'"
    plan = execute_plan(make_plan(
        ["A = Matrix([[4, 1], [2, 3]])", "eigenvalues = A.eigenvals()"],
        "eigenvalues", "{5: 1, 2: 1}"))
    assert plan.final_answers[0].value == "{5: 1, 2: 1}"
    assert plan.self_check_status == "match"


def test_eigenvalues_claimed_as_plain_list_also_matches():
    plan = execute_plan(make_plan(
        ["A = Matrix([[4, 1], [2, 3]])", "eigenvalues = A.eigenvals()"],
        "eigenvalues", "[2, 5]"))
    assert plan.self_check_status == "match"


def test_multiple_assignments_in_last_step_no_longer_hide_the_answer():
    # trig_02: last step assigned 3 names, so the 'result' was a dict string.
    plan = execute_plan(make_plan(
        ["x = symbols('x')", "equation = Eq(cos(x), Rational(1, 2))",
         "general_solutions = solve(equation, x)",
         "solution1 = pi/3; solution2 = 2*pi - pi/3; solutions_in_interval = [solution1, solution2]"],
        "solutions_in_interval", "[pi/3, 5*pi/3]", "radians"))
    assert plan.final_answers[0].value == "[pi/3, 5*pi/3]"
    assert plan.self_check_status == "match"
    assert verify_plan_execution(plan).is_valid


def test_general_solution_of_ode_matches_equivalent_form():
    plan = execute_plan(make_plan(
        ["x = symbols('x')", "y = Function('y')(x)",
         "diffeq = Eq(y.diff(x, 2) - 5*y.diff(x) + 6*y, 0)",
         "solution = dsolve(diffeq, y)"],
        "solution", "Eq(y(x), C1*exp(2*x) + C2*exp(3*x))"))
    assert plan.self_check_status == "match"


def test_unevaluated_integral_falls_back_to_numeric_and_still_matches():
    plan = execute_plan(make_plan(
        ["x = symbols('x')", "val = Integral(log(1 + tan(x)), (x, 0, pi/4))"],
        "val", "pi*log(2)/8"))
    assert plan.self_check_status == "match"


def test_floats_are_tidied_and_latex_is_returned():
    plan = execute_plan(make_plan(
        ["x, y = symbols('x y')", "line = Eq(y, 2.0*x - 1.0)"], "line", "Eq(y, 2*x - 1)"))
    assert plan.final_answers[0].value == "Eq(y, 2*x - 1)"
    assert plan.final_answers[0].value_latex
    assert plan.steps[1].result_latex
    assert plan.self_check_status == "match"


def test_no_final_variable_falls_back_to_last_step():
    plan = execute_plan(make_plan(["x = symbols('x')", "solve(Eq(3*x+5, 20), x)"], None, "5"))
    assert plan.final_answers == []
    assert answer_text(plan) == "[5]"
    assert plan.self_check_status == "match"


def test_parse_final_vars():
    assert parse_final_vars("l, w") == ["l", "w"]
    assert parse_final_vars("answer") == ["answer"]
    assert parse_final_vars(None) == []
    assert parse_final_vars("__import__('os')") == []


def test_reassignment_is_reported_not_ok():
    plan = execute_plan(make_plan(["n = 5", "n = 7"], None, None))
    assert plan.steps[0].result == "5"
    assert plan.steps[1].result == "7"


def test_verifier_reports_first_failing_step():
    plan = execute_plan(make_plan(["x = symbols('x')", "undefined_name + 1", "x + 1"], None, None))
    assert plan.steps[1].result.startswith("ERROR")
    assert plan.steps[2].result is None
    verification = verify_plan_execution(plan)
    assert not verification.is_valid and verification.hard_failure
    assert "step 2" in verification.reason
