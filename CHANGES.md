# What changed (Phase 0 + Phase 1) and how to apply it

Copy the files from this zip over your repo, keeping the folder structure.

## Delete / rename
- `backend/evaluation/evaluation_results.json` -> rename to `evaluation_results.old.json`
  (it mixes two result schemas; the new harness regenerates it and writes `docs/EVAL.md`)
- `backend/requirements.txt` no longer lists `pytest`; use `requirements-dev.txt` for tests

## New backend modules (`backend/app/services/`)
| File | Role |
|---|---|
| `safe_eval.py` | AST validator + restricted namespace + safe `eval_expression` |
| `sandbox_worker.py` | isolated worker process: runs steps, resolves final answers, compares the LLM's claim |
| `comparison.py` | answer comparison (numbers, symbolic, equations, tuples/lists/dicts/matrices) |
| `result_formatting.py` | clean results, tidy floats, LaTeX |
| `pipeline.py` | plan -> execute -> verify -> repair loop |

## Replaced backend files
`symbolic_engine.py`, `verifier.py`, `llm_parser.py`, `models/schemas.py`, `routers/solve.py`,
`prompts/system_prompts.py`, `config.py`, `main.py`, `manual_check.py`,
`evaluation/run_evaluation.py`, `evaluation/test_problems.py`, `evaluation/test_problems_expansion.py`,
and all of `tests/` (sandbox_executor.py is superseded by safe_eval.py - delete it).

## Frontend
`app/page.tsx`, `app/layout.tsx`, `components/StepRenderer.tsx`, `components/ProblemInput.tsx`,
new `components/FinalAnswer.tsx`, `lib/types.ts`, `lib/api-client.ts`, `Dockerfile`, `.dockerignore`.

## Infra / docs
`docker-compose.yml`, `backend/Dockerfile`, `backend/.dockerignore`, `.gitignore`, `backend/.env.example`,
`.github/workflows/tests.yml`, `README.md`, `ARCHITECTURE.md`, `docs/HARDENING.md`.

## Verify
```bash
cd backend
pip install -r requirements-dev.txt
GEMINI_API_KEY=dummy pytest -v          # expect 118 passed (~30 s)

cd ../frontend && npm install && npm run lint && npm run build
```

## First live run (needs your Gemini key)
```bash
cd backend && python evaluation/run_evaluation.py   # resumable across quota days
```
This writes `docs/EVAL.md` - commit it. Watch the `repairs` column: a problem the model wrote with
disallowed syntax (e.g. an expression passed as a string) is rejected by the sandbox and repaired
automatically; if many problems need repairs, tighten the examples in `system_prompts.py`.
