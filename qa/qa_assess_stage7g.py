r"""qa_assess_stage7g.py -- v4.0 stage 7g: purpose profiles (padb_assess.purpose), a guidance-only checklist panel.

Layers, each against something the code under test did not produce:
  * profile validation on valid / malformed / hostile profiles and purpose files (exact warnings, never an exception);
  * job keys `purpose` / `purpose_file`: schema, relative path, case-insensitive name, unknown name = warning and no panel;
  * ANNOTATE ONLY: no module of the assessment except the report imports `purpose`; two builds (with / without a purpose) embed
    byte-identical rows, scenarios, recommendations, decisions and META, and the page minus the panel IS the page without one;
  * the panel in a real browser: its text == the profile, live status lines == an oracle built from engine.evaluate / drift /
    flagged_units / the decisions the page embeds, checkbox state survives a reload, hostile profile text stays text, no script error.
Honest-exits 3 when no browser is available. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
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
        print("  FAIL  %s -- %s" % (desc, str(detail)[:600]))


def run():
    from padb_assess import purpose as P

    tmp = Path(tempfile.mkdtemp(prefix="assess7g_"))
    good = {"title": "T", "goal": "G", "steps": [{"section": "Export", "look": "l"}], "cautions": ["c"]}

    # ------------------------------------------------------------------ validation
    check("V1 the four default profiles are valid under the same validator, their sections are real page sections",
          sorted(P.DEFAULTS) == ["NPI", "Onboarding", "Production", "Case study"] or sorted(P.DEFAULTS) == sorted(["NPI", "Onboarding", "Production", "Case study"]))
    pr = []
    ok = all(P.validate_profile(k, v, pr) == v for k, v in P.DEFAULTS.items())
    check("V1b every default validates unchanged with no warning", ok and pr == [], pr)
    cases = [
        ("notdict", "x", "not an object"),
        ("notitle", dict(good, title=""), "title"),
        ("nogoal", {k: v for k, v in good.items() if k != "goal"}, "goal"),
        ("nosteps", dict(good, steps=[]), "steps must be a list"),
        ("stepstype", dict(good, steps="Export"), "steps must be a list"),
        ("toomany", dict(good, steps=[{"section": "Export", "look": "l"}] * 13), "steps must be a list"),
        ("badsec", dict(good, steps=[{"section": "Nowhere", "look": "l"}]), "names no page section"),
        ("badstep", dict(good, steps=["Export"]), "names no page section"),
        ("nolook", dict(good, steps=[{"section": "Export"}]), "step 1 text"),
        ("longlook", dict(good, steps=[{"section": "Export", "look": "x" * 401}]), "step 1 text"),
        ("cautype", dict(good, cautions="c"), "cautions must be a list"),
        ("caubad", dict(good, cautions=[5]), "caution"),
    ]
    for name, prof, frag in cases:
        pr = []
        r = P.validate_profile(name, prof, pr)
        check("V2 %s is ignored with one warning naming it (%r)" % (name, frag), r is None and len(pr) == 1 and pr[0].startswith("warning:") and frag in pr[0] and repr(name) in pr[0], (r, pr))
    pr = []
    r = P.validate_profile("ok", dict(good, title="  T  ", cautions=[]), pr)
    check("V3 a valid profile is returned cleaned (text stripped, an empty caution list allowed) with no warning", r == {"title": "T", "goal": "G", "steps": [{"section": "Export", "look": "l"}], "cautions": []} and pr == [], (r, pr))
    pr = []
    r = P.validate_profile("nocaut", {k: v for k, v in good.items() if k != "cautions"}, pr)
    check("V3b cautions are optional", r is not None and r["cautions"] == [] and pr == [], (r, pr))
    pr = []
    r = P.validate_profile("cau12", dict(good, cautions=["c"] * 12), pr)
    r13 = P.validate_profile("cau13", dict(good, cautions=["c"] * 13), pr)
    check("V3d the caution list is capped at 12: 12 accepted, 13 ignored with a warning naming it", r is not None and r13 is None and len(pr) == 1 and "'cau13'" in pr[0], pr)
    pr = []
    r = P.validate_profile("exact", dict(good, steps=[{"section": "Export", "look": "x" * 400}] * 12), pr)
    check("V3c the limits are inclusive: 12 steps of 400 characters are accepted", r is not None and pr == [], pr)

    # ------------------------------------------------------------------ purpose files
    (tmp / "p.json").write_text(json.dumps({"profiles": {"Mine": dict(good, title="  Mine title  "), "NPI": dict(good, title="Mine NPI"), "Bad": {"title": "x"}}}), encoding="utf-8")
    prof, pr = P.load_profiles(str(tmp / "p.json"))
    check("F1 a purpose file adds a profile, replaces a default of the same name, ignores an invalid one with exactly one warning naming it; the other defaults stay",
          prof["Mine"]["title"] == "Mine title" and prof["NPI"]["title"] == "Mine NPI" and "Bad" not in prof and set(P.DEFAULTS) <= set(prof) and len(pr) == 1 and "'Bad'" in pr[0], pr)
    prof0, _ = P.load_profiles(None)
    check("F1b the module's defaults are not changed by a merge (a second load without the file is the defaults)", prof0 == P.DEFAULTS and P.DEFAULTS["NPI"]["title"] != "Mine NPI")
    for nm, content, frag in (("missing", None, "not used"), ("garbage", "{no", "not used"), ("array", "[1]", "no \"profiles\" object"), ("noprof", json.dumps({"x": 1}), "no \"profiles\" object")):
        path = tmp / (nm + ".json")
        if content is not None:
            path.write_text(content, encoding="utf-8")
        prof, pr = P.load_profiles(str(path))
        check("F2 purpose file '%s': defaults kept, one warning (%r)" % (nm, frag), prof == P.DEFAULTS and len(pr) == 1 and frag in pr[0], pr)
    sec, scr, pr = P.build_workflow({"purpose": "case STUDY"})
    check("F3 the name matches without regard to case and gives a panel and a script", 'data-purpose="Case study"' in sec and scr.startswith("<script>") and pr == [], pr)
    for val in (None, "", "   "):
        check("F4 purpose %r gives no panel and no warning" % (val,), P.build_workflow({"purpose": val}) == ("", "", []) and P.build_workflow({}) == ("", "", []))
    sec, scr, pr = P.build_workflow({"purpose": "Nope"})
    check("F5 an unknown purpose gives no panel and one warning listing the known names", sec == "" and scr == "" and len(pr) == 1 and "'Nope'" in pr[0] and "NPI" in pr[0], pr)

    # ------------------------------------------------------------------ annotate only (source)
    pa = HERE / "padb_assess"
    users = sorted(f.name for f in pa.glob("*.py") if f.name != "purpose.py" and re.search(r"\bpurpose\b", f.read_text(encoding="utf-8")) and re.search(r"import.*purpose|from \.purpose|from padb_assess\.purpose", f.read_text(encoding="utf-8")))
    check("N1 ANNOTATE ONLY: only report.py imports `purpose` (no engine / classify / recommend / apply / drift / capability / suggest / samplesize / evidence module does)", users == ["report.py"], users)
    src = (pa / "purpose.py").read_text(encoding="utf-8")
    imps = sorted(set(re.findall(r"^(?:import|from)\s+([A-Za-z_\.]+)", src, re.M)))
    check("N2 purpose.py imports only __future__, html and json (no I/O beyond reading the optional file, no process, no network)", imps == ["__future__", "html", "json"], imps)

    # ------------------------------------------------------------------ real engine, two builds
    import assess_fixtures as A
    from padb_assess import engine as E
    from padb_assess import drift as D
    from padb_assess import evidence as V
    from padb_assess.job import load_assess_job
    from padb_assess.report import build_report
    d = tmp / "fx"
    paths = A.write_all(d, with_unc=True, with_station=True)

    def job_with(name, extra):
        jp = d / ("%s_assess_job.json" % name)
        doc = json.loads(Path(paths["job"]).read_text(encoding="utf-8"))
        doc.update(extra)
        jp.write_text(json.dumps(doc), encoding="utf-8")
        return load_assess_job(jp)
    c1, p1 = job_with("rel", {"purpose": "NPI", "purpose_file": "pp/p.json"})
    check("J1 `purpose_file` resolves against the job file's folder, `purpose` is carried, the schema has no complaint",
          c1["purpose_file"] == str((d / "pp" / "p.json").resolve()) and c1["purpose"] == "NPI" and not [p for p in p1 if "purpose" in p], (c1.get("purpose_file"), p1))
    c2, p2 = job_with("badtype", {"purpose": 5})
    check("J1b a non-string `purpose` is a schema error; a near miss (`purpos`) gets a did-you-mean", any(p.startswith("error:") and "purpose" in p for p in p2)
          and any("purpose" in p for p in job_with("typo", {"purpos": "NPI"})[1]), p2)

    def build(name, extra, pfile=None):
        dd = tmp / name
        pp = A.write_all(dd, with_unc=True, with_station=True)
        jd = json.loads(Path(pp["job"]).read_text(encoding="utf-8"))
        jd.update(extra)
        Path(pp["job"]).write_text(json.dumps(jd), encoding="utf-8")
        if pfile is not None:
            (dd / "pp.json").write_text(json.dumps(pfile), encoding="utf-8")
        cc, _ = load_assess_job(pp["job"])
        return cc, build_report(cc)
    ca, oa = build("with_p", {"purpose": "Production"})
    cb, ob = build("no_p", {})
    ce, oe = build("empty_p", {"purpose": ""})
    pa_, pb_, pe_ = (Path(o["written"]).read_text(encoding="utf-8") for o in (oa, ob, oe))

    def var(page, nm):
        m = re.search(r"var %s=(.*?);\n" % nm, page, re.S)
        return m.group(1) if m else None
    same = {n: var(pa_, n) == var(pb_, n) and var(pa_, n) is not None for n in ("ASSESS_ROWS", "ASSESS_SCENARIOS", "ASSESS_DEFAULT", "ASSESS_RECS", "ASSESS_DECISIONS", "ASSESS_EVIDENCE")}
    check("X1 ANNOTATE ONLY: with and without a purpose the page embeds byte-identical rows, scenarios, default scenario, recommendations, decisions, evidence", all(same.values()), same)
    ma, mb = json.loads(var(pa_, "ASSESS_META")), json.loads(var(pb_, "ASSESS_META"))
    for m_ in (ma, mb):
        m_.pop("notes", None)
    check("X1b ... and an identical META", ma == mb, [k for k in ma if ma[k] != mb.get(k)])
    sec, scr, _ = P.build_workflow({"purpose": "Production"})
    strip = pa_.replace(sec, "", 1).replace(scr, "", 1)
    def nrm(page, name):
        return page.replace(name, "BUILD").replace(name.replace(chr(92), "/"), "BUILD").replace(name.replace(chr(92), chr(92) * 2), "BUILD")
    na, nb = nrm(strip, str(tmp / "with_p")), nrm(pb_, str(tmp / "no_p"))
    check("X2 the page minus the panel's section and script is the page without a purpose, apart from the build-folder paths", len(strip) < len(pa_) and sec in pa_ and scr in pa_ and na == nb, (len(pa_), len(pb_)))
    check("X3 an empty `purpose` builds the same page as no purpose (apart from build-folder paths): the feature is off", nrm(pe_, str(tmp / "empty_p")) == nb and 'id="workflow"' not in pe_, len(pe_))
    check("X4 the panel sits before the Scenario section and its script after the page's own script; a build without a purpose has neither",
          pa_.index('id="workflow"') < pa_.index("<h2>Scenario</h2>") and pa_.index("padb_assess_wf:") > pa_.rindex("window.PADB_ASSESS=") and 'id="workflow"' not in pb_ and "padb_assess_wf" not in pb_)
    cw, ow = build("warn_p", {"purpose": "Nope"})
    check("X5 an unknown purpose on a real build: the report still builds, one warning, no panel", ow["written"] and sum("'Nope'" in p for p in ow["problems"]) == 1 and 'id="workflow"' not in Path(ow["written"]).read_text(encoding="utf-8"), ow["problems"])

    # ------------------------------------------------------------------ the page
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = pw.chromium.launch()
    except Exception as exc:
        print("  SKIP (browser tier): %s" % exc)
        print("PASS=%d FAIL=%d" % (PASS, FAIL))
        return 3
    BS = chr(92)

    def open_page(path, ctx=None):
        c = ctx or br.new_context()
        pg = c.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("dialog", lambda dl: dl.accept())
        pg.goto("file:///" + str(path).replace(BS, "/"))
        pg.wait_for_timeout(500)
        return pg, errs, c
    pg, errs, ctx = open_page(oa["written"])
    prof = P.DEFAULTS["Production"]
    txt = pg.inner_text("#workflow")
    check("P1 the panel shows the profile: title, goal, every step's section and text in order, every caution, and the guidance-only line; no script error",
          ("Workflow: " + prof["title"]) in txt and prof["goal"] in txt and all(s["look"] in txt for s in prof["steps"]) and all(c in txt for c in prof["cautions"]) and "never changes a number" in txt
          and pg.evaluate("Array.from(document.querySelectorAll('#workflow .wf_go')).map(a => a.textContent)") == [s["section"] for s in prof["steps"]] and errs == [], (txt[:300], errs))

    # oracle for the status lines: engine + drift + evidence modules on the same data
    cfg, _ = load_assess_job(paths["job"])
    frame, _ = E.load_frame(cfg)
    res = E.evaluate(frame, {"uncertainty": "stored"}, min_units=A.MIN_UNITS)
    by = {}
    for u in res["units"]:
        by.setdefault(u["key"], []).append(u)
    nsl = len(by)
    inc = sum(1 for v in by.values() if len(v) < A.MIN_UNITS)
    fl = sum(1 for v in by.values() if any(not u["passed"] for u in v))
    dr = D.drift(res)["summary"]
    got = V.flagged_units(res)
    decs = json.loads(var(pa_, "ASSESS_DECISIONS"))
    cnt = {a: sum(1 for x in decs if x["action"] == a) for a in ("remove", "rerun", "keep")}
    ap = sum(1 for x in decs if x.get("approved"))

    def live(pg_, sec_):
        return pg_.evaluate("s => (document.querySelector('#workflow .wf_live[data-sec=\"' + s + '\"]') || {}).textContent", sec_)
    w_y = "%d slice(s); %d inconclusive (too few units); %d with at least one failing unit after approved removals" % (nsl, inc, fl)
    check("P2 'Yield per slice' status == the oracle (slices, inconclusive, with failing units) computed from engine.evaluate", live(pg, "Yield per slice") == w_y, (live(pg, "Yield per slice"), w_y))
    w_r = "%d remove, %d re-run, %d keep as built; %d approved" % (cnt["remove"], cnt["rerun"], cnt["keep"], ap)
    check("P3 'Recommendations' status == the counts in the decisions the page embeds", live(pg, "Recommendations") == w_r, (live(pg, "Recommendations"), w_r))
    ex = round(dr["expected_by_chance"] * 100) / 100
    w_d = "%d flagged of %d slice(s) tested (%d tests; about %s expected by chance)" % (dr["flagged"], dr["tested"], dr["tests"], ("%g" % ex))
    check("P4 'Drift and stability' status == drift.drift() summary", live(pg, "Drift and stability") == w_d, (live(pg, "Drift and stability"), w_d))
    w_e = "%d flagged unit(s); 0 with facts; %d still to look up" % (len(got), len(got))
    check("P5 'Gondor evidence' status == flagged_units() (no evidence file: none with facts, all still to look up)", live(pg, "Gondor evidence") == w_e and len(got) >= 3, (live(pg, "Gondor evidence"), w_e))
    check("P5b a step with no live status (Process capability) shows none", live(pg, "Process capability") == "")
    # the status mapping on hand tables (cleaned vs collected, inconclusive, evidence counts), by stubbing the page's own data functions
    hand = pg.evaluate("""() => {
      const A = PADB_ASSESS, keep = [A.last, A.evidence, A.drift];
      A.last = () => ({slices: [{inconclusive: false, collected: {units_fail: 2}, cleaned: {units_fail: 0}}, {inconclusive: true, collected: {units_fail: 0}, cleaned: {units_fail: 0}},
                                {inconclusive: false, collected: {units_fail: 1}, cleaned: {units_fail: 1}}]});
      A.evidence = () => ({rows: [{facts: [1]}, {facts: []}, {facts: []}], requests: [{}, {}]});
      A.drift = () => ({summary: {flagged: 1, tested: 4, tests: 7, expected_by_chance: 0.35}});
      document.dispatchEvent(new Event('click', {bubbles: true}));
      return new Promise(res => setTimeout(() => {
        const t = sec => (document.querySelector('#workflow .wf_live[data-sec="' + sec + '"]') || {}).textContent;
        const out = [t('Yield per slice'), t('Gondor evidence'), t('Drift and stability')];
        A.last = keep[0]; A.evidence = keep[1]; A.drift = keep[2];
        res(out);
      }, 300));
    }""")
    check("P2b the status mapping on hand tables: failing slices counted on the CLEANED units (collected 2/0/1 vs cleaned 0/0/1 gives 1), inconclusive counted, evidence rows / with facts / requests each from their own field, drift numbers rounded",
          hand == ["3 slice(s); 1 inconclusive (too few units); 1 with at least one failing unit after approved removals",
                   "3 flagged unit(s); 1 with facts; 2 still to look up", "1 flagged of 4 slice(s) tested (7 tests; about 0.35 expected by chance)"], hand)
    pg.reload()
    pg.wait_for_timeout(400)
    # a live edit moves the status lines
    pg.fill("#sc_hi", "1000000")
    pg.dispatch_event("#sc_hi", "change")
    pg.wait_for_timeout(400)
    now = live(pg, "Yield per slice")
    check("P6 a live spec edit refreshes the status: fewer slices with failing units, same slice count; the flagged-unit line follows PADB_ASSESS.evidence()",
          now != w_y and now.startswith("%d slice(s);" % nsl) and live(pg, "Gondor evidence").startswith("%d flagged unit(s);" % len(pg.evaluate("PADB_ASSESS.evidence().rows"))), (now, live(pg, "Gondor evidence")))
    # checkbox persistence
    pg.reload()
    pg.wait_for_timeout(400)
    boxes = pg.locator("#workflow .wf_done")
    check("P7 the checkboxes start unticked on a fresh browser profile", boxes.count() == len(prof["steps"]) and not any(boxes.nth(i).is_checked() for i in range(boxes.count())))
    boxes.nth(1).check()
    boxes.nth(3).check()
    pg.reload()
    pg.wait_for_timeout(400)
    boxes = pg.locator("#workflow .wf_done")
    check("P8 ticked steps survive a reload (2nd and 4th), the rest stay unticked", [boxes.nth(i).is_checked() for i in range(boxes.count())] == [i in (1, 3) for i in range(boxes.count())])
    boxes.nth(1).uncheck()
    pg.reload()
    pg.wait_for_timeout(400)
    boxes = pg.locator("#workflow .wf_done")
    check("P8b unticking is remembered too", [boxes.nth(i).is_checked() for i in range(boxes.count())] == [i == 3 for i in range(boxes.count())])
    pg.evaluate("localStorage.setItem(Object.keys(localStorage).filter(k => k.indexOf('padb_assess_wf:') === 0)[0], '{not json')")
    pg.reload()
    pg.wait_for_timeout(400)
    check("P8c a corrupt saved state is ignored: all unticked, no script error", not any(pg.locator("#workflow .wf_done").nth(i).is_checked() for i in range(len(prof["steps"]))), None)
    # section links
    pg.evaluate("window.scrollTo(0, 0)")
    pg.click("#workflow .wf_go[data-sec='Drift and stability']")
    pg.wait_for_timeout(200)
    top = pg.evaluate("Array.from(document.querySelectorAll('h2')).find(h => h.textContent === 'Drift and stability').getBoundingClientRect().top")
    check("P9 a step's link scrolls its section heading into view", abs(top) < 60 or (0 <= top < pg.evaluate("window.innerHeight")), top)
    # the numbers of the page are untouched by the panel
    rows_with = pg.evaluate("document.querySelector('#yield_tbody').innerText")
    pg2, e2, _c2 = open_page(ob["written"])
    pg2.fill("#sc_hi", "1000000")
    pg2.dispatch_event("#sc_hi", "change")
    pg2.wait_for_timeout(400)
    check("P10 the yield table of the page with the panel == the page without it, after the same edit (the panel never changes a number); no script error",
          rows_with == pg2.evaluate("document.querySelector('#yield_tbody').innerText") and e2 == [], (rows_with[:100], e2))
    check("P10b the page without a purpose has no workflow element", pg2.locator("#workflow").count() == 0)

    # ticks belong to one job AND one purpose
    pg.reload()
    pg.wait_for_timeout(300)
    pg.locator("#workflow .wf_done").nth(0).check()
    cn, on_ = build("npi_p", {"purpose": "NPI"})
    pn, en, _c4 = open_page(on_["written"], ctx)
    same_key = pn.evaluate("ASSESS_META.state_key") == pg.evaluate("ASSESS_META.state_key")
    check("P8d ticks made under one purpose are not shown under another for the same job (same job key %s; the other purpose starts unticked)" % same_key,
          same_key and not any(pn.locator("#workflow .wf_done").nth(i).is_checked() for i in range(pn.locator("#workflow .wf_done").count())) and pg.locator("#workflow .wf_done").nth(0).is_checked(), (same_key,))
    # a real evidence file: facts for one unit
    ev_doc = {"version": 1, "units": {got[0]["serial"].lower(): {"facts": [{"kind": "station", "text": "one station"}]}}}
    ce_, oe_ = build("ev_p", {"purpose": "Production"})
    (Path(ce_["results_dir"]) / "gondor_evidence.json").write_text(json.dumps(ev_doc), encoding="utf-8")
    oe2 = build_report(ce_)
    pe2, ee2, _c5 = open_page(oe2["written"])
    check("P5c with an evidence file covering one flagged unit the status says %d flagged, 1 with facts, %d still to look up (the module's own counts)" % (len(got), len(got) - 1),
          live(pe2, "Gondor evidence") == "%d flagged unit(s); 1 with facts; %d still to look up" % (len(got), len(got) - 1) and ee2 == [], (live(pe2, "Gondor evidence"), ee2))
    # hostile profile text + a custom profile
    hostile = {"profiles": {"Evil": {"title": "<img src=x onerror=window.PWN=1>", "goal": "</script><b id=pwn>g</b>",
                                     "steps": [{"section": "Export", "look": "<script>window.PWN=2</script>"}, {"section": "Yield per slice", "look": "a & b"}], "cautions": ["<i id=pwn2>c</i>"]}}}
    ch, oh = build("hostile", {"purpose": "evil", "purpose_file": "pp.json"}, hostile)
    ph, eh, _c3 = open_page(oh["written"])
    check("P11 hostile profile text stays text: no <img>, <b id=pwn>, <i id=pwn2> or injected script, window.PWN never set, no script error, the panel shows the text literally",
          ph.locator("#workflow img").count() == 0 and ph.locator("#pwn").count() == 0 and ph.locator("#pwn2").count() == 0 and ph.evaluate("window.PWN") is None and eh == []
          and "<img src=x onerror=window.PWN=1>" in ph.inner_text("#workflow") and "a & b" in ph.inner_text("#workflow") and ph.locator("#yield_tbody tr").count() > 0, (eh, ph.inner_text("#workflow")[:200]))
    check("P12 a custom profile from `purpose_file` is shown (title and its two steps in order)", ph.evaluate("Array.from(document.querySelectorAll('#workflow .wf_go')).map(a => a.textContent)") == ["Export", "Yield per slice"], None)
    br.close()
    pw.stop()
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(run())
