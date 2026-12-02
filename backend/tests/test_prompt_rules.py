# backend/tests/test_prompt_rules.py
"""Prompt rules silently disappeared once before (Bug 1: removing examples
degraded behaviour only intermittently). This pins the rules that each fixed
a real, observed failure, so an edit cannot drop them unnoticed."""
import pytest

from app.prompts.system_prompts import MATH_PARSER_SYSTEM_PROMPT as PROMPT

RULES = {
    "explicit assignment of symbols": "NEVER write a bare expression like symbols('x')",
    "reuse results by assignment": "explicitly assign its result to a named variable",
    "differential equations use Function": "undefined function, NOT a plain symbol",
    "eigenvalues use eigenvals()": "PREFER calling `.eigenvals()`",
    "final answer names the value, not the unknown": "never the unknown symbol itself",
    "multi-part answers are comma separated": "comma-separated variable names",
    "exact arithmetic": "Use exact arithmetic",
    "sandbox rules are disclosed to the model": "SANDBOX RULES",
    "non-mathematical questions are unsolvable": "not a mathematical question",
    "no invented numeric answers": "NEVER invent a numeric answer",
    "equations are returned as equations": "must hold that equation or expression itself",
}


@pytest.mark.parametrize("why,fragment", RULES.items(), ids=list(RULES))
def test_rule_present(why, fragment):
    assert fragment in PROMPT, f"prompt lost its rule: {why}"


def test_prompt_still_demands_json_only_output():
    assert "You must output ONLY valid JSON" in PROMPT
