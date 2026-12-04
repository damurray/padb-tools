r"""qa_assess_stage7f.py -- v4.0 stage 7f (parts 1 and 2): test-point reduction on cleaned data, and the watcher's `assess` tag.

Part 1 (padb_assess/reduce_link.py, padb_assess_reduce.py): the reducer is run on the CLEANED parquet only when that file is unmodified and
made from the CURRENT approvals. Oracles: hashlib on the files, the reducer's own report produced by a direct run on the same file (the link
adds no maths: reports are identical), and the by-construction fixture (a failing unit removed -> a different, smaller protected set).
Part 2 (padb_assess/watch_hook.py, padb_watch.py): a stream marked `assess` gets the recommendations + report after its analysis, every
decision left UNAPPROVED, nothing applied / bundled / removed, a failing assessment never changes the analysis' status.
Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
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


def main():
    import assess_fixtures as A
    from padb_assess import apply as AP
    from padb_assess import reduce_link as RL
    from padb_assess import watch_hook as WH
    from padb_assess.job import load_assess_job
    import padb_watch as W
    root = Path(tempfile.mkdtemp(prefix="assess7f_"))
    n = [0]

    def fresh(decisions, apply=True):
        n[0] += 1
        d = root / ("case%d" % n[0])
        paths = A.write_all(d)
        cfg, _ = load_assess_job(paths["job"])
        Path(cfg["results_dir"]).mkdir(parents=True, exist_ok=True)
        Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": decisions}, indent=2), encoding="utf-8")
        if apply:
            AP.apply_job(cfg)
        return cfg, paths

    def direct(parquet, out, *args):
        r = subprocess.run([sys.executable, str(HERE / "padb_testpoint_reduce.py"), str(parquet), "--out", str(out), "--quiet", "--x-col", A.X_COL] + list(args), capture_output=True, text=True, cwd=str(HERE))
        return r.returncode

    # ================================================================== part 1: the reduction link
    cfg, paths = fresh([dec("US004", {"Band": "High"})])
    results = Path(cfg["results_dir"])
    cleaned = results / "assess_fixture_cleaned.parquet"
    before = {"src": sha(paths["parquet"]), "cleaned": sha(cleaned)}
    res = RL.reduce_cleaned(cfg)
    out = results / "testpoint_reduce"
    check("A1 reduction on the cleaned parquet: no problem, report .txt + .csv + .source.json under <results>/testpoint_reduce, named after the CLEANED file",
          res["problems"] == [] and sorted(p.name for p in out.iterdir()) == ["assess_fixture_cleaned_testpoint_reduction.csv", "assess_fixture_cleaned_testpoint_reduction.source.json",
                                                                              "assess_fixture_cleaned_testpoint_reduction.txt"], (res["problems"], list(out.iterdir()) if out.exists() else None))
    d1 = root / "direct1"
    direct(cleaned, d1)
    check("A2 ZERO NEW MATHS: the link's report (txt and csv) is byte-identical to running the reducer directly on that file", (out / "assess_fixture_cleaned_testpoint_reduction.csv").read_bytes() == (d1 / "assess_fixture_cleaned_testpoint_reduction.csv").read_bytes()
          and (out / "assess_fixture_cleaned_testpoint_reduction.txt").read_text(encoding="utf-8").split("\n")[2:] == (d1 / "assess_fixture_cleaned_testpoint_reduction.txt").read_text(encoding="utf-8").split("\n")[2:])
    d2 = root / "direct2"
    direct(paths["parquet"], d2)
    check("A3 the cleaned data matters: the reducer's report on the CLEANED file differs from its report on the source (the removed failing unit no longer protects its frequencies)",
          (out / "assess_fixture_cleaned_testpoint_reduction.csv").read_bytes() != (d2 / "assess_fixture_assess_fixture_testpoint_reduction.csv").read_bytes()
          if (d2 / "assess_fixture_assess_fixture_testpoint_reduction.csv").exists() else
          (out / "assess_fixture_cleaned_testpoint_reduction.csv").read_bytes() != next(d2.glob("*_testpoint_reduction.csv")).read_bytes(), list(d2.iterdir()))
    prov = json.loads((out / "assess_fixture_cleaned_testpoint_reduction.source.json").read_text(encoding="utf-8"))
    check("A4 provenance: cleaned sha256 / source sha256 equal the files on disk (hashlib), rows removed 52, one approved removal, the exact command recorded",
          prov["cleaned"]["sha256"] == before["cleaned"] and prov["source"]["sha256"] == before["src"] and prov["rows_removed"] == 52 and prov["approved_removals"] == 1
          and prov["command"][1].endswith("padb_testpoint_reduce.py") and prov["command"][2] == str(cleaned) and "--x-col" in prov["command"], prov)
    check("A5 the link changed neither the source nor the cleaned parquet (byte-identical)", sha(paths["parquet"]) == before["src"] and sha(cleaned) == before["cleaned"])
    r2 = RL.reduce_cleaned(cfg, ["--mode", "absolute", "--eps", "0.5"], out_dir=str(root / "o2"))
    txt = next((root / "o2").glob("*.txt")).read_text(encoding="utf-8") if r2["problems"] == [] else ""
    check("A6 extra arguments go through to the reducer unchanged (--mode absolute --eps 0.5 shows in its report); --out is honoured", r2["problems"] == [] and "absolute" in txt.lower() and "0.5" in txt, r2["problems"])
    check("A6b the job's x_col is passed automatically but an explicit --x-col is not doubled", r2["argv"].count("--x-col") == 1 and RL.reduce_cleaned(cfg, ["--x-col", A.X_COL], out_dir=str(root / "o3"))["argv"].count("--x-col") == 1)
    # refusals
    c0, _ = fresh([dec("US004", {"Band": "High"})], apply=False)
    r = RL.reduce_cleaned(c0)
    check("B1 no cleaned parquet (apply not run): refused with an error naming the fix, nothing run, no output folder", any(p.startswith("error: no cleaned parquet") for p in r["problems"]) and not (Path(c0["results_dir"]) / "testpoint_reduce").exists() and r["argv"] == [], r["problems"])
    c1, _ = fresh([dec("US004", {"Band": "High"})])
    cp1 = Path(c1["results_dir"]) / "assess_fixture_cleaned.parquet"
    cp1.write_bytes(cp1.read_bytes() + b"x")
    r = RL.reduce_cleaned(c1)
    check("B2 a cleaned parquet that differs from its record's sha256: refused, nothing run", any("does not match its record" in p for p in r["problems"]) and not (Path(c1["results_dir"]) / "testpoint_reduce").exists(), r["problems"])
    c2, _ = fresh([dec("US004", {"Band": "High"})])
    Path(c2["decisions_file"]).write_text(json.dumps({"decisions": [dec("US004", {"Band": "High"}), dec("US005", {"Mode": "2"})]}), encoding="utf-8")
    r = RL.reduce_cleaned(c2)
    check("B3 decisions.json now approves a different set than the cleaned parquet was made from (stale): refused, nothing run", any("different approvals" in p and p.startswith("error:") for p in r["problems"]) and r["argv"] == [], r["problems"])
    r = RL.reduce_cleaned(c2, allow_stale=True)
    check("B3b allow_stale downgrades ONLY that to a warning and runs", any(p.startswith("warning:") and "different approvals" in p for p in r["problems"]) and not any(p.startswith("error:") for p in r["problems"]) and r["written"], r["problems"])
    c3, _ = fresh([dec("US004", {"Band": "High"}, approved=False)])
    check("B4 nothing approved -> apply wrote no cleaned file -> refused (use the source directly)", any("padb_testpoint_reduce.py on the source directly" in p for p in RL.reduce_cleaned(c3)["problems"]))
    c4, _ = fresh([dec("US004", {"Band": "High"})])
    (Path(c4["results_dir"]) / "assess_fixture_cleaned_decisions.json").write_text("{nope", encoding="utf-8")
    check("B5 an unreadable record: an error, not an exception", any(p.startswith("error:") for p in RL.reduce_cleaned(c4)["problems"]))
    r = RL.reduce_cleaned(cfg, ["--mode", "bogus"], out_dir=str(root / "o4"))
    check("B6 the reducer failing (bad option, exit 2): an error naming the exit code, no provenance file written", any("exited 2" in p for p in r["problems"]) and r["provenance"] is None and not list((root / "o4").glob("*.source.json")), r["problems"])
    # CLI
    def cli(*args):
        q = subprocess.run([sys.executable, str(HERE / "padb_assess_reduce.py")] + list(args), capture_output=True, text=True, cwd=str(HERE))
        return q.returncode, q.stdout
    rc, so = cli(str(paths["job"]), "--out", str(root / "cli1"), "--", "--mode", "absolute", "--eps", "0.5")
    check("C1 CLI: exit 0, lists what it wrote and the source record; arguments after -- reach the reducer", rc == 0 and "wrote " in so and "source record" in so and "absolute" in next((root / "cli1").glob("*.txt")).read_text(encoding="utf-8").lower(), (rc, so))
    rc, so = cli(str(c0["_job_path"]))
    check("C2 CLI refusal: exit 2 and the error printed", rc == 2 and "no cleaned parquet" in so, (rc, so))
    rc, so = cli(str(root / "nope.json"))
    check("C3 CLI missing job: exit 2", rc == 2 and "cannot read" in so, (rc, so))

    # ================================================================== part 2: the watcher's assess tag
    def plot_job_runner(src, res_dir, opts, timeout, status="ok", with_job=True):
        jd = Path(res_dir) / "jobs"
        jd.mkdir(parents=True, exist_ok=True)
        jp = jd / "fx_v2_job.json"
        jp.write_text(json.dumps({"parquet_path": str(src), "x_col": A.X_COL, "x_label": A.X_COL, "x_unit": "MHz", "title_prefix": "fx", "description": "fx",
                                  "results_dir": str(Path(res_dir) / "results")}), encoding="utf-8")
        a = {"name": "fx", "status": status, "views": [], "index": None, "tier": None, "error": None, "issues": 0}
        if with_job:
            a["job"] = str(jp)
        return {"ok": status == "ok", "error": None if status == "ok" else "x", "analyses": [a]}

    def watched(opts=None, stream_settings=None, runner=plot_job_runner, assess_runner=None, sub=""):
        n[0] += 1
        wd = root / ("watch%d" % n[0])
        (wd / "in" / sub).mkdir(parents=True)
        pq = wd / "in" / sub / "Fixture_20261204-101010.parquet"
        shutil.copy(A.write_all(wd / "fix")["parquet"], pq)
        w = W.Watcher([wd / "in"], wd / "out", settle_s=0, recheck_s=0, runner=runner, log=lambda m: None, opts=opts or {}, stream_settings=stream_settings)
        if assess_runner:
            w.assess_runner = assess_runner
        stats = w.run_pass()
        ent = next(iter(w.ledger.entries.values()))
        return wd, stats, ent, pq

    wd, stats, ent, pq = watched({"assess": True})
    ass = ent.get("assess") or []
    check("D1 a stream with assess: the analysis is done AND one assessment entry says ok with a job, a report and a decisions file", stats["ok"] == 1 and ent["status"] == "done" and len(ass) == 1 and ass[0]["status"] == "ok"
          and all(ass[0][k] and Path(ass[0][k]).exists() for k in ("assess_job", "report", "decisions")), ent.get("assess"))
    dj = json.loads(Path(ass[0]["decisions"]).read_text(encoding="utf-8"))["decisions"]
    check("D2 EVERY recommendation is left unapproved with nobody named (oracle: the JSON itself), and there ARE recommendations (the fixture has failing units)", len(dj) >= 3 and all(d["approved"] is False and d["by"] == "" and d["when"] == "" for d in dj), (len(dj), dj[:1]))
    produced = sorted(p.name for p in Path(ass[0]["assess_job"]).parent.rglob("*") if p.is_file())
    check("D3 nothing was applied, bundled or reduced: no cleaned parquet, no sign-off bundle, no test-point report anywhere under the stream folder",
          not [p for p in produced if "cleaned" in p or "signoff" in p or "testpoint" in p] and not list((wd / "out").rglob("*_cleaned*")) and not list((wd / "out").rglob("*signoff*")), produced)
    snap = list((wd / "out" / "_inputs").rglob("*.parquet"))
    check("D4 the watched file and its snapshot are untouched by the assessment (the snapshot hashes equal the input)", snap and all(sha(s) == sha(pq) for s in snap), snap)
    wd2, stats2, ent2, _ = watched({"assess": False})
    check("D5 without the tag: no assessment key, no assess folder (the pre-7f behaviour)", "assess" not in ent2 and not list((wd2 / "out").rglob("assess")), ent2.keys())
    wd3, stats3, ent3, _ = watched({"assess": True}, runner=lambda s, r, o, t: plot_job_runner(s, r, o, t, status="failed"))
    check("D6 an analysis that failed is not assessed", "assess" not in ent3 and ent3["status"] in ("failed", "gave_up"), ent3.get("status"))
    wd4, stats4, ent4, _ = watched({"assess": True}, runner=lambda s, r, o, t: plot_job_runner(s, r, o, t, with_job=False))
    check("D7 an analysis with no plot job recorded is skipped with the reason; the analysis itself stays done", ent4["status"] == "done" and ent4["assess"][0]["status"] == "skipped" and "no plot job" in ent4["assess"][0]["problems"][0], ent4.get("assess"))
    wd5, stats5, ent5, _ = watched({"assess": True}, assess_runner=lambda argv, t: (1, "boom\nreal failure here"))
    check("D8 the assessment FAILING does not change the analysis: status done, ok counted, the failure and its last line recorded", ent5["status"] == "done" and stats5["ok"] == 1 and ent5["assess"][0]["status"] == "failed"
          and "padb_assess exited 1" in ent5["assess"][0]["problems"][0] and "real failure here" in ent5["assess"][0]["problems"][0], ent5.get("assess"))
    wd6, stats6, ent6, _ = watched({"assess": True}, assess_runner=lambda argv, t: (_ for _ in ()).throw(RuntimeError("kaboom")))
    check("D9 an exception inside the assessment is recorded, never raised: analysis done", ent6["status"] == "done" and ent6["assess"][0]["status"] == "failed" and "kaboom" in ent6["assess"][0]["problems"][0], ent6.get("assess"))
    wd7, stats7, ent7, _ = watched({"assess": True, "assess_purpose": "NPI"})
    rep = Path(ent7["assess"][0]["report"]).read_text(encoding="utf-8")
    check("D10 assess_purpose reaches the job and the report (the NPI checklist panel is in the page); without it no panel", 'purpose' in json.loads(Path(ent7["assess"][0]["assess_job"]).read_text(encoding="utf-8"))
          and "NPI" in rep and "NPI" not in Path(ent["assess"][0]["report"]).read_text(encoding="utf-8").split("<h2>Scenario")[0][-3000:], ent7["assess"][0]["problems"])
    giant = lambda s, r, o, t: plot_job_runner(s, r, o, t, status="giant") if False else {"ok": True, "error": None, "analyses": [dict(plot_job_runner(s, r, o, t)["analyses"][0], status="giant")]}
    wd8, stats8, ent8, _ = watched({"assess": True}, runner=giant)
    check("D11 a `giant` analysis (too big to build here) is skipped with the reason", ent8["assess"][0]["status"] == "skipped" and "giant" in ent8["assess"][0]["problems"][0], ent8.get("assess"))
    # a second pass over the same file: nothing new, nothing re-assessed
    ledger_before = (wd / "out" / "watch_ledger.json").read_bytes()
    W.Watcher([wd / "in"], wd / "out", settle_s=0, recheck_s=0, runner=plot_job_runner, log=lambda m: None, opts={"assess": True}).run_pass()
    check("D12 a second pass over an analysed file does nothing (ledger unchanged, so the assessment is not repeated)", (wd / "out" / "watch_ledger.json").read_bytes() == ledger_before)
    # per-stream settings
    sf = root / "streams.json"
    sf.write_text(json.dumps({"streams": {"Fixture*": {"assess": True, "assess_purpose": "Production"}}, "default": {}}), encoding="utf-8")
    settings, probs = W.load_stream_settings(str(sf))
    check("E1 the streams file accepts assess (bool) and assess_purpose (text) without a problem", probs == [] and settings["streams"][0][1] == {"assess": True, "assess_purpose": "Production"}, probs)
    sf2 = root / "streams_bad.json"
    sf2.write_text(json.dumps({"default": {"assess": "yes", "assess_purpose": ""}}), encoding="utf-8")
    _, probs2 = W.load_stream_settings(str(sf2))
    check("E2 a non-boolean assess and an empty purpose are reported as problems and skipped", len(probs2) == 2 and any("'assess' must be true or false" in p or "'assess'" in p for p in probs2), probs2)
    eff = W.opts_for_stream({}, settings, "Fixture")
    check("E3 a matching stream pattern turns the tag on for that stream only; another stream stays off", eff.get("assess") is True and eff.get("assess_purpose") == "Production" and not W.opts_for_stream({}, settings, "Other").get("assess"), eff)
    wd9, stats9, ent9, _ = watched({}, stream_settings=settings, sub="Fixture - me")
    check("E4 end to end through a streams file: a stream named like the pattern is assessed, with its purpose", ent9["assess"][0]["status"] == "ok" and ent9["opts"].get("assess") is True, ent9.get("opts"))
    h = subprocess.run([sys.executable, str(HERE / "padb_watch.py"), "--help"], capture_output=True, text=True, cwd=str(HERE)).stdout
    check("E5 the command line has --assess and --assess-purpose", "--assess " in h and "--assess-purpose" in h and "UNAPPROVED" in h, h[-400:])

    # ---- survivors of the first mutation run, each closed by a direct check
    c6, _ = fresh([dec("US004", {"Band": "High"})])
    (Path(c6["results_dir"]) / "assess_fixture_cleaned_decisions.json").unlink()
    check("B7 the cleaned parquet WITHOUT its record is refused with the 'no cleaned parquet ... apply first' message (not a file-read error)", any(p.startswith("error: no cleaned parquet") for p in RL.reduce_cleaned(c6)["problems"]), RL.reduce_cleaned(c6)["problems"])
    c7, _ = fresh([dec("US004", {"Band": "High"})])
    Path(c7["decisions_file"]).write_text(json.dumps({"decisions": [{"serial": "US004", "action": "remove", "approved": True}]}), encoding="utf-8")
    r7 = RL.reduce_cleaned(c7)
    check("B8 an invalid decisions file (approved with nobody named): an error naming it, nothing run", any("must name who approved" in p and p.startswith("error:") for p in r7["problems"]) and r7["argv"] == [], r7["problems"])
    wd10, _, ent10, _ = watched({"assess": True})
    aj = Path(ent10["assess"][0]["assess_job"])
    check("D13 the assessment job and its results live in <stream result folder>/assess (not mixed into the analysis folder)", aj.parent == wd10 / "out" / ent10["stream"] / ent10["stem"] / "assess" and "assess" in Path(ent10["assess"][0]["report"]).parts, aj)
    wd11, _, ent11, _ = watched({"assess": True}, assess_runner=lambda argv, t: (0, "ok but nothing written"))
    check("D14 padb_assess exiting 0 without writing a report is a FAILURE, never 'ok'", ent11["assess"][0]["status"] == "failed" and "no report was written" in " ".join(ent11["assess"][0]["problems"]), ent11.get("assess"))
    fx = plot_job_runner(wd11 / "in" / "Fixture_20261204-101010.parquet", root / "hookdir", {}, 0)["analyses"]
    boom = WH.assess_analyses(fx, root / "hookdir", runner=lambda argv, t: (_ for _ in ()).throw(RuntimeError("kaboom")))
    check("D15 the hook ITSELF never raises: a crashing runner returns a failed entry that keeps the analysis name and the message", len(boom) == 1 and boom[0]["name"] == "fx" and boom[0]["status"] == "failed" and "kaboom" in boom[0]["problems"][0], boom)
    again = WH.assess_analyses(fx, root / "hookdir", runner=lambda argv, t: (1, "x"))
    check("D16 the job maker's own notes are passed on (an existing assessment job is kept: the 'already exists -- kept' note is in the entry's problems)", any("already exists" in p and "kept" in p for p in again[0]["problems"]), again)
    orig_hook = WH.assess_analyses
    WH.assess_analyses = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("hook exploded"))
    try:
        wd12, st12, ent12, _ = watched({"assess": True})
    finally:
        WH.assess_analyses = orig_hook
    check("D17 if the hook module itself explodes the analysis is STILL done (counted ok) and the explosion is recorded under assess", ent12["status"] == "done" and st12["ok"] == 1 and ent12["assess"][0]["status"] == "failed" and "hook exploded" in ent12["assess"][0]["problems"][0], ent12.get("assess"))
    fake = root / "fake_analyze.py"
    fake.write_text("import json" + chr(10) + "print(json.dumps({'ok': True, 'analyses': [{'name': 'n', 'status': 'ok', 'job': 'J:/x_v2_job.json', 'views': ['scatter'], 'index': 'i.html', 'job_issues': []}]}))" + chr(10), encoding="utf-8")
    ra = W.run_analysis(pq, root / "ra_out", {}, 60, argv_prefix=[sys.executable, str(fake)])
    check("D18 run_analysis carries each analysis' plot job path through to the watcher (the hook's input)", ra["ok"] and ra["analyses"][0]["job"] == "J:/x_v2_job.json", ra)
    seen = {}

    class StubWatcher:
        def __init__(self, roots, out, **kw):
            seen.update(kw)

        def log(self, m):
            pass

        def run_pass(self, dry_run=False):
            return {"scanned": 0, "new": 0, "ok": 0, "failed": 0, "gave_up": 0, "incomplete": 0, "vanished": 0}
    real = W.Watcher
    W.Watcher = StubWatcher
    try:
        (root / "mainin").mkdir(exist_ok=True)
        rc = W.main(["--watch", str(root / "mainin"), "--out", str(root / "mainout"), "--once", "--assess", "--assess-purpose", "NPI"])
    finally:
        W.Watcher = real
    check("D19 padb_watch main() passes --assess and --assess-purpose into the watcher's options", rc == 0 and seen["opts"].get("assess") is True and seen["opts"].get("assess_purpose") == "NPI", seen.get("opts"))

    # ================================================================== offline / separate
    src = (HERE / "padb_assess" / "watch_hook.py").read_text(encoding="utf-8") + (HERE / "padb_assess" / "reduce_link.py").read_text(encoding="utf-8")
    imps = set(re.findall(r"^\s*(?:from|import)\s+([A-Za-z_][\w]*)", src, re.M))
    check("O1 both modules import only standard modules, padb_assess siblings and padb_make_assess_job (no network); the only subprocess runs padb_assess.py / padb_testpoint_reduce.py",
          imps <= {"__future__", "json", "subprocess", "sys", "pathlib", "padb_make_assess_job"} and "urllib" not in src and "socket" not in src, imps)
    pa = HERE / "padb_assess"
    hits = [f.name for f in pa.glob("*.py") if f.name not in ("watch_hook.py", "reduce_link.py") and re.search(r"watch_hook|reduce_link", f.read_text(encoding="utf-8"))]
    check("O2 no other padb_assess module imports them (no decision or statistic can depend on them)", hits == [], hits)
    import ast
    tree_ = ast.parse((pa / "watch_hook.py").read_text(encoding="utf-8"))
    consts = {n.value for n in ast.walk(tree_) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    names = {n.id for n in ast.walk(tree_) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree_) if isinstance(n, ast.Attribute)}
    mods = {n.module for n in ast.walk(tree_) if isinstance(n, ast.ImportFrom) and n.module} | {a.name for n in ast.walk(tree_) if isinstance(n, ast.Import) for a in n.names}
    check("O3 the hook can never approve or apply: no string 'approved' / 'by', no apply / bundle / decisions-writer name or import in watch_hook.py (AST scan)",
          "approved" not in consts and "by" not in consts and not (names & {"apply_job", "approved_removals", "build_bundle", "write_decisions", "merge_decisions"}) and not [m for m in mods if "apply" in m or "bundle" in m or "recommend" in m], (consts & {"approved", "by"}, names & {"apply_job"}, mods))
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
