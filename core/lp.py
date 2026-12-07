"""
Small dense two-phase simplex solver (stdlib only).

Used by the charge recipe optimizer. Problems there have ~10-25 variables and
~20-40 constraints, so a dense tableau is fast, exact and dependency-free.

    minimize  c . x
    subject to  each row: a . x (<=, >=, =) b,   x >= 0
"""

from typing import List, Optional, Sequence, Tuple

_EPS = 1e-9
_PERTURB = 1e-9

Row = Tuple[Sequence[float], str, float]  # (coefficients, "<=" | ">=" | "=", rhs)


def _pivot(t: List[List[float]], basis: List[int], r: int, c: int) -> None:
    pr = t[r]
    pv = pr[c]
    for j in range(len(pr)):
        pr[j] /= pv
    for i, row in enumerate(t):
        if i != r:
            f = row[c]
            if abs(f) > _EPS:
                for j in range(len(row)):
                    row[j] -= f * pr[j]
    basis[r] = c


def _run(t: List[List[float]], basis: List[int], cost: List[float], allowed: int, max_iter: int) -> bool:
    """
    Minimizes cost over the tableau (columns >= `allowed` never enter). False if unbounded.
    Pricing: most negative reduced cost (fast); switches to Bland's rule (lowest index,
    cycle-free) while pivots are degenerate, and back once progress resumes.
    """
    m = len(t)
    width = len(t[0]) - 1
    degenerate_run = 0
    # Reduced-cost tolerance relative to the cost scale: with large costs, rounding noise
    # would otherwise look like an improving direction and the solver would pivot forever.
    tol = _EPS * max(1.0, max((abs(x) for x in cost), default=1.0))
    for _ in range(max_iter):
        in_basis = set(basis)
        cb = [cost[b] for b in basis]
        bland = degenerate_run > 30
        entering, best_rj = -1, -tol
        for j in range(allowed):
            if j in in_basis:
                continue
            rj = cost[j]
            for i in range(m):
                a = t[i][j]
                if a:
                    rj -= cb[i] * a
            if rj < best_rj:
                entering, best_rj = j, rj
                if bland:
                    break
        if entering < 0:
            return True
        best_r, best_ratio = -1, None
        for i in range(m):
            a = t[i][entering]
            if a > _EPS:
                ratio = t[i][width] / a
                if (best_ratio is None or ratio < best_ratio - _EPS
                        or (abs(ratio - best_ratio) <= _EPS and basis[i] < basis[best_r])):
                    best_r, best_ratio = i, ratio
        if best_r < 0:
            return False
        degenerate_run = degenerate_run + 1 if best_ratio <= _EPS else 0
        _pivot(t, basis, best_r, entering)
    raise RuntimeError("simplex did not converge")


def solve_lp(c: Sequence[float], rows: Sequence[Row], max_iter: int = 50000) -> Optional[Tuple[List[float], float]]:
    """Returns (x, objective) for the minimization, or None if infeasible or unbounded."""
    n = len(c)
    norm = []
    for k, (coeffs, sense, rhs) in enumerate(rows):
        # Tiny, distinct perturbation of the right-hand sides breaks ties between degenerate
        # vertices, which otherwise lets floating-point simplex cycle.
        if sense != "=":
            rhs += _PERTURB * (1 + k % 97) * (1 if sense == "<=" else -1)
        coeffs = list(coeffs)
        if rhs < 0:
            coeffs = [-a for a in coeffs]
            rhs = -rhs
            sense = {"<=": ">=", ">=": "<=", "=": "="}[sense]
        norm.append((coeffs, sense, rhs))

    n_slack = sum(1 for _, s, _ in norm if s in ("<=", ">="))
    n_art = sum(1 for _, s, _ in norm if s in (">=", "="))
    width = n + n_slack + n_art
    t: List[List[float]] = []
    basis: List[int] = []
    si, ai = n, n + n_slack
    for coeffs, sense, rhs in norm:
        row = coeffs + [0.0] * (n_slack + n_art) + [rhs]
        if sense == "<=":
            row[si] = 1.0
            basis.append(si)
            si += 1
        elif sense == ">=":
            row[si] = -1.0
            si += 1
            row[ai] = 1.0
            basis.append(ai)
            ai += 1
        else:
            row[ai] = 1.0
            basis.append(ai)
            ai += 1
        t.append(row)

    art_start = n + n_slack
    if n_art:
        phase1 = [0.0] * art_start + [1.0] * n_art
        _run(t, basis, phase1, width, max_iter)
        if sum(t[i][width] for i in range(len(t)) if basis[i] >= art_start) > 1e-7:
            return None  # infeasible
        # Drive zero-valued artificials out of the basis; drop redundant rows.
        i = 0
        while i < len(t):
            if basis[i] >= art_start:
                col = next((j for j in range(art_start) if abs(t[i][j]) > _EPS), None)
                if col is None:
                    t.pop(i)
                    basis.pop(i)
                    continue
                _pivot(t, basis, i, col)
            i += 1

    phase2 = list(c) + [0.0] * (width - n)
    if not _run(t, basis, phase2, art_start, max_iter):
        return None  # unbounded
    x = [0.0] * n
    for i, b in enumerate(basis):
        if b < n:
            x[b] = max(0.0, t[i][width])
    return x, sum(ci * xi for ci, xi in zip(c, x))
