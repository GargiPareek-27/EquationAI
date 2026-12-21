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

## Same problems, a different model (`stress-lite`)

The 40 problems can also be run under a smaller model as a separate suite with its own results, reports and
preregistration. A weaker model makes more mistakes, and wrong answers are what is needed to measure how well each
error detector works: with three wrong answers in 160 runs, recall cannot be estimated.

The model is **not hardcoded**, because model names get retired (`gemini-2.5-flash-lite` is already closed to new users).
It is chosen when the suite is preregistered, recorded there, and locked: measuring refuses to start until the suite has
been preregistered, and refuses again if the model, prompt or engine later differs from the registration.

```powershell
# 1. Check the model exists, and note how it behaves, BEFORE preregistering
$env:GEMINI_MODEL_NAME = "<model>"                     # must be set in the same terminal for every command below
cd backend
python -c "from app.services.llm_parser import client, MODEL_NAME; print(MODEL_NAME, client.models.generate_content(model=MODEL_NAME, contents='Reply with the number 4').text)"

# 2. Preregister, and commit the file before measuring
python evaluation\run_evaluation.py --suite stress-lite --preregister
python evaluation\run_baseline.py   --suite stress-lite --preregister

# 3. Measure run 1, commit, then repeat
python evaluation\run_evaluation.py --suite stress-lite
python evaluation\run_baseline.py   --suite stress-lite
python evaluation\run_evaluation.py --suite stress-lite --runs 4
python evaluation\run_baseline.py   --suite stress-lite --runs 4
python evaluation\runs.py              --suite stress-lite
python evaluation\analyze_agreement.py --suite stress-lite
```

The prompt is the same frozen prompt; this measures "same system, different model", not a re-tuned system. A newer
"lite" model is not necessarily weaker, so the result may show few errors; that would be a finding too.

## Preregistered results are protected

Every suite either pins the model it is defined for or must be preregistered first. Once a suite is preregistered,
measuring refuses to start if the prompt, engine, model or any other recorded setting differs from the registration.
Nothing is measured and nothing is overwritten; a changed configuration needs a new suite name and its own preregistration.
