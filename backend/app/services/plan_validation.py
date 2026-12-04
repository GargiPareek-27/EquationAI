# backend/app/services/plan_validation.py
"""Structural checks on a plan BEFORE anything is executed. `depends_on` was
declared in the schema but never enforced, so the structured plan was little
more than a list of statements run in order."""
import re

from app.models.schemas import SolutionPlan

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def validate_plan_structure(plan: SolutionPlan) -> list[str]:
    """Returns a list of problems (empty when the plan is well-formed)."""
    problems: list[str] = []
    position = {}

    for index, step in enumerate(plan.steps):
        if step.step_id in position:
            problems.append(f"step_id {step.step_id} is used more than once")
        position.setdefault(step.step_id, index)
        if not step.sympy_expr.strip():
            problems.append(f"step {step.step_id} has an empty sympy_expr")

    for index, step in enumerate(plan.steps):
        for dep in step.depends_on:
            if dep == step.step_id:
                problems.append(f"step {step.step_id} depends on itself")
            elif dep not in position:
                problems.append(f"step {step.step_id} depends on step {dep}, which does not exist")
            elif position[dep] >= index:
                problems.append(f"step {step.step_id} depends on step {dep}, which does not come before it")

    declared = plan.final_answer_variable
    if declared:
        names = [n for n in re.split(r"[,\s]+", declared) if n]
        bad = [n for n in names if not _IDENTIFIER.match(n)]
        if bad or not names:
            problems.append(
                "final_answer_variable must be one or more plain variable names separated by commas "
                f"(got {declared!r})"
            )
    return problems
