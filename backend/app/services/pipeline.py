# backend/app/services/pipeline.py
"""plan (LLM) -> execute (sandbox) -> verify -> repair loop."""
from app.models.schemas import SolutionPlan
from app.services.llm_parser import parse_problem_to_plan, repair_plan
from app.services.plan_validation import validate_plan_structure
from app.services.symbolic_engine import execute_plan
from app.services.verifier import VerificationResult, verify_plan_execution

MAX_REPAIR_ATTEMPTS = 2

# Bump whenever pipeline BEHAVIOUR changes, so stored evaluation results from an
# older engine are recognised as stale instead of being silently mixed in.
ENGINE_VERSION = "3"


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
    reasons: list[str] = []
    while True:
        structure_problems = validate_plan_structure(plan)
        if structure_problems:
            # malformed plan: do not execute it, hand the problems to the repair loop
            executed = plan
            verification = VerificationResult(
                False, "Invalid plan structure: " + "; ".join(structure_problems), hard_failure=True
            )
        else:
            executed = execute_plan(plan)
            verification = verify_plan_execution(executed)
        executed.repair_attempts = attempts
        executed.repair_reasons = list(reasons)

        if verification.is_valid or not verification.hard_failure or attempts >= MAX_REPAIR_ATTEMPTS:
            return executed, verification

        attempts += 1
        reasons.append(verification.reason[:300])
        try:
            plan = repair_plan(problem_text, executed, verification.reason)
        except (ValueError, KeyError, TypeError):
            # the repair response was unusable: report the original failure
            return executed, verification
        if not plan.is_solvable:
            return plan, None
