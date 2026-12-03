"""Drift / stability check (docs/V4_PLAN.md section 7, item 6): is a slice's problem a TEST problem rather than a unit problem?

    dr = drift(result)            # result = engine.evaluate(...)

Per slice, over ALL collected units of the slice (the question is what the data say before any removal), from the per-unit rows the
engine already returns (the unit's worst margin, the station and the calendar date holding most of its scored points):

* trend over time -- Kendall's tau-b between the unit's date and its worst margin (ties in either variable allowed), two-sided
  p-value from the tie-corrected normal approximation of S (the same asymptotic test as `scipy.stats.kendalltau`, no continuity
  correction). tau < 0: later units have SMALLER margins (the population is drifting toward / past the limit); tau > 0: larger.
  Needs >= MIN_TREND_UNITS units with a date and >= MIN_DATES distinct dates, else `trend_status` = "not_testable".
* station concentration / date concentration -- are the FAILING units piled up on one station or one date? One-sided hypergeometric
  p: the chance that F failing units picked at random among the N units of the slice would put at least k on a value held by K
  units. Flagged when there are at least MIN_FAILS failing units, at least MIN_FAILS of them on the value, p <= ALPHA and the
  value's share of the failures exceeds its share of the units. Needs >= 2 distinct stations / dates.
* per failing unit: its date, station, margin, whether it is on the slice's NEWEST date, and whether it sits on a flagged station.

A slice with fewer units than the job's min_units is shown but never flagged (inconclusive). Every flag is a POINTER, not proof:
the p-values are not corrected for the number of slices and tests, so `summary` states how many tests ran and how many flags 5 %
alone would give. Station and date are the only attributes the engine records; a condition such as firmware is a slice dimension
(its values are separate slices) rather than a drift attribute. This module only describes: it never changes a recommendation,
a decision or a verdict.
"""
from __future__ import annotations

import math

ALPHA = 0.05
MIN_FAILS = 3
MIN_DATES = 3
MIN_TREND_UNITS = 4


def _cmp(a, b):
    """+1 when b > a, -1 when b < a, 0 when equal (works for numbers and for date strings)."""
    return (b > a) - (b < a)


def _tie_terms(vals):
    """-> (sum t(t-1)/2, sum t(t-1)(2t+5), sum t(t-1)(t-2), sum t(t-1)) over the groups of equal values (exact integers)."""
    cnt = {}
    for v in vals:
        cnt[v] = cnt.get(v, 0) + 1
    a = b = c = d = 0
    for t in cnt.values():
        a += t * (t - 1) // 2
        b += t * (t - 1) * (2 * t + 5)
        c += t * (t - 1) * (t - 2)
        d += t * (t - 1)
    return a, b, c, d


def kendall(xs, ys):
    """Kendall tau-b of paired samples with the tie-corrected normal-approximation p -> {"n", "S", "tau", "z", "p", "status"}.

    status "ok", or "constant" when one variable has no spread (tau undefined)."""
    n = len(xs)
    S = 0
    for i in range(n):
        for j in range(i + 1, n):
            S += _cmp(xs[i], xs[j]) * _cmp(ys[i], ys[j])
    n0 = n * (n - 1) // 2
    t1, tb, tc, td = _tie_terms(xs)
    u1, ub, uc, ud = _tie_terms(ys)
    out = {"n": n, "S": S, "tau": None, "z": None, "p": None, "status": "ok"}
    if n < 2 or n0 - t1 == 0 or n0 - u1 == 0:
        out["status"] = "constant"
        return out
    out["tau"] = S / math.sqrt((n0 - t1) * (n0 - u1))
    var = (n * (n - 1) * (2 * n + 5) - tb - ub) / 18.0
    if n > 2:
        var += (tc * uc) / (9.0 * n * (n - 1) * (n - 2))
    var += (td * ud) / (2.0 * n * (n - 1))
    if not var > 0.0:
        out["status"] = "constant"
        return out
    z = S / math.sqrt(var)
    out["z"] = z
    out["p"] = math.erfc(abs(z) / math.sqrt(2.0))
    return out


def _hyper_sf(k, N, K, n):
    """P(X >= k) for X ~ Hypergeometric(N, K, n) (n draws without replacement, K marked among N)."""
    from scipy.stats import hypergeom
    return float(hypergeom.sf(k - 1, N, K, n)) if k > 0 else 1.0


