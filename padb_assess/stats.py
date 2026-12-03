"""Small statistics the assessment engine needs (docs/V4_PLAN.md sections 4 and 6)."""
from __future__ import annotations

import math


def clopper_pearson(k: int, n: int, confidence: float = 0.90):
    """Exact two-sided binomial interval for k successes in n trials at `confidence` -> (lo, hi); (nan, nan) when n == 0.

    The interval is deliberately wide for small n: with 12 units and 9 passing the unit yield is nowhere near known to 1%, and the
    page must say so (the independent sample is the UNIT, not the point).
    """
    if n <= 0:
        return (math.nan, math.nan)
    if not (0.0 < confidence < 1.0):
        raise ValueError("confidence must be strictly between 0 and 1")
    k = int(k)
    n = int(n)
    if k < 0 or k > n:
        raise ValueError("k must be between 0 and n")
    from scipy.stats import beta
    a = (1.0 - confidence) / 2.0
    lo = 0.0 if k == 0 else float(beta.ppf(a, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1.0 - a, k + 1, n - k))
    return (lo, hi)


def cp_lower(k: int, n: int, confidence: float = 0.90) -> float:
    """One-sided exact lower bound on the unit yield for k passes in n units at `confidence` (0 when k == 0; nan when n == 0).

    The bound the "demonstrate the target" questions use (the zero-failure demonstration is its k == n case: R**n <= 1 - C).
    """
    if n <= 0:
        return math.nan
    if not (0.0 < confidence < 1.0):
        raise ValueError("confidence must be strictly between 0 and 1")
    k, n = int(k), int(n)
    if k < 0 or k > n:
        raise ValueError("k must be between 0 and n")
    if k == 0:
        return 0.0
    from scipy.stats import beta
    return float(beta.ppf(1.0 - confidence, k, n - k + 1))
