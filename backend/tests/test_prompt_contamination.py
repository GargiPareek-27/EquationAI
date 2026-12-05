# backend/tests/test_prompt_contamination.py
"""The evaluation is only meaningful if no prompt hands the model a test
answer or a test problem. This was violated once (examples in the prompts
equalled real ground truths); these tests keep it from happening again."""
import re
import pytest

from app.prompts.system_prompts import MATH_PARSER_SYSTEM_PROMPT
from evaluation.run_baseline import BASELINE_SYSTEM_PROMPT
from evaluation.run_evaluation import SUITES
from evaluation.test_problems_stress import STRESS_TEST_PROBLEMS

# every suite counts: a prompt must not contain the answer to ANY of them
TEST_PROBLEMS = SUITES["dev"]["problems"] + STRESS_TEST_PROBLEMS

PROMPTS = {"pipeline": MATH_PARSER_SYSTEM_PROMPT, "baseline": BASELINE_SYSTEM_PROMPT}


def _normalize(text: str) -> str:
    text = re.sub(r"\s+", "", text)
    return re.sub(r"Rational\((\d+),(\d+)\)", r"\1/\2", text)


def _distinctive_answers():
    for t in TEST_PROBLEMS:
        ans = t["expected_answer"]
        # plain 1-2 digit integers appear in any worked example; they carry no information
        if ans and not re.fullmatch(r"\d{1,2}", ans):
            yield t["id"], _normalize(ans)


@pytest.mark.parametrize("name", PROMPTS)
def test_no_test_answer_appears_in_a_prompt(name):
    prompt = _normalize(PROMPTS[name])
    leaks = [(pid, ans) for pid, ans in _distinctive_answers()
             if re.search(r"(?<![\w.])" + re.escape(ans) + r"(?![\w.])", prompt)]
    assert not leaks, f"{name} prompt contains ground-truth answers: {leaks}"


@pytest.mark.parametrize("name", PROMPTS)
def test_no_stress_problem_statement_is_quoted_in_a_prompt(name):
    prompt = _normalize(PROMPTS[name]).lower()
    quoted = [p["id"] for p in STRESS_TEST_PROBLEMS if _normalize(p["problem"]).lower()[:40] in prompt]
    assert not quoted, quoted


@pytest.mark.parametrize("name", PROMPTS)
@pytest.mark.parametrize("needle", ["[[4,1],[2,3]]", "2*x*y", "dy/dx=2xy", "perimeter", "3meterslonger"])
def test_no_test_problem_appears_in_a_prompt(name, needle):
    assert needle not in _normalize(PROMPTS[name])
