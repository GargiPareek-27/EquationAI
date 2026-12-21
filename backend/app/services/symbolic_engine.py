# backend/app/services/symbolic_engine.py
"""Executes a plan's steps in an isolated worker process and copies the
results back onto the plan."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from app.models.schemas import FinalAnswer, SolutionPlan

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_TIMEOUT_SECONDS = float(os.getenv("EQUATIONAI_EXEC_TIMEOUT", "20"))
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _worker_env() -> dict:
    """Minimal environment for the worker: crucially NO API keys."""
    env = {"PYTHONIOENCODING": "utf-8"}
    for key in ("PATH", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP", "LANG"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def parse_final_vars(final_answer_variable: str | None) -> list[str]:
    """'l, w' -> ['l', 'w']; anything that isn't a plain identifier is dropped."""
    if not final_answer_variable:
        return []
    names = [n.strip() for n in re.split(r"[,\s]+", final_answer_variable) if n.strip()]
    return [n for n in names if _IDENTIFIER.match(n)]


def _run_worker(request: dict, timeout: float) -> tuple[list[dict], str | None]:
    """Returns (events, abort_reason). abort_reason is set when the process
    timed out or died before finishing."""
    cmd = [sys.executable, "-E", "-m", "app.services.sandbox_worker"]
    try:
        proc = subprocess.run(
            cmd,
            input=json.dumps(request),
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(BACKEND_DIR),
            env=_worker_env(),
        )
        stdout, abort = proc.stdout, None
        if proc.returncode != 0:
            abort = "the sandbox process was terminated (likely exceeded its memory or CPU limit)"
    except subprocess.TimeoutExpired as e:
        raw = e.stdout or ""
        stdout = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        abort = f"timed out after {timeout:g}s"

    events = []
    for line in stdout.splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events, abort


def execute_plan(plan: SolutionPlan, timeout: float | None = None, grading: bool = False) -> SolutionPlan:
    timeout = DEFAULT_TIMEOUT_SECONDS if timeout is None else timeout

    # reset everything the engine is responsible for
    for step in plan.steps:
        step.result = None
        step.result_latex = None
    plan.final_answers = []
    plan.self_check_status = None
    plan.self_check_detail = None
    plan.unresolved_final_vars = []
    plan.verification_status = None

    request = {
        "steps": [{"code": s.sympy_expr} for s in plan.steps],
        "final_vars": parse_final_vars(plan.final_answer_variable),
        "expected": plan.expected_final_answer_sympy,
        "grading": grading,
    }
    events, abort = _run_worker(request, timeout)

    finished = 0
    for event in events:
        kind = event.get("type")
        if kind == "step" and 0 <= event.get("index", -1) < len(plan.steps):
            step = plan.steps[event["index"]]
            step.result = event.get("result")
            step.result_latex = event.get("latex")
            finished += 1
        elif kind == "final":
            plan.unresolved_final_vars = list(event.get("missing", []))
            plan.final_answers = [
                FinalAnswer(label=a["name"], value=a["value"], value_latex=a.get("latex"),
                            units=plan.final_answer_units)
                for a in event.get("answers", [])
            ]
        elif kind == "self_check":
            plan.self_check_status = event.get("status")
            plan.self_check_detail = event.get("detail")

    if abort and finished < len(plan.steps) and not any(
        s.result and s.result.startswith("ERROR") for s in plan.steps
    ):
        plan.steps[finished].result = f"ERROR: {abort}"
    return plan


def answer_text(plan: SolutionPlan) -> str | None:
    """The plan's final answer as one expression string (used by the eval harness)."""
    if plan.final_answers:
        if len(plan.final_answers) == 1:
            return plan.final_answers[0].value
        return "(" + ", ".join(a.value for a in plan.final_answers) + ")"
    return plan.steps[-1].result if plan.steps else None


def grade_plan(plan: SolutionPlan, truth_text: str, timeout: float | None = None) -> str:
    """Grades the engine's actual answer OBJECT against a ground-truth expression.

    The plan is re-executed in the sandbox and compared there, so nothing is lost by printing the answer and parsing
    it again (a plan that used a plain symbol named `I` prints exactly like the imaginary unit). The ground truth is
    evaluated in a fresh namespace, and symbol assumptions are ignored. Returns 'match', 'mismatch' or 'unavailable'
    (the plan did not execute, or its declared answers do not exist)."""
    candidate = plan.model_copy(deep=True)
    candidate.expected_final_answer_sympy = truth_text
    execute_plan(candidate, timeout=timeout, grading=True)
    failed = any(s.result is not None and s.result.startswith("ERROR") for s in candidate.steps)
    if failed or candidate.unresolved_final_vars or not candidate.steps:
        return "unavailable"
    return candidate.self_check_status or "unavailable"
