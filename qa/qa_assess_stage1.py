r"""qa_assess_stage1.py -- v4.0 stage 1: slice index + yield engine (docs/V4_PLAN.md section 4, items 1, 2, 4).

Oracles are independent of the code under test: (a) the fixture's expected yields are stated BY CONSTRUCTION
(assess_fixtures.make_truth), (b) a brute-force row loop written here from the RAW generated rows (no pandas, no padb
loader, no padb_limits) re-derives every scenario's effective limit and every pass/fail, (c) Clopper-Pearson is
re-derived by bisection on the exact binomial sum (math.comb; no scipy). Teeth: see mutation list in the CHANGELOG.

Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import math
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


# ---- independent oracles -------------------------------------------------------------------------------
EDGES = [("Low", 100.0, 300.0), ("Mid", 300.0, 600.0), ("High", 600.0, 1000.0), ("Top", 1000.0, 1200.0)]


def band_of(x):
    for i, (n, lo, hi) in enumerate(EDGES):
        if lo <= x < hi or (i == len(EDGES) - 1 and x == hi):
            return n


def mode_of(group):
    return group.split("Mode:")[1].split()[0]


def oracle(rows, eff, min_units=6, removed=()):
    """rows: raw fixture rows. eff(row) -> effective upper limit (or None). Returns {(band, mode): dict}.
    removed: [(serial, {"Band":..} / {"Mode":..})] applied on the unit x slice."""
    units = defaultdict(lambda: defaultdict(lambda: [0, 0]))        # slice -> serial -> [pts, fails]
    for r in rows:
        lim = eff(r)
        if lim is None:
            continue
        key = (band_of(r["Frequency (MHz)"]), mode_of(r["Group"]))
        u = units[key][r["Serial Number"]]
        u[0] += 1
        if r["Spur (dBc)"] > lim:
            u[1] += 1
    out = {}
    for key, per in units.items():
        def gone(ser):
            for rs, sl in removed:
                if rs == ser and all({"Band": key[0], "Mode": key[1]}[k] == v for k, v in sl.items()):
                    return True
            return False
        coll = {s: v for s, v in per.items()}
        clean = {s: v for s, v in per.items() if not gone(s)}

        def tl(d):
            n = len(d)
            k = sum(1 for v in d.values() if v[1] == 0)
            pts = sum(v[0] for v in d.values())
            pf = sum(v[1] for v in d.values())
            return {"units": n, "pass": k, "fail_units": sorted(s for s, v in d.items() if v[1]),
                    "yield": (k / n) if n else float("nan"), "pts": pts, "pfail": pf}
        out[key] = {"coll": tl(coll), "clean": tl(clean)}
    return out


def binom_cdf(k, n, p):
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, k + 1))


def cp_oracle(k, n, conf):
    a = (1 - conf) / 2

    def bis(f, lo, hi):
        for _ in range(200):
            mid = (lo + hi) / 2
            if f(mid):
                hi = mid
            else:
                lo = mid
        return (lo + hi) / 2
    # lower p: P(X >= k | p) = a   (increasing in p)
    lo = 0.0 if k == 0 else bis(lambda p: (1 - binom_cdf(k - 1, n, p)) >= a, 0.0, 1.0)
    # upper p: P(X <= k | p) = a   (decreasing in p)
    hi = 1.0 if k == n else bis(lambda p: binom_cdf(k, n, p) <= a, 0.0, 1.0)
    return lo, hi


def main():
    import assess_fixtures as A
    from padb_assess import engine as E
    from padb_assess.job import load_assess_job
    from padb_assess.stats import clopper_pearson

    tmp = Path(tempfile.mkdtemp(prefix="assess1_"))
    plain = A.write_all(tmp / "plain")
    unc = A.write_all(tmp / "unc", with_unc=True)
    rows_plain = A.make_rows()
    rows_unc = A.make_rows(with_unc=True)
    truth = A.make_truth()

    def frame(paths, slice_by=None):
        cfg, pr = load_assess_job(paths["job"])
        if slice_by:
            cfg["slice_by"] = slice_by
        fr, pr2 = E.load_frame(cfg)
        assert fr is not None, (pr, pr2)
        return fr

    fp, fu = frame(plain), frame(unc)
    DS = {"uncertainty": "stored"}
    r0 = E.evaluate(fp, DS, min_units=A.MIN_UNITS)

    def keyed(res):
        return {(s["slice"]["Band"], s["slice"]["Mode"]): s for s in res["slices"]}
    k0 = keyed(r0)

    # ---- Y1 against the by-construction truth
    check("Y1 slice dimensions are Band x Mode (run / verdict / serial keys are not slices)", r0["slice_dims"] == ["Band", "Mode"], r0["slice_dims"])
    check("Y2 8 slices, ordered band then mode", [(s["slice"]["Band"], s["slice"]["Mode"]) for s in r0["slices"]]
          == [(b, m) for b in ("Low", "Mid", "High", "Top") for m in ("1", "2")])
    ok_n = all(k0[k]["collected"]["units"] == truth["n_units"][k] for k in truth["n_units"])
    check("Y3 units per slice == by-construction", ok_n)
    ok_f = all(k0[k]["collected"]["fail_units"] == truth["fail_units"][k] for k in truth["fail_units"])
    check("Y4 failing units per slice == by-construction", ok_f,
          [(k, k0[k]["collected"]["fail_units"], truth["fail_units"][k]) for k in truth["fail_units"] if k0[k]["collected"]["fail_units"] != truth["fail_units"][k]])
    ok_y = all(abs(k0[k]["collected"]["unit_yield"] - truth["unit_yield"][k]) < 1e-12 for k in truth["unit_yield"])
    check("Y5 unit yield per slice == by-construction", ok_y)
    check("Y6 inconclusive slices == by-construction (only the Top band, 3 units)",
          sorted(k for k, s in k0.items() if s["inconclusive"]) == truth["inconclusive"], [k for k, s in k0.items() if s["inconclusive"]])
    check("Y7 an inconclusive slice carries the reason with the unit count", "3 scored unit" in k0[("Top", "1")]["reason"], k0[("Top", "1")]["reason"])
    check("Y8 min_units is honoured (raise it -> a 12-unit slice becomes inconclusive; lower it -> Top is conclusive)",
          E.evaluate(fp, DS, min_units=13)["slices"][0]["inconclusive"] and not keyed(E.evaluate(fp, DS, min_units=3))[("Top", "1")]["inconclusive"])

    # ---- Y9 brute-force row-loop oracle (units, points, fail units)
    orc = oracle(rows_plain, lambda r: r["Upper Limit (<=)"])
    bad = []
    for k, o in orc.items():
        c = k0[k]["collected"]
        if (c["units"], c["fail_units"], c["points"], c["points_fail"]) != (o["coll"]["units"], o["coll"]["fail_units"], o["coll"]["pts"], o["coll"]["pfail"]):
            bad.append(k)
        if abs(c["point_yield"] - (1 - o["coll"]["pfail"] / o["coll"]["pts"])) > 1e-12:
            bad.append(("py", k))
    check("Y9 units / failing units / points / point yield == brute-force recount of the raw rows (all 8 slices)", not bad, bad)
    check("Y10 unit yield is NOT point yield (the two denominators differ in this data)",
          any(abs(s["collected"]["unit_yield"] - s["collected"]["point_yield"]) > 0.05 for s in r0["slices"]))

    # ---- Y11 Clopper-Pearson
    worst = 0.0
    for conf in (0.80, 0.90, 0.95):
        for n in (1, 3, 6, 12, 22, 40):
            for k in sorted({0, 1, n // 2, n - 1, n}):
                if k < 0 or k > n:
                    continue
                lo, hi = clopper_pearson(k, n, conf)
                olo, ohi = cp_oracle(k, n, conf)
                worst = max(worst, abs(lo - olo), abs(hi - ohi))
    check("Y11 Clopper-Pearson == exact binomial bisection oracle (3 confidences x 6 n x k incl. 0 and n)", worst < 1e-9, worst)
    lo, hi = clopper_pearson(0, 22, 0.90)
    check("Y12 0 of 22 passing -> lower bound 0; 22 of 22 -> upper bound 1 and lower = 0.1^(1/22)... style closed form",
          lo == 0.0 and clopper_pearson(22, 22, 0.90)[1] == 1.0
          and abs(clopper_pearson(22, 22, 0.90)[0] - 0.05 ** (1 / 22)) < 1e-9, (lo, clopper_pearson(22, 22, 0.90)))
    nanci = clopper_pearson(0, 0)
    check("Y13 n = 0 gives NaN, never an exception or 0/1", math.isnan(nanci[0]) and math.isnan(nanci[1]))
    try:
        clopper_pearson(5, 3)
        e1 = False
    except ValueError:
        e1 = True
    try:
        clopper_pearson(1, 3, 1.5)
        e2 = False
    except ValueError:
        e2 = True
    check("Y14 k > n and confidence outside (0,1) are rejected", e1 and e2)
    c = k0[("Mid", "1")]["collected"]
    olo, ohi = cp_oracle(c["units"] - c["units_fail"], c["units"], 0.90)
    check("Y15 the slice's CI is the oracle's for ITS (passes, units)", abs(c["ci"][0] - olo) < 1e-9 and abs(c["ci"][1] - ohi) < 1e-9, (c["ci"], olo, ohi))
    check("Y16 confidence is a real input (0.99 interval is wider than 0.80)",
          (lambda a, b: (b["ci"][1] - b["ci"][0]) > (a["ci"][1] - a["ci"][0]))(
              keyed(E.evaluate(fp, DS, confidence=0.80))[("Mid", "1")]["collected"], keyed(E.evaluate(fp, DS, confidence=0.99))[("Mid", "1")]["collected"]))

    # ---- Y17.. runs and unit rules
    us2 = [u for u in r0["units"] if u["serial"] == "US002" and u["slice"] == {"Band": "Low", "Mode": "1"}][0]
    runs = us2["runs"]
    check("Y17 a unit failing in one run only FAILS the slice and the per-run split is kept",
          (not us2["passed"]) and sorted(runs) == sorted(A.RUNS) and runs[A.RUNS[0]]["fails"] == 7 and runs[A.RUNS[1]]["fails"] == 0, runs)
    us6 = [u for u in r0["units"] if u["serial"] == "US006"]
    check("Y18 a statistical outlier that passes (US006) is a PASS everywhere (no failure by being unusual)", us6 and all(u["passed"] for u in us6))
    us1 = [u for u in r0["units"] if u["serial"] == "US001" and u["slice"] == {"Band": "Mid", "Mode": "1"}][0]
    check("Y19 max_exceed records how far past the limit the unit got (US001 sits 3 dB past)", abs(us1["max_exceed"] - 3.0) < 1e-9, us1["max_exceed"])

    # ---- Y20.. scenarios + uncertainty modes on the fixture that stores spec + uncertainty
    def ev(fr, sc, **kw):
        return keyed(E.evaluate(fr, sc, min_units=A.MIN_UNITS, **kw))

    def same(res, orc, side="coll"):
        bad = []
        for k, o in orc.items():
            c = res[k]["collected" if side == "coll" else "cleaned"]
            if (c["units"], c["fail_units"], c["points"], c["points_fail"]) != (o[side]["units"], o[side]["fail_units"], o[side]["pts"], o[side]["pfail"]):
                bad.append(k)
        return bad
    k_stored = ev(fu, DS)
    check("Y20 stored uncertainty, no spec override == the data's own limit (limit-first): identical to the no-uncertainty file",
          all(k_stored[k]["collected"] == k0[k]["collected"] for k in k0))
    check("Y21 ... and that equals the brute-force Upper Limit judgement", same(k_stored, oracle(rows_unc, lambda r: r["Upper Limit (<=)"])) == [])
    T = 0.7
    check("Y22 total uncertainty typed: limit = spec - total (spec = limit + stored), oracle",
          same(ev(fu, {"uncertainty": {"mode": "total", "value": T}}), oracle(rows_unc, lambda r: r["Upper Spec (<=)"] - T)) == [])
    check("Y23 total = 0 -> the limit becomes the SPEC, oracle (this fixture's failures are all >= 3 dB past the limit, so none flips)",
          same(ev(fu, {"uncertainty": {"mode": "total", "value": 0.0}}), oracle(rows_unc, lambda r: r["Upper Spec (<=)"])) == [])
    tight = ev(fu, {"uncertainty": {"mode": "total", "value": 7.0}})
    check("Y23b a much larger typed uncertainty (7 dB) tightens the limit: oracle, and MORE units fail than under the stored value",
          same(tight, oracle(rows_unc, lambda r: r["Upper Spec (<=)"] - 7.0)) == []
          and sum(len(s["collected"]["fail_units"]) for s in tight.values()) > sum(len(s["collected"]["fail_units"]) for s in k_stored.values()))
    split = {"uncertainty": {"mode": "split", "mu": 0.4, "denv": 0.25, "gb": 0.05}}
    check("Y24 split M.U./DEnv/G.B. == total of the same sum (0.7), judged by the oracle",
          ev(fu, split) == ev(fu, {"uncertainty": {"mode": "total", "value": 0.7}}) and same(ev(fu, split), oracle(rows_unc, lambda r: r["Upper Spec (<=)"] - 0.7)) == [])
    check("Y25 typing the stored value back in as 'total' reproduces 'stored' where the stored value is uniform (Low band: 1.0)",
          ev(fu, {"uncertainty": {"mode": "total", "value": 1.0}})[("Low", "1")]["collected"] == k_stored[("Low", "1")]["collected"])
    S = -52.0
    check("Y26 a proposed spec replaces the datasheet spec everywhere; stored uncertainty is taken off it, oracle",
          same(ev(fu, {"spec_hi": S, "uncertainty": "stored"}), oracle(rows_unc, lambda r: S - r["Upper Uncertainty (dB)"])) == [])
    rng = [{"lo": 300.0, "hi": 600.0, "upper": -58.0}]
    check("Y27 a range replaces the spec only inside lo<=x<=hi (Mid), data's elsewhere, oracle",
          same(ev(fu, {"ranges": rng, "uncertainty": "stored"}),
               oracle(rows_unc, lambda r: (-58.0 - r["Upper Uncertainty (dB)"]) if 300.0 <= r["Frequency (MHz)"] <= 600.0 else r["Upper Limit (<=)"])) == [])
    rng2 = [{"lo": 300.0, "hi": 600.0, "upper": -58.0}, {"lo": 570.0, "hi": 570.0, "upper": -40.0}]
    check("Y28 later range wins on overlap (570 MHz point judged against -40), edges inclusive, oracle",
          same(ev(fu, {"ranges": rng2, "uncertainty": "stored"}),
               oracle(rows_unc, lambda r: ((-40.0 if r["Frequency (MHz)"] == 570.0 else -58.0) - r["Upper Uncertainty (dB)"]) if 300.0 <= r["Frequency (MHz)"] <= 600.0 else r["Upper Limit (<=)"])) == [])
    try:
        E.evaluate(fu, {"ranges": [{"lo": 5, "hi": 1, "upper": 1}]})
        e = False
    except ValueError:
        e = True
    check("Y29 an invalid range is refused (ValueError), not silently ignored", e)
    res_basis = E.evaluate(fu, split)["basis"]
    check("Y30 the basis text names a typed uncertainty as an assumption; stored says stored",
          "assumption" in res_basis and "0.7" in res_basis and "as stored" in E.evaluate(fu, DS)["basis"], res_basis)
    # equality is a pass; missing sides never fail
    from padb_assess.engine import frame_from_df
    import pandas as pd
    n = 8
    df = pd.DataFrame({"Frequency_MHz": [1.0] * n, "Value": [5.0, 5.0, 4.0, 6.0, 5.0, 5.0, 3.0, 5.0], "Serial": ["A", "B", "C", "D", "E", "F", "G", "H"],
                       "Station": [""] * n, "Group": ["Mode: 1"] * n, "Upper_Limit": [5.0] * n, "Lower_Limit": [float("nan")] * n,
                       "Spec_Hi": [float("nan")] * n, "Spec_Lo": [float("nan")] * n, "Unc_Hi": [float("nan")] * n, "Unc_Lo": [float("nan")] * n,
                       "Temperature": ["Room"] * n})
    ft = frame_from_df(df, "Frequency (MHz)", "MHz")
    rt = E.evaluate(ft, DS, min_units=1)
    check("Y31 a value equal to the limit PASSES (strict >), only D fails", rt["slices"][0]["collected"]["fail_units"] == ["D"], rt["slices"])
    df2 = df.copy()
    df2["Upper_Limit"] = float("nan")
    df2["Lower_Limit"] = 4.0
    rt2 = E.evaluate(frame_from_df(df2, "Frequency (MHz)", "MHz"), DS, min_units=1)
    check("Y32 lower-limit-only data: only values BELOW fail (G), the missing upper side never fails", rt2["slices"][0]["collected"]["fail_units"] == ["G"])
    df3 = df.copy()
    df3["Upper_Limit"] = float("nan")
    rt3 = E.evaluate(frame_from_df(df3, "Frequency (MHz)", "MHz"), DS, min_units=1)
    check("Y33 data with no limit at all is NOT scored (no slices, no yield invented)", rt3["slices"] == [] and rt3["totals"]["unit_slice_pairs"] == 0, rt3["totals"])
    rt4 = E.evaluate(frame_from_df(df3, "Frequency (MHz)", "MHz"), {"spec_hi": 4.5}, min_units=1)
    check("Y34 ... until a scenario supplies one (spec 4.5: A,B,D,E,F,H fail)", rt4["slices"][0]["collected"]["fail_units"] == ["A", "B", "D", "E", "F", "H"], rt4["slices"])

    # limit-first with an inconsistent spec/uncertainty/limit triple (real data: per-unit limits are noisy), and the LOWER side
    nan = float("nan")
    dfl = pd.DataFrame({"Frequency_MHz": [1.0] * 3, "Value": [9.0, 9.6, 8.0], "Serial": ["A", "B", "C"], "Station": [""] * 3,
                        "Group": ["Mode: 1"] * 3, "Upper_Limit": [8.5] * 3, "Lower_Limit": [nan] * 3, "Spec_Hi": [10.0] * 3,
                        "Spec_Lo": [nan] * 3, "Unc_Hi": [1.0] * 3, "Unc_Lo": [nan] * 3, "Temperature": ["Room"] * 3})
    fl = frame_from_df(dfl, "Frequency (MHz)", "MHz")
    check("Y34b limit-first: stored uncertainty judges against the DATA's limit (8.5), not spec-uncertainty (9.0): A and B fail",
          E.evaluate(fl, DS, min_units=1)["slices"][0]["collected"]["fail_units"] == ["A", "B"])
    check("Y34c ... a typed total replaces that: spec 10 - 1.0 = 9.0 -> only B fails",
          E.evaluate(fl, {"uncertainty": {"mode": "total", "value": 1.0}}, min_units=1)["slices"][0]["collected"]["fail_units"] == ["B"])
    dfo = pd.DataFrame({"Frequency_MHz": [1.0] * 3, "Value": [4.6, 4.2, 5.0], "Serial": ["A", "B", "C"], "Station": [""] * 3,
                        "Group": ["Mode: 1"] * 3, "Upper_Limit": [nan] * 3, "Lower_Limit": [4.5] * 3, "Spec_Hi": [nan] * 3,
                        "Spec_Lo": [4.0] * 3, "Unc_Hi": [nan] * 3, "Unc_Lo": [0.5] * 3, "Temperature": ["Room"] * 3})
    fo = frame_from_df(dfo, "Frequency (MHz)", "MHz")

    def lo_fail(sc):
        return E.evaluate(fo, sc, min_units=1)["slices"][0]["collected"]["fail_units"]
    check("Y34d lower side: stored -> data limit 4.5 (B fails); total 0 -> spec 4.0 (none); total 1.0 -> 5.0 (A, B; 5.0 passes); spec_lo 4.8 + stored 0.5 -> 5.3 (all)",
          lo_fail(DS) == ["B"] and lo_fail({"uncertainty": {"mode": "total", "value": 0.0}}) == []
          and lo_fail({"uncertainty": {"mode": "total", "value": 1.0}}) == ["A", "B"]
          and lo_fail({"spec_lo": 4.8}) == ["A", "B", "C"], [lo_fail(DS), lo_fail({"spec_lo": 4.8})])

    # ---- Y35.. removals (unit x slice)
    rem = [("US004", {"Band": "High"})]
    rr = keyed(E.evaluate(fp, DS, removed=rem, min_units=A.MIN_UNITS))
    orr = oracle(rows_plain, lambda r: r["Upper Limit (<=)"], removed=rem)
    check("Y35 a Band-only removal drops the unit from BOTH modes of that band only, cleaned == oracle", same(rr, orr, "clean") == [])
    check("Y36 as-collected numbers are untouched by a removal", all(rr[k]["collected"] == k0[k]["collected"] for k in k0))
    check("Y37 other bands are unchanged (cleaned == collected there)", all(rr[k]["cleaned"] == rr[k]["collected"] for k in rr if k[0] != "High"))
    hi1 = rr[("High", "1")]
    check("Y38 High mode 1: units 12 -> 11, failing units lose US004, yield 8/12 -> 8/11",
          hi1["cleaned"]["units"] == 11 and "US004" not in hi1["cleaned"]["fail_units"] and abs(hi1["cleaned"]["unit_yield"] - 8 / 11) < 1e-12
          and hi1["n_removed"] == 1, hi1["cleaned"])
    rem2 = [("US005", {"Mode": "2"})]
    r2 = keyed(E.evaluate(fp, DS, removed=rem2, min_units=A.MIN_UNITS))
    check("Y39 a Mode-only removal hits Mode 2 in EVERY band and no Mode 1 slice (US005 'Mode 2 only' case)",
          same(r2, oracle(rows_plain, lambda r: r["Upper Limit (<=)"], removed=rem2), "clean") == []
          and all(r2[(b, "1")]["n_removed"] == 0 for b in ("Low", "Mid", "High", "Top")) and all(r2[(b, "2")]["n_removed"] == 1 for b in ("Low", "Mid", "High"))
          and r2[("Top", "2")]["n_removed"] == 0)    # US005 was never measured in the Top band
    rem3 = [("US003", {})]
    r3 = E.evaluate(fp, DS, removed=rem3, min_units=A.MIN_UNITS)
    check("Y40 an empty slice means every slice the unit is in (US003 everywhere); 8 unit-slice rows removed", r3["totals"]["removed"] == 8, r3["totals"])
    top = keyed(r3)[("Top", "1")]
    check("Y41 removals shrink n and can make a slice inconclusive (Top: 3 -> 2 units); the shrunken n is what is reported",
          top["cleaned"]["units"] == 2 and top["collected"]["units"] == 3 and top["inconclusive"])
    r4 = E.evaluate(fp, DS, removed=[("US004", {"Band": "Top"}), ("US999", {}), ("US003", {"Nope": "x"})], min_units=A.MIN_UNITS)
    check("Y42 removals that match nothing (unit not in that slice, unknown serial, unknown dimension) are REPORTED, never silently dropped",
          len(r4["unknown_removals"]) == 3 and r4["totals"]["removed"] == 0, r4["unknown_removals"])
    both = keyed(E.evaluate(fp, DS, removed=[("US004", {"Band": "High"}), ("US004", {"Band": "High", "Mode": "1"})], min_units=A.MIN_UNITS))
    check("Y43 two removals covering the same unit-slice count it once", both[("High", "1")]["n_removed"] == 1)

    # ---- Y44.. slice_by, sources, determinism
    fb = frame(plain, ["Band"])
    rb = E.evaluate(fb, DS, min_units=A.MIN_UNITS)
    ob = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for r in rows_plain:
        u = ob[band_of(r["Frequency (MHz)"])][r["Serial Number"]]
        u[0] += 1
        u[1] += r["Spur (dBc)"] > r["Upper Limit (<=)"]
    okb = all(abs(s["collected"]["unit_yield"] - sum(1 for v in ob[s["slice"]["Band"]].values() if not v[1]) / len(ob[s["slice"]["Band"]])) < 1e-12 for s in rb["slices"])
    check("Y44 slice_by ['Band'] pools the two modes: 4 slices and a unit fails a band if it fails in EITHER mode (oracle)", len(rb["slices"]) == 4 and okb)
    fx = frame(plain, ["Band", "Bogus"])
    check("Y45 an unknown slice_by dimension is noted, not silently dropped and not an exception",
          fx.slice_dims == ["Band"] and any("Bogus" in n for n in fx.notes), fx.notes)
    cfg, _ = load_assess_job(plain["job"])
    cfg_csv = dict(cfg)
    cfg_csv.pop("parquet_path")
    cfg_csv["csv_path"] = str(plain["csv"])
    fc, _ = E.load_frame(cfg_csv)
    a, b = E.evaluate(fc, DS)["slices"], r0["slices"]
    check("Y46 csv_path and parquet_path give identical results", [s["collected"] for s in a] == [s["collected"] for s in b])
    check("Y47 the engine is deterministic (two runs identical)", E.evaluate(fp, DS)["slices"] == E.evaluate(fp, DS)["slices"])
    cfg_bad = dict(cfg)
    cfg_bad["parquet_path"] = str(tmp / "nope.parquet")
    fr_bad, pr_bad = E.load_frame(cfg_bad)
    check("Y48 a missing data file is an error problem, not an exception", fr_bad is None and any(p.startswith("error:") for p in pr_bad), pr_bad)
    cfg_cmp = dict(cfg)
    cfg_cmp.pop("parquet_path")
    cfg_cmp["compare_csv"] = {"a": "x.csv"}
    check("Y49 compare_csv is declined with a clear error (not silently treated as empty)", any("compare_csv" in p for p in E.load_frame(cfg_cmp)[1]))
    # no band file -> no Band dimension
    nb = tmp / "noband"
    A.write_all(nb)
    (nb / "bands.json").unlink()
    cfg_nb, _ = load_assess_job(nb / "assess_fixture_assess_job.json")
    fnb, _ = E.load_frame(cfg_nb)
    check("Y50 with no band file the slices are conditions only and the loader says so", fnb.slice_dims == ["Mode"] and any("no band file" in n for n in fnb.notes), (fnb.slice_dims, fnb.notes))
    # the Band dimension honours the edge rule: 300.0 belongs to Mid, 1200.0 (top edge) to Top
    xs = fp.rows[["x", "band"]].drop_duplicates()
    check("Y51 band edge rule: x=300 (shared edge) is Mid, not Low; the top band keeps its upper edge",
          set(xs[xs.x == 300.0].band) == {"Mid"} and all(band_of(x) == b for x, b in zip(xs.x, xs.band)))

    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
