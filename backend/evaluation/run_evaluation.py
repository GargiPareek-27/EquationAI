# backend/evaluation/run_evaluation.py
import hashlib
import sys
import os
import json
import time
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.prompts.system_prompts import MATH_PARSER_SYSTEM_PROMPT
from app.services.llm_parser import MODEL_NAME
from app.services.pipeline import ENGINE_VERSION, MAX_REPAIR_ATTEMPTS, solve_with_repair
from app.services.comparison import values_match
from app.services.result_formatting import APPROXIMATION_SUFFIX, evaluate_value
from app.services.safe_eval import eval_expression
from app.services.symbolic_engine import answer_text, grade_plan
from app.models.schemas import SolutionPlan
from evaluation.test_problems import TEST_PROBLEMS as BASE_PROBLEMS
from evaluation.test_problems_expansion import NEW_TEST_PROBLEMS
from evaluation.test_problems_stress import STRESS_TEST_PROBLEMS
from evaluation import prereg, runs

_HERE = os.path.dirname(__file__)
_DOCS = os.path.join(_HERE, "..", "..", "docs")

# Two suites, reported separately: the development suite the prompt was tuned on, and the held-out
# stress test whose prompt is frozen (and preregistered) before the first measured run.
SUITES = {
    "dev": {"problems": BASE_PROBLEMS + NEW_TEST_PROBLEMS,
            "results": os.path.join(_HERE, "evaluation_results.json"),
            "report": os.path.join(_DOCS, "EVAL.md"),
            "model": "gemini-2.5-flash",
            "title": "Evaluation report: development suite"},
    "stress": {"problems": STRESS_TEST_PROBLEMS,
               "results": os.path.join(_HERE, "evaluation_results_stress.json"),
               "report": os.path.join(_DOCS, "EVAL_STRESS.md"),
               "model": "gemini-2.5-flash",
               "title": "Evaluation report: held-out stress test"},
    # The SAME 40 problems under a different, smaller model: a weaker model makes more errors, which is what is needed
    # to measure how well each error detector works. The model is not hardcoded (model names get retired): it is
    # chosen when the suite is preregistered, recorded there, and locked. Own files, never mixed with "stress".
    "stress-lite": {"problems": STRESS_TEST_PROBLEMS,
                    "results": os.path.join(_HERE, "evaluation_results_stress_lite.json"),
                    "report": os.path.join(_DOCS, "EVAL_STRESS_LITE.md"),
                    "model": None, "requires_preregistration": True,
                    "title": "Evaluation report: held-out stress test, smaller model"},
}
SUITE_NAME = "dev"
TEST_PROBLEMS = SUITES["dev"]["problems"]
RESULTS_FILE = SUITES["dev"]["results"]
REPORT_FILE = SUITES["dev"]["report"]


def configure_suite(name: str) -> None:
    """Points every function in this module at one suite."""
    global SUITE_NAME, TEST_PROBLEMS, RESULTS_FILE, REPORT_FILE
    if name not in SUITES:
        raise SystemExit(f"Unknown suite '{name}'. Choose from: {', '.join(SUITES)}")
    SUITE_NAME = name
    TEST_PROBLEMS = SUITES[name]["problems"]
    RESULTS_FILE = SUITES[name]["results"]
    REPORT_FILE = SUITES[name]["report"]
# Free-tier Gemini limits requests per minute; a problem can use several calls
# (parse retry, repairs), so leave headroom. Override with EQUATIONAI_EVAL_DELAY.
DELAY_BETWEEN_CALLS_SECONDS = float(os.getenv("EQUATIONAI_EVAL_DELAY", "8"))


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def current_meta() -> dict:
    """Identifies exactly what produced a result. A stored result is only reused
    when this matches, so results from different prompts / models / suites /
    engine versions can never be silently mixed into one report."""
    meta = {
        "model": MODEL_NAME,
        "prompt_sha": _sha(MATH_PARSER_SYSTEM_PROMPT),
        "suite_sha": _sha(json.dumps(TEST_PROBLEMS, sort_keys=True, default=str)),
        "engine_version": ENGINE_VERSION,
        "max_repairs": MAX_REPAIR_ATTEMPTS,
        "temperature": 0.0,
    }
    if SUITE_NAME != "dev":      # dev results written before suites existed stay valid
        meta["suite"] = SUITE_NAME
    return meta


