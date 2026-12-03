r"""qa_assess_stage2.py -- v4.0 stage 2: unit classification -> recommendations -> decisions file (docs/V4_PLAN.md 3.3, 4.3).

Independent of the code under test:
  (a) the fixture's cast is stated BY CONSTRUCTION (assess_fixtures docstring / make_truth): who must be re-run, who
      removed and where, who kept, which slices are inconclusive;
  (b) a brute-force restatement of the classification rules in plain Python (csv module, statistics, no pandas / numpy /
      padb code) is compared decision-for-decision with the real classifier;
  (c) parity with the EXISTING detectors: padb_testpoint_reduce._exclude_gross_runs (gross unit-runs) and
      padb_subpop.detect_subpopulations (per-slice advisory) called directly on the same data.
Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import csv
import json
import math
import statistics
import sys
import tempfile
from collections import defaultdict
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
        print("  FAIL  %s -- %s" % (desc, str(detail)[:300]))


EDGES = [("Low", 100.0, 300.0), ("Mid", 300.0, 600.0), ("High", 600.0, 1000.0), ("Top", 1000.0, 1200.0)]
P = {"gross_frac": 0.8, "gross_min_freqs": 3, "max_gross_share": 0.25, "systemic_units": 3, "z_threshold": 3.5,
     "outlier_frac": 0.5, "min_bucket_units": 4, "min_outlier_freqs": 3, "min_repeat_runs": 2}


def band_of(x):
    for i, (n, lo, hi) in enumerate(EDGES):
        if lo <= x < hi or (i == len(EDGES) - 1 and x == hi):
            return n


def oracle(rows, min_units=6, p=P):
    """Plain-python restatement of the rules over the RAW fixture rows -> {(serial, band, mode): (action, flag)}."""
    sl = defaultdict(list)
    for r in rows:
        lim = r["Upper Limit (<=)"]
        sl[(band_of(r["Frequency (MHz)"]), r["Group"].split("Mode:")[1].split()[0])].append(
            (r["Serial Number"], r["Group"].split("Test Run Datetime:")[1].split("  ")[0].strip(), r["Frequency (MHz)"], r["Spur (dBc)"],
             r["Spur (dBc)"] > lim))
    out = {}
    for key, rs in sl.items():
        units = sorted({s for s, *_ in rs})
        if len(units) < min_units:
            continue
        runs_of = defaultdict(set)
        meas, failx = defaultdict(set), defaultdict(set)
        for s, run, x, v, f in rs:
            runs_of[s].add(run)
            meas[(s, run)].add(x)
            if f:
                failx[(s, run)].add(x)
        gross = {k for k, fx in failx.items() if len(fx) >= max(p["gross_min_freqs"], math.ceil(p["gross_frac"] * len(meas[k])))}
        systemic = len(gross) / len(meas) > p["max_gross_share"]
        gross_units = {s for s, _ in gross}
        # DUT-averaged value per (x, unit)
        acc = defaultdict(list)
        for s, run, x, v, f in rs:
            acc[(x, s)].append(v)
        av = {k: sum(v) / len(v) for k, v in acc.items()}
        xs = sorted({x for x, _ in av})
        ref_units = [u for u in units if u not in gross_units]
        if len(ref_units) < p["min_bucket_units"]:
            ref_units = units
        z = defaultdict(dict)
        for x in xs:
            ref = [av[(x, u)] for u in ref_units if (x, u) in av]
            if len(ref) < p["min_bucket_units"]:
                continue
            med = statistics.median(ref)
            mad = statistics.median([abs(v - med) for v in ref])
            if mad <= 0:
                continue
            for u in units:
                if (x, u) in av:
                    z[u][x] = 0.6745 * (av[(x, u)] - med) / mad
        outl = set()
        for u in units:
            zs = list(z[u].values())
            if len(zs) < p["min_outlier_freqs"]:
                continue
            hi = sum(1 for v in zs if v >= p["z_threshold"])
            lo = sum(1 for v in zs if v <= -p["z_threshold"])
            if max(hi, lo) / len(zs) >= p["outlier_frac"]:
                outl.add(u)
        ok_units = set(units) - gross_units - outl
        common = {x for x in xs if len({s for s, run, xx, v, f in rs if f and xx == x and s in ok_units}) >= p["systemic_units"]}
        for u in units:
            uf = [(run, x) for s, run, x, v, f in rs if s == u and f]
            if not uf:
                if u in outl:
                    out[(u,) + key] = ("keep", "outlier")
                continue
            rem = [(run, x) for run, x in uf if x not in common]
            gr = [r for s, r in gross if s == u]
            if systemic:
                out[(u,) + key] = ("keep", "systemic")
            elif not rem:
                out[(u,) + key] = ("keep", "common-cause")
            elif gr:
                out[(u,) + key] = ("rerun", "gross")
            else:
                fr = len({run for run, x in rem})
                if len(runs_of[u]) < p["min_repeat_runs"]:
                    out[(u,) + key] = ("rerun", "single-run")
                elif fr < len(runs_of[u]):
                    out[(u,) + key] = ("rerun", "not-repeatable")
                elif u in outl:
                    out[(u,) + key] = ("remove", "repeatable-outlier")
                else:
                    out[(u,) + key] = ("keep", "tail")
    return out


def main():
    import pandas as pd
    import assess_fixtures as A
    from padb_assess import classify as C
    from padb_assess import engine as E
    from padb_assess import recommend as R
    from padb_assess.formats import load_json, slice_key, validate_decisions
    from padb_assess.job import load_assess_job

    tmp = Path(tempfile.mkdtemp(prefix="assess2_"))
    fx = A.write_all(tmp / "fx")
    rows = A.make_rows()
    cfg, _ = load_assess_job(fx["job"])
    frame, _ = E.load_frame(cfg)
    DS = {"uncertainty": "stored"}
    res = C.classify(frame, DS, min_units=A.MIN_UNITS)
    got = {(d["serial"], d["slice"]["Band"], d["slice"]["Mode"]): (d["action"], d["evidence"].get("flag")) for d in res["decisions"]}
    BANDS = ("Low", "Mid", "High")      # the conclusive bands

    # ---- Z1.. recovery of the by-construction cast
    rerun = {k for k, v in got.items() if v[0] == "rerun"}
    check("Z1 US001 and US002 are RE-RUN in every conclusive slice (and nothing else is)",
          rerun == {(s, b, m) for s in ("US001", "US002") for b in BANDS for m in A.MODES}, sorted(rerun ^ {(s, b, m) for s in ("US001", "US002") for b in BANDS for m in A.MODES}))
    remove = {k for k, v in got.items() if v[0] == "remove"}
    want = {("US003", b, m) for b in BANDS for m in A.MODES} | {("US004", "High", m) for m in A.MODES} | {("US005", b, "2") for b in BANDS}
    check("Z2 repeatable outliers are REMOVED exactly where they are: US003 in all 6 slices, US004 in High only, US005 in Mode 2 only",
          remove == want, sorted(remove ^ want))
    check("Z3 the systemic failers US007-US010 (480 MHz, Mid) are KEPT as common-cause and never removed",
          all(got.get((s, "Mid", m)) == ("keep", "common-cause") for s in A.SYSTEMIC_SERIALS for m in A.MODES)
          and not any(k[0] in A.SYSTEMIC_SERIALS for k in remove | rerun))
    check("Z4 US006 passes everywhere but sits ~9 dB low: KEPT, flagged outlier, in the 5 slices where it is assessable as such",
          all(got[("US006", b, m)] == ("keep", "outlier") for b in BANDS for m in A.MODES if ("US006", b, m) in got)
          and sum(1 for k in got if k[0] == "US006") >= 5, [k for k in got if k[0] == "US006"])
    check("Z5 clean units US011 / US012 get no recommendation at all", not any(k[0] in ("US011", "US012") for k in got))
    check("Z6 the Top band (3 units) is INCONCLUSIVE: listed with a reason, and no unit in it gets a recommendation",
          sorted(i["slice"]["Mode"] for i in res["inconclusive"] if i["slice"]["Band"] == "Top") == ["1", "2"]
          and not any(k[1] == "Top" for k in got) and all("fewer than" in i["reason"] for i in res["inconclusive"]), res["inconclusive"])
    check("Z7 lowering min_units to 3 makes the Top band conclusive: it now gets recommendations",
          any(k[1] == "Top" for k in {(d["serial"], d["slice"]["Band"], d["slice"]["Mode"]) for d in C.classify(frame, DS, min_units=3)["decisions"]}))

    # ---- Z8 the brute-force restatement
    orc = oracle(rows)
    check("Z8 every decision (action AND flag) equals the plain-python restatement of the rules, and no decision is missing or extra",
          got == orc, {"only_code": sorted(set(got) - set(orc))[:4], "only_oracle": sorted(set(orc) - set(got))[:4],
                       "diff": [(k, got[k], orc[k]) for k in got if k in orc and got[k] != orc[k]][:4]})
    check("Z9 counts add up", res["counts"] == {a: sum(1 for v in got.values() if v[0] == a) for a in ("remove", "rerun", "keep")})
    # ---- Z10 recommendations are only recommendations
    check("Z10 every recommendation is unapproved, source=recommended, with an empty approver, and the file validates",
          all(d["approved"] is False and d["source"] == "recommended" and d["by"] == "" and d["when"] == "" for d in res["decisions"])
          and validate_decisions({"decisions": res["decisions"]}) == [])
    check("Z11 every decision carries evidence and a plain-language reason", all(d["reason"] and d["evidence"].get("pts") for d in res["decisions"]))
    d_us2 = [d for d in res["decisions"] if d["serial"] == "US002" and d["slice"] == {"Band": "Low", "Mode": "1"}][0]
    runs = d_us2["evidence"]["runs"]
    check("Z12 evidence: US002 fails every point of run 1 (7) and none of run 2; gross run recorded",
          runs[A.RUNS[0]]["fails"] == 7 and runs[A.RUNS[1]]["fails"] == 0 and d_us2["evidence"]["gross_runs"] == [A.RUNS[0]], d_us2["evidence"])
    d_us6 = [d for d in res["decisions"] if d["serial"] == "US006" and d["slice"] == {"Band": "Low", "Mode": "1"}][0]
    check("Z13 evidence: US006 is a LOW outlier (direction -1, |z| > 3.5) and has no failing points",
          d_us6["evidence"]["direction"] == -1 and d_us6["evidence"]["z_median"] < -3.5 and d_us6["evidence"]["fails"] == 0, d_us6["evidence"])
    d_us3 = [d for d in res["decisions"] if d["serial"] == "US003" and d["slice"] == {"Band": "High", "Mode": "2"}][0]
    check("Z14 evidence: a removed unit fails in BOTH runs, only some points, and is a high outlier (the repeatable-defect signature)",
          all(0 < r["fails"] < r["pts"] for r in d_us3["evidence"]["runs"].values()) and len(d_us3["evidence"]["runs"]) == 2
          and d_us3["evidence"]["direction"] == 1 and d_us3["evidence"]["outlier"], d_us3["evidence"])

    # ---- Z15.. parity with the existing detectors
    import padb_plots
    import padb_testpoint_reduce as T
    import padb_subpop
    df = padb_plots._load_scatter_for_stats(Path(fx["csv"]), x_col=A.X_COL)
    bad_g, bad_s = [], []
    for info in res["slices"]:
        b, m = info["slice"]["Band"], info["slice"]["Mode"]
        lo, hi = [(l, h) for n, l, h in EDGES if n == b][0]
        sub = df[(df["Frequency_MHz"] >= lo) & (df["Frequency_MHz"] < hi) & df["Group"].str.contains("Mode: %s " % m)]
        _kept, ginfo = T._exclude_gross_runs(sub, P["gross_frac"], P["gross_min_freqs"], P["max_gross_share"])
        theirs = {"%s|%s" % (r["serial"], r["run"]) for r in ginfo["excluded"]}
        ours = set(info["gross_unit_runs"])
        if ginfo["systemic"]:
            if not info["systemic_gross"]:
                bad_g.append((b, m, "systemic"))
        elif theirs != ours:
            bad_g.append((b, m, sorted(theirs ^ ours)))
        # padb_subpop on an independently built matrix (mean over runs per (x, serial))
        acc = defaultdict(list)
        for r in rows:
            if band_of(r["Frequency (MHz)"]) == b and ("Mode: %s " % m) in r["Group"]:
                acc[(r["Frequency (MHz)"], r["Serial Number"])].append(r["Spur (dBc)"])
        xs = sorted({x for x, _ in acc})
        sers = sorted({s for _, s in acc})
        mat = [[(sum(acc[(x, s)]) / len(acc[(x, s)])) if (x, s) in acc else None for s in sers] for x in xs]
        sp = padb_subpop.detect_subpopulations(mat, sers)
        if (info["subpop"]["status"], info["subpop"]["flagged"]) != (sp["status"], sp["flagged"]):
            bad_s.append((b, m, info["subpop"]["status"], sp["status"]))
    check("Z15 gross unit-runs == padb_testpoint_reduce._exclude_gross_runs on every conclusive slice (same frac / min / share)", not bad_g, bad_g)
    check("Z16 the per-slice subpopulation advisory == padb_subpop.detect_subpopulations called directly on the same values", not bad_s, bad_s)
    check("Z17 at least one slice really has gross runs (parity is not vacuous)", any(i["gross_unit_runs"] for i in res["slices"]))

    # ---- Z18.. rule-by-rule on small constructed datasets
    nan = float("nan")

    def small(values, limit=10.0, runs=("r1", "r2"), n_freq=6, ser=None):
        """values: {serial: {run: [value per freq]}} or {serial: [value per freq]} (run r1)."""
        recs = []
        for s, v in values.items():
            per = v if isinstance(v, dict) else {runs[0]: v}
            for run, vs in per.items():
                for i, y in enumerate(vs):
                    if y is None:
                        continue
                    recs.append({"Frequency_MHz": 100.0 + i, "Value": y, "Serial": s, "Station": "", "Group": "Mode: 1  Test Run Datetime: %s" % run,
                                 "Upper_Limit": limit, "Lower_Limit": nan, "Spec_Hi": nan, "Spec_Lo": nan, "Unc_Hi": nan, "Unc_Lo": nan,
                                 "Temperature": "Room"})
        return E.frame_from_df(pd.DataFrame(recs), "Frequency (MHz)", "MHz")

    def cls(values, **kw):
        fr = small(values, **{k: v for k, v in kw.items() if k in ("limit", "runs")})
        out = C.classify(fr, DS, min_units=kw.get("min_units", 5), params=kw.get("params"))
        return {d["serial"]: (d["action"], d["evidence"].get("flag")) for d in out["decisions"]}, out

    base = {("S%d" % i): [5.0 + 0.1 * ((i * 3 + j) % 5) for j in range(6)] for i in range(8)}      # 5.0 .. 5.4, limit 10
    two = lambda vs: {"r1": list(vs), "r2": list(vs)}
    v = {k: two(x) for k, x in base.items()}
    v["S0"] = {"r1": [11.0] * 6, "r2": [5.0] * 6}
    d, _ = cls(v)
    check("Z18 fails every point in one run, clean in the other -> rerun (gross)", d.get("S0") == ("rerun", "gross"), d)
    v = {k: two(x) for k, x in base.items()}
    v["S0"] = {"r1": [11.0, 5.0, 5.0, 5.0, 5.0, 5.0], "r2": [5.0] * 6}
    d, _ = cls(v)
    check("Z19 one sparse failure in one of two runs -> rerun (did not repeat)", d.get("S0") == ("rerun", "not-repeatable"), d)
    v = {k: x for k, x in base.items()}
    v["S0"] = [11.0, 5.0, 5.0, 5.0, 5.0, 5.0]
    d, _ = cls(v)
    check("Z20 a sparse failure with only ONE run measured -> rerun (single run cannot show repeatability)", d.get("S0") == ("rerun", "single-run"), d)
    v = {k: two(x) for k, x in base.items()}
    v["S0"] = {"r1": [11.0, 5.0, 5.0, 5.0, 5.0, 5.0], "r2": [5.0, 11.0, 5.0, 5.0, 5.0, 5.0]}
    d, _ = cls(v)
    check("Z21 sparse failures in BOTH runs at different x, unit itself far from peers (11 vs 5) -> still not an outlier by recurrence (1 of 6 x) -> keep tail",
          d.get("S0") == ("keep", "tail"), d)
    v = {k: two([6.0 + 0.5 * ((i * 3 + j) % 8) for j in range(6)]) for i, k in enumerate(base)}     # a wide population, 6.0 .. 9.5 (limit 10)
    v["S0"] = two([10.2, 10.3, 10.2, 8.0, 8.0, 8.0])
    d, _ = cls(v)
    check("Z22 marginal unit failing in both runs, inside a wide population that reaches 9.5 (not an outlier: z ~ 1.6) -> keep tail, NOT removed",
          d.get("S0") == ("keep", "tail"), d)
    v = {k: two(x) for k, x in base.items()}
    v["S0"] = two([10.5, 10.6, 10.4, 10.5, 5.0, 5.0])
    d, _ = cls(v)
    check("Z23 fails in both runs at 4 of 6 x (not gross) AND is unlike its peers -> remove", d.get("S0") == ("remove", "repeatable-outlier"), d)
    check("Z24 ... which depends on the outlier threshold: an impossible z_threshold turns the same unit into keep/tail (the rule is live)",
          cls(v, params={"z_threshold": 1e6})[0].get("S0") == ("keep", "tail"))
    v = {k: two(x) for k, x in base.items()}
    for s in ("S0", "S1", "S2"):
        v[s] = two([5.0, 5.0, 10.5, 5.0, 5.0, 5.0])
    d, out = cls(v)
    check("Z25 three different units failing at the SAME x = common cause: all keep, flagged, none removed or re-run",
          all(d.get(s) == ("keep", "common-cause") for s in ("S0", "S1", "S2")) and out["slices"][0]["common_cause_x"] == [102.0], (d, out["slices"][0]["common_cause_x"]))
    v2 = {k: two(x) for k, x in base.items()}
    for s in ("S0", "S1"):
        v2[s] = two([5.0, 5.0, 10.5, 5.0, 5.0, 5.0])
    check("Z26 two units failing at the same x is below systemic_units (3): NOT common cause (they are judged individually)",
          cls(v2)[0].get("S0")[1] != "common-cause")
    check("Z27 systemic_units is a live parameter: with 2 the same pair IS common cause", cls(v2, params={"systemic_units": 2})[0].get("S0") == ("keep", "common-cause"))
    v = {k: two(x) for k, x in base.items()}
    for s in ("S0", "S1", "S2"):
        v[s] = two([11.0] * 6)
    d, out = cls(v)
    check("Z28 systemic guard: 3 of 8 units gross in both runs (75% of unit-runs > 25%) -> slice-wide: every failing unit KEPT, flagged systemic, no re-run / removal",
          all(d.get(s) == ("keep", "systemic") for s in ("S0", "S1", "S2")) and out["slices"][0]["systemic_gross"] and out["counts"]["remove"] == 0 and out["counts"]["rerun"] == 0, d)
    check("Z29 max_gross_share is live: raising it to 0.9 turns the same slice into per-unit re-runs",
          cls(v, params={"max_gross_share": 0.9})[0].get("S0") == ("rerun", "gross"))
    v = {k: two(x) for k, x in base.items()}
    v["S0"] = two([0.0] * 6)
    d, _ = cls(v)
    check("Z30 a passing unit far BELOW its peers -> keep / outlier (unusual is not failing)", d.get("S0") == ("keep", "outlier") and len(d) == 1, d)
    v = {k: two(x) for k, x in base.items()}
    d, _ = cls(v)
    check("Z31 a clean population produces no recommendations", d == {}, d)
    d, out = cls({k: two(x) for k, x in list(base.items())[:3]})
    check("Z32 a slice below min_units is inconclusive even when units fail (no recommendation)",
          d == {} and len(out["inconclusive"]) == 1, (d, out["inconclusive"]))
    # boundary + averaging + thin-bucket cases (each written after a mutation survived the first version of this file)
    v = {k: two(x) for k, x in base.items()}
    v["S0"] = two([11.0] * 5 + [5.0])
    d, _ = cls(v)
    check("Z32b a unit-run failing at EXACTLY max(3, ceil(0.8 x 6)) = 5 of 6 x is gross (threshold inclusive, as _exclude_gross_runs)", d.get("S0") == ("rerun", "gross"), d)
    sub = small(v)
    _k, ginfo = T._exclude_gross_runs(pd.DataFrame({"Group": sub.rows["run"].map(lambda r: "Test Run Datetime: " + r), "Serial": sub.rows["serial"],
                                                    "Frequency_MHz": sub.rows["x"], "Value": sub.rows["v"], "Upper_Limit": sub.rows["lim_hi"]}),
                                       P["gross_frac"], P["gross_min_freqs"], P["max_gross_share"])
    check("Z32c ... and _exclude_gross_runs agrees on that same boundary case", sorted(r["serial"] for r in ginfo["excluded"]) == ["S0", "S0"], ginfo["excluded"])
    v = {k: two(x) for k, x in base.items()}
    v["S0"] = {"r1": [4.2] * 6, "r2": [6.2] * 6}
    d, _ = cls(v)
    check("Z32d outlier values are the MEAN over a unit's runs (4.2 and 6.2 average to a normal 5.2): no flag; a max would flag it", d == {}, d)
    v = {k: [None] * 3 + x[:3] for k, x in base.items()}
    for s_ in list(v)[3:]:
        v[s_] = x_ = base[s_][:3] + [None] * 3
    v = {k: {"r1": x, "r2": x} for k, x in v.items()}
    v["S0"] = {"r1": [5.0, 5.0, 5.0, 20.0, 20.0, 20.0], "r2": [5.0, 5.0, 5.0, 20.0, 20.0, 20.0]}
    v["S1"] = {"r1": [5.0, 5.0, 5.0, 5.0, 5.0, 5.0], "r2": [5.0, 5.0, 5.0, 5.0, 5.0, 5.0]}
    v["S2"] = {"r1": [5.0, 5.0, 5.0, 5.4, 5.4, 5.4], "r2": [5.0, 5.0, 5.0, 5.4, 5.4, 5.4]}
    for s_ in ("S3", "S4", "S5", "S6", "S7"):
        v[s_] = {"r1": base[s_][:3] + [None] * 3, "r2": base[s_][:3] + [None] * 3}
    d, _ = cls(v, limit=30.0)
    check("Z32e buckets with fewer than min_bucket_units units are not assessed: a unit that only looks odd where 3 units were measured is NOT an outlier", d == {}, d)
    # scenario drives classification
    r_loose = C.classify(frame, {"spec_hi": -30.0, "uncertainty": "stored"}, min_units=A.MIN_UNITS)
    check("Z33 the scenario drives the classification: with a spec nobody breaches (-30 dBc) there is nothing to re-run or remove (only the passing-outlier flag remains)",
          r_loose["counts"]["rerun"] == 0 and r_loose["counts"]["remove"] == 0 and all(d["evidence"]["flag"] == "outlier" for d in r_loose["decisions"]) and r_loose["decisions"])
    check("Z34 the classifier is deterministic", C.classify(frame, DS, min_units=A.MIN_UNITS)["decisions"] == res["decisions"])

    # ---- Z35.. merge rules
    def dec(s, b, action, **kw):
        d = {"serial": s, "slice": {"Band": b}, "action": action, "reason": "r", "evidence": {}, "source": "recommended", "approved": False, "by": "", "when": ""}
        d.update(kw)
        return d
    old = {"decisions": [dec("A", "Low", "remove", approved=True, by="dm", when="t"), dec("B", "Low", "rerun"), dec("C", "Low", "keep"),
                         dec("D", "Low", "remove", source="manual"), dec("E", "Low", "remove", approved=True, by="dm")]}
    fresh = [dec("A", "Low", "rerun"), dec("B", "Low", "remove"), dec("F", "Low", "rerun"), dec("D", "Low", "rerun")]
    merged, rep = R.merge_decisions(old, fresh)
    m = {d["serial"]: d for d in merged["decisions"]}
    check("Z35 an APPROVED row survives a changed recommendation untouched, and the change is reported",
          m["A"]["action"] == "remove" and m["A"]["approved"] and m["A"]["by"] == "dm" and rep["changed"][0]["serial"] in ("A", "D"), rep)
    check("Z36 an unapproved recommended row is refreshed; one no longer recommended is dropped; a new one is added unapproved",
          m["B"]["action"] == "remove" and "C" not in m and m["F"]["approved"] is False and (rep["refreshed"], rep["dropped"], rep["added"]) == (1, 1, 1), rep)
    check("Z37 a MANUAL row is never replaced; an approved recommendation that is no longer made is reported stale (and kept)",
          m["D"]["action"] == "remove" and m["D"]["source"] == "manual" and "E" in m and [s["serial"] for s in rep["stale"]] == ["E"] and rep["preserved"] == 3, rep)
    check("Z38 merging into nothing = the fresh recommendations", R.merge_decisions(None, fresh)[0]["decisions"] == fresh)

    # ---- Z39.. the job-level flow and the file
    out = R.recommend_job(cfg)
    dfile = Path(cfg["decisions_file"])
    check("Z39 recommend_job writes a valid decisions.json with the datasheet scenario and the same recommendations",
          out["problems"] == [] and out["written"] == str(dfile) and out["scenario"] == "datasheet" and dfile.exists()
          and validate_decisions(json.loads(dfile.read_text())) == [] and len(json.loads(dfile.read_text())["decisions"]) == len(res["decisions"]), out["problems"])
    doc = json.loads(dfile.read_text())
    target = [d for d in doc["decisions"] if d["serial"] == "US003" and d["slice"] == {"Band": "Mid", "Mode": "1"}][0]
    target["approved"], target["by"], target["when"] = True, "dm", "2026-12-02"
    manual = {"serial": "US011", "slice": {"Band": "Low", "Mode": "1"}, "action": "rerun", "reason": "looked odd on the bench", "evidence": {}, "source": "manual",
              "approved": False, "by": "", "when": ""}
    doc["decisions"].append(manual)
    dfile.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    out2 = R.recommend_job(cfg)
    after = json.loads(dfile.read_text())
    found = [d for d in after["decisions"] if d["serial"] == "US003" and d["slice"] == {"Band": "Mid", "Mode": "1"}][0]
    check("Z40 re-running the recommendations keeps a person's approval and manual rows, and adds nothing twice",
          found["approved"] and found["by"] == "dm" and any(d["serial"] == "US011" and d["source"] == "manual" for d in after["decisions"])
          and len(after["decisions"]) == len(doc["decisions"]) and out2["merge"]["added"] == 0, out2["merge"])
    before = dfile.read_text()
    dfile.write_text('{"decisions": "oops"}', encoding="utf-8")
    out3 = R.recommend_job(cfg)
    check("Z41 an invalid existing decisions file is NOT overwritten: error returned, file unchanged",
          any(p.startswith("error:") for p in out3["problems"]) and dfile.read_text() == '{"decisions": "oops"}' and out3["written"] is None, out3["problems"])
    dfile.write_text(before, encoding="utf-8")
    check("Z42 write_decisions refuses an invalid document and leaves no temp file behind",
          R.write_decisions(tmp / "x.json", {"decisions": [{"serial": "A", "action": "explode"}]}) != [] and not (tmp / "x.json").exists() and not list(tmp.glob("*.tmp")))
    out4 = R.recommend_job(cfg, scenario_name="nope", write=False)
    check("Z43 an unknown scenario name is an error, not a silent fallback", any("nope" in p for p in out4["problems"]) and out4["classification"] is None)
    out5 = R.recommend_job(cfg, write=False)
    check("Z44 write=False classifies and merges but touches nothing on disk", out5["written"] is None and dfile.read_text() == before)
    sc = json.loads(Path(cfg["scenarios_file"]).read_text())
    sc["scenarios"]["loose"] = {"spec_hi": -30.0, "uncertainty": "stored"}
    Path(cfg["scenarios_file"]).write_text(json.dumps(sc), encoding="utf-8")
    check("Z45 a named scenario is the one classified (loose -> no re-runs / removals)",
          R.recommend_job(cfg, scenario_name="loose", write=False)["classification"]["counts"]["rerun"] == 0)

    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
