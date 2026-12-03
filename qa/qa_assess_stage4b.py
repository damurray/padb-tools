r"""qa_assess_stage4b.py -- v4.0 stage 4b: the sanity checks of the assessment report (docs/V4_PLAN.md section 5).

removed-vs-kept distributions, concentration by station / date / slice, pass<->fail (verdict) flips, units removed from several
slices. Three layers, each against something that was not produced by the code under test:

  * the engine's new per-unit fields (worst margin, station, date) and padb_assess.sanity vs ORACLES built from the fixture's own
    construction (assess_fixtures.value_for / station_of) with plain python and exact integer arithmetic (math.comb);
  * the page's JavaScript vs padb_assess.sanity in a real browser, on several removal sets, targets and scenarios;
  * the DOM vs what the page computed (plot == table), and the controls (slice click, target box, persistence, Reset).
Honest-exits 3 when no browser is available. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
import math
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
    import assess_fixtures as A
    from padb_assess import engine as E
    from padb_assess import report as REP
    from padb_assess import sanity as SAN
    from padb_assess.job import load_assess_job
    from padb_assess.report import build_report

    root = Path(tempfile.mkdtemp(prefix="assess4b_"))
    BS = chr(92)
    U0 = {"uncertainty": "stored"}

    def url(p):
        return "file:///" + str(p).replace(BS, "/")

    def make(name, with_unc=True, patch=None):
        d = root / name
        paths = A.write_all(d, with_unc=with_unc, with_station=True)
        cfg, _ = load_assess_job(paths["job"])
        real = REP.load_frame
        if patch:
            def wrapped(c):
                f, pr = real(c)
                patch(f)
                return f, pr
            REP.load_frame = wrapped
        try:
            out = build_report(cfg)
        finally:
            REP.load_frame = real
        frame, _ = E.load_frame(cfg)
        if patch:
            patch(frame)
        return cfg, paths, out, frame

    cfg, paths, out, frame = make("a")
    page = Path(out["written"])

    def open_page(path=None, ctx=None):
        c = ctx or br.new_context()
        pg = c.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("dialog", lambda d: d.accept())
        pg.goto(url(path or page))
        pg.wait_for_timeout(500)
        pg.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
        return pg, errs

    # ------------------------------------------------------------------ oracles from the fixture's construction
    def slice_of(band, mode):
        return {"Band": band, "Mode": mode}

    def key_of(sl):
        return json.dumps(sl, sort_keys=True, separators=(",", ":"))

    ORACLE = {}      # (serial, band, mode) -> margin
    for band, _lo, _hi in A.BANDS:
        for serial in (A.TOP_SERIALS if band == "Top" else A.SERIALS):
            for mode in A.MODES:
                ms = []
                for run in range(len(A.RUNS)):
                    for f_i, f in enumerate(A.FREQS[band]):
                        ms.append(A.LIMIT[band] - A.value_for(serial, band, f, f_i, mode, run))
                ORACLE[(serial, band, mode)] = min(ms)

    res0 = E.evaluate(frame, U0, min_units=A.MIN_UNITS)
    bad = []
    for u in res0["units"]:
        o = ORACLE[(u["serial"], u["slice"]["Band"], u["slice"]["Mode"])]
        if not close(u["margin"], o, 1e-9) or u["station"] != A.station_of(u["serial"]) or u["date"] != A.RUNS[0][:10]:
            bad.append((u["serial"], u["key"], u["margin"], o, u["station"], u["date"]))
    check("B1 engine.evaluate: every unit-slice's worst margin == limit - the highest value from the fixture's generator, station == the construction, date == the modal date (%d unit-slices)" % len(res0["units"]), not bad and len(res0["units"]) == len(ORACLE), bad[:2])
    sgn = all((u["margin"] < 0) == (not u["passed"]) for u in res0["units"])
    check("B2 margin < 0 exactly when the unit fails the slice (0 would pass: strict)", sgn)

    def removal_for(rm_decls):
        return [(s, sl) for s, sl in rm_decls]

    R_CAST = [("US003", {}), ("US004", {"Band": "High"}), ("US005", {"Mode": "2"})]
    R_MIX = [("US011", {"Band": "Low", "Mode": "1"}), ("US003", {"Band": "Mid", "Mode": "2"}), ("US012", {"Band": "High", "Mode": "1"})]
    R_ONE = [("US011", {"Band": "Low", "Mode": "1"})]
    R_TWO_TOP = [("US001", {"Band": "Top", "Mode": "1"}), ("US002", {"Band": "Top", "Mode": "1"})]      # 2 of the 6 Top unit-slices: p = 0.005 but only 2 removals
    R_THIN = [(u, {"Band": "High", "Mode": "1"}) for u in ("US006", "US007", "US008", "US009", "US010", "US011", "US012")]      # leaves 5 of 12 units
    R_ONE_SLICE = [("US011", {"Band": "Low", "Mode": "1"}), ("US012", {"Band": "Low", "Mode": "1"}), ("US003", {"Band": "Low", "Mode": "1"})]

    def oracle_removed_set(rm):
        out = set()
        for ser, sl in rm:
            for (s, band, mode) in ORACLE:
                if s == ser and all({"Band": band, "Mode": mode}[k] == v for k, v in sl.items()):
                    out.add((s, band, mode))
        return out

    def hyper_sf(k, N, K, n):
        tot = sum(math.comb(K, i) * math.comb(N - K, n - i) for i in range(k, min(n, K) + 1) if 0 <= n - i <= N - K)
        return float(Fraction(tot, math.comb(N, n)))

    def oracle_conc(rm, station_of=A.station_of, date_of=lambda s: A.RUNS[0][:10]):
        rem = oracle_removed_set(rm)
        allu = list(ORACLE)
        N, n = len(allu), len(rem)
        attrs = [("Station", lambda t: station_of(t[0])), ("Date", lambda t: date_of(t[0])), ("Slice: Band", lambda t: t[1]), ("Slice: Mode", lambda t: t[2])]
        rows = []
        for label, get in attrs:
            vals = sorted({get(t) for t in allu})
            if len(vals) < 2 or not n:
                continue
            for v in vals:
                K = sum(1 for t in allu if get(t) == v)
                k = sum(1 for t in rem if get(t) == v)
                p = hyper_sf(k, N, K, n) if k else 1.0
                rows.append((label, v, k, K, p, bool(n >= 3 and k >= 3 and p <= 0.05 and k / n > K / N)))
        return rows

    def conc_eq(rows, orows):
        if [(r["attr"], r["value"], r["removed"], r["all"], r["flag"]) for r in rows] != [(a, v, k, K, f) for a, v, k, K, p, f in orows]:
            return False
        return all(close(r["p"], o[4], 1e-9) for r, o in zip(rows, orows))

    # ------------------------------------------------------------------ B3 python sanity vs oracle
    py_ok = {}
    for name, rm in (("cast", R_CAST), ("mix", R_MIX), ("one-slice", R_ONE_SLICE), ("one", R_ONE), ("two-top", R_TWO_TOP), ("thin", R_THIN), ("none", [])):
        r = E.evaluate(frame, U0, removed=rm, min_units=A.MIN_UNITS)
        c = SAN.concentration(r)
        py_ok[name] = conc_eq(c["rows"], oracle_conc(rm))
    check("B3 sanity.concentration == the exact-integer hypergeometric oracle for 4 removal sets (rows, counts, p, flag)", all(py_ok.values()), py_ok)
    rc = SAN.concentration(E.evaluate(frame, U0, removed=R_CAST, min_units=A.MIN_UNITS))
    flagged = {(r["attr"], r["value"]) for r in rc["flags"]}
    check("B4 the cast's removals (US003 everywhere, US004 High, US005 Mode 2) are all on station ST-B: flagged as a test/station problem", ("Station", "ST-B") in flagged and ("Station", "ST-A") not in flagged, flagged)
    rm_ = SAN.concentration(E.evaluate(frame, U0, removed=R_MIX, min_units=A.MIN_UNITS))
    check("B5 control: one removal from each of three slices on two stations is NOT flagged (k < 3 per value)", rm_["flags"] == [] and rm_["removed"] == 3, rm_["flags"])
    ro = SAN.concentration(E.evaluate(frame, U0, removed=R_ONE_SLICE, min_units=A.MIN_UNITS))
    fl6 = {(r["attr"], r["value"]) for r in ro["flags"]}
    check("B6 three removals from the SAME slice are flagged as concentrated in its band (3 of 24 unit-slices, p=0.027) -- not in its mode (half of all unit-slices: p=0.12) and not in a station",
          fl6 == {("Slice: Band", "Low")}, ro["flags"])
    rone = SAN.concentration(E.evaluate(frame, U0, removed=R_ONE, min_units=A.MIN_UNITS))
    check("B6b a single removal is never flagged, however rare its slice (n < 3)", rone["flags"] == [] and rone["removed"] == 1, rone["flags"])
    thin = [f for f in SAN.flips(E.evaluate(frame, U0, removed=R_THIN, min_units=A.MIN_UNITS), 0.50)]
    rtt = SAN.concentration(E.evaluate(frame, U0, removed=R_TWO_TOP, min_units=A.MIN_UNITS))
    check("B6d two removals from a rare slice (p = %.3f, below alpha) are still not flagged: fewer than 3 removals is not evidence" % min(r["p"] for r in rtt["rows"] if r["removed"]), rtt["flags"] == [] and min(r["p"] for r in rtt["rows"] if r["removed"]) < 0.05, rtt["flags"])
    check("B6c removing 7 of 12 units from a slice flips it to inconclusive (5 < 6 units), whatever its yield", any(f["after"] == "inconclusive" and f["before"] != "inconclusive" for f in thin), thin)
    check("B7 no removals -> no rows, no flags; Date is ignored while every unit shares one date", SAN.concentration(res0)["rows"] == [] and all(r[0] != "Date" for r in oracle_conc(R_CAST)))

    # distribution oracle: independent histogram (numpy.histogram on the same edges) from the oracle margins
    import numpy as np

    def oracle_dist(rm, key=None, nb=12):
        rem = oracle_removed_set(rm)
        items = [(t, m) for t, m in ORACLE.items() if key is None or key_of(slice_of(t[1], t[2])) == key]
        ms = [m for _t, m in items]
        lo, hi = min(ms), max(ms)
        w = (hi - lo) / nb
        edges = [lo + i * w for i in range(nb + 1)]
        edges[-1] = hi
        kept = [m for t, m in items if t not in rem]
        gone = [m for t, m in items if t in rem]
        return edges, np.histogram(kept, bins=edges)[0].tolist(), np.histogram(gone, bins=edges)[0].tolist(), (kept, gone)
    dd = {}
    for name, rm in (("cast", R_CAST), ("none", [])):
        r = E.evaluate(frame, U0, removed=rm, min_units=A.MIN_UNITS)
        for key in (None, key_of(slice_of("High", "1")), key_of(slice_of("Mid", "2"))):
            d = SAN.distribution(r, key)
            e, kc, gc, (kept, gone) = oracle_dist(rm, key)
            dd[(name, key)] = (all(close(a, b) for a, b in zip(d["edges"], e)) and d["kept"] == kc and d["removed"] == gc
                               and d["stats"]["kept"]["n"] == len(kept) and d["stats"]["removed"]["n"] == len(gone)
                               and close(d["stats"]["kept"]["mean"], float(np.mean(kept)) if kept else None) and close(d["stats"]["kept"]["median"], float(np.median(kept)) if kept else None)
                               and close(d["stats"]["removed"]["mean"], float(np.mean(gone)) if gone else None))
    check("B8 sanity.distribution == numpy.histogram + numpy statistics on the oracle margins (all slices, High/Mode 1, Mid/Mode 2; with and without removals)", all(dd.values()), dd)
    d_cast = SAN.distribution(E.evaluate(frame, U0, removed=R_CAST, min_units=A.MIN_UNITS))
    check("B9 the removed units sit at the failing end: every removed unit-slice has a worst margin below the median kept one", d_cast["stats"]["removed"]["max"] < d_cast["stats"]["kept"]["median"], d_cast["stats"])

    # flips oracle from the construction (make_truth fail_units / n_units)
    T = A.make_truth()

    def oracle_flips(rm, target):
        rem = oracle_removed_set(rm)
        out = []
        for (band, mode), n_all in sorted(T["n_units"].items(), key=lambda kv: [x[0] for x in A.BANDS].index(kv[0][0]) * 10 + int(kv[0][1])):
            fails = set(T["fail_units"][(band, mode)])
            serials = A.TOP_SERIALS if band == "Top" else A.SERIALS
            kept = [s for s in serials if (s, band, mode) not in rem]

            def st(n, f):
                if n < A.MIN_UNITS:
                    return "inconclusive"
                return "meets" if (1 - f / n) >= target else "below"
            before = st(len(serials), len(fails))
            after = st(len(kept), len([s for s in kept if s in fails]))
            if before != after:
                out.append((key_of(slice_of(band, mode)), before, after))
        return out
    fl_ok = {}
    for tgt in (0.50, 0.70, 0.75, 0.80, 0.90):
        for name, rm in (("cast", R_CAST), ("mix", R_MIX), ("thin", R_THIN), ("none", [])):
            r = E.evaluate(frame, U0, removed=rm, min_units=A.MIN_UNITS)
            got = [(f["key"], f["before"], f["after"]) for f in SAN.flips(r, tgt)]
            fl_ok[(tgt, name)] = (got == oracle_flips(rm, tgt))
    check("B10 sanity.flips == verdicts from make_truth's by-construction failing units, 5 targets x 4 removal sets (incl. one that thins a slice to 5 units: meets/below -> inconclusive)", all(fl_ok.values()), {k: v for k, v in fl_ok.items() if not v})
    some = [bool(SAN.flips(E.evaluate(frame, U0, removed=R_CAST, min_units=A.MIN_UNITS), t)) for t in (0.50, 0.70, 0.75, 0.80, 0.90)]
    check("B11 the targets are not all trivial: at least one target flips a slice and at least one does not", any(some) and not all(some), some)
    mu = SAN.multi(E.evaluate(frame, U0, removed=R_CAST, min_units=A.MIN_UNITS))
    exp = {"US003": (8, 8, True), "US004": (2, 6, False), "US005": (3 + 0, 6, False)}
    got = {m["serial"]: (m["removed_slices"], m["slices"], m["all"]) for m in mu}
    # US005 Mode 2: Low, Mid, High slices (Top has only US001-003) -> 3 removed of 6
    check("B12 sanity.multi: US003 removed from all 8 slices it was measured in, US004 from 2 of 6, US005 from 3 of 6; nobody else", got == exp, got)

    # ------------------------------------------------------------------ browser: JS == python
    pg, errs = open_page()
    check("B13 the page loads without a script error and shows the Sanity checks section", errs == [] and "Sanity checks" in pg.inner_text("main"), errs)

    def set_removals(pg, rm):
        """Replace the page's decisions with approved manual removals for `rm`, through the page's own state."""
        pg.evaluate("""rm => { const st = PADB_ASSESS.state(); st.decisions.length = 0;
            rm.forEach(r => st.decisions.push({serial: r[0], slice: r[1], action: 'remove', reason: 'qa', evidence: {}, source: 'manual', approved: true, by: 'qa', when: '2026-01-01'}));
            PADB_ASSESS.refresh(); }""", [list(r) for r in rm])

    def js_eq_py(js, py):
        why = []
        jc, pc = js["concentration"], py["concentration"]
        if [(r["attr"], r["value"], r["removed"], r["all"], r["flag"]) for r in jc["rows"]] != [(r["attr"], r["value"], r["removed"], r["all"], r["flag"]) for r in pc["rows"]]:
            why.append("concentration rows")
        elif not all(close(a["p"], b["p"], 1e-9) for a, b in zip(jc["rows"], pc["rows"])):
            why.append("concentration p")
        jd, pd_ = js["distribution"], py["distribution"]
        if (jd is None) != (pd_ is None):
            why.append("distribution presence")
        elif jd:
            if not all(close(a, b) for a, b in zip(jd["edges"], pd_["edges"])) or jd["kept"] != pd_["kept"] or jd["removed"] != pd_["removed"]:
                why.append("distribution bins")
            for side in ("kept", "removed", "all"):
                a, b = jd["stats"][side], pd_["stats"][side]
                if a["n"] != b["n"] or not all(close(a[k], b[k]) for k in ("mean", "median", "min", "max")):
                    why.append("distribution stats " + side)
        if [(f["key"], f["before"], f["after"]) for f in js["flips"]] != [(f["key"], f["before"], f["after"]) for f in py["flips"]]:
            why.append("flips")
        if [(m["serial"], m["removed_slices"], m["slices"], m["all"]) for m in js["multi"]] != [(m["serial"], m["removed_slices"], m["slices"], m["all"]) for m in py["multi"]]:
            why.append("multi")
        return why

    SCEN = [("stored", U0), ("lower", {"spec_lo": -58.0, "uncertainty": "stored"}), ("tight", {"uncertainty": {"mode": "total", "value": 4.0}}), ("loose", {"spec_hi": -45.0, "uncertainty": "stored"})]
    bad = []
    for sname, sc in SCEN:
        pg.evaluate("sc => { const st = PADB_ASSESS.state(); Object.assign(st.scen[st.cur], {spec_hi: null, spec_lo: null, ranges: []}, sc); PADB_ASSESS.refresh(); }", sc)
        for rname, rm in (("cast", R_CAST), ("mix", R_MIX), ("one", R_ONE_SLICE), ("single", R_ONE), ("two-top", R_TWO_TOP), ("thin", R_THIN), ("none", [])):
            set_removals(pg, rm)
            for tgt in (50, 75, 90):
                pg.evaluate("t => PADB_ASSESS.setTarget(t)", tgt)
                js = pg.evaluate("PADB_ASSESS.sanity()")
                r = E.evaluate(frame, sc, removed=rm, min_units=A.MIN_UNITS)
                why = js_eq_py(js, SAN.sanity(r, tgt / 100.0))
                if why:
                    bad.append((sname, rname, tgt, why))
    check("B14 the page's sanity results == padb_assess.sanity for 4 scenarios (incl. a lower-limit one) x 6 removal sets x 3 targets: concentration (rows, p, flags), distribution (edges, counts, statistics), flips, multi", not bad, bad[:3])

    # ------------------------------------------------------------------ DOM == computed
    pg2, e2 = open_page(ctx=br.new_context())
    set_removals(pg2, R_CAST)
    pg2.evaluate("PADB_ASSESS.setTarget(75)")
    sn = pg2.evaluate("PADB_ASSESS.sanity()")
    kept_dom = pg2.eval_on_selector_all("#san_dist rect.bar_kept", "els => els.map(e => Number(e.getAttribute('data-n')))")
    rem_dom = pg2.eval_on_selector_all("#san_dist rect.bar_removed", "els => els.map(e => Number(e.getAttribute('data-n')))")
    check("B15 the histogram drawn in the page (bar data) == the computed counts, both series", kept_dom == sn["distribution"]["kept"] and rem_dom == sn["distribution"]["removed"], (kept_dom, sn["distribution"]["kept"]))
    conc_txt = pg2.inner_text("#san_conc")
    check("B16 the concentration panel names station ST-B in a warning and lists every row that had a removal", "Station = ST-B" in conc_txt and "test, station or day" in conc_txt
          and pg2.locator("#san_conc table tr").count() == 1 + len([r for r in sn["concentration"]["rows"] if r["removed"] > 0]), conc_txt[:300])
    fl_txt = pg2.inner_text("#san_flips")
    check("B17 the flips panel lists exactly the slices that flip (%d) with before / after" % len(sn["flips"]), pg2.locator("#san_flips table tr").count() == 1 + len(sn["flips"]) and all(f["after"] in fl_txt for f in sn["flips"]), fl_txt[:200])
    check("B18 the multi-slice panel names US003 as removed from EVERY slice it was measured in", "US003" in pg2.inner_text("#san_multi") and "EVERY slice" in pg2.inner_text("#san_multi"))
    # scope by clicking a slice
    pg2.click("#yield_tbody tr[data-key]:has-text('Band=High, Mode=1')")
    pg2.wait_for_timeout(150)
    key_hi1 = key_of(slice_of("High", "1"))
    r_hi1 = E.evaluate(frame, U0, removed=R_CAST, min_units=A.MIN_UNITS)
    want = SAN.distribution(r_hi1, key_hi1)
    got_dom = pg2.eval_on_selector_all("#san_dist rect.bar_kept", "els => els.map(e => Number(e.getAttribute('data-n')))")
    check("B19 clicking a slice in the yield table scopes the distribution to it (bars == the engine's for that slice) and says so", got_dom == want["kept"] and "Band=High, Mode=1 only" in pg2.inner_text("#san_dist_scope"), (got_dom, want["kept"]))
    pg2.click("#san_dist_all")
    pg2.wait_for_timeout(150)
    full = SAN.distribution(r_hi1, None)
    got_all = pg2.eval_on_selector_all("#san_dist rect.bar_kept", "els => els.map(e => Number(e.getAttribute('data-n')))")
    check("B20 'Show all slices' returns to every slice (bars == the all-slice engine histogram)", got_all == full["kept"] and "every slice" in pg2.inner_text("#san_dist_scope"))
    # target box drives the flips
    cnt = {t: len(SAN.flips(r_hi1, t / 100.0)) for t in (50, 70, 75, 80, 90)}
    ta, tb = next((x, y) for x in cnt for y in cnt if cnt[x] != cnt[y])
    got_ab = []
    for t in (ta, tb):
        pg2.fill("#san_target", str(t))
        pg2.wait_for_timeout(150)
        got_ab.append(pg2.locator("#san_flips table tr").count() - 1 if cnt[t] else (0 if "No slice changes verdict" in pg2.inner_text("#san_flips") else -1))
    check("B21 typing a target into the box re-judges every slice live (%d%% -> %d flips, %d%% -> %d, == the engine's)" % (ta, cnt[ta], tb, cnt[tb]), got_ab == [cnt[ta], cnt[tb]], (got_ab, cnt))
    pg2.fill("#san_target", "75")
    pg2.reload()
    pg2.wait_for_timeout(500)
    check("B22 the target (and the removals) survive a reload", pg2.input_value("#san_target") == "75")
    pg2.evaluate("window.confirm = () => true")
    pg2.click("#btn_reset")
    pg2.wait_for_timeout(300)
    check("B23 Reset returns the target to the job's (90%) and clears the removals, so the panels say there is nothing to check", pg2.input_value("#san_target") == "90" and "nothing to check" in pg2.inner_text("#san_conc"))
    set_removals(pg2, R_CAST)
    before = pg2.evaluate("PADB_ASSESS.sanity().flips.length")
    pg2.fill("#san_target", "0")
    pg2.wait_for_timeout(150)
    pg2.fill("#san_target", "250")
    pg2.wait_for_timeout(150)
    check("B24 a target outside (0, 100] is ignored: the verdicts stay those of the last good target (90%)", pg2.evaluate("PADB_ASSESS.sanity().flips.length") == before == len(SAN.flips(E.evaluate(frame, U0, removed=R_CAST, min_units=A.MIN_UNITS), 0.90)), before)

    # ------------------------------------------------------------------ B25 date concentration (dates differ by unit)
    def skew_dates(f):
        m = f.rows["serial"].isin(list(A.STATION_B))
        f.rows.loc[m, "date"] = "2026-08-05"
    cfg_d, _p, out_d, frame_d = make("dated", patch=skew_dates)
    pgd, ed = open_page(out_d["written"], ctx=br.new_context())
    set_removals(pgd, R_CAST)
    jsd = pgd.evaluate("PADB_ASSESS.sanity()")
    rd = E.evaluate(frame_d, U0, removed=R_CAST, min_units=A.MIN_UNITS)
    pyd = SAN.concentration(rd)
    od = oracle_conc(R_CAST, date_of=lambda s: "2026-08-05" if s in A.STATION_B else "2026-07-22")
    flags_d = {(r["attr"], r["value"]) for r in jsd["concentration"]["flags"]}
    check("B25 when the removed units were measured on another day than the rest, the DATE is flagged too (engine == oracle == page)", conc_eq(pyd["rows"], od) and ("Date", "2026-08-05") in flags_d and not js_eq_py(jsd, SAN.sanity(rd, 0.9)), (flags_d, pyd["flags"]))
    # a data set with no station column: no Station attribute, nothing breaks
    d_ns = root / "nostation"
    pn = A.write_all(d_ns, with_unc=True, with_station=False)
    cfg_n, _ = load_assess_job(pn["job"])
    on = build_report(cfg_n)
    pgn, en = open_page(on["written"], ctx=br.new_context())
    set_removals(pgn, R_CAST)
    jn = pgn.evaluate("PADB_ASSESS.sanity()")
    check("B26 a dataset with no station column builds and runs (Station is not offered as an attribute; slices still checked)", en == [] and all(r["attr"] != "Station" for r in jn["concentration"]["rows"]) and jn["concentration"]["rows"] != [], (en, [r["attr"] for r in jn["concentration"]["rows"]][:3]))

    # ------------------------------------------------------------------ B27.. stat_summary parity (the Stage 1 item deferred to Stage 4)
    import subprocess

    def build_ss(name, includes):
        d = root / name
        pp = A.write_all(d, with_unc=True)
        job = d / "ss_job.json"
        j = {"parquet_path": str(pp["parquet"]), "x_col": A.X_COL, "x_label": A.X_COL, "x_unit": "MHz", "views": ["stat_summary"], "results_dir": str(d / "out"),
             "publish_to": "", "auto_bands": False, "tiering": False, "export_parquet": False}
        if includes:
            j["uncertainty_includes"] = includes
        job.write_text(json.dumps(j), encoding="utf-8")
        r = subprocess.run([sys.executable, str(HERE / "padb_v2.py"), str(job), "--no-publish"], capture_output=True, text=True, cwd=str(HERE), timeout=900)
        pages = list((d / "out").glob("**/*stat_summary*.html"))
        return r.returncode, (pages[0] if pages else None)
    import os
    if os.environ.get("QA4B_SKIP_SS"):          # mutation runs of the sanity code: the stat_summary pages do not exercise it
        print("PASS=%d FAIL=%d" % (PASS, FAIL))
        br.close()
        pw.stop()
        return 0 if FAIL == 0 else 1
    rc_u, pg_u = build_ss("ss_unknown", "unknown")
    rc_n, pg_n = build_ss("ss_nothing", None)
    if rc_u or rc_n or not pg_u or not pg_n:
        check("B27 the stat_summary pages build", False, (rc_u, rc_n))
    else:
        BAND_F = {"Low": 100.0, "Mid": 300.0, "High": 610.0, "Top": 1010.0}

        def ss_eval(page_path, **over):
            c = br.new_context()
            q = c.new_page()
            q.goto(url(page_path))
            q.wait_for_timeout(1200)
            out = {}
            for band, f in BAND_F.items():
                out[band] = q.evaluate("""([f, over]) => { const p = getParams(); Object.assign(p, over);
                    for (const cd of STAT_DATA) for (const fs of cd.freq_stats) if (fs.freq === f) { const r = computeFreqResult(fs, p); return {tll_up: r.tll_up, tll_lo: r.tll_lo}; }
                    return null; }""", [f, over])
            c.close()
            return out

        def eng_limit(scn, side):
            hi, lo, _b = E.effective_limits(frame.rows, scn)
            res = {}
            for band, f in BAND_F.items():
                i = int((frame.rows["x"] == f).to_numpy().nonzero()[0][0])
                res[band] = float((hi if side == "hi" else lo)[i])
            return res
        base = {"mu": 0, "denv_up_override": 0, "denv_lo_override": 0, "gb": 0, "drift": 0, "spec_hi_override": None, "spec_lo_override": None, "tll_hi_override": None, "tll_lo_override": None}

        def agree(label, got, want, key):
            ok = all(got[b] and got[b][key] is not None and abs(got[b][key] - want[b]) < 1e-9 for b in BAND_F)
            check(label, ok, {b: (got[b] and got[b][key], want[b]) for b in BAND_F})
        g = ss_eval(pg_u, **dict(base, incl="unknown"))
        agree("B27 stat_summary 'limit already includes: unknown' (what a padbloader job gets): its TLL == the assessment's stored-uncertainty limit in all 4 bands (-50 / -55 / -60 / -60)", g, eng_limit(U0, "hi"), "tll_up")
        g = ss_eval(pg_n, **dict(base, incl="nothing", spec_hi_override=-52.0, mu=0.4, denv_up_override=0.25, gb=0.05))
        agree("B28 'nothing' with a typed spec and typed M.U. / DEnv / G.B.: stat_summary's TLL == the assessment's 'typed split' limit (spec - 0.7)", g, eng_limit({"spec_hi": -52.0, "uncertainty": {"mode": "split", "mu": 0.4, "denv": 0.25, "gb": 0.05}}, "hi"), "tll_up")
        g = ss_eval(pg_n, **dict(base, incl="mu_denv", spec_hi_override=-52.0, mu=9.0, denv_up_override=9.0, gb=9.0, drift=0.3))
        agree("B29 'M.U. and DEnv already in the limit': only the typed drift is taken off (the 9.0 boxes are ignored) == the assessment's typed total 0.3", g, eng_limit({"spec_hi": -52.0, "uncertainty": {"mode": "total", "value": 0.3}}, "hi"), "tll_up")
        g = ss_eval(pg_n, **dict(base, incl="mu", spec_hi_override=-52.0, mu=9.0, denv_up_override=0.2, gb=0.1, drift=0.05))
        agree("B30 'M.U. already in the limit': DEnv + G.B. + drift are taken off (M.U. 9.0 ignored) == the assessment's typed total 0.35", g, eng_limit({"spec_hi": -52.0, "uncertainty": {"mode": "total", "value": 0.35}}, "hi"), "tll_up")
        g = ss_eval(pg_n, **dict(base, incl="nothing", spec_lo_override=-80.0, mu=0.4, denv_lo_override=0.25, gb=0.05))
        agree("B31 lower side: a typed lower spec + typed split: stat_summary's TLL(lo) == the assessment's limit (spec + 0.7)", g, eng_limit({"spec_lo": -80.0, "uncertainty": {"mode": "split", "mu": 0.4, "denv": 0.25, "gb": 0.05}}, "lo"), "tll_lo")
        g = ss_eval(pg_n, **dict(base, incl="nothing", mu=0.5))
        want_eng = eng_limit({"uncertainty": {"mode": "total", "value": 0.5}}, "hi")
        diffs = {b: round(g[b]["tll_up"] - want_eng[b], 9) for b in BAND_F}
        check("B32 KNOWN, DOCUMENTED difference: in stat_summary's default 'nothing' mode the data's limit is read as the datasheet spec, so with no typed spec its TLL is lower than the assessment's (which starts from the stored SPEC) by exactly the stored uncertainty per band (%s)" % diffs,
              diffs == {"Low": -1.0, "Mid": -2.3, "High": -1.0, "Top": -1.5}, diffs)

    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    br.close()
    pw.stop()
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