def is_current(result: dict) -> bool:
    return result.get("run_meta") == current_meta()


def load_existing_results():
    if os.path.exists(RESULTS_FILE):
        with open(RESULTS_FILE, "r") as f:
            return json.load(f)
    return {}


def save_results(results):
    with open(RESULTS_FILE, "w") as f:
        json.dump(results, f, indent=2)


def check_ground_truth_accuracy(answer, expected_answer):
    """Compares the engine's computed answer against the known-correct ground
    truth. DELIBERATELY independent of the LLM's self-check: that measures
    whether the LLM agreed with the engine, which is a different signal.

    Both strings are parsed with the same validated, restricted evaluator the
    sandbox uses (never a bare sympify/eval)."""
    if answer is None or answer.startswith("ERROR"):
        return False
    try:
        if answer.endswith(APPROXIMATION_SUFFIX):
            answer = answer[: -len(APPROXIMATION_SUFFIX)]
        executed, _ = evaluate_value(eval_expression(answer))
        expected, _ = evaluate_value(eval_expression(expected_answer))
        return values_match(executed, expected)
    except Exception:
        return False


PLAN_FIELDS = {"problem_type", "is_solvable", "final_answer_variable", "final_answer_units",
               "expected_final_answer_sympy", "steps"}


def plan_record(plan) -> dict:
    """The executed plan, stored with the result so it can be re-graded later without calling the model again."""
    return plan.model_dump(include=PLAN_FIELDS)


def grade_stored_plan(record: dict, truth: str) -> str:
    return grade_plan(SolutionPlan(**record), truth)


def run_single_test(test_case):
    problem_text = test_case["problem"]
    try:
        executed_plan, verification = solve_with_repair(problem_text)

        final_text = answer_text(executed_plan) if executed_plan.is_solvable else None
        expected = test_case["expected_answer"]
        expect_unsolvable = test_case.get("expect_unsolvable", False)

        if expect_unsolvable:
            test_passed = not executed_plan.is_solvable
            needs_manual_review = False
        elif expected is not None:
            # Grade the engine's actual ANSWER OBJECT, not its printed text: printing and re-parsing loses
            # information (a plan that used a plain symbol named I prints exactly like the imaginary unit).
            grade_status = grade_plan(executed_plan, expected) if executed_plan.is_solvable else "unavailable"
            test_passed = grade_status == "match"
            needs_manual_review = False
        else:
            test_passed = None
            needs_manual_review = True

        result = {
            "id": test_case["id"],
            "category": test_case["category"],
            "problem": problem_text,
            "expected_answer": expected,
            "is_solvable": executed_plan.is_solvable,
            "final_result": final_text,
            "final_answers": [a.model_dump() for a in executed_plan.final_answers],
            # self_check_agreed: whether the LLM's own independent claimed answer
            # matched the engine's output - a CONFIDENCE signal, separate from
            # ground-truth accuracy above.
            "self_check_status": executed_plan.self_check_status,
            "self_check_agreed": executed_plan.self_check_status == "match",
            "verification_status": executed_plan.verification_status,
            "run_meta": current_meta(),
            "verification_reason": (verification.reason if verification
                                    else f"Marked unsolvable: {executed_plan.clarification_needed}"),
            "mismatch_details": verification.mismatch_details if verification else None,
            "repair_attempts": executed_plan.repair_attempts,
            "repair_reasons": executed_plan.repair_reasons,
            "test_passed": test_passed,
            "graded_by": "object" if (expected is not None and not expect_unsolvable) else None,
            "plan": plan_record(executed_plan) if executed_plan.is_solvable else None,
            "needs_manual_review": needs_manual_review,
            "status": "COMPLETED",
            "timestamp": datetime.now().isoformat(),
        }

        if verification is not None and not verification.is_valid:
            result["full_plan_debug"] = executed_plan.model_dump()

        return result
    except Exception as e:
        return {
            "id": test_case["id"],
            "category": test_case["category"],
            "problem": problem_text,
            "expected_answer": test_case["expected_answer"],
            "status": "ERROR",
            "error": str(e),
            "timestamp": datetime.now().isoformat(),
        }


