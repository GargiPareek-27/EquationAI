<div align="center">

# EquationAI

**A math solver where the LLM plans and a sandboxed SymPy engine computes — every answer is cross-checked, and nothing the model writes is ever trusted blindly.**

[![Tests](https://github.com/GargiPareek-27/EquationAI/actions/workflows/tests.yml/badge.svg)](https://github.com/GargiPareek-27/EquationAI/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![Next.js](https://img.shields.io/badge/Next.js-16-black.svg)](https://nextjs.org/)

**[🔗 Live demo](https://equation-ai.vercel.app)** · **[📄 Architecture & bug case studies](./ARCHITECTURE.md)** · **[🛡️ Security model](./docs/HARDENING.md)** · **[📊 Evaluation report](./docs/EVAL.md)**
**[🧪 Baseline & method notes](./docs/BASELINE.md)** · **[📝 Eval notes](./docs/EVAL_NOTES.md)**

</div>

> ⚠️ **Cold start notice:** the backend runs on a free-tier host that spins down after inactivity — the first request may take 50+ seconds to wake up.

---

## Why this exists

Most "AI math solver" apps ask an LLM for an answer and display whatever it says. That works most of the time — and fails silently the rest of the time, because LLMs predict plausible-sounding tokens, not verified calculations.

EquationAI is built around a different rule: **the LLM never computes anything.** It only decomposes a problem into a structured plan. Every step is then executed deterministically by SymPy inside an isolated sandbox process. The model's own separately-stated answer is compared against what the engine computed, and a disagreement is shown to the user as a lower-confidence warning instead of being hidden. If a step fails to execute, the model is shown its own steps and the error and asked to repair the plan.

The point is a reusable reliability pattern — *plan with an LLM, execute in isolation, cross-check, repair from real execution feedback* — demonstrated on math because correctness there is mechanically checkable.

**Everything measured is in a generated report** ([`docs/EVAL.md`](./docs/EVAL.md)), produced by a public, rerunnable harness of **43 problems across 24 categories** — including adversarial and prompt-injection inputs — so published numbers can't drift from what was actually measured.

## Contents

- [See it in action](#see-it-in-action)
- [Architecture](#architecture)
- [Security model](#security-model)
- [Tech stack](#tech-stack)
- [Evaluation](#evaluation)
- [Running locally](#running-locally)
- [License](#license)

## See it in action

**Input:** *"A rectangular garden is 3 meters longer than it is wide. If the perimeter is 26 meters, find both the length and the width."*

```text
Step 1   Define variables for the width and length.        → w, l = symbols('w l', positive=True)
Step 2   The garden is 3 m longer than it is wide.         → Eq(l, w + 3)
Step 3   The perimeter is 26 m.                            → Eq(2l + 2w, 26)
Step 4   Solve the system for l and w.                     → {l: 8, w: 5}
Step 5   Extract the length.                               → 8
Step 6   Extract the width.                                → 5

✓  Computed & cross-checked answer
   length = 8 meters
   width  = 5 meters
```

Multi-part answers are first-class: the plan declares every requested value, each is resolved from the sandbox, and the model's own claimed answer `(8, 5)` is compared **in order**, so a swapped length/width is flagged rather than accepted. Every step has a *Show computation* toggle revealing the exact SymPy that ran, and results render as LaTeX.

## Architecture

```text
User problem (natural language, ≤ 1000 chars)
        │
        ▼
   Gemini LLM (temperature 0) ──► structured JSON plan
        │                          (variables, steps, SymPy code, declared final answer(s),
        │                           its own independent claimed answer)
        ▼
   ┌───────────────────────── isolated worker process ─────────────────────────┐
   │ 1. AST validation of every step (no imports, no dunder/private access,    │
   │    no eval-able strings)                                                  │
   │ 2. restricted namespace (curated builtins; no SymPy submodules, sympify,  │
   │    parse_expr, lambdify)                                                  │
   │ 3. hard timeout, CPU + memory limits, clean environment (no API key)      │
   │ ► executes steps, resolves the declared final answer(s), renders LaTeX,   │
   │   compares the LLM's claim to the engine's answer                         │
   └───────────────────────────────────────────────────────────────────────────┘
        │
        ▼
   Verifier ─► hard failure (a step errored) ──► repair loop: model sees its steps
        │                                         + the error, re-plans (max 2×)
        ├────► mismatch with the LLM's claim ──► answer kept, shown with a confidence warning
        └────► match ─────────────────────────► rendered step-by-step solution (KaTeX)
```

The LLM's claimed answer is *text written by a model*, so it is never parsed in the API process — it is evaluated inside the same sandbox as the plan.

## Security model

LLM output is treated as untrusted code. Three independent layers, each tested against real escape techniques (`backend/tests/test_sandbox_escapes.py`):

| Layer | What it stops |
|---|---|
| **AST validation** | imports, `__class__` / `__subclasses__` chains, f-strings, and any string literal that could be handed to SymPy's eval-based string parser (the `simplify("__import__('os')…")` class of attack) |
| **Restricted namespace** | no SymPy submodules (`utilities.misc.os…`), no `sympify` / `parse_expr` / `lambdify`, curated builtins only |
| **Process isolation** | infinite loops (wall-clock timeout, reported at the exact step), memory bombs (rlimit), secret leakage (worker gets no API key) |

Details and the attack-by-attack results are in [`docs/HARDENING.md`](./docs/HARDENING.md). Request-level protections: input length limits, per-IP rate limiting (proxy-aware), tight CORS, non-root containers.

## Tech stack

| Layer | Choice |
|---|---|
| Frontend | Next.js 16 (React 19), Tailwind CSS, KaTeX |
| Backend | FastAPI, Python 3.12 — rate-limited (`slowapi`), graceful quota-exhaustion handling |
| LLM | Google Gemini (`gemini-2.5-flash`) via `google.genai`, temperature 0 |
| Computation | SymPy in an isolated, resource-limited worker process |
| Testing | 130+ pytest tests (sandbox escapes, comparison logic, repair loop, API contract, eval harness) |
| CI | GitHub Actions — backend tests + frontend lint/build on every push |
| Deployment | Render (backend) + Vercel (frontend) |

## Evaluation

A resumable harness runs the full pipeline — including the repair loop — over **43 problems in 24 categories**: arithmetic, algebra, unit conversion, probability, combinatorics, coordinate and 3D geometry, linear algebra, complex numbers, limits, optimization, statistics, series, differential equations, hard integration, multi-part answers, and deliberately ambiguous, nonsensical or adversarial inputs (including a prompt-injection that tries to smuggle code into the plan).

Three signals are reported separately, because conflating them hides real information:

- **Ground-truth accuracy** — the engine's answer vs. the known-correct value (symbolic / numeric / ordered-tuple aware).
- **Self-check agreement** — how often the LLM's own claimed answer matched the engine. A *confidence* signal, not accuracy.
- **Repairs** — how many problems needed the execution-feedback loop.

```bash
cd backend
python evaluation/run_evaluation.py     # resumable; writes docs/EVAL.md
```

## Running locally

**Backend:**
```bash
cd backend
python -m venv venv
source venv/bin/activate  # or venv\Scripts\Activate.ps1 on Windows
pip install -r requirements-dev.txt
python -m uvicorn app.main:app --reload --port 8000
```

**Frontend:**
```bash
cd frontend
npm install
npm run dev
```

Requires a `GEMINI_API_KEY` in `backend/.env` (free at [Google AI Studio](https://aistudio.google.com)) — see `backend/.env.example`.

**Or with Docker:**
```bash
docker-compose up --build
```

**Tests:**
```bash
cd backend && pytest -v
```

## License

MIT — see [`LICENSE`](./LICENSE).
