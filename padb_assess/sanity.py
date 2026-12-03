"""Sanity checks on a set of removals (docs/V4_PLAN.md section 5, "Sanity panel").

    s = sanity(result, target_yield)        # result = engine.evaluate(...)

Four questions, each answered from the per-unit rows `engine.evaluate` returns, so the page (a line-for-line port in
report_js.py) and this module can be held to each other:

* concentration -- are the removed unit-slices piled up on one station / date / slice value? A removal set that lands on
  ONE station or ONE day is a test problem, not a unit problem. One-sided hypergeometric p-value: the chance that removing
  this many unit-slices AT RANDOM would take at least as many from that value. Flagged when p <= ALPHA, at least
  MIN_REMOVED were removed and at least MIN_REMOVED of them carry the value.
* distribution -- the per-unit WORST MARGIN (the smallest of limit - value / value - limit over its scored points; negative
  = fails, 0 = exactly on the limit) of the removed vs the kept unit-slices, binned on shared edges.
* flips -- slices whose verdict changes when the removals are applied. A slice is `meets` when its unit yield >= the
  target, `below` when not, `inconclusive` when it has fewer than min_units scored units; compared as collected vs cleaned.
* multi -- units removed from more than one slice (removed from every slice they were measured in = a unit-level problem).

The attribution of a unit-slice to a station / date is the value holding most of its scored points (ties: the smallest
string), computed in engine.evaluate.
"""
from __future__ import annotations

import math

ALPHA = 0.05
MIN_REMOVED = 3
NBINS = 12


def _attrs(units):
    """-> [(attribute label, value getter)] for the attributes with at least two distinct values among `units`."""
    out = []
    cands = [("Station", lambda u: u.get("station", "")), ("Date", lambda u: u.get("date", ""))]
    dims = list(units[0]["slice"].keys()) if units else []
    cands += [("Slice: " + d, (lambda d: lambda u: u["slice"].get(d, ""))(d)) for d in dims]
    for label, get in cands:
        if len({get(u) for u in units}) >= 2:
            out.append((label, get))
    return out


def concentration(result, min_removed=MIN_REMOVED, alpha=ALPHA):
    """-> {"removed": n, "total": N, "rows": [...], "flags": [rows flagged]}; rows = attribute, value, removed, all, shares, p, flag."""
    from scipy.stats import hypergeom
    units = result["units"]
    N = len(units)
    removed = [u for u in units if u["removed"]]
    n = len(removed)
    rows = []
    if n:
        for label, get in _attrs(units):
            vals = sorted({get(u) for u in units}, key=str)
            for v in vals:
                K = sum(1 for u in units if get(u) == v)
                k = sum(1 for u in removed if get(u) == v)
                p = float(hypergeom.sf(k - 1, N, K, n)) if k > 0 else 1.0
                flag = bool(n >= min_removed and k >= min_removed and p <= alpha and (k / n) > (K / N))
                rows.append({"attr": label, "value": v, "removed": k, "all": K, "share_removed": k / n, "share_all": K / N, "p": p, "flag": flag})
    return {"removed": n, "total": N, "rows": rows, "flags": [r for r in rows if r["flag"]]}


def distribution(result, key=None, nbins=NBINS):
    """Removed vs kept worst margin for the unit-slices of slice `key` (None = every slice). -> dict or None when no unit has a margin."""
    units = [u for u in result["units"] if (key is None or u["key"] == key) and u.get("margin") is not None and math.isfinite(u["margin"])]
    if not units:
        return None
    ms = [u["margin"] for u in units]
    lo, hi = min(ms), max(ms)
    if hi == lo:
        hi = lo + 1.0
    w = (hi - lo) / nbins
    edges = [lo + i * w for i in range(nbins + 1)]
    edges[-1] = hi

    def counts(vals):
        c = [0] * nbins
        for v in vals:
            i = 0
            while i + 1 < nbins and v >= edges[i + 1]:
                i += 1
            c[i] += 1
        return c

    def stats(vals):
        if not vals:
            return {"n": 0, "mean": None, "median": None, "min": None, "max": None}
        s = sorted(vals)
        n = len(s)
        med = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0
        tot = 0.0
        for v in vals:
            tot += v
        return {"n": n, "mean": tot / n, "median": med, "min": s[0], "max": s[-1]}
    kept = [u["margin"] for u in units if not u["removed"]]
    gone = [u["margin"] for u in units if u["removed"]]
    return {"edges": edges, "kept": counts(kept), "removed": counts(gone), "stats": {"kept": stats(kept), "removed": stats(gone), "all": stats(ms)}}


def _state(units, inconclusive, unit_yield, target):
    if inconclusive:
        return "inconclusive"
    return "meets" if (unit_yield is not None and unit_yield >= target) else "below"


def flips(result, target):
    """-> [{"key", "slice", "before", "after", "yield_before", "yield_after"}] for slices whose verdict changes under the removals."""
    mu = int(result.get("min_units", 6))
    out = []
    for s in result["slices"]:
        c, k = s["collected"], s["cleaned"]
        before = _state(c["units"], c["units"] < mu, None if c["units"] == 0 else c["unit_yield"], target)
        after = _state(k["units"], s["inconclusive"], None if k["units"] == 0 else k["unit_yield"], target)
        if before != after:
            out.append({"key": s["key"], "slice": s["slice"], "before": before, "after": after, "yield_before": c["unit_yield"], "yield_after": k["unit_yield"]})
    return out


def multi(result):
    """Units removed from two or more slices -> [{"serial", "removed_slices", "slices", "all"}], most-removed first."""
    per = {}
    for u in result["units"]:
        r = per.setdefault(u["serial"], [0, 0])
        r[1] += 1
        r[0] += 1 if u["removed"] else 0
    rows = [{"serial": s, "removed_slices": r, "slices": t, "all": r == t} for s, (r, t) in per.items() if r >= 2]
    rows.sort(key=lambda d: (-d["removed_slices"], d["serial"]))
    return rows


def sanity(result, target_yield=0.90, key=None):
    return {"concentration": concentration(result), "distribution": distribution(result, key), "flips": flips(result, target_yield), "multi": multi(result)}
