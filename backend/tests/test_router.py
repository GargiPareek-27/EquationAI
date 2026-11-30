# backend/tests/test_router.py
import pytest
from fastapi.testclient import TestClient
from google.genai.errors import ClientError, ServerError

from app.main import app
from app.models.schemas import SolutionPlan, Step
from app.rate_limiter import limiter
from app.routers import solve as solve_router
from app.services.pipeline import solve_with_repair as real_solve
from app.services.verifier import VerificationResult

client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset_limiter():
    limiter.reset()
    yield
    limiter.reset()


def _plan():
    return SolutionPlan(problem_type="algebra", is_solvable=True,
                        steps=[Step(step_id=1, description_latex="s", sympy_expr="1", operation_type="t", result="1")])


def test_success(monkeypatch):
    monkeypatch.setattr(solve_router, "solve_with_repair",
                        lambda t: (_plan(), VerificationResult(True, "ok")))
    r = client.post("/api/solve", json={"problem_text": "1+0"})
    assert r.status_code == 200 and r.json()["steps"][0]["result"] == "1"


def test_unsolvable_is_returned_as_clarification(monkeypatch):
    p = SolutionPlan(problem_type="algebra", is_solvable=False, clarification_needed="need more")
    monkeypatch.setattr(solve_router, "solve_with_repair", lambda t: (p, None))
    r = client.post("/api/solve", json={"problem_text": "Find x."})
    assert r.status_code == 200 and r.json()["clarification_needed"] == "need more"


def test_hard_failure_is_500(monkeypatch):
    monkeypatch.setattr(solve_router, "solve_with_repair",
                        lambda t: (_plan(), VerificationResult(False, "Execution failed at step 2", hard_failure=True)))
    r = client.post("/api/solve", json={"problem_text": "x"})
    assert r.status_code == 500 and "step 2" in r.json()["detail"]


def test_soft_mismatch_returns_answer_with_warning(monkeypatch):
    monkeypatch.setattr(solve_router, "solve_with_repair",
                        lambda t: (_plan(), VerificationResult(False, "Mismatch", mismatch_details="LLM claimed 29",
                                                               hard_failure=False)))
    r = client.post("/api/solve", json={"problem_text": "x"})
    assert r.status_code == 200
    assert "Mismatch" in r.json()["verification_warning"] and "LLM claimed 29" in r.json()["verification_warning"]


def test_quota_exhausted_is_503(monkeypatch):
    def boom(t):
        raise ClientError(429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota"}})

    monkeypatch.setattr(solve_router, "solve_with_repair", boom)
    r = client.post("/api/solve", json={"problem_text": "x"})
    assert r.status_code == 503 and "daily" in r.json()["detail"]


@pytest.mark.parametrize("code", [503, 504])
def test_overloaded_model_is_a_clear_503_not_a_parsing_error(monkeypatch, code):
    def boom(t):
        raise ServerError(code, {"error": {"status": "UNAVAILABLE", "message": "high demand"}})

    monkeypatch.setattr(solve_router, "solve_with_repair", boom)
    r = client.post("/api/solve", json={"problem_text": "x"})
    assert r.status_code == 503
    assert "temporarily overloaded" in r.json()["detail"]


@pytest.mark.parametrize("body", [{"problem_text": ""}, {"problem_text": "   "}, {"problem_text": "a" * 1001}, {}])
def test_input_validation(body):
    assert client.post("/api/solve", json=body).status_code == 422


def test_rate_limit(monkeypatch):
    monkeypatch.setattr(solve_router, "solve_with_repair",
                        lambda t: (_plan(), VerificationResult(True, "ok")))
    codes = [client.post("/api/solve", json={"problem_text": "1+0"}).status_code for _ in range(6)]
    assert codes == [200] * 5 + [429]


def test_full_stack_with_scripted_llm(monkeypatch):
    """Router -> pipeline -> sandbox worker -> verifier, only the LLM faked."""
    from app.services import pipeline
    monkeypatch.setattr(solve_router, "solve_with_repair", real_solve)
    good = SolutionPlan(
        problem_type="algebra", is_solvable=True, final_answer_variable="length_val, width_val",
        final_answer_units="meters", expected_final_answer_sympy="(8, 5)",
        steps=[Step(step_id=i + 1, description_latex="s", sympy_expr=e, operation_type="t") for i, e in enumerate([
            "w, l = symbols('w l', positive=True)",
            "solution = solve((Eq(l, w + 3), Eq(2*(l + w), 26)), (l, w))",
            "length_val = solution[l]", "width_val = solution[w]"])])
    monkeypatch.setattr(pipeline, "parse_problem_to_plan", lambda t: good)
    r = client.post("/api/solve", json={"problem_text": "garden"})
    body = r.json()
    assert r.status_code == 200
    assert [(a["label"], a["value"], a["units"]) for a in body["final_answers"]] == [
        ("length_val", "8", "meters"), ("width_val", "5", "meters")]
    assert body["verification_warning"] is None
    assert body["steps"][2]["result_latex"] == "8"
