r"""qa_assess_stage4.py -- v4.0 stage 4: the interactive assessment report, in a REAL browser (docs/V4_PLAN.md section 5).

The page re-implements the engine's scenario arithmetic in JavaScript, so the proof is parity: for every scenario tried, the page's
slice results must equal padb_assess.engine.evaluate (the engine itself is proven against independent oracles in qa_assess_stage1),
the DOM table must equal what the page computed (plot == table), and every control is driven through the real input events and
must land on the engine's numbers. Honest-exits 3 when no browser is available. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
import math
import re
import sys
import tempfile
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


def close(a, b, tol=1e-9):
    if a is None or b is None:
        return (a is None or (isinstance(a, float) and math.isnan(a))) and (b is None or (isinstance(b, float) and math.isnan(b)))
    return abs(float(a) - float(b)) <= tol


def tally_eq(js, py):
    if (js["units"], js["units_fail"], js["points"], js["points_fail"], js["fail_units"]) != (py["units"], py["units_fail"], py["points"], py["points_fail"], py["fail_units"]):
        return False
    if not (close(js["unit_yield"], py["unit_yield"]) and close(js["point_yield"], py["point_yield"])):
        return False
    return all(close(a, b, 1e-8) for a, b in zip(js["ci"], py["ci"]))


def eval_eq(js, py):
    """js: page evaluate() result; py: engine.evaluate result. -> (ok, why)"""
    if [s["key"] for s in js["slices"]] != [s["key"] for s in py["slices"]]:
        return False, "slice keys/order differ: %s vs %s" % ([s["key"] for s in js["slices"]][:3], [s["key"] for s in py["slices"]][:3])
    for a, b in zip(js["slices"], py["slices"]):
        for side in ("collected", "cleaned"):
            if not tally_eq(a[side], b[side]):
                return False, "%s %s: %s vs %s" % (a["key"], side, {k: a[side][k] for k in ("units", "fail_units", "unit_yield")}, {k: b[side][k] for k in ("units", "fail_units", "unit_yield")})
        if a["n_removed"] != b["n_removed"] or a["inconclusive"] != b["inconclusive"]:
            return False, "%s removed/inconclusive" % a["key"]
    if len(js["unknown_removals"]) != len(py["unknown_removals"]):
        return False, "unknown removals %d vs %d" % (len(js["unknown_removals"]), len(py["unknown_removals"]))
    return True, ""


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
    from padb_assess import recommend as R
    from padb_assess.apply import apply_job
    from padb_assess.classify import classify
    from padb_assess.formats import approved_removals, validate_decisions
    from padb_assess.job import load_assess_job
    from padb_assess.report import build_report
    from padb_assess.stats import clopper_pearson

    root = Path(tempfile.mkdtemp(prefix="assess4_"))
    BS = chr(92)

    def url(p):
        return "file:///" + str(p).replace(BS, "/")

    def make(name="r", with_unc=True):
        d = root / name
        paths = A.write_all(d, with_unc=with_unc)
        cfg, _ = load_assess_job(paths["job"])
        out = build_report(cfg)
        return cfg, paths, out

    cfg, paths, out = make()
    check("R1 the report builds from the fixture job with no problems", out["written"] and not [p for p in out["problems"] if p.startswith("error")], out["problems"])
    frame, _ = E.load_frame(cfg)
    page_path = Path(out["written"])

    def open_page(path=None, ctx=None):
        c = ctx or br.new_context()
        pg = c.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("dialog", lambda d: d.accept("scn-two") if d.type == "prompt" else d.accept())
        pg.goto(url(path or page_path))
        pg.wait_for_timeout(600)
        pg.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
        return pg, errs

    pg, errs = open_page()
    check("R2 the page loads without a script error and renders the yield table", errs == [] and pg.locator("#yield_tbody tr").count() == 8, errs)
    srcs = re.findall(r"<script>(.*?)</script>", page_path.read_text(encoding="utf-8"), re.S)
    check("R3 every script in the page parses (new Function)", all(pg.evaluate("s => { try { new Function(s); return true } catch(e) { return String(e) } }", s) is True for s in srcs))

    # ---- R4 parity of the page arithmetic with the engine
    RM = [("US004", {"Band": "High"}), ("US005", {"Mode": "2"}), ("US999", {}), ("US004", {"Band": "Top"})]
    SCN = {"stored": {"uncertainty": "stored"},
           "total0": {"uncertainty": {"mode": "total", "value": 0.0}},
           "total0.7": {"uncertainty": {"mode": "total", "value": 0.7}},
           "split": {"uncertainty": {"mode": "split", "mu": 0.4, "denv": 0.25, "gb": 0.05}},
           "tight7": {"uncertainty": {"mode": "total", "value": 7.0}},
           "spec-52": {"spec_hi": -52.0, "uncertainty": "stored"},
           "range": {"ranges": [{"lo": 300.0, "hi": 600.0, "upper": -58.0}], "uncertainty": "stored"},
           "range-overlap": {"ranges": [{"lo": 300.0, "hi": 600.0, "upper": -58.0}, {"lo": 570.0, "hi": 570.0, "upper": -40.0}], "uncertainty": "stored"},
           "range-unsorted": {"ranges": [{"lo": 570.0, "hi": 570.0, "upper": -40.0}, {"lo": 300.0, "hi": 600.0, "upper": -58.0}], "uncertainty": "stored"},
           "lower-only": {"spec_lo": -80.0, "uncertainty": "stored"},
           "lower-tight": {"spec_lo": -49.0, "uncertainty": {"mode": "total", "value": 0.5}},
           "spec+range+split": {"spec_hi": -50.0, "ranges": [{"lo": 600.0, "hi": 1000.0, "upper": -61.0, "lower": -90.0}], "uncertainty": {"mode": "split", "mu": 1.0, "denv": 0.5, "gb": 0.25}}}
    bad = []
    for name, sc in SCN.items():
        for rm in ([], RM):
            js = pg.evaluate("([sc, rm]) => PADB_ASSESS.evaluate(sc, rm.map(r => ({serial: r[0], slice: r[1]})))", [sc, [list(r) for r in rm]])
            py = E.evaluate(frame, sc, removed=rm, min_units=A.MIN_UNITS)
            ok, why = eval_eq(js, py)
            if not ok:
                bad.append((name, bool(rm), why))
    check("R4 the page's slice results == padb_assess.engine.evaluate for %d scenarios x {no removals, 4 removals incl. 2 that match nothing}: units, failing units, unit / point yield, CI, removed, inconclusive, order" % len(SCN), not bad, bad[:2])
    # boundary scenarios built from the data itself
    import numpy as _np
    _va = frame.rows["v"].to_numpy(dtype=float)
    vv = _np.sort(_np.unique(_va[_np.isfinite(_va)]))
    bnd = {"lower-eq": {"spec_lo": float(vv[3]), "uncertainty": {"mode": "total", "value": 0.0}},
           "upper-eq": {"spec_hi": float(vv[-4]), "uncertainty": {"mode": "total", "value": 0.0}}}
    for _t in vv[::-1]:
        _sc = {"spec_hi": float(_t), "uncertainty": {"mode": "total", "value": 0.0}}
        _r = pg.evaluate("sc => PADB_ASSESS.evaluate(sc, [])", _sc)
        if any(u["fails"] == 1 for s_ in _r["slices"] for u in s_["units"]):
            bnd["one-point-fails"] = _sc
            break
    bad2 = []
    for name, sc in bnd.items():
        js = pg.evaluate("sc => PADB_ASSESS.evaluate(sc, [])", sc)
        ok, why = eval_eq(js, E.evaluate(frame, sc, min_units=A.MIN_UNITS))
        if not ok:
            bad2.append((name, why))
    one = pg.evaluate("sc => PADB_ASSESS.evaluate(sc, [])", bnd.get("one-point-fails", {"uncertainty": "stored"}))
    check("R4b a value exactly ON the lower / upper limit passes, and a unit with exactly ONE failing point fails its slice (page == engine; one-point case has %d failing unit(s))" % sum(s["collected"]["units_fail"] for s in one["slices"]),
          not bad2 and "one-point-fails" in bnd and sum(s["collected"]["units_fail"] for s in one["slices"]) >= 1, bad2)
    # inconclusive threshold: a 12-unit slice cleaned to exactly min_units (6) is conclusive, to 5 is not
    sl_units = sorted({str(s) for s in frame.rows["serial"] if str(s) in ("US%03d" % i for i in range(1, 13))})
    rm6 = [(u, {"Band": "High", "Mode": "1"}) for u in sl_units[:6]]
    rm7 = [(u, {"Band": "High", "Mode": "1"}) for u in sl_units[:7]]
    bad3 = []
    for rmx in (rm6, rm7):
        js = pg.evaluate("rm => PADB_ASSESS.evaluate({uncertainty:'stored'}, rm.map(r => ({serial: r[0], slice: r[1]})))", [list(r) for r in rmx])
        py = E.evaluate(frame, {"uncertainty": "stored"}, removed=rmx, min_units=A.MIN_UNITS)
        ok, why = eval_eq(js, py)
        hi1 = [s for s in js["slices"] if s["key"] == '{"Band":"High","Mode":"1"}']
        bad3.append((len(rmx), ok, why, hi1[0]["inconclusive"] if hi1 else None))
    check("R4c cleaned to exactly min_units (6) is conclusive, to 5 is inconclusive -- page == engine", bad3[0][1] and bad3[1][1] and bad3[0][3] is False and bad3[1][3] is True, bad3)
    # limit-first: a spec that is NOT limit + uncertainty must leave the data's own limit in force
    import padb_assess.report as _rep
    real_load = _rep.load_frame

    def skewed(c):
        f, pr = real_load(c)
        f.rows["spec_hi"] = f.rows["spec_hi"] + 1.0
        return f, pr
    _rep.load_frame = skewed
    try:
        cfg_s, _p, _o = make("rskew")
        osk = Path(_o["written"])
    finally:
        _rep.load_frame = real_load
    fsk, _ = E.load_frame(cfg_s)
    fsk.rows["spec_hi"] = fsk.rows["spec_hi"] + 1.0
    pgs, _e = open_page(osk, ctx=br.new_context())
    jss = pgs.evaluate("PADB_ASSESS.evaluate({uncertainty:'stored'}, [])")
    oks, whys = eval_eq(jss, E.evaluate(fsk, {"uncertainty": "stored"}, min_units=A.MIN_UNITS))
    check("R4d with a stored spec that differs from limit + uncertainty the page still judges against the data's own limit, as the engine does", oks, whys)
    # Clopper-Pearson grid
    worst = 0.0
    for conf in (0.80, 0.90, 0.99):
        for n in (1, 2, 5, 12, 40, 200):
            for k in sorted({0, 1, n // 2, max(0, n - 1), n}):
                a = pg.evaluate("([k, n, c]) => PADB_ASSESS.cp(k, n, c)", [k, n, conf])
                b = clopper_pearson(k, n, conf)
                worst = max(worst, abs(a[0] - b[0]), abs(a[1] - b[1]))
    check("R5 the page's Clopper-Pearson == scipy over 3 confidences x 6 n x k incl. 0 and n (max |diff| %.1e)" % worst, worst < 1e-8, worst)
    # bad scenarios throw instead of silently evaluating
    msgs = []
    for sc in ({"ranges": [{"lo": 5, "hi": 1, "upper": 1}]}, {"ranges": [{"lo": 1, "hi": 5}]}, {"uncertainty": {"mode": "total", "value": -1}}, {"uncertainty": {"mode": "split", "mu": 1, "denv": "", "gb": 0}}, {"spec_hi": "abc"}):
        msgs.append(pg.evaluate("sc => { try { PADB_ASSESS.evaluate(sc, []); return 'no error' } catch (e) { return e.message } }", sc))
    check("R6 invalid scenarios (reversed range, range with no limit, negative uncertainty, blank split part, non-numeric spec) are refused with a message", all(m != "no error" for m in msgs), msgs)

    # ---- R7 plot == table at the default scenario
    def table_rows(p):
        return [[c.strip() for c in r.split("\t")] for r in p.inner_text("#yield_tbody").split("\n") if r.strip()]

    def pct(v):
        return "n/a" if v is None else "%.1f%%" % (100 * v)
    py0 = E.evaluate(frame, {"uncertainty": "stored"}, min_units=A.MIN_UNITS)
    rows0 = table_rows(pg)
    ok = len(rows0) == len(py0["slices"])
    for r, s in zip(rows0, py0["slices"]):
        c = s["collected"]
        ok = ok and r[0] == ", ".join("%s=%s" % kv for kv in s["slice"].items()) and r[1] == str(c["units"]) and r[2].startswith(pct(c["unit_yield"])) and (pct(c["point_yield"]) in r)
    check("R7 the DOM yield table == the engine's numbers for every slice (label, units, unit yield, point yield)", ok, rows0[:2])
    inc_rows = pg.locator("#yield_tbody tr.inc").count()
    check("R8 the two 3-unit Top slices are greyed with the reason", inc_rows == 2 and "fewer than the 6" in pg.inner_text("#yield_tbody"), inc_rows)

    # ---- R9 recommendations shown == the engine's
    st = pg.evaluate("PADB_ASSESS.state()")
    cls = classify(frame, {"uncertainty": "stored"}, min_units=A.MIN_UNITS)
    want = {(d["serial"], d["slice"]["Band"], d["slice"]["Mode"], d["action"]) for d in cls["decisions"]}
    got = {(d["serial"], d["slice"]["Band"], d["slice"]["Mode"], d["action"]) for d in st["decisions"]}
    boxes = pg.locator(".rec_ck").count()
    check("R9 the recommendations in the page == classify() for the file's scenario (all %d), one tick box each" % len(want), got == want and boxes == len(want), (len(got), len(want), boxes))
    check("R10 the page lists them grouped Remove / Re-run / Keep with the counts",
          all(t in pg.inner_text("#recs_body") for t in ("Remove (", "Re-run (", "Keep (")) and "(%d)" % cls["counts"]["remove"] in pg.inner_text("#recs_body"))
    check("R11 nothing is approved on load (recommendations are only recommendations)", not pg.locator(".rec_ck:checked").count() and "0 removal(s) approved" in pg.inner_text("#rec_count"))
    check("R12 no 'edited' / 'recomputed for' note on a pristine page", "edited" not in pg.inner_text("#notes") and "computed for scenario" not in pg.inner_text("#notes"), pg.inner_text("#notes"))

    # ---- R13 drive the scenario controls with real input events
    pg.fill("#sc_hi", "-52")
    pg.wait_for_timeout(150)
    rows1 = table_rows(pg)
    py1 = E.evaluate(frame, {"spec_hi": -52.0, "uncertainty": "stored"}, min_units=A.MIN_UNITS)
    check("R13 typing an upper spec of -52 into the box moves every slice to the engine's numbers for that scenario",
          [r[2].split(" ")[0] for r in rows1] == [pct(s["collected"]["unit_yield"]) for s in py1["slices"]], rows1[:2])
    check("R14 ... and says the scenario was edited, and that the recommendations were computed for the file's version", "edited" in pg.inner_text("#notes"))
    pg.select_option("#sc_mode", "split")
    pg.fill("#sc_mu", "0.4"); pg.fill("#sc_denv", "0.25"); pg.fill("#sc_gb", "0.05")
    pg.wait_for_timeout(150)
    py2 = E.evaluate(frame, {"spec_hi": -52.0, "uncertainty": {"mode": "split", "mu": 0.4, "denv": 0.25, "gb": 0.05}}, min_units=A.MIN_UNITS)
    check("R15 choosing 'typed split' and typing M.U. / DEnv / G.B. -> the engine's numbers, and the basis line names it an assumption",
          [r[2].split(" ")[0] for r in table_rows(pg)] == [pct(s["collected"]["unit_yield"]) for s in py2["slices"]] and "assumption" in pg.inner_text("#basis") and "0.7" in pg.inner_text("#basis"), pg.inner_text("#basis"))
    check("R16 the total / split boxes show only for their mode", pg.is_visible("#sc_mu") and not pg.is_visible("#sc_total"))
    pg.select_option("#sc_mode", "stored")
    pg.fill("#sc_hi", "")
    pg.evaluate("document.querySelector('#sc_add_range').closest('details').open = true")
    pg.click("#sc_add_range")
    rr =pg.locator("#sc_ranges tr.rg").first
    rr.locator(".rg_lo").fill("300"); rr.locator(".rg_hi").fill("600"); rr.locator(".rg_up").fill("-58")
    pg.wait_for_timeout(150)
    py3 = E.evaluate(frame, {"ranges": [{"lo": 300.0, "hi": 600.0, "upper": -58.0}], "uncertainty": "stored"}, min_units=A.MIN_UNITS)
    check("R17 adding a range through its row inputs (300 to 600, upper -58) -> the engine's numbers",
          [r[2].split(" ")[0] for r in table_rows(pg)] == [pct(s["collected"]["unit_yield"]) for s in py3["slices"]], table_rows(pg)[:3])
    rr.locator(".rg_lo").fill("900")
    pg.wait_for_timeout(150)
    check("R18 a reversed range shows the error and no table (not stale numbers)", "min must not be above max" in pg.inner_text("#sc_err") and pg.locator("#yield_tbody tr").count() == 0, pg.inner_text("#sc_err"))
    rr.locator(".rg_lo").fill("300")
    pg.wait_for_timeout(150)
    check("R19 fixing it clears the error and the table returns", pg.inner_text("#sc_err").strip() == "" and pg.locator("#yield_tbody tr").count() == 8)
    pg.click("#sc_ranges .rg_del")
    pg.wait_for_timeout(150)
    check("R20 the range's delete button removes it and the numbers return to the file's scenario",
          [r[2].split(" ")[0] for r in table_rows(pg)] == [pct(s["collected"]["unit_yield"]) for s in py0["slices"]])
    # clone
    pg.click("#sc_clone")
    pg.wait_for_timeout(150)
    names = pg.evaluate("Object.keys(PADB_ASSESS.state().scen)")
    check("R21 'New from this' makes a copy under the typed name and selects it", "scn-two" in names and pg.evaluate("PADB_ASSESS.state().cur") == "scn-two", names)
    pg.click("#sc_del")
    pg.wait_for_timeout(150)
    check("R22 Delete removes it and falls back to another scenario", "scn-two" not in pg.evaluate("Object.keys(PADB_ASSESS.state().scen)"))

    # ---- R23 approve through the real tick boxes
    pg2, errs2 = open_page()
    key = json.dumps({"Band": "High", "Mode": "1"}, sort_keys=True, separators=(",", ":"))
    box = pg2.locator('.rec_ck[data-ser="US004"][data-key=\'%s\']' % key.replace("'", ""))
    check("R23 the US004 / High / Mode 1 removal has a tick box", box.count() == 1, key)
    pg2.fill("#by_name", "dm")
    box.check()
    pg2.wait_for_timeout(200)
    rm1 = [("US004", {"Band": "High", "Mode": "1"})]
    pyc = E.evaluate(frame, {"uncertainty": "stored"}, removed=rm1, min_units=A.MIN_UNITS)
    rowsA = table_rows(pg2)
    hi1 = [r for r in rowsA if r[0] == "Band=High, Mode=1"][0]
    s_hi1 = [s for s in pyc["slices"] if s["slice"] == {"Band": "High", "Mode": "1"}][0]
    check("R24 ticking it moves that slice to the engine's CLEANED numbers (12 -> 11 units, %s)" % pct(s_hi1["cleaned"]["unit_yield"]),
          "12 → 11" in hi1[1] and pct(s_hi1["cleaned"]["unit_yield"]) in " ".join(hi1) and pct(s_hi1["collected"]["unit_yield"]) in hi1[2], hi1)
    check("R25 the other slices are unchanged ('same')", all("same" in r[3] for r in rowsA if r[0] != "Band=High, Mode=1"), rowsA[:2])
    pg2.click("#yield_tbody tr[data-key]:has-text('Band=High, Mode=1')")
    pg2.wait_for_timeout(100)
    ut = pg2.inner_text("#units_tbody")
    check("R26 clicking the slice lists its units, US004 shown as removed with its decision", "US004" in ut and "removed (approved)" in ut and "remove" in ut, ut[:200])
    # export through the real button
    with pg2.expect_download() as dl:
        pg2.click("#btn_dec")
    dpath = root / "dl_decisions.json"
    dl.value.save_as(str(dpath))
    doc = json.loads(dpath.read_text(encoding="utf-8"))
    check("R27 the downloaded decisions.json validates, carries the approval (by dm, dated) and exactly one approved removal",
          validate_decisions(doc) == [] and approved_removals(doc) == [("US004", {"Band": "High", "Mode": "1"})]
          and [d["by"] for d in doc["decisions"] if d["approved"]] == ["dm"] and re.match(r"\d{4}-\d\d-\d\d$", [d["when"] for d in doc["decisions"] if d["approved"]][0]), approved_removals(doc))
    cfg_a, _ = load_assess_job(paths["job"])
    Path(cfg_a["decisions_file"]).write_text(dpath.read_text(encoding="utf-8"), encoding="utf-8")
    ap = apply_job(cfg_a)
    check("R28 end to end: the page's downloaded file is accepted by the cleaned-data writer (26 rows = 13 freqs x 2 runs)", ap["problems"] == [] and ap["record"]["rows_removed"] == 26, ap["problems"])
    # name required
    pg3, _ = open_page(ctx=br.new_context())
    pg3.locator(".rec_ck").first.check()
    check("R29 the export button is disabled while an approval has no 'approved by' name", pg3.is_disabled("#btn_dec"))
    pg3.fill("#by_name", "x")
    check("R30 ... and enabled once there is one", not pg3.is_disabled("#btn_dec"))
    # approve all removals -> sanity note
    pg3.click("#btn_approve_remove")
    pg3.wait_for_timeout(200)
    note = pg3.inner_text("#notes")
    check("R31 approving every removal prints the sanity note naming the slice that would lose more than 20% of its units (High, Mode 2: 3 of 12)",
          "Sanity" in note and "Band=High, Mode=2" in note, note)
    py_all = E.evaluate(frame, {"uncertainty": "stored"}, removed=[(d["serial"], d["slice"]) for d in cls["decisions"] if d["action"] == "remove"], min_units=A.MIN_UNITS)
    js_all = pg3.evaluate("PADB_ASSESS.last()")
    ok, why = eval_eq(js_all, py_all)
    check("R32 ... and the page's numbers with all 11 removals approved == the engine's", ok and "11 removal(s) approved" in pg3.inner_text("#rec_count"), why)
    pg3.click("#btn_approve_none")
    pg3.wait_for_timeout(150)
    check("R33 'Approve none' returns every slice to as-collected", pg3.locator(".rec_ck:checked").count() == 0 and "same" in table_rows(pg3)[0][3])
    pg3.click("#btn_approve_all")
    pg3.wait_for_timeout(150)
    nre = pg3.evaluate("PADB_ASSESS.state().decisions.filter(d => d.approved && d.action !== 'remove').length")
    py_noop = pg3.evaluate("PADB_ASSESS.last().totals.removed")
    check("R34 'Approve all' also ticks the re-run / keep rows, but only removals change the numbers (removed total == the removals' unit-slices, 11)", nre > 0 and py_noop == py_all["totals"]["removed"], (nre, py_noop))

    # ---- R35 manual decision
    pg4, _ = open_page(ctx=br.new_context())
    pg4.fill("#man_ser", "US011")
    pg4.select_option("#man_dim_0", "Low")
    pg4.select_option("#man_act", "rerun")
    pg4.fill("#man_reason", "looked odd on the bench")
    pg4.click("#man_add")
    pg4.wait_for_timeout(150)
    mdec = pg4.evaluate("PADB_ASSESS.state().decisions.filter(d => d.source === 'manual')")
    check("R35 a decision added by hand is listed and carries source=manual, the typed reason and only the dimensions that were set",
          len(mdec) == 1 and mdec[0]["serial"] == "US011" and mdec[0]["slice"] == {"Band": "Low"} and mdec[0]["reason"] == "looked odd on the bench" and mdec[0]["approved"] is False, mdec)
    pg4.fill("#man_ser", "NOPE")
    pg4.click("#man_add")
    check("R36 an unknown serial is refused with a message", "Unknown serial" in pg4.inner_text("#man_msg") and pg4.evaluate("PADB_ASSESS.state().decisions.filter(d => d.source === 'manual').length") == 1)
    pg4.fill("#man_ser", "US011")
    pg4.click("#man_add")
    check("R37 a second decision for the same unit and slice is refused", "already has a decision" in pg4.inner_text("#man_msg"))
    pg4.fill("#man_ser", "US004")
    pg4.select_option("#man_dim_0", "Top")
    pg4.select_option("#man_act", "remove")
    pg4.click("#man_add")
    pg4.locator('.rec_ck[data-ser="US004"]').last.check()
    pg4.wait_for_timeout(200)
    check("R38 an approved removal that matches no scored unit (US004 was never measured in Top) is warned about, naming the refusal it will cause",
          "match no scored unit" in pg4.inner_text("#notes") and "US004" in pg4.inner_text("#notes"), pg4.inner_text("#notes"))

    # ---- R39 persistence + reset
    ctx = br.new_context()
    pg5, _ = open_page(ctx=ctx)
    pg5.fill("#by_name", "dm")
    pg5.select_option("#sc_mode", "total")
    pg5.fill("#sc_total", "0.7")
    pg5.locator(".rec_ck").first.check()
    pg5.wait_for_timeout(200)
    pg5.reload()
    pg5.wait_for_timeout(500)
    check("R39 reloading keeps the scenario edit, the approval and the name",
          pg5.input_value("#sc_total") == "0.7" and pg5.input_value("#by_name") == "dm" and pg5.locator(".rec_ck:checked").count() == 1 and pg5.input_value("#sc_mode") == "total")
    pg5.click("#btn_reset")
    pg5.wait_for_timeout(300)
    check("R40 Reset returns to the files the page was built from (stored uncertainty, nothing approved, no name)",
          pg5.input_value("#sc_mode") == "stored" and pg5.locator(".rec_ck:checked").count() == 0 and pg5.input_value("#by_name") == "")
    pg5.reload()
    pg5.wait_for_timeout(400)
    check("R41 ... and the reset persists across a reload", pg5.input_value("#sc_mode") == "stored" and pg5.locator(".rec_ck:checked").count() == 0)

    # ---- R42 JS merge == Python merge
    def dec(s, b, action, **kw):
        d = {"serial": s, "slice": {"Band": b}, "action": action, "reason": "r", "evidence": {}, "source": "recommended", "approved": False, "by": "", "when": ""}
        d.update(kw)
        return d
    old = [dec("A", "Low", "remove", approved=True, by="dm", when="t"), dec("B", "Low", "rerun"), dec("C", "Low", "keep"), dec("D", "Low", "remove", source="manual"),
           dec("E", "Low", "remove", approved=True, by="dm")]
    fresh = [dec("A", "Low", "rerun"), dec("B", "Low", "remove"), dec("F", "Low", "rerun"), dec("D", "Low", "rerun")]
    pm, prep = R.merge_decisions({"decisions": old}, fresh)
    jm = pg.evaluate("([o, f]) => PADB_ASSESS.mergeDecisions(o, f)", [old, fresh])
    check("R42 the page's merge of old and fresh decisions == recommend.merge_decisions (rows and report)",
          jm["decisions"] == pm["decisions"] and {k: jm["report"][k] for k in ("added", "refreshed", "dropped", "preserved")} == {k: prep[k] for k in ("added", "refreshed", "dropped", "preserved")}
          and [x["serial"] for x in jm["report"]["stale"]] == [x["serial"] for x in prep["stale"]] and [x["serial"] for x in jm["report"]["changed"]] == [x["serial"] for x in prep["changed"]], (jm["report"], prep))
    # ---- R43 a decisions.json that already has approvals is shown as approved
    cfg2, p2, _o = make("r2")
    R.recommend_job(cfg2)
    dd = json.loads(Path(cfg2["decisions_file"]).read_text())
    for d in dd["decisions"]:
        if d["serial"] == "US003" and d["action"] == "remove":
            d["approved"], d["by"], d["when"] = True, "dm", "2026-12-01"
    Path(cfg2["decisions_file"]).write_text(json.dumps(dd), encoding="utf-8")
    o2 = build_report(cfg2)
    pg6, e6 = open_page(o2["written"], ctx=br.new_context())
    n_us3 = sum(1 for d in dd["decisions"] if d["serial"] == "US003" and d["action"] == "remove")
    check("R43 approvals already in decisions.json show as ticked when the report is rebuilt (%d US003 removals) and move the numbers" % n_us3,
          pg6.locator(".rec_ck:checked").count() == n_us3 and e6 == [] and pg6.evaluate("PADB_ASSESS.last().totals.removed") == n_us3, (pg6.locator(".rec_ck:checked").count(), n_us3))
    # ---- R44 report with no recommendations
    o3 = build_report(cfg2, out_path=root / "norec.html", recommend=False)
    pg7, e7 = open_page(o3["written"], ctx=br.new_context())
    check("R44 --no-recommend builds a working page with no recommendations", e7 == [] and pg7.locator("#yield_tbody tr").count() == 8, e7)
    # ---- R45 invalid decisions file -> no report
    cfg3, _p3, _o3 = make("r3")
    Path(cfg3["decisions_file"]).parent.mkdir(parents=True, exist_ok=True)
    Path(cfg3["decisions_file"]).write_text('{"decisions": "oops"}', encoding="utf-8")
    o4 = build_report(cfg3, out_path=root / "bad.html")
    check("R45 an invalid decisions file is an error and no report is written (never silently ignored)", o4["written"] is None and any(p.startswith("error:") for p in o4["problems"]) and not (root / "bad.html").exists(), o4["problems"])

    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    br.close()
    pw.stop()
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
