r"""qa_assess_stage6.py -- v4.0 stage 6: the assessment job generator and the web app's assessment kind.

Layers (each against something the code under test did not produce):
  S6-GEN    padb_make_assess_job: the file it writes (keys, own results folder, relative from_job), that the assess loader resolves
            the SAME data source / axis settings the plot job names, keep-vs-force, refusals (run job, assess job, bad JSON, bad
            numbers), the CLI exit codes, and that the schema validates what it wrote
  S6-WEB    Flask test client with the subprocess launcher recorded: kind 'assess' in /api/jobs, the command a queued assessment
            runs (padb_assess.py <job>, never padb_v2 / padb_run, never --publish), run -> plot -> assess queue order,
            /api/assess-create (create / keep / force / refusals / path confinement), the loopback guard on the new route,
            the result link appearing only once the report exists and being servable, and a REAL padb_assess.py run end to end
  S6-UI     a real browser: the panel lists plot jobs only, creating a job shows it under Kind = Assessments, Group by kind has an
            assessment group, a refused create says why, no page errors
Honest-exits 3 for the browser tier when no browser can run. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "webapp"))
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


_TMP = Path(tempfile.mkdtemp(prefix="qa_assess6_"))
import padb_config  # noqa: E402
_d = {**padb_config.load_defaults(), "data_dir": str(_TMP)}
padb_config.load_defaults = lambda: dict(_d)
padb_config.save_config = lambda updates: padb_config.CONFIG_PATH
import padb_batch  # noqa: E402
padb_batch._running_batch_pids = lambda exe: []
padb_batch._process_command_lines = lambda exe: {}
padb_batch._orphaned_host_pids = lambda: []
import padb_web  # noqa: E402

STREAM = []
padb_web._stream = lambda cmd, job_id: (STREAM.append(list(cmd)) or 0)
padb_web.DATA_DIR = _TMP
padb_web.create_task = lambda *a, **k: (True, "")
padb_web.discover_all_padb_tasks = lambda: []
padb_web.query_task = lambda name: {}
padb_web.format_schedule_summary = lambda info: ""
client = padb_web.app.test_client()

import assess_fixtures as A  # noqa: E402
import padb_make_assess_job as MK  # noqa: E402
import padb_jobschema as SCH  # noqa: E402
from padb_assess.job import load_assess_job  # noqa: E402


def wjson(path, obj):
    Path(path).write_text(json.dumps(obj), encoding="utf-8")
    return Path(path)


def wait_terminal(job_id, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        r = client.get("/api/job-status/%s" % job_id)
        if r.status_code == 200 and r.get_json()["status"] in ("done", "failed", "cancelled"):
            return r.get_json()["status"]
        time.sleep(0.05)
    return "timeout"


def gen_tests(fx):
    plot = fx["plot"]
    r = MK.make_assess_job(plot)
    p = Path(r["path"])
    check("S6-GEN: writes <stem>_assess_job.json beside the plot job (stem = name minus _v2_job)",
          r["created"] and p.name == "fx_assess_job.json" and p.parent == plot.parent, r)
    cfg = json.loads(p.read_text(encoding="utf-8"))
    check("S6-GEN: tags analysis, relative from_job, its OWN results folder, no publish key",
          cfg["analysis"] == "spec_assessment" and cfg["from_job"] == plot.name and cfg["results_dir"] == "fx_assess_results"
          and "publish_to" not in cfg and "pod" not in cfg, cfg)
    check("S6-GEN: the schema validates it, kind == assess",
          SCH.job_kind(cfg) == "assess" and not [i for i in SCH.validate(cfg) if i["level"] == "error"], SCH.validate(cfg))
    acfg, probs = load_assess_job(p)
    src = json.loads(Path(plot).read_text(encoding="utf-8"))
    check("S6-GEN: the loader resolves the plot job's data source and axis settings (no problems)",
          not [x for x in probs if x.startswith("error")] and Path(acfg["parquet_path"]).samefile(plot.parent / src["parquet_path"])
          and acfg["x_col"] == src["x_col"] and acfg["x_unit"] == src["x_unit"], (probs, acfg.get("parquet_path")))
    check("S6-GEN: results go to the assessment's own folder, not the plot job's",
          Path(acfg["results_dir"]).name == "fx_assess_results" and Path(acfg["results_dir"]) != (plot.parent / src["results_dir"]).resolve(),
          acfg["results_dir"])
    check("S6-GEN: a second call KEEPS the existing job (hand edits survive)",
          (lambda: (p.write_text(json.dumps({**cfg, "min_units_per_slice": 9}), encoding="utf-8"),
                    MK.make_assess_job(plot))[1])()["created"] is False
          and json.loads(p.read_text(encoding="utf-8")).get("min_units_per_slice") == 9)
    r2 = MK.make_assess_job(plot, force=True, min_units=4, confidence=0.95, reliability=0.9, target_yield=0.8, slice_by=["Mode"],
                            description="my words")
    c2 = json.loads(p.read_text(encoding="utf-8"))
    check("S6-GEN: --force rewrites; the options land under their schema keys",
          r2["created"] and c2["min_units_per_slice"] == 4 and c2["confidence"] == 0.95 and c2["reliability"] == 0.9
          and c2["target_yield"] == 0.8 and c2["slice_by"] == ["Mode"] and c2["description"] == "my words", c2)
    check("S6-GEN: --name chooses the stem (and is made file-safe)",
          Path(MK.make_assess_job(plot, name="my test/1")["path"]).name == "my_test_1_assess_job.json")
    run = wjson(plot.parent / "p_run_job.json", {"pod": "a.pod"})
    check("S6-GEN: refuses a run job", MK.make_assess_job(run)["path"] is None)
    check("S6-GEN: refuses an assessment job", MK.make_assess_job(p)["path"] is None)
    bad = plot.parent / "bad_v2_job.json"
    bad.write_text("{nope", encoding="utf-8")
    check("S6-GEN: refuses unreadable JSON", MK.make_assess_job(bad)["path"] is None)
    check("S6-GEN: refuses a missing file", MK.make_assess_job(plot.parent / "zz_v2_job.json")["path"] is None)
    check("S6-GEN: refuses a confidence outside (0, 1) and writes nothing",
          MK.make_assess_job(plot, name="neg", confidence=1.5)["path"] is None and not (plot.parent / "neg_assess_job.json").exists())
    out = plot.parent / "elsewhere"
    r3 = MK.make_assess_job(plot, out_dir=out, name="far")
    c3 = json.loads(Path(r3["path"]).read_text(encoding="utf-8"))
    acfg3, probs3 = load_assess_job(r3["path"])
    check("S6-GEN: a job written in another folder still reaches the plot job's data (from_job becomes absolute)",
          Path(c3["from_job"]).is_absolute() and not [x for x in probs3 if x.startswith("error")] and Path(acfg3["parquet_path"]).exists(),
          (c3, probs3))
    py = sys.executable
    rc = subprocess.run([py, str(HERE / "padb_make_assess_job.py"), str(plot), "--name", "cli", "--slice-by", "Mode, Port"],
                        capture_output=True, text=True).returncode
    cc = json.loads((plot.parent / "cli_assess_job.json").read_text(encoding="utf-8"))
    check("S6-GEN: CLI exit 0 and --slice-by is split and trimmed", rc == 0 and cc["slice_by"] == ["Mode", "Port"], cc)
    rc = subprocess.run([py, str(HERE / "padb_make_assess_job.py"), str(run)], capture_output=True, text=True).returncode
    check("S6-GEN: CLI exit 2 on a refusal", rc == 2, rc)


def web_tests(fx):
    plot_name = fx["plot"].name
    for p in _TMP.glob("*_job.json"):
        p.unlink()
    shutil_copy = lambda a, b: Path(b).write_bytes(Path(a).read_bytes())
    for f in ("assess_fixture.parquet", "bands.json"):
        shutil_copy(fx["plot"].parent / f, _TMP / f)
    plot = wjson(_TMP / plot_name, json.loads(fx["plot"].read_text(encoding="utf-8")))
    run = wjson(_TMP / "r_run_job.json", {"pod": "x.pod", "results_dir": "r_results", "mode": "interactive"})
    other = _TMP.parent / "outside_v2_job.json"
    wjson(other, {"csv_path": "a.csv"})

    def create(**kw):
        return client.post("/api/assess-create", json={"from_job": str(plot), **kw})

    r = create(name="web", min_units="5", confidence="0.9")
    j = r.get_json()
    ap = _TMP / "web_assess_job.json"
    check("S6-WEB: assess-create writes the job in the Data folder", r.status_code == 200 and j["created"] and ap.is_file(), (r.status_code, j))
    check("S6-WEB: ...with the typed options (blank = absent)", json.loads(ap.read_text(encoding="utf-8")).get("min_units_per_slice") == 5
          and "reliability" not in json.loads(ap.read_text(encoding="utf-8")))
    r = create(name="web")
    check("S6-WEB: creating the same name again keeps it (created false, 200)", r.status_code == 200 and r.get_json()["created"] is False)
    ap.write_text(json.dumps({**json.loads(ap.read_text(encoding="utf-8")), "min_units_per_slice": 9}), encoding="utf-8")
    create(name="web")
    check("S6-WEB: ...and a hand edit survives", json.loads(ap.read_text(encoding="utf-8"))["min_units_per_slice"] == 9)
    check("S6-WEB: force rewrites it", create(name="web", force=True).get_json()["created"] is True
          and json.loads(ap.read_text(encoding="utf-8")).get("min_units_per_slice") is None)
    check("S6-WEB: refuses a run job as the source", client.post("/api/assess-create", json={"from_job": str(run)}).status_code == 400)
    check("S6-WEB: refuses a job outside the Data folder", client.post("/api/assess-create", json={"from_job": str(other)}).status_code == 400)
    check("S6-WEB: refuses a missing from_job", client.post("/api/assess-create", json={}).status_code == 400)
    check("S6-WEB: refuses a non-number", create(name="nn", confidence="abc").status_code == 400 and not (_TMP / "nn_assess_job.json").exists())
    check("S6-WEB: refuses an out-of-range number", create(name="oor", confidence="1.5").status_code == 400)
    check("S6-WEB: refuses an assessment as the source", client.post("/api/assess-create", json={"from_job": str(ap)}).status_code == 400)
    cross = client.post("/api/assess-create", json={"from_job": str(plot), "name": "evil"}, headers={"Origin": "http://evil.example"})
    check("S6-WEB: the loopback guard covers the new route (cross-origin POST refused, nothing written)",
          cross.status_code in (400, 403) and not (_TMP / "evil_assess_job.json").exists(), cross.status_code)

    jobs = {x["name"]: x for x in client.get("/api/jobs").get_json()["jobs"]}
    check("S6-WEB: /api/jobs kinds are run / plot / assess", jobs["r_run_job.json"]["kind"] == "run"
          and jobs[plot_name]["kind"] == "plot" and jobs["web_assess_job.json"]["kind"] == "assess",
          {k: v["kind"] for k, v in jobs.items()})
    check("S6-WEB: no result link before the report exists", jobs["web_assess_job.json"]["index_url"] is None)

    # queue order and the command an assessment runs
    del STREAM[:]
    ids = client.post("/api/execute-job", json={"paths": [str(ap), str(plot), str(run)]}).get_json()
    ids = ids.get("job_ids") or ids.get("ids") or []
    st = [wait_terminal(i) for i in ids]
    check("S6-WEB: all three jobs finish", st == ["done"] * 3, (st, ids))
    cmds = [Path(c[1]).name for c in STREAM if len(c) > 1]
    check("S6-WEB: queue order is extraction, plot, assessment whatever the selection order",
          [c for c in cmds if c in ("padb_run.py", "padb_v2.py", "padb_assess.py")][:3] == ["padb_run.py", "padb_v2.py", "padb_assess.py"], cmds)
    ac = [c for c in STREAM if len(c) > 1 and Path(c[1]).name == "padb_assess.py"]
    check("S6-WEB: an assessment runs `padb_assess.py <job>` only (no publish / no-publish / pdf flags)",
          len(ac) == 1 and ac[0][2:] == [str(ap)], ac)

    # a real run end to end
    real = subprocess.run([sys.executable, str(HERE / "padb_assess.py"), str(ap)], capture_output=True, text=True)
    check("S6-WEB: the real padb_assess.py builds the report for a generated job (exit 0)", real.returncode == 0, real.stdout[-400:] + real.stderr[-300:])
    jobs = {x["name"]: x for x in client.get("/api/jobs").get_json()["jobs"]}
    ij = jobs["web_assess_job.json"]
    check("S6-WEB: the Results link now points at web_assess.html", bool(ij["index_url"]) and ij["index_url"].endswith("/web_assess.html")
          and ij["index_path"].endswith("web_assess.html") and ij["last_run"], ij)
    page = client.get(ij["index_url"])
    check("S6-WEB: the link serves the interactive report", page.status_code == 200 and b"PADB_ASSESS" in page.data, page.status_code)
    sc = _TMP / "web_assess_results"
    check("S6-WEB: scenarios.json, decisions.json and the report are in the assessment's own folder",
          all((sc / n).is_file() for n in ("scenarios.json", "decisions.json", "web_assess.html")), sorted(x.name for x in sc.glob("*")))
    check("S6-WEB: nothing was written into the plot job's own results folder", not (_TMP / "fx_results").exists())


def ui_tests(fx):
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = pw.chromium.launch()
    except Exception as exc:
        print("  SKIP (browser tier): %s" % exc)
        return False
    from werkzeug.serving import make_server
    for p in _TMP.glob("*_job.json"):
        p.unlink()
    plot = wjson(_TMP / fx["plot"].name, json.loads(fx["plot"].read_text(encoding="utf-8")))
    wjson(_TMP / "r_run_job.json", {"pod": "x.pod", "results_dir": "r_results"})
    wjson(_TMP / "zed_v2_job.json", {"csv_path": "z.csv", "results_dir": "zed_results"})
    srv = make_server("127.0.0.1", 0, padb_web.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/" % srv.server_port
    page = br.new_page()
    errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.goto(base)
    page.wait_for_function("() => document.querySelectorAll('#jobsTable tbody tr').length >= 3", timeout=30000)
    page.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
    opts = page.evaluate("() => [...document.querySelectorAll('#assessFrom option')].map(o => o.textContent)")
    check("S6-UI: the panel lists the plot jobs and nothing else", sorted(opts) == sorted([plot.name, "zed_v2_job.json"]), opts)
    check("S6-UI: the Kind filter offers Assessments", page.evaluate("() => [...document.querySelectorAll('#kindFilter option')].some(o => o.value === 'assess')"))
    page.evaluate("() => document.getElementById('assessDetails').open = true")
    page.select_option("#assessFrom", str(plot))
    page.fill("#assessName", "ui")
    page.fill("#assessMinUnits", "5")
    page.click("#assessCreateBtn")
    page.wait_for_function("() => /Created/.test(document.getElementById('assessHint').textContent)", timeout=15000)
    check("S6-UI: Create writes the job file", (_TMP / "ui_assess_job.json").is_file()
          and json.loads((_TMP / "ui_assess_job.json").read_text(encoding="utf-8"))["min_units_per_slice"] == 5)
    page.wait_for_function("() => [...document.querySelectorAll('#jobsTable tbody tr')].some(r => r.textContent.includes('ui_assess_job.json'))", timeout=15000)
    page.select_option("#kindFilter", "assess")
    names = page.evaluate("""() => [...document.querySelectorAll('#jobsTable tbody tr:not(.job-group-row)')]
        .filter(r => r.style.display !== 'none').map(r => r.children[1].textContent.replace(/^Edit(Bands)?/, '').trim())""")
    check("S6-UI: Kind = Assessments shows exactly the assessment job", names == ["ui_assess_job.json"], names)
    page.select_option("#kindFilter", "all")
    page.select_option("#groupBy", "kind")
    heads = page.evaluate("() => [...document.querySelectorAll('#jobsTable tbody tr.job-group-row')].map(r => r.dataset.group)")
    check("S6-UI: Group by Kind has an Assessments group, apart from Plot jobs",
          sum("Assessments" in h for h in heads) == 1 and sum("Plot jobs" in h for h in heads) == 1 and sum("Run jobs" in h for h in heads) == 1, heads)
    page.select_option("#groupBy", "none")
    page.fill("#assessName", "ui")
    page.click("#assessCreateBtn")
    page.wait_for_function("() => /Kept existing/.test(document.getElementById('assessHint').textContent)", timeout=15000)
    check("S6-UI: creating the same name again says it kept the existing job", True)
    page.fill("#assessName", "bad")
    page.fill("#assessConf", "7")
    page.click("#assessCreateBtn")
    page.wait_for_timeout(500)
    check("S6-UI: the browser's own range check stops a confidence of 7 before any request (nothing written)",
          page.evaluate("() => !document.getElementById('assessConf').checkValidity()") and not (_TMP / "bad_assess_job.json").exists())
    page.fill("#assessConf", "")
    page.select_option("#assessFrom", str(_TMP / "zed_v2_job.json"))
    (_TMP / "zed_v2_job.json").unlink()          # the source vanished after the page loaded
    page.click("#assessCreateBtn")
    page.wait_for_function("() => /Not created/.test(document.getElementById('assessHint').textContent)", timeout=15000)
    check("S6-UI: a refused create says why and writes nothing", not (_TMP / "bad_assess_job.json").exists()
          and "plot job" in page.inner_text("#assessHint"), page.inner_text("#assessHint"))
    check("S6-UI: no page errors", errs == [], errs)
    srv.shutdown()
    br.close()
    pw.stop()
    return True


def main():
    fx_dir = Path(tempfile.mkdtemp(prefix="qa_assess6_fx_"))
    paths = A.write_all(fx_dir)
    plot = fx_dir / "fx_v2_job.json"
    wjson(plot, {"parquet_path": "assess_fixture.parquet", "x_col": A.X_COL, "x_label": A.X_COL, "x_unit": "MHz",
                 "results_dir": "fx_results", "description": "fixture plot"})
    fx = {"plot": plot, "paths": paths}
    gen_tests(fx)
    web_tests(fx)
    ran = ui_tests(fx)
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    if FAIL:
        return 1
    return 0 if ran else 3


if __name__ == "__main__":
    sys.exit(main())
