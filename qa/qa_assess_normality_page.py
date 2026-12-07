r"""qa_assess_normality_page.py -- v4.0: the report page's "Normality of margins" section (a JS port of padb_assess.normality).

Layers, each against something the code under test did not produce:
  * the page's Shapiro-Wilk W and p vs `scipy.stats.shapiro` (random normal / skewed / tied / heavy-tailed samples, n = 3 .. 1000,
    including the n = 3, n <= 11 and n > 11 branches of the p-value), skew / excess kurtosis vs scipy (bias=False), its normal
    quantile vs `statistics.NormalDist.inv_cdf`;
  * the page's per-slice table vs `normality.check_normality` on the fixture (no removal, then an approved removal: kept and all differ);
  * the `flips` rule and the low-power note on a slice built to flip, in the page;
  * the DOM: one row per slice, verdict text, section and note present, the Cpk note now points at it, Q-Q svgs drawn;
  * annotate-only: refreshing the section leaves the decisions and the yield numbers untouched; no script error on any page.
Honest-exits 3 when no browser is available. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import math
import random
import sys
import tempfile
from pathlib import Path
from statistics import NormalDist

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


def close(a, b, tol):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def run():
    import assess_fixtures as A
    from padb_assess import normality as N
    from padb_assess.job import load_assess_job
    from padb_assess.report import build_report
    from scipy import stats

    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = pw.chromium.launch()
    except Exception as exc:
        print("  SKIP (browser tier): %s" % exc)
        print("PASS=%d FAIL=%d" % (PASS, FAIL))
        return 3
    BS = chr(92)
    d = Path(tempfile.mkdtemp(prefix="assessnorm_"))
    pp = A.write_all(d, with_unc=True, with_station=True)
    cfg, _ = load_assess_job(pp["job"])
    out = build_report(cfg)

    def open_page(path):
        ctx = br.new_context()
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("dialog", lambda dl: dl.accept())
        pg.goto("file:///" + str(path).replace(BS, "/"))
        pg.wait_for_timeout(500)
        return pg, errs

    pg, errs = open_page(out["written"])

    # ---------------------------------------------------------------- Shapiro-Wilk vs scipy
    rnd = random.Random(5)
    samples = []
    for n in (3, 4, 5, 6, 7, 8, 11, 12, 13, 20, 31, 50, 99, 250, 1000):
        samples.append([rnd.gauss(0, 1) for _ in range(n)])
        samples.append([math.exp(rnd.gauss(0, 0.8)) for _ in range(n)])
        samples.append([float(round(rnd.gauss(0, 2))) for _ in range(n)])                 # heavy ties
        samples.append([rnd.choice((-1.0, 1.0)) + rnd.gauss(0, 0.2) for _ in range(n)])   # bimodal
        samples.append([rnd.paretovariate(2.5) for _ in range(n)])
    samples = [s for s in samples if len(set(s)) > 1]
    js = pg.evaluate("xs => xs.map(v => PADB_ASSESS.swilk(v))", samples)
    bad = []
    for s, j in zip(samples, js):
        w, p = stats.shapiro(s)
        n = len(s)
        sk = float(stats.skew(s, bias=False))
        ku = float(stats.kurtosis(s, bias=False)) if n >= 4 else None
        if not (close(j["W"], float(w), 1e-9) and close(j["p"], float(p), 1e-7) and close(j["skew"], sk, 1e-9) and close(j["kurt"], ku, 1e-8) and j["n"] == n):
            bad.append((n, j["W"], float(w), j["p"], float(p), j["skew"], sk, j["kurt"], ku))
    check("S1 the page's W, p, skew and excess kurtosis == scipy on %d samples (n = 3..1000, ties, bimodal, heavy-tailed)" % len(samples), not bad, bad[:2])
    pys = [N.describe(s) for s in samples]
    check("S1b ...and == the Python module's describe() (verdict, every number)",
          all(j["verdict"] == q["verdict"] and close(j["W"], q["W"], 1e-9) and close(j["p"], q["p"], 1e-7) for j, q in zip(js, pys)))
    verd = {j["verdict"] for j in js}
    check("S1c teeth: the sample set reaches both verdicts (so a verdict that always says one thing cannot pass)", {"not_normal", "no_evidence_against"} <= verd, verd)
    check("S2 edge cases: <3 -> too_few, constant -> zero_spread, NaN / inf / null dropped",
          pg.evaluate("[PADB_ASSESS.swilk([1,2]).verdict, PADB_ASSESS.swilk([2,2,2,2]).verdict, PADB_ASSESS.swilk([1,NaN,2,Infinity,3,null,4,6]).n]") == ["too_few", "zero_spread", 5])
    ps = [1e-9, 1e-4, 0.01, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99, 0.9999]
    nd = NormalDist()
    got = pg.evaluate("ps => ps.map(p => PADB_ASSESS.ppf(p))", ps)
    check("S3 the page's normal quantile == NormalDist.inv_cdf to 1e-10 (1e-9 .. 0.9999)", all(abs(a - nd.inv_cdf(p)) < 1e-10 for a, p in zip(got, ps)), got)

    # ---------------------------------------------------------------- the table vs the module, no removal and with one
    def compare(jsn, py):
        why = []
        if [r["key"] for r in jsn["rows"]] != [r["slice"] and r["key"] for r in py["rows"]] if False else False:
            pass
        if len(jsn["rows"]) != len(py["rows"]):
            return ["row count"]
        for a, b in zip(jsn["rows"], py["rows"]):
            for which in ("kept", "all"):
                x, y = a[which], b[which]
                if x["n"] != y["n"] or x["verdict"] != y["verdict"]:
                    why.append((b["slice"], which, x["n"], y["n"], x["verdict"], y["verdict"]))
                for f, t in (("W", 1e-9), ("p", 1e-7), ("skew", 1e-9), ("kurt", 1e-8)):
                    if not close(x[f], y[f], t):
                        why.append((b["slice"], which, f, x[f], y[f]))
            if a["flips"] != b["flips"] or a["removed"] != b["removed"] or a["note"] != b["note"]:
                why.append((b["slice"], "flips/removed/note", a["flips"], b["flips"], a["removed"], b["removed"], a["note"], b["note"]))
            if len(a["qq"]) != len(b["qq_kept"]) or any(abs(p[0] - q[0]) > 1e-12 or abs(p[1] - q[1]) > 1e-12 for p, q in zip(a["qq"], b["qq_kept"])):
                why.append((b["slice"], "qq"))
        return why

    from padb_assess import engine as E
    from padb_assess.formats import approved_removals, load_json
    frame, _ = E.load_frame(cfg)
    sdoc, _ = load_json(cfg["scenarios_file"], "scenarios")
    from padb_assess.recommend import pick_scenario
    name, sc = pick_scenario(sdoc)
    sc = sdoc["scenarios"][name] if isinstance(sc, str) or sc is None else sc
    ev0 = E.evaluate(frame, sc, min_units=A.MIN_UNITS)
    py0 = N.check_normality(ev0)
    jn0 = pg.evaluate("PADB_ASSESS.normality()")
    w0 = compare(jn0, py0)
    check("T1 the page's normality table == check_normality() on the fixture, no removals (every slice, kept and all, every number, the Q-Q points)", not w0 and len(jn0["rows"]) == len(py0["rows"]) > 1, w0[:2])
    ser = frame.rows["serial"].astype(str).iloc[0]
    for u in ev0["units"]:
        if u["margin"] is not None and u["margin"] == min(x["margin"] for x in ev0["units"] if x["key"] == u["key"] and x["margin"] is not None):
            ser = u["serial"]
            break
    pg.evaluate("""s => { const st = PADB_ASSESS.state(); st.decisions.length = 0;
        st.decisions.push({serial: s, slice: {}, action: 'remove', reason: 'qa', evidence: {}, source: 'manual', approved: true, by: 'qa', when: '2026-01-01'}); PADB_ASSESS.refresh(); }""", ser)
    ev1 = E.evaluate(frame, sc, removed=[(ser, {})], min_units=A.MIN_UNITS)
    py1 = N.check_normality(ev1)
    jn1 = pg.evaluate("PADB_ASSESS.normality()")
    w1 = compare(jn1, py1)
    check("T2 with an approved removal the page == check_normality(removed=...): kept n drops by one in each slice the unit was in, all n unchanged", not w1
          and any(a["kept"]["n"] < b["kept"]["n"] for a, b in zip(jn1["rows"], jn0["rows"])) and all(a["all"]["n"] == b["all"]["n"] for a, b in zip(jn1["rows"], jn0["rows"])), (w1[:2], ser))
    # ---------------------------------------------------------------- DOM
    rows_dom = pg.evaluate("[...document.querySelectorAll('#nm_tbody tr')].map(r => [r.className, ...[...r.children].map(c => c.textContent)])")
    svgs = pg.evaluate("document.querySelectorAll('#nm_tbody svg.qq').length")
    check("D1 one DOM row per slice, 13 columns each; Q-Q svg drawn for every slice with >= 3 spread units", len(rows_dom) == len(py1["rows"]) and all(len(r) == 14 for r in rows_dom)
          and svgs == sum(1 for r in py1["rows"] if len(r["qq_kept"]) >= 3 and r["qq_kept"][0][1] != r["qq_kept"][-1][1]), (len(rows_dom), svgs))
    txt = pg.inner_text("#nm_notes")
    check("D2 the note says 'no evidence against' is NOT evidence of normality, names the low-power rule and says it changes no verdict", "NOT evidence of normality" in txt and "fewer than 20 units" in txt and "changes no verdict" in txt, txt[:200])
    check("D3 the Cpk note points at the new section instead of saying no normality test is made", "no normality test is made here" not in pg.inner_text("#cap_notes") and "Normality section" in pg.inner_text("#cap_notes"))
    first = py1["rows"][0]
    check("D4 the first row shows its slice, kept n and the verdict wording", first["slice"].split("=")[-1] in rows_dom[0][1] and rows_dom[0][2] == str(first["kept"]["n"]), rows_dom[0])
    check("D5 slices under min_units after removal are grey ('inc')", all((r[0] == "inc") == (int(r[2]) < cfg.get("min_units_per_slice", 6)) for r in rows_dom), [r[:3] for r in rows_dom])
    # ---------------------------------------------------------------- flips + low power on a built slice
    res = pg.evaluate("""() => {
      const nd = [];
      for (let i = 1; i <= 29; i++) { let p = (i - 0.5) / 30, lo = -8, hi = 8; for (let k = 0; k < 80; k++) { const m = (lo + hi) / 2; if (0.5 * PADB_ASSESS.erfc(-m / Math.SQRT2) < p) lo = m; else hi = m; } nd.push(lo); }
      const L = PADB_ASSESS.last();
      const s0 = L.slices[0];
      s0.units = nd.map((m, i) => ({u: i, pts: 1, fails: 0, rm: false, mg: m, st: 'A', dt: 'd'}));
      s0.units.push({u: 99, pts: 1, fails: 1, rm: true, mg: -1000, st: 'A', dt: 'd'});
      L.slices.length = 1;
      return PADB_ASSESS.normality().rows[0];
    }""")
    check("F1 a slice that is normal only after the extreme unit is removed: kept = no evidence against, all = not normal, flips, note names the removed unit",
          res["kept"]["verdict"] == "no_evidence_against" and res["all"]["verdict"] == "not_normal" and res["flips"] is True and res["removed"] == 1 and "verdict differs with the 1 removed" in res["note"] and "low power" not in res["note"], res)
    low = pg.evaluate("""() => { const s0 = PADB_ASSESS.last().slices[0]; s0.units = s0.units.slice(0, 12).map(u => Object.assign({}, u, {rm: false})); return PADB_ASSESS.normality().rows[0]; }""")
    check("F2 under 20 units the row carries the low-power note and does not flip", "low power: 12 unit(s), under 20" in low["note"] and low["flips"] is False, low)
    # n = 3 exact p-value clipped at 0 (W = 0.75 is the minimum, raw formula can go negative)
    jj = pg.evaluate("xs => xs.map(v => PADB_ASSESS.swilk(v))", [[0.0, 0.0, 1.0], [0.0, 1.0, 1.0], [1.0, 1.0, 5.0]])
    check("S4 n = 3 at the W minimum: p never negative and == scipy", all(j["p"] >= 0 and close(j["p"], float(stats.shapiro(s)[1]), 1e-7) for j, s in zip(jj, [[0.0, 0.0, 1.0], [0.0, 1.0, 1.0], [1.0, 1.0, 5.0]])), jj)
    # Q-Q reference line == the module's (quartile index rounding differs between Python and JS unless mimicked)
    import re as _re
    badq = []
    for n in range(3, 41):
        smp = sorted(rnd.gauss(0, 1) for _ in range(n))
        pts = N.qq_points(smp)
        pyl = _re.findall(r"<line x1='([\d.]+)' y1='([\d.]+)' x2='([\d.]+)' y2='([\d.]+)'", N.qq_svg(pts, 110))
        jsl = _re.findall(r'<line x1="([\d.]+)" y1="([\d.]+)" x2="([\d.]+)" y2="([\d.]+)"', pg.evaluate("p => PADB_ASSESS.qqsvg(p)", [list(p) for p in pts]))
        if pyl != jsl:
            badq.append((n, pyl, jsl))
    check("Q1 the page's Q-Q reference line == qq_svg()'s for n = 3..40 (quartile index rounding included)", not badq, badq[:2])
    # low power is about the KEPT count
    lp = pg.evaluate("""() => { const L = PADB_ASSESS.last(), s0 = L.slices[0];
      const mk = (n, rm) => Array.from({length: n}, (_, i) => ({u: i, pts: 1, fails: 0, rm: false, mg: Math.sin(i + 1) * 3, st: 'A', dt: 'd'})).concat(rm ? [{u: 99, pts: 1, fails: 0, rm: true, mg: 0.5, st: 'A', dt: 'd'}] : []);
      s0.units = mk(19, true); const a = PADB_ASSESS.normality().rows[0].note;
      s0.units = mk(20, true); const b = PADB_ASSESS.normality().rows[0].note;
      return [a, b]; }""")
    check("F3 low power follows the KEPT count: 19 kept (20 collected) has the note, 20 kept has not", "low power: 19 unit(s)" in lp[0] and "low power" not in lp[1], lp)
    check("D6 the section heading is on the page", "Normality of margins" in pg.inner_text("main"))
    # ---------------------------------------------------------------- annotate only
    pg2, e2 = open_page(out["written"])
    before = pg2.evaluate("JSON.stringify([PADB_ASSESS.state().decisions, PADB_ASSESS.capability(), PADB_ASSESS.drift()])")
    pg2.evaluate("PADB_ASSESS.normality(); PADB_ASSESS.refresh();")
    after = pg2.evaluate("JSON.stringify([PADB_ASSESS.state().decisions, PADB_ASSESS.capability(), PADB_ASSESS.drift()])")
    check("A1 rendering / refreshing the normality section changes no decision, capability or drift number", before == after)
    check("A2 no script error on the page", errs == [] and e2 == [], (errs[:1], e2[:1]))
    br.close()
    pw.stop()
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(run())
