r"""qa_assess_stage7d.py -- v4.0 stage 7d: Gondor evidence (padb_assess.evidence), annotate-only and offline.

Layers, each against something the code under test did not produce:
  * the evidence file loader on valid / malformed / hostile files (exact counts of what is kept and dropped, never an exception);
  * flagged_units() on hand-built tables and on the REAL engine output vs the fixture generator's own margins;
  * annotate() and search_requests(): matching, ordering, the command text, a serial that is not a plain token gets no command;
  * ANNOTATE ONLY: no decision / verdict module mentions evidence, and two builds of the report (with and without an evidence file)
    embed byte-identical scenarios, rows, recommendations and decisions, and leave decisions.json untouched;
  * OFFLINE: the module imports nothing that can reach a network or start a process;
  * the page's JavaScript vs the module in a real browser (hand tables incl. unsafe serials and a model, the real report, a spec edit
    changes the flagged set live, hostile text stays text, no script error).
Honest-exits 3 when no browser is available. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import hashlib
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


def mk(units):
    """A minimal engine result: units = [(slice key, serial, margin)]; passed = margin >= 0. Slice order = first appearance."""
    keys = []
    for u in units:
        if u[0] not in keys:
            keys.append(u[0])
    return {"min_units": 6, "slices": [{"key": k, "slice": {"K": k}} for k in keys],
            "units": [{"key": k, "serial": s, "margin": m, "passed": m >= 0, "slice": {"K": k}} for k, s, m in units]}


def write(p, doc):
    Path(p).write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")


def run():
    from padb_assess import evidence as V

    tmp = Path(tempfile.mkdtemp(prefix="assess7d_"))
    # ------------------------------------------------------------------ the loader
    good = {"version": 1, "source": "t", "units": {
        "us65080427": {"facts": [{"kind": "station", "text": "  failed on one station only  ", "date": "2026-11-30", "source": "gondor_named", "extra": 1},
                                 {"kind": "firmware", "text": "FW 4.2 on both runs"}]},
        " US65080428 ": {"facts": [{"kind": "rerun_reason", "text": "operator re-seated the DUT"}]}}}
    write(tmp / "good.json", good)
    ev, pr = V.load_evidence(str(tmp / "good.json"))
    check("L1 a valid file loads: serials keyed on the stripped upper-case form, text stripped, only known fields kept, no problems",
          sorted(ev) == ["US65080427", "US65080428"] and ev["US65080427"][0] == {"kind": "station", "text": "failed on one station only", "date": "2026-11-30", "source": "gondor_named"}
          and ev["US65080427"][1] == {"kind": "firmware", "text": "FW 4.2 on both runs"} and pr == [], (ev, pr))
    bad = {"version": 1, "units": {
        "A": {"facts": [{"kind": "mystery", "text": "x"}, {"kind": "note", "text": "   "}, {"kind": "note", "text": 5}, "str", {"kind": "note", "text": "kept"}]},
        "B": "not a dict", "C": {"facts": "nope"}, "D": {"facts": [{"kind": "code", "text": "y" * 900}]}, "E": {"facts": [{"kind": "note", "text": "n%d" % i} for i in range(60)]}}}
    write(tmp / "bad.json", bad)
    ev, pr = V.load_evidence(str(tmp / "bad.json"))
    check("L2 hostile entries are dropped, not fatal: unknown kind, blank / non-string text, non-dict fact, non-dict unit, non-list facts (kept: 1 + 1 + 50)",
          [f["text"] for f in ev["A"]] == ["kept"] and "B" not in ev and "C" not in ev and len(ev["D"][0]["text"]) == 500 and len(ev["E"]) == 50, {k: len(v) for k, v in ev.items()})
    check("L2b ... and exactly the right number is reported dropped (4 facts in A + units B and C + 10 facts over the cap in E = 16)", len(pr) == 1 and pr[0].startswith("warning:") and " 16 " in pr[0], pr)
    for name, content, why in (("missing", None, "not found"), ("garbage", "{not json", "unreadable"), ("array", "[1,2]", "ignored"), ("v2", {"version": 2, "units": {}}, "ignored"),
                               ("nounits", {"version": 1}, "ignored")):
        path = tmp / (name + ".json")
        if content is not None:
            write(path, content)
        ev, pr = V.load_evidence(str(path))
        check("L3 %s file: empty evidence and one WARNING (never an error, the assessment is complete without it) saying %r" % (name, why), ev == {} and len(pr) == 1 and pr[0].startswith("warning:") and why in pr[0], (ev, pr))
    check("L3b no path means no evidence and no message", V.load_evidence(None) == ({}, []) and V.load_evidence("") == ({}, []))
    (tmp / "bom.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(good).encode("utf-8"))
    check("L3c a BOM-prefixed file (PowerShell 5.1 writes one) loads", sorted(V.load_evidence(str(tmp / "bom.json"))[0]) == ["US65080427", "US65080428"])

    # ------------------------------------------------------------------ flagged units, hand tables
    t = mk([("S1", "U3", 2.0), ("S1", "U1", -1.0), ("S1", "U2", 0.0), ("S2", "U1", -4.0), ("S2", "U3", -0.5), ("S2", "U2", 5.0), ("S3", "U9", 1.0)])
    fl = V.flagged_units(t)
    check("F1 flagged = units failing at least one slice (margin 0 passes), sorted by serial, slices in slice order, worst margin = the smallest",
          fl == [{"serial": "U1", "slices": ["K=S1", "K=S2"], "worst_margin": -4.0}, {"serial": "U3", "slices": ["K=S2"], "worst_margin": -0.5}], fl)
    check("F1b nobody failing -> nothing flagged; a result with no units -> nothing", V.flagged_units(mk([("S", "A", 1.0), ("S", "B", 0.0)])) == [] and V.flagged_units({"slices": [], "units": []}) == [])
    check("F1c a unit failing the same slice key twice is counted once; the label of a multi-dimension slice is 'a=b, c=d'",
          V.flagged_units({"slices": [{"key": "k", "slice": {"Band": "Low", "Mode": "1"}}], "units": [{"key": "k", "serial": "U", "margin": -1.0, "passed": False}, {"key": "k", "serial": "U", "margin": -2.0, "passed": False}]})
          == [{"serial": "U", "slices": ["Band=Low, Mode=1"], "worst_margin": -2.0}])

    # ------------------------------------------------------------------ annotate + search requests
    evd = {"U1": [{"kind": "note", "text": "hi"}]}
    an = V.annotate(fl, evd)
    check("A1 annotate attaches facts by normalised serial and leaves the rest empty; the flagged data are copied unchanged",
          [(a["serial"], a["facts"]) for a in an] == [("U1", [{"kind": "note", "text": "hi"}]), ("U3", [])] and [a["slices"] for a in an] == [f["slices"] for f in fl])
    an2 = V.annotate([{"serial": "u1 ", "slices": ["x"], "worst_margin": -1.0}], evd)
    check("A1b a serial with another case / trailing space still finds its facts", an2[0]["facts"] == evd["U1"])
    rq = V.search_requests(fl, evd)
    check("S1 search requests are exactly the flagged units WITHOUT facts, each with the reason, its slices and the command text",
          rq == [{"serial": "U3", "why": "fails 1 slice(s)", "slices": ["K=S2"], "command": "python -I gondor_named.py U3 --list --refresh"}], rq)
    check("S1b a model is added to the command; with every unit covered there are no requests",
          V.search_requests(fl, evd, model="SG6311A")[0]["command"] == "python -I gondor_named.py U3 --list --refresh --model SG6311A" and V.search_requests(fl, {"U1": [1], "U3": [1]}) == [])
    odd = V.search_requests([{"serial": "U1; del *", "slices": ["x"], "worst_margin": -1.0}, {"serial": "U2", "slices": ["x"], "worst_margin": -1.0}, {"serial": "U 3", "slices": ["x"], "worst_margin": -1.0}], {})
    check("S2 a serial with shell characters or a space gets NO command (the text could be pasted into a shell); a plain one does", [q["command"] is None for q in odd] == [True, False, True], odd)
    check("S2b an unsafe model name gets no command either", V.search_requests([{"serial": "U2", "slices": ["x"], "worst_margin": -1.0}], {}, model="X&Y")[0]["command"] is None)

    # ------------------------------------------------------------------ annotate only, offline (source scans)
    pa = HERE / "padb_assess"
    hits = [f.name for f in pa.glob("*.py") if f.name not in ("evidence.py", "gondor_convert.py", "report.py", "report_js.py", "job.py", "purpose.py", "gondor_record.py") and re.search(r"gondor|from \.evidence|import evidence|padb_assess\.evidence", f.read_text(encoding="utf-8"), re.I)]
    check("N1 no decision / verdict / statistics module mentions gondor or imports the evidence module (engine, classify, recommend, apply, sanity, samplesize, capability, suggest, drift, stats, formats)", hits == [], hits)
    src = (pa / "evidence.py").read_text(encoding="utf-8")
    imports = set(re.findall(r"^(?:from|import)\s+([A-Za-z_][\w.]*)", src, re.M))
    check("N2 the module imports nothing that can reach a network or start a process (only json, os, re, __future__)", imports <= {"__future__", "json", "os", "re"} and not re.search(r"\bos\.(system|popen|spawn|exec)", src), imports)
    js = (pa / "report_js.py").read_text(encoding="utf-8")
    ev_js = js[js.index("gondor evidence (padb_assess.evidence)"):js.index("helpers for the page")]
    check("N3 the page code of the evidence section reads no decision / recommendation state and does no I/O (no fetch / XMLHttpRequest / decisions / recs)", not re.search(r"fetch\(|XMLHttpRequest|ASSESS_DECISIONS|ASSESS_RECS|decisions|approved", ev_js), re.findall(r"fetch\(|XMLHttpRequest|ASSESS_DECISIONS|ASSESS_RECS|decisions|approved", ev_js))

    # ------------------------------------------------------------------ the real engine
    import assess_fixtures as A
    from padb_assess import engine as E
    from padb_assess import report as REP
    from padb_assess.job import load_assess_job
    from padb_assess.report import build_report
    d = tmp / "fx"
    paths = A.write_all(d, with_unc=True, with_station=True)
    cfg, pr0 = load_assess_job(paths["job"])
    frame, _ = E.load_frame(cfg)
    U0 = {"uncertainty": "stored"}
    res = E.evaluate(frame, U0, min_units=A.MIN_UNITS)
    got = V.flagged_units(res)
    exp = {}
    for band, _lo, _hi in A.BANDS:
        for serial in (A.TOP_SERIALS if band == "Top" else A.SERIALS):
            for mode in A.MODES:
                ms = []
                for run in range(len(A.RUNS)):
                    for f_i, f in enumerate(A.FREQS[band]):
                        ms.append(A.LIMIT[band] - A.value_for(serial, band, f, f_i, mode, run))
                m = min(ms)
                if m < 0:
                    e = exp.setdefault(serial, {"slices": [], "worst": None})
                    e["slices"].append("Band=%s, Mode=%s" % (band, mode))
                    e["worst"] = m if e["worst"] is None else min(e["worst"], m)
    order = {"Band=%s, Mode=%s" % (b, m): i for i, (b, m) in enumerate((b[0], m) for b in A.BANDS for m in A.MODES)}
    ok = sorted(exp) == [g["serial"] for g in got]
    for g in got:
        e = exp.get(g["serial"])
        ok = ok and e is not None and sorted(e["slices"], key=order.get) == g["slices"] and abs(e["worst"] - g["worst_margin"]) < 1e-9
    check("R1 flagged_units on the REAL engine output == the fixture generator's own answer (%d flagged units: which units, which slices in order, worst margin)" % len(got), ok and len(got) >= 3, (got[:2], exp))

    # ------------------------------------------------------------------ job keys + two builds
    def job_with(name, extra):
        jp = d / ("%s_assess_job.json" % name)
        doc = json.loads(Path(paths["job"]).read_text(encoding="utf-8"))
        doc.update(extra)
        jp.write_text(json.dumps(doc), encoding="utf-8")
        return load_assess_job(jp)
    c1, p1 = job_with("rel", {"gondor_evidence": "ev/e.json", "gondor_model": "SG6311A"})
    check("J1 `gondor_evidence` resolves against the job file's folder, `gondor_model` is carried, the schema has no complaint", c1["gondor_evidence"] == str((d / "ev" / "e.json").resolve()) and c1["gondor_model"] == "SG6311A" and not [p for p in p1 if "gondor" in p], (c1.get("gondor_evidence"), p1))
    c2, p2 = job_with("badtype", {"gondor_evidence": 5})
    check("J1b a non-string `gondor_evidence` is a schema error; an unknown neighbour (`gondor_evidenc`) gets a did-you-mean", any(p.startswith("error:") and "gondor_evidence" in p for p in p2) and any("gondor_evidence" in p for p in job_with("typo", {"gondor_evidenc": "x"})[1]), p2)

    def build(name, ev_doc):
        dd = tmp / name
        pp = A.write_all(dd, with_unc=True, with_station=True)
        cc, _ = load_assess_job(pp["job"])
        if ev_doc is not None:
            Path(cc["results_dir"]).mkdir(parents=True, exist_ok=True)
            write(Path(cc["results_dir"]) / "gondor_evidence.json", ev_doc)
        out = build_report(cc)
        return cc, out
    fl_ser = [g["serial"] for g in got]
    ev_doc = {"version": 1, "units": {fl_ser[0].lower(): {"facts": [{"kind": "station", "text": "failed on one station only", "date": "2026-11-30"}, {"kind": "note", "text": "<img src=x onerror=window.PWN=1>"}]},
                                      fl_ser[1]: {"facts": [{"kind": "note", "text": "</script><b id=pwn>x</b>"}]}}}
    ca, oa = build("with_ev", ev_doc)
    cb, ob = build("no_ev", None)
    pa_, pb_ = Path(oa["written"]).read_text(encoding="utf-8"), Path(ob["written"]).read_text(encoding="utf-8")

    def var(page, name):
        m = re.search(r"var %s=(.*?);\n" % name, page, re.S)
        return m.group(1) if m else None
    same = {n: var(pa_, n) == var(pb_, n) and var(pa_, n) is not None for n in ("ASSESS_ROWS", "ASSESS_SCENARIOS", "ASSESS_DEFAULT", "ASSESS_RECS", "ASSESS_DECISIONS")}
    check("X1 ANNOTATE ONLY: with and without an evidence file the page embeds byte-identical rows, scenarios, default scenario, recommendations and decisions", all(same.values()), same)
    meta_a, meta_b = json.loads(var(pa_, "ASSESS_META")), json.loads(var(pb_, "ASSESS_META"))
    for m_ in (meta_a, meta_b):
        m_.pop("notes", None)                  # the notes name the build folder (the bands file path), which differs by construction
    check("X1b ... and an identical META (so every table the page computes starts from the same inputs; only the folder paths in the notes differ)", meta_a == meta_b, [k for k in meta_a if meta_a[k] != meta_b.get(k)])
    fa, fb = Path(ca["decisions_file"]), Path(cb["decisions_file"])
    check("X1c building with evidence changes no file the assessment owns: the decisions file is absent in both builds (the report only embeds it), or identical",
          fa.exists() == fb.exists() and (not fa.exists() or hashlib.sha256(fa.read_bytes()).hexdigest() == hashlib.sha256(fb.read_bytes()).hexdigest()))
    check("X2 the evidence reaches the page as data: a `</script>` inside a fact cannot end the script block (no raw `</script><b` in the page)", "</script><b" not in pa_ and var(pa_, "ASSESS_EVIDENCE") is not None and "<\\/script>" in pa_)
    check("X3 a missing evidence file is a warning on the build, the report still builds; an explicit path to nothing is the same",
          any("not found" in p for p in build_report(job_with("gone", {"gondor_evidence": "nope/e.json"})[0])["problems"]) and ob["written"] and not [p for p in ob["problems"] if "gondor" in p], ob["problems"])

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

    def open_page(path):
        c = br.new_context()
        pg = c.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("dialog", lambda dl: dl.accept())
        pg.goto("file:///" + str(path).replace(BS, "/"))
        pg.wait_for_timeout(500)
        pg.evaluate("document.querySelectorAll('details').forEach(x => x.open = true)")
        return pg, errs
    pg, errs = open_page(oa["written"])
    py_ev, _ = V.load_evidence(str(Path(ca["results_dir"]) / "gondor_evidence.json"))
    want_rows = V.annotate(got, py_ev)
    want_req = V.search_requests(got, py_ev)
    jsr = pg.evaluate("PADB_ASSESS.evidence()")
    check("P1 the page's evidence rows and search requests == the module's for the real report (every flagged unit, slices, margin, facts, requests); %d units carry facts" % sum(1 for r in want_rows if r["facts"]),
          jsr["rows"] == want_rows and jsr["requests"] == want_req and sum(1 for r in want_rows if r["facts"]) == 2, (jsr["rows"][:1], want_rows[:1]))
    check("P1b a failing-slice list in the page is in slice order and the worst margin is a number to 3 places in the DOM",
          pg.locator("#ev_tbody tr").count() == len(want_rows) and f"{want_rows[0]['worst_margin']:.3f}" in pg.inner_text("#ev_tbody tr:first-child"), pg.inner_text("#ev_tbody tr:first-child")[:200])
    head = pg.inner_text("#ev_head")
    nf = sum(1 for r in want_rows if r["facts"])
    check("P2 the head line counts flagged units, units with facts and units still to look up exactly", ("%d flagged unit" % len(want_rows)) in head and (", %d with Gondor facts, %d still to look up" % (nf, len(want_req))) in head, head)
    check("P3 hostile text stays text: no element made from a fact (<img>, <b id=pwn>), window.PWN never set, no script error, the page still renders the other sections",
          pg.locator("#ev_tbody img").count() == 0 and pg.locator("#pwn").count() == 0 and pg.evaluate("window.PWN") is None and errs == [] and pg.locator("#yield_tbody tr").count() > 0 and "onerror" in pg.inner_text("#ev_tbody"), errs)
    cmds = pg.inner_text("#ev_req")
    check("P4 the search list names every unit still to look up with its command text, says nothing is searched from the page; no command line for a covered unit",
          all(q["serial"] in cmds and q["command"] in cmds for q in want_req) and "not run from this page" in cmds and all(("gondor_named.py %s " % r["serial"]) not in cmds for r in want_rows if r["facts"]), cmds[:300])
    # a live spec edit changes the flagged set and the evidence follows (port of the same arithmetic as the yield table)
    before = [r["serial"] for r in pg.evaluate("PADB_ASSESS.evidence().rows")]
    pg.fill("#sc_hi", "1000000")
    pg.dispatch_event("#sc_hi", "change")
    pg.wait_for_timeout(300)
    after = pg.evaluate("PADB_ASSESS.evidence()")
    check("P5 a live scenario edit (upper spec far out) changes who is flagged: fewer flagged units than before, none outside the earlier set; the section follows (%d -> %d)" % (len(before), len(after["rows"])),
          len(after["rows"]) < len(before) and set(r["serial"] for r in after["rows"]) <= set(before) and ("%d flagged unit" % len(after["rows"])) in pg.inner_text("#ev_head"), (before, [r["serial"] for r in after["rows"]]))
    pg.reload()
    pg.wait_for_timeout(400)
    # the same arithmetic on hand tables, incl. unsafe serials and a model
    hand = [{"key": "a", "slice": {"Band": "Low"}, "units": [{"serial": "U1", "passed": False, "margin": -1.5}, {"serial": "U2", "passed": True, "margin": 2.0}, {"serial": "U 3", "passed": False, "margin": -0.25}]},
            {"key": "b", "slice": {"Band": "Mid", "Mode": "1"}, "units": [{"serial": "U1", "passed": False, "margin": -4.0}, {"serial": "U 3", "passed": True, "margin": 1.0}, {"serial": "u9;x", "passed": False, "margin": -9.0}, {"serial": "u7", "passed": False, "margin": -2.0}, {"serial": "u8 ", "passed": False, "margin": -3.0}]}]
    py_res = {"slices": [{"key": h["key"], "slice": h["slice"]} for h in hand], "units": [dict(u, key=h["key"]) for h in hand for u in h["units"]]}
    pe = {"U1": [{"kind": "note", "text": "has facts"}], "U8": [{"kind": "code", "text": "facts under the normalised key"}]}
    for model in (None, "SG6311A", "X&Y"):
        jsh = pg.evaluate("a => PADB_ASSESS.evCore(a[0], a[1], a[2])", [hand, pe, model])
        pyf = V.flagged_units(py_res)
        pyh = {"rows": V.annotate(pyf, pe), "requests": V.search_requests(pyf, pe, model=model)}
        check("P6 the page core == the module on a hand table (flagged order, labels, worst margin, requests; model %r; serials 'U 3' and 'u9;x' get no command, 'u7' only with an unsafe model; 'u8 ' finds its facts under U8)" % model,
              jsh == pyh and {q["serial"]: q["command"] is None for q in jsh["requests"]} == {"U 3": True, "u9;x": True, "u7": model == "X&Y"} and any(r["serial"] == "u8 " and r["facts"] for r in jsh["rows"]), (jsh, pyh))
    cm, _pm = job_with("withmodel", {"gondor_model": "SG6311A"})
    om = build_report(cm)
    pgm, em = open_page(om["written"])
    want_m = V.search_requests(got, {}, model="SG6311A")
    jsm = pgm.evaluate("PADB_ASSESS.evidence().requests")
    check("P8 a report built with gondor_model set: the page's search list == the module's, every command ends with --model SG6311A (the model travels job -> META -> page); no script error",
          jsm == want_m and len(jsm) == len(got) and all(q["command"].endswith("--model SG6311A") for q in jsm) and em == [], (jsm[:1], em))
    pg2, e2 = open_page(ob["written"])
    h2 = pg2.inner_text("#ev_head")
    check("P7 without an evidence file the section says 0 with facts and lists every flagged unit as still to look up; no script error",
          "0 with Gondor facts, %d still to look up" % len(got) in h2 and pg2.locator("#ev_req pre").count() == 1 and e2 == [], (h2, e2))
    br.close()
    pw.stop()
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(run())
