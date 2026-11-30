# backend/manual_check.py
"""Runs one problem through the full pipeline (needs GEMINI_API_KEY)."""
from app.services.pipeline import solve_with_repair
from app.services.symbolic_engine import answer_text

problem = "Sara has 3 times as many apples as Tom. Together they have 20 apples. How many apples does Sara have?"

plan, verification = solve_with_repair(problem)
print("--- EXECUTED PLAN ---")
print(plan.model_dump_json(indent=2))
print(f"\nFinal answer: {answer_text(plan)}")
print(f"Repair attempts: {plan.repair_attempts}")
if verification:
    print(f"Verification: valid={verification.is_valid} - {verification.reason}")
