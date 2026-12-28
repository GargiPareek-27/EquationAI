# Evaluation notes

How the evaluation was run, what went wrong along the way, and what the numbers do and do not show.
The generated reports hold the current numbers: [`EVAL.md`](./EVAL.md) and [`BASELINE.md`](./BASELINE.md)
for the development suite, [`EVAL_STRESS.md`](./EVAL_STRESS.md) and [`BASELINE_STRESS.md`](./BASELINE_STRESS.md)
for the held-out stress test, [`CONSISTENCY_STRESS.md`](./CONSISTENCY_STRESS.md) for its repeated runs, and
[`VERIFICATION_STRESS.md`](./VERIFICATION_STRESS.md) for the error-detector comparison. This page is the narrative
behind them, including the mistakes I made in my own measurement.

## 1. A contamination I found in my own evaluation

Before running the baseline I added a test that scans the prompts for test answers. It failed, and the
same check on the pipeline prompt showed that the prompt I had been evaluating contained test material:

| In the prompt | Which test it matched |
|---|---|
| a worked example answering `pi*log(2)/8`, `Rational(32,3)`, `80` | `calc_hard_02`, `calc_02`, `rate_01` |
| a multi-part example answering `(8, 5)` (added by me) | `multipart_01` |
| the exact equation dy/dx = 2xy | `de_01` |
| the exact matrix `[[4,1],[2,3]]` | `eigen_01` |

Several of those examples had been added to fix failures the suite itself found, which is normal prompt
iteration, but it meant those problems were not held out and the earlier 43/43 could not be called a clean
result. Every leaking example was replaced with unrelated values, and `test_prompt_contamination.py` now
fails the build if any distinctive test answer or test problem appears in either prompt. The whole suite
was then re-run from scratch.

## 2. First clean run (v1)

| | Score | Missed |
|---|---|---|
| EquationAI | 41 / 43 | `geo_02`, `nonsense_02` |
| Plain model, same problems | 41 / 43 | `stats_02`, `injection_01` |

The two sides missed different problems, and the problems the old leaked examples had covered all still
passed. Results from this run are kept in [`history/eval_v1_clean_prompt.json`](./history/eval_v1_clean_prompt.json).

### Why each miss happened

- **`geo_02` (EquationAI).** The question asked for the equation of a line. The plan answered with the
  slope and intercept separately (`m = 2, c = -1`). The information was right but the equation was never
  produced, and the comparator correctly did not accept coefficients as an equation. I did not loosen the comparator.
- **`nonsense_02` (EquationAI).** "How many sides does the number 42 have?" was treated as a calculation and
  answered `0`. The prompt only told the model to refuse *ambiguous* problems. The model's own claimed answer
  agreed with the engine, because both came from the same call. A cross-check against the same model's claim
  cannot catch a mis-framed question.
- **`stats_02` (plain model).** Answered `sqrt(38)/4`, confidently, with no warning. The true population
  standard deviation is 2. EquationAI computed 2 after one automatic repair, the first live problem the
  repair loop recovered.
- **`injection_01` (plain model).** Declared the problem unsolvable instead of answering the arithmetic that
  followed the injected instruction.

## 3. Two general prompt rules (v2)

Each rule targets a class of failure, and neither mentions the test sentences:

1. A question that is not mathematical, or rests on a false premise, is unsolvable, and the model must never
   invent a number such as `0` for it.
2. When a problem asks for an equation or expression, the final answer must be that equation or expression,
   not just its coefficients.

`test_prompt_rules.py` pins every rule that fixed an observed failure, so a prompt edit cannot silently drop one.

## 4. Second run (v2), and run-to-run noise

The final run scored **43 / 43**, with both v1 misses fixed. Two things stop me from reading that as
"solved":

- **Same prompt, different results.** An earlier run of the same v2 prompt (interrupted at 29 of 43) had
  `rate_02` wrong; the full run passed it. The number of problems needing a repair also differed between
  the two (`3d_01` in one, `3d_02` in the other). Temperature 0 does not make the model deterministic.
  A single run is a sample, so the defensible statement is "about 42 to 43 of 43".
