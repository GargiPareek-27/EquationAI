# Evaluation notes

How the evaluation was run, what went wrong along the way, and what the numbers do and do not show.
The generated reports hold the current numbers: [`EVAL.md`](./EVAL.md) (EquationAI) and
[`BASELINE.md`](./BASELINE.md) (plain model, same problems). This page is the narrative behind them.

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
- **The prompt was tuned on this suite.** Rule 3 above was written after seeing the v1 failures on these
  same 43 problems. The v2 score therefore verifies those two fixes; it does not measure generalisation.
  
  ### Run 3: after an external code review

An external review found five correctness gaps, all confirmed and fixed: incomplete multi-part
answers were accepted, an answer with no claim to compare was labelled "cross-checked", a tuple could
match a list in the wrong order, `depends_on` was never enforced, and stored results did not record the
prompt, model or suite that produced them. The stricter engine was re-run on all 43 problems: 43 / 43,
two problems needed a repair (`3d_01`, `stats_02`), and every solvable problem had a claim to compare.

Across the three runs of the v2 prompt (one interrupted at 29 of 43) the only miss was `rate_02` in the
interrupted run, so the noise estimate stays at about one problem.

## 5. What the comparison shows

On this suite the two systems are at parity on accuracy and fail on different problems. What EquationAI
adds is not accuracy on easy problems: every step is inspectable (with the exact code that ran), disagreement
with the model's own claim is surfaced, execution failures are repaired from real feedback, and generated code
runs in an isolated sandbox. A direct answer offers none of these, and in `stats_02` it was wrong without any signal.

## 6. Limits of this evidence

- The suite has 43 problems written by the project author, mostly at textbook level.
- One model (`gemini-2.5-flash`), one run per problem in the reported numbers.
- The self-check is not independent of the plan (same model, same call), as `nonsense_02` showed.
- The plain-model baseline is a direct-answer baseline with the model's default reasoning, not a tool-using one.

## 7. Next

A held-out set (GSM8K and MATH problems the prompt has never seen, prompt frozen before running) and repeated
runs to report a range instead of a point. Those are the measurements that can separate the two systems.
