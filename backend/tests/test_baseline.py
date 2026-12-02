# backend/tests/test_baseline.py
import json
import pytest

from evaluation import run_baseline as rb


class _Reply:
    def __init__(self, payload):
        self.text = json.dumps(payload)


def fake_model(payload):
    return lambda **kwargs: _Reply(payload)


CASE = {"id": "x", "category": "c", "problem": "p", "expected_answer": "5/14"}
UNSOLVABLE = {"id": "u", "category": "c", "problem": "Find x.", "expected_answer": None, "expect_unsolvable": True}


@pytest.mark.parametrize("case,solvable,answer,ok", [
    (CASE, True, "5/14", True),
    (CASE, True, "Rational(5, 14)", True),
    (CASE, True, "0.357143", True),
    (CASE, True, "0.36", False),              # too coarse for the tolerance
    (CASE, True, "6/14", False),
    (CASE, False, "", False),                 # called a solvable problem unsolvable
    (CASE, True, "", False),                  # no answer
    (CASE, True, "__import__('os')", False),  # model text is never executed
    (UNSOLVABLE, False, "", True),
    (UNSOLVABLE, True, "5", False),           # answered an unsolvable problem
])
def test_score(case, solvable, answer, ok):
    assert rb.score(case, solvable, answer) is ok


def test_ask_baseline_parses_reply(monkeypatch):
    monkeypatch.setattr(rb, "_generate_with_retry", fake_model({"solvable": True, "answer": "15"}))
    out = rb.ask_baseline("p")
    assert out["solvable"] is True and out["answer"] == "15" and out["latency_seconds"] >= 0


def test_run_single_records_errors_instead_of_crashing(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("quota")

    monkeypatch.setattr(rb, "_generate_with_retry", boom)
    result = rb.run_single(CASE)
    assert result["status"] == "ERROR" and "quota" in result["error"]


def test_run_single_scores_a_completed_answer(monkeypatch):
    monkeypatch.setattr(rb, "_generate_with_retry", fake_model({"solvable": True, "answer": "5/14"}))
    result = rb.run_single(CASE)
    assert result["status"] == "COMPLETED" and result["test_passed"] is True


def _results(passes):
    return {pid: {"id": pid, "status": "COMPLETED", "test_passed": ok, "solvable": True,
                  "answer": "1", "latency_seconds": 2.0} for pid, ok in passes.items()}


def test_comparison_report_counts_each_outcome(monkeypatch):
    ids = [t["id"] for t in rb.TEST_PROBLEMS[:4]]
    engine = {ids[0]: True, ids[1]: True, ids[2]: False, ids[3]: False}
    baseline = {ids[0]: True, ids[1]: False, ids[2]: True, ids[3]: False}
    engine_results = {pid: {"id": pid, "status": "COMPLETED", "test_passed": ok} for pid, ok in engine.items()}
    report = rb.build_comparison_report(engine_results, _results(baseline))
    assert "| Both correct | 1 |" in report
    assert "| Only EquationAI correct | 1 |" in report
    assert "| Only the plain model correct | 1 |" in report
    assert "| Both wrong | 1 |" in report
    assert "**2 / 4**" in report
    assert "Where only the plain model was right" in report  # shown even when it favours the baseline


def test_report_skips_problems_missing_on_either_side():
    ids = [t["id"] for t in rb.TEST_PROBLEMS[:2]]
    engine_results = {ids[0]: {"id": ids[0], "status": "COMPLETED", "test_passed": True}}
    report = rb.build_comparison_report(engine_results, _results({ids[0]: True, ids[1]: True}))
    assert "**Problems compared:** 1 of" in report


def test_rescore_regrades_without_calls(tmp_path, monkeypatch):
    stored = {"prob_01": {"id": "prob_01", "status": "COMPLETED", "solvable": True, "answer": "5/14", "test_passed": False}}
    path = tmp_path / "b.json"
    path.write_text(json.dumps(stored))
    monkeypatch.setattr(rb, "BASELINE_FILE", str(path))
    rb.rescore()
    assert json.loads(path.read_text())["prob_01"]["test_passed"] is True