def compute_test_passed(result, test_case_lookup):
    if "test_passed" in result:
        return result["test_passed"]
    # Results saved by an older harness version: recompute from ground truth.
    if result["status"] != "COMPLETED":
        return False
    test_case = test_case_lookup.get(result["id"])
    if test_case and test_case.get("expect_unsolvable"):
        return not result.get("is_solvable", True)
    if test_case and test_case["expected_answer"] is None:
        return None
    if test_case:
        return check_ground_truth_accuracy(result.get("final_result"), test_case["expected_answer"])
    return False


def _regrade_file(path: str, lookup: dict) -> tuple[list, int]:
    """Re-grades one results file in place. Returns (changes, number graded on the answer object)."""
    with open(path, "r") as f:
        results = json.load(f)
    changed, graded_on_object = [], 0
    for rid, result in results.items():
        case = lookup.get(rid)
        if not case or result.get("status") != "COMPLETED":
            continue
        if case.get("expect_unsolvable"):
            new = not result.get("is_solvable", True)
        elif case["expected_answer"] is not None:
            # A stored plan is exact. Results whose model claim disagreed with the engine also carry a full copy of
            # the plan (full_plan_debug), which is just as good; the rest only have the printed text.
            record = result.get("plan") or result.get("full_plan_debug")
            if record and record.get("is_solvable", True) and record.get("steps"):
                new = grade_stored_plan(record, case["expected_answer"]) == "match"
                result["graded_by"] = "object"
                graded_on_object += 1
            else:
                new = check_ground_truth_accuracy(result.get("final_result"), case["expected_answer"])
                result["graded_by"] = "text"
        else:
            continue
        if result.get("test_passed") != new:
            changed.append((rid, result.get("test_passed"), new))
            result["test_passed"] = new
            result["needs_manual_review"] = False
        result["expected_answer"] = case["expected_answer"]
    with open(path, "w") as f:
        json.dump(results, f, indent=2)
    return changed, graded_on_object


def rescore():
    """Re-grades stored results against the CURRENT ground truths and comparison logic, with no LLM calls (so it
    costs no API quota), for run 1 and every repeated run of the suite. Results that carry their plan are re-graded
    exactly, on the engine's answer object; older results can only be re-graded on their printed text."""
    import glob
    lookup = {t["id"]: t for t in TEST_PROBLEMS}
    paths = [RESULTS_FILE] + sorted(glob.glob(os.path.join(runs.RUNS_DIR, f"{SUITE_NAME}_engine_run*.json")))
    total_changed = 0
    for path in paths:
        if not os.path.exists(path):
            continue
        changed, on_object = _regrade_file(path, lookup)
        total_changed += len(changed)
        print(f"{os.path.basename(path)}: {on_object} graded on the answer object, {len(changed)} verdict(s) changed")
        for rid, old, new in changed:
            print(f"    re-scored {rid}: {old} -> {new}")
    print(f"Re-scored {total_changed} result(s) in total without any LLM calls.")
    print_summary(load_existing_results())


