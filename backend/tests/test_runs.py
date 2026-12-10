# backend/tests/test_runs.py
import json
import os

import pytest

from evaluation import run_baseline as rb
from evaluation import run_evaluation as ev
from evaluation import runs

PROBLEMS = [{"id": f"p{i}", "category": "c" if i < 2 else "d"} for i in range(4)]


def make_run(passes, meta=None, status="COMPLETED"):
    return {f"p{i}": {"id": f"p{i}", "status": status, "test_passed": ok, "run_meta": meta or {"prompt_sha": "a"}}
            for i, ok in enumerate(passes)}


@pytest.fixture
def runs_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "RUNS_DIR", str(tmp_path / "runs"))
    return tmp_path / "runs"


@pytest.fixture(autouse=True)
def _back_to_dev():
    yield
    rb.configure_suite("dev")


# ---- storage -----------------------------------------------------------------------

def test_run_one_is_the_main_file_and_later_runs_are_separate(runs_dir):
    assert runs.run_path("stress", "engine", 1, "/x/main.json") == "/x/main.json"
    path = runs.run_path("stress", "engine", 2, "/x/main.json")
    assert path == os.path.join(str(runs_dir), "stress_engine_run2.json") and runs_dir.exists()


def test_load_all_runs_merges_main_and_extra_files_in_order(tmp_path, runs_dir):
    main = tmp_path / "main.json"
    main.write_text(json.dumps(make_run([1, 1, 1, 1])))
    runs_dir.mkdir()
    (runs_dir / "stress_engine_run3.json").write_text(json.dumps(make_run([1, 1, 0, 1])))
    (runs_dir / "stress_engine_run2.json").write_text(json.dumps(make_run([1, 0, 1, 1])))
    (runs_dir / "stress_baseline_run2.json").write_text(json.dumps(make_run([0, 0, 0, 0])))   # other system: ignored
    (runs_dir / "dev_engine_run2.json").write_text(json.dumps(make_run([0, 0, 0, 0])))        # other suite: ignored
    loaded = runs.load_all_runs("stress", "engine", str(main))
    assert list(loaded) == [1, 2, 3]
    assert loaded[3]["p2"]["test_passed"] == 0


def test_partial_runs_are_excluded_not_hidden():
    complete = make_run([1, 1, 1, 1])
    partial = {"p0": complete["p0"]}
    kept, dropped = runs.complete_runs({1: complete, 2: partial}, [p["id"] for p in PROBLEMS])
    assert list(kept) == [1] and dropped == [2]


# ---- the report -----------------------------------------------------------------------

def test_report_shows_per_run_scores_mean_range_and_gap():
    engine = {1: make_run([1, 1, 1, 1]), 2: make_run([1, 1, 1, 0]), 3: make_run([1, 1, 1, 1])}
    base = {1: make_run([1, 0, 0, 1]), 2: make_run([1, 1, 0, 1]), 3: make_run([1, 0, 0, 0])}
    report = runs.build_consistency_report("Suite", PROBLEMS, engine, base)
    assert "| 1 | 4 / 4 | 2 / 4 |" in report and "| 2 | 3 / 4 | 3 / 4 |" in report
    assert "mean 3.7 / 4, range 3 to 4" in report and "mean 2.0 / 4, range 1 to 3" in report
    assert "+2, +0, +3" in report                        # EquationAI minus plain model, per run


def test_report_lists_unstable_and_failing_problems_with_counts():
    engine = {1: make_run([1, 1, 1, 1]), 2: make_run([1, 1, 1, 0]), 3: make_run([1, 1, 1, 1])}
    base = {1: make_run([1, 0, 0, 1]), 2: make_run([1, 0, 0, 1]), 3: make_run([1, 0, 0, 1])}
    report = runs.build_consistency_report("Suite", PROBLEMS, engine, base)
    assert "| p3 | d | 2 / 3 | 3 / 3 |" in report          # engine unstable
    assert "| p1 | c | 3 / 3 | 0 / 3 |" in report          # baseline fails every time
    assert "| p0 |" not in report                           # solved every time by both: not listed
    assert "**Unstable** (right in some runs, wrong in others): EquationAI 1 problem(s), plain model 0 problem(s)" in report


