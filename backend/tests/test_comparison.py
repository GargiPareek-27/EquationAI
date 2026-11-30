# backend/tests/test_comparison.py
import pytest
import sympy as sp

from app.services.comparison import values_match

x, y = sp.symbols("x y")


@pytest.mark.parametrize("a,b", [
    (5, sp.Integer(5)),
    (0.272198, sp.pi * sp.log(2) / 8),            # rounded decimal vs closed form
    ([5], 5),                                       # one-element list vs scalar
    ([sp.pi / 3, 5 * sp.pi / 3], [5 * sp.pi / 3, sp.pi / 3]),  # solution lists: order-free
    ({5: 1, 2: 1}, [5, 2]),                         # eigenvals() dict vs list
    ({5: 1, 2: 1}, {2: 1, 5: 1}),
    ((8, 5), (8, 5)),                               # multi-part answer, ordered
    (sp.Tuple(8, 5), (8, 5)),
    (sp.Eq(2 * y, 4 * x - 2), sp.Eq(y, 2 * x - 1)),  # equation up to a constant factor
    (sp.Eq(y, 2.0 * x - 1.0), sp.Eq(y, 2 * x - 1)),
    (sp.Matrix([[1, 2], [3, 4]]), sp.Matrix([[1, 2], [3, 4]])),
    (sp.sin(x) ** 2 + sp.cos(x) ** 2, 1),
    # "f(x) = expr" vs the bare right-hand side (found by the live de_02 run)
    ((sp.Symbol("C1") + sp.Symbol("C2") * sp.exp(x)) * sp.exp(2 * x),
     sp.Eq(sp.Function("y")(x), sp.Symbol("C1") * sp.exp(2 * x) + sp.Symbol("C2") * sp.exp(3 * x))),
    (sp.Eq(y, 2 * x - 1), 2 * x - 1),
    (2 * x - 1, sp.Eq(y, 2 * x - 1)),
])
def test_matches(a, b):
    assert values_match(a, b)


@pytest.mark.parametrize("a,b", [
    (5, 6),
    (0.0001, 0),                                    # absolute tolerance would have passed this
    ((8, 5), (5, 8)),                               # swapped parts must NOT match
    ([1, 2], [1, 2, 3]),
    ({5: 1}, {5: 2}),
    (sp.Eq(y, 2 * x - 1), sp.Eq(y, 2 * x + 1)),
    (sp.Eq(y, x), 5),
    ([1, 2], 1),
    (0.2723, sp.pi * sp.log(2) / 8),
    (sp.Eq(x ** 2 + y, 3), 3),                      # lhs is not a lone unknown
    (sp.Eq(y, 2 * x + 1), 2 * x - 1),
])
def test_mismatches(a, b):
    assert not values_match(a, b)