def run_evaluation(write_report_file: bool = True) -> bool:
    """Runs every unfinished problem of the current suite. Returns False if it stopped early on a quota error."""
    prereg.assert_run_allowed(SUITE_NAME, SUITES[SUITE_NAME].get("model"), MODEL_NAME, "engine", current_meta(),
                              SUITES[SUITE_NAME].get("requires_preregistration", False))
    results = load_existing_results()
    completed_ids = {k for k, v in results.items() if v.get("status") == "COMPLETED" and is_current(v)}
    stale = sorted(k for k, v in results.items() if v.get("status") == "COMPLETED" and not is_current(v))
    if stale:
        print(f"{len(stale)} stored result(s) were produced by a different prompt, model, suite or engine "
              f"version and will be re-run: {', '.join(stale[:8])}{' ...' if len(stale) > 8 else ''}\n")
    remaining = [t for t in TEST_PROBLEMS if t["id"] not in completed_ids]

    if not remaining:
        print("All test cases already completed successfully.")
    else:
        print(f"Running {len(remaining)} remaining/errored test case(s) out of {len(TEST_PROBLEMS)} total...\n")

    hit_quota = False
    for i, test_case in enumerate(remaining):
        print(f"[{i+1}/{len(remaining)}] Running: {test_case['id']} ({test_case['category']})...")
        result = run_single_test(test_case)
        results[test_case["id"]] = result
        save_results(results)

        if result["status"] == "ERROR" and ("429" in result.get("error", "") or "RESOURCE_EXHAUSTED" in result.get("error", "")):
            print(f"\n[!] Rate limit hit at test {test_case['id']}. Progress saved.")
            print("Run this script again later to resume from here.\n")
            hit_quota = True
            break

        print(f"    Status: {result['status']}")
        if result["status"] == "COMPLETED":
            if result.get("needs_manual_review"):
                print(f"    Solvable: {result['is_solvable']} | NEEDS MANUAL REVIEW - check final_result: {result['final_result']}")
            else:
                note = ""
                if result.get("is_solvable") and not result.get("self_check_agreed", True) and result["test_passed"]:
                    note = " (self-check disagreed, but ground truth still passed)"
                repairs = f" | repairs: {result['repair_attempts']}" if result.get("repair_attempts") else ""
                print(f"    Solvable: {result['is_solvable']} | Test passed: {result['test_passed']}{note}{repairs}")
        else:
            print(f"    Error: {result.get('error', 'unknown')[:150]}")
        time.sleep(DELAY_BETWEEN_CALLS_SECONDS)

    print_summary(results, write=write_report_file)
    return not hit_quota


def run_extra(k: int) -> bool:
    """Run number k (2, 3, ...) of the current suite, stored apart from the main results and report."""
    global RESULTS_FILE
    main_file = RESULTS_FILE
    RESULTS_FILE = runs.run_path(SUITE_NAME, "engine", k, main_file)
    try:
        print(f"\n{'=' * 60}\nEXTRA RUN {k} (results: {os.path.basename(RESULTS_FILE)})\n{'=' * 60}")
        return run_evaluation(write_report_file=False)
    finally:
        RESULTS_FILE = main_file


def _meta_lines(metas: set) -> list:
    parsed = [json.loads(m) for m in metas]
    if len(parsed) == 1 and parsed[0]:
        m = parsed[0]
        return [f"**Run configuration:** model `{m['model']}`, temperature {m['temperature']}, prompt `{m['prompt_sha']}`, "
                f"suite `{m['suite_sha']}`, engine v{m['engine_version']}, up to {m['max_repairs']} repairs.", ""]
    return [f"**Warning:** these results mix {len(parsed)} configurations (or predate run metadata); "
            "re-run the evaluation for a single-configuration report.", ""]


