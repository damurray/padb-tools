r"""qa_assess_stage7e.py -- v4.0 stage 7e: the sign-off bundle (padb_assess.bundle, padb_assess_bundle.py).

Independent oracles: the yield tables are checked against the fixture's BY-CONSTRUCTION truth (assess_fixtures.make_truth: which units fail in
which band x mode), the hashes with hashlib on the files as they are on disk, the file set against the list the module promises. Layers:
  * the happy path: folder name, exact file set, manifest facts (source sha256 / rows, job hash, decision counts, who approved what and
    when), SIGNOFF.txt / summary.html content, ready = true;
  * yield_tables.csv == truth: collected yields, cleaned yields after one approved removal, a scenario that passes everything (change vs the
    first scenario exact), inconclusive flags, row set = scenarios x slices;
  * every warning from both sides (unapproved removal / rerun, missing report, approved removals with no cleaned parquet, a stale cleaned
    parquet, a tampered one) clears `ready`; the clean case has none; strict refuses and writes nothing;
  * safety: the source and every results file are byte-identical before and after; an existing bundle is never overwritten without force;
    no `.part` left behind; HTML escaping;
  * verify_bundle: clean = ok; each kind of tampering is caught (a changed file, a deleted one, an extra one, a yield table with its hash
    repaired -- only the recomputation sees that --, a manifest count repaired, a changed source);
  * diff_scenarios, the command line, the PDF (or its honest note), offline imports and annotate-only (no decision / statistics module
    imports the bundle).
Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import subprocess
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
        print("  FAIL  %s -- %s" % (desc, str(detail)[:500]))


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def tree(folder):
    return {str(p.relative_to(folder)): sha(p) for p in sorted(Path(folder).rglob("*")) if p.is_file()}


def dec(serial, sl, action="remove", approved=True):
    return {"serial": serial, "slice": sl, "action": action, "reason": "test", "evidence": {}, "source": "manual",
            "approved": approved, "by": "D. Murray" if approved else "", "when": "2026-12-04" if approved else ""}


def parse_rows(text):
    import csv
    import io
    return list(csv.DictReader(io.StringIO(text)))


def sl_of(text):
    return dict(kv.split("=", 1) for kv in text.split("; "))


def main():
    import assess_fixtures as A
    from padb_assess import apply as AP
    from padb_assess import bundle as B
    from padb_assess.job import load_assess_job
    from padb_assess.report import build_report
    truth = A.make_truth()
    root = Path(tempfile.mkdtemp(prefix="assess7e_"))
    n = [0]
    ALL_PASS = {"upper": 1e6, "lower": -1e6, "lo": 0, "hi": 5000}

    def fresh(decisions, apply=True, report=True, scenarios=None):
        n[0] += 1
        d = root / ("case%d" % n[0])
        paths = A.write_all(d)
        cfg, _ = load_assess_job(paths["job"])
        res = Path(cfg["results_dir"])
        res.mkdir(parents=True, exist_ok=True)
        Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": decisions}, indent=2), encoding="utf-8")
        sc = scenarios or {"scenarios": {"datasheet": {"spec_hi": None, "spec_lo": None, "uncertainty": "stored"},
                                         "everything passes": {"ranges": [ALL_PASS], "uncertainty": "stored"}}}
        Path(cfg["scenarios_file"]).write_text(json.dumps(sc, indent=2), encoding="utf-8")
        if report:
            build_report(cfg, recommend=False)
        if apply:
            AP.apply_job(cfg)
        return cfg, paths

    # ------------------------------------------------------------------ happy path
    cfg, paths = fresh([dec("US004", {"Band": "High"})])
    before = tree(Path(cfg["results_dir"]).parent)
    res = B.build_bundle(cfg)
    after = tree(Path(cfg["results_dir"]).parent)
    d = Path(res["dir"]) if res["dir"] else None
    check("H1 a bundle is built: no problem, a folder named <source stem>_signoff_<stamp> under the results", res["problems"] == [] and d and d.is_dir()
          and re.fullmatch(r"assess_fixture_signoff_\d{8}_\d{6}", d.name) and d.parent == Path(cfg["results_dir"]), (res["problems"], res["dir"]))
    names = sorted(p.name for p in d.iterdir())
    want = sorted(["manifest.json", "SIGNOFF.txt", "summary.html", "yield_tables.csv", "assess_fixture_assess_job.json", "scenarios.json", "decisions.json", "assess_fixture_assess.html",
                   "assess_fixture_cleaned.parquet", "assess_fixture_cleaned_decisions.json", "assess_fixture_cleaned_report.html"])
    check("H2 the folder holds exactly the promised files (job, scenarios, decisions, report, yield tables, cleaned parquet + record + summary, texts, manifest)", names == want, names)
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    ok = all((d / f["name"]).exists() and f["size"] == (d / f["name"]).stat().st_size and f["sha256"] == sha(d / f["name"]) for f in man["files"])
    check("H3 every file but the manifest is listed with its size and an independently computed sha256", ok and {f["name"] for f in man["files"]} == set(want) - {"manifest.json"}, man["files"][:2])
    check("H4 the source's sha256 and row count in the manifest equal the file on disk; the job hash too",
          man["source"]["sha256"] == sha(paths["parquet"]) and man["source"]["rows"] == len(A.make_rows()) and man["job"]["sha256"] == sha(paths["job"]), man["source"])
    check("H5 the copies are byte-identical to the originals (job, scenarios, decisions, report, cleaned parquet)",
          sha(d / "decisions.json") == sha(cfg["decisions_file"]) and sha(d / "scenarios.json") == sha(cfg["scenarios_file"]) and sha(d / paths["job"].name) == sha(paths["job"])
          and sha(d / "assess_fixture_cleaned.parquet") == sha(Path(cfg["results_dir"]) / "assess_fixture_cleaned.parquet")
          and sha(d / "assess_fixture_assess.html") == sha(Path(cfg["results_dir"]) / "assess_fixture_assess.html"))
    check("H6 decisions in the manifest: 1 approved removal, nothing unapproved, approved by D. Murray on 2026-12-04", man["decisions"]["approved"]["remove"] == 1 and man["decisions"]["unapproved_remove"] == 0
          and man["decisions"]["approvals"] == [{"by": "D. Murray", "when": "2026-12-04", "count": 1}], man["decisions"])
    check("H7 clean case: no warning, ready", man["warnings"] == [] and man["ready"] is True and res["ready"] is True and man["cleaned"]["verified"] is True, man["warnings"])
    check("H8 building the bundle changed NOTHING that already existed (every source / results file byte-identical; only the new folder appeared)",
          all(after.get(k) == v for k, v in before.items()) and {k.split("\\")[0].split("/")[0] for k in set(after) - set(before)} <= {Path(cfg["results_dir"]).name, "assess_fixture_results"}
          and all(("signoff" in k) for k in set(after) - set(before)), sorted(set(after) - set(before))[:3])
    txt = (d / "SIGNOFF.txt").read_text(encoding="utf-8")
    check("H9 SIGNOFF.txt names the source hash, the approver and date, the scenarios and says READY: yes", man["source"]["sha256"] in txt and "approved by D. Murray on 2026-12-04: 1 decision(s)" in txt
          and "everything passes" in txt and "READY: yes" in txt, txt[:400])
    page = (d / "summary.html").read_text(encoding="utf-8")
    check("H10 summary.html is self-contained text with the status and one table row per scenario x slice", "READY" in page and page.count("<tr>") >= 2 * 7 and "<script" not in page.lower(), page.count("<tr>"))

    # ------------------------------------------------------------------ yield tables vs construction
    rows = parse_rows((d / "yield_tables.csv").read_text(encoding="utf-8"))
    ds = [r for r in rows if r["scenario"] == "datasheet"]
    check("Y1 one row per scenario x slice: both scenarios, the same slice set, in file order", len(rows) == 2 * len(ds) and len(ds) == len(truth["unit_yield"]) and [r["scenario"] for r in rows[:len(ds)]] == ["datasheet"] * len(ds), (len(rows), len(ds)))
    bad = []
    for r in ds:
        s = sl_of(r["slice"])
        k = (s["Band"], s["Mode"])
        nu, nf = truth["n_units"][k], len(truth["fail_units"][k])
        rm = 1 if (k[0] == "High" and "US004" in truth["fail_units"][k]) else 0
        if int(r["units_collected"]) != nu or abs(float(r["yield_collected"]) - (1 - nf / nu)) > 1e-5:
            bad.append(("collected", k))
        if int(r["units_cleaned"]) != nu - rm or abs(float(r["yield_cleaned"]) - (1 - (nf - rm) / (nu - rm))) > 1e-5 or int(r["units_removed"]) != rm:
            bad.append(("cleaned", k))
        if r["yield_cleaned_change_vs_first"] != "":
            bad.append(("first scenario has no change", k))
    check("Y2 datasheet scenario: collected yield == by construction for every band x mode; after removing US004 from High both modes the High slices have one unit less and one failure less", not bad, bad[:3])
    ev = [r for r in rows if r["scenario"] == "everything passes"]
    bad = []
    for r, b in zip(ev, ds):
        if abs(float(r["yield_cleaned"]) - 1.0) > 1e-9 or abs(float(r["yield_cleaned_change_vs_first"]) - (1.0 - float(b["yield_cleaned"]))) > 2e-6:
            bad.append((r["slice"], r["yield_cleaned"], r["yield_cleaned_change_vs_first"]))
    check("Y3 a scenario whose limits nothing exceeds: cleaned yield 1 everywhere and the change vs the first scenario == 1 - the first's cleaned yield, exactly", not bad and len(ev) == len(ds), bad[:3])
    inc = sorted((sl_of(r["slice"])["Band"], sl_of(r["slice"])["Mode"]) for r in ds if r["inconclusive"] == "yes")
    check("Y4 the inconclusive flag == the slices with fewer than min_units by construction", inc == truth["inconclusive"], (inc, truth["inconclusive"]))
    lo_hi = [(float(r["ci_lo_cleaned"]), float(r["yield_cleaned"]), float(r["ci_hi_cleaned"])) for r in ds]
    check("Y5 the interval brackets the yield on every row (Clopper-Pearson)", all(a <= b + 1e-9 <= c + 1e-9 for a, b, c in lo_hi), lo_hi[:2])
    csvtxt = (d / "yield_tables.csv").read_text(encoding="utf-8")
    check("Y6 the CSV has the documented header and LF line ends (no CR) and is a deterministic function of the inputs (a second bundle's table is identical)",
          csvtxt.splitlines()[0] == ",".join(B.TABLE_COLS) and "\r" not in csvtxt and (lambda r2: (Path(r2["dir"]) / "yield_tables.csv").read_text(encoding="utf-8") == csvtxt)(B.build_bundle(cfg, out_dir=str(root / "again"))))

    # ------------------------------------------------------------------ warnings, both sides
    def warns(decisions, **kw):
        c, _ = fresh(decisions, **kw)
        r = B.build_bundle(c)
        return r, c
    r, _ = warns([dec("US004", {"Band": "High"}, approved=False)], apply=False)
    check("W1 an unapproved removal: warning with the count, NOT ready, the bundle is still written", r["problems"] == [] and r["dir"] and not r["ready"] and any("1 removal(s) and 0 rerun(s) are not approved" in w for w in r["warnings"]), (r["warnings"], r["problems"]))
    r, _ = warns([dec("US003", {}, action="rerun", approved=False)], apply=False)
    check("W1b an unapproved RERUN is counted too", any("0 removal(s) and 1 rerun(s)" in w for w in r["warnings"]), (r["warnings"], r["problems"]))
    r, _ = warns([dec("US003", {}, action="rerun", approved=True), dec("US001", {}, action="rerun", approved=False)], apply=False)
    check("W1d an APPROVED rerun is not counted as unapproved (1 of 2 reruns pending)", any("0 removal(s) and 1 rerun(s) are not approved" in w for w in r["warnings"]), (r["warnings"], r["problems"]))
    r, _ = warns([dec("US003", {}, action="keep", approved=False)], apply=False)
    check("W1c an unapproved KEEP is not a warning (nothing to act on); with no removals no cleaned parquet is needed: ready", r["warnings"] == [] and r["ready"], (r["warnings"], r["problems"]))
    r, _ = warns([dec("US004", {"Band": "High"})], report=False)
    check("W2 no interactive report built: warning naming it, not ready", any("interactive report" in w and "has not been built" in w for w in r["warnings"]) and not r["ready"], (r["warnings"], r["problems"]))
    r, _ = warns([dec("US004", {"Band": "High"})], apply=False)
    check("W3 approved removal but no cleaned parquet: warning, not ready", any("1 approved removal(s) but no cleaned parquet" in w for w in r["warnings"]), (r["warnings"], r["problems"]))
    c4, _ = fresh([dec("US004", {"Band": "High"})])
    Path(c4["decisions_file"]).write_text(json.dumps({"decisions": [dec("US004", {"Band": "High"}), dec("US005", {"Mode": "2"})]}, indent=2), encoding="utf-8")
    r = B.build_bundle(c4)
    check("W4 decisions.json approved MORE removals after apply ran: the cleaned parquet is stale -> warning 'different approvals', not ready", any("different approvals" in w for w in r["warnings"]) and not r["ready"], (r["warnings"], r["problems"]))
    c5, _ = fresh([dec("US004", {"Band": "High"})])
    cp = Path(c5["results_dir"]) / "assess_fixture_cleaned.parquet"
    cp.write_bytes(cp.read_bytes()[:-9] + b"tampered!!")
    r = B.build_bundle(c5)
    check("W5 a cleaned parquet that was changed after apply: warning 'fails its verification', not ready", any("fails its verification" in w for w in r["warnings"]) and not r["ready"] and r["manifest"]["cleaned"]["verified"] is False, (r["warnings"], r["problems"]))
    c5b, _ = fresh([dec("US004", {"Band": "High"})])
    import pyarrow.parquet as pq0
    cpb = Path(c5b["results_dir"]) / "assess_fixture_cleaned.parquet"
    pq0.write_table(pq0.read_table(str(cpb)).slice(1), str(cpb))      # a VALID parquet with one row fewer
    r = B.build_bundle(c5b)
    check("W5b a cleaned parquet replaced by a different but readable one: caught by the fingerprint, not ready", any("fails its verification" in w for w in r["warnings"]) and not r["ready"], (r["warnings"], r["problems"]))
    check("W5c an unreadable (corrupt) cleaned parquet is a warning too, never an exception (see W5)", any("cleaned parquet and source can be read" in w or "fails its verification" in w for w in B.build_bundle(c5, out_dir=str(root / "w5c"))["warnings"]), B.build_bundle(c5, out_dir=str(root / "w5d")))
    c6, p6 = fresh([dec("US004", {"Band": "High"})])
    Path(p6["parquet"]).write_bytes(Path(p6["parquet"]).read_bytes()[::1] + b"")
    import pyarrow.parquet as pq
    t = pq.read_table(str(p6["parquet"]))
    import pyarrow as pa
    pq.write_table(t.slice(1), str(p6["parquet"]))                 # source changed after apply
    r = B.build_bundle(c6)
    check("W6 the SOURCE changed after apply (one row fewer): the cleaned data no longer verifies -> warning, not ready", any("fails its verification" in w or "different approvals" in w for w in r["warnings"]) and not r["ready"], (r["warnings"], r["problems"]))
    c7, _ = fresh([dec("US004", {"Band": "High"}, approved=False)], apply=False)
    before7 = tree(Path(c7["results_dir"]).parent)
    r = B.build_bundle(c7, strict=True)
    check("W7 strict with a warning: refused (error), nothing written, nothing changed", r["dir"] is None and any(p.startswith("error: not ready (strict)") for p in r["problems"]) and tree(Path(c7["results_dir"]).parent) == before7, r["problems"])
    c8, _ = fresh([dec("US004", {"Band": "High"})])
    check("W7b strict with nothing to warn about: builds", B.build_bundle(c8, strict=True)["dir"] is not None)

    # ------------------------------------------------------------------ safety
    out = root / "fixed"
    r1 = B.build_bundle(cfg, out_dir=str(out))
    check("X1 --out puts the bundle exactly there", r1["dir"] == str(out) and (out / "manifest.json").exists() and not Path(str(out) + ".part").exists(), r1["problems"])
    snap = tree(out)
    r2 = B.build_bundle(cfg, out_dir=str(out))
    check("X2 an existing non-empty bundle is not overwritten without force: error, folder byte-identical", r2["dir"] is None and any("already exists" in p for p in r2["problems"]) and tree(out) == snap, r2["problems"])
    r3 = B.build_bundle(cfg, out_dir=str(out), force=True)
    check("X3 force replaces it (a new manifest time, a complete folder, no .part left)", r3["dir"] == str(out) and (out / "manifest.json").exists() and not Path(str(out) + ".part").exists(), r3["problems"])
    cx, _ = fresh([dec("US004", {"Band": "High"})])
    Path(cx["scenarios_file"]).write_text("{not json", encoding="utf-8")
    rx = B.build_bundle(cx)
    check("X4 a broken scenarios file: error, no folder created", rx["dir"] is None and rx["problems"] and not list(Path(cx["results_dir"]).glob("*_signoff_*")), rx["problems"])
    cy, _ = fresh([dec("US004", {"Band": "High"})])
    Path(cy["decisions_file"]).write_text(json.dumps({"decisions": [{"serial": "US004", "action": "remove", "approved": True}]}), encoding="utf-8")
    ry = B.build_bundle(cy)
    check("X5 an invalid decisions file (approved with nobody named): error, no folder", ry["dir"] is None and any("must name who approved" in p for p in ry["problems"]), ry["problems"])
    cz, _ = fresh([dec("US004", {"Band": "High"}, approved=False)], apply=False)
    Path(cz["decisions_file"]).unlink()
    rz = B.build_bundle(cz)
    check("X6 no decisions file at all: still a bundle (empty decisions written into it), no crash", rz["dir"] and json.loads((Path(rz["dir"]) / "decisions.json").read_text(encoding="utf-8")) == {"decisions": []}, rz["problems"])
    ce, _ = fresh([dec("US004", {"Band": "<script>alert(1)</script>"}, approved=True)], apply=False)
    sc = {"scenarios": {"a<b>": {"spec_hi": None, "spec_lo": None, "uncertainty": "stored"}}}
    Path(ce["scenarios_file"]).write_text(json.dumps(sc), encoding="utf-8")
    d_ = json.loads(Path(ce["decisions_file"]).read_text(encoding="utf-8"))
    d_["decisions"][0]["by"] = "<img src=x onerror=alert(2)>"
    Path(ce["decisions_file"]).write_text(json.dumps(d_), encoding="utf-8")
    re_ = B.build_bundle(ce)
    pg = (Path(re_["dir"]) / "summary.html").read_text(encoding="utf-8") if re_["dir"] else ""
    check("X7 hostile text in an approver name / scenario name is escaped in summary.html (no raw tag)", re_["dir"] and "<img src=x" not in pg and "&lt;img src=x" in pg and "a<b>" not in pg and "a&lt;b&gt;" in pg, re_["problems"])

    cf, _ = fresh([dec("US004", {"Band": "High"})])
    orig = B._summary_html
    B._summary_html = lambda m, rows: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        rf = B.build_bundle(cf, out_dir=str(root / "failing"))
    finally:
        B._summary_html = orig
    check("X8 an error while writing the bundle: reported as an error, no result folder and no .part folder left behind", rf["dir"] is None and any("could not write the bundle: boom" in p for p in rf["problems"])
          and not (root / "failing").exists() and not (root / "failing.part").exists(), rf["problems"])
    orig_pdf = B._html_to_pdf
    B._html_to_pdf = lambda s, o: "summary.pdf not written: simulated"
    try:
        rn = B.build_bundle(cf, out_dir=str(root / "nopdf"), pdf=True)
    finally:
        B._html_to_pdf = orig_pdf
    check("X9 a failing PDF step is a warning in the result, the bundle is still complete and no pdf is listed", rn["dir"] and "summary pdf" not in [f["role"] for f in rn["manifest"]["files"]] and "summary.pdf not written: simulated" in rn["warnings"], rn["warnings"])

    import time as _time
    real_rename, calls = Path.rename, [0]

    def flaky(self, target):
        calls[0] += 1
        if calls[0] <= 2:
            raise PermissionError(5, "Access is denied")
        return real_rename(self, target)
    real_sleep = _time.sleep
    _time.sleep = lambda s_: None
    Path.rename = flaky
    try:
        rr = B.build_bundle(cf, out_dir=str(root / "renamed"))
    finally:
        Path.rename = real_rename
        _time.sleep = real_sleep
    check("X10 a rename refused twice (Windows holding the new files) is retried and the bundle is written", rr["dir"] == str(root / "renamed") and (root / "renamed" / "manifest.json").exists() and calls[0] == 3, (rr["problems"], calls))
    Path.rename = lambda self, target: (_ for _ in ()).throw(PermissionError(5, "Access is denied"))
    _time.sleep = lambda s_: None
    try:
        rr2 = B.build_bundle(cf, out_dir=str(root / "renamed2"))
    finally:
        Path.rename = real_rename
        _time.sleep = real_sleep
    check("X11 a rename that is ALWAYS refused ends as an error with no folder and no .part left", rr2["dir"] is None and any("could not write the bundle" in p for p in rr2["problems"]) and not (root / "renamed2").exists() and not (root / "renamed2.part").exists(), rr2["problems"])

    # ------------------------------------------------------------------ verify_bundle
    good = B.verify_bundle(d, cfg)
    check("V1 a fresh bundle verifies (every hash, the decision counts, the source hash and the yield recomputation)", good["ok"] and len(good["checks"]) >= len(man["files"]) + 4, [c for c in good["checks"] if not c[1]])

    def tampered(fn, with_cfg=True):
        t = root / ("tamper%d" % n[0])
        n[0] += 1
        import shutil
        shutil.copytree(d, t)
        fn(t)
        return B.verify_bundle(t, cfg if with_cfg else None)

    def failed(rep):
        return [c[0] for c in rep["checks"] if not c[1]]

    def repair(t, name):
        m = json.loads((t / "manifest.json").read_text(encoding="utf-8"))
        for f in m["files"]:
            if f["name"] == name:
                f["size"], f["sha256"] = (t / name).stat().st_size, sha(t / name)
        (t / "manifest.json").write_text(json.dumps(m, indent=2), encoding="utf-8")
    rp = tampered(lambda t: (t / "decisions.json").write_text("{\"decisions\": []}\n", encoding="utf-8"))
    check("V2 a changed file is caught (hash and size no longer as listed)", not rp["ok"] and any(c.startswith("decisions.json") for c in failed(rp)), failed(rp))
    rp = tampered(lambda t: (t / "SIGNOFF.txt").unlink())
    check("V3 a deleted file is caught", not rp["ok"] and any(c.startswith("SIGNOFF.txt") for c in failed(rp)), failed(rp))
    rp = tampered(lambda t: (t / "extra.txt").write_text("x"))
    check("V4 a file the manifest does not list is caught", not rp["ok"] and any("no file in the folder" in c for c in failed(rp)), failed(rp))

    def edit_yield(t):
        s = (t / "yield_tables.csv").read_text(encoding="utf-8").replace(",1,", ",0.5,", 1)
        (t / "yield_tables.csv").write_text(s, encoding="utf-8", newline="")
        repair(t, "yield_tables.csv")
    rp = tampered(edit_yield)
    check("V5 a yield table edited AND its hash repaired in the manifest passes the hash check but FAILS the recomputation (only possible with the job)",
          not rp["ok"] and failed(rp) == ["yield_tables.csv equals a fresh computation from the bundle's scenarios + decisions"], failed(rp))
    rp = tampered(edit_yield, with_cfg=False)
    check("V5b ... and without the job the recomputation is not attempted (only the hashes are checked): ok, so the check list is shorter", rp["ok"] and len(rp["checks"]) < len(good["checks"]))

    def edit_dec(t):
        dd = json.loads((t / "decisions.json").read_text(encoding="utf-8"))
        dd["decisions"][0]["by"] = "somebody else"
        (t / "decisions.json").write_text(json.dumps(dd), encoding="utf-8")
        repair(t, "decisions.json")
    rp = tampered(edit_dec, with_cfg=False)
    check("V6 decisions.json edited with its hash repaired: the manifest's recorded approvers no longer match -> caught", not rp["ok"] and any("decision counts" in c for c in failed(rp)), failed(rp))
    rp = tampered(lambda t: (t / "manifest.json").write_text("{nope"))
    check("V7 an unreadable manifest is a failed check, not an exception", not rp["ok"] and any("valid JSON" in c for c in failed(rp)), failed(rp))
    rp = B.verify_bundle(root / "nothing_here")
    check("V7b a folder with no manifest fails cleanly", not rp["ok"] and rp["checks"][0][0] == "manifest.json present")
    cs, ps = fresh([dec("US004", {"Band": "High"})])
    rs = B.build_bundle(cs)
    ok0 = B.verify_bundle(rs["dir"], cs)["ok"]
    pq.write_table(pq.read_table(str(ps["parquet"])).slice(1), str(ps["parquet"]))
    rep_s = B.verify_bundle(rs["dir"], cs)
    check("V8 the source file changed after the bundle was made: the source-hash check FAILS and the yield recomputation is skipped (not reported as a pass)", ok0 and not rep_s["ok"]
          and any("the source file is the one the bundle was made from" in c for c in failed(rep_s)) and not any("fresh computation" in c[0] for c in rep_s["checks"]), failed(rep_s))

    # ------------------------------------------------------------------ diff_scenarios
    a = {"spec_hi": None, "spec_lo": None, "uncertainty": "stored"}
    check("D1 identical scenarios -> no difference", B.diff_scenarios(a, copy.deepcopy(a)) == [])
    check("D2 spec_hi / spec_lo changes in words (data's own -> 5; 3 -> 4)", B.diff_scenarios(a, dict(a, spec_hi=5.0)) == ["spec_hi data's own -> 5.0"] and B.diff_scenarios(dict(a, spec_lo=3), dict(a, spec_lo=4)) == ["spec_lo 3 -> 4"])
    check("D3 uncertainty: stored -> total / split in words; same total twice -> none",
          B.diff_scenarios(a, dict(a, uncertainty={"mode": "total", "value": 1.2})) == ["uncertainty stored -> total 1.2"]
          and B.diff_scenarios(a, dict(a, uncertainty={"mode": "split", "mu": 1, "denv": 2, "gb": 3})) == ["uncertainty stored -> split mu 1 + denv 2 + gb 3"]
          and B.diff_scenarios(dict(a, uncertainty={"mode": "total", "value": 1}), dict(a, uncertainty={"mode": "total", "value": 1})) == [])
    check("D4 ranges: count change and an edit with the same count are both reported", B.diff_scenarios(a, dict(a, ranges=[ALL_PASS])) == ["ranges 0 -> 1"]
          and B.diff_scenarios(dict(a, ranges=[ALL_PASS]), dict(a, ranges=[dict(ALL_PASS, upper=2)])) == ["ranges 1 -> 1 (edited)"])
    check("D5 the manifest carries the difference of each later scenario vs the first", man["scenarios"]["names"] == ["datasheet", "everything passes"] and man["scenarios"]["diff_vs_first"] == {"everything passes": ["ranges 0 -> 1"]}, man["scenarios"])

    # ------------------------------------------------------------------ command line
    def cli(*args):
        r = subprocess.run([sys.executable, str(HERE / "padb_assess_bundle.py")] + list(args), capture_output=True, text=True, cwd=str(HERE))
        return r.returncode, r.stdout
    cc, pc = fresh([dec("US004", {"Band": "High"})])
    rc, so = cli(str(pc["job"]), "--out", str(root / "cli1"))
    check("L1 CLI: exit 0, prints the folder, the file count and READY", rc == 0 and "READY" in so and "NOT READY" not in so and (root / "cli1" / "manifest.json").exists(), (rc, so))
    rc, so = cli("--verify", str(root / "cli1"), "--job", str(pc["job"]))
    check("L2 CLI --verify with the job: exit 0 'verified'", rc == 0 and so.strip().endswith("verified") and "FAIL" not in so, (rc, so))
    (root / "cli1" / "SIGNOFF.txt").write_text("edited")
    rc, so = cli("--verify", str(root / "cli1"))
    check("L3 CLI --verify on a changed bundle: exit 2, the failing check named, 'NOT verified'", rc == 2 and "FAIL  SIGNOFF.txt" in so and "NOT verified" in so, (rc, so))
    c2, p2 = fresh([dec("US004", {"Band": "High"}, approved=False)], apply=False)
    rc, so = cli(str(p2["job"]), "--strict", "--out", str(root / "cli2"))
    check("L4 CLI --strict on a not-ready assessment: exit 2, the reason printed, no folder", rc == 2 and "not ready (strict)" in so and not (root / "cli2").exists(), (rc, so))
    rc, so = cli(str(p2["job"]), "--out", str(root / "cli3"))
    check("L5 CLI without --strict on the same: exit 0, 'warning:' lines and NOT READY, the bundle written", rc == 0 and "warning:" in so and "NOT READY" in so and (root / "cli3" / "manifest.json").exists(), (rc, so))
    rc, so = cli(str(root / "missing_job.json"))
    check("L6 CLI with a missing job: exit 2, an error line", rc == 2 and "cannot read" in so, (rc, so))
    pj = json.loads(Path(pc["job"]).read_text(encoding="utf-8"))
    bad_job = Path(pc["job"]).with_name("plot_job.json")
    bad_job.write_text(json.dumps({"csv_path": "x.csv"}), encoding="utf-8")
    rc, so = cli(str(bad_job))
    check("L6b CLI with a plot job (not an assessment): exit 2", rc == 2 and "not an assessment job" in so, (rc, so))

    # ------------------------------------------------------------------ the PDF
    cp_, _ = fresh([dec("US004", {"Band": "High"})])
    rpdf = B.build_bundle(cp_, pdf=True)
    pdf = Path(rpdf["dir"]) / "summary.pdf" if rpdf["dir"] else None
    listed = [f["name"] for f in rpdf["manifest"]["files"]] if rpdf["manifest"] else []
    if pdf and pdf.exists():
        check("P1 --pdf: summary.pdf is a real PDF, listed and hashed in the manifest, and verifies", pdf.read_bytes()[:4] == b"%PDF" and "summary.pdf" in listed and B.verify_bundle(rpdf["dir"], cp_)["ok"], listed)
    else:
        check("P1 --pdf without a usable browser: no pdf listed, an honest note in the warnings, the bundle is still complete and ready state unchanged", "summary.pdf" not in listed
              and any("summary.pdf not written" in w for w in rpdf["warnings"]) and rpdf["dir"] and rpdf["ready"], rpdf["warnings"])
        print("  ok*   (no Playwright Chromium here: the PDF tier is an environment skip, not a gap)")
    check("P1b without --pdf no pdf is written", not (d / "summary.pdf").exists())

    # ------------------------------------------------------------------ offline / annotate only
    src = (HERE / "padb_assess" / "bundle.py").read_text(encoding="utf-8") + (HERE / "padb_assess_bundle.py").read_text(encoding="utf-8")
    imps = set(re.findall(r"^(?:from|import)\s+([A-Za-z_][\w]*)", src, re.M))
    check("O1 offline: bundle + CLI import only standard modules (csv, datetime, html, io, json, math, shutil, pathlib, argparse, sys) and padb_assess; Playwright only inside the PDF helper",
          imps <= {"__future__", "csv", "datetime", "html", "io", "json", "math", "shutil", "pathlib", "argparse", "sys", "padb_assess"} and "subprocess" not in src and "urllib" not in src and "socket" not in src, imps)
    pa = HERE / "padb_assess"
    hits = [f.name for f in pa.glob("*.py") if f.name not in ("bundle.py",) and re.search(r"from \.bundle|import bundle|padb_assess\.bundle", f.read_text(encoding="utf-8"))]
    check("O2 annotate only / separate: no other padb_assess module imports the bundle (no decision or statistic can depend on it)", hits == [], hits)
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
