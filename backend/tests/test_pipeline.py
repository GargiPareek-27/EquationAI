# backend/tests/test_pipeline.py
"""The repair loop, with the LLM replaced by scripted fakes."""
from app.models.schemas import SolutionPlan, Step
from app.services import pipeline


def plan(exprs, final_var="ans", expected="5", solvable=True):
    return SolutionPlan(
        problem_type="algebra", is_solvable=solvable,
        clarification_needed=None if solvable else "need more info",
        steps=[Step(step_id=i + 1, description_latex="s", sympy_expr=e, operation_type="t")
               for i, e in enumerate(exprs)],
        final_answer_variable=final_var, expected_final_answer_sympy=expected,
    )


GOOD = ["x = symbols('x')", "ans = solve(Eq(3*x + 5, 20), x)[0]"]
BAD = ["x = symbols('x')", "ans = solve(Eq(3*x + 5, 20), z)[0]"]  # z undefined


def test_valid_plan_needs_no_repair(monkeypatch):
    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: plan(GOOD))
    monkeypatch.setattr(pipeline, "repair_plan", lambda *a: (_ for _ in ()).throw(AssertionError("not expected")))
    result, verification = pipeline.solve_with_repair("p")
    assert verification.is_valid and result.repair_attempts == 0


def test_execution_error_is_repaired(monkeypatch):
    calls = []

    def fake_repair(problem, failed_plan, error):
        calls.append(error)
        return plan(GOOD)

    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: plan(BAD))
    monkeypatch.setattr(pipeline, "repair_plan", fake_repair)
    result, verification = pipeline.solve_with_repair("p")
    assert verification.is_valid
    assert result.repair_attempts == 1
    assert result.final_answers[0].value == "5"
    assert len(calls) == 1 and "step 2" in calls[0]


def test_repair_gives_up_after_max_attempts(monkeypatch):
    count = {"n": 0}

    def fake_repair(*a):
        count["n"] += 1
        return plan(BAD)

    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: plan(BAD))
    monkeypatch.setattr(pipeline, "repair_plan", fake_repair)
    result, verification = pipeline.solve_with_repair("p")
    assert not verification.is_valid and verification.hard_failure
    assert count["n"] == pipeline.MAX_REPAIR_ATTEMPTS
    assert result.repair_attempts == pipeline.MAX_REPAIR_ATTEMPTS


def test_soft_mismatch_is_not_retried(monkeypatch):
    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: plan(GOOD, expected="29"))
    monkeypatch.setattr(pipeline, "repair_plan", lambda *a: (_ for _ in ()).throw(AssertionError("not expected")))
    result, verification = pipeline.solve_with_repair("p")
    assert not verification.is_valid and not verification.hard_failure
    assert result.final_answers[0].value == "5"  # the real computed answer is kept


def test_unsolvable_is_returned_without_execution(monkeypatch):
    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: plan([], solvable=False))
    result, verification = pipeline.solve_with_repair("Find x.")
    assert verification is None and not result.is_solvable


def test_repair_that_turns_out_unsolvable_is_returned(monkeypatch):
    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: plan(BAD))
    monkeypatch.setattr(pipeline, "repair_plan", lambda *a: plan([], solvable=False))
    result, verification = pipeline.solve_with_repair("p")
    assert verification is None and not result.is_solvable


def test_unusable_repair_response_reports_original_failure(monkeypatch):
    def broken_repair(*a):
        raise ValueError("bad json")

    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: plan(BAD))
    monkeypatch.setattr(pipeline, "repair_plan", broken_repair)
    result, verification = pipeline.solve_with_repair("p")
    assert verification.hard_failure and "step 2" in verification.reason