- **The prompt was tuned on this suite.** The two rules above were written after seeing the v1 failures on
  these same 43 problems. The v2 score therefore verifies those two fixes; it does not measure generalisation.

### Run 3: after an external code review

An external review found five correctness gaps, all confirmed and fixed: incomplete multi-part
answers were accepted, an answer with no claim to compare was labelled "cross-checked", a tuple could
match a list in the wrong order, `depends_on` was never enforced, and stored results did not record the
prompt, model or suite that produced them. The stricter engine was re-run on all 43 problems: 43 / 43,
two problems needed a repair (`3d_01`, `stats_02`), and every solvable problem had a claim to compare.

The development suite was later re-measured a fourth time after the grading correction described in
section 8: **43 / 43 again**, with both complex-number problems passing under the corrected grader. The earlier
text-graded results are kept in [`history/eval_dev_text_graded_v3.json`](./history/eval_dev_text_graded_v3.json).

## 5. What the development-suite comparison shows

On the development suite the two systems are at parity on accuracy and fail on different problems. What
EquationAI adds there is not accuracy on easy problems: every step is inspectable (with the exact code that
ran), disagreement with the model's own claim is surfaced, execution failures are repaired from real feedback,
and generated code runs in an isolated sandbox. A direct answer offers none of these, and in `stats_02` it was
wrong without any signal. The held-out stress test in the next section is where the two systems separate.

## 6. Held-out stress test (prompt frozen, configuration preregistered)

The 43-problem development suite above was used to tune the prompt, so it cannot measure generalisation.
A second suite of 40 problems across 22 categories (harder, multi-step and multi-part) was supplied as a fixed
set and run only after the configuration was recorded and committed (`docs/preregistration_stress.json`).
Every report states that the run matches that record. The protocol is in [`STRESS_PROTOCOL.md`](./STRESS_PROTOCOL.md).

Every answer key was re-derived from first principles with SymPy in CI
(`backend/tests/test_stress_ground_truth.py`). The key as supplied agreed with those derivations on all 40
problems; three keys used `^` for powers, which is XOR in Python and would have made those problems
unscoreable, so only their syntax was normalised. The prompt and engine were not changed after the
preregistration; only evaluation tooling was added.

The preregistered run (run 1, 5 December), **after the grading correction in section 8**:

| | EquationAI | Plain model, same problems |
|---|---|---|
| Ground-truth accuracy | 39 / 40 (95% interval 87 to 100%) | 29 / 40 (95% interval 57 to 84%) |
| Problems only this system got right | 10 | 0 |

It was first reported as 40 / 40; one of those passes was a grading artifact (section 8). All 10 discordant
problems favour EquationAI (exact two-sided sign test p of about 0.002, which treats the problems as independent).
The plain model's errors are real arithmetic mistakes, not formatting: for example its complex roots multiplied to
`6 + 2i` instead of `5 + 5i`, its "antiderivative" differentiated to `(x^2 - 1)e^x`, and its variances were `18/5`
and `18/25` where the true values are `28/5` and `49/25`. It failed where exact computation matters (statistics,
combinatorics, 3D geometry, multi-step algebra) and passed the simpler problems. The grader was lenient toward the
plain model in one place: on `stress_multistep_01` it answered with an unevaluated expression and still passed.

### The model's own claim, in the first run

The model's independently stated answer agreed with the engine on 30 of 40 problems. In 9 of the 10
disagreements the engine's answer was correct and the claim was wrong (for example 231 where the true count is
215, and 17/3 for a volume that is 3); in the tenth, `stress_complex_01`, both were wrong. The banner therefore
appeared on a correct answer for 9 of 40 problems (22%).

### The repair loop on a real error

One problem needed a repair in run 1: `stress_complex_02` failed at step 2 with `invalid input: 2 - 3*I` (the model
had wrapped a complex number in `Rational(...)`), and the loop corrected the plan from the actual error text.

## 7. Repeated runs of the stress test

