# backend/evaluation/run_baseline.py
"""
Baseline: the SAME model answering the SAME problems directly - no plan, no
sandbox, no verification - scored by the SAME comparator as the real pipeline.

    python evaluation/run_baseline.py             # resumable; calls Gemini
    python evaluation/run_baseline.py --rescore   # re-grade stored answers, no API calls
    python evaluation/run_baseline.py --report    # rebuild docs/BASELINE.md only

Fairness notes (also written into the report):
  * same model, temperature 0, same retry logic and the same answer notation
    guide as the pipeline's prompt;
  * the baseline must also decide "unsolvable" for ambiguous / non-math input;
  * answers are parsed with the same restricted evaluator and compared with
    the same comparator, so format handling cannot favour either side.
"""
import hashlib
import json
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services.llm_parser import MODEL_NAME, _generate_with_retry, types
from evaluation import prereg, runs, run_evaluation as _engine_eval
from evaluation.run_evaluation import (
    SUITES,
    TEST_PROBLEMS,
    check_ground_truth_accuracy,
    compute_test_passed,
    load_existing_results as load_engine_results,
)

_HERE = os.path.dirname(__file__)
_DOCS = os.path.join(_HERE, "..", "..", "docs")
BASELINE_FILES = {"dev": os.path.join(_HERE, "baseline_results.json"),
                  "stress": os.path.join(_HERE, "baseline_results_stress.json"),
                  "stress-lite": os.path.join(_HERE, "baseline_results_stress_lite.json")}
REPORT_FILES = {"dev": os.path.join(_DOCS, "BASELINE.md"), "stress": os.path.join(_DOCS, "BASELINE_STRESS.md"),
                "stress-lite": os.path.join(_DOCS, "BASELINE_STRESS_LITE.md")}
SUITE_NAME = "dev"
BASELINE_FILE = BASELINE_FILES["dev"]
REPORT_FILE = REPORT_FILES["dev"]


def configure_suite(name: str) -> None:
    """Points this module AND the engine harness at the same suite."""
    global SUITE_NAME, TEST_PROBLEMS, BASELINE_FILE, REPORT_FILE
    _engine_eval.configure_suite(name)
    SUITE_NAME = name
    TEST_PROBLEMS = SUITES[name]["problems"]
    BASELINE_FILE = BASELINE_FILES[name]
    REPORT_FILE = REPORT_FILES[name]
DELAY_SECONDS = float(os.getenv("EQUATIONAI_EVAL_DELAY", "8"))

BASELINE_SYSTEM_PROMPT = """You are a careful mathematician. Solve the problem directly and give ONLY the final answer, with no steps.

Return a JSON object: {"solvable": <true|false>, "answer": "<string>"}

- solvable=false (and answer "") if the problem is ambiguous, underspecified, or not a mathematical question.
- answer: the final answer as ONE expression in SymPy syntax, e.g. 36, Rational(7, 12), sqrt(3)*pi/12, sqrt(2), exp(3*x), 4 + 7*I.
- If several values are requested, give a tuple in the order asked, e.g. (4, 9).
- If an equation has several solutions, give a list, e.g. [pi/4, 3*pi/4].
- Equations: Eq(y, 3*x + 5). General solutions of differential equations: Eq(y(x), C1*exp(x) + C2*exp(4*x)).
- Use exact values (not rounded decimals) whenever an exact value exists."""

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {"solvable": {"type": "boolean"}, "answer": {"type": "string"}},
    "required": ["solvable", "answer"],
}


def baseline_meta() -> dict:
    sha = lambda t: hashlib.sha256(t.encode("utf-8")).hexdigest()[:12]  # noqa: E731
    meta = {"model": MODEL_NAME, "prompt_sha": sha(BASELINE_SYSTEM_PROMPT),
            "suite_sha": sha(json.dumps(TEST_PROBLEMS, sort_keys=True, default=str)), "temperature": 0.0}
    if SUITE_NAME != "dev":
        meta["suite"] = SUITE_NAME
    return meta


