# backend/app/services/pipeline.py
"""plan (LLM) -> execute (sandbox) -> verify -> repair loop."""
from app.models.schemas import SolutionPlan
from app.services.llm_parser import parse_problem_to_plan, repair_plan
from app.services.symbolic_engine import execute_plan
from app.services.verifier import VerificationResult, verify_plan_execution

MAX_REPAIR_ATTEMPTS = 2


def solve_with_repair(problem_text: str) -> tuple[SolutionPlan, VerificationResult | None]:
    """Returns (plan, verification). verification is None when the problem was
    judged unsolvable (the plan then carries the clarification message).

    When execution hard-fails (a step errors, nothing usable is produced), the
    model is shown its own steps and the error and asked for a corrected plan,
    up to MAX_REPAIR_ATTEMPTS times. Soft outcomes (self-check mismatch) are
    NOT retried: the computed answer is real and is returned with a warning."""
    plan = parse_problem_to_plan(problem_text)
    if not plan.is_solvable:
        return plan, None

    attempts = 0
    while True:
        executed = execute_plan(plan)
        executed.repair_attempts = attempts
        verification = verify_plan_execution(executed)

        if verification.is_valid or not verification.hard_failure or attempts >= MAX_REPAIR_ATTEMPTS:
            return executed, verification

        attempts += 1
        try:
            plan = repair_plan(problem_text, executed, verification.reason)
        except (ValueError, KeyError, TypeError):
            # the repair response was unusable: report the original failure
            return executed, verification
        if not plan.is_solvable:
            return plan, None