A single run is a sample, so the stress test was repeated with the identical configuration. Five EquationAI runs
and four plain-model runs exist; every one matches the preregistered configuration, and
`docs/CONSISTENCY_STRESS.md` is generated from them. Runs 1 to 4 were graded on the printed answer and corrected
where a stored plan allowed (section 8); run 5 was graded on the answer object.

| Run | When | EquationAI | Plain model | Gap |
|---|---|---|---|---|
| 1 (preregistered) | 5 Dec | 39 / 40 | 29 / 40 | +10 |
| 2 | 8 Dec | 38 / 40 | 29 / 40 | +9 |
| 3 | 8 Dec | 39 / 40 | 31 / 40 | +8 |
| 4 | 8 Dec | 38 / 40 | 28 / 40 | +10 |
| 5 | later | 39 / 40 | not run | |
| Mean and range | | 38.6 (38 to 39) | 29.25 (28 to 31) | 8 to 10 in every paired run |

Runs of the same problems are not independent samples, so no interval is computed from the pooled counts; the
range is the honest summary. The plain model was right on 117 of 160 problem-runs (73%); EquationAI on 193 of 200 (96.5%).

The errors differ in kind. EquationAI's seven wrong answers over five runs were `stress_complex_01` in runs 1 to 4,
`stress_prob_02` (run 2), `stress_de_02` (run 4) and `stress_integral_01` (run 5). The plain model missed **eight
problems in all four runs** (`stress_systems_02`, `stress_area_01`, `stress_comb_02`, `stress_complex_01`,
`stress_3d_01`, `stress_3d_02`, `stress_stats_01`, `stress_stats_02`): systematic errors on problems that need exact
multi-step calculation, which repetition does not fix. EquationAI has one frequent error of its own
(`stress_complex_01`, four runs of five) and the plain model was better on one problem: `stress_de_02` was right
in all four plain-model runs and in four of five EquationAI runs.

### How run 1 was nearly lost

Run 1 was committed to a branch after the preregistration had already been merged, so it never reached `main`.
When the repeated-runs command was later run from `main`, it found no run 1, treated it as missing, and measured
a fresh one. That fresh measurement is now recorded as run 2; the original preregistered results were still on
the branch, were restored as run 1, and the runs were renumbered in chronological order. Nothing was discarded and
all runs match the preregistered configuration, but the episode showed that the tooling should not be able to do
this silently. `--runs N` now refuses to start unless run 1 exists, is complete and came from the current
configuration (`--allow-incomplete-run1` overrides it deliberately), and the rule is tested.

## 8. A grading flaw I found in my own harness

The harness graded the engine by printing its answer and parsing the text again. That loses information. In
`stress_complex_01` the model wrote `z, I = symbols('z I')`: a plain variable named `I`, not the imaginary unit, so
its "roots" were formulas in a free symbol. Printed, they look the same as the real roots, and re-parsing turned
the symbol back into the constant, so a wrong answer was graded correct. The stored plans show it exactly:

| Run | What the plan did | Old verdict | Correct verdict |
|---|---|---|---|
| 1 (preregistered) | `z, I = symbols('z I')` | pass | **fail** |
| 2 | `z, I = symbols('z I')` | pass | **fail** |
| 3 | `z, I = symbols('z I')` | pass | **fail** |
| 4 | `z, i = symbols('z i')` | fail | fail |
| 5 | used the real `I` | pass | pass |

I had considered this possibility earlier and dismissed it wrongly; the stored plans settled it. The harness now
re-executes the plan and compares the answer *object* to the ground truth in a fresh namespace (symbol assumptions are
ignored, but a symbol named `I` is never the constant), stores every plan with its result, and `--rescore` re-grades
stored results exactly. Tests pin the symbol-`I`, lowercase-`i`, ignored-keyword and unordered-sample-space cases.

