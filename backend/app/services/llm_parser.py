# backend/app/services/llm_parser.py
import json
import time
from google import genai
from google.genai import errors, types
from app.config import settings
from app.models.schemas import SolutionPlan
from app.prompts.system_prompts import MATH_PARSER_SYSTEM_PROMPT

client = genai.Client(
    api_key=settings.gemini_api_key,
    http_options=types.HttpOptions(timeout=60000),  # milliseconds, not seconds
)

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "problem_type": {"type": "string"},
        "is_solvable": {"type": "boolean"},
        "clarification_needed": {"type": "string", "nullable": True},
        "variables": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "description": {"type": "string"},
                    "domain": {"type": "string", "nullable": True},
                },
                "required": ["symbol", "description"],
            },
        },
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "step_id": {"type": "integer"},
                    "description_latex": {"type": "string"},
                    "sympy_expr": {"type": "string"},
                    "operation_type": {"type": "string"},
                    "depends_on": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["step_id", "description_latex", "sympy_expr", "operation_type", "depends_on"],
            },
        },
        "final_answer_variable": {"type": "string", "nullable": True},
        "final_answer_units": {"type": "string", "nullable": True},
        "expected_final_answer_sympy": {"type": "string", "nullable": True},
    },
    "required": ["problem_type", "is_solvable", "variables", "steps"],
}

MODEL_NAME = settings.gemini_model_name
MAX_ERROR_CHARS = 300

# Gemini answers 503 UNAVAILABLE ("high demand") and 504 DEADLINE_EXCEEDED
# during demand spikes. These are transient, so retry a couple of times with
# backoff before giving up. Quota errors (429) are NOT retried: a daily quota
# will not recover within seconds.
RETRY_DELAYS_SECONDS = (2.0, 6.0)


try:  # httpx ships with the Gemini SDK's dependencies, but never fail to import because of it
    import httpx
    _HTTPX_TRANSPORT_ERRORS: tuple = (httpx.TransportError,)
except ImportError:  # pragma: no cover
    _HTTPX_TRANSPORT_ERRORS = ()

# Dropped connections ("[WinError 10054] An existing connection was forcibly closed"), resets and timeouts are
# transient network faults, not answers: retry them like a 5xx. OSError covers ConnectionError, TimeoutError and the
# `requests` library's exceptions. HTTP 4xx errors (bad request, quota) are NOT in this set and are never retried.
TRANSIENT_ERRORS = (errors.ServerError, OSError, *_HTTPX_TRANSPORT_ERRORS)


def _generate_with_retry(**kwargs):
    for attempt, delay in enumerate((*RETRY_DELAYS_SECONDS, None)):
        try:
            return client.models.generate_content(**kwargs)
        except TRANSIENT_ERRORS:
            if delay is None:
                raise
            time.sleep(delay)


def _call_llm(problem_text: str, repair_note: str | None = None) -> str:
    """Makes one Gemini call. If repair_note is set, it's appended to the user
    content so the model can self-correct a previous failed response."""
    contents = problem_text if repair_note is None else f"{problem_text}\n\n{repair_note}"

    response = _generate_with_retry(
        model=MODEL_NAME,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=MATH_PARSER_SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=RESPONSE_SCHEMA,
            max_output_tokens=8192,
            temperature=0.0,
        ),
    )

    finish_reason = response.candidates[0].finish_reason if response.candidates else None
    if finish_reason is not None and str(finish_reason) == "MAX_TOKENS":
        raise ValueError(
            "LLM response was truncated (hit max_output_tokens limit) before completing. "
            "This problem likely requires more steps than the token budget allows."
        )

    return response.text.strip()


def _sanitize(plan: SolutionPlan) -> SolutionPlan:
    """The LLM may only describe a plan. Everything the engine is responsible
    for is cleared so a crafted response can never pre-fill results, answers
    or verification outcomes."""
    for step in plan.steps:
        step.result = None
        step.result_latex = None
    plan.final_answers = []
    plan.self_check_status = None
    plan.self_check_detail = None
    plan.verification_warning = None
    plan.unresolved_final_vars = []
    plan.verification_status = None
    plan.repair_attempts = 0
    plan.repair_reasons = []
    return plan


def _plan_from_text(raw_text: str) -> SolutionPlan:
    return _sanitize(SolutionPlan(**json.loads(raw_text)))


def _parse_with_one_retry(problem_text: str, base_note: str | None = None) -> SolutionPlan:
    raw_text = _call_llm(problem_text, repair_note=base_note)
    try:
        return _plan_from_text(raw_text)
    except Exception as first_error:
        retry_note = (
            (base_note + "\n\n" if base_note else "")
            + "SYSTEM: Your previous response could not be parsed as valid JSON "
            f"matching the required schema. Error: {first_error}. "
            "Re-emit ONLY the corrected JSON object, nothing else."
        )
        return _plan_from_text(_call_llm(problem_text, repair_note=retry_note))


def parse_problem_to_plan(problem_text: str) -> SolutionPlan:
    """Parses a problem into a SolutionPlan. On a malformed first response,
    retries once with the exact parse error appended."""
    return _parse_with_one_retry(problem_text)


def repair_plan(problem_text: str, failed_plan: SolutionPlan, error_message: str) -> SolutionPlan:
    """Execution-feedback repair: shows the model its own steps, what each one
    produced, and the error, and asks for a corrected complete plan."""
    steps_view = [
        {"step_id": s.step_id, "sympy_expr": s.sympy_expr, "result": s.result}
        for s in failed_plan.steps
    ]
    note = (
        "SYSTEM: Executing your previous plan failed. Your steps and what each produced:\n"
        f"{json.dumps(steps_view, indent=1)}\n"
        f"Error: {error_message[:MAX_ERROR_CHARS]}\n"
        "Fix the problem and re-emit the COMPLETE corrected JSON plan (all steps, "
        "final_answer_variable and expected_final_answer_sympy). Obey every rule in the "
        "instructions, especially the sandbox rules and explicit assignments."
    )
    return _parse_with_one_retry(problem_text, base_note=note)
