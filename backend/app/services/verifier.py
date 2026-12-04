# backend/app/services/verifier.py
from app.models.schemas import SolutionPlan


class VerificationResult:
    def __init__(
        self,
        is_valid: bool,
        reason: str = "",
        mismatch_details: str | None = None,
        hard_failure: bool = True,
    ):
        self.is_valid = is_valid
        self.reason = reason
        self.mismatch_details = mismatch_details
        # hard_failure=True: there is no usable computed answer at all.
        # hard_failure=False: the engine DID produce an answer, but the LLM's
        # independent claim disagreed (or could not be compared) - the answer
        # is still shown, flagged with reduced confidence.
        self.hard_failure = hard_failure


def verify_plan_execution(plan: SolutionPlan) -> VerificationResult:
    """Pure decision logic over what the sandbox already computed.

    The comparison between the engine's answer and the LLM's claim happens
    INSIDE the sandbox worker (the claim is LLM-generated text, so it is
    never parsed or evaluated in the API process)."""
    if not plan.is_solvable:
        return VerificationResult(False, f"Marked unsolvable: {plan.clarification_needed}", hard_failure=True)
    if not plan.steps:
        return VerificationResult(False, "No steps were generated.", hard_failure=True)

    # Report the FIRST step that actually failed: the engine stops at the
    # first error, so later steps keep result=None.
    failed_step = next(
        (s for s in plan.steps if s.result is not None and s.result.startswith("ERROR")),
        None,
    )
    if failed_step is not None:
        return VerificationResult(
            False,
            f"Execution failed at step {failed_step.step_id}: {failed_step.result}",
            hard_failure=True,
        )

    if plan.unresolved_final_vars:
        missing = ", ".join(plan.unresolved_final_vars)
        return VerificationResult(
            False,
            f"The declared final answer variable(s) {missing} did not exist after execution, so the answer is "
            "incomplete. Assign each requested value to a variable with exactly that name.",
            hard_failure=True,
        )

    last_step = plan.steps[-1]
    if last_step.result is None:
        return VerificationResult(False, f"Step {last_step.step_id} produced no result.", hard_failure=True)

    if plan.self_check_status == "mismatch":
        return VerificationResult(
            False,
            "Mismatch between LLM's stated answer and the deterministically executed result.",
            mismatch_details=plan.self_check_detail,
            hard_failure=False,
        )
    if plan.self_check_status == "unavailable":
        return VerificationResult(
            False,
            "Could not verify LLM's claimed answer against engine output.",
            mismatch_details=plan.self_check_detail,
            hard_failure=False,
        )

    if plan.self_check_status == "match":
        return VerificationResult(True, "All steps executed successfully and final answer matches LLM's independent claim.")
    return VerificationResult(True, "All steps executed successfully; no independent claim was available to compare.")


def confidence_status(plan: SolutionPlan, verification: "VerificationResult | None") -> str | None:
    """What the UI may say about an answer:
    cross_checked      - the model's independent claim was compared and matched
    computed_unchecked - computed fine, but there was no claim to compare against
    warning            - the claim disagreed with (or could not be compared to) the computation"""
    if verification is None or (verification.hard_failure and not verification.is_valid):
        return None
    if not verification.is_valid:
        return "warning"
    return "cross_checked" if plan.self_check_status == "match" else "computed_unchecked"
