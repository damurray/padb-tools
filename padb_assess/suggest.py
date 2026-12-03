"""Spec suggester (docs/V4_PLAN.md section 7, item 2): "what spec would we propose?"

    sug = suggest(frame, scenario, result, confidence, target_yield, guard=0.0, step=None)

Per slice, on the CLEANED units. A unit's requirement is its worst margin m (negative = it fails now, as in `engine.evaluate`): the
unit passes when the spec moves outward by d >= -m (hi side: spec up by d, lo side: spec down by d; the limit moves with it because
limit = spec -/+ uncertainty, so moving the SPEC by d moves the limit by d, on the scenario's own uncertainty basis).

* k_req = the smallest number of passing units whose ONE-SIDED exact lower bound on the unit yield (`stats.cp_lower`, confidence C)
  reaches `target_yield`. With n units even n/n may not reach it: then status `needs_units` (the zero-failure n is given) and no
  spec can demonstrate the target, whatever it is -- more units, not a different spec.
* tightest spec: d0 = -(k_req-th largest margin): the smallest outward move (negative = the spec could be tightened) under which
  k_req units pass (ties pass together, so the actual count k_tight >= k_req).
* with margin: d1 = d0 + guard (guard >= 0, typed, default 0), moved outward.
* rounding (typed `step` > 0): ALWAYS outward, so rounding can only keep or raise the yield. Where a side's current spec is one
  value across the slice (`uniform`) the ABSOLUTE spec is rounded to a multiple of step (hi up, lo down); otherwise the SHIFT is
  rounded up to a multiple of step and no absolute value is given. A quotient within 1e-9 of an integer counts as that integer.
* the yield at the current spec, at the tightest spec and at the final (guarded, rounded) spec are all recomputed from the units'
  per-side margins and reported with their lower bound.
It is a statement about THESE units (the independent sample): a different population needs the suggestion re-derived.
`overall` = the shift that satisfies every conclusive slice at once (the largest final shift) and the slice that binds it.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .engine import _slice_column, effective_limits, effective_specs
from .formats import slice_key
from .samplesize import n_zero_fail
from .stats import cp_lower

UNIFORM_TOL = 1e-9
TIE_TOL = 1e-12          # a bound within 1e-12 of the target counts as reaching it (exact ties come out 2e-17 short in floating point)


def _quot(x, step):
    """x / step snapped to an integer when within 1e-9 of one (so 12.3 + 0.2 over 0.5 is 25, not 25.000000000000004)."""
    q = x / step
    r = math.floor(q + 0.5)
    return float(r) if abs(q - r) <= 1e-9 else q


def round_up(x, step):
    return math.ceil(_quot(x, step)) * step


def round_down(x, step):
    return math.floor(_quot(x, step)) * step


def uniform_value(vals):
    """The single value of a side's spec across a slice, else None. Values within 1e-9 (relative) count as one; the value is the minimum."""
    vals = [v for v in vals if not math.isnan(v)]
    if not vals:
        return None
    lo, hi = min(vals), max(vals)
    return lo if (hi - lo) <= UNIFORM_TOL * max(1.0, abs(hi)) else None


def k_required(n, confidence, target):
    """Smallest k in 1..n with cp_lower(k, n, confidence) >= target (within TIE_TOL), or None (monotone in k: binary search)."""
    if n < 1 or cp_lower(n, n, confidence) < target - TIE_TOL:
        return None
    lo, hi = 1, n
    while lo < hi:
        mid = (lo + hi) // 2
        if cp_lower(mid, n, confidence) >= target - TIE_TOL:
            hi = mid
        else:
            lo = mid + 1
    return lo


def passes(units, dh, dl):
    """Units passing when the hi side moves out by dh and the lo side by dl (None = that side is not moved)."""
    k = 0
    for mh, ml in units:
        if mh + (dh if dh is not None else 0.0) >= 0.0 and ml + (dl if dl is not None else 0.0) >= 0.0:
            k += 1
    return k