def test_report_says_so_when_nothing_failed():
    ok = {1: make_run([1, 1, 1, 1]), 2: make_run([1, 1, 1, 1])}
    assert "None: every problem was solved in every run" in runs.build_consistency_report("S", PROBLEMS, ok, ok)


def test_report_warns_when_runs_come_from_different_configurations():
    engine = {1: make_run([1, 1, 1, 1], meta={"prompt_sha": "a"}), 2: make_run([1, 1, 1, 1], meta={"prompt_sha": "b"})}
    report = runs.build_consistency_report("S", PROBLEMS, engine, {})
    assert "2 different configurations" in report and "not repeats of one experiment" in report


def test_report_excludes_unfinished_runs_and_says_so():
    engine = {1: make_run([1, 1, 1, 1]), 2: {"p0": make_run([1, 1, 1, 1])["p0"]}}
    report = runs.build_consistency_report("S", PROBLEMS, engine, {})
    assert "run(s) 2 did not finish every problem" in report and "**1** complete run(s)" in report


def test_report_never_claims_a_confidence_interval_from_pooled_runs():
    report = runs.build_consistency_report("S", PROBLEMS, {1: make_run([1, 1, 1, 1])}, {1: make_run([1, 1, 1, 1])})
    assert "not independent samples" in report


# ---- extra runs never touch the main results or report -------------------------------------

def _stub_engine(monkeypatch, tmp_path, status="COMPLETED", error=""):
    cases = ev.TEST_PROBLEMS[:2]
    monkeypatch.setattr(ev, "TEST_PROBLEMS", cases)
    monkeypatch.setattr(ev, "RESULTS_FILE", str(tmp_path / "main.json"))
    monkeypatch.setattr(ev, "REPORT_FILE", str(tmp_path / "EVAL.md"))
    monkeypatch.setattr(ev, "DELAY_BETWEEN_CALLS_SECONDS", 0)
    calls = []

    def fake(case):
        calls.append(case["id"])
        out = {"id": case["id"], "category": "c", "status": status, "test_passed": True, "needs_manual_review": False,
               "is_solvable": True, "self_check_status": None, "run_meta": ev.current_meta()}
        if status == "ERROR":
            out["error"] = error
        return out

    monkeypatch.setattr(ev, "run_single_test", fake)
    return cases, calls


def test_extra_engine_run_writes_its_own_file_and_leaves_main_and_report_alone(tmp_path, runs_dir, monkeypatch):
    cases, calls = _stub_engine(monkeypatch, tmp_path)
    assert ev.run_extra(2) is True
    assert (runs_dir / "engine_run2.json").exists() is False and (runs_dir / f"{ev.SUITE_NAME}_engine_run2.json").exists()
    assert not (tmp_path / "main.json").exists() and not (tmp_path / "EVAL.md").exists()
    assert ev.RESULTS_FILE == str(tmp_path / "main.json")          # restored afterwards
    assert calls == [c["id"] for c in cases]


def test_extra_run_resumes_from_its_own_file(tmp_path, runs_dir, monkeypatch):
    cases, calls = _stub_engine(monkeypatch, tmp_path)
    ev.run_extra(2)
    calls.clear()
    ev.run_extra(2)
    assert calls == []                                              # everything already done in run 2


def test_quota_error_stops_the_chain_of_runs(tmp_path, runs_dir, monkeypatch, capsys):
    _stub_engine(monkeypatch, tmp_path, status="ERROR", error="429 RESOURCE_EXHAUSTED")
    started = []
    monkeypatch.setattr(ev, "run_extra", lambda k: started.append(k) or True)
    monkeypatch.setattr(ev, "run1_is_complete", lambda: True)
    ev.run_all(3)
    assert started == [] and "Stopping early" in capsys.readouterr().out


