# Evaluation notes

How the evaluation was run, what went wrong along the way, and what the numbers do and do not show.
The generated reports hold the current numbers: [`EVAL.md`](./EVAL.md) and [`BASELINE.md`](./BASELINE.md)
for the development suite, and [`EVAL_STRESS.md`](./EVAL_STRESS.md) and [`BASELINE_STRESS.md`](./BASELINE_STRESS.md)
for the held-out stress test. This page is the narrative behind them.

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

Across the three runs of the v2 prompt (one interrupted at 29 of 43) the only miss was `rate_02` in the
interrupted run, so the noise estimate stays at about one problem.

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
Both reports state that the run matches that record. The protocol is in [`STRESS_PROTOCOL.md`](./STRESS_PROTOCOL.md).

Every answer key was re-derived from first principles with SymPy in CI
(`backend/tests/test_stress_ground_truth.py`). The key as supplied agreed with those derivations on all 40
problems; three keys used `^` for powers, which is XOR in Python and would have made those problems
unscoreable, so only their syntax was normalised. No prompt or engine change was made after seeing results.

| | EquationAI | Plain model, same problems |
|---|---|---|
| Ground-truth accuracy | 40 / 40 (95% interval 91 to 100%) | 29 / 40 (95% interval 57 to 84%) |
| Problems only this system got right | 11 | 0 |

All 11 discordant problems favour EquationAI (exact two-sided sign test p of about 0.001, which treats the
problems as independent). The plain model's 11 errors are real arithmetic mistakes, not formatting: for example
its complex roots multiplied to `6 + 2i` instead of `5 + 5i`, its "antiderivative" differentiated to
`(x^2 - 1)e^x`, and its variances were `18/5` and `18/25` where the true values are `28/5` and `49/25`.
It failed where exact computation matters (statistics, combinatorics, 3D geometry, multi-step algebra) and
passed the simpler problems. The grader was lenient toward the plain model in one place: on
`stress_multistep_01` it answered with an unevaluated expression and still passed.

### What the self-check showed

The model's own independent claim agreed with the engine on 30 of 40 problems. In all 10 disagreements the
engine's answer was correct and the claim was wrong (for example 231 where the true count is 215, and 17/3 for
a volume that is 3). That makes the claim about as unreliable as a direct answer (wrong on 25% of problems,
against 27.5% for the plain model), so the "lower-confidence" banner appeared on a correct answer one time
in four. The check works as a conservative flag, but it is a weak error detector, and this run gives no
measurement of how well it catches a wrong *computed* answer because the engine produced none.

### The repair loop on a real error

One problem needed a repair: `stress_complex_02` failed at step 2 with `invalid input: 2 - 3*I` (the model had
wrapped a complex number in `Rational(...)`), and the loop corrected the plan from the actual error text.

### Limits of this result

- One run per problem. Run-to-run noise on this system has been observed at about one problem, which is far
  smaller than the 11-problem gap, but the exact figures are a sample.
- 40 problems, supplied by the project owner rather than drawn from an external benchmark.
- One model (`gemini-2.5-flash`) and a direct-answer baseline with the model's default reasoning.
- One engine answer (`stress_complex_01`) was correct but displayed as an unsimplified radical expression
  instead of `1 + 2i, 3 - i`; presentation of results is a separate, post-hoc improvement.

## 7. Limits across both suites

- The development suite has 43 problems written by the project author, mostly at textbook level, and the
  prompt was tuned against it. The stress suite has 40 harder problems and was not tuned against.
- One model (`gemini-2.5-flash`), and one run per problem in the reported numbers.
- The self-check is not independent of the plan (same model, same call). `nonsense_02` showed it cannot catch a
  mis-framed question, and on the stress suite the model's claim was wrong on 10 of 40 problems.
- The plain-model baseline is a direct-answer baseline with the model's default reasoning, not a tool-using one.

## 8. Next

Repeated runs, to report a range per problem instead of a point; self-consistency voting, to replace the weak
single-claim check with agreement between independently executed plans; and an external benchmark (for example
GSM8K or MATH problems the prompt has never seen) to validate the results on data the project author did not write.