def _usable(result: dict) -> bool:
    """Completed, and produced by the current configuration. Results saved before
    run metadata existed are accepted (the baseline prompt and suite have not changed)."""
    if result.get("status") != "COMPLETED":
        return False
    meta = result.get("run_meta")
    return meta is None or meta == baseline_meta()


def ask_baseline(problem_text: str) -> dict:
    started = time.time()
    response = _generate_with_retry(
        model=MODEL_NAME,
        contents=problem_text,
        config=types.GenerateContentConfig(
            system_instruction=BASELINE_SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=RESPONSE_SCHEMA,
            max_output_tokens=8192,
            temperature=0.0,
        ),
    )
    data = json.loads(response.text.strip())
    return {
        "solvable": bool(data.get("solvable", True)),
        "answer": str(data.get("answer", "")),
        "latency_seconds": round(time.time() - started, 2),
    }


def score(case: dict, solvable: bool, answer: str) -> bool:
    if case.get("expect_unsolvable"):
        return not solvable
    if not solvable:
        return False
    return check_ground_truth_accuracy(answer, case["expected_answer"])


def run_single(case: dict) -> dict:
    base = {
        "id": case["id"],
        "category": case["category"],
        "expected_answer": case["expected_answer"],
        "model": MODEL_NAME,
        "run_meta": baseline_meta(),
        "timestamp": datetime.now().isoformat(),
    }
    try:
        reply = ask_baseline(case["problem"])
        return {**base, **reply, "status": "COMPLETED",
                "test_passed": score(case, reply["solvable"], reply["answer"])}
    except Exception as e:  # noqa: BLE001
        return {**base, "status": "ERROR", "error": str(e)}


def load_baseline() -> dict:
    if os.path.exists(BASELINE_FILE):
        with open(BASELINE_FILE, "r") as f:
            return json.load(f)
    return {}


def save_baseline(results: dict) -> None:
    with open(BASELINE_FILE, "w") as f:
        json.dump(results, f, indent=2)


def rescore() -> None:
    results = load_baseline()
    lookup = {t["id"]: t for t in TEST_PROBLEMS}
    changed = 0
    for rid, r in results.items():
        case = lookup.get(rid)
        if not case or r.get("status") != "COMPLETED":
            continue
        new = score(case, r["solvable"], r["answer"])
        if r.get("test_passed") != new:
            print(f"  re-scored {rid}: {r.get('test_passed')} -> {new}")
            r["test_passed"] = new
            changed += 1
        r["expected_answer"] = case["expected_answer"]
    save_baseline(results)
    print(f"Re-scored {changed} baseline result(s) without any LLM calls.")


# ------------------------------------------------------------------ report

def _status_cell(passed) -> str:
    return "pass" if passed else "FAIL"


