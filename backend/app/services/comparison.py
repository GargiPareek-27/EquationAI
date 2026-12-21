# backend/app/services/comparison.py
"""Compares two SymPy answers. Works on real objects (never strings), so
no parsing / eval happens here. Handles numbers, symbolic expressions,
equations (up to a constant factor), lists / sets (order-insensitive),
tuples and matrices (ordered), and dicts such as eigenvalue results."""
import sympy

REL_TOL = 1e-4
ABS_TOL = 1e-9


def _is_bare_unknown(x) -> bool:
    return isinstance(x, (sympy.Symbol, sympy.core.function.AppliedUndef))


def _is_ordered(x) -> bool:
    return isinstance(x, (tuple, sympy.Tuple, sympy.MatrixBase))


def _is_unordered_seq(x) -> bool:
    return isinstance(x, (list, set, frozenset, sympy.FiniteSet))


def _as_list(x) -> list:
    if isinstance(x, sympy.MatrixBase):
        return [tuple(row) for row in x.tolist()] if x.rows > 1 and x.cols > 1 else list(x)
    return list(x)


def _compare_ordered(a: list, b: list) -> bool:
    return len(a) == len(b) and all(values_match(x, y) for x, y in zip(a, b))


def _is_seq(x) -> bool:
    return _is_ordered(x) or _is_unordered_seq(x)


def _is_dict(x) -> bool:
    return isinstance(x, (dict, sympy.Dict))


def _dict_to_seq(d):
    """eigenvals() style dicts ({5: 1, 2: 1}) -> their keys; solve(..., dict=True)
    style dicts ({x: 5}) -> their values."""
    keys, values = list(d.keys()), list(d.values())
    if all(not getattr(k, "free_symbols", None) for k in keys):
        return keys
    return values


def _numeric_match(a, b) -> bool | None:
    """True/False when both are plain numbers, None when not comparable numerically."""
    try:
        if getattr(a, "free_symbols", None) or getattr(b, "free_symbols", None):
            return None
        ca, cb = complex(sympy.N(a)), complex(sympy.N(b))
    except (TypeError, ValueError):
        return None
    if ca != ca or cb != cb:  # NaN
        return False
    if ca == cb:
        return True
    scale = max(abs(ca), abs(cb))
    return abs(ca - cb) <= max(ABS_TOL, REL_TOL * scale)


def _symbolic_match(a, b) -> bool:
    try:
        if sympy.simplify(a - b) == 0:
            return True
    except Exception:
        pass
    try:
        return bool(a.equals(b))
    except Exception:
        return a == b


def _equation_match(a: sympy.Equality, b: sympy.Equality) -> bool:
    """Equations match if lhs-rhs agree up to a non-zero constant factor
    (so 2y = 4x - 2 matches y = 2x - 1)."""
    da, db = a.lhs - a.rhs, b.lhs - b.rhs
    if _symbolic_match(da, db):
        return True
    try:
        if da == 0 or db == 0:
            return False
        ratio = sympy.simplify(da / db)
        return bool(ratio.is_number and ratio != 0 and ratio.is_finite)
    except Exception:
        return False


def values_match(executed, expected) -> bool:
    if _is_dict(executed) and _is_dict(expected):
        if len(executed) != len(expected):
            return False
        remaining = dict(expected)
        for k, v in executed.items():
            hit = next((ek for ek in remaining if values_match(k, ek) and values_match(v, remaining[ek])), None)
            if hit is None:
                return False
            remaining.pop(hit)
        return True

    if _is_dict(executed):
        executed = _dict_to_seq(executed)
    if _is_dict(expected):
        expected = _dict_to_seq(expected)

    if isinstance(executed, sympy.MatrixBase) and isinstance(expected, sympy.MatrixBase):
        # a 2x1 column and a 1x2 row are different answers even though they hold the same numbers
        return executed.shape == expected.shape and _compare_ordered(list(executed), list(expected))

    if _is_seq(executed) and _is_seq(expected):
        ea, eb = _as_list(executed), _as_list(expected)
        if len(ea) != len(eb):
            return False
        # Order matters as soon as EITHER side is an ordered collection (tuple / Matrix) and the other
        # is a tuple or a list: (8, 5) must not match [5, 8]. Only list-vs-list and anything involving
        # a set is compared order-insensitively (e.g. several roots of an equation).
        either_ordered = _is_ordered(executed) or _is_ordered(expected)
        other_is_sequence = (
            (_is_ordered(executed) and isinstance(expected, (tuple, list, sympy.Tuple, sympy.MatrixBase)))
            or (_is_ordered(expected) and isinstance(executed, (tuple, list, sympy.Tuple, sympy.MatrixBase)))
        )
        if either_ordered and other_is_sequence:
            return _compare_ordered(ea, eb)
        remaining = list(eb)
        for item in ea:
            idx = next((i for i, cand in enumerate(remaining) if values_match(item, cand)), None)
            if idx is None:
                return False
            remaining.pop(idx)
        return True

    # a one-element collection vs a scalar: compare the element
    if _is_seq(executed) and len(_as_list(executed)) == 1 and not _is_seq(expected):
        return values_match(_as_list(executed)[0], expected)
    if _is_seq(expected) and len(_as_list(expected)) == 1 and not _is_seq(executed):
        return values_match(executed, _as_list(expected)[0])
    if _is_seq(executed) or _is_seq(expected):
        return False

    if isinstance(executed, sympy.Equality) and isinstance(expected, sympy.Equality):
        return _equation_match(executed, expected)
    if isinstance(executed, sympy.Equality) or isinstance(expected, sympy.Equality):
        # "y(x) = <expr>" and a bare "<expr>" are the same answer: compare the
        # right-hand side. Only when one side is a lone unknown, so that e.g.
        # "x**2 + y = 3" is never mistaken for "3".
        equation, other = (executed, expected) if isinstance(executed, sympy.Equality) else (expected, executed)
        if _is_bare_unknown(equation.lhs):
            return values_match(equation.rhs, other)
        if _is_bare_unknown(equation.rhs):
            return values_match(equation.lhs, other)
        return False

    executed = sympy.sympify(executed) if isinstance(executed, (int, float, complex)) else executed
    expected = sympy.sympify(expected) if isinstance(expected, (int, float, complex)) else expected

    numeric = _numeric_match(executed, expected)
    if numeric is not None:
        return numeric
    return _symbolic_match(executed, expected)


def canonicalize(value):
    """Replaces every Symbol by an assumption-free Symbol with the same name, so `x` declared positive and a plain `x`
    count as the same variable when GRADING an answer object against a ground truth.

    A Symbol named `I` is NOT turned into the imaginary unit, and `i` is not turned into `I`: a plan that used a plain
    symbol where the constant was meant must stay visibly different, which is exactly what text round-tripping hid."""
    if isinstance(value, (list, tuple)):
        return type(value)(canonicalize(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return type(value)(canonicalize(v) for v in value)
    if isinstance(value, dict):
        return {canonicalize(k): canonicalize(v) for k, v in value.items()}
    if isinstance(value, sympy.MatrixBase):      # a mutable Matrix is not a SymPy Basic, so handle it explicitly
        return value.applyfunc(canonicalize)
    if isinstance(value, sympy.Basic):
        mapping = {s: sympy.Symbol(s.name) for s in value.free_symbols if isinstance(s, sympy.Symbol)}
        return value.xreplace(mapping) if mapping else value
    return value