def suggest(frame, scenario, result, confidence=0.90, target_yield=0.90, guard=0.0, step=None):
    if not (0.0 < confidence < 1.0) or not (0.0 < target_yield < 1.0):
        raise ValueError("confidence and target_yield must be strictly between 0 and 1")
    guard = float(guard or 0.0)
    if not (guard >= 0.0 and math.isfinite(guard)):
        raise ValueError("guard must be a number >= 0")
    if step is not None:
        step = float(step)
        if not (step > 0.0 and math.isfinite(step)):
            raise ValueError("step must be a number > 0")
    rows = frame.rows
    hi, lo, _b = effective_limits(rows, scenario)
    shi, slo = effective_specs(rows, scenario)
    v = rows["v"].to_numpy()
    with np.errstate(invalid="ignore"):
        mh = np.where(np.isnan(hi), np.inf, hi - v)
        ml = np.where(np.isnan(lo), np.inf, v - lo)
    scored = ~(np.isnan(hi) & np.isnan(lo))
    removed_units = {(u["serial"], u["key"]) for u in result["units"] if u["removed"]}
    dims = frame.slice_dims
    df = pd.DataFrame({("s%d" % i): _slice_column(frame, d).to_numpy() for i, d in enumerate(dims)})
    scols = list(df.columns)
    df["serial"] = rows["serial"].to_numpy()
    df["mh"], df["ml"], df["shi"], df["slo"], df["scored"] = mh, ml, shi, slo, scored
    df = df[df["scored"]]
    min_units = int(result.get("min_units", 6))
    keys = scols + ["serial"]
    unit_rows = {}
    for rec, g in df.groupby(keys, sort=False, dropna=False):
        rec = rec if isinstance(rec, tuple) else (rec,)
        sl = {d: str(rec[i]) for i, d in enumerate(dims)}
        skey = slice_key(sl)
        if (rec[-1], skey) in removed_units:
            continue
        ent = unit_rows.setdefault(skey, {"units": [], "shi": [], "slo": []})
        ent["units"].append((float(g["mh"].min()), float(g["ml"].min())))
        ent["shi"].extend(g["shi"].tolist())
        ent["slo"].extend(g["slo"].tolist())
    out = []
    zf = n_zero_fail(confidence, target_yield)
    for s in result["slices"]:
        ent = unit_rows.get(s["key"])
        if not ent:
            continue
        units = [(a, b) for a, b in ent["units"] if math.isfinite(min(a, b))]
        n = len(units)
        has_hi = any(math.isfinite(a) for a, _b2 in units)
        has_lo = any(math.isfinite(b) for _a, b in units)
        row = {"key": s["key"], "slice": s["slice"], "n": n, "status": "ok", "inconclusive": n < min_units, "k_required": None,
               "has_hi": has_hi, "has_lo": has_lo, "spec_hi": uniform_value(ent["shi"]) if has_hi else None,
               "spec_lo": uniform_value(ent["slo"]) if has_lo else None, "zero_fail_n": zf,
               "shift_tight": None, "shift_guarded": None, "shift_hi": None, "shift_lo": None, "shift_final": None,
               "spec_tight_hi": None, "spec_tight_lo": None, "spec_final_hi": None, "spec_final_lo": None,
               "k_now": None, "k_tight": None, "k_final": None, "lower_now": None, "lower_tight": None, "lower_final": None}
        out.append(row)
        if n == 0:
            row["status"] = "nodata"
            continue
        row["k_now"] = passes(units, 0.0, 0.0)
        row["lower_now"] = cp_lower(row["k_now"], n, confidence)
        k = k_required(n, confidence, target_yield)
        if k is None:
            row["status"] = "needs_units"
            continue
        row["k_required"] = k
        ms = sorted((min(a, b) for a, b in units), reverse=True)
        d0 = -ms[k - 1]
        d1 = d0 + guard
        row["shift_tight"], row["shift_guarded"] = d0, d1
        dh = dl = None
        if has_hi:
            if row["spec_hi"] is not None and step:
                dh = round_up(row["spec_hi"] + d1, step) - row["spec_hi"]
            else:
                dh = round_up(d1, step) if step else d1
        if has_lo:
            if row["spec_lo"] is not None and step:
                dl = row["spec_lo"] - round_down(row["spec_lo"] - d1, step)
            else:
                dl = round_up(d1, step) if step else d1
        row["shift_hi"], row["shift_lo"] = dh, dl
        row["shift_final"] = max(x for x in (dh, dl) if x is not None)
        if row["spec_hi"] is not None:
            row["spec_tight_hi"] = row["spec_hi"] + d0
            row["spec_final_hi"] = row["spec_hi"] + dh
        if row["spec_lo"] is not None:
            row["spec_tight_lo"] = row["spec_lo"] - d0
            row["spec_final_lo"] = row["spec_lo"] - dl
        row["k_tight"] = passes(units, d0 if has_hi else None, d0 if has_lo else None)
        row["k_final"] = passes(units, dh, dl)
        row["lower_tight"] = cp_lower(row["k_tight"], n, confidence)
        row["lower_final"] = cp_lower(row["k_final"], n, confidence)
    ok = [r for r in out if r["status"] == "ok" and not r["inconclusive"]]
    overall = None
    if ok:
        best = ok[0]
        for r in ok[1:]:
            if r["shift_final"] > best["shift_final"]:
                best = r
        overall = {"shift": best["shift_final"], "key": best["key"], "slices": len(ok)}
    return {"confidence": confidence, "target_yield": target_yield, "guard": guard, "step": step, "slices": out, "overall": overall}
