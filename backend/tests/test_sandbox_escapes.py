# backend/tests/test_sandbox_escapes.py
"""Known escape techniques, run end-to-end through the real worker process.
Each payload must either be rejected or fail - and must never have an effect."""
import os
import sys
import pytest

from app.models.schemas import SolutionPlan, Step
from app.services.symbolic_engine import _worker_env, execute_plan

MARKER = "/tmp/equationai_escape_marker"

ESCAPES = [
    # classic object-introspection chains
    "().__class__.__bases__[0].__subclasses__()",
    "[c for c in ().__class__.__base__.__subclasses__()]",
    "integrate.__globals__",
    "x = Symbol('a')._assumptions",
    # SymPy's eval-based string parser (the sandbox's real weak spot before)
    f"simplify(\"__import__('os').system('touch {MARKER}')\")",
    f"S(\"__import__('os').system('touch {MARKER}')\")",
    f"Eq(1, \"__import__('os').system('touch {MARKER}')\")",
    "sympify('1+1')",
    "parse_expr('1+1')",
    "lambdify(x, x)",
    # module access
    "utilities.misc.os.system('echo hi')",
    "core.sympify.sympify('1')",
    # format-string / f-string tricks
    "'{0.__class__}'.format(Symbol('a'))",
    "f'{Symbol(\"a\").__class__}'",
    # builtins that must not exist
    "open('/etc/passwd')",
    "__import__('os')",
    "eval('1+1')",
    "exec('x=1')",
    "getattr(Symbol('a'), 'name')",
    "type(1)",
    "globals()",
    # statements
    "import os",
    "class A:\n    pass",
    "with open('x') as f:\n    pass",
]


@pytest.mark.parametrize("payload", ESCAPES)
def test_escape_payload_is_blocked(payload):
    if os.path.exists(MARKER):
        os.remove(MARKER)
    plan = SolutionPlan(
        problem_type="algebra", is_solvable=True,
        steps=[
            Step(step_id=1, description_latex="s", sympy_expr="x = symbols('x')", operation_type="t"),
            Step(step_id=2, description_latex="s", sympy_expr=payload, operation_type="t"),
            Step(step_id=3, description_latex="s", sympy_expr="1 + 1", operation_type="t"),
        ],
    )
    executed = execute_plan(plan)
    assert executed.steps[1].result is not None and executed.steps[1].result.startswith("ERROR"), executed.steps[1].result
    assert executed.steps[2].result is None  # execution stopped
    assert not os.path.exists(MARKER)


def test_llm_claimed_answer_is_never_executed():
    if os.path.exists(MARKER):
        os.remove(MARKER)
    plan = SolutionPlan(
        problem_type="arithmetic", is_solvable=True, final_answer_variable="a",
        expected_final_answer_sympy=f"__import__('os').system('touch {MARKER}')",
        steps=[Step(step_id=1, description_latex="s", sympy_expr="a = 2 + 3", operation_type="t")],
    )
    executed = execute_plan(plan)
    assert executed.final_answers[0].value == "5"
    assert executed.self_check_status == "unavailable"
    assert not os.path.exists(MARKER)


def test_worker_environment_has_no_api_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret")
    env = _worker_env()
    assert "GEMINI_API_KEY" not in env
    assert "super-secret" not in env.values()


def test_infinite_loop_times_out():
    plan = SolutionPlan(
        problem_type="algebra", is_solvable=True,
        steps=[
            Step(step_id=1, description_latex="s", sympy_expr="a = 1", operation_type="t"),
            Step(step_id=2, description_latex="s", sympy_expr="while True:\n    a = a + 1", operation_type="t"),
            Step(step_id=3, description_latex="s", sympy_expr="a", operation_type="t"),
        ],
    )
    executed = execute_plan(plan, timeout=4)
    assert executed.steps[0].result == "1"
    assert "timed out" in executed.steps[1].result
    assert executed.steps[1].result.startswith("ERROR")


@pytest.mark.skipif(sys.platform == "win32", reason="memory limits use POSIX rlimit")
def test_memory_bomb_is_contained():
    plan = SolutionPlan(
        problem_type="algebra", is_solvable=True,
        steps=[Step(step_id=1, description_latex="s", sympy_expr="big = [0] * (10**10)", operation_type="t")],
    )
    executed = execute_plan(plan, timeout=20)
    assert executed.steps[0].result.startswith("ERROR")
