# backend/tests/test_analyze_agreement.py
import json

import pytest

from evaluation import analyze_agreement as aa
from evaluation import run_baseline as rb
from evaluation import run_evaluation as ev
from evaluation import runs

IDS = ["a", "b", "c", "d"]
TRUTH = {"a": "1", "b": "2", "c": "3", "d": "4"}


def engine_run(overrides=None, flags=None):
    """overrides: {id: wrong answer text}; flags: {id: self_check_status}."""
    overrides, flags = overrides or {}, flags or {}
    return {pid: {"id": pid, "status": "COMPLETED", "is_solvable": True,
                  "final_result": overrides.get(pid, TRUTH[pid]),
                  "test_passed": pid not in overrides,
                  "self_check_status": flags.get(pid, "match")} for pid in IDS}


def baseline_run(overrides=None):
    overrides = overrides or {}
    return {pid: {"id": pid, "status": "COMPLETED", "solvable": True,
                  "answer": overrides.get(pid, TRUTH[pid]), "test_passed": pid not in overrides} for pid in IDS}


def records(run_list, answer_of=aa.engine_answer, claim=aa._self_flag):
    return aa.collect({i + 1: r for i, r in enumerate(run_list)}, IDS, answer_of, claim)


def pick(recs, run, pid):
    return next(r for r in recs if r["run"] == run and r["id"] == pid)


# ---- answer matching ------------------------------------------------------------------------

@pytest.mark.parametrize("a,b,expected", [
    ("5/14", "0.357143", True),
    ("(8, 5)", "(8, 5)", True),
    ("(8, 5)", "(5, 8)", False),                      # order matters for tuples
    ("[pi/3, 5*pi/3]", "[5*pi/3, pi/3]", True),        # lists of roots do not
    ("2", "sqrt(38)/4", False),
    ("0.272198 (numerically approximated - closed-form not found)", "pi*log(2)/8", True),
    ("(unsolvable)", "(unsolvable)", True),
    ("(unsolvable)", "5", False),
    (None, None, True),
    (None, "5", False),
    ("not an expr(", "not an expr(", True),            # unparseable: identical text only
    ("not an expr(", "another(", False),
])
def test_answers_agree(a, b, expected):
    assert aa.answers_agree(a, b) is expected


def test_model_text_is_never_executed_while_matching():
    assert aa.answers_agree("__import__('os').system('echo hi')", "5") is False


# ---- the two behaviours the analysis exists to expose ---------------------------------------

def test_a_sporadic_error_is_flagged_by_agreement_and_nothing_else_is():
    runs_ = [engine_run(), engine_run({"b": "99"}), engine_run(), engine_run()]
    recs = records(runs_)
    outlier = pick(recs, 2, "b")
    assert not outlier["passed"] and outlier["agreement_flag"] and outlier["support"] == 0
    # the three correct answers to the same problem are NOT flagged by the one outlier
    assert not any(pick(recs, k, "b")["agreement_flag"] for k in (1, 3, 4))
    assert not any(r["agreement_flag"] for r in recs if r["passed"])


def test_a_systematic_error_is_invisible_to_agreement():
    runs_ = [engine_run({"c": "30"}) for _ in range(4)]          # same wrong answer every time
    recs = records(runs_)
    wrong = [r for r in recs if not r["passed"]]
    assert len(wrong) == 4 and not any(r["agreement_flag"] for r in wrong)
    assert all(r["support"] == 1.0 for r in wrong)


def test_self_claim_and_agreement_are_recorded_independently():
    runs_ = [engine_run(), engine_run({"b": "99"}, flags={"b": "mismatch"}), engine_run(), engine_run()]
    outlier = pick(records(runs_), 2, "b")
    assert outlier["self_flag"] is True and outlier["agreement_flag"] is True
    # a wrong answer the model's claim failed to flag, still caught by agreement
    runs_ = [engine_run(), engine_run({"b": "99"}, flags={"b": "match"}), engine_run(), engine_run()]
    outlier = pick(records(runs_), 2, "b")
    assert outlier["self_flag"] is False and outlier["agreement_flag"] is True


def test_a_correct_answer_with_a_wrong_claim_counts_as_a_false_alarm():
    runs_ = [engine_run(flags={"a": "mismatch"}), engine_run(), engine_run(), engine_run()]
    recs = records(runs_)
    hit, n = aa._rate(recs, "self_flag", True)
    assert (hit, n) == (1, 16)


def test_an_even_split_flags_both_camps():
    runs_ = [engine_run(), engine_run(), engine_run({"d": "40"}), engine_run({"d": "40"})]
    recs = records(runs_)
    assert all(pick(recs, k, "d")["agreement_flag"] for k in (1, 2, 3, 4))   # 1/3 support everywhere


def test_unsolvable_answers_are_compared_like_any_other_answer():
    runs_ = [{pid: {"id": pid, "status": "COMPLETED", "is_solvable": False, "test_passed": True,
                    "self_check_status": None} for pid in IDS} for _ in range(3)]
    recs = records(runs_)
    assert not any(r["agreement_flag"] for r in recs)


def test_baseline_records_carry_no_self_claim():
    recs = records([baseline_run(), baseline_run({"a": "7"}), baseline_run()], answer_of=aa.baseline_answer, claim=None)
    assert all(r["self_flag"] is None for r in recs)
    assert aa._rate(recs, "self_flag", True) == (0, 0)
    assert pick(recs, 2, "a")["agreement_flag"]


# ---- the report -----------------------------------------------------------------------------