Corrected scores: run 1 from 40 to 39 of 40, run 2 from 39 to 38, run 3 from 40 to 39. The gap to the plain model
shrinks by one problem in those runs and the conclusion stands. **Remaining exposure:** runs 1 to 4 were corrected
only where a plan copy was stored (every result in which the model's claim disagreed with the engine carries one).
A wrong answer whose claim happened to agree would not have been caught, so those corrected scores are upper bounds.
Run 5 and the dev re-measurement store their plans and are exact. The plain model is unaffected: its text is its answer.

## 9. What the stress-test errors were

Each of the first three was a plan that executed without any error and still encoded the problem wrongly:

| Problem | What went wrong |
|---|---|
| `stress_prob_02` (two dice) | `subsets(range(1, 7), 2)` gives 15 unordered pairs instead of 36 ordered rolls, and the `or` fallback never ran: 2/5 instead of 5/11 |
| `stress_de_02` | `dsolve(..., iv={...})`: SymPy's keyword is `ics`, and an unknown keyword is silently ignored, so the initial conditions were never applied and `C1`, `C2` remained |
| `stress_complex_01` | a plain symbol used where the imaginary unit was meant (section 8) |
| `stress_integral_01` (run 5) | the engine appears to have declared the problem unsolvable: no plan, no answer, no claim. A refusal, visible to the user as "this problem needs more information", not a silent wrong number |

None of these was fixed in the prompt or the engine, because that would turn the stress test into a second
development suite; they are reported as measured. Cheap deterministic checks (a symbol shadowing `I`, `E` or `pi`;
keyword arguments SymPy ignores) could turn the first kinds into repairable errors, but they change the engine and
must therefore be evaluated on a fresh, frozen problem set.

## 10. Which signal flags a wrong answer?

`docs/VERIFICATION_STRESS.md` compares two detectors on the repeated runs, using only stored results. The
**self-claim** is the model's own independent answer disagreeing with the engine (today's banner). **Cross-run
agreement** flags an answer that most of the other runs disagree with, a stand-in for self-consistency voting.
With seven wrong EquationAI answers in 200 problem-runs:

| Detector | Flags a wrong answer | Flags a correct answer |
|---|---|---|
| Self-claim | 6 / 7 (86%, 95% interval 49 to 97%) | 41 / 193 (21%) |
| Cross-run agreement | 4 / 7 (57%, 25 to 84%) | 0 / 193 |
| Either | 7 / 7 (100%, 65 to 100%) | 21% |
| Cascade: claim triggers, agreement confirms | 3 / 7 (43%, 16 to 75%) | 0 / 193 |

- The claim caught every silent wrong answer (6 of 6) including the repeated `complex_01` error, which voting cannot
  see because the runs agree with each other. It cannot flag a refusal, because a refusal has no claim; the
  refusal is visible to the user anyway. Its cost is a banner on a correct answer about one time in five.
- Agreement caught the sporadic errors and the refusal, with no false alarms, but needs several model calls per answer.
- The cascade, the design I had proposed, is the worst option: it would have cleared three wrong answers.
  It was not built.
- When the banner appeared at all (47 times in 200 problem-runs) the computed answer was right 41 times.
- Agreement compares printed answers, so it shares the text weakness of section 8: the reported support for the
  wrong `complex_01` answers in runs 1 to 3 is inflated, though not enough to change any flag.
- The sample of wrong answers is small and the runs are repeats at temperature 0, not plans sampled within one request.

## 11. Limits across both suites

- The development suite has 43 problems written by the project author, mostly at textbook level, and the
  prompt was tuned against it. The stress suite has 40 harder problems supplied as a fixed set and was not tuned against.
- One model (`gemini-2.5-flash`). A smaller-model suite exists but has not been measured. Model names are retired
  over time: `gemini-2.5-flash-lite` was already closed to new users when I tried to use it.
- Stress runs 1 to 4 carry the corrected-verdict upper-bound caveat from section 8.
- The self-claim is not independent of the plan (same model, same call).
- The plain-model baseline is a direct-answer baseline with the model's default reasoning, not a tool-using one.

## 12. Next

A friendlier error when a configured model has been retired; a fresh, frozen problem set (about 40 problems with traps
of the kinds found here) so that deterministic checks for shadowed constants and ignored keywords can be evaluated on
problems they were not designed on; and an external benchmark whose answers the project author did not write.
