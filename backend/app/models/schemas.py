# backend/app/models/schemas.py
from pydantic import BaseModel, ConfigDict, Field
from typing import Optional, List


class Variable(BaseModel):
    symbol: str
    description: str
    domain: Optional[str] = None


class Step(BaseModel):
    step_id: int
    description_latex: str
    sympy_expr: str
    operation_type: str
    depends_on: List[int] = []
    result: Optional[str] = None
    result_latex: Optional[str] = None  # filled by the engine, never by the LLM


class FinalAnswer(BaseModel):
    label: str
    value: str
    value_latex: Optional[str] = None
    units: Optional[str] = None


class SolutionPlan(BaseModel):
    problem_type: str
    is_solvable: bool
    clarification_needed: Optional[str] = None
    variables: List[Variable] = []
    steps: List[Step] = []
    final_answer_variable: Optional[str] = None  # one name, or comma-separated names for multi-part answers
    final_answer_units: Optional[str] = None
    expected_final_answer_sympy: Optional[str] = None  # LLM's own claimed answer; evaluated ONLY inside the sandbox
    verification_warning: Optional[str] = None  # set when the answer was computed but the LLM's self-check disagreed

    # ---- server-side fields: filled by the engine / pipeline, never trusted from the LLM ----
    final_answers: List[FinalAnswer] = []
    self_check_status: Optional[str] = None  # "match" | "mismatch" | "unavailable" | None (no claim made)
    self_check_detail: Optional[str] = None
    unresolved_final_vars: List[str] = []  # declared final-answer variables that did not exist after execution
    verification_status: Optional[str] = None  # "cross_checked" | "computed_unchecked" | "warning"
    repair_attempts: int = 0
    repair_reasons: List[str] = []  # what triggered each repair, for diagnosis


class ProblemRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    problem_text: str = Field(min_length=1, max_length=1000)