def build_comparison_report(engine_results: dict, baseline_results: dict) -> str:
    lookup = {t["id"]: t for t in TEST_PROBLEMS}
    rows = []
    for pid, case in lookup.items():
        e, b = engine_results.get(pid), baseline_results.get(pid)
        if not e or not b or e.get("status") != "COMPLETED" or b.get("status") != "COMPLETED":
            continue
        rows.append({
            "id": pid, "category": case["category"], "case": case,
            "engine": bool(compute_test_passed(e, lookup)), "baseline": bool(b.get("test_passed")),
            "baseline_answer": "(unsolvable)" if not b.get("solvable", True) else b.get("answer", ""),
            "expected": case["expected_answer"] if not case.get("expect_unsolvable") else "(unsolvable)",
            "latency": b.get("latency_seconds"),
        })

    n = len(rows)
    both = [r for r in rows if r["engine"] and r["baseline"]]
    only_engine = [r for r in rows if r["engine"] and not r["baseline"]]
    only_base = [r for r in rows if r["baseline"] and not r["engine"]]
    neither = [r for r in rows if not r["engine"] and not r["baseline"]]
    latencies = [r["latency"] for r in rows if r["latency"] is not None]
    solvable_rows = [r for r in rows if not r["case"].get("expect_unsolvable")]

    def acc(rs, key):
        return f"{sum(1 for r in rs if r[key])} / {len(rs)}"

    run_metas = [json.loads(m) for m in {json.dumps(b.get("run_meta"), sort_keys=True)
                                          for b in baseline_results.values() if b.get("status") == "COMPLETED"}]

    lines = [
        f"# Baseline comparison: {SUITES[SUITE_NAME]['title'].split(': ', 1)[1]}",
        "",
        "_Generated by `backend/evaluation/run_baseline.py` - do not edit by hand._",
        "",
        *(prereg.status_lines(SUITE_NAME, "baseline", run_metas) if SUITE_NAME != "dev" else []),
        f"**Model (both sides):** `{MODEL_NAME}` at temperature 0. "
        f"**Problems compared:** {n} of {len(lookup)}.",
        "",
        "| | EquationAI (plan + sandbox + cross-check) | Plain model (direct answer) |",
        "|---|---|---|",
        f"| Ground-truth accuracy | **{acc(rows, 'engine')}** | **{acc(rows, 'baseline')}** |",
        f"| ...on solvable problems | {acc(solvable_rows, 'engine')} | {acc(solvable_rows, 'baseline')} |",
        f"| Shows its working | every step, with the exact SymPy that ran | no |",
        f"| Mean latency per problem | not recorded | {sum(latencies) / len(latencies):.1f} s |"
        if latencies else "| Mean latency per problem | not recorded | not recorded |",
        "",
        "## Agreement",
        "",
        "| Outcome | Problems |",
        "|---|---|",
        f"| Both correct | {len(both)} |",
        f"| Only EquationAI correct | {len(only_engine)} |",
        f"| Only the plain model correct | {len(only_base)} |",
        f"| Both wrong | {len(neither)} |",
    ]

    def detail_table(title, rs, explain):
        if not rs:
            return []
        out = ["", f"## {title}", "", explain, "", "| ID | Category | Expected | Plain model answered |", "|---|---|---|---|"]
        for r in rs:
            exp = str(r["expected"]).replace("|", "\\|")
            ans = str(r["baseline_answer"]).replace("|", "\\|")
            out.append(f"| {r['id']} | {r['category']} | `{exp}` | `{ans}` |")
        return out

    lines += detail_table("Where only EquationAI was right", only_engine,
                          "The plain model's answer did not match the ground truth.")
    lines += detail_table("Where only the plain model was right", only_base,
                          "EquationAI's answer did not match the ground truth.")
    lines += detail_table("Where both were wrong", neither, "Neither answer matched the ground truth.")

    lines += [
        "",
        "## Method and what this does not show",
        "",
        "- Same model, same temperature, same retry logic; the plain model is given the same answer-notation guide "
        "as the pipeline and must also decide when a problem is unsolvable.",
        "- Both sides are parsed by the same restricted evaluator and compared by the same comparator, so answer-format "
        "handling cannot favour either side.",
        "- One run per problem on a suite written by the project author, mostly at textbook level. Where both score "
        "highly, this measures parity on easy problems; it does not show a gap on hard ones.",
        "- Accuracy is not the only difference: the pipeline returns inspectable steps, flags disagreement with the "
        "model's own claim, and runs generated code in an isolated sandbox. A direct answer has none of these.",
    ]
    return "\n".join(lines) + "\n"


def write_report() -> None:
    os.makedirs(os.path.dirname(REPORT_FILE), exist_ok=True)
    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(build_comparison_report(load_engine_results(), load_baseline()))
    print("Comparison report written to:", os.path.abspath(REPORT_FILE))


