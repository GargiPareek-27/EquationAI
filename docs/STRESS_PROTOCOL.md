# Held-out stress test: protocol

A second evaluation suite of 40 problems, run **after** the prompt was frozen, and reported separately from
the 43-problem development suite (which the prompt was tuned against).

| | Development suite | Stress test |
|---|---|---|
| Problems | 43 | 40 (22 categories, harder, multi-step and multi-part) |
| Prompt tuned on it | yes | **no** |
| Results | `docs/EVAL.md`, `docs/BASELINE.md` | `docs/EVAL_STRESS.md`, `docs/BASELINE_STRESS.md` |
| Repeated runs | `docs/CONSISTENCY.md` | `docs/CONSISTENCY_STRESS.md` |
| Preregistration | n/a | `docs/preregistration_stress.json` |

## What makes it a fair test

- **Ground truth without an LLM.** All 40 answers are re-derived from first principles with SymPy in
  `backend/tests/test_stress_ground_truth.py`, which runs in CI. The key as supplied matched those
  derivations on all 40 problems; three keys used `^` for powers (XOR in Python), so only their *syntax*
  was normalised (`x^2` to `x**2`, `2/3` to `Rational(2, 3)`). Problem statements are untouched.
- **Frozen statements.** `STRESS_PROBLEM_TEXT_SHA256` is checked by a test, so editing a problem fails the build.
- **No leakage.** `tests/test_prompt_contamination.py` fails if any stress answer or statement appears in either prompt.
- **Neither system sees an answer.** Both run through the same harness and the same comparator.
- **Preregistered configuration.** The model, prompt hashes, suite hash and engine version are recorded and
  committed before the first run. Each report states whether the run still matches that record.

## How to run it (in this order)

```powershell
cd backend

# 1. Freeze: record the configuration, then COMMIT the file before running anything
python evaluation\run_evaluation.py --suite stress --preregister
python evaluation\run_baseline.py   --suite stress --preregister
git add ..\docs\preregistration_stress.json
git commit -m "Preregister the stress-test configuration"

# 2. Measure (resumable across quota days). Do not edit the prompt or the engine between here and the report.
$env:EQUATIONAI_EVAL_DELAY = "10"
python evaluation\run_evaluation.py --suite stress
python evaluation\run_baseline.py   --suite stress

# 3. Report whatever happened
git add ..\docs ..\backend\evaluation
git commit -m "Stress-test results"
```

## Repeated runs

One run is a sample: temperature 0 does not make the model deterministic (an identical configuration once
passed and once missed the same problem). To measure that noise, repeat the run with the **same** configuration:

```powershell
python evaluation\run_evaluation.py --suite stress --runs 3     # needs run 1 to exist; adds runs 2 and 3
python evaluation\run_baseline.py   --suite stress --runs 3
python evaluation\runs.py           --suite stress              # writes docs/CONSISTENCY_STRESS.md
```

**Run 1 comes first, and must be committed before you repeat.** `--runs N` refuses to start if run 1 is
missing, incomplete, or from a different configuration, because otherwise it would silently measure a *new* run 1
in place of the preregistered one (this happened once: the preregistered results were still on an unmerged branch).
The override `--allow-incomplete-run1` exists for the case where you genuinely want run 1 and the repeats in one go.

Run 1 is always the normal results file (the preregistered run) and is never overwritten; runs 2 and 3 are
stored under `backend/evaluation/runs/`. The commands are resumable, and a quota error stops the chain so you
can continue the next day. The consistency report gives each system's score per run with its mean and range, lists
the problems that were not solved every time, and warns if the runs were produced by different configurations.
No confidence interval is computed from pooled runs, because repeats of the same problems are not independent samples.

## How to read the result

- A lower score than on the development suite is expected and is the point: it measures what the prompt
  could not have been tuned for.
- If a run's configuration differs from the preregistration, the report says so and the result must not be
  described as held-out. Start a new, separately reported study instead.
- Failures should be analysed and reported, not fixed in the prompt and re-run. Fixing and re-running turns
  the stress test into a second development suite.
- The 40 problems were supplied as a fixed set before any measured run (see `EVAL_NOTES.md` for their provenance).
  This is a controlled stress test, not an external benchmark.
