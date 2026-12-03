r"""qa_assess_stage7a.py -- v4.0 stage 7a: process capability (Cpk with a unit-bootstrap interval), engine + report panel.

Layers, each against something the code under test did not produce:
  * the arithmetic (mean, sd, Cpk, the interval's rank indices) vs EXACT-fraction oracles, including no-spread cases and signs;
  * the bootstrap interval vs a simulation of a known population (coverage near nominal) -- with a deliberately wrong interval
    that must FAIL the same check (teeth), and determinism of the seeded generator;
  * capability() on hand-built unit tables whose answers are known by construction (removals excluded, too few units, no spread,
    every verdict);
  * capability() on the REAL engine output vs margins computed from the fixture's own generator (assess_fixtures), with and
    without removals;
  * the page's JavaScript vs capability() in a real browser (3 scenarios x 3 removal sets x 4 targets, a no-spread slice, a
    slice with one unit left), the DOM vs the computed numbers, the typed target, persistence, Reset, the job's cpk_target.
Honest-exits 3 when no browser is available. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
import math
import random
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
        print("  FAIL  %s -- %s" % (desc, str(detail)[:500]))


def close(a, b, tol=1e-9):
    if a is None or b is None:
        return a is None and b is None
    if math.isinf(a) or math.isinf(b):
        return a == b
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def frac_stats(vals):
    """Exact mean and sample variance of a list of numbers (as Fractions) -> (mean, var)."""
    fs = [Fraction(v) for v in vals]
    n = len(fs)
    m = sum(fs) / n
    return m, sum((f - m) ** 2 for f in fs) / (n - 1)


def exact_cpk(vals):
    m, var = frac_stats(vals)
    if var == 0:
        return math.inf if m > 0 else (-math.inf if m < 0 else 0.0)
    return float(m) / (3.0 * math.sqrt(float(var)))


def unit_table(slices):
    """slices: {key: [(margin, removed), ...]} -> an engine.evaluate-shaped result (just what capability() reads)."""
    sl, units = [], []
    for key, us in slices.items():
        sl.append({"key": key, "slice": {"Band": key}})
        for i, (m, rm) in enumerate(us):
            units.append({"key": key, "slice": {"Band": key}, "serial": "U%d" % i, "margin": m, "removed": rm, "passed": m >= 0})
    return {"slices": sl, "units": units, "min_units": 6}


def run():
    from padb_assess import capability as CAP
    from padb_assess import samplesize as SS

    # ------------------------------------------------------------------ arithmetic vs exact fractions
    rnd = random.Random(7)
    bad = []
    for _ in range(300):
        n = rnd.randint(2, 40)
        vals = sorted(round(rnd.uniform(-5, 20), rnd.randint(0, 6)) for _i in range(n))
        m, s = SS.mean_sd(vals)
        fm, fv = frac_stats(vals)
        if not (close(m, float(fm), 1e-12) and close(s, math.sqrt(float(fv)), 1e-12)):
            bad.append((vals[:4], m, s))
        c = CAP.cpk_value(m, s) if s > 0 else None
        e = exact_cpk(vals)
        if c is not None and not close(c, e, 1e-10):
            bad.append(("cpk", vals[:4], c, e))
    check("C1 mean, sd and Cpk == exact-fraction oracles on 300 random samples (n 2-40, mixed signs and precision)", not bad, bad[:2])
    check("C2 no spread: +inf for a positive mean, -inf for a negative, 0 for a zero mean; the sign of the mean is the sign of Cpk",
          CAP.cpk_value(2.0, 0.0) == math.inf and CAP.cpk_value(-2.0, 0.0) == -math.inf and CAP.cpk_value(0.0, 0.0) == 0.0
          and CAP.cpk_value(3.0, 1.0) == 1.0 and CAP.cpk_value(-3.0, 1.0) == -1.0 and CAP.cpk_value(1.5, 0.5) == 1.0)
    bad = []
    for B in (2000, 500, 1000, 137):
        for pct in range(50, 100):
            for c in (pct / 100.0, (pct + 0.5) / 100.0):
                if c >= 1.0:
                    continue
                h = math.floor(100 * c + 0.5)
                il, iu = CAP.interval_indices(c, B)
                el = math.ceil(Fraction(B * (100 - h), 200)) - 1
                eu = math.ceil(Fraction(B * (100 + h), 200)) - 1
                if (il, iu) != (el, eu):
                    bad.append((B, c, il, iu, el, eu))
    check("C3 the interval's rank indices == exact ceil(B(100 -/+ h)/200) - 1 for 4 values of B x 100 confidences", not bad, bad[:3])
    check("C3b 90%% of 2000 resamples -> ranks 99 and 1899 (the 5th and 95th percentile, nearest rank)", CAP.interval_indices(0.90, 2000) == (99, 1899))

    # ------------------------------------------------------------------ the bootstrap against a known population
    def coverage(conf_used, reps=300, n=40, mu=3.0, sigma=1.0, B=400, seed0=100):
        true_cpk = mu / (3 * sigma)
        rng = random.Random(seed0)
        hit = 0
        for r in range(reps):
            sample = [rng.gauss(mu, sigma) for _ in range(n)]
            b = CAP.bootstrap_cpk(sample, conf_used, B=B, seed=1000 + r)
            hit += 1 if b["lo"] <= true_cpk <= b["hi"] else 0
        return hit / reps
    cov = coverage(0.90)
    check("C4 the 90%% interval covers the true Cpk (1.0, normal population, n = 40, 300 simulated studies) in %.0f%% of them (nominal 90; a percentile bootstrap is a little narrow)" % (100 * cov), 0.80 <= cov <= 0.97, cov)
    cov_wrong = coverage(0.50)
    check("C4t TEETH: an interval built at 50%% confidence fails the same coverage window (%.0f%%)" % (100 * cov_wrong), not (0.80 <= cov_wrong <= 0.97), cov_wrong)
    s1 = [1.0, 2.5, 3.1, 4.0, 5.2, 2.2, 3.3]
    b1 = CAP.bootstrap_cpk(s1, 0.9)
    b2 = CAP.bootstrap_cpk(list(reversed(s1)), 0.9)
    b3 = CAP.bootstrap_cpk(s1, 0.9, seed=99)
    check("C5 the seeded bootstrap is deterministic, independent of input order (units are sorted first), and the seed matters",
          b1 == b2 and b1 != b3 and b1["lo"] < b1["hi"], (b1, b3))
    wide = CAP.bootstrap_cpk(s1, 0.99)
    narrow = CAP.bootstrap_cpk(s1, 0.60)
    check("C5b a higher confidence gives a wider interval (99%% [%.2f, %.2f] contains 60%% [%.2f, %.2f])" % (wide["lo"], wide["hi"], narrow["lo"], narrow["hi"]),
          wide["lo"] <= narrow["lo"] and wide["hi"] >= narrow["hi"])
    try:
        CAP.bootstrap_cpk([1.0], 0.9)
        one_ok = False
    except ValueError:
        one_ok = True
    check("C5c one unit is refused, not answered", one_ok)

    # ------------------------------------------------------------------ hand-built tables
    marg = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    t = unit_table({"A": [(m, False) for m in marg] + [(-50.0, True)], "B": [(2.0, False)], "C": [(4.0, False)] * 6,
                    "D": [(-1.0, False), (-2.0, False), (-3.0, False), (-2.5, False), (-1.5, False), (-2.2, False)]})
    cap = CAP.capability(t, confidence=0.90, cpk_target=1.33)
    rows = {r["key"]: r for r in cap["slices"]}
    check("C6 the removed unit is excluded (n = 6 of 7), Cpk == the exact value for 1..6 (0.6236)", rows["A"]["n"] == 6 and rows["A"]["n_collected"] == 7
          and close(rows["A"]["cpk"], exact_cpk(marg)) and close(rows["A"]["cpk"], 3.5 / (3 * math.sqrt(3.5))), rows["A"])
    check("C6b one unit -> nodata, no number", rows["B"]["status"] == "nodata" and rows["B"]["cpk"] is None and rows["B"]["verdict"] == "nodata" and rows["B"]["inconclusive"])
    check("C6c identical margins -> zero_spread, Cpk undefined (not infinity)", rows["C"]["status"] == "zero_spread" and rows["C"]["cpk"] is None and rows["C"]["verdict"] == "zero_spread")
    check("C6d a failing population has a NEGATIVE Cpk and the verdict is below", rows["D"]["cpk"] < 0 and rows["D"]["verdict"] == "below" and rows["D"]["hi"] < 0.5, rows["D"])
    a = rows["A"]
    check("C6e the interval brackets the estimate for the 1..6 sample", a["lo"] < a["cpk"] < a["hi"], a)
    lo_t, mid_t, hi_t = a["lo"] * 0.5, (a["lo"] + a["cpk"]) / 2.0, a["cpk"] * 2.0
    v = {tt: {r["key"]: r["verdict"] for r in CAP.capability(t, 0.90, tt)["slices"]}["A"] for tt in (lo_t, mid_t, hi_t)}
    check("C7 verdicts: target under the lower end -> capable; between the lower end and the estimate -> not_demonstrated; above the estimate -> below",
          v[lo_t] == "capable" and v[mid_t] == "not_demonstrated" and v[hi_t] == "below", v)
    check("C7b a lower end exactly AT the target is capable (>=)", CAP.verdict(1.5, 1.33, 1.33) == "capable" and CAP.verdict(1.5, 1.3299, 1.33) == "not_demonstrated"
          and CAP.verdict(1.2, 1.0, 1.33) == "below" and CAP.verdict(None, None, 1.33, "nodata") == "nodata")
    for args in ((0.0, 1.33), (1.0, 1.33), (0.9, 0.0), (0.9, -1.0)):
        try:
            CAP.capability(t, *args)
            ok = False
        except ValueError:
            ok = True
        check("C8 capability(confidence=%s, target=%s) is refused" % args, ok)

    # ------------------------------------------------------------------ real engine vs the fixture's generator
    import assess_fixtures as A
    from padb_assess import engine as E
    from padb_assess.job import load_assess_job
    d = Path(tempfile.mkdtemp(prefix="assess7a_"))
    paths = A.write_all(d, with_unc=True, with_station=True)
    cfg, _ = load_assess_job(paths["job"])
    frame, _ = E.load_frame(cfg)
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
    R_CAST = [("US003", {}), ("US004", {"Band": "High"}), ("US005", {"Mode": "2"})]

    def oracle_rows(removed):
        out = {}
        for (serial, band, mode), m in ORACLE.items():
            key = json.dumps({"Band": band, "Mode": mode}, sort_keys=True, separators=(",", ":"))
            gone = any(s == serial and all({"Band": band, "Mode": mode}.get(k) == vv for k, vv in sl.items()) for s, sl in removed)
            out.setdefault(key, []).append((m, gone))
        return out
    for rname, rm in (("no removals", []), ("three removals", R_CAST)):
        res = E.evaluate(frame, U0, removed=rm, min_units=A.MIN_UNITS)
        cap = CAP.capability(res, 0.90, 1.33)
        orc = oracle_rows(rm)
        bad = []
        for r in cap["slices"]:
            kept = [m for m, gone in orc[r["key"]] if not gone]
            if r["n"] != len(kept) or r["n_collected"] != len(orc[r["key"]]):
                bad.append((r["key"], "n", r["n"], len(kept)))
                continue
            e = exact_cpk(kept) if (len(kept) >= 2 and frac_stats(kept)[1] != 0) else None      # no spread -> no number (status zero_spread)
            if (e is None) != (r["cpk"] is None) or (e is not None and not close(r["cpk"], e, 1e-9)):
                bad.append((r["key"], r["cpk"], e))
        check("C9 engine -> capability: every slice's Cpk == the exact value from the fixture generator's margins (%s; %d slices)" % (rname, len(cap["slices"])),
              not bad and len(cap["slices"]) == len(orc), bad[:3])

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
        dd = d.parent / ("assess7a_" + name)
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

    page_path = Path(build_report(cfg)["written"])
    pg, errs = open_page(page_path)
    check("P1 the page loads with no script error and has the Process capability section", errs == [] and "Process capability" in pg.inner_text("main"), errs)
    check("P2 the job's default target (1.33) is embedded and shown as the box's placeholder, the claim line names the confidence",
          pg.evaluate("ASSESS_META.cpk_target") == 1.33 and pg.get_attribute("#cap_target", "placeholder") == "1.33" and "90% confidence" in pg.inner_text("#cap_cr"))

    def set_removals(p, rm):
        p.evaluate("""rm => { const st = PADB_ASSESS.state(); st.decisions.length = 0;
            rm.forEach(r => st.decisions.push({serial: r[0], slice: r[1], action: 'remove', reason: 'qa', evidence: {}, source: 'manual', approved: true, by: 'qa', when: '2026-01-01'}));
            PADB_ASSESS.refresh(); }""", [list(r) for r in rm])

    def cap_eq(js, py):
        why = []
        if [r["key"] for r in js["slices"]] != [r["key"] for r in py["slices"]]:
            return ["slice order"]
        for a, b in zip(js["slices"], py["slices"]):
            if (a["n"], a["n_collected"], a["n_units"], a["status"], a["verdict"], a["inconclusive"]) != (b["n"], b["n_collected"], b["n_units"], b["status"], b["verdict"], b["inconclusive"]):
                why.append(a["key"] + " counts/verdict %s %s" % ((a["status"], a["verdict"]), (b["status"], b["verdict"])))
            for k in ("mean", "s", "cpk", "lo", "hi"):
                if not close(a[k], b[k], 1e-12):
                    why.append("%s %s %r %r" % (a["key"], k, a[k], b[k]))
        return why

    SCEN = [("stored", {"uncertainty": "stored"}), ("loose", {"spec_hi": -40.0, "uncertainty": {"mode": "total", "value": 0.0}}),
            ("tight", {"spec_hi": -70.0, "uncertainty": {"mode": "total", "value": 0.0}})]
    bad = []
    seen = set()
    for sname, sc in SCEN:
        pg.evaluate("sc => { const st = PADB_ASSESS.state(); Object.assign(st.scen[st.cur], {spec_hi: null, spec_lo: null, ranges: []}, sc); PADB_ASSESS.refresh(); }", sc)
        for rname, rm in (("none", []), ("cast", R_CAST), ("thin", [(u, {"Band": "High", "Mode": "1"}) for u in ("US006", "US007", "US008", "US009", "US010", "US011")])):
            set_removals(pg, rm)
            for tgt in ("", "0.5", "1.33", "3"):
                pg.fill("#cap_target", tgt)
                js = pg.evaluate("PADB_ASSESS.capability()")
                r = E.evaluate(frame, sc, removed=rm, min_units=A.MIN_UNITS)
                py = CAP.capability(r, 0.90, float(tgt) if tgt else 1.33)
                why = cap_eq(js, py)
                seen |= {x["verdict"] for x in py["slices"]}
                if why:
                    bad.append((sname, rname, tgt, why[:3]))
    check("P3 the page's capability == capability() for 3 scenarios x 3 removal sets x 4 targets (n, counts, mean, sd, Cpk, interval to 1e-12, verdict, status)", not bad, bad[:3])
    check("P3b the comparison exercises more than one verdict (%s)" % sorted(seen), len(seen) >= 3 and "below" in seen, seen)

    # DOM == computed
    pg.evaluate("sc => { const st = PADB_ASSESS.state(); Object.assign(st.scen[st.cur], {spec_hi: null, spec_lo: null, ranges: []}, sc); PADB_ASSESS.refresh(); }", SCEN[1][1])
    set_removals(pg, [])
    pg.fill("#cap_target", "")
    js = pg.evaluate("PADB_ASSESS.capability()")
    texts = pg.evaluate("[...document.querySelectorAll('#cap_tbody tr')].map(r => [...r.children].map(c => c.textContent))")
    bad = []
    if len(texts) != len(js["slices"]):
        bad.append(("rows", len(texts), len(js["slices"])))
    for tr, r in zip(texts, js["slices"]):
        want_cpk = "%.2f" % r["cpk"] if r["cpk"] is not None and math.isfinite(r["cpk"]) else ("> 100" if r["cpk"] == math.inf else ("" if r["cpk"] is None else "< -100"))
        if tr[4] != want_cpk or tr[1].split(" ")[0] != str(r["n"]) or tr[0] == "":
            bad.append((tr, r["cpk"]))
    check("P4 the table has one row per slice and shows each slice's Cpk to 2 places and its unit count (%d rows)" % len(texts), not bad and len(texts) == len(js["slices"]), bad[:2])
    pg.fill("#cap_target", "50")
    cells = pg.evaluate("[...document.querySelectorAll('#cap_tbody tr td:last-child')].map(c => c.textContent)")
    check("P5 a typed target of 50 turns every verdict to 'below target' (or no number) and a blank box restores the job's 1.33",
          all(c in ("below target", "needs 2+ units", "no spread (Cpk undefined)") for c in cells)
          and (pg.fill("#cap_target", "") or True) and pg.evaluate("PADB_ASSESS.capability().target") == 1.33, cells[:3])
    pg.fill("#cap_target", "2.5")
    pg.wait_for_timeout(100)
    pg2 = pg.context.new_page()
    errs2 = []
    pg2.on("pageerror", lambda e: errs2.append(str(e)))
    pg2.goto(url(page_path))
    pg2.wait_for_timeout(400)
    check("P6 the typed target survives a reload (browser state)", pg2.input_value("#cap_target") == "2.5" and pg2.evaluate("PADB_ASSESS.capability().target") == 2.5 and errs2 == [])
    pg2.close()
    pg.fill("#cap_target", "2.5")
    pg.click("#btn_reset")
    pg.wait_for_timeout(200)
    check("P7 Reset clears the typed target back to the job's value", pg.input_value("#cap_target") == "" and pg.evaluate("PADB_ASSESS.capability().target") == 1.33)
    pg.fill("#cap_target", "-3")
    check("P7b a non-positive typed target is ignored (the job's target stays in force)", pg.evaluate("PADB_ASSESS.capability().target") == 1.33)

    # no-spread slice and a one-unit slice
    def flat_top(f):
        rows = f.rows
        for i in rows.index:
            if A.band_of(rows.at[i, "x"]) == "Top":
                rows.at[i, "v"] = -70.0
    c2, out2, fr2 = make("flat", patch=flat_top)
    pgf, errf = open_page(Path(out2["written"]))
    TOP = lambda m: json.dumps({"Band": "Top", "Mode": m}, sort_keys=True, separators=(",", ":"))
    for rname, rm, want in (("none", [], {TOP("1"): "zero_spread", TOP("2"): "zero_spread"}),
                            ("two of three Top units removed in mode 1", [("US001", {"Band": "Top", "Mode": "1"}), ("US002", {"Band": "Top", "Mode": "1"})],
                             {TOP("1"): "nodata", TOP("2"): "zero_spread"}),
                            ("all Top units removed in mode 1", [(u, {"Band": "Top", "Mode": "1"}) for u in A.TOP_SERIALS], {TOP("2"): "zero_spread"})):
        set_removals(pgf, rm)
        js = pgf.evaluate("PADB_ASSESS.capability()")
        py = CAP.capability(E.evaluate(fr2, U0, removed=rm, min_units=A.MIN_UNITS), 0.90, 1.33)
        sts = {r["key"]: r["status"] for r in py["slices"]}
        jst = {r["key"]: r["status"] for r in js["slices"]}
        check("P8 (%s) the page == capability(), and the Top slices read %s" % (rname, want), not cap_eq(js, py) and all(sts.get(k) == v and jst.get(k) == v for k, v in want.items())
              and (TOP("1") in want or TOP("1") not in jst), (cap_eq(js, py), sts, jst))
    set_removals(pgf, [])
    rows_dom = pgf.evaluate("[...document.querySelectorAll('#cap_tbody tr')].map(r => [...r.children].map(c => c.textContent))")
    top = [r for r in rows_dom if "Top" in r[0]]
    check("P8c a no-spread slice shows NO Cpk number and says so in the verdict column", len(top) == 2 and all(r[4] == "" and r[6] == "no spread (Cpk undefined)" for r in top), top)
    check("P9 no script errors on the flat-slice page", errf == [], errf)

    # the job's own target
    c3, out3, fr3 = make("target", extra={"cpk_target": 2.0})
    pg3, e3 = open_page(Path(out3["written"]))
    jt = pg3.evaluate("PADB_ASSESS.capability()")
    pt = CAP.capability(E.evaluate(fr3, U0, min_units=A.MIN_UNITS), 0.90, 2.0)
    check("P10 a job's cpk_target (2.0) reaches the page: embedded, shown, and the verdicts are those of capability(target=2.0)",
          pg3.evaluate("ASSESS_META.cpk_target") == 2.0 and pg3.get_attribute("#cap_target", "placeholder") == "2" and not cap_eq(jt, pt) and e3 == [], (cap_eq(jt, pt), e3))
    # resamples with no spread (infinite Cpk) inside the sorted bootstrap: two Top units alike, one different (n = 3 -> ~30% of resamples are all-alike)
    def peaked_top(f):
        rows = f.rows
        for i in rows.index:
            if A.band_of(rows.at[i, "x"]) == "Top":
                rows.at[i, "v"] = -66.0 if rows.at[i, "serial"] == "US003" else -70.0
    c4, out4, fr4 = make("peaked", patch=peaked_top)
    pg4, e4 = open_page(Path(out4["written"]))
    js4 = pg4.evaluate("PADB_ASSESS.capability()")
    py4 = CAP.capability(E.evaluate(fr4, U0, min_units=A.MIN_UNITS), 0.90, 1.33)
    top4 = [r for r in py4["slices"] if "Top" in r["key"]]
    check("P11 a slice whose resamples often have NO spread (infinite Cpk in the sorted bootstrap): page == capability(), interval ends included (%s)" % [(r["lo"], r["hi"]) for r in top4],
          not cap_eq(js4, py4) and len(top4) == 2 and any(math.isinf(r["hi"]) for r in top4) and e4 == [], (cap_eq(js4, py4), top4))

    # a target exactly AT the interval's lower end is capable, in the page as in the module
    r0 = [r for r in CAP.capability(E.evaluate(frame, U0, min_units=A.MIN_UNITS), 0.90, 1.33)["slices"] if r["lo"] is not None and math.isfinite(r["lo"])][0]
    pg.fill("#cap_target", repr(r0["lo"]))
    jv = {r["key"]: r["verdict"] for r in pg.evaluate("PADB_ASSESS.capability()")["slices"]}
    pv = {r["key"]: r["verdict"] for r in CAP.capability(E.evaluate(frame, U0, min_units=A.MIN_UNITS), 0.90, r0["lo"])["slices"]}
    check("P12 a typed target exactly equal to a slice's lower end gives 'capable' in the page and in capability() (>=, not >)", jv[r0["key"]] == "capable" and pv[r0["key"]] == "capable" and jv == pv, (jv[r0["key"]], pv[r0["key"]]))
    pg.fill("#cap_target", "")

    # a confidence whose percent is not exact in binary (0.57 * 100 = 56.99999999999999): the rank must round, not truncate
    c5, out5, fr5 = make("conf57", extra={"confidence": 0.57})
    pg5, e5 = open_page(Path(out5["written"]))
    js5 = pg5.evaluate("PADB_ASSESS.capability()")
    py5 = CAP.capability(E.evaluate(fr5, U0, min_units=A.MIN_UNITS), 0.57, 1.33)
    check("P13 a job confidence of 0.57: the page's interval == capability(confidence=0.57) (rounds 56.99999999999999 to 57 like the module)", not cap_eq(js5, py5) and js5["confidence"] == 0.57 and e5 == [], cap_eq(js5, py5))
    br.close()
    pw.stop()
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(run())
