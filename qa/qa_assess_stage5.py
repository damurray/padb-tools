r"""qa_assess_stage5.py -- v4.0 stage 5: sample-size expansion (docs/V4_PLAN.md section 6), engine + report panel.

Layers, each against something the code under test did not produce:
  * closed-form answers vs EXACT-integer oracles (fractions / math.comb): zero-failure n, the binomial form, the yield projection;
  * the tolerance factor vs published tables, vs a Monte-Carlo coverage simulation, and vs stat_summary's own embedded k table;
  * the margin form and the bootstrap vs direct simulation of a known population (coverage / sampling-distribution checks), each
    with a deliberately wrong version that must FAIL;
  * plan() on hand-built unit tables whose answers are known by construction;
  * the page's JavaScript vs padb_assess.samplesize.plan in a real browser (bootstrap included: same generator, same bits).
Honest-exits 3 when no browser is available. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
import math
import statistics
import sys
import tempfile
from fractions import Fraction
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
        print("  FAIL  %s -- %s" % (desc, str(detail)[:400]))


def close(a, b, tol=1e-9):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def main():
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = pw.chromium.launch()
    except Exception as exc:
        print("  SKIP (browser tier): %s" % exc)
        print("PASS=0 FAIL=0")
        return 3
    import numpy as np
    import assess_fixtures as A
    from padb_assess import engine as E
    from padb_assess import samplesize as SS
    from padb_assess.job import load_assess_job
    from padb_assess.report import build_report
    from padb_assess.stats import clopper_pearson

    # ------------------------------------------------------------------ closed forms vs exact oracles
    def frac(x):
        return Fraction(str(x))

    def oracle_zero(C, R):
        n = 1
        while frac(R) ** n > 1 - frac(C):
            n += 1
        return n
    grid = [(0.90, 0.90), (0.95, 0.95), (0.90, 0.95), (0.95, 0.90), (0.80, 0.70), (0.99, 0.90)]
    check("Z1 zero-failure n == the exact fraction search for 6 (confidence, reliability) pairs; 22 for 0.90/0.90, 29 for 0.95/0.90, 45 for 0.90/0.95, 59 for 0.95/0.95",
          all(SS.n_zero_fail(c, r) == oracle_zero(c, r) for c, r in grid) and [SS.n_zero_fail(*x) for x in ((.9, .9), (.95, .9), (.9, .95), (.95, .95))] == [22, 29, 45, 59],
          [(c, r, SS.n_zero_fail(c, r), oracle_zero(c, r)) for c, r in grid])

    def oracle_binom(f, n0, C, target):
        p = 1 - frac(target)
        lim = 1 - frac(C)
        n = max(n0, f, 1)
        while n <= 1500:
            cdf = sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(f + 1))
            if cdf <= lim:
                return n
            n += 1
        return None
    bad = []
    for C, T in ((0.90, 0.90), (0.95, 0.90), (0.90, 0.95), (0.80, 0.80)):
        for f in range(0, 7):
            for n0 in (1, 5, 12, 30, 80):
                if n0 < f:
                    continue
                a, b = SS.n_binomial(f, n0, C, T), oracle_binom(f, n0, C, T)
                if a != b:
                    bad.append((C, T, f, n0, a, b))
    check("Z2 binomial form == the exact-fraction search (4 claims x f 0..6 x n 1..80 = %d cases): smallest total n with cdf(f; n, 1 - target) <= 1 - confidence" % (4 * 7 * 5 - 4 * 7 * 0), not bad, bad[:3])
    check("Z3 binomial form: f = 0 gives the zero-failure n (22), 1 failure 38, 3 failures 65 at 0.90 / 0.90 (n0 = 12); already-met answers return n0", (SS.n_binomial(0, 12, .9, .9), SS.n_binomial(1, 12, .9, .9), SS.n_binomial(3, 12, .9, .9), SS.n_binomial(0, 40, .9, .9)) == (22, 38, 65, 40))
    check("Z4 a claim that needs more than %d units answers None, not a wrong number (target 0.9999999)" % SS.NMAX, SS.n_binomial(0, 10, 0.9, 0.9999999) is None and SS.n_binomial(2, 10, 0.9, 0.99999) is None)
    check("Z5 bad input is refused (confidence or target outside (0,1), f > n0)", all(_raises(lambda a=a: SS.n_binomial(*a)) for a in ((0, 5, 1.0, .9), (0, 5, .9, 1.0), (6, 5, .9, .9), (0, 5, .9, 0.0))))

    # ------------------------------------------------------------------ tolerance factor
    pub = {(10, .90, .95): 2.355, (20, .90, .95): 1.926, (30, .90, .95): 1.777, (10, .95, .95): 2.911, (20, .95, .95): 2.396, (30, .95, .95): 2.220}
    check("K1 k(n, P, C) == the published one-sided normal tolerance factors (6 table values, to 3 decimals)", all(abs(SS.k_factor(n, P, C) - v) < 0.0006 for (n, P, C), v in pub.items()), {k: round(SS.k_factor(*k), 4) for k in pub})
    rng = np.random.RandomState(7)

    def coverage(kfun, n=12, P=0.90, C=0.90, sims=40000):
        from scipy.stats import norm
        x = rng.normal(0.0, 1.0, size=(sims, n))
        m, s = x.mean(axis=1), x.std(axis=1, ddof=1)
        bound = m - kfun(n) * s                        # claim: at least P of the population lies above `bound`
        return float(np.mean(bound <= 0.0 - norm.ppf(P)))      # true P-content lower point of N(0,1)
    cov = coverage(lambda n: SS.k_factor(n, .9, .9))
    check("K2 Monte-Carlo: a tolerance bound mean - k*s covers the P-content point in %.3f of 40000 simulated samples (n=12, target 0.90): within 0.01 of the confidence" % cov, abs(cov - 0.90) < 0.01, cov)
    cov_bad = coverage(lambda n: SS.k_factor(n, .9, .9) * 0.7)
    check("K3 teeth: a factor 30%% too small is caught by the same simulation (coverage %.3f)" % cov_bad, abs(cov_bad - 0.90) > 0.03, cov_bad)
    kt = SS.k_table(.9, .9)
    check("K4 k_table is k_factor for n = 2..%d and is decreasing towards z(P)" % SS.KTAB_N, len(kt) == SS.KTAB_N - 1 and kt[0] == SS.k_factor(2, .9, .9) and kt[-1] == SS.k_factor(SS.KTAB_N, .9, .9) and all(a > b for a, b in zip(kt, kt[1:])) and kt[-1] > 1.2815, (kt[0], kt[-1]))

    # ------------------------------------------------------------------ margin form
    from scipy.stats import nct, norm

    def oracle_margin(mean, s, P, C):
        if mean < 0 or (s == 0 and mean <= 0):
            return ("unreachable", None)
        if s == 0:
            return ("reachable", 2)
        if mean / s <= norm.ppf(P):
            return ("unreachable", None)
        for n in range(2, SS.KTAB_N + 1):
            k = nct.ppf(C, n - 1, norm.ppf(P) * math.sqrt(n)) / math.sqrt(n)
            if mean - k * s >= 0:
                return ("reachable", n)
        return ("beyond", None)
    bad = []
    for mean, s in ((3.0, 1.0), (1.5, 1.0), (1.3, 1.0), (1.2816, 1.0), (1.0, 1.0), (0.0, 1.0), (-1.0, 1.0), (2.0, 0.0), (0.0, 0.0), (-2.0, 0.0), (5.0, 0.5), (1.4, 1.0), (1.29, 1.0)):
        r = SS.n_margin(mean, s, .9, .9)
        if (r["status"], r["n"]) != oracle_margin(mean, s, .9, .9):
            bad.append((mean, s, r, oracle_margin(mean, s, .9, .9)))
    check("M1 margin form == a direct search over k(n) with the sign rules, 13 (mean, s) cases incl. unreachable (mean/s <= z), s = 0, negative mean, 'beyond the table' ", not bad, bad[:2])
    r_ok = SS.n_margin(2.0, 1.0, .9, .9)
    kk = SS.k_factor(r_ok["n"], .9, .9)
    kk1 = SS.k_factor(r_ok["n"] - 1, .9, .9)
    check("M2 the answer is tight: at n the bound is on the passing side, at n-1 it is not (mean 2, s 1 -> n = %d)" % r_ok["n"], 2.0 - kk * 1.0 >= 0 and 2.0 - kk1 * 1.0 < 0, r_ok)
    check("M3 'not reachable at any n' really is: mean/s just under z(P) is unreachable while just over is reachable (beyond the table or not)", SS.n_margin(1.2815, 1.0, .9, .9)["status"] == "unreachable" and SS.n_margin(1.2816, 1.0, .9, .9)["status"] in ("beyond", "reachable"))

    # ------------------------------------------------------------------ generator + bootstrap
    rnd = SS.mulberry32(12345)
    u = [rnd() for _ in range(100000)]
    hist = np.histogram(u, bins=10, range=(0, 1))[0]
    chi = float(((hist - 10000.0) ** 2 / 10000.0).sum())
    check("G1 mulberry32 is uniform on [0,1): mean %.4f, chi-square over 10 bins %.1f (< 27.9 = 99.9%% point), all values in range" % (np.mean(u), chi), abs(np.mean(u) - 0.5) < 0.005 and chi < 27.9 and min(u) >= 0 and max(u) < 1)
    a, b = [SS.mulberry32(5)() for _ in range(2)], SS.mulberry32(6)()
    check("G2 a seed reproduces its stream and different seeds differ", a[0] == a[1] and a[0] != b)
    # bootstrap of the margin bound vs the TRUE sampling distribution of the bound at n' units (direct simulation of the population)
    pop_rng = np.random.RandomState(11)
    sample = list(pop_rng.normal(3.0, 1.0, size=300))
    kt90 = SS.k_table(.9, .9)
    nt = 20
    bs = SS.bootstrap_margin(sample, nt, kt90)
    sim = pop_rng.normal(3.0, 1.0, size=(100000, nt))
    truth_b = np.sort(sim.mean(axis=1) - kt90[nt - 2] * sim.std(axis=1, ddof=1))
    tq = {5: float(truth_b[int(0.05 * 100000)]), 50: float(truth_b[50000]), 95: float(truth_b[int(0.95 * 100000)])}
    check("G3 bootstrap of the margin bound at n'=20 from a 300-unit sample == the sampling distribution of that bound simulated directly from the population: 5/50/95%% within 0.12 (bootstrap %.2f/%.2f/%.2f, truth %.2f/%.2f/%.2f)" % (bs["p5"], bs["p50"], bs["p95"], tq[5], tq[50], tq[95]),
          abs(bs["p5"] - tq[5]) < 0.12 and abs(bs["p50"] - tq[50]) < 0.12 and abs(bs["p95"] - tq[95]) < 0.12, (bs, tq))
    true_pd = float(np.mean(truth_b >= 0))
    check("G4 its P(demonstrates) %.3f == the simulated one %.3f (within 0.06)" % (bs["p_demonstrate"], true_pd), abs(bs["p_demonstrate"] - true_pd) < 0.06)
    check("G5 teeth: a bootstrap that forgot to resample (always the same unit) is caught by G3's comparison", _fails_g3(SS, sample, kt90, tq, nt))

    # yield projection: exact pmf oracle
    def oracle_proj(kp, n, nt_):
        p = Fraction(kp, n)
        cdf = Fraction(0)
        out = {}
        want = {"p5": Fraction(5, 100), "p50": Fraction(50, 100), "p95": Fraction(95, 100)}
        for j in range(nt_ + 1):
            cdf += math.comb(nt_, j) * p ** j * (1 - p) ** (nt_ - j)
            for k, q in want.items():
                if k not in out and cdf >= q:
                    out[k] = j / nt_
        return out
    bad = []
    for kp, n, nt_ in ((9, 12, 30), (12, 12, 40), (0, 12, 30), (7, 12, 100), (35, 40, 60), (1, 3, 25)):
        got = SS.yield_projection(kp, n, nt_)
        if got != oracle_proj(kp, n, nt_):
            bad.append((kp, n, nt_, got, oracle_proj(kp, n, nt_)))
    check("P1 yield projection (binomial quantiles of K/n' with p = k/n) == the exact-fraction cdf search for 6 cases incl. p = 0 and p = 1", not bad, bad[:2])
    # coverage of the true yield by the projection interval at n' = n
    cr = np.random.RandomState(3)

    def proj_cov(lo_key, hi_key, p_true=0.80, n=40, sims=3000):
        hit = 0
        for _ in range(sims):
            kp = int(cr.binomial(n, p_true))
            pr = SS.yield_projection(kp, n, n)
            hit += pr[lo_key] <= p_true <= pr[hi_key]
        return hit / sims
    cv = proj_cov("p5", "p95")
    check("P2 coverage: the 5-95%% projection interval at n' = n covers the true unit yield in %.3f of 3000 simulated samples (nominal 0.90, discrete: 0.85..0.97)" % cv, 0.85 <= cv <= 0.97, cv)
    cv_bad = proj_cov("p50", "p50")
    check("P3 teeth: a zero-width interval (median only) covers %.3f and is rejected" % cv_bad, not (0.85 <= cv_bad <= 0.97), cv_bad)
    w = SS.what_if(9, 12, 3, 1, 0.90)
    lo, hi = clopper_pearson(12, 16, 0.90)
    check("W1 what-if +3 passing +1 failing to 9/12 -> 12/16 = 0.75 with the Clopper-Pearson interval of 12 of 16", w["units"] == 16 and w["pass"] == 12 and close(w["yield"], 0.75) and close(w["ci"][0], lo) and close(w["ci"][1], hi), w)

    # ------------------------------------------------------------------ plan() on hand-built tables
    def mk(slices):
        units, sl = [], []
        for key, specs in slices:
            sl.append({"key": key, "slice": {"S": key}})
            for serial, passed, margin, removed in specs:
                units.append({"key": key, "slice": {"S": key}, "serial": serial, "passed": passed, "margin": margin, "removed": removed})
        return {"min_units": 6, "slices": sl, "units": units}
    clean12 = [("U%02d" % i, True, 2.0 + 0.1 * (i % 5), False) for i in range(12)]
    one_fail = [("U%02d" % i, i != 0, (-1.0 if i == 0 else 3.0 + 0.1 * (i % 4)), False) for i in range(12)]
    three_fail = [("U%02d" % i, i > 2, (-1.0 if i <= 2 else 3.0), False) for i in range(12)]
    thin = [("U%02d" % i, True, 4.0, False) for i in range(5)]
    removed_some = [("U%02d" % i, True, 2.5, i < 4) for i in range(12)]
    res = mk([("clean", clean12), ("one", one_fail), ("three", three_fail), ("thin", thin), ("rm", removed_some)])
    pl = SS.plan(res)
    by = {r["key"]: r for r in pl["slices"]}
    check("L1 plan: a clean 12-unit slice needs 10 more for the zero-failure demonstration and 10 more by the binomial form (n = 22)", by["clean"]["zero_fail"] == {"n": 22, "applies": True, "more": 10} and by["clean"]["binomial"] == {"n": 22, "more": 10}, by["clean"])
    check("L2 one failing unit: the zero-failure form does not apply; the binomial form needs n = 38 (26 more); three failures n = 65 (53 more)",
          by["one"]["zero_fail"]["applies"] is False and by["one"]["binomial"] == {"n": 38, "more": 26} and by["three"]["binomial"] == {"n": 65, "more": 53}, (by["one"], by["three"]))
    check("L3 removed units shrink n: 12 collected, 4 removed -> n = 8 (shown beside n_collected 12) and the answers use 8", by["rm"]["n"] == 8 and by["rm"]["n_collected"] == 12 and by["rm"]["binomial"]["more"] == 22 - 8, by["rm"])
    check("L4 a 5-unit slice is flagged inconclusive but still answers", by["thin"]["inconclusive"] is True and by["thin"]["binomial"]["more"] == 17)
    ms = [u[2] for u in clean12]
    check("L5 margin form uses mean / sample sd of the cleaned units' margins (statistics.mean / stdev) and the oracle's n",
          close(by["clean"]["margin"]["mean"], statistics.mean(ms)) and close(by["clean"]["margin"]["s"], statistics.stdev(ms))
          and (by["clean"]["margin"]["status"], by["clean"]["margin"]["n"]) == oracle_margin(statistics.mean(ms), statistics.stdev(ms), .9, .9), by["clean"]["margin"])
    check("L6 a slice whose mean margin is below its spread is 'unreachable' (three failing units: mean %.2f)" % by["three"]["margin"]["mean"], by["three"]["margin"]["status"] == "unreachable")
    order = [r["key"] for r in sorted(pl["slices"], key=lambda r: r["priority"])]
    check("L7 priority: the slice needing the most units first (three 53 > one 26 > rm 14 > clean 10 > thin 17?) -- by 'more': three, one, thin(17), rm(14), clean(10)", order == ["three", "one", "thin", "rm", "clean"] and pl["limiting"] == "three", order)
    big = mk([("a", [("U%d" % i, True, 1.0, False) for i in range(12)]), ("b", [("U%d" % i, True, 1.0, False) for i in range(12)])])
    big["slices"][0]["slice"], big["slices"][1]["slice"] = {"S": "a"}, {"S": "b"}
    for u in big["units"]:
        if u["key"] == "b":
            u["passed"] = u["serial"] != "U0"
    plb = SS.plan(big)
    check("L8 ties on 'more' are broken by the wider interval (here the failing slice has more units needed, so it is first; both slices rank 1, 2)", sorted(r["priority"] for r in plb["slices"]) == [1, 2] and plb["limiting"] == "b")
    wi = SS.plan(res, add_pass=3, add_fail=1)
    check("L9 what-if applies to every slice: 'one' slice 11/12 -> 14/16", wi["slices"][1]["what_if"]["units"] == 16 and wi["slices"][1]["what_if"]["pass"] == 14)
    wl = SS.plan(res, like=("U00", 5))
    check("L10 'like serial U00': U00 fails in slice 'one' (+5 failing), passes elsewhere (+5 passing); a slice without it is untouched",
          wl["slices"][1]["what_if"]["pass"] == 11 and wl["slices"][1]["what_if"]["units"] == 17 and wl["slices"][0]["what_if"]["pass"] == 17, [s["what_if"] for s in wl["slices"]])
    pj = SS.plan(res, n_target=30)
    check("L11 projection to 30 units is attached to every slice; the margin bootstrap only where >= 2 units have a margin", all(r["projection"] and r["projection"]["n_target"] == 30 for r in pj["slices"]) and all(r["projection"]["margin"] for r in pj["slices"]))
    check("L12 bad claims are refused (confidence 1.0; target yield 0)", _raises(lambda: SS.plan(res, confidence=1.0)) and _raises(lambda: SS.plan(res, target_yield=0.0)))

    # ------------------------------------------------------------------ the page, in a real browser
    root = Path(tempfile.mkdtemp(prefix="assess5_"))
    BS = chr(92)

    def url(p):
        return "file:///" + str(p).replace(BS, "/")
    d = root / "a"
    paths = A.write_all(d, with_unc=True, with_station=True)
    cfg, _ = load_assess_job(paths["job"])
    out = build_report(cfg)
    frame, _ = E.load_frame(cfg)
    page = Path(out["written"])

    def open_page(path=None):
        c = br.new_context()
        pg = c.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("dialog", lambda dl: dl.accept())
        pg.goto(url(path or page))
        pg.wait_for_timeout(500)
        pg.evaluate("document.querySelectorAll('details').forEach(x => x.open = true)")
        return pg, errs
    pg, errs = open_page()
    check("S1 the page loads without a script error and has the Sample size section with the claim line", errs == [] and "Sample size" in pg.inner_text("main") and "90% confidence, 90% reliability" in pg.inner_text("#ss_cr"), errs)
    meta_kt = pg.evaluate("ASSESS_META.ktab")
    check("S2 the k table embedded in the page == samplesize.k_table (bit for bit through JSON) and z(P) == scipy", meta_kt == SS.k_table(.9, .9) and close(pg.evaluate("ASSESS_META.z_rel"), float(norm.ppf(.9)), 1e-15))

    def set_removals(pg, rm):
        pg.evaluate("""rm => { const st = PADB_ASSESS.state(); st.decisions.length = 0;
            rm.forEach(r => st.decisions.push({serial: r[0], slice: r[1], action: 'remove', reason: 'qa', evidence: {}, source: 'manual', approved: true, by: 'qa', when: '2026-01-01'}));
            PADB_ASSESS.refresh(); }""", [list(r) for r in rm])

    def plan_eq(js, py):
        why = []
        if js["limiting"] != py["limiting"] or js["zero_fail_n"] != py["zero_fail_n"]:
            why.append("limiting/zero_fail_n")
        if [r["key"] for r in js["slices"]] != [r["key"] for r in py["slices"]]:
            return why + ["slice order"]
        for a, b in zip(js["slices"], py["slices"]):
            k = a["key"]
            if (a["n"], a["n_collected"], a["fails"], a["inconclusive"], a["priority"]) != (b["n"], b["n_collected"], b["fails"], b["inconclusive"], b["priority"]):
                why.append(k + " counts")
            if not (close(a["yield"], b["yield"]) and close(a["ci"][0], b["ci"][0]) and close(a["ci"][1], b["ci"][1])):
                why.append(k + " yield/ci")
            if a["zero_fail"] != b["zero_fail"] or a["binomial"] != b["binomial"]:
                why.append(k + " closed forms %s %s" % (a["binomial"], b["binomial"]))
            am, bm = a["margin"], b["margin"]
            if (am["status"], am["n"], am["n_units"]) != (bm["status"], bm["n"], bm["n_units"]) or not (close(am["mean"], bm["mean"]) and close(am["s"], bm["s"])):
                why.append(k + " margin form")
            if (a["projection"] is None) != (b["projection"] is None):
                why.append(k + " projection presence")
            elif a["projection"]:
                if not all(close(a["projection"]["yield"][q], b["projection"]["yield"][q]) for q in ("p5", "p50", "p95")):
                    why.append(k + " projected yield")
                ma, mb = a["projection"]["margin"], b["projection"]["margin"]
                if (ma is None) != (mb is None) or (ma and not all(close(ma[q], mb[q], 1e-12) for q in ("p5", "p50", "p95", "p_demonstrate"))):
                    why.append(k + " bootstrap %s %s" % (ma, mb))
            wa, wb = a["what_if"], b["what_if"]
            if (wa is None) != (wb is None) or (wa and (wa["units"], wa["pass"]) != (wb["units"], wb["pass"] ) or (wa and not close(wa["ci"][0], wb["ci"][0]))):
                why.append(k + " what-if")
        return why
    R_CAST = [("US003", {}), ("US004", {"Band": "High"}), ("US005", {"Mode": "2"})]
    R_THIN = [(u, {"Band": "High", "Mode": "1"}) for u in ("US006", "US007", "US008", "US009", "US010", "US011", "US012")]
    SCEN = [("stored", {"uncertainty": "stored"}), ("loose", {"spec_hi": -40.0, "uncertainty": {"mode": "total", "value": 0.0}}),
            ("one-sided-tight", {"spec_hi": -54.0, "uncertainty": {"mode": "total", "value": 0.0}})]
    INPUTS = [dict(nt="", ap="", af="", ls="", lk=""), dict(nt="30", ap="", af="", ls="", lk=""), dict(nt="60", ap="3", af="1", ls="US001", lk="4"), dict(nt="2", ap="0", af="0", ls="US011", lk="2")]
    bad = []
    tgt = 90
    for sname, sc in SCEN:
        pg.evaluate("sc => { const st = PADB_ASSESS.state(); Object.assign(st.scen[st.cur], {spec_hi: null, spec_lo: null, ranges: []}, sc); PADB_ASSESS.refresh(); }", sc)
        for rname, rm in (("none", []), ("cast", R_CAST), ("thin", R_THIN)):
            set_removals(pg, rm)
            for inp in INPUTS:
                for k_, id_ in (("nt", "ss_ntarget"), ("ap", "ss_add_pass"), ("af", "ss_add_fail"), ("ls", "ss_like_ser"), ("lk", "ss_like_k")):
                    pg.fill("#" + id_, inp[k_])
                for t in (90, 75, 99.99):          # 99.99%: slices with few failures stay under the search ceiling, those with many exceed it (None) -> mixed ordering
                    pg.evaluate("t => PADB_ASSESS.setTarget(t)", t)
                    js = pg.evaluate("PADB_ASSESS.samplesize()")
                    r = E.evaluate(frame, sc, removed=rm, min_units=A.MIN_UNITS)
                    py = SS.plan(r, confidence=0.90, reliability=0.90, target_yield=t / 100.0, n_target=(int(inp["nt"]) if inp["nt"] and 2 <= int(inp["nt"]) <= 500 else None),
                                 add_pass=int(inp["ap"] or 0), add_fail=int(inp["af"] or 0), like=((inp["ls"], int(inp["lk"])) if inp["ls"] and inp["lk"] else None))
                    why = plan_eq(js, py)
                    if why:
                        bad.append((sname, rname, inp, t, why[:3]))
    check("S3 the page's sample-size plan == samplesize.plan for 3 scenarios x 3 removal sets x 4 input sets x 3 targets (incl. 99.99%, where some slices need more than the search ceiling) (n, failures, interval, zero-failure, binomial, margin form, projected yield, BOOTSTRAP to 1e-12, what-if, priority, limiting)", not bad, bad[:3])
    # reachable margin cases actually occur in the comparison (so the margin form is not only ever 'unreachable')
    pg.evaluate("sc => { const st = PADB_ASSESS.state(); Object.assign(st.scen[st.cur], {spec_hi: null, spec_lo: null, ranges: []}, sc); PADB_ASSESS.refresh(); }", SCEN[1][1])
    set_removals(pg, [])
    for k_, id_ in (("nt", "ss_ntarget"), ("ap", "ss_add_pass"), ("af", "ss_add_fail"), ("ls", "ss_like_ser"), ("lk", "ss_like_k")):
        pg.fill("#" + id_, "")
    js_loose = pg.evaluate("PADB_ASSESS.samplesize()")
    stat = {r["margin"]["status"] for r in js_loose["slices"]}
    check("S4 the comparison covers the margin form's 'reachable' answer too (loose spec: statuses %s)" % sorted(stat), "reachable" in stat, stat)

    # DOM == computed
    pg.fill("#ss_ntarget", "30")
    pg.fill("#ss_add_pass", "2")
    pg.wait_for_timeout(200)
    planjs = pg.evaluate("PADB_ASSESS.samplesize()")
    rows = [r for r in pg.inner_text("#ss_tbody").split("\n") if r.strip()]
    ordered = sorted(planjs["slices"], key=lambda r: r["priority"])
    first_cells = pg.eval_on_selector_all("#ss_tbody tr", "trs => trs.map(t => [t.cells[0].innerText, t.cells[1].innerText, t.cells[2].innerText.split(' ')[0], t.cells[3].innerText])")
    check("S5 the table is in priority order with the slice, its cleaned n and failing units exactly as computed (%d rows)" % len(ordered),
          len(first_cells) == len(ordered) and all(c[0] == str(r["priority"]) and c[2] == str(r["n"]) and c[3] == str(r["fails"]) for c, r in zip(first_cells, ordered)), first_cells[:2])
    head = pg.inner_text("#ss_head")
    lim = [r for r in ordered if r["priority"] == 1][0]
    check("S6 the headline names the limiting slice and its binomial 'more' count, and the zero-failure n (22)", ("%d more passing units" % lim["binomial"]["more"]) in head and "needs 22 units" in head and lim["key"] and ("Band=" in head), head)
    check("S7 projection and what-if cells are filled for every slice when typed", pg.locator("#ss_tbody tr").count() == len(ordered) and all(("yield" in pg.eval_on_selector_all("#ss_tbody tr", "trs => trs.map(t => t.cells[8].innerText)")[i]) for i in range(len(ordered))))
    txt = pg.inner_text("#ss_notes")
    check("S8 the assumptions are stated on the page (all added units pass; normality; representative sample; cleaned n)", all(w in txt for w in ("every added unit passes", "normal sample", "representative", "cleaned n")), txt[:200])
    pg.reload()
    pg.wait_for_timeout(500)
    check("S9 the typed sample-size inputs survive a reload", pg.input_value("#ss_ntarget") == "30" and pg.input_value("#ss_add_pass") == "2")
    pg.click("#btn_reset")
    pg.wait_for_timeout(300)
    check("S10 Reset clears them", pg.input_value("#ss_ntarget") == "" and pg.input_value("#ss_add_pass") == "")

    import os
    if os.environ.get("QA5_SKIP_SS"):          # mutation runs: the stat_summary page does not exercise the sample-size code
        print("PASS=%d FAIL=%d" % (PASS, FAIL))
        br.close()
        pw.stop()
        return 0 if FAIL == 0 else 1
    # k parity with stat_summary's own table
    import subprocess
    dd = root / "ss"
    pp = A.write_all(dd, with_unc=True)
    job = dd / "ss_job.json"
    job.write_text(json.dumps({"parquet_path": str(pp["parquet"]), "x_col": A.X_COL, "x_label": A.X_COL, "x_unit": "MHz", "views": ["stat_summary"], "results_dir": str(dd / "out"),
                               "publish_to": "", "auto_bands": False, "tiering": False, "export_parquet": False}), encoding="utf-8")
    rr = subprocess.run([sys.executable, str(HERE / "padb_v2.py"), str(job), "--no-publish"], capture_output=True, text=True, cwd=str(HERE), timeout=900)
    pages = list((dd / "out").glob("**/*stat_summary*.html"))
    if rr.returncode or not pages:
        check("S11 stat_summary page builds for the k-table parity", False, rr.stderr[-200:])
    else:
        ps, _e = open_page(pages[0])
        kt_ss = ps.evaluate("({P: KT.P, C: KT.C, nv: KT.n, k: KT.k})")
        key = "0.9_0.9"
        ours = SS.k_table(.9, .9)
        nv0 = kt_ss["nv"][0] if isinstance(kt_ss["nv"], list) else None
        arr = kt_ss["k"].get(key)
        ok = bool(arr) and nv0 is not None
        worst = 0.0
        if ok:
            for i, v in enumerate(arr):
                n = nv0 + i
                if 2 <= n <= SS.KTAB_N:
                    worst = max(worst, abs(v - ours[n - 2]))
        check("S11 our k(n, 0.90, 0.90) == stat_summary's embedded tolerance-factor table over its n range (max |diff| %.1e)" % worst, ok and worst < 1e-5, (nv0, bool(arr), worst))

    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    br.close()
    pw.stop()
    return 0 if FAIL == 0 else 1


def _raises(fn):
    try:
        fn()
    except ValueError:
        return True
    except Exception:
        return False
    return False


def _fails_g3(SS, sample, kt, tq, nt):
    """The deliberately wrong bootstrap: every resample is the same unit repeated -> zero spread -> the bound collapses."""
    vals = sorted(sample)
    n = len(vals)
    rnd = SS.mulberry32(12345)
    bounds = []
    for _ in range(300):
        v = vals[int(rnd() * n)]
        bounds.append(v - kt[nt - 2] * 0.0)
    bounds.sort()
    return abs(bounds[15] - tq[5]) >= 0.12 or abs(bounds[285] - tq[95]) >= 0.12


if __name__ == "__main__":
    sys.exit(main())
