"""Two-phase simplex solver used by the charge recipe optimizer."""
import pytest

from problem2.core.lp import solve_lp


def test_minimizes_with_mixed_constraints():
    # min 2x + 3y  s.t.  x + y = 10,  x <= 6,  y >= 1
    x, obj = solve_lp([2.0, 3.0], [([1, 1], "=", 10), ([1, 0], "<=", 6), ([0, 1], ">=", 1)])
    assert x == pytest.approx([6.0, 4.0])
    assert obj == pytest.approx(24.0)


def test_negative_rhs_is_normalized():
    # -x <= -3  means x >= 3
    x, obj = solve_lp([1.0], [([-1], "<=", -3)])
    assert x == pytest.approx([3.0]) and obj == pytest.approx(3.0)


def test_infeasible_returns_none():
    assert solve_lp([1.0, 1.0], [([1, 1], "<=", 2), ([1, 1], ">=", 5)]) is None


def test_redundant_equalities_are_handled():
    x, obj = solve_lp([1.0, 2.0], [([1, 1], "=", 4), ([2, 2], "=", 8)])
    assert sum(x) == pytest.approx(4.0) and obj == pytest.approx(4.0)
