# backend/app/services/result_formatting.py
"""Turns raw SymPy objects into display strings / LaTeX. Runs inside the
sandbox worker (trusted code, real SymPy - not the restricted namespace)."""
import sympy

APPROXIMATION_SUFFIX = " (numerically approximated - closed-form not found)"
MAX_RESULT_CHARS = 20000


def clean_number(value):
    """Integer-valued floats become ints; other floats keep 6 significant digits."""
    if isinstance(value, (sympy.Float, float)):
        try:
            as_float = float(value)
            if as_float == int(as_float):
                return sympy.Integer(int(as_float))
            return float(f"{as_float:.6g}")
        except (OverflowError, ValueError):
            return value
    return value


def _tidy_floats(expr):
    """2.0*x - 1.0 -> 2*x - 1 (integer-valued Floats inside expressions)."""
    if not isinstance(expr, sympy.Basic) or not expr.has(sympy.Float):
        return expr
    try:
        return expr.replace(
            lambda e: isinstance(e, sympy.Float) and e.is_finite and float(e).is_integer(),
            lambda e: sympy.Integer(int(e)),
        )
    except Exception:
        return expr


def evaluate_value(value):
    """Forces lazy objects to evaluate. Returns (value, approximated).
    Unevaluated integrals fall back to a numeric approximation."""
    if isinstance(value, (list, tuple)):
        items = [evaluate_value(v)[0] for v in value]
        return type(value)(items), False
    if hasattr(value, "doit"):
        try:
            value = value.doit()
        except Exception:
            pass
    approximated = False
    if isinstance(value, sympy.Basic) and value.has(sympy.Integral):
        try:
            numeric = value.evalf()
            if not numeric.has(sympy.Integral):
                return numeric, True
        except Exception:
            pass
    return value, approximated


def clean_result(value) -> str:
    try:
        value, approximated = evaluate_value(value)
        if isinstance(value, (list, tuple)):
            text = str([_tidy_floats(clean_number(v)) for v in value])
        elif isinstance(value, dict):
            text = str({k: _tidy_floats(clean_number(v)) for k, v in value.items()})
        else:
            text = str(_tidy_floats(clean_number(value)))
        if approximated:
            text += APPROXIMATION_SUFFIX
    except Exception:
        text = str(value)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + " ...[truncated]"
    return text


def to_latex(value) -> str | None:
    try:
        value, _ = evaluate_value(value)
        if isinstance(value, (list, tuple)):
            value = [_tidy_floats(clean_number(v)) for v in value]
        elif isinstance(value, dict):
            value = {k: _tidy_floats(clean_number(v)) for k, v in value.items()}
        else:
            value = _tidy_floats(clean_number(value))
        text = sympy.latex(value)
        return text if len(text) <= MAX_RESULT_CHARS else None
    except Exception:
        return None