def _concentration(units, get, fails_total, alpha, min_fails):
    """-> list of {"value", "units", "fails", "p", "flag"} over the values of `get` (needs >= 2 values)."""
    vals = sorted({get(u) for u in units if get(u) != ""})
    if len(vals) < 2:
        return []
    N = len(units)
    rows = []
    for v in vals:
        K = sum(1 for u in units if get(u) == v)
        k = sum(1 for u in units if get(u) == v and not u["passed"])
        p = _hyper_sf(k, N, K, fails_total) if k > 0 else 1.0
        flag = bool(fails_total >= min_fails and k >= min_fails and p <= alpha and (k / fails_total) > (K / N))
        rows.append({"value": v, "units": K, "fails": k, "p": p, "flag": flag})
    return rows


def drift(result, alpha=ALPHA, min_fails=MIN_FAILS, min_dates=MIN_DATES, min_trend_units=MIN_TREND_UNITS):
    min_units = int(result.get("min_units", 6))
    by_slice = {}
    for u in result["units"]:
        by_slice.setdefault(u["key"], []).append(u)
    rows = []
    tests = 0
    for s in result["slices"]:
        us = by_slice.get(s["key"], [])
        if not us:
            continue
        n = len(us)
        dated = [u for u in us if u.get("date", "") != ""]
        dates = sorted({u["date"] for u in dated})
        stations = sorted({u["station"] for u in us if u.get("station", "") != ""})
        fails = [u for u in us if not u["passed"]]
        row = {"key": s["key"], "slice": s["slice"], "n": n, "inconclusive": n < min_units, "dates": len(dates), "stations": len(stations),
               "date_first": dates[0] if dates else None, "date_last": dates[-1] if dates else None, "fails": len(fails),
               "tau": None, "z": None, "p": None, "trend": None, "trend_status": "not_testable",
               "station_rows": [], "date_rows": [], "newest_fails": 0, "fail_units": [], "signals": []}
        if len(dated) >= min_trend_units and len(dates) >= min_dates:
            kd = kendall([u["date"] for u in dated], [u["margin"] for u in dated])
            row["trend_status"] = kd["status"]
            if kd["status"] == "ok":
                tests += 0 if row["inconclusive"] else 1
                row["tau"], row["z"], row["p"] = kd["tau"], kd["z"], kd["p"]
                if kd["p"] <= alpha and not row["inconclusive"]:
                    row["trend"] = "worse" if kd["tau"] < 0 else "better"
        row["station_rows"] = _concentration(us, lambda u: u.get("station", ""), len(fails), alpha, min_fails)
        row["date_rows"] = _concentration(dated, lambda u: u["date"], sum(1 for u in dated if not u["passed"]), alpha, min_fails)
        if len(fails) >= min_fails and not row["inconclusive"]:
            tests += (1 if row["station_rows"] else 0) + (1 if row["date_rows"] else 0)
        flagged_st = {r["value"] for r in row["station_rows"] if r["flag"]}
        newest = dates[-1] if dates else None
        for u in sorted(fails, key=lambda x: (x["serial"])):
            on_new = bool(newest is not None and u.get("date") == newest and len(dates) >= 2)
            row["newest_fails"] += 1 if on_new else 0
            row["fail_units"].append({"serial": u["serial"], "date": u.get("date", ""), "station": u.get("station", ""), "margin": u["margin"],
                                      "newest": on_new, "flagged_station": u.get("station", "") in flagged_st})
        sig = []
        if row["trend"]:
            sig.append("trend")
        if not row["inconclusive"] and any(r["flag"] for r in row["station_rows"]):
            sig.append("station")
        if not row["inconclusive"] and any(r["flag"] for r in row["date_rows"]):
            sig.append("date")
        row["signals"] = sig
        rows.append(row)
    flagged = sum(1 for r in rows if r["signals"])
    tested = sum(1 for r in rows if not r["inconclusive"])
    return {"alpha": alpha, "min_fails": min_fails, "min_dates": min_dates, "slices": rows,
            "summary": {"slices": len(rows), "tested": tested, "flagged": flagged, "tests": tests, "expected_by_chance": alpha * tests}}
