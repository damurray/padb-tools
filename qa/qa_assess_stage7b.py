r"""qa_assess_stage7b.py -- v4.0 stage 7b: the spec suggester (padb_assess.suggest), engine + report panel.

Layers, each against something the code under test did not produce:
  * the exact one-sided lower bound (stats.cp_lower) vs the defining binomial tail evaluated in exact fractions (bracketing), and
    k_required vs a brute-force search over k with exact-fraction tails (n = 1..60, several confidence / target pairs);
  * the outward rounding vs exact-fraction ceil / floor on a decimal grid where float noise bites (12.3 + 0.2 over 0.5);
  * suggest() on the REAL engine frame vs an independent loop oracle that rebuilds each unit's per-side margins from the raw rows
    and the fixture's own limits (no pandas, no engine margin): k_req, tightest shift, guarded and rounded spec, the yields at the
    current / tightest / final spec, the `needs_units` and inconclusive cases, removals, one- and two-sided specs, a typed scenario
    spec, per-slice absolute values only where the spec is one value;
  * properties: the tightest shift is MINIMAL (a hair less leaves fewer than k_req units passing), rounding only keeps or raises the
    yield, the final lower bound reaches the target whenever a spec is suggested;
  * the page's JavaScript vs suggest() in a real browser over scenarios x removals x (guard, step) x targets, DOM text, typed
    inputs, persistence, Reset, invalid input, the job keys, a two-sided dataset.
Honest-exits 3 when no browser is available. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
import math
import sys
import tempfile
from fractions import Fraction
from math import comb
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

PASS = FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s -- %s" % (desc, str(detail)[:600]))


def close(a, b, tol=1e-9):
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, float) and math.isnan(a):
        return isinstance(b, float) and math.isnan(b)
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def tail(n, k, t):
    """P(X >= k) for X ~ Binomial(n, t), exact (t a Fraction)."""
    return sum(comb(n, i) * t ** i * (1 - t) ** (n - i) for i in range(k, n + 1))


def k_req_oracle(n, C, T):
    """Smallest k with lower bound >= T  <=>  P(X >= k; p = T) <= 1 - C (the tail rises with p). Exact fractions, brute force."""
    Cf, Tf = Fraction(str(C)), Fraction(str(T))
    for k in range(1, n + 1):
        if tail(n, k, Tf) <= 1 - Cf:
            return k
    return None


def floor_q(x, st):
    """Exact-fraction floor / ceil of x/st after snapping to 9 decimals (the documented 1e-9 tolerance)."""
    fx = Fraction(repr(round(x, 9)))
    fs = Fraction(repr(st))
    q = fx / fs
    return math.floor(q), math.ceil(q), fs


def round_up_oracle(x, st):
    _f, c, fs = floor_q(x, st)
    return float(c * fs)


def round_down_oracle(x, st):
    f, _c, fs = floor_q(x, st)
    return float(f * fs)


def run():
    from padb_assess import suggest as SG
    from padb_assess.stats import cp_lower

    # ------------------------------------------------------------------ the bound and k_required vs exact fractions
    bad = []
    for n in (1, 2, 3, 5, 8, 12, 22, 40):
        for C in (0.5, 0.80, 0.90, 0.95, 0.99):
            for k in range(0, n + 1):
                L = cp_lower(k, n, C)
                if k == 0:
                    if L != 0.0:
                        bad.append((n, k, C, L))
                    continue
                lo, hi = Fraction(L - 1e-7), Fraction(L + 1e-7)
                if not (tail(n, k, max(lo, Fraction(0))) <= 1 - Fraction(str(C)) <= tail(n, k, min(hi, Fraction(1)))):
                    bad.append((n, k, C, L))
    check("S1 cp_lower(k, n, C) brackets the defining tail P(X>=k; L) = 1 - C in exact fractions (8 n x 5 C x every k)", not bad, bad[:3])
    check("S1b cp_lower edge cases: k = 0 -> 0, n = 0 -> nan, k > n and a confidence outside (0,1) are refused",
          cp_lower(0, 5, 0.9) == 0.0 and math.isnan(cp_lower(0, 0, 0.9))
          and all(_refused(lambda a=a: cp_lower(*a)) for a in ((6, 5, 0.9), (-1, 5, 0.9), (3, 5, 0.0), (3, 5, 1.0))))
    check("S1c zero failures: cp_lower(n, n, C) == (1 - C)**(1/n)", all(close(cp_lower(n, n, C), (1 - C) ** (1.0 / n), 1e-12) for n in (3, 10, 22, 50) for C in (0.8, 0.9, 0.95)))
    bad = []
    for C, T in ((0.90, 0.90), (0.90, 0.80), (0.95, 0.90), (0.80, 0.95), (0.99, 0.50), (0.90, 0.99)):
        for n in range(1, 61):
            a, b = SG.k_required(n, C, T), k_req_oracle(n, C, T)
            if a != b:
                bad.append((C, T, n, a, b))
    check("S2 k_required == brute-force exact-fraction search for 6 (C, target) pairs x n = 1..60", not bad, bad[:4])
    ties = ((1, 0.9, 0.1), (2, 0.75, 0.5), (3, 0.875, 0.5), (2, 0.9375, 0.25), (4, 0.9375, 0.5), (1, 0.5, 0.5), (2, 0.25, 0.5), (3, 0.125, 0.5), (2, 0.5625, 0.25), (4, 0.0625, 0.5))
    tb = [(n, C, T, SG.k_required(n, C, T), k_req_oracle(n, C, T)) for n, C, T in ties if SG.k_required(n, C, T) != k_req_oracle(n, C, T)]
    check("S2a exact ties (bound == target in exact arithmetic, e.g. 2 units at 0.75 / 0.5 with no failure): k_required agrees with the exact oracle (it reaches the target)", not tb and all(k_req_oracle(n, C, T) == n for n, C, T in ties[:5]) and [k_req_oracle(n, C, T) for n, C, T in ties[6:]] == [1, 1, 1, 1], tb)
    check("S2b 22 units are needed at 0.90 / 0.90 (21 give no k at all; 22 needs every unit)",
          SG.k_required(21, 0.9, 0.9) is None and SG.k_required(22, 0.9, 0.9) == 22 and SG.k_required(40, 0.9, 0.9) == 39 and SG.k_required(100, 0.9, 0.9) == 95)

    # ------------------------------------------------------------------ rounding vs exact fractions on a noisy decimal grid
    bad = []
    for st in (0.5, 0.1, 0.25, 0.05, 1.0, 0.2):
        for i in range(-300, 301):
            x = round(i * 0.07 + 12.3, 2) + 0.2 * (i % 3) - 0.1 * (i % 2)
            for fn, orc in ((SG.round_up, round_up_oracle), (SG.round_down, round_down_oracle)):
                if not close(fn(x, st), orc(x, st), 1e-12):
                    bad.append((fn.__name__, x, st, fn(x, st), orc(x, st)))
    check("S3 round_up / round_down == exact ceil / floor after the 1e-9 snap (6 steps x 601 values incl. float-noise sums)", not bad, bad[:3])
    check("S3b the float-noise cases: 12.3 + 0.2 over 0.5 is 12.5 (not 13); 12.5000001 over 0.5 is 13; -52.7 + 0.3 (-52.4) rounds up to -52.0",
          SG.round_up(12.3 + 0.2, 0.5) == 12.5 and SG.round_up(12.5000001, 0.5) == 13.0 and SG.round_up(-52.7 + 0.3, 0.5) == -52.0 and SG.round_down(11.0, 0.5) == 11.0)
    check("S3c uniform_value: equal within 1e-9 -> the minimum; spread -> None; all NaN -> None",
          SG.uniform_value([-52.7, -52.7 + 1e-12]) == -52.7 and SG.uniform_value([-52.7, -52.6]) is None and SG.uniform_value([math.nan, math.nan]) is None
          and SG.uniform_value([math.nan, 3.0]) == 3.0)

    # ------------------------------------------------------------------ real frame vs an independent loop oracle
    import assess_fixtures as A
    from padb_assess import engine as E
    from padb_assess.formats import slice_key
    from padb_assess.job import load_assess_job
    d = Path(tempfile.mkdtemp(prefix="assess7b_"))
    paths = A.write_all(d, with_unc=True, with_station=True)
    cfg, _ = load_assess_job(paths["job"])
    frame, _ = E.load_frame(cfg)
    U0 = {"uncertainty": "stored"}
    SCEN = [("stored", U0), ("typed -57", {"spec_hi": -57.0, "uncertainty": {"mode": "total", "value": 0.0}}),
            ("typed -52 unc 1.5", {"spec_hi": -52.0, "uncertainty": {"mode": "total", "value": 1.5}})]
    R_CAST = [("US003", {}), ("US004", {"Band": "High"}), ("US005", {"Mode": "2"})]

    def to_f(v):
        return math.nan if v is None else float(v)

    def oracle(fr, sc, removed, C, T, guard, step):
        """Everything from the raw rows with plain loops: per-unit side margins, exact-fraction k, outward rounding, yields."""
        sh = sc.get("spec_hi")
        tot = None
        u = sc.get("uncertainty")
        if isinstance(u, dict):
            tot = float(u["value"])
        per = {}
        for r in fr.rows.to_dict("records"):
            lh, ll = to_f(r["lim_hi"]), to_f(r["lim_lo"])
            uh = 0.0 if math.isnan(to_f(r["unc_hi"])) else float(r["unc_hi"])
            ul = 0.0 if math.isnan(to_f(r["unc_lo"])) else float(r["unc_lo"])
            if sh is not None:
                hi = sh - (tot if tot is not None else uh)
                spec_hi = sh
            else:
                hi = lh if tot is None else (lh + uh) - tot
                spec_hi = (lh + uh) if tot is None else (lh + uh)
            spec_lo0 = ll - ul
            lo = ll if tot is None else spec_lo0 + tot
            if math.isnan(hi) and math.isnan(lo):
                continue
            sl = {"Band": r["band"], "Mode": r["d:Mode"]}
            if any(s == r["serial"] and all(sl.get(k) == vv for k, vv in rs.items()) for s, rs in removed):
                continue
            key = slice_key(sl)
            v = float(r["v"])
            mh = math.inf if math.isnan(hi) else hi - v
            ml = math.inf if math.isnan(lo) else v - lo
            e = per.setdefault(key, {}).setdefault(r["serial"], {"mh": math.inf, "ml": math.inf, "sh": [], "sl": []})
            e["mh"] = min(e["mh"], mh)
            e["ml"] = min(e["ml"], ml)
            if not math.isnan(hi):
                e["sh"].append(spec_hi if sh is not None else (hi + (tot if tot is not None else uh)))
            if not math.isnan(lo):
                e["sl"].append(spec_lo0)
        out = {}
        for key, us in per.items():
            units = [(e["mh"], e["ml"]) for e in us.values() if math.isfinite(min(e["mh"], e["ml"]))]
            n = len(units)
            shs = [x for e in us.values() for x in e["sh"]]
            sls = [x for e in us.values() for x in e["sl"]]
            has_hi = any(math.isfinite(a) for a, _b in units)
            has_lo = any(math.isfinite(b) for _a, b in units)
            row = {"n": n, "has_hi": has_hi, "has_lo": has_lo}
            row["spec_hi"] = min(shs) if (has_hi and shs and max(shs) - min(shs) <= 1e-9 * max(1.0, abs(max(shs)))) else None
            row["spec_lo"] = min(sls) if (has_lo and sls and max(sls) - min(sls) <= 1e-9 * max(1.0, abs(max(sls)))) else None
            k = k_req_oracle(n, C, T) if n else None
            row["k_required"] = k
            row["status"] = "nodata" if n == 0 else ("needs_units" if k is None else "ok")

            def npass(dh, dl):
                return sum(1 for mh, ml in units if mh + (dh or 0.0) >= 0 and ml + (dl or 0.0) >= 0)
            row["k_now"] = npass(0.0, 0.0) if n else None
            if row["status"] == "ok":
                marg = sorted((min(a, b) for a, b in units), reverse=True)
                d0 = -marg[k - 1]
                d1 = d0 + guard
                dh = dl = None
                if has_hi:
                    dh = (round_up_oracle(row["spec_hi"] + d1, step) - row["spec_hi"]) if (row["spec_hi"] is not None and step) else (round_up_oracle(d1, step) if step else d1)
                if has_lo:
                    dl = (row["spec_lo"] - round_down_oracle(row["spec_lo"] - d1, step)) if (row["spec_lo"] is not None and step) else (round_up_oracle(d1, step) if step else d1)
                row.update(shift_tight=d0, shift_guarded=d1, shift_hi=dh, shift_lo=dl, shift_final=max(x for x in (dh, dl) if x is not None),
                           k_tight=npass(d0 if has_hi else None, d0 if has_lo else None), k_final=npass(dh, dl))
                row["spec_final_hi"] = row["spec_hi"] + dh if row["spec_hi"] is not None else None
                row["spec_final_lo"] = row["spec_lo"] - dl if row["spec_lo"] is not None else None
                row["spec_tight_hi"] = row["spec_hi"] + d0 if row["spec_hi"] is not None else None
                row["spec_tight_lo"] = row["spec_lo"] - d0 if row["spec_lo"] is not None else None
            out[key] = row
        return out

    FIELDS = ("n", "has_hi", "has_lo", "status", "k_required", "k_now", "k_tight", "k_final")
    FLOATS = ("spec_hi", "spec_lo", "shift_tight", "shift_guarded", "shift_hi", "shift_lo", "shift_final", "spec_tight_hi", "spec_tight_lo", "spec_final_hi", "spec_final_lo")

    def diff(sg, orc):
        why = []
        got = {r["key"]: r for r in sg["slices"]}
        if set(got) != set(orc):
            return ["slice set %s vs %s" % (sorted(got)[:3], sorted(orc)[:3])]
        for k, o in orc.items():
            g = got[k]
            for f in FIELDS:
                if o.get(f) != g.get(f) and not (f in ("k_tight", "k_final") and o.get(f) is None and g.get(f) is None):
                    why.append((k, f, g.get(f), o.get(f)))
            for f in FLOATS:
                if f in o and not close(g.get(f), o.get(f), 1e-9):
                    why.append((k, f, g.get(f), o.get(f)))
        return why

    GRID = [(0.0, None), (0.0, 0.5), (0.3, None), (0.3, 0.5), (0.0, 0.25), (0.1, 1.0)]
    bad, nslices, nok = [], 0, 0
    for sname, sc in SCEN:
        for rname, rm in (("none", []), ("cast", R_CAST)):
            res = E.evaluate(frame, sc, removed=rm, min_units=A.MIN_UNITS)
            for guard, step in GRID:
                for C, T in ((0.90, 0.90), (0.90, 0.70)):
                    sg = SG.suggest(frame, sc, res, C, T, guard, step)
                    orc = oracle(frame, sc, rm, C, T, guard, step)
                    w = diff(sg, orc)
                    nslices += len(orc)
                    nok += sum(1 for o in orc.values() if o["status"] == "ok")
                    if w:
                        bad.append((sname, rname, guard, step, C, T, w[:2]))
    check("S4 suggest() == the independent loop oracle: 3 scenarios x 2 removal sets x 6 (guard, step) x 2 (C, target); %d slice results, %d with a spec" % (nslices, nok),
          not bad and nok > 100, bad[:3])

    res0 = E.evaluate(frame, U0, min_units=A.MIN_UNITS)
    sg0 = SG.suggest(frame, U0, res0, 0.90, 0.90, 0.0, None)
    by0 = {r["key"]: r for r in sg0["slices"]}
    top = by0[slice_key({"Band": "Top", "Mode": "1"})]
    check("S5 the Top band (3 units) can demonstrate nothing at 0.90 / 0.90: status needs_units, zero-failure n = 22, no spec, inconclusive, yield now still reported",
          top["status"] == "needs_units" and top["zero_fail_n"] == 22 and top["spec_final_hi"] is None and top["shift_final"] is None and top["inconclusive"] and top["k_now"] is not None, top)
    sg_lo = SG.suggest(frame, U0, res0, 0.90, 0.40, 0.0, None)
    top2 = {r["key"]: r for r in sg_lo["slices"]}[top["key"]]
    check("S5b the same 3 units at a target of 0.40 DO give a suggestion (all 3 needed: 0.1**(1/3) = 0.464 >= 0.40), still flagged inconclusive",
          top2["status"] == "ok" and top2["k_required"] == 3 and top2["inconclusive"], top2)
    sg0 = SG.suggest(frame, U0, res0, 0.90, 0.70, 0.0, None)
    check("S5c `overall` ignores inconclusive slices and needs_units: it is the largest final shift among the conclusive ones, naming the slice that binds it",
          sg0["overall"] is not None and top["key"] != sg0["overall"]["key"]
          and sg0["overall"]["shift"] == max(r["shift_final"] for r in sg0["slices"] if r["status"] == "ok" and not r["inconclusive"])
          and sg0["overall"]["slices"] == sum(1 for r in sg0["slices"] if r["status"] == "ok" and not r["inconclusive"]), sg0["overall"])

    fr_t, _ = E.load_frame(cfg)
    fr_t.rows.loc[fr_t.rows["band"] == "Top", "v"] = fr_t.rows.loc[fr_t.rows["band"] == "Top", "v"] + 10.0      # the thin band is far worse than the rest
    sg_t4 = SG.suggest(fr_t, U0, E.evaluate(fr_t, U0, min_units=A.MIN_UNITS), 0.90, 0.40, 0.0, None)
    conc = [r for r in sg_t4["slices"] if r["status"] == "ok" and not r["inconclusive"]]
    incl = [r for r in sg_t4["slices"] if r["status"] == "ok" and r["inconclusive"]]
    check("S5d at target 0.40, with the Top band made 10 dB worse, an INCONCLUSIVE slice (Top, 3 units) has the largest shift of all, yet `overall` is the largest among the conclusive ones only (the test has teeth: the excluded shift really is larger)",
          incl and conc and max(r["shift_final"] for r in incl) > max(r["shift_final"] for r in conc)
          and sg_t4["overall"]["shift"] == max(r["shift_final"] for r in conc) and sg_t4["overall"]["key"] not in [r["key"] for r in incl], (sg_t4["overall"], [r["shift_final"] for r in incl]))

    # properties on the real data
    viol = []
    for sname, sc in SCEN:
        res = E.evaluate(frame, sc, min_units=A.MIN_UNITS)
        for guard, step in GRID:
            sg = SG.suggest(frame, sc, res, 0.90, 0.80, guard, step)
            for r in sg["slices"]:
                if r["status"] != "ok":
                    continue
                if not (r["k_tight"] >= r["k_required"] and r["k_final"] >= r["k_tight"]):
                    viol.append((sname, guard, step, r["key"], "k order", r["k_required"], r["k_tight"], r["k_final"]))
                if not (r["lower_final"] >= sg["target_yield"] and r["lower_tight"] >= sg["target_yield"]):
                    viol.append((sname, r["key"], "target not reached", r["lower_tight"], r["lower_final"]))
                if r["shift_final"] < r["shift_guarded"] - 1e-9 and r["spec_hi"] is None and r["spec_lo"] is None:
                    viol.append((sname, r["key"], "rounded inward", r["shift_final"], r["shift_guarded"]))
                if r["has_hi"] and r["shift_hi"] < r["shift_tight"] - 1e-9 or r["has_lo"] and r["shift_lo"] < r["shift_tight"] - 1e-9:
                    viol.append((sname, r["key"], "final tighter than the tightest", r["shift_hi"], r["shift_lo"], r["shift_tight"]))
    check("S6 properties: k_required <= k_tight <= k_final; both lower bounds reach the target; rounding and the guard never move the spec inward of the tightest", not viol, viol[:3])
    check("S6b the tightest shift is MINIMAL: moving the spec a hair less leaves fewer than k_required units passing (every ok slice, 3 scenarios)",
          _minimal_ok(frame, SCEN, E, SG, A), "")

    # ------------------------------------------------------------------ one-sided vs two-sided; the data's own two-sided limits
    def two_sided(f):
        f.rows["lim_lo"] = f.rows["lim_hi"] - 30.0
    fr2, _ = E.load_frame(cfg)
    two_sided(fr2)
    bad = []
    for sname, sc in SCEN:
        for rname, rm in (("none", []), ("cast", R_CAST)):
            res = E.evaluate(fr2, sc, removed=rm, min_units=A.MIN_UNITS)
            for guard, step in GRID:
                sg = SG.suggest(fr2, sc, res, 0.90, 0.70, guard, step)
                w = diff(sg, oracle(fr2, sc, rm, 0.90, 0.70, guard, step))
                if w:
                    bad.append((sname, rname, guard, step, w[:2]))
    sg2 = SG.suggest(fr2, U0, E.evaluate(fr2, U0, min_units=A.MIN_UNITS), 0.90, 0.70, 0.0, 0.5)
    both = [r for r in sg2["slices"] if r["status"] == "ok"]
    check("S7 two-sided limits (lower = upper - 30): suggest() == the oracle in 3 scenarios x 2 removal sets x 6 (guard, step); both sides carry a spec and a shift",
          not bad and both and all(r["has_hi"] and r["has_lo"] and r["spec_final_lo"] is not None and r["shift_lo"] is not None for r in both), bad[:3])
    check("S7b two-sided: the lower spec is rounded DOWN and the upper UP to the step (0.5), and the final lower is never above the tightest lower",
          all(round(r["spec_final_hi"] / 0.5) * 0.5 == r["spec_final_hi"] and round(r["spec_final_lo"] / 0.5) * 0.5 == r["spec_final_lo"]
              and r["spec_final_hi"] >= r["spec_tight_hi"] - 1e-9 and r["spec_final_lo"] <= r["spec_tight_lo"] + 1e-9 for r in both), both[:1])

    # a spec that varies inside a slice has NO absolute value, only the shift (rounded up to the step)
    def stairs(f):
        f.rows["lim_hi"] = f.rows["lim_hi"] + (f.rows["x"] % 60.0 == 0).astype(float) * 1.0
    fr3, _ = E.load_frame(cfg)
    stairs(fr3)
    res3 = E.evaluate(fr3, U0, min_units=A.MIN_UNITS)
    sg3 = SG.suggest(fr3, U0, res3, 0.90, 0.70, 0.0, 0.5)
    w3 = diff(sg3, oracle(fr3, U0, [], 0.90, 0.70, 0.0, 0.5))
    nu = [r for r in sg3["slices"] if r["status"] == "ok" and r["spec_hi"] is None]
    check("S8 a slice whose spec varies has no absolute spec: only the shift, rounded up to the step; the oracle agrees", not w3 and nu
          and all(r["spec_final_hi"] is None and abs(r["shift_hi"] / 0.5 - round(r["shift_hi"] / 0.5)) < 1e-9 and r["shift_hi"] >= r["shift_guarded"] - 1e-9 for r in nu), (w3[:2], len(nu)))

    # refused arguments
    bad = []
    for kw in ({"confidence": 0.0}, {"confidence": 1.0}, {"target_yield": 0.0}, {"target_yield": 1.0}, {"guard": -0.1}, {"guard": float("nan")}, {"guard": float("inf")},
               {"step": 0.0}, {"step": -0.5}, {"step": float("nan")}):
        a = dict(confidence=0.9, target_yield=0.9, guard=0.0, step=None)
        a.update(kw)
        if not _refused(lambda a=a: SG.suggest(frame, U0, res0, a["confidence"], a["target_yield"], a["guard"], a["step"])):
            bad.append(kw)
    check("S9 suggest() refuses confidence / target outside (0,1), a negative or non-finite guard, a non-positive or non-finite step", not bad, bad)

    # effective_specs: limit + the uncertainty taken off it
    import numpy as np
    shi, slo = E.effective_specs(frame.rows, U0)
    hi, lo, _b = E.effective_limits(frame.rows, U0)
    uh = np.where(np.isnan(frame.rows["unc_hi"].to_numpy()), 0.0, frame.rows["unc_hi"].to_numpy())
    shi_t, _s = E.effective_specs(frame.rows, SCEN[2][1])
    hi_t, _l, _b2 = E.effective_limits(frame.rows, SCEN[2][1])
    check("S10 effective_specs: stored -> limit + the row's uncertainty (== the data's spec); typed -> limit + the typed total; a side with no limit stays NaN",
          np.allclose(shi, hi + uh) and np.allclose(shi, frame.rows["spec_hi"].to_numpy(), atol=0.006) and np.allclose(shi_t, hi_t + 1.5) and np.isnan(slo).all())

    # ------------------------------------------------------------------ the page
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = pw.chromium.launch()
    except Exception as exc:
        print("  SKIP (browser tier): %s" % exc)
        print("PASS=%d FAIL=%d" % (PASS, FAIL))
        return 3
    from padb_assess import report as REP
    from padb_assess.report import build_report
    BS = chr(92)

    def url(p):
        return "file:///" + str(p).replace(BS, "/")

    def make(name, patch=None, extra=None):
        dd = d.parent / ("assess7b_" + name)
        pp = A.write_all(dd, with_unc=True, with_station=True)
        if extra:
            j = json.loads(pp["job"].read_text(encoding="utf-8"))
            j.update(extra)
            pp["job"].write_text(json.dumps(j), encoding="utf-8")
        c, _ = load_assess_job(pp["job"])
        real = REP.load_frame
        if patch:
            def wrapped(cc):
                f, pr = real(cc)
                patch(f)
                return f, pr
            REP.load_frame = wrapped
        try:
            out = build_report(c)
        finally:
            REP.load_frame = real
        fr, _ = E.load_frame(c)
        if patch:
            patch(fr)
        return c, out, fr

    def open_page(path, ctx=None):
        c = ctx or br.new_context()
        pg = c.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("dialog", lambda dl: dl.accept())
        pg.goto(url(path))
        pg.wait_for_timeout(500)
        pg.evaluate("document.querySelectorAll('details').forEach(x => x.open = true)")
        return pg, errs

    def set_removals(p, rm):
        p.evaluate("""rm => { const st = PADB_ASSESS.state(); st.decisions.length = 0;
            rm.forEach(r => st.decisions.push({serial: r[0], slice: r[1], action: 'remove', reason: 'qa', evidence: {}, source: 'manual', approved: true, by: 'qa', when: '2026-01-01'}));
            PADB_ASSESS.refresh(); }""", [list(r) for r in rm])

    def set_scen(p, sc):
        p.evaluate("sc => { const st = PADB_ASSESS.state(); Object.assign(st.scen[st.cur], {spec_hi: null, spec_lo: null, ranges: []}, sc); PADB_ASSESS.refresh(); }", sc)

    def sg_eq(js, py):
        why = []
        if [r["key"] for r in js["slices"]] != [r["key"] for r in py["slices"]]:
            return ["slice order"]
        for a, b in zip(js["slices"], py["slices"]):
            for f in ("n", "has_hi", "has_lo", "status", "k_required", "k_now", "k_tight", "k_final", "inconclusive", "zero_fail_n"):
                if a[f] != b[f]:
                    why.append((a["key"], f, a[f], b[f]))
            for f in FLOATS + ("lower_now", "lower_tight", "lower_final"):
                if not close(a[f], b[f], 1e-9):
                    why.append((a["key"], f, a[f], b[f]))
        if (js["overall"] is None) != (py["overall"] is None) or (js["overall"] and (js["overall"]["key"] != py["overall"]["key"] or not close(js["overall"]["shift"], py["overall"]["shift"]) or js["overall"]["slices"] != py["overall"]["slices"])):
            why.append(("overall", js["overall"], py["overall"]))
        return why

    page_path = Path(build_report(cfg)["written"])
    pg, errs = open_page(page_path)
    check("P1 the page loads with no script error and has the Spec suggestion section", errs == [] and "Spec suggestion" in pg.inner_text("main"), errs)
    check("P2 the job's defaults (guard 0, no step) are embedded; the boxes show them as placeholders",
          pg.evaluate("[ASSESS_META.suggest_guard, ASSESS_META.suggest_step]") == [0, 0] and pg.get_attribute("#sg_guard", "placeholder") == "0" and pg.get_attribute("#sg_step", "placeholder") == "none")
    pg.fill("#san_target", "70")
    bad, ncase = [], 0
    for sname, sc in SCEN:
        set_scen(pg, sc)
        for rname, rm in (("none", []), ("cast", R_CAST), ("thin", [(u, {"Band": "High", "Mode": "1"}) for u in ("US006", "US007", "US008", "US009", "US010", "US011")])):
            set_removals(pg, rm)
            for guard, step in GRID:
                pg.fill("#sg_guard", "" if guard == 0.0 else str(guard))
                pg.fill("#sg_step", "" if step is None else str(step))
                js = pg.evaluate("PADB_ASSESS.suggest()")
                py = SG.suggest(frame, sc, E.evaluate(frame, sc, removed=rm, min_units=A.MIN_UNITS), 0.90, 0.70, guard, step)
                w = sg_eq(js, py)
                ncase += 1
                if w:
                    bad.append((sname, rname, guard, step, w[:2]))
    check("P3 the page's suggestion == suggest() for 3 scenarios x 3 removal sets x 6 (guard, step) = %d cases (every field, the one-spec line)" % ncase, not bad and ncase == 54, bad[:3])
    tj = pg.evaluate("[[1, 0.9, 0.1], [2, 0.75, 0.5], [3, 0.875, 0.5], [2, 0.9375, 0.25], [4, 0.9375, 0.5], [1, 0.5, 0.5], [2, 0.25, 0.5], [3, 0.125, 0.5], [2, 0.5625, 0.25], [4, 0.0625, 0.5], [22, 0.9, 0.9], [21, 0.9, 0.9], [12, 0.9, 0.7], [40, 0.9, 0.9]].map(a => PADB_ASSESS.kRequired(a[0], a[1], a[2]))")
    tp = [SG.k_required(a, b, c) for a, b, c in ((1, 0.9, 0.1), (2, 0.75, 0.5), (3, 0.875, 0.5), (2, 0.9375, 0.25), (4, 0.9375, 0.5), (1, 0.5, 0.5), (2, 0.25, 0.5), (3, 0.125, 0.5), (2, 0.5625, 0.25), (4, 0.0625, 0.5), (22, 0.9, 0.9), (21, 0.9, 0.9), (12, 0.9, 0.7), (40, 0.9, 0.9))]
    check("P3b the page's k_required == the module's on exact ties and ordinary cases (14 cases)", tj == tp, (tj, tp))
    pg.fill("#sg_guard", "")
    pg.fill("#sg_step", "")
    set_removals(pg, [])
    set_scen(pg, SCEN[0][1])
    set_scen(pg, SCEN[0][1])
    rows_dom = pg.evaluate("[...document.querySelectorAll('#sg_tbody tr')].map(r => [r.className, ...[...r.children].map(c => c.textContent)])")
    py0 = SG.suggest(frame, U0, E.evaluate(frame, U0, min_units=A.MIN_UNITS), 0.90, 0.70, 0.0, None)
    check("P4 the table has one row per slice; a needs_units slice says 'more units, not a different spec' and is grey; an ok row names the passing units needed",
          len(rows_dom) == len(py0["slices"]) and any("more units, not a different spec" in " ".join(r) and r[0] == "inc" for r in rows_dom)
          and any(" of " in r[3] and "lower bound" in " ".join(r) for r in rows_dom if "more units" not in " ".join(r)), rows_dom[:2])
    head = pg.inner_text("#sg_head")
    import re
    mm = re.search(r"outward by ([+-]?[0-9.eE+-]+)", head)
    bslice = [r for r in py0["slices"] if r["key"] == py0["overall"]["key"]][0]["slice"]
    check("P4b the one-spec line states the shift (== overall.shift) and names the binding slice",
          mm is not None and close(float(mm.group(1)), py0["overall"]["shift"], 1e-5) and ("%s=%s" % tuple(list(bslice.items())[0])) in head, (head, py0["overall"]))
    pg.fill("#sg_guard", "0.3")
    pg.fill("#sg_step", "0.5")
    py1 = SG.suggest(frame, U0, E.evaluate(frame, U0, min_units=A.MIN_UNITS), 0.90, 0.70, 0.3, 0.5)
    first_ok = [r for r in py1["slices"] if r["status"] == "ok" and r["spec_final_hi"] is not None][0]
    txt = pg.inner_text("#sg_tbody")
    check("P5 typed guard and step reach the table: the rounded absolute spec of the first slice (%s) is on the page" % ("%.6g" % first_ok["spec_final_hi"]),
          ("upper " + str(float("%.6g" % first_ok["spec_final_hi"]))) in txt, txt[:300])
    pg.reload()
    pg.wait_for_timeout(400)
    check("P6 the typed guard and step survive a reload (browser state) and the page still agrees with suggest()",
          pg.input_value("#sg_guard") == "0.3" and pg.input_value("#sg_step") == "0.5" and not sg_eq(pg.evaluate("PADB_ASSESS.suggest()"), py1))
    pg.fill("#sg_guard", "-1")
    check("P7 a negative guard shows an error and no table; fixing it restores the table",
          "guard must be a number >= 0" in pg.inner_text("#sg_err") and pg.evaluate("document.querySelectorAll('#sg_tbody tr').length") == 0
          and (pg.fill("#sg_guard", "0.2") or True) and pg.inner_text("#sg_err") == "" and pg.evaluate("document.querySelectorAll('#sg_tbody tr').length") == len(py1["slices"]))
    pg.fill("#sg_step", "0")
    check("P7b a zero rounding step shows an error and no table", "rounding step must be a number > 0" in pg.inner_text("#sg_err") and pg.evaluate("document.querySelectorAll('#sg_tbody tr').length") == 0)
    pg.fill("#sg_step", "")
    dom70 = pg.inner_text("#sg_tbody")
    pg.fill("#san_target", "80")
    dom80 = pg.inner_text("#sg_tbody")
    py80 = SG.suggest(frame, U0, E.evaluate(frame, U0, min_units=A.MIN_UNITS), 0.90, 0.80, 0.2, None)
    check("P8 the target of the sanity panel drives the suggestion (80 %% -> suggest(target 0.80)); the page re-renders on the change", not sg_eq(pg.evaluate("PADB_ASSESS.suggest()"), py80) and pg.evaluate("PADB_ASSESS.suggest().target_yield") == 0.8 and dom70 != dom80)
    pg.fill("#san_target", "70")
    btn = pg.query_selector("#btn_reset") or pg.query_selector("button:has-text('Reset')")
    if btn:
        btn.click()
        pg.wait_for_timeout(300)
    check("P9 Reset clears the typed guard and step back to the job's values", pg.input_value("#sg_guard") == "" and pg.input_value("#sg_step") == "" and pg.evaluate("PADB_ASSESS.suggest().guard") == 0, pg.input_value("#sg_guard"))

    c4, out4, fr4 = make("jobkeys", extra={"suggest_guard": 0.3, "suggest_step": 0.5, "target_yield": 0.7})
    pg4, e4 = open_page(Path(out4["written"]))
    js4 = pg4.evaluate("PADB_ASSESS.suggest()")
    py4 = SG.suggest(fr4, U0, E.evaluate(fr4, U0, min_units=A.MIN_UNITS), 0.90, 0.70, 0.3, 0.5)
    check("P10 job keys suggest_guard 0.3 / suggest_step 0.5: placeholders show them and the page == suggest(guard 0.3, step 0.5) with the boxes blank",
          not sg_eq(js4, py4) and pg4.get_attribute("#sg_guard", "placeholder") == "0.3" and pg4.get_attribute("#sg_step", "placeholder") == "0.5" and pg4.input_value("#sg_guard") == "" and e4 == [], (sg_eq(js4, py4), e4))
    check("P10b the same job keys reach suggest_job validation: the schema accepts them and refuses a negative guard / zero step",
          _schema_ok({"suggest_guard": 0.3, "suggest_step": 0.5}) and not _schema_ok({"suggest_guard": -1}) and not _schema_ok({"suggest_step": 0}))

    c5, out5, fr5 = make("twosided", patch=two_sided, extra={"target_yield": 0.7})
    pg5, e5 = open_page(Path(out5["written"]))
    bad = []
    for sname, sc in SCEN:
        set_scen(pg5, sc)
        for rname, rm in (("none", []), ("cast", R_CAST)):
            set_removals(pg5, rm)
            for guard, step in ((0.0, None), (0.3, 0.5)):
                pg5.fill("#sg_guard", "" if guard == 0.0 else str(guard))
                pg5.fill("#sg_step", "" if step is None else str(step))
                w = sg_eq(pg5.evaluate("PADB_ASSESS.suggest()"), SG.suggest(fr5, sc, E.evaluate(fr5, sc, removed=rm, min_units=A.MIN_UNITS), 0.90, 0.70, guard, step))
                if w:
                    bad.append((sname, rname, guard, step, w[:2]))
    check("P11 two-sided dataset: the page == suggest() for 3 scenarios x 2 removal sets x 2 (guard, step); no script error", not bad and e5 == [], (bad[:2], e5))
    txt5 = pg5.inner_text("#sg_tbody")
    check("P11b two-sided rows show an upper and a lower spec", "upper " in txt5 and "lower " in txt5, txt5[:200])

    def stairs_p(f):
        stairs(f)
    c6, out6, fr6 = make("stairs", patch=stairs_p, extra={"target_yield": 0.7})
    pg6, e6 = open_page(Path(out6["written"]))
    pg6.fill("#sg_step", "0.5")
    j6 = pg6.evaluate("PADB_ASSESS.suggest()")
    p6 = SG.suggest(fr6, U0, E.evaluate(fr6, U0, min_units=A.MIN_UNITS), 0.90, 0.70, 0.0, 0.5)
    t6 = pg6.inner_text("#sg_tbody")
    check("P12 a slice whose spec varies: the page == suggest() (shift only, rounded up) and the cell says 'shift'", not sg_eq(j6, p6) and "upper: shift" in t6 and e6 == [], (sg_eq(j6, p6)[:2], e6))

    # a scenario that cannot be evaluated leaves the section empty, with no script error
    set_scen(pg, {"spec_hi": -40.0, "uncertainty": {"mode": "total", "value": -1}})
    check("P13 an invalid scenario (negative uncertainty) leaves the suggestion empty and the page error-free", pg.evaluate("document.querySelectorAll('#sg_tbody tr').length") == 0 and errs == [], errs)
    br.close()
    pw.stop()
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


def _refused(fn):
    try:
        fn()
    except ValueError:
        return True
    except Exception:
        return False
    return False


def _schema_ok(extra):
    import padb_jobschema as J
    job = {"analysis": "spec_assessment", "from_job": "x_job.json"}
    job.update(extra)
    return not [i for i in J.validate(job) if str(i).startswith("error") or (isinstance(i, dict) and i.get("level") == "error")]


def _minimal_ok(frame, SCEN, E, SG, A):
    """For every ok slice: shifting a hair LESS than the tightest leaves fewer than k_required units passing (recomputed from the
    engine's own per-unit margins, which the suggester does not use for the count)."""
    for _n, sc in SCEN:
        res = E.evaluate(frame, sc, min_units=A.MIN_UNITS)
        sg = SG.suggest(frame, sc, res, 0.90, 0.70, 0.0, None)
        by = {}
        for u in res["units"]:
            if not u["removed"]:
                by.setdefault(u["key"], []).append(u["margin"])
        for r in sg["slices"]:
            if r["status"] != "ok":
                continue
            ms = by[r["key"]]
            if sum(1 for m in ms if m + r["shift_tight"] - 1e-9 >= 0) >= r["k_required"]:
                return False
            if sum(1 for m in ms if m + r["shift_tight"] >= 0) < r["k_required"]:
                return False
    return True


if __name__ == "__main__":
    sys.exit(run())
