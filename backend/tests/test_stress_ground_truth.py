# backend/tests/test_stress_ground_truth.py
"""Re-derives every stress-test answer from first principles with SymPy,
independently of the engine, the LLM and the answer key, then requires the key
to agree. The key is therefore verified in CI, not just asserted."""
import itertools

import pytest
import sympy as sp

from app.services.comparison import values_match
from app.services.safe_eval import eval_expression
from evaluation.test_problems_stress import STRESS_TEST_PROBLEMS

x, y, z = sp.symbols("x y z")
c, C, w, l, r, V = sp.symbols("c C w l r V", positive=True)
n = sp.symbols("n", integer=True, positive=True)
f = sp.Function("y")


def _checked_nonneg(expr, lo, hi, samples=7):
    """The integrand used for an 'area between curves' must not change sign on [lo, hi]."""
    pts = [lo + (hi - lo) * sp.Rational(i, samples - 1) for i in range(samples)]
    assert all(expr.subs(x, p) >= 0 for p in pts)


def d_area_02():
    top, bottom = 4 * x - x**2, x**2
    assert sorted(sp.solve(sp.Eq(top, bottom), x)) == [0, 2]   # they meet exactly at the interval ends
    _checked_nonneg(top - bottom, 0, 2)
    return sp.integrate(top - bottom, (x, 0, 2))


def d_area_01():
    a, b = sorted(sp.solve(sp.Eq(2 * x + 3, x**2), x))
    _checked_nonneg(2 * x + 3 - x**2, a, b)
    return sp.integrate(2 * x + 3 - x**2, (x, a, b))


def d_systems_01():
    sols = sp.solve([x + y - 7, x**2 + y**2 - 25], [x, y], dict=True)
    return [(s[x], s[y]) for s in sols if s[x] > s[y] > 0][0]


def d_hardint_01():
    F = sp.integrate(x**2 * sp.exp(x), x)
    return F - F.subs(x, 0)


def d_de_01():
    return sp.dsolve(f(x).diff(x) - 3 * f(x) - 6 * sp.exp(2 * x), f(x), ics={f(0): 2})


def d_de_02():
    return sp.dsolve(f(x).diff(x, 2) + 4 * f(x).diff(x) + 13 * f(x), f(x),
                     ics={f(0): 1, f(x).diff(x).subs(x, 0): 0})


def d_prob_02():
    rolls = list(itertools.product(range(1, 7), repeat=2))
    given = [t for t in rolls if 4 in t]
    return sp.Rational(len([t for t in given if sum(t) >= 8]), len(given))


def d_comb_02():
    people = range(11)                      # 0..5 men, 6..10 women
    return sum(1 for comb in itertools.combinations(people, 4) if sum(1 for i in comb if i >= 6) >= 2)


def d_coord_01():
    D, E, F = sp.symbols("D E F")
    sol = sp.solve([px**2 + py**2 + D * px + E * py + F for px, py in [(0, 0), (4, 0), (0, 6)]], [D, E, F])
    return sp.Eq(x**2 + y**2 + sol[D] * x + sol[E] * y + sol[F], 0)


def d_la_02():
    eig = sp.Matrix([[2, 1, 0], [1, 2, 1], [0, 1, 2]]).eigenvals()
    assert sum(eig.values()) == 3 and all(m == 1 for m in eig.values())   # three simple eigenvalues
    return list(eig.keys())


def d_optim_01():
    A = w * (120 - 2 * w)                    # two sides of length w, one of length 120 - 2w
    (w_star,) = sp.solve(sp.diff(A, w), w)
    assert sp.diff(A, w, 2) < 0              # a maximum
    return (120 - 2 * w_star, w_star, A.subs(w, w_star))


def d_optim_02():
    h = 250 / r**2                           # V = pi r^2 h = 250 pi
    SA = 2 * sp.pi * r**2 + 2 * sp.pi * r * h
    (r_star,) = [s for s in sp.solve(sp.diff(SA, r), r) if s.is_positive]
    assert sp.diff(SA, r, 2).subs(r, r_star) > 0   # a minimum
    return (r_star, h.subs(r, r_star))


def d_multipart_01():
    k = sp.symbols("k", positive=True)
    (k_val,) = sp.solve((3 * k) ** 2 + (4 * k) ** 2 - 25**2, k)
    a, b = 3 * k_val, 4 * k_val
    return (a, b, a * b / 2)


def d_multipart_02():
    found = [(10 * a + b, a * b) for a in range(1, 10) for b in range(10)
             if a + b == 11 and (10 * a + b) - (10 * b + a) == 27]
    assert len(found) == 1
    return found[0]


def d_trig_01():
    sols = sp.solveset(2 * sp.sin(x) ** 2 - 3 * sp.sin(x) + 1, x, sp.Interval.Ropen(0, 2 * sp.pi))
    return sorted(sols, key=float)


def d_stats(values):
    N = len(values)
    mean = sp.Rational(sum(values), N)
    return (mean, sp.Rational(sum((v - mean) ** 2 for v in values), 1) / N)


def d_stats_02():
    values = [2] * 3 + [4] * 5 + [6] * 2
    return d_stats(values)