def test_run_all_runs_every_requested_run(tmp_path, runs_dir, monkeypatch):
    _stub_engine(monkeypatch, tmp_path)
    started = []
    monkeypatch.setattr(ev, "run_extra", lambda k: started.append(k) or True)
    monkeypatch.setattr(ev, "run1_is_complete", lambda: True)
    ev.run_all(3)
    assert started == [2, 3]


def test_extra_baseline_run_is_stored_apart_and_restored(tmp_path, runs_dir, monkeypatch):
    cases = rb.TEST_PROBLEMS[:2]
    monkeypatch.setattr(rb, "TEST_PROBLEMS", cases)
    monkeypatch.setattr(rb, "BASELINE_FILE", str(tmp_path / "base.json"))
    monkeypatch.setattr(rb, "REPORT_FILE", str(tmp_path / "BASELINE.md"))
    monkeypatch.setattr(rb, "DELAY_SECONDS", 0)
    monkeypatch.setattr(rb, "run_single", lambda c: {"id": c["id"], "status": "COMPLETED", "test_passed": True,
                                                     "solvable": True, "answer": "1", "run_meta": rb.baseline_meta()})
    assert rb.run_extra(2) is True
    assert (runs_dir / f"{rb.SUITE_NAME}_baseline_run2.json").exists()
    assert not (tmp_path / "base.json").exists() and not (tmp_path / "BASELINE.md").exists()
    assert rb.BASELINE_FILE == str(tmp_path / "base.json")


def test_header_lines_appear_in_the_report():
    report = runs.build_consistency_report("S", PROBLEMS, {1: make_run([1, 1, 1, 1])}, {},
                                           header_lines=["EquationAI - **Preregistration:** matches."])
    assert "EquationAI - **Preregistration:** matches." in report


def test_cli_writes_a_report_from_real_run_files(tmp_path, runs_dir, monkeypatch):
    """End to end: run files on disk -> `runs.py --suite stress` -> docs/CONSISTENCY_STRESS.md."""
    import sys
    stress = ev.SUITES["stress"]["problems"]
    ids = [p["id"] for p in stress]

    def full(pass_all=True, fail_one=None):
        return {i: {"id": i, "status": "COMPLETED", "test_passed": i != fail_one, "run_meta": None} for i in ids}

    main_engine, main_base = tmp_path / "engine_main.json", tmp_path / "base_main.json"
    main_engine.write_text(json.dumps(full())); main_base.write_text(json.dumps(full(fail_one=ids[0])))
    runs_dir.mkdir()
    (runs_dir / "stress_engine_run2.json").write_text(json.dumps(full(fail_one=ids[1])))
    monkeypatch.setattr(ev, "RESULTS_FILE", str(main_engine))
    monkeypatch.setattr(rb, "BASELINE_FILE", str(main_base))
    monkeypatch.setattr(rb, "configure_suite", lambda name: None)   # keep the file paths patched above
    fake_eval_dir = tmp_path / "repo" / "backend" / "evaluation"      # mirrors the real layout: docs/ is two levels up
    fake_eval_dir.mkdir(parents=True)
    monkeypatch.setattr(runs, "HERE", str(fake_eval_dir))
    monkeypatch.setattr(sys, "argv", ["runs.py", "--suite", "stress"])
    monkeypatch.setattr(ev, "RESULTS_FILE", str(main_engine))
    runs.main()
    text = (tmp_path / "repo" / "docs" / "CONSISTENCY_STRESS.md").read_text(encoding="utf-8")   # docs/ was created for us
    assert "**2** complete run(s)" in text and "Across runs" in text


