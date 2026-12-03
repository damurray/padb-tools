"""Sample-size expansion (docs/V4_PLAN.md section 6): how many more units before a spec claim can be made?

    plan_ = plan(result, confidence=0.90, reliability=0.90, target_yield=0.90, n_target=None)     # result = engine.evaluate(...)

The independent sample is the UNIT. Per slice (cleaned units only, so a removal shrinks n and the page shows the shrunken n):

* zero-failure demonstration -- the smallest n with reliability**n <= 1 - confidence (22 for 0.90 / 0.90), data independent;
* with the observed failures f -- the smallest total n such that the one-sided Clopper-Pearson upper bound on the unit FAILURE
  rate, at `confidence`, is <= 1 - target_yield, ASSUMING every added unit passes (binom.cdf(f; n, 1 - target) <= 1 - confidence);
* margin form -- each unit's worst margin to the limit (negative = fails) treated as a normal sample: the smallest n whose
  one-sided tolerance bound mean - k(n, P=reliability, C=confidence) * s stays on the passing side, with a "not reachable at any
  n" answer when mean / s <= z(P); k is the exact non-central-t factor. A NORMALITY ASSUMPTION, labelled as such;
* projection to n' units -- the unit yield at n' is Binomial(n', k/n) / n' exactly (a unit bootstrap of a pass/fail sample IS that),
  and the margin bound at n' is bootstrapped by resampling units (seeded mulberry32, B = 2000, so a page and this module agree
  bit for bit). Assumes the sample is representative; the interval is the answer, not a point;
* what-if -- "+a passing, +b failing units", or "+k units like serial X", pure arithmetic on k / n;
* priority -- slices ordered by the most units still needed (None = needs the most), ties by the widest interval.
"""
from __future__ import annotations

import math

from .stats import clopper_pearson

NMAX = 100000          # search ceiling for the binomial form: beyond it the answer is "more than NMAX"
KTAB_N = 500           # the k-factor table (and the projection ceiling) goes to this many units
BOOT_B = 2000
BOOT_SEED = 12345
_M32 = 0xFFFFFFFF


def _check_cr(confidence, reliability):
    if not (0.0 < confidence < 1.0) or not (0.0 < reliability < 1.0):
        raise ValueError("confidence and reliability must be strictly between 0 and 1")


def n_zero_fail(confidence, reliability):
    """Smallest n with reliability**n <= 1 - confidence."""
    _check_cr(confidence, reliability)
    n = max(1, int(math.log(1.0 - confidence) / math.log(reliability)))
    while reliability ** n > 1.0 - confidence:
        n += 1
    while n > 1 and reliability ** (n - 1) <= 1.0 - confidence:
        n -= 1
    return n


def n_binomial(f, n0, confidence, target):
    """Smallest TOTAL n >= max(n0, f) with binom.cdf(f; n, 1 - target) <= 1 - confidence (every added unit passes).

    -> n, or None when it needs more than NMAX units. `f` observed failing units among `n0` now.
    """
    from scipy.stats import binom
    _check_cr(confidence, target)
    f, n0 = int(f), int(n0)
    if f < 0 or n0 < f:
        raise ValueError("need 0 <= f <= n0")
    p = 1.0 - target
    lim = 1.0 - confidence

    def ok(n):
        return float(binom.cdf(f, n, p)) <= lim
    lo = max(n0, f, 1)
    if ok(lo):
        return lo
    hi = lo
    while not ok(hi):
        hi = hi * 2
        if hi > NMAX:
            if not ok(NMAX):
                return None
            hi = NMAX
            break
    while hi - lo > 1:               # ok(lo) is False, ok(hi) is True; cdf is decreasing in n
        mid = (lo + hi) // 2
        if ok(mid):
            hi = mid
        else:
            lo = mid
    return hi


def k_factor(n, reliability, confidence):
    """One-sided normal tolerance factor k(n, P, C) (exact, non-central t); n >= 2."""
    from scipy.stats import nct, norm
    _check_cr(confidence, reliability)
    if n < 2:
        raise ValueError("k needs n >= 2")
    return float(nct.ppf(confidence, n - 1, norm.ppf(reliability) * math.sqrt(n)) / math.sqrt(n))