def test_report_lists_every_wrong_engine_answer_with_both_flags():
    e = records([engine_run(), engine_run({"b": "99"}, flags={"b": "mismatch"}), engine_run(), engine_run({"c": "31"})])
    b = records([baseline_run({"a": "9"})] * 3, answer_of=aa.baseline_answer, claim=None)
    report = aa.build_report("Suite", e, b, 4, 3)
    assert "| 2 | b | yes | yes | 0% |" in report
    assert "| 4 | c | no | yes | 0% |" in report
    assert "every** run on 1 problem(s) (a)" in report
    assert "agreement detects sporadic errors, not systematic ones" in report
    assert "indication, not a measurement of recall" in report


def test_report_says_so_when_the_engine_never_erred():
    e = records([engine_run()] * 3)
    report = aa.build_report("Suite", e, records([baseline_run()] * 3, answer_of=aa.baseline_answer, claim=None), 3, 3)
    assert "None: every EquationAI answer in every run was correct." in report


def test_wilson_interval_is_honest_about_tiny_samples():
    lo, hi = aa.wilson(3, 3)
    assert 40 < lo < 50 and hi == 100.0           # 3 of 3 does NOT mean 100% recall
    assert aa.wilson(0, 0) == (0.0, 100.0)
    assert aa.wilson(0, 157)[1] < 3


# ---- command line, against the real layout ---------------------------------------------------

def _full(problems, wrong=None, engine=True):
    wrong = wrong or {}
    out = {}
    for p in problems:
        pid = p["id"]
        if engine:
            out[pid] = {"id": pid, "status": "COMPLETED", "is_solvable": True, "final_result": wrong.get(pid, "1"),
                        "test_passed": pid not in wrong, "self_check_status": "match", "run_meta": None}
        else:
            out[pid] = {"id": pid, "status": "COMPLETED", "solvable": True, "answer": wrong.get(pid, "1"),
                        "test_passed": pid not in wrong, "run_meta": None}
    return out


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    stress = ev.SUITES["stress"]["problems"]
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    monkeypatch.setattr(runs, "RUNS_DIR", str(runs_dir))
    monkeypatch.setattr(ev, "RESULTS_FILE", str(tmp_path / "engine.json"))
    monkeypatch.setattr(rb, "BASELINE_FILE", str(tmp_path / "base.json"))
    monkeypatch.setattr(rb, "configure_suite", lambda name: None)
    layout = tmp_path / "repo" / "backend" / "evaluation"
    layout.mkdir(parents=True)
    monkeypatch.setattr(aa, "__file__", str(layout / "analyze_agreement.py"))
    monkeypatch.setattr("sys.argv", ["analyze_agreement.py", "--suite", "stress"])
    return stress, tmp_path, runs_dir


def test_cli_writes_a_report_when_enough_runs_exist(fake_repo, capsys):
    stress, tmp_path, runs_dir = fake_repo
    first = stress[0]["id"]
    (tmp_path / "engine.json").write_text(json.dumps(_full(stress)))
    (runs_dir / "stress_engine_run2.json").write_text(json.dumps(_full(stress, wrong={first: "999"})))
    (runs_dir / "stress_engine_run3.json").write_text(json.dumps(_full(stress)))
    for name, path in (("base", tmp_path / "base.json"),):
        path.write_text(json.dumps(_full(stress, engine=False)))
    (runs_dir / "stress_baseline_run2.json").write_text(json.dumps(_full(stress, engine=False)))
    (runs_dir / "stress_baseline_run3.json").write_text(json.dumps(_full(stress, engine=False)))
    aa.main()
    text = (tmp_path / "repo" / "docs" / "VERIFICATION_STRESS.md").read_text(encoding="utf-8")
    assert f"| 2 | {first} |" in text and "Runs analysed: EquationAI 3, plain model 3" in text


def test_cli_refuses_with_fewer_than_three_runs(fake_repo):
    stress, tmp_path, runs_dir = fake_repo
    (tmp_path / "engine.json").write_text(json.dumps(_full(stress)))
    (tmp_path / "base.json").write_text(json.dumps(_full(stress, engine=False)))
    with pytest.raises(SystemExit) as stop:
        aa.main()
    assert "at least 3 complete runs" in str(stop.value)


def test_script_launches_the_way_users_launch_it():
    import os
    import subprocess
    import sys
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    done = subprocess.run([sys.executable, "evaluation/analyze_agreement.py", "--suite", "does-not-exist"],
                          cwd=backend, env={**os.environ, "GEMINI_API_KEY": "dummy-key-for-tests"},
                          capture_output=True, text=True, timeout=120)
    assert done.returncode != 0 and "ModuleNotFoundError" not in done.stderr


def test_cascade_keeps_recall_and_clears_false_alarms_that_agreement_clears():
    # run 2 is wrong AND claimed; run 1 is right but wrongly claimed (a false alarm of the claim only)
    runs_ = [engine_run(flags={"a": "mismatch"}), engine_run({"b": "99"}, flags={"b": "mismatch"}), engine_run(), engine_run()]
    recs = records(runs_)
    report = aa.build_report("Suite", recs, records([baseline_run()] * 3, answer_of=aa.baseline_answer, claim=None), 4, 3)
    assert "| **Cascade**: self-claim triggers, agreement confirms | 1 / 1 (100%" in report   # the wrong answer: both flags
    assert "| Self-claim | 1 / 1 (100%, 95% interval 21 to 100%) | 1 / 15 " in report         # the claim alone false-alarmed once
    assert "| **Cascade**: self-claim triggers, agreement confirms | 1 / 1 (100%, 95% interval 21 to 100%) | 0 / 15 " in report
    assert "**2 of 16 (12%)**" in report                                                           # only claimed answers need extra runs
