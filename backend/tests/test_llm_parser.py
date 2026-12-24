# backend/tests/test_llm_parser.py
import json
from app.services import llm_parser

GOOD = {
    "problem_type": "arithmetic", "is_solvable": True, "variables": [],
    "steps": [{"step_id": 1, "description_latex": "s", "sympy_expr": "1+1", "operation_type": "t", "depends_on": [],
               "result": "HACKED", "result_latex": "HACKED"}],
    "final_answer_variable": "x",
    "final_answers": [{"label": "x", "value": "HACKED"}],
    "self_check_status": "match", "verification_warning": "none", "repair_attempts": 9,
}


def test_llm_cannot_prefill_server_side_fields(monkeypatch):
    monkeypatch.setattr(llm_parser, "_call_llm", lambda text, repair_note=None: json.dumps(GOOD))
    plan = llm_parser.parse_problem_to_plan("1+1")
    assert plan.steps[0].result is None and plan.steps[0].result_latex is None
    assert plan.final_answers == [] and plan.self_check_status is None
    assert plan.verification_warning is None and plan.repair_attempts == 0


def test_malformed_first_response_is_retried_once(monkeypatch):
    replies = iter(["not json", json.dumps(GOOD)])
    notes = []

    def fake(text, repair_note=None):
        notes.append(repair_note)
        return next(replies)

    monkeypatch.setattr(llm_parser, "_call_llm", fake)
    plan = llm_parser.parse_problem_to_plan("1+1")
    assert plan.is_solvable and notes[0] is None and "could not be parsed" in notes[1]


def test_repair_prompt_contains_steps_and_error(monkeypatch):
    seen = {}

    def fake(text, repair_note=None):
        seen["note"] = repair_note
        return json.dumps(GOOD)

    monkeypatch.setattr(llm_parser, "_call_llm", fake)
    failed = llm_parser._plan_from_text(json.dumps(GOOD))
    failed.steps[0].result = "ERROR: name 'z' is not defined"
    llm_parser.repair_plan("1+1", failed, "Execution failed at step 1: " + "e" * 1000)
    assert "1+1" in seen["note"] and "ERROR: name 'z'" in seen["note"]
    assert len(seen["note"]) < 2500  # error text is truncated


# --- transient Gemini errors -------------------------------------------------

import pytest
from google.genai import errors


class _FakeResponse:
    text = json.dumps(GOOD)
    candidates = []


def _server_error(code=503):
    return errors.ServerError(code, {"error": {"status": "UNAVAILABLE", "message": "high demand"}})


def test_transient_server_errors_are_retried(monkeypatch):
    sleeps, calls = [], {"n": 0}

    def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise _server_error()
        return _FakeResponse()

    monkeypatch.setattr(llm_parser.client.models, "generate_content", flaky)
    monkeypatch.setattr(llm_parser.time, "sleep", sleeps.append)
    assert llm_parser.parse_problem_to_plan("1+1").is_solvable
    assert calls["n"] == 3 and sleeps == list(llm_parser.RETRY_DELAYS_SECONDS)


def test_server_error_is_raised_after_retries_are_exhausted(monkeypatch):
    calls = {"n": 0}

    def always_down(**kwargs):
        calls["n"] += 1
        raise _server_error(504)

    monkeypatch.setattr(llm_parser.client.models, "generate_content", always_down)
    monkeypatch.setattr(llm_parser.time, "sleep", lambda s: None)
    with pytest.raises(errors.ServerError):
        llm_parser.parse_problem_to_plan("1+1")
    assert calls["n"] == len(llm_parser.RETRY_DELAYS_SECONDS) + 1


def test_quota_errors_are_not_retried(monkeypatch):
    calls = {"n": 0}

    def quota(**kwargs):
        calls["n"] += 1
        raise errors.ClientError(429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota"}})

    monkeypatch.setattr(llm_parser.client.models, "generate_content", quota)
    monkeypatch.setattr(llm_parser.time, "sleep", lambda s: pytest.fail("must not sleep on quota errors"))
    with pytest.raises(errors.ClientError):
        llm_parser.parse_problem_to_plan("1+1")
    assert calls["n"] == 1


# --- dropped connections are retried like 5xx errors -----------------------------------------------

import requests


@pytest.mark.parametrize("make_error", [
    lambda: ConnectionResetError(10054, "An existing connection was forcibly closed by the remote host"),
    lambda: TimeoutError("timed out"),
    lambda: requests.exceptions.ConnectionError("connection aborted"),
    lambda: __import__("httpx").ReadError("read failed"),
], ids=["reset", "timeout", "requests", "httpx"])
def test_network_faults_are_retried_and_then_succeed(monkeypatch, make_error):
    sleeps, calls = [], {"n": 0}

    def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise make_error()
        return _FakeResponse()

    monkeypatch.setattr(llm_parser.client.models, "generate_content", flaky)
    monkeypatch.setattr(llm_parser.time, "sleep", sleeps.append)
    assert llm_parser.parse_problem_to_plan("1+1").is_solvable
    assert calls["n"] == 3 and sleeps == list(llm_parser.RETRY_DELAYS_SECONDS)


def test_a_connection_that_never_recovers_is_raised_after_the_retries(monkeypatch):
    calls = {"n": 0}

    def down(**kwargs):
        calls["n"] += 1
        raise ConnectionResetError(10054, "forcibly closed")

    monkeypatch.setattr(llm_parser.client.models, "generate_content", down)
    monkeypatch.setattr(llm_parser.time, "sleep", lambda s: None)
    with pytest.raises(ConnectionResetError):
        llm_parser.parse_problem_to_plan("1+1")
    assert calls["n"] == len(llm_parser.RETRY_DELAYS_SECONDS) + 1


def test_client_errors_other_than_network_faults_are_still_not_retried(monkeypatch):
    calls = {"n": 0}

    def bad_request(**kwargs):
        calls["n"] += 1
        raise errors.ClientError(400, {"error": {"status": "INVALID_ARGUMENT", "message": "bad"}})

    monkeypatch.setattr(llm_parser.client.models, "generate_content", bad_request)
    monkeypatch.setattr(llm_parser.time, "sleep", lambda s: pytest.fail("must not sleep on a 4xx"))
    with pytest.raises(errors.ClientError):
        llm_parser.parse_problem_to_plan("1+1")
    assert calls["n"] == 1