_KT_CACHE = {}


def k_table(reliability, confidence, nmax=KTAB_N):
    """[k(2), k(3), ..., k(nmax)] -- embedded in the page (it has no non-central t). Cached: it is the slow part of a build."""
    key = (float(reliability), float(confidence), int(nmax))
    if key not in _KT_CACHE:
        _KT_CACHE[key] = [k_factor(n, reliability, confidence) for n in range(2, nmax + 1)]
    return list(_KT_CACHE[key])


def mean_sd(vals):
    """Mean and sample standard deviation of `vals` in the given order (two passes) -- the page does the same sums in the same order."""
    n = len(vals)
    tot = 0.0
    for v in vals:
        tot += v
    m = tot / n
    ss = 0.0
    for v in vals:
        ss += (v - m) * (v - m)
    return m, (math.sqrt(ss / (n - 1)) if n > 1 else 0.0)


def n_margin(mean, s, reliability, confidence, ktab=None):
    """Margin form -> {"status": "reachable"|"beyond"|"unreachable"|"nodata", "n": int|None}.

    reachable: first n (2..KTAB_N) with mean - k(n) * s >= 0; beyond: reachable only past KTAB_N units; unreachable: the observed
    mean is at or beyond the spec for every n (mean / s <= z(P), the large-n limit of k)."""
    from scipy.stats import norm
    if mean is None or s is None or not (math.isfinite(mean) and math.isfinite(s)):
        return {"status": "nodata", "n": None}
    if mean < 0 or (s == 0 and mean <= 0):
        return {"status": "unreachable", "n": None}
    if s == 0:
        return {"status": "reachable", "n": 2}
    if mean / s <= norm.ppf(reliability):
        return {"status": "unreachable", "n": None}
    kt = ktab if ktab is not None else k_table(reliability, confidence)
    for i, k in enumerate(kt):
        if mean - k * s >= 0:
            return {"status": "reachable", "n": i + 2}
    return {"status": "beyond", "n": None}


def mulberry32(seed):
    """The generator the page uses (Math.imul based), as a python closure -> floats in [0, 1)."""
    a = [seed & _M32]

    def rnd():
        a[0] = (a[0] + 0x6D2B79F5) & _M32
        x = a[0]
        t = ((x ^ (x >> 15)) * (1 | x)) & _M32
        t = ((t + (((t ^ (t >> 7)) * (61 | t)) & _M32)) & _M32) ^ t
        return ((t ^ (t >> 14)) & _M32) / 4294967296.0
    return rnd