def test_script_can_be_launched_the_way_users_launch_it():
    """`python evaluation/runs.py` must find the evaluation package (it once crashed with ModuleNotFoundError).
    An unknown suite is used so the run stops right after the imports, without writing any report."""
    import subprocess
    import sys
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {**os.environ, "GEMINI_API_KEY": "dummy-key-for-tests"}
    for script in ("evaluation/runs.py", "evaluation/run_evaluation.py", "evaluation/run_baseline.py"):
        done = subprocess.run([sys.executable, script, "--suite", "does-not-exist"], cwd=backend, env=env,
                              capture_output=True, text=True, timeout=120)
        assert done.returncode != 0
        assert "ModuleNotFoundError" not in done.stderr, f"{script}: {done.stderr[-300:]}"


# ---- the guard that stops --runs from silently measuring a NEW run 1 -------------------------

def test_extra_runs_refuse_to_start_when_run_one_is_missing(tmp_path, runs_dir, monkeypatch):
    cases, calls = _stub_engine(monkeypatch, tmp_path)           # main.json does not exist
    with pytest.raises(SystemExit) as stop:
        ev.run_all(3)
    message = str(stop.value)
    assert "run 1" in message and "NEW run 1" in message and "--allow-incomplete-run1" in message
    assert calls == [] and not (tmp_path / "main.json").exists()   # nothing was measured, nothing was written


def test_extra_runs_refuse_when_run_one_is_only_partly_done(tmp_path, runs_dir, monkeypatch):
    cases, calls = _stub_engine(monkeypatch, tmp_path)
    (tmp_path / "main.json").write_text(json.dumps({cases[0]["id"]: {
        "id": cases[0]["id"], "status": "COMPLETED", "run_meta": ev.current_meta()}}))
    with pytest.raises(SystemExit):
        ev.run_all(2)
    assert calls == []


def test_extra_runs_refuse_when_run_one_came_from_another_configuration(tmp_path, runs_dir, monkeypatch):
    cases, calls = _stub_engine(monkeypatch, tmp_path)
    (tmp_path / "main.json").write_text(json.dumps({c["id"]: {
        "id": c["id"], "status": "COMPLETED", "run_meta": {"prompt_sha": "stale"}} for c in cases}))
    with pytest.raises(SystemExit):
        ev.run_all(2)


def test_extra_runs_proceed_when_run_one_is_complete_and_current(tmp_path, runs_dir, monkeypatch):
    cases, calls = _stub_engine(monkeypatch, tmp_path)
    (tmp_path / "main.json").write_text(json.dumps({c["id"]: {
        "id": c["id"], "category": "c", "status": "COMPLETED", "test_passed": True, "needs_manual_review": False,
        "is_solvable": True, "self_check_status": None, "run_meta": ev.current_meta()} for c in cases}))
    ev.run_all(2)
    assert (runs_dir / f"{ev.SUITE_NAME}_engine_run2.json").exists()
    assert calls == [c["id"] for c in cases]                       # only run 2 measured anything


def test_override_flag_allows_creating_run_one_and_repeats_together(tmp_path, runs_dir, monkeypatch):
    cases, calls = _stub_engine(monkeypatch, tmp_path)
    ev.run_all(2, allow_incomplete_run1=True)
    assert (tmp_path / "main.json").exists() and (runs_dir / f"{ev.SUITE_NAME}_engine_run2.json").exists()


def test_a_single_run_never_needs_the_guard(tmp_path, runs_dir, monkeypatch):
    cases, calls = _stub_engine(monkeypatch, tmp_path)             # first-ever measurement of a suite
    ev.run_all(1)
    assert (tmp_path / "main.json").exists()


def test_baseline_has_the_same_guard(tmp_path, runs_dir, monkeypatch):
    monkeypatch.setattr(rb, "TEST_PROBLEMS", rb.TEST_PROBLEMS[:2])
    monkeypatch.setattr(rb, "BASELINE_FILE", str(tmp_path / "base.json"))
    monkeypatch.setattr(rb, "run_baseline", lambda *a, **k: pytest.fail("must not measure"))
    with pytest.raises(SystemExit) as stop:
        rb.run_all(3)
    assert "run_baseline.py" in str(stop.value) and "NEW run 1" in str(stop.value)