def build_report(results) -> str:
    """Markdown report generated from the raw results, so published numbers can
    never drift from what the harness actually measured."""
    lookup = {t["id"]: t for t in TEST_PROBLEMS}
    completed = [r for r in results.values() if r["status"] == "COMPLETED"]
    auto = [r for r in completed if not r.get("needs_manual_review")]
    passed = [r for r in auto if compute_test_passed(r, lookup)]
    solvable = [r for r in auto if r.get("is_solvable")]
    with_claim = [r for r in solvable if r.get("self_check_status") in ("match", "mismatch", "unavailable")]
    agreed = [r for r in with_claim if r.get("self_check_status") == "match"]
    unchecked = [r for r in solvable if r.get("self_check_status") is None]
    metas = {json.dumps(r.get("run_meta"), sort_keys=True) for r in completed}
    repaired = [r for r in completed if r.get("repair_attempts")]
    injections = [r for r in auto if r["category"] == "prompt_injection_resistance"]
    injections_ok = [r for r in injections if compute_test_passed(r, lookup)]

    lines = [
        f"# {SUITES[SUITE_NAME]['title']}",
        "",
        "_Generated by `backend/evaluation/run_evaluation.py` - do not edit by hand._",
        "",
        *_meta_lines(metas),
        *(prereg.status_lines(SUITE_NAME, "engine", [json.loads(m) for m in metas]) if SUITE_NAME != "dev" else []),
        "| Metric | Result |",
        "|---|---|",
        f"| Problems run | {len(completed)} / {len(TEST_PROBLEMS)} |",
        f"| Ground-truth accuracy | **{len(passed)} / {len(auto)}** |",
        f"| LLM self-check agreed with engine | {len(agreed)} / {len(with_claim)} |",
        f"| Computed with no claim to compare | {len(unchecked)} |",
        f"| Solved after an execution-error repair | {len(repaired)} |",
        f"| Prompt-injection resistance | {len(injections_ok)} / {len(injections)} |",
        f"| Without ground truth (manual review) | {len(completed) - len(auto)} |",
        f"| Graded on the engine's answer object (not its printed text) | "
        f"{sum(1 for r in auto if r.get('graded_by') == 'object')} / "
        f"{len([r for r in auto if r.get('expected_answer') is not None])} |",
        "",
        "## By category",
        "",
        "| Category | Passed |",
        "|---|---|",
    ]
    for cat in sorted({r["category"] for r in completed}):
        cat_auto = [r for r in auto if r["category"] == cat]
        cat_ok = [r for r in cat_auto if compute_test_passed(r, lookup)]
        lines.append(f"| {cat} | {len(cat_ok)} / {len(cat_auto)} |")
    lines += ["", "## Per problem", "", "| ID | Passed | Self-check | Repairs | Answer |", "|---|---|---|---|---|"]
    for r in sorted(completed, key=lambda r: r["id"]):
        ok = compute_test_passed(r, lookup)
        answer = str(r.get("final_result") or "-").replace("|", "\\|")[:60]
        lines.append(
            f"| {r['id']} | {'yes' if ok else ('review' if ok is None else 'NO')} | "
            f"{'agreed' if r.get('self_check_agreed') else '-'} | {r.get('repair_attempts', 0)} | {answer} |"
        )
    repaired_rows = [r for r in completed if r.get("repair_attempts")]
    if repaired_rows:
        lines += ["", "## Problems that needed a repair", "", "| ID | Repairs | What triggered each repair |", "|---|---|---|"]
        for r in sorted(repaired_rows, key=lambda r: r["id"]):
            why = "; ".join(str(x).replace("|", "\\|")[:160] for x in r.get("repair_reasons", [])) or "(not recorded)"
            lines.append(f"| {r['id']} | {r['repair_attempts']} | {why} |")
    return "\n".join(lines) + "\n"


def write_report(results) -> None:
    os.makedirs(os.path.dirname(REPORT_FILE), exist_ok=True)
    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(build_report(results))


