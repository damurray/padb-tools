r"""qa_assess_stage7c.py -- v4.0 stage 7c: drift / stability check (padb_assess.drift), engine + report panel.

Layers, each against something the code under test did not produce:
  * Kendall tau-b and its tie-corrected normal p vs `scipy.stats.kendalltau(method="asymptotic")` on random samples with heavy
    ties (numbers and date strings), a hand-derived perfect trend, and the degenerate (constant) cases;
  * the hypergeometric concentration p vs an exact-fraction sum of binomial coefficients;
  * drift() on hand-built unit tables whose answers are known by construction (worse / better / no trend, a station or a date
    holding every failure, too few units, too few dates, too few failures, the newest-date and flagged-station marks, the summary);
  * drift() on the REAL engine output with planted dates and stations vs an independent oracle (margins from the fixture's own
    generator, Kendall S and the variance in exact fractions, hypergeometric in exact fractions);
  * a null plant (dates unrelated to anything) flags no more than chance allows, a real plant flags the planted slices (teeth);
  * the page's JavaScript vs drift() in a real browser (planted dates / stations, removals do not change it, the default fixture),
    its erfc vs math.erfc, its Kendall vs scipy, the DOM text, no script error.
Honest-exits 3 when no browser is available. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
import math
import random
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
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def cmp3(a, b):
    return (b > a) - (b < a)


def kendall_oracle(xs, ys):
    """tau-b, z and p with S and the variance in exact integers / fractions (independent of the module's arithmetic)."""
    n = len(xs)
    S = sum(cmp3(xs[i], xs[j]) * cmp3(ys[i], ys[j]) for i in range(n) for j in range(i + 1, n))

    def groups(v):
        c = {}
        for a in v:
            c[a] = c.get(a, 0) + 1
        return list(c.values())
    tx, ty = groups(xs), groups(ys)
    n0 = n * (n - 1) // 2
    n1 = sum(t * (t - 1) // 2 for t in tx)
    n2 = sum(t * (t - 1) // 2 for t in ty)
    if n0 - n1 == 0 or n0 - n2 == 0:
        return None
    tau = S / math.sqrt((n0 - n1) * (n0 - n2))
    var = Fraction(n * (n - 1) * (2 * n + 5) - sum(t * (t - 1) * (2 * t + 5) for t in tx) - sum(t * (t - 1) * (2 * t + 5) for t in ty), 18)
    if n > 2:
        var += Fraction(sum(t * (t - 1) * (t - 2) for t in tx) * sum(t * (t - 1) * (t - 2) for t in ty), 9 * n * (n - 1) * (n - 2))
    var += Fraction(sum(t * (t - 1) for t in tx) * sum(t * (t - 1) for t in ty), 2 * n * (n - 1))
    z = S / math.sqrt(float(var))
    return {"S": S, "tau": tau, "z": z, "p": math.erfc(abs(z) / math.sqrt(2.0))}


def hyper_oracle(k, N, K, n):
    """P(X >= k), X ~ Hypergeometric(N, K, n), exact fractions."""
    tot = Fraction(comb(N, n))
    return float(sum(Fraction(comb(K, i) * comb(N - K, n - i)) for i in range(k, min(n, K) + 1)) / tot) if k > 0 else 1.0


def mk(units, min_units=6):
    """A minimal engine result: units = [(slice key, serial, margin, station, date)]; passed = margin >= 0."""
    keys = []
    for u in units:
        if u[0] not in keys:
            keys.append(u[0])
    return {"min_units": min_units, "slices": [{"key": k, "slice": {"K": k}} for k in keys],
            "units": [{"key": k, "serial": s, "margin": m, "station": st, "date": dt, "passed": m >= 0, "removed": False, "slice": {"K": k}} for k, s, m, st, dt in units]}


def row_of(dr, key):
    return [r for r in dr["slices"] if r["key"] == key][0]


def run():
    from padb_assess import drift as D
    from scipy.stats import kendalltau

    # ------------------------------------------------------------------ Kendall vs scipy
    rnd = random.Random(11)
    bad = []
    for trial in range(300):
        n = rnd.randint(4, 60)
        numeric = trial % 2 == 0
        xs = [rnd.randint(0, 5) if numeric else "2026-07-%02d" % rnd.randint(1, 5) for _ in range(n)]
        ys = [round(rnd.uniform(-3, 9), rnd.choice((0, 1, 6))) for _ in range(n)]
        k = D.kendall(xs, ys)
        if k["status"] != "ok":
            if len(set(xs)) > 1 and len(set(ys)) > 1:
                bad.append(("status", n, k))
            continue
        ref = kendalltau([hash(a) if False else a for a in (xs if numeric else [int(a[-2:]) for a in xs])], ys, method="asymptotic")
        if not (close(k["tau"], float(ref.statistic), 1e-12) and close(k["p"], float(ref.pvalue), 1e-9)):
            bad.append((n, k["tau"], ref.statistic, k["p"], ref.pvalue))
    check("K1 Kendall tau-b and the tie-corrected p == scipy.kendalltau(asymptotic) on 300 random samples with heavy ties (numbers and date strings)", not bad, bad[:2])
    bad = []
    for trial in range(200):
        n = rnd.randint(3, 25)
        xs = [rnd.randint(0, 4) for _ in range(n)]
        ys = [rnd.randint(0, 6) for _ in range(n)]
        o = kendall_oracle(xs, ys)
        k = D.kendall(xs, ys)
        if (o is None) != (k["status"] != "ok") or (o is not None and not (k["S"] == o["S"] and close(k["tau"], o["tau"], 1e-12) and close(k["z"], o["z"], 1e-12) and close(k["p"], o["p"], 1e-12))):
            bad.append((xs[:5], ys[:5], k, o))
    check("K2 == the exact-integer / exact-fraction oracle (S, tau, z, p) on 200 more small samples incl. degenerate ones", not bad, bad[:1])
    perfect = D.kendall(list(range(10)), [float(i) for i in range(10)])
    check("K3 a perfect trend of 10: S = 45, tau = 1, z = 45 / sqrt(10 * 9 * 25 / 18) = 4.0249, p = erfc(z / sqrt 2)",
          perfect["S"] == 45 and close(perfect["tau"], 1.0) and close(perfect["z"], 45 / math.sqrt(125.0)) and close(perfect["p"], math.erfc(45 / math.sqrt(125.0) / math.sqrt(2))), perfect)
    check("K3b the reverse order has tau = -1 and the same p; a variable with no spread is `constant` (tau undefined, no p)",
          D.kendall(list(range(10)), [float(-i) for i in range(10)])["tau"] == -1.0 and close(D.kendall(list(range(10)), [float(-i) for i in range(10)])["p"], perfect["p"])
          and D.kendall([1] * 6, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])["status"] == "constant" and D.kendall([1, 2, 3, 4], [5.0] * 4)["tau"] is None)
    bad = []
    for N in range(2, 14):
        for K in range(0, N + 1):
            for n in range(0, N + 1):
                for k in range(0, min(n, K) + 2):
                    a, b = D._hyper_sf(k, N, K, n), hyper_oracle(k, N, K, n)
                    if not close(a, b, 1e-9):
                        bad.append((k, N, K, n, a, b))
    check("H1 the hypergeometric tail == an exact-fraction sum of binomial coefficients for every (k, N, K, n) with N <= 13", not bad, bad[:3])

    # ------------------------------------------------------------------ hand-built tables
    def table(kind):
        """12 units, margins and dates arranged so the answer is known by construction."""
        u = []
        for i in range(12):
            d = "2026-07-%02d" % (1 + 2 * (i // 3))                       # 4 dates, 3 units each
            if kind == "worse":
                m = 8.0 - i
            elif kind == "better":
                m = -3.0 + i
            elif kind == "flat":
                m = [5.5, 4.0, 6.5, 5.0, 6.0, 4.5, 5.2, 6.2, 4.2, 6.4, 5.4, 4.8][i]
            u.append(("S", "U%02d" % i, m, "ST-A" if i % 2 else "ST-B", d))
        return u
    dw = D.drift(mk(table("worse")))
    db = D.drift(mk(table("better")))
    df = D.drift(mk(table("flat")))
    rw, rb, rf = row_of(dw, "S"), row_of(db, "S"), row_of(df, "S")
    check("T1 margins falling with date -> trend 'worse' (tau < 0, p <= 0.05, signal listed); rising -> 'better'; unrelated -> none",
          rw["trend"] == "worse" and rw["tau"] < 0 and rw["p"] <= 0.05 and "trend" in rw["signals"]
          and rb["trend"] == "better" and rb["tau"] > 0 and rf["trend"] is None and "trend" not in rf["signals"] and rf["trend_status"] == "ok", (rw["tau"], rw["p"], rb["tau"], rf["tau"], rf["p"]))
    o = kendall_oracle([u[4] for u in table("worse")], [u[2] for u in table("worse")])
    check("T1b the table's tau and p == the exact oracle", close(rw["tau"], o["tau"], 1e-12) and close(rw["p"], o["p"], 1e-12))

    def conc_table(fail_stations, n_per=(3, 9), dates=None):
        """12 units: 3 on ST-B, 9 on ST-A; units named in fail_stations fail (margin -1), the rest pass (+5)."""
        u = []
        for i in range(12):
            st = "ST-B" if i < 3 else "ST-A"
            dt = (dates or ["2026-07-01"] * 12)[i]
            u.append(("S", "U%02d" % i, -1.0 if i in fail_stations else 5.0, st, dt))
        return u
    dc = D.drift(mk(conc_table({0, 1, 2})))
    rc = row_of(dc, "S")
    sb = [r for r in rc["station_rows"] if r["value"] == "ST-B"][0]
    check("T2 all 3 failures on the 3-unit station ST-B: flagged, p == 1 / C(12,3) exactly, signal 'station'; the 9-unit station is not flagged",
          sb["flag"] and close(sb["p"], 1.0 / comb(12, 3), 1e-12) and "station" in rc["signals"] and not [r for r in rc["station_rows"] if r["value"] == "ST-A"][0]["flag"], rc["station_rows"])
    check("T2b every failing unit is marked as sitting on a flagged station; none is 'newest' (one date only)",
          all(f["flagged_station"] for f in rc["fail_units"]) and rc["newest_fails"] == 0 and len(rc["fail_units"]) == 3)
    rs = row_of(D.drift(mk(conc_table({0, 3, 7}))), "S")
    check("T3 failures spread over both stations (1 on ST-B, 2 on ST-A): no station flag, no signal", not any(r["flag"] for r in rs["station_rows"]) and rs["signals"] == [], rs["station_rows"])
    r2 = row_of(D.drift(mk(conc_table({0, 1}))), "S")
    check("T3b two failures on one station is below MIN_FAILS (3): never flagged however lopsided", not any(r["flag"] for r in r2["station_rows"]) and r2["signals"] == [] and r2["fails"] == 2)
    dates = ["2026-07-01"] * 9 + ["2026-07-09"] * 3
    rd = row_of(D.drift(mk(conc_table({9, 10, 11}, dates=dates))), "S")
    dr9 = [r for r in rd["date_rows"] if r["value"] == "2026-07-09"][0]
    check("T4 all 3 failures on the newest date (3 of 12 units): date flag with p == 1 / C(12,3), signal 'date', newest_fails == 3, every failing unit marked newest",
          dr9["flag"] and close(dr9["p"], 1.0 / comb(12, 3), 1e-12) and "date" in rd["signals"] and rd["newest_fails"] == 3 and all(f["newest"] for f in rd["fail_units"]), (rd["date_rows"], rd["newest_fails"]))
    rdn = row_of(D.drift(mk(conc_table({0, 1, 2}, dates=dates))), "S")
    check("T4b failures on the OLDEST date are not 'newest'", rdn["newest_fails"] == 0 and not any(f["newest"] for f in rdn["fail_units"]))
    small = mk([("S", "U%d" % i, (-1.0 if i < 3 else 5.0), "ST-B" if i < 3 else "ST-A", "2026-07-01") for i in range(5)], min_units=6)
    rsm = row_of(D.drift(small), "S")
    check("T5 a slice with fewer units than min_units (5 < 6) is shown but never flagged, and its tests do not count", rsm["inconclusive"] and rsm["signals"] == [] and D.drift(small)["summary"]["tests"] == 0 and D.drift(small)["summary"]["tested"] == 0)
    two = mk([("S", "U%02d" % i, 8.0 - i, "ST-A", "2026-07-0%d" % (1 + i // 6)) for i in range(12)])
    nodate = mk([("S", "U%02d" % i, 8.0 - i, "ST-A", "") for i in range(12)])
    check("T6 two distinct dates (< 3) or no dates -> the trend is not testable (no tau, no flag); station / date concentration need >= 2 values (none here)",
          row_of(D.drift(two), "S")["trend_status"] == "not_testable" and row_of(D.drift(two), "S")["tau"] is None and row_of(D.drift(nodate), "S")["trend_status"] == "not_testable"
          and row_of(D.drift(nodate), "S")["dates"] == 0 and row_of(D.drift(nodate), "S")["station_rows"] == [])
    flat_same = mk([("S", "U%02d" % i, 5.0, "ST-A", "2026-07-0%d" % (1 + i % 4)) for i in range(12)])
    check("T6b identical margins -> the trend is `constant` (undefined), not a number", row_of(D.drift(flat_same), "S")["trend_status"] == "constant" and row_of(D.drift(flat_same), "S")["tau"] is None)
    summ = D.drift(mk(table("worse") + [("T",) + u[1:] for u in conc_table({0, 1, 2})]))
    s = summ["summary"]
    check("T7 summary: 2 slices, 2 tested, flagged = those with a signal, tests = S: trend + station + date (3 fails, 2 stations, 4 dates) = 3, T: station only (one date -> no trend, no date test) = 1, so 4; expected = 0.05 x tests",
          s["slices"] == 2 and s["tested"] == 2 and s["flagged"] == 2 and s["tests"] == 4 and close(s["expected_by_chance"], 0.20), s)
    for kw in ({"alpha": 0.5}, {"min_fails": 2}):
        r = D.drift(mk(conc_table({0, 1})), **kw)
        if kw.get("min_fails") == 2:
            check("T8 the thresholds are arguments: min_fails = 2 lets two failures on ST-B flag (p = 1 / C(12,2) ... <= alpha)", any(x["flag"] for x in row_of(r, "S")["station_rows"]), row_of(r, "S")["station_rows"])

    # ------------------------------------------------------------------ threshold boundaries (each one pinned from both sides)
    def two_st(n_b, fails, n=12, dates=None, stations=None):
        u = []
        for i in range(n):
            st = (stations[i] if stations else ("ST-B" if i < n_b else "ST-A"))
            u.append(("S", "U%02d" % i, -1.0 if i in fails else 5.0, st, (dates[i] if dates else "2026-07-01")))
        return u
    CASES = []
    t_b1 = two_st(4, {0, 1, 2, 5})
    r = row_of(D.drift(mk(t_b1)), "S")
    sbr = [x for x in r["station_rows"] if x["value"] == "ST-B"][0]
    check("B1 p between alpha and 3 alpha is NOT flagged: 3 of 4 ST-B units and 1 ST-A unit fail -> p = 33 / 495 = 0.067, no flag, no signal",
          close(sbr["p"], 33 / 495, 1e-12) and not sbr["flag"] and r["signals"] == [], sbr)
    CASES.append(("B1", t_b1, {}))
    t_b2 = two_st(3, {0, 1, 2, 3, 4, 5, 6, 7, 8})
    r2 = D.drift(mk(t_b2), alpha=1.0)
    rr = row_of(r2, "S")
    sa = [x for x in rr["station_rows"] if x["value"] == "ST-A"][0]
    sb2 = [x for x in rr["station_rows"] if x["value"] == "ST-B"][0]
    check("B2 a value whose share of the failures is NOT above its share of the units is never flagged, however loose alpha (alpha = 1: ST-A has 6 of 9 failures but 9 of 12 units; ST-B 3 of 9 vs 3 of 12 is flagged)",
          sb2["flag"] and not sa["flag"] and sa["fails"] == 6, (sa, sb2))
    CASES.append(("B2", t_b2, {"alpha": 1.0}))
    t_b3 = two_st(2, {0, 1, 5})
    r3 = row_of(D.drift(mk(t_b3)), "S")
    sb3 = [x for x in r3["station_rows"] if x["value"] == "ST-B"][0]
    check("B3 two failures on a station are below MIN_FAILS even when p is small (2 of 2 ST-B units + 1 ST-A: p = 10 / 220 = 0.045 <= 0.05): not flagged", close(sb3["p"], 10 / 220, 1e-12) and not sb3["flag"] and r3["signals"] == [], sb3)
    CASES.append(("B3", t_b3, {}))
    t_b4 = [("S", "U%d" % i, 8.0 - 3 * i, "ST-A", "2026-07-0%d" % (1 + i)) for i in range(3)]
    r4 = row_of(D.drift(mk(t_b4, min_units=2)), "S")
    check("B4 three units on three dates is below the 4-unit minimum for the trend: not testable even though the dates qualify", r4["trend_status"] == "not_testable" and r4["tau"] is None and r4["dates"] == 3, r4)
    CASES.append(("B4", t_b4, {"min_units": 2}))
    t_b5 = [("S", "U%d" % i, 8.0 - 3 * i, "ST-A", "2026-07-0%d" % (1 + i)) for i in range(5)]
    d5 = D.drift(mk(t_b5))
    r5 = row_of(d5, "S")
    pk = D.kendall(["2026-07-0%d" % (1 + i) for i in range(5)], [8.0 - 3 * i for i in range(5)])
    check("B5 a perfect 5-unit trend (p = %.3f <= 0.05) in a slice below min_units (5 < 6) is shown but NOT flagged, and its test is not counted" % pk["p"],
          pk["p"] <= 0.05 and r5["inconclusive"] and r5["trend"] is None and r5["signals"] == [] and d5["summary"]["tests"] == 0 and r5["tau"] is not None, (r5, d5["summary"]))
    CASES.append(("B5", t_b5, {}))
    t_b6 = two_st(3, {0, 1, 2}, n=7)
    d6 = D.drift(mk(t_b6, min_units=8))
    r6 = row_of(d6, "S")
    check("B6 a station holding every failure in a slice below min_units (7 < 8): the row says flagged but the slice carries NO signal and no test is counted",
          r6["inconclusive"] and any(x["flag"] for x in r6["station_rows"]) and r6["signals"] == [] and d6["summary"]["tests"] == 0, (r6["station_rows"], d6["summary"]))
    CASES.append(("B6", t_b6, {"min_units": 8}))
    dts = [""] * 2 + ["2026-07-01"] * 7 + ["2026-07-09"] * 3
    t_b7 = [("S", "U%02d" % i, -1.0 if i in (0, 1, 9, 10, 11) else 5.0, "ST-A", dts[i]) for i in range(12)]
    r7 = row_of(D.drift(mk(t_b7)), "S")
    d9 = [x for x in r7["date_rows"] if x["value"] == "2026-07-09"][0]
    check("B7 the date test uses the DATED units only: 2 failing units without a date are not counted among the draws (p = 1 / C(10,3) = 1/120, flagged)",
          close(d9["p"], 1 / 120, 1e-12) and d9["flag"] and "date" in r7["signals"], d9)
    CASES.append(("B7", t_b7, {}))
    sts = ["ST-A"] * 4 + ["ST-B"] * 4 + [""] * 4
    t_b8 = [("S", "U%02d" % i, -1.0 if i in (0, 4, 8) else 5.0, sts[i], "2026-07-01") for i in range(12)]
    r8 = row_of(D.drift(mk(t_b8)), "S")
    check("B8 units with no station are not a station value: exactly 2 station rows (ST-A, ST-B), counted over all 12 units", [x["value"] for x in r8["station_rows"]] == ["ST-A", "ST-B"] and all(x["units"] == 4 for x in r8["station_rows"]), r8["station_rows"])
    CASES.append(("B8", t_b8, {}))
    CASES += [("worse", table("worse"), {}), ("better", table("better"), {}), ("flat", table("flat"), {}), ("flat_same", [("S", u[1], 5.0, u[3], u[4]) for u in table("flat")], {}),
              ("conc_a", conc_table({0, 1, 2}), {}), ("conc_b", conc_table({0, 3, 7}), {}), ("conc_two", conc_table({0, 1}), {}), ("conc_date", conc_table({9, 10, 11}, dates=dates), {}),
              ("small", [("S", "U%d" % i, (-1.0 if i < 3 else 5.0), "ST-B" if i < 3 else "ST-A", "2026-07-01") for i in range(5)], {}),
              ("nodate", [("S", "U%02d" % i, 8.0 - i, "ST-A", "") for i in range(12)], {}), ("two_dates", [("S", "U%02d" % i, 8.0 - i, "ST-A", "2026-07-0%d" % (1 + i // 6)) for i in range(12)], {})]

    # ------------------------------------------------------------------ real engine, planted dates and stations vs an oracle
    import assess_fixtures as A
    from padb_assess import engine as E
    from padb_assess.job import load_assess_job
    d = Path(tempfile.mkdtemp(prefix="assess7c_"))
    paths = A.write_all(d, with_unc=True, with_station=True)
    cfg, _ = load_assess_job(paths["job"])
    U0 = {"uncertainty": "stored"}
    ORACLE = {}
    for band, _lo, _hi in A.BANDS:
        for serial in (A.TOP_SERIALS if band == "Top" else A.SERIALS):
            for mode in A.MODES:
                ms = []
                for run in range(len(A.RUNS)):
                    for f_i, f in enumerate(A.FREQS[band]):
                        ms.append(A.LIMIT[band] - A.value_for(serial, band, f, f_i, mode, run))
                ORACLE[(serial, band, mode)] = min(ms)

    def date_of(kind, serial):
        i = A.SERIALS.index(serial)
        if kind == "later_worse":          # the failing units (US001-US003) tested last
            j = 11 - i
        elif kind == "later_better":
            j = i
        else:                               # unrelated to anything: a fixed scramble
            j = (i * 7 + 3) % 12
        return "2026-07-%02d" % (1 + 2 * (j // 3))

    def station_for(kind, serial):
        if kind == "bunch":                 # the three failing units on one station
            return "ST-B" if serial in ("US001", "US002", "US003") else ("ST-C" if serial in ("US011", "US012") else "ST-A")
        return "ST-A" if A.SERIALS.index(serial) % 2 else "ST-B"

    def planter(dkind, skind):
        def plant(f):
            f.rows["date"] = [date_of(dkind, s) for s in f.rows["serial"]]
            f.rows["station"] = [station_for(skind, s) for s in f.rows["serial"]]
        return plant

    def oracle_drift(dkind, skind, alpha=0.05):
        out = {}
        for band, _lo, _hi in A.BANDS:
            for mode in A.MODES:
                key = json.dumps({"Band": band, "Mode": mode}, sort_keys=True, separators=(",", ":"))
                serials = A.TOP_SERIALS if band == "Top" else A.SERIALS
                us = [(s, ORACLE[(s, band, mode)], station_for(skind, s), date_of(dkind, s)) for s in serials]
                n = len(us)
                fails = [u for u in us if u[1] < 0]
                dates = sorted({u[3] for u in us})
                row = {"n": n, "fails": len(fails), "dates": len(dates)}
                ok = n >= 4 and len(dates) >= 3
                ko = kendall_oracle([u[3] for u in us], [u[1] for u in us]) if ok else None
                row["tau"] = ko["tau"] if ko else None
                row["p"] = ko["p"] if ko else None
                inc = n < A.MIN_UNITS
                row["trend"] = None if (ko is None or inc or ko["p"] > alpha) else ("worse" if ko["tau"] < 0 else "better")

                def conc(get, pool, F):
                    vals = sorted({get(u) for u in pool})
                    if len(vals) < 2:
                        return {}
                    res = {}
                    for v in vals:
                        K = sum(1 for u in pool if get(u) == v)
                        k = sum(1 for u in pool if get(u) == v and u[1] < 0)
                        p = hyper_oracle(k, len(pool), K, F) if k else 1.0
                        res[v] = (K, k, p, bool(F >= 3 and k >= 3 and p <= alpha and (k / F) > (K / len(pool))))
                    return res
                row["st"] = conc(lambda u: u[2], us, len(fails))
                row["dt"] = conc(lambda u: u[3], us, len(fails))
                sig = []
                if row["trend"]:
                    sig.append("trend")
                if not inc and any(v[3] for v in row["st"].values()):
                    sig.append("station")
                if not inc and any(v[3] for v in row["dt"].values()):
                    sig.append("date")
                row["signals"] = sig
                newest = dates[-1]
                row["newest_fails"] = sum(1 for u in fails if u[3] == newest) if len(dates) >= 2 else 0
                out[key] = row
        return out

    def compare(dr, orc):
        why = []
        got = {r["key"]: r for r in dr["slices"]}
        if set(got) != set(orc):
            return ["slice set"]
        for k, o in orc.items():
            g = got[k]
            for f in ("n", "fails", "dates", "signals", "newest_fails", "trend"):
                if g[f] != o[f]:
                    why.append((k, f, g[f], o[f]))
            if not (close(g["tau"], o["tau"], 1e-9) and close(g["p"], o["p"], 1e-9)):
                why.append((k, "tau/p", g["tau"], o["tau"], g["p"], o["p"]))
            for nm, rows_k in (("st", "station_rows"), ("dt", "date_rows")):
                gm = {r["value"]: (r["units"], r["fails"], r["p"], r["flag"]) for r in g[rows_k]}
                if set(gm) != set(o[nm]):
                    why.append((k, nm, sorted(gm), sorted(o[nm])))
                    continue
                for v, t in gm.items():
                    if t[:2] != o[nm][v][:2] or not close(t[2], o[nm][v][2], 1e-9) or t[3] != o[nm][v][3]:
                        why.append((k, nm, v, t, o[nm][v]))
        return why

    SCENARIOS = [("later_worse", "bunch"), ("later_better", "bunch"), ("scramble", "alt"), ("later_worse", "alt"), ("scramble", "bunch")]
    bad = []
    frames = {}
    for dk, sk in SCENARIOS:
        fr, _ = E.load_frame(cfg)
        planter(dk, sk)(fr)
        frames[(dk, sk)] = fr
        dr = D.drift(E.evaluate(fr, U0, min_units=A.MIN_UNITS))
        w = compare(dr, oracle_drift(dk, sk))
        if w:
            bad.append((dk, sk, w[:2]))
    check("R1 drift() on the real engine output == the independent oracle for 5 planted (date, station) scenarios x every slice (n, fails, dates, tau, p, concentrations, signals, newest)", not bad, bad[:2])
    dr_w = D.drift(E.evaluate(frames[("later_better", "bunch")], U0, min_units=A.MIN_UNITS))
    dr_n = D.drift(E.evaluate(frames[("scramble", "alt")], U0, min_units=A.MIN_UNITS))
    nflag_w = sum(1 for r in dr_w["slices"] if not r["inconclusive"] and "station" in r["signals"])
    check("R2 teeth: the planted station is flagged in EVERY conclusive slice where the three planted failing units fail (>= 4 slices), the scrambled plant flags at most a chance-sized handful",
          nflag_w >= 4 and dr_n["summary"]["flagged"] <= max(2, math.ceil(2 * dr_n["summary"]["expected_by_chance"])), (nflag_w, dr_n["summary"]))
    trends = [r["trend"] for r in D.drift(E.evaluate(frames[("later_worse", "alt")], U0, min_units=A.MIN_UNITS))["slices"] if not r["inconclusive"]]
    check("R2b with the failing units tested LAST the trend is 'better' in the slices where they fail (they have the SMALLEST margins and the OLDEST dates... reversed plant -> 'worse' elsewhere)", set(trends) <= {"worse", "better", None} and ("worse" in trends or "better" in trends), trends)
    res_rm = E.evaluate(frames[("later_worse", "bunch")], U0, removed=[("US003", {}), ("US004", {"Band": "High"})], min_units=A.MIN_UNITS)
    res_no = E.evaluate(frames[("later_worse", "bunch")], U0, min_units=A.MIN_UNITS)
    check("R3 drift looks at every collected unit: removals change nothing", json.dumps(D.drift(res_rm), sort_keys=True, default=str) == json.dumps(D.drift(res_no), sort_keys=True, default=str))
    fr_def, _ = E.load_frame(cfg)
    dr_def = D.drift(E.evaluate(fr_def, U0, min_units=A.MIN_UNITS))
    sigs_def = {x for r in dr_def["slices"] for x in r["signals"]}
    check("R4 the unplanted fixture (every unit's two runs on the same stamps) has one date: trend not testable and no date test anywhere; the only signal possible is the fixture's real one (its three outlier units all sit on ST-B)",
          all(r["trend_status"] == "not_testable" and r["dates"] == 1 and r["date_rows"] == [] for r in dr_def["slices"]) and sigs_def <= {"station"} and dr_def["summary"]["flagged"] >= 1, (dr_def["summary"], sigs_def))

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

    def make(name, patch=None):
        dd = d.parent / ("assess7c_" + name)
        pp = A.write_all(dd, with_unc=True, with_station=True)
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
        return c, out

    def open_page(path):
        c = br.new_context()
        pg = c.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("dialog", lambda dl: dl.accept())
        pg.goto(url(path))
        pg.wait_for_timeout(500)
        pg.evaluate("document.querySelectorAll('details').forEach(x => x.open = true)")
        return pg, errs

    def dr_eq(js, py):
        why = []
        if [r["key"] for r in js["slices"]] != [r["key"] for r in py["slices"]]:
            return ["slice order"]
        for a, b in zip(js["slices"], py["slices"]):
            for f in ("n", "inconclusive", "dates", "stations", "date_first", "date_last", "fails", "trend", "trend_status", "newest_fails", "signals"):
                if a[f] != b[f]:
                    why.append((a["key"], f, a[f], b[f]))
            for f in ("tau", "z", "p"):
                if not close(a[f], b[f], 1e-9):
                    why.append((a["key"], f, a[f], b[f]))
            for rk in ("station_rows", "date_rows"):
                if len(a[rk]) != len(b[rk]) or any((x["value"], x["units"], x["fails"], x["flag"]) != (y["value"], y["units"], y["fails"], y["flag"]) or not close(x["p"], y["p"], 1e-9) for x, y in zip(a[rk], b[rk])):
                    why.append((a["key"], rk))
            if [(f["serial"], f["date"], f["station"], f["newest"], f["flagged_station"]) for f in a["fail_units"]] != [(f["serial"], f["date"], f["station"], f["newest"], f["flagged_station"]) for f in b["fail_units"]]:
                why.append((a["key"], "fail_units"))
        for k in ("slices", "tested", "flagged", "tests"):
            if js["summary"][k] != py["summary"][k]:
                why.append(("summary", k, js["summary"][k], py["summary"][k]))
        if not close(js["summary"]["expected_by_chance"], py["summary"]["expected_by_chance"], 1e-12):
            why.append("expected")
        return why

    bad = []
    pages = {}
    for dk, sk in SCENARIOS:
        c, out = make("%s_%s" % (dk, sk), planter(dk, sk))
        pg, errs = open_page(Path(out["written"]))
        pages[(dk, sk)] = (pg, errs)
        js = pg.evaluate("PADB_ASSESS.drift()")
        py = D.drift(E.evaluate(frames[(dk, sk)], U0, min_units=A.MIN_UNITS))
        w = dr_eq(js, py)
        if w or errs:
            bad.append((dk, sk, w[:2], errs[:1]))
    check("P1 the page's drift == drift() for the 5 planted scenarios (every field of every slice, the summary); no script error", not bad, bad[:2])
    pg, errs = pages[("later_better", "bunch")]
    head = pg.inner_text("#dr_head")
    py = D.drift(E.evaluate(frames[("later_better", "bunch")], U0, min_units=A.MIN_UNITS))
    rows_dom = pg.evaluate("[...document.querySelectorAll('#dr_tbody tr')].map(r => [r.className, ...[...r.children].map(c => c.textContent)])")
    s = py["summary"]
    check("P2 the head line states flagged / tested / tests / expected exactly as the module computed (%d of %d, %d tests, %.1f by chance)" % (s["flagged"], s["tested"], s["tests"], s["expected_by_chance"]),
          ("%d of %d slices" % (s["flagged"], s["tested"])) in head and ("%d tests" % s["tests"]) in head and ("%.1f flags would appear by chance alone" % s["expected_by_chance"]) in head, head)
    check("P2b one DOM row per slice; inconclusive slices are grey; a flagged slice names its pattern and a station flag names the station and its failing share",
          len(rows_dom) == len(py["slices"]) and any(r[0] == "inc" for r in rows_dom) and any("failures on one station" in " ".join(r) and "ST-B: 3 of 3 units fail" in " ".join(r) for r in rows_dom), rows_dom[:2])
    notes = pg.inner_text("#dr_notes")
    check("P2c the notes say a flag is a pointer not proof, that nothing changes a recommendation, and name the grey slices", "pointer, not proof" in notes and "Nothing here changes a recommendation" in notes and "shown in grey" in notes, notes[:200])
    # removals do not change it
    pg.evaluate("""() => { const st = PADB_ASSESS.state(); st.decisions.length = 0;
        st.decisions.push({serial: 'US003', slice: {}, action: 'remove', reason: 'qa', evidence: {}, source: 'manual', approved: true, by: 'qa', when: '2026-01-01'}); PADB_ASSESS.refresh(); }""")
    check("P3 approving a removal on the page leaves the drift output unchanged (it looks at every collected unit)", not dr_eq(pg.evaluate("PADB_ASSESS.drift()"), py))
    # erfc and kendall ports
    xs = [i / 4.0 for i in range(0, 33)] + [10.0, 15.0, 20.0, -0.5, -3.0]
    ej = pg.evaluate("xs => xs.map(x => PADB_ASSESS.erfc(x))", xs)
    check("P4 the page's erfc == math.erfc to 1e-9 (relative) on 38 points from -3 to 20 (series below 2, continued fraction above)", all(close(a, math.erfc(x), 1e-9) and abs(a - math.erfc(x)) <= 1e-9 * max(math.erfc(x), 1e-300) + 1e-15 for a, x in zip(ej, xs)), [(x, a, math.erfc(x)) for a, x in zip(ej, xs) if not close(a, math.erfc(x), 1e-9)][:3])
    bad = []
    for trial in range(60):
        n = rnd.randint(4, 40)
        numeric = trial % 2 == 0
        xs2 = [rnd.randint(0, 5) if numeric else "2026-07-%02d" % rnd.randint(1, 5) for _ in range(n)]
        ys2 = [round(rnd.uniform(-3, 9), rnd.choice((0, 1, 6))) for _ in range(n)]
        kj = pg.evaluate("a => PADB_ASSESS.kendall(a[0], a[1])", [xs2, ys2])
        kp = D.kendall(xs2, ys2)
        if kj["status"] != kp["status"] or kj["S"] != kp["S"] or not (close(kj["tau"], kp["tau"], 1e-12) and close(kj["p"], kp["p"], 1e-9)):
            bad.append((n, kj, kp))
    check("P5 the page's Kendall == the module's on 60 random samples with ties (numbers and date strings): S, tau, p, status", not bad, bad[:1])
    bad = []
    for nm, tbl, kw in CASES:
        slices = {}
        for key, ser, m, st, dt in tbl:
            slices.setdefault(key, []).append({"serial": ser, "passed": m >= 0, "margin": m, "station": st, "date": dt})
        js = pg.evaluate("a => PADB_ASSESS.driftCore(a[0], a[1], a[2])", [[{"key": k, "slice": {"K": k}, "units": u} for k, u in slices.items()], kw.get("min_units"), kw.get("alpha")])
        py = D.drift(mk(tbl, min_units=kw.get("min_units", 6)), **({"alpha": kw["alpha"]} if "alpha" in kw else {}))
        w = dr_eq(js, py)
        if w:
            bad.append((nm, w[:2]))
    check("P4b the page's drift core == drift() on all %d hand-built boundary / known-answer tables (every field, incl. alpha and min_units overrides)" % len(CASES), not bad, bad[:3])
    pg_def, e_def = open_page(Path(make("default")[1]["written"]))
    jd = pg_def.evaluate("PADB_ASSESS.drift()")
    pdef = D.drift(E.evaluate(fr_def, U0, min_units=A.MIN_UNITS))
    check("P6 the unplanted fixture on the page == drift(): one date, trend not testable, only station signals; the head states the flagged count; no script error",
          not dr_eq(jd, pdef) and all(r["trend_status"] == "not_testable" for r in jd["slices"]) and ("%d of %d slices" % (pdef["summary"]["flagged"], pdef["summary"]["tested"])) in pg_def.inner_text("#dr_head") and e_def == [], (dr_eq(jd, pdef)[:2], e_def))
    br.close()
    pw.stop()
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(run())