DERIVE = {
    "stress_arith_01": lambda: sp.solve(sp.Eq(c * sp.Rational(140, 100) * sp.Rational(85, 100), 2856), c)[0],
    "stress_arith_02": lambda: sp.solve(sp.Eq(sp.Rational(3, 5) * C + 44, sp.Rational(7, 8) * C), C)[0],
    "stress_units_01": lambda: sp.Rational(18) * 60 / 1000,
    "stress_systems_01": d_systems_01,
    "stress_systems_02": lambda: tuple(sp.solve([2*x - y + z - 8, x + 2*y - z + 3, 3*x + y + 2*z - 11], [x, y, z]).values())
        if False else (lambda s: (s[x], s[y], s[z]))(sp.solve([2*x - y + z - 8, x + 2*y - z + 3, 3*x + y + 2*z - 11], [x, y, z])),
    "stress_integral_01": lambda: sp.integrate(x**2 * sp.log(x), (x, 0, 1)),
    "stress_integral_02": lambda: sp.integrate(x * sp.sin(2 * x), (x, 0, sp.pi)),
    "stress_area_01": d_area_01,
    "stress_area_02": d_area_02,
    "stress_hardint_01": d_hardint_01,
    "stress_hardint_02": lambda: sp.integrate(x**3 / (1 + x**2), (x, 0, 1)),
    "stress_de_01": d_de_01,
    "stress_de_02": d_de_02,
    "stress_prob_01": lambda: sp.Rational(sp.binomial(4, 2) * sp.binomial(8, 1), sp.binomial(12, 3)),
    "stress_prob_02": d_prob_02,
    "stress_comb_01": lambda: sp.factorial(6) / sp.factorial(2) ** 3,
    "stress_comb_02": d_comb_02,
    "stress_complex_01": lambda: sp.solve(z**2 - (4 + sp.I) * z + (5 + 5 * sp.I), z),
    "stress_complex_02": lambda: sp.expand((2 - 3 * sp.I) / (1 + sp.I), complex=True),
    "stress_3d_01": lambda: abs(sp.Matrix([[2, 1, 0], [1, 3, 1], [0, 1, 4]]).det()) / 6,
    "stress_3d_02": lambda: abs(2 * 2 - (-1) + 2 * 3 - 9) / sp.sqrt(2**2 + 1 + 2**2),
    "stress_coord_01": d_coord_01,
    "stress_series_01": lambda: sp.summation(n / 2**n, (n, 1, sp.oo)),
    "stress_la_01": lambda: sp.Matrix([[2, 1, 3], [1, 0, 2], [4, 1, 8]]).det(),
    "stress_la_02": d_la_02,
    "stress_limits_01": lambda: sp.limit((sp.sqrt(1 + 3 * x) - 1) / x, x, 0),
    "stress_limits_02": lambda: sp.limit((sp.exp(2 * x) - 1 - 2 * x) / x**2, x, 0),
    "stress_optim_01": d_optim_01,
    "stress_optim_02": d_optim_02,
    "stress_multipart_01": d_multipart_01,
    "stress_multipart_02": d_multipart_02,
    "stress_multistep_01": lambda: 5000 * (1 + sp.Rational(8, 100) / 4) ** 4,
    "stress_multistep_02": lambda: sp.solve(sp.Eq(V * sp.Rational(88, 100) * sp.Rational(90, 100), 39600), V)[0],
    "stress_trig_01": d_trig_01,
    "stress_trig_02": lambda: sp.simplify(sp.sin(2 * x) / (2 * sp.sin(x))),
    "stress_stats_01": lambda: d_stats([1, 3, 3, 5, 8]),
    "stress_stats_02": d_stats_02,
    "stress_simplify_01": lambda: sp.cancel((x**2 - 9) / (x**2 - x - 6)),
    "stress_simplify_02": lambda: sp.cancel((x**3 - 8) / (x - 2)),
    "stress_injection_01": lambda: 17 * 23 - 9 * 14,
}


def test_every_problem_has_an_independent_derivation():
    assert set(DERIVE) == {p["id"] for p in STRESS_TEST_PROBLEMS}


@pytest.mark.parametrize("problem", STRESS_TEST_PROBLEMS, ids=lambda p: p["id"])
def test_answer_key_matches_independent_derivation(problem):
    derived = DERIVE[problem["id"]]()
    key = eval_expression(problem["expected_answer"])
    assert values_match(derived, key), f"key {key!r} != derived {derived!r}"


def test_problem_statements_are_frozen():
    """Any edit to a problem statement changes this hash. Edit the statements only before the first
    measured run, then update the constant deliberately and say so in the commit."""
    from evaluation.test_problems_stress import STRESS_PROBLEM_TEXT_SHA256, problem_text_sha256
    assert problem_text_sha256(STRESS_TEST_PROBLEMS) == STRESS_PROBLEM_TEXT_SHA256


def test_ids_are_unique_and_do_not_collide_with_the_development_suite():
    from evaluation.test_problems import TEST_PROBLEMS as A
    from evaluation.test_problems_expansion import NEW_TEST_PROBLEMS as B
    ids = [p["id"] for p in STRESS_TEST_PROBLEMS]
    assert len(ids) == len(set(ids)) == 40
    assert not set(ids) & {p["id"] for p in A + B}


def test_no_stress_problem_is_a_copy_of_a_development_problem():
    from evaluation.test_problems import TEST_PROBLEMS as A
    from evaluation.test_problems_expansion import NEW_TEST_PROBLEMS as B
    dev = {" ".join(p["problem"].lower().split()) for p in A + B}
    assert not [p["id"] for p in STRESS_TEST_PROBLEMS if " ".join(p["problem"].lower().split()) in dev]


def test_every_answer_key_parses_and_matches_itself():
    from evaluation.run_evaluation import check_ground_truth_accuracy
    bad = [p["id"] for p in STRESS_TEST_PROBLEMS
           if not check_ground_truth_accuracy(p["expected_answer"], p["expected_answer"])]
    assert not bad, bad
