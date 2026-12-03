"""Unit classification -> recommendations (docs/V4_PLAN.md section 4 item 3, section 3.3).

    res = classify(frame, scenario, min_units=6, params=None)

For every (unit, slice) that FAILS under the scenario, and every PASSING unit that is a statistical outlier, one
recommendation: `remove` / `rerun` / `keep`, with the evidence that decided it. The rules, in order (one place; the
independent oracle in qa/qa_assess_stage2.py restates them from the raw rows):

  0. A slice with fewer than `min_units` scored units is INCONCLUSIVE: no recommendation is made for it, ever.
  1. GROSS run -- a (unit, run) failing at >= max(gross_min_freqs, ceil(gross_frac * frequencies it measured)) distinct x
     (the `_exclude_gross_runs` definition, padb_testpoint_reduce). If more than max_gross_share of the slice's unit-runs
     are gross the problem is slice-wide (a spec / test problem, not units): every unit -> keep, flagged systemic.
  2. COMMON CAUSE -- an x where >= systemic_units DIFFERENT units fail, counting only units that are neither gross nor
     statistical outliers. A unit whose only failures are at common-cause x is KEPT (flag `common-cause`): a shared
     failure is a test / spec question and is NEVER an automatic removal (same rule as the auto-filter).
  3. A unit with gross run(s): `rerun` -- it fails nearly everything in some or all of its runs, which a re-test must
     explain (fixture / station / setup) before the unit can be judged. It is a request for new data, not a removal.
  4. Otherwise the unit's failures are sparse. One run measured -> `rerun` (one run cannot show repeatability). Failed in
     some runs only -> `rerun` (it did not repeat). Failed in EVERY run (>= min_repeat_runs): `remove` when it is also a
     statistical OUTLIER of its peers (repeatable and unlike them: unit-specific), else `keep` flagged `tail` (a marginal
     unit inside the population: the spec has to cover it; removing it would flatter the yield).
  5. A PASSING unit that is a statistical outlier -> `keep`, flagged `outlier` (unusual is not failing).

STATISTICAL OUTLIER (separate from failing): per x the DUT-averaged values of the non-gross units give a median and MAD; modified-z =
0.6745 (v - median) / MAD; a unit is an outlier of its slice when it sits at |z| >= z_threshold on the same side at
>= outlier_frac of the x values it shares with >= min_bucket_units peers (and at least min_outlier_freqs of them).
`padb_subpop.detect_subpopulations` (>= 2 units forming a separate mode) is run on the same values and reported per slice.

Recommendations are never applied here: `approved` stays False until a person approves them (decisions.json).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .engine import _slice_column, fail_vector
from .formats import new_decision, slice_key

DEFAULTS = {
    "gross_frac": 0.8,           # of the frequencies a unit-run measured
    "gross_min_freqs": 3,        # ... and at least this many distinct x
    "max_gross_share": 0.25,     # of a slice's unit-runs; above it the slice is systemic
    "systemic_units": 3,         # different units failing at one x = common cause
    "z_threshold": 3.5,          # modified z (MAD)
    "outlier_frac": 0.5,         # of the shared x a unit must be beyond z_threshold at, same side
    "min_bucket_units": 4,       # units needed at an x for it to be assessable
    "min_outlier_freqs": 3,      # assessable x a unit needs before it can be called an outlier
    "min_repeat_runs": 2,        # runs that must fail for a failure to count as repeatable
}


def _f(v):
    v = float(v)
    return None if not math.isfinite(v) else round(v, 6)


def _outliers(g, p, exclude=()):
    """The reference median / MAD at each x come from the units NOT in `exclude` (the gross units: a fixture problem must not
    drag the population the others are judged against); every unit still gets a z.
    -> {serial: {"dir": +1/-1, "frac": f, "z_median": z, "n": assessable}} for the units that are outliers of this slice."""
    av = g.groupby(["x", "serial"], sort=True)["v"].mean().unstack("serial")
    arr = av.to_numpy(dtype=float)
    ref = np.array([c not in exclude for c in av.columns])
    if ref.sum() < p["min_bucket_units"]:
        ref[:] = True
    rarr = arr[:, ref]
    n_ok = np.isfinite(rarr).sum(axis=1)
    med = np.nanmedian(rarr, axis=1)
    with np.errstate(invalid="ignore"):
        mad = np.nanmedian(np.abs(rarr - med[:, None]), axis=1)
        z = 0.6745 * (arr - med[:, None]) / mad[:, None]
    usable = (n_ok >= p["min_bucket_units"]) & (mad > 0)
    z[~usable, :] = np.nan
    out = {}
    for j, ser in enumerate(av.columns):
        col = z[:, j]
        ok = np.isfinite(col)
        n = int(ok.sum())
        if n < p["min_outlier_freqs"]:
            continue
        hi = int((col[ok] >= p["z_threshold"]).sum())
        lo = int((col[ok] <= -p["z_threshold"]).sum())
        hits, d = (hi, 1) if hi >= lo else (lo, -1)
        if hits / n >= p["outlier_frac"]:
            out[ser] = {"dir": d, "frac": hits / n, "z_median": float(np.median(col[ok])), "n": n}
    return out, av


def classify(frame, scenario, min_units=6, params=None):
    p = dict(DEFAULTS)
    p.update(params or {})
    rows = frame.rows
    fail, scored, exceed, basis = fail_vector(rows, scenario)
    dims = frame.slice_dims
    cols = {"x": rows["x"].to_numpy(), "v": rows["v"].to_numpy(), "serial": rows["serial"].to_numpy(),
            "run": rows["run"].to_numpy(), "fail": fail, "ex": exceed}
    scols = []
    for i, d in enumerate(dims):
        cols["s%d" % i] = _slice_column(frame, d).to_numpy()
        scols.append("s%d" % i)
    work = pd.DataFrame(cols)[scored]
    decisions, slices, inconclusive = [], [], []
    groups = work.groupby(scols, sort=False) if scols else [((), work)]
    for key, g in groups:
        key = key if isinstance(key, tuple) else (key,)
        sl = {d: str(key[i]) for i, d in enumerate(dims)}
        units = sorted(g["serial"].unique())
        if len(units) < min_units:
            inconclusive.append({"slice": sl, "key": slice_key(sl), "units": len(units),
                                 "reason": "%d scored unit(s), fewer than the %d needed: no recommendation made" % (len(units), min_units)})
            continue
        info = {"slice": sl, "key": slice_key(sl), "units": len(units)}
        # ---- gross unit-runs (the _exclude_gross_runs definition)
        measured = g.groupby(["serial", "run"])["x"].nunique()
        failx = g[g["fail"]].groupby(["serial", "run"])["x"].nunique()
        gross = {k for k, nf in failx.items() if nf >= max(p["gross_min_freqs"], math.ceil(p["gross_frac"] * int(measured[k])))}
        share = len(gross) / max(1, len(measured))
        systemic_gross = share > p["max_gross_share"]
        gross_units = {s for s, _r in gross}
        # ---- statistical outliers + subpopulation advisory
        outl, av = _outliers(g, p, gross_units)
        try:
            import padb_subpop
            sp = padb_subpop.detect_subpopulations([[None if not np.isfinite(v) else float(v) for v in av.loc[x].to_numpy()] for x in av.index],
                                                   [str(s) for s in av.columns])
            info["subpop"] = {k: sp[k] for k in ("status", "flagged", "message", "n_buckets", "shape_only")}
        except Exception as exc:           # an advisory must never stop the classification
            info["subpop"] = {"status": "unavailable", "flagged": [], "message": str(exc)}
        # ---- common cause (units that are neither gross nor outliers)
        ok_units = set(units) - gross_units - set(outl)
        cf = g[g["fail"] & g["serial"].isin(ok_units)].groupby("x")["serial"].nunique()
        common = {float(x): int(n) for x, n in cf.items() if n >= p["systemic_units"]}
        info.update({"gross_unit_runs": sorted("%s|%s" % k for k in gross), "gross_share": share, "systemic_gross": systemic_gross,
                     "common_cause_x": sorted(common), "outliers": sorted(outl)})
        by_unit = {s: sub for s, sub in g.groupby("serial")}
        for ser in units:
            ug = by_unit[ser]
            uf = ug[ug["fail"]]
            is_out = ser in outl
            ev = {"pts": int(len(ug)), "fails": int(len(uf)), "fail_freqs": int(uf["x"].nunique()),
                  "max_exceed": _f(ug["ex"].max()),
                  "runs": {str(r): {"pts": int(len(s)), "fails": int(s["fail"].sum())} for r, s in ug.groupby("run")},
                  "outlier": is_out}
            if is_out:
                ev.update({"z_median": _f(outl[ser]["z_median"]), "direction": outl[ser]["dir"], "outlier_frac": _f(outl[ser]["frac"]),
                           "basis": "MAD modified-z >= %g at >= %g of shared x" % (p["z_threshold"], p["outlier_frac"])})
            if not len(uf):
                if is_out:
                    ev["flag"] = "outlier"
                    decisions.append(new_decision(ser, sl, "keep", "passes spec but sits apart from its peers (z %+.1f, %d%% of x): kept, flagged for a look"
                                                  % (outl[ser]["z_median"], round(100 * outl[ser]["frac"])), ev))
                continue
            rem = uf[~uf["x"].isin(common)]
            runs_all = ug["run"].nunique()
            gr = sorted(r for s, r in gross if s == ser)
            if systemic_gross:
                ev["flag"] = "systemic"
                decisions.append(new_decision(ser, sl, "keep", "%d%% of this slice's unit-runs fail gross: a slice-wide spec / test problem, not a unit problem"
                                              % round(100 * share), ev))
                continue
            if not len(rem):
                ev["flag"] = "common-cause"
                ev["common_freqs"] = sorted(float(x) for x in uf["x"].unique())
                decisions.append(new_decision(ser, sl, "keep", "fails only where %d+ other units fail too (x = %s): a shared test / spec issue, never a removal"
                                              % (p["systemic_units"] - 1, ", ".join("%g" % x for x in ev["common_freqs"][:6])), ev))
                continue
            if gr:
                ev["gross_runs"] = gr
                ev["flag"] = "gross"
                if len(gr) == runs_all:
                    why = "fails nearly every frequency in every run (%d of %d): a test / fixture problem until a re-test shows otherwise" % (len(gr), runs_all)
                else:
                    why = "fails nearly every frequency in %d of %d runs and not in the others: re-test to find out why" % (len(gr), runs_all)
                decisions.append(new_decision(ser, sl, "rerun", why, ev))
                continue
            fruns = rem["run"].nunique()
            if runs_all < p["min_repeat_runs"]:
                ev["flag"] = "single-run"
                decisions.append(new_decision(ser, sl, "rerun", "fails in the only run measured: one run cannot show repeatability", ev))
            elif fruns < runs_all:
                ev["flag"] = "not-repeatable"
                decisions.append(new_decision(ser, sl, "rerun", "failed in %d of %d runs: the failure did not repeat" % (fruns, runs_all), ev))
            elif is_out:
                ev["flag"] = "repeatable-outlier"
                decisions.append(new_decision(ser, sl, "remove", "fails in every run (%d of %d) and sits apart from its peers (z %+.1f at %d%% of x): repeatable and unit-specific"
                                              % (fruns, runs_all, outl[ser]["z_median"], round(100 * outl[ser]["frac"])), ev))
            else:
                ev["flag"] = "tail"
                decisions.append(new_decision(ser, sl, "keep", "fails in every run but is not unlike its peers: a marginal unit inside the population, which the spec has to cover", ev))
        slices.append(info)
    counts = {a: sum(1 for d in decisions if d["action"] == a) for a in ("remove", "rerun", "keep")}
    return {"decisions": decisions, "slices": slices, "inconclusive": inconclusive, "params": p, "counts": counts, "basis": basis,
            "min_units": min_units}