def _nearest_rank(sorted_vals, pct):
    """pct is an integer percent: index ceil(pct * B / 100) - 1, clipped."""
    b = len(sorted_vals)
    i = -(-(pct * b) // 100) - 1
    return sorted_vals[max(0, min(b - 1, i))]


def bootstrap_margin(margins, n_target, ktab, B=BOOT_B, seed=BOOT_SEED):
    """Resample the units (with replacement) to `n_target` units B times -> the distribution of the tolerance bound mean - k * s.

    -> {"p5", "p50", "p95", "p_demonstrate"} (p_demonstrate = share of resamples whose bound is on the passing side)."""
    vals = sorted(margins)
    n = len(vals)
    if n < 2 or n_target < 2 or n_target > KTAB_N:
        raise ValueError("bootstrap needs >= 2 units and 2 <= n_target <= %d" % KTAB_N)
    k = ktab[n_target - 2]
    rnd = mulberry32(seed)
    bounds = []
    for _ in range(B):
        sample = [vals[int(rnd() * n)] for _i in range(n_target)]
        m, s = mean_sd(sample)
        bounds.append(m - k * s)
    bounds.sort()
    return {"p5": _nearest_rank(bounds, 5), "p50": _nearest_rank(bounds, 50), "p95": _nearest_rank(bounds, 95),
            "p_demonstrate": sum(1 for b in bounds if b >= 0.0) / float(B)}


def yield_projection(k_pass, n, n_target):
    """Unit yield at `n_target` units when the sample's pass rate k/n holds: exact binomial quantiles (5 / 50 / 95 %)."""
    from scipy.stats import binom
    p = k_pass / float(n)
    return {q: float(binom.ppf(qq, n_target, p)) / n_target for q, qq in (("p5", 0.05), ("p50", 0.50), ("p95", 0.95))}


def what_if(k_pass, n, add_pass=0, add_fail=0, confidence=0.90):
    """Unit yield and interval after adding units -> {"units", "pass", "yield", "ci"}."""
    kp, nn = k_pass + int(add_pass), n + int(add_pass) + int(add_fail)
    return {"units": nn, "pass": kp, "yield": (kp / nn) if nn else None, "ci": list(clopper_pearson(kp, nn, confidence)) if nn else [math.nan, math.nan]}


def plan(result, confidence=0.90, reliability=0.90, target_yield=None, n_target=None, add_pass=0, add_fail=0, like=None):
    """Per-slice sample-size answers from `engine.evaluate` output. `like` = (serial, k): add k units behaving like `serial` where it was measured."""
    from scipy.stats import norm  # noqa: F401  (import check: the margin form needs scipy)
    target = reliability if target_yield is None else target_yield
    _check_cr(confidence, reliability)
    _check_cr(confidence, target)
    ktab = k_table(reliability, confidence)
    nz = n_zero_fail(confidence, reliability)
    min_units = int(result.get("min_units", 6))
    by_slice = {}
    for u in result["units"]:
        by_slice.setdefault(u["key"], []).append(u)
    rows = []
    for s in result["slices"]:
        us = by_slice.get(s["key"], [])
        cl = [u for u in us if not u["removed"]]
        n = len(cl)
        if not n:
            continue
        f = sum(1 for u in cl if not u["passed"])
        kp = n - f
        ci = list(clopper_pearson(kp, n, confidence))
        nb = n_binomial(f, n, confidence, target)
        ms = sorted(u["margin"] for u in cl if u.get("margin") is not None and math.isfinite(u["margin"]))
        mean, sd = mean_sd(ms) if len(ms) >= 2 else (None, None)
        row = {"key": s["key"], "slice": s["slice"], "n": n, "n_collected": len(us), "fails": f, "yield": kp / n, "ci": ci,
               "inconclusive": n < min_units,
               "zero_fail": {"n": nz, "applies": f == 0, "more": max(0, nz - n) if f == 0 else None},
               "binomial": {"n": nb, "more": (None if nb is None else nb - n)},
               "margin": dict(n_margin(mean, sd, reliability, confidence, ktab), mean=mean, s=sd, n_units=len(ms)),
               "projection": None, "what_if": None}
        if n_target:
            proj = {"n_target": int(n_target), "yield": yield_projection(kp, n, int(n_target)), "margin": None}
            if len(ms) >= 2 and 2 <= int(n_target) <= KTAB_N:
                proj["margin"] = bootstrap_margin(ms, int(n_target), ktab)
            row["projection"] = proj
        ap, af = int(add_pass), int(add_fail)
        if like:
            ser, kk = like
            mine = [u for u in cl if u["serial"] == ser]
            if mine:
                if mine[0]["passed"]:
                    ap += int(kk)
                else:
                    af += int(kk)
        if ap or af:
            row["what_if"] = what_if(kp, n, ap, af, confidence)
        rows.append(row)
    order = sorted(range(len(rows)), key=lambda i: (rows[i]["binomial"]["more"] is not None, -(rows[i]["binomial"]["more"] or 0),
                                                    -(rows[i]["ci"][1] - rows[i]["ci"][0]), i))
    for rank, i in enumerate(order, 1):
        rows[i]["priority"] = rank
    return {"confidence": confidence, "reliability": reliability, "target_yield": target, "zero_fail_n": nz, "slices": rows,
            "limiting": rows[order[0]]["key"] if rows else None}
