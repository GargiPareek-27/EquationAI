# backend/tests/test_phase0_regressions.py
"""Kept from Phase 0; these now run through the real isolated worker."""
from app.models.schemas import SolutionPlan, Step
from app.services.symbolic_engine import execute_plan
from app.services.verifier import verify_plan_execution


def _plan(*exprs):
    return SolutionPlan(problem_type="algebra", is_solvable=True, steps=[
        Step(step_id=i + 1, description_latex="s", sympy_expr=e, operation_type="t") for i, e in enumerate(exprs)])


def test_no_expected_answer_means_valid():
    executed = execute_plan(_plan("x = symbols('x')", "solve(Eq(x + 1, 3), x)"))
    assert verify_plan_execution(executed).is_valid


def test_unsolvable_and_empty_plans():
    assert verify_plan_execution(SolutionPlan(problem_type="a", is_solvable=False)).hard_failure
    assert verify_plan_execution(SolutionPlan(problem_type="a", is_solvable=True)).hard_failure
