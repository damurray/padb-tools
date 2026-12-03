"""Process capability per slice (docs/V4_PLAN.md section 7, item 1): Cpk with a unit-bootstrap interval.

    cap = capability(result, confidence=0.90, cpk_target=1.33)          # result = engine.evaluate(...)

The sample is the UNIT, as everywhere in the assessment. Each cleaned unit contributes ONE number per slice: its worst margin
m = the smallest of (upper limit - value) and (value - lower limit) over its scored points (negative = it fails; `engine.evaluate`
puts it on every unit row). With that sample

    Cpk = mean(m) / (3 * s)          s = sample standard deviation of m (n - 1)

which is the usual "distance from the mean to the NEAREST spec limit over three sigma", with the limit side picked per unit by the
margin itself, so a one-sided spec needs no special case (Cpu or Cpl, whichever side exists). Two honest consequences:

* it is a capability of the unit's WORST point, so it is lower than a Cpk over all points pooled, and it does not mix the spread
  between frequencies into sigma;
* Cp (spec width over six sigma) is NOT given: a margin carries no spec width. Say so rather than invent one.

The interval is a seeded percentile bootstrap over units (mulberry32, B = 2000, seed 12345, the same generator and conventions as
`samplesize.bootstrap_margin`, so the page and this module agree bit for bit): the interval at confidence C is
[rank (1-C)/2, rank (1+C)/2] of the sorted resampled Cpk values, nearest rank, rank index ceil(B * q) - 1 computed in integers
(h = floor(100 C + 0.5); q = (100 -/+ h) / 200 -> ceil(B * (100 -/+ h) / 200) - 1). A resample whose margins are all equal has no
spread: its value is +inf (mean > 0), -inf (mean < 0) or 0.

Verdict against `cpk_target` (default 1.33, the usual "capable"): `capable` = the LOWER end of the interval is at or above the
target (demonstrated); `not_demonstrated` = the point estimate is at or above it but the lower end is not; `below` = the point
estimate is under it; `nodata` = fewer than two units with a margin; `zero_spread` = all margins equal (Cpk undefined).
Percentile bootstraps are a little narrow at small n and Cpk assumes roughly normal margins (no test is made): both are stated on the page.
"""
from __future__ import annotations

import math

from .samplesize import BOOT_B, BOOT_SEED, mean_sd, mulberry32

DEFAULT_CPK_TARGET = 1.33


def cpk_value(mean, s):
    """Cpk of a margin sample from its mean and sd: mean / (3 s); no spread -> +inf / -inf / 0 by the sign of the mean."""
    if s > 0.0:
        return mean / (3.0 * s)
    return math.inf if mean > 0.0 else (-math.inf if mean < 0.0 else 0.0)


def _rank_index(B, h, upper):
    """Integer nearest-rank index: ceil(B * (100 +/- h) / 200) - 1 (clipped by the caller)."""
    num = B * ((100 + h) if upper else (100 - h))
    return -(-num // 200) - 1


def interval_indices(confidence, B=BOOT_B):
    h = int(math.floor(100.0 * confidence + 0.5))
    return _rank_index(B, h, False), _rank_index(B, h, True)


def bootstrap_cpk(margins, confidence=0.90, B=BOOT_B, seed=BOOT_SEED):
    """Resample the units with replacement B times -> {"lo", "hi"} (the interval at `confidence`), values may be +-inf."""
    vals = sorted(margins)
    n = len(vals)
    if n < 2:
        raise ValueError("bootstrap needs >= 2 units")
    rnd = mulberry32(seed)
    out = []
    for _ in range(B):
        sample = [vals[int(rnd() * n)] for _i in range(n)]
        m, s = mean_sd(sample)
        out.append(cpk_value(m, s))
    out.sort()
    il, iu = interval_indices(confidence, B)
    return {"lo": out[max(0, min(B - 1, il))], "hi": out[max(0, min(B - 1, iu))]}


def verdict(cpk, lo, target, status="ok"):
    if status != "ok":
        return status
    if lo is not None and lo >= target:
        return "capable"
    if cpk >= target:
        return "not_demonstrated"
    return "below"


def capability(result, confidence=0.90, cpk_target=DEFAULT_CPK_TARGET):
    """Per-slice Cpk on the cleaned units -> {"confidence", "target", "slices": [row, ...]}; row keys: key, slice, n, n_collected,
    n_units (with a margin), mean, s, cpk, lo, hi, status, verdict, inconclusive."""
    if not (0.0 < confidence < 1.0):
        raise ValueError("confidence must be strictly between 0 and 1")
    if not cpk_target > 0.0:
        raise ValueError("cpk_target must be positive")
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
        ms = sorted(u["margin"] for u in cl if u.get("margin") is not None and math.isfinite(u["margin"]))
        row = {"key": s["key"], "slice": s["slice"], "n": n, "n_collected": len(us), "n_units": len(ms), "mean": None, "s": None,
               "cpk": None, "lo": None, "hi": None, "status": "ok", "inconclusive": n < min_units}
        if len(ms) < 2:
            row["status"] = "nodata"
        else:
            mean, sd = mean_sd(ms)
            row["mean"], row["s"] = mean, sd
            if sd == 0.0:
                row["status"] = "zero_spread"
            else:
                row["cpk"] = cpk_value(mean, sd)
                b = bootstrap_cpk(ms, confidence)
                row["lo"], row["hi"] = b["lo"], b["hi"]
        row["verdict"] = verdict(row["cpk"], row["lo"], cpk_target, row["status"])
        rows.append(row)
    return {"confidence": confidence, "target": cpk_target, "slices": rows}