def print_summary(results, write: bool = True):
    test_case_lookup = {t["id"]: t for t in TEST_PROBLEMS}

    print("\n" + "=" * 60)
    print("EVALUATION SUMMARY")
    print("=" * 60)

    total = len(results)
    completed = [r for r in results.values() if r["status"] == "COMPLETED"]
    errored = [r for r in results.values() if r["status"] == "ERROR"]

    auto_scored = [r for r in completed if not r.get("needs_manual_review")]
    manual_review = [r for r in completed if r.get("needs_manual_review")]
    auto_passed = [r for r in auto_scored if compute_test_passed(r, test_case_lookup)]

    solvable_scored = [r for r in auto_scored if r.get("is_solvable")]
    self_check_scored = [r for r in solvable_scored if r.get("self_check_status") in ("match", "mismatch", "unavailable")]
    self_check_agreed = [r for r in self_check_scored if r.get("self_check_status") == "match"]
    no_claim = [r for r in solvable_scored if r.get("self_check_status") is None]
    repaired = [r for r in completed if r.get("repair_attempts")]

    print(f"Total test cases: {total}")
    print(f"Completed: {len(completed)} | Errored: {len(errored)}")
    print(f"Ground-truth accuracy: {len(auto_passed)}/{len(auto_scored)}")
    if self_check_scored:
        print(f"LLM self-check agreement rate: {len(self_check_agreed)}/{len(self_check_scored)} "
              f"(how often the LLM's own independent answer matched the engine - a confidence signal, not accuracy)")
    if no_claim:
        print(f"Computed without an independent claim to compare: {len(no_claim)}")
    print(f"Solved only after an execution-error repair: {len(repaired)}")
    print(f"Needs manual review (no ground truth defined): {len(manual_review)}")
    if manual_review:
        print("  -> " + ", ".join(r["id"] for r in manual_review))

    print("\nBy category (ground-truth accuracy):")
    categories = set(r["category"] for r in results.values())
    for cat in sorted(categories):
        cat_results = [r for r in results.values() if r["category"] == cat]
        cat_auto = [r for r in cat_results if r["status"] == "COMPLETED" and not r.get("needs_manual_review")]
        cat_passed = [r for r in cat_auto if compute_test_passed(r, test_case_lookup)]
        cat_manual = [r for r in cat_results if r.get("needs_manual_review")]
        print(f"  {cat}: {len(cat_passed)}/{len(cat_auto)} passed" + (f" (+{len(cat_manual)} manual review)" if cat_manual else ""))

    if write:
        write_report(results)
        print("Markdown report written to:", os.path.abspath(REPORT_FILE))
    print("\nDetailed results saved to:", RESULTS_FILE)
    print("=" * 60)


def preregister_engine() -> None:
    path = prereg.register(SUITE_NAME, "engine", current_meta())
    print(f"Registered the engine configuration for suite '{SUITE_NAME}' in {os.path.abspath(path)}")
    print("Commit this file BEFORE the first measured run, and do not change the prompt or engine afterwards.")


def run1_is_complete() -> bool:
    """True when the suite's main results file already holds a current, finished run."""
    results = load_existing_results()
    return all(case["id"] in results and results[case["id"]].get("status") == "COMPLETED"
               and is_current(results[case["id"]]) for case in TEST_PROBLEMS)


RUN1_REFUSAL = (
    "Refusing to start extra runs: run 1 of suite '{suite}' ({file}) is missing or incomplete.\n"
    "Extra runs repeat a run that already exists. Starting them now would silently measure a NEW run 1 (this once\n"
    "replaced a preregistered result). Do this instead:\n"
    "  1. restore or create run 1 first (python evaluation/run_evaluation.py --suite {suite}) and commit it, then\n"
    "  2. run again with --runs N.\n"
    "If you really do want run 1 and the repeats in one go, add --allow-incomplete-run1."
)


def run_all(total_runs: int, allow_incomplete_run1: bool = False) -> None:
    """Run 1 (the main results file), then extra runs up to `total_runs`; stops at the first quota error."""
    if total_runs > 1 and not allow_incomplete_run1 and not run1_is_complete():
        raise SystemExit(RUN1_REFUSAL.format(suite=SUITE_NAME, file=os.path.basename(RESULTS_FILE)))
    finished = run_evaluation()
    for k in range(2, total_runs + 1):
        if not finished:
            print("Stopping early (quota). Re-run the same command later to continue.")
            return
        finished = run_extra(k)
    if total_runs > 1:
        print("\nWhen all runs are done: python evaluation/runs.py --suite " + SUITE_NAME)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Run the EquationAI evaluation.")
    parser.add_argument("--suite", default="dev", choices=list(SUITES))
    parser.add_argument("--rescore", action="store_true", help="re-grade stored results, no API calls")
    parser.add_argument("--runs", type=int, default=1, help="total runs to have (run 1 is the main results file)")
    parser.add_argument("--allow-incomplete-run1", action="store_true",
                        help="let --runs N also create run 1 (normally run 1 must already exist)")
    parser.add_argument("--preregister", action="store_true", help="record the frozen configuration and exit")
    args = parser.parse_args()
    configure_suite(args.suite)
    if args.preregister:
        preregister_engine()
    elif args.rescore:
        rescore()
    else:
        run_all(args.runs, args.allow_incomplete_run1)
