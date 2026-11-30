# backend/tests/test_sandbox_security.py
"""Layer 1+2 (validator + restricted namespace), tested in-process."""
import pytest
import sympy

from app.services.safe_eval import (
    UnsafeCodeError, eval_expression, make_namespace, run_in_sandbox,
)


# --- layer 2 alone: even with the validator OFF, dangerous builtins don't exist

@pytest.mark.parametrize("code", [
    "_result = __import__('os')",
    "_result = open('/etc/passwd')",
    "_result = eval('1+1')",
    "_result = exec('1')",
    "_result = getattr(1, 'real')",
    "_result = type(1)",
])
def test_builtins_blocked_even_without_validator(code):
    with pytest.raises(NameError):
        run_in_sandbox(code, {}, validate=False)


# --- layer 1: validator rejects these before anything runs

@pytest.mark.parametrize("code", [
    "_result = __import__('os')",
    "import os",
    "from os import system",
])
def test_validator_blocks_imports(code):
    with pytest.raises(UnsafeCodeError):
        run_in_sandbox(code, {})


# --- legitimate math still works

def test_allows_sympy_solve():
    x = sympy.symbols("x")
    ns = {"x": x}
    run_in_sandbox("_result = solve(x**2 - 4, x)", ns)
    assert set(ns["_result"]) == {-2, 2}


def test_allows_sympy_integrate():
    x = sympy.symbols("x")
    ns = {"x": x}
    run_in_sandbox("_result = integrate(x, x)", ns)
    assert ns["_result"] == sympy.Rational(1, 2) * x**2


def test_allows_option_strings_and_function_definitions():
    ns = make_namespace()
    run_in_sandbox("x = symbols('x')\n_result = limit(1/x, x, 0, dir='+')", ns)
    assert ns["_result"] == sympy.oo
    run_in_sandbox("def double(v):\n    return 2*v\n_result = double(21)", ns)
    assert ns["_result"] == 42


# --- scoping (generator expressions / lambdas see earlier variables)

def test_generator_expression_sees_earlier_variables():
    ns = make_namespace()
    run_in_sandbox("k = 3", ns)
    run_in_sandbox("_result = sum(k * i for i in [1, 2, 3])", ns)
    assert ns["_result"] == 18


def test_lambda_sees_earlier_variables():
    ns = make_namespace()
    run_in_sandbox("k = 2\nf = lambda v: v * k\n_result = f(5)", ns)
    assert ns["_result"] == 10


def test_namespaces_do_not_share_builtins():
    a = make_namespace()
    a["__builtins__"]["min"] = None
    assert make_namespace()["__builtins__"]["min"] is min


# --- eval_expression (used for the LLM's claimed answer)

def test_eval_expression_autocreates_symbols_and_functions():
    assert eval_expression("C1*exp(2*x)").free_symbols == {sympy.Symbol("C1"), sympy.Symbol("x")}
    assert str(eval_expression("Eq(y(x), C1*exp(x))")) == "Eq(y(x), C1*exp(x))"


def test_eval_expression_rejects_code():
    with pytest.raises(UnsafeCodeError):
        eval_expression("__import__('os').system('echo hi')")
