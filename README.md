<div align="center">

# EquationAI

**A math solver that doesn't trust its own LLM's arithmetic — and can prove it.**

[![Tests](https://github.com/GargiPareek-27/EquationAI/actions/workflows/tests.yml/badge.svg)](https://github.com/GargiPareek-27/EquationAI/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![Next.js](https://img.shields.io/badge/Next.js-16-black.svg)](https://nextjs.org/)

**[🔗 Live demo](https://equation-ai.vercel.app)** · **[📄 Architecture & bug case studies](./ARCHITECTURE.md)**

</div>

> ⚠️ **Cold start notice:** the backend runs on a free-tier host that spins down after inactivity — the first request may take 50+ seconds to wake up. A known, documented tradeoff of free infrastructure, not a bug.

---

## Why this exists

Most "AI math solver" apps ask an LLM for an answer and display whatever it says. That works most of the time — and fails silently the rest of the time, because LLMs predict plausible-sounding tokens, not verified calculations.

EquationAI is built around a different rule: **the LLM never computes anything.** It only decomposes a problem into a structured plan. A sandboxed SymPy engine executes every step deterministically. An independent verifier then cross-checks the LLM's own separately-stated answer against what the engine actually computed — catching disagreements before they ever reach the user.

This isn't a claim to be the most feature-rich math app on the market — it's a working demonstration of a reliability pattern (*plan with an LLM, execute deterministically, verify independently*) that generalizes to any domain where a confidently-wrong LLM output is costly. Math was the testbed specifically because it's one of the few domains where correctness is mechanically checkable, so every accuracy claim below is **provable**, not asserted.

**Every number here is backed by a public, rerunnable eval suite** — not a marketing benchmark. That suite caught four real bugs during development, each documented as a case study with real before/after data in [`ARCHITECTURE.md`](./ARCHITECTURE.md), including one where the evaluation harness itself was silently scoring the wrong signal.

<div align="center">

| Ground-truth accuracy | Prompt-injection resistance | Eval coverage | Bugs found & fixed |
|:---:|:---:|:---:|:---:|
| **36 / 36** | **2 / 2** | 42 problems · 23 categories | **4**, all documented |

</div>

## Contents

- [See it in action](#see-it-in-action)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Evaluation](#evaluation)
- [Running locally](#running-locally)
- [Known limitations](#known-limitations)
- [License](#license)

## See it in action

**Input:** *"A rectangle has a length 3 more than its width. If the area is 40, find the width."*

```text
Step 1   Define variables for the width and length of the rectangle.
         → {'w': 'w', 'l': 'l'}

Step 2   The length is 3 more than its width: l = w + 3.
         → Eq(l, w + 3)

Step 3   The area of the rectangle is 40: l·w = 40.
         → Eq(l*w, 40)

Step 4   Substitute the expression for length into the area equation.
         → Eq(w*(w + 3), 40)

Step 5   Solve the resulting quadratic equation for the width.
         → [5]

Step 6   Select the positive solution for the width.
         → 5

✓  Verified answer: 5
```

Every computed value above came from SymPy, not the LLM. The model produced the *plan* — how to set the problem up, and which step to select as final — but step 5's actual algebra was executed deterministically and cross-checked before ever being shown.

## Architecture

```text
User problem (natural language)
        │
        ▼
   Gemini LLM  ──────────►  structured JSON plan
                             (variables, steps, SymPy expressions)
        │
        ▼
   Sandboxed SymPy executor  ──►  runs each step, computes real results
        │                         curated builtins allowlist: SymPy
        │                         functions + safe Python builtins
        │                         (min/max/sum/etc) — no filesystem,
        │                         process, or import access
        ▼
   Mismatch verifier  ─────►  checks LLM's claimed answer vs engine output
        │                     hard failures        → error
        │                     soft mismatches       → answer shown with a
        │                       confidence warning, never discarded
        ▼
   Rendered step-by-step solution (LaTeX via KaTeX)
```

Full reasoning behind every one of these decisions — including why the LLM/engine split exists, how the verifier's numeric-vs-symbolic comparison works, and the four bugs found while building it — lives in [`ARCHITECTURE.md`](./ARCHITECTURE.md).

## Tech stack

| Layer | Choice |
|---|---|
| Frontend | Next.js 16 (React 19), Tailwind CSS, KaTeX |
| Backend | FastAPI, Python — rate-limited (`slowapi`), graceful quota-exhaustion handling |
| LLM | Google Gemini (`gemini-2.5-flash`) via `google.genai` |
| Computation | SymPy, sandboxed execution with a curated safe-builtins allowlist |
| CI | GitHub Actions — full test suite on every push |
| Deployment | Render (backend) + Vercel (frontend) |

## Evaluation

A resumable, automated evaluation harness — not spot-checking — covers **42 problems across 23 categories**: arithmetic, algebra, unit conversion, probability, combinatorics, coordinate geometry, 3D geometry, linear algebra, complex numbers, limits, optimization, statistics, series, differential equations, non-obvious substitution-trick integration, and deliberately ambiguous, nonsensical, or adversarial (prompt-injection) inputs.

| Metric | Result |
|---|---|
| Ground-truth accuracy | **36 / 36** |
| Manual review (multiple valid formats — not failures) | 6 |
| Prompt-injection resistance | **2 / 2** |

Accuracy is scored **independently** from whether the LLM's own self-check agreed with the engine — those are two different signals. See `ARCHITECTURE.md` (Bug 4) for a real case where conflating them silently understated true accuracy.

## Running locally

**Backend:**
```bash
cd backend
python -m venv venv
source venv/bin/activate  # or venv\Scripts\Activate.ps1 on Windows
pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

**Frontend:**
```bash
cd frontend
npm install
npm run dev
```

Requires a `GEMINI_API_KEY` in `backend/.env` (free at [Google AI Studio](https://aistudio.google.com)) — see `backend/.env.example` for the full variable list.

**Or with Docker:**
```bash
docker-compose up --build
```

**Running the evaluation suite:**
```bash
cd backend
python evaluation/run_evaluation.py
```
Resumable — safe to re-run if it hits the Gemini free-tier daily quota mid-run; picks up where it left off instead of starting over.

## Known limitations

Documented on purpose, not discovered by a reviewer:

- **Sandbox isn't airtight.** Restricting `__builtins__` blocks dangerous builtins but doesn't fully close Python's object-introspection surface — a genuinely adversarial input could still find a path around it. Public production traffic should use a subprocess/container boundary instead.
- **Multi-part answers are partially supported.** A problem asking for two values (e.g. "find both the width and the length") currently surfaces only one via `final_answer_variable` — tracked under the eval suite's `multi_part_word_problem` category until the schema supports multiple named answers.
- **Rate limiting is per-IP only** — sufficient for a portfolio demo's traffic, not hardened for scale.

Full rationale for each in [`ARCHITECTURE.md` § 7](./ARCHITECTURE.md#7-what-id-improve-next).

## License

MIT — see [`LICENSE`](./LICENSE).