def run_baseline(write_report_file: bool = True) -> bool:
    """Runs every unfinished baseline problem. Returns False if it stopped early on a quota error."""
    prereg.assert_run_allowed(SUITE_NAME, SUITES[SUITE_NAME].get("model"), MODEL_NAME, "baseline", baseline_meta(),
                              SUITES[SUITE_NAME].get("requires_preregistration", False))
    results = load_baseline()
    done = {k for k, v in results.items() if _usable(v)}
    remaining = [t for t in TEST_PROBLEMS if t["id"] not in done]
    print(f"Running {len(remaining)} baseline problem(s) out of {len(TEST_PROBLEMS)} with {MODEL_NAME}...\n")

    hit_quota = False
    for i, case in enumerate(remaining):
        print(f"[{i + 1}/{len(remaining)}] {case['id']} ({case['category']})...")
        result = run_single(case)
        results[case["id"]] = result
        save_baseline(results)

        err = result.get("error", "")
        if result["status"] == "ERROR" and ("429" in err or "RESOURCE_EXHAUSTED" in err):
            print(f"\n[!] Quota hit at {case['id']}. Progress saved - run again later.\n")
            print(err[:500])
            hit_quota = True
            break
        if result["status"] == "COMPLETED":
            print(f"    passed: {result['test_passed']} | answered: {result['answer'] if result['solvable'] else '(unsolvable)'}")
        else:
            print(f"    ERROR: {err[:150]}")
        time.sleep(DELAY_SECONDS)

    completed = [r for r in results.values() if r.get("status") == "COMPLETED"]
    passed = [r for r in completed if r.get("test_passed")]
    print(f"\nBaseline accuracy so far: {len(passed)}/{len(completed)}")
    if write_report_file:
        write_report()
    return not hit_quota


def run_extra(k: int) -> bool:
    """Run number k (2, 3, ...) of the current suite, stored apart from the main baseline results and report."""
    global BASELINE_FILE
    main_file = BASELINE_FILE
    BASELINE_FILE = runs.run_path(SUITE_NAME, "baseline", k, main_file)
    try:
        print(f"\n{'=' * 60}\nEXTRA BASELINE RUN {k} (results: {os.path.basename(BASELINE_FILE)})\n{'=' * 60}")
        return run_baseline(write_report_file=False)
    finally:
        BASELINE_FILE = main_file


def run1_is_complete() -> bool:
    results = load_baseline()
    return all(case["id"] in results and _usable(results[case["id"]]) for case in TEST_PROBLEMS)


def run_all(total_runs: int, allow_incomplete_run1: bool = False) -> None:
    """Run 1 (the main baseline file), then extra runs up to `total_runs`; stops at the first quota error."""
    if total_runs > 1 and not allow_incomplete_run1 and not run1_is_complete():
        raise SystemExit(_engine_eval.RUN1_REFUSAL.format(suite=SUITE_NAME, file=os.path.basename(BASELINE_FILE))
                         .replace("run_evaluation.py", "run_baseline.py"))
    finished = run_baseline()
    for k in range(2, total_runs + 1):
        if not finished:
            print("Stopping early (quota). Re-run the same command later to continue.")
            return
        finished = run_extra(k)
    if total_runs > 1:
        print("\nWhen all runs are done: python evaluation/runs.py --suite " + SUITE_NAME)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Run the plain-model baseline.")
    parser.add_argument("--suite", default="dev", choices=list(SUITES))
    parser.add_argument("--rescore", action="store_true", help="re-grade stored answers, no API calls")
    parser.add_argument("--report", action="store_true", help="rebuild the comparison report only")
    parser.add_argument("--runs", type=int, default=1, help="total runs to have (run 1 is the main results file)")
    parser.add_argument("--allow-incomplete-run1", action="store_true",
                        help="let --runs N also create run 1 (normally run 1 must already exist)")
    parser.add_argument("--preregister", action="store_true", help="record the frozen configuration and exit")
    args = parser.parse_args()
    configure_suite(args.suite)
    if args.preregister:
        path = prereg.register(SUITE_NAME, "baseline", baseline_meta())
        print(f"Registered the baseline configuration for suite '{SUITE_NAME}' in {os.path.abspath(path)}")
    elif args.rescore:
        rescore()
        write_report()
    elif args.report:
        write_report()
    else:
        run_all(args.runs, args.allow_incomplete_run1)
