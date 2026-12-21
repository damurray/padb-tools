#!/usr/bin/env python3
r"""qa_webapp_assess_tools.py -- web app controls for the v4.0 assessment tools (/api/assess-tool, /api/assess-bundles, watcher --assess).

Hermetic like qa_webapp.py: DATA_DIR is a temp folder, the worker's subprocess launcher is a recorder (so the real queue + worker +
route logic run, but no tool is executed), the detached launcher is a recorder. Independent oracles: the exact command line each tool
must get (built here from the documented CLIs, not from the code under test), the refusal list (flag-looking text, traversal, bad alpha,
non-assessment jobs, active job), the watcher ledger (written by the real padb_watch.Watcher, then given an `assess` record exactly as
watch_hook writes it), and the page itself (ids present, app.js parses in a real browser when one is available).
Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
import re
import subprocess as _subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
WEBAPP = HERE / "webapp"
for _p in (str(HERE), str(WEBAPP), str(Path(__file__).resolve().parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PASS = FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s -- %s" % (desc, str(detail)[:500]))


_TMP = Path(tempfile.mkdtemp(prefix="qa_webtools_"))
import padb_config  # noqa: E402
_test_defaults = {**padb_config.load_defaults(), "data_dir": str(_TMP)}
padb_config.load_defaults = lambda: dict(_test_defaults)
padb_config.save_config = lambda updates: padb_config.CONFIG_PATH
import padb_batch  # noqa: E402
padb_batch._running_batch_pids = lambda exe: []
padb_batch._process_command_lines = lambda exe: {}
padb_batch._orphaned_host_pids = lambda: []
import padb_web  # noqa: E402

CALLS = []
RC = [0]


def _fake_stream(cmd, job_id):
    CALLS.append(list(cmd))
    return RC[0]


padb_web._stream = _fake_stream
padb_web.discover_all_padb_tasks = lambda: []
padb_web.subprocess.run = lambda cmd, *a, **k: _subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
LAUNCHED = []
padb_web._launch_detached = lambda cmd, cwd: LAUNCHED.append([str(x) for x in cmd])
padb_web.DATA_DIR = _TMP
client = padb_web.app.test_client()


def wait(job_id, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        r = client.get("/api/job-status/%s" % job_id)
        if r.status_code == 200 and r.get_json()["status"] in ("done", "failed", "cancelled"):
            return r.get_json()
        time.sleep(0.05)
    return {"status": "timeout"}


def _post_wait(path, tool, **options):
    """Post one tool run and let it finish before the next (the page runs one job at a time, so a post made while the
    previous one is still queued is refused; on a loaded gate the default wait is not enough)."""
    r = post(path, tool, **options)
    if r.status_code == 200:
        wait(list(padb_web._jobs)[-1], timeout=60.0)
    return r.status_code


def post(path, tool, **options):
    return client.post("/api/assess-tool", json={"path": str(path), "tool": tool, "options": options})


def main():
    import assess_fixtures as A
    py = sys.executable
    paths = A.write_all(_TMP)
    job = paths["job"]
    results = _TMP / "assess_fixture_results"
    results.mkdir(parents=True, exist_ok=True)
    tools = {k: str(HERE / v) for k, v in (("bundle", "padb_assess_bundle.py"), ("reduce", "padb_assess_reduce.py"),
                                           ("sites", "padb_assess_sites.py"), ("normality", "padb_assess_normality.py"))}

    def run_ok(tool, **opts):
        n = len(CALLS)
        r = post(job, tool, **opts)
        j = r.get_json()
        if r.status_code != 200:
            return r.status_code, j, None, None
        st = wait(j["job_ids"][0])
        return r.status_code, j, st, CALLS[n:]

    # ------------------------------------------------------------------ exact command lines
    code, j, st, calls = run_ok("bundle")
    check("T1 bundle with no options: <py> padb_assess_bundle.py <job>, job runs to done", code == 200 and st["status"] == "done" and calls == [[py, tools["bundle"], str(job)]], (code, calls))
    code, j, st, calls = run_ok("bundle", pdf=True, strict=True, force=True)
    check("T2 bundle with pdf/strict/force adds --pdf --strict --force (in that order), nothing else", calls == [[py, tools["bundle"], str(job), "--pdf", "--strict", "--force"]], calls)
    code, j, st, calls = run_ok("reduce")
    check("T3 reduce: <py> padb_assess_reduce.py <job>", calls == [[py, tools["reduce"], str(job)]], calls)
    code, j, st, calls = run_ok("reduce", allow_stale=True)
    check("T4 reduce with allow_stale adds --allow-stale", calls == [[py, tools["reduce"], str(job), "--allow-stale"]], calls)
    code, j, st, calls = run_ok("sites")
    check("T5 sites with no options: just the job", calls == [[py, tools["sites"], str(job)]], calls)
    code, j, st, calls = run_ok("sites", scenario="all pass", primary="Santa Rosa", force=True)
    check("T6 sites with scenario / primary / force: --scenario, --primary, --force; spaces stay inside ONE argument",
          calls == [[py, tools["sites"], str(job), "--scenario", "all pass", "--force", "--primary", "Santa Rosa"]], calls)
    code, j, st, calls = run_ok("normality")
    check("T7 normality default alpha 0.05 is passed explicitly", calls == [[py, tools["normality"], str(job), "--alpha", "0.05"]], calls)
    code, j, st, calls = run_ok("normality", alpha="0.1", scenario="datasheet", force=True)
    check("T8 normality with alpha / scenario / force", calls == [[py, tools["normality"], str(job), "--scenario", "datasheet", "--force", "--alpha", "0.1"]], calls)
    check("T9 a failing tool (exit 1) ends the job as failed", (lambda r: r[2]["status"] == "failed")((RC.__setitem__(0, 1), run_ok("reduce"))[1]))
    RC[0] = 0

    # ------------------------------------------------------------------ verify + bundle list
    check("V1 no bundle folders yet: the list is empty", client.get("/api/assess-bundles", query_string={"path": str(job)}).get_json() == {"bundles": []})
    for n in ("assess_fixture_signoff_20260101_000000", "assess_fixture_signoff_20260301_000000", "assess_fixture_signoff_20260401_000000.part", "other_dir"):
        (results / n).mkdir()
    check("V2 the list holds the signoff folders, newest first, without .part and unrelated folders",
          client.get("/api/assess-bundles", query_string={"path": str(job)}).get_json()["bundles"] == ["assess_fixture_signoff_20260301_000000", "assess_fixture_signoff_20260101_000000"])
    code, j, st, calls = run_ok("verify", bundle="assess_fixture_signoff_20260301_000000")
    check("V3 verify: padb_assess_bundle.py --verify <results>/<bundle> --job <job>", calls == [[py, tools["bundle"], "--verify", str(results / "assess_fixture_signoff_20260301_000000"), "--job", str(job)]], calls)
    for bad in ("", "../x", "assess_fixture_signoff_20260101_000000/..", "other_dir", "assess_fixture_signoff_20260401_000000.part", "assess_fixture_signoff_missing", "C:\\Windows"):
        r = post(job, "verify", bundle=bad)
        check("V4 verify refuses %r (400, nothing queued)" % bad, r.status_code == 400 and "error" in r.get_json(), (r.status_code, r.get_json()))

    # ------------------------------------------------------------------ result links
    code, j, st, calls = run_ok("sites")
    check("L1 before the output exists the finished job has no result link", st["status"] == "done" and not st.get("result_index_url"), st)
    (results / "assess_fixture_sites.html").write_text("<html>SITES-PAGE</html>", encoding="utf-8")
    (results / "assess_fixture_normality.html").write_text("<html>NORM-PAGE</html>", encoding="utf-8")
    code, j, st, calls = run_ok("sites", force=True)
    page = client.get(st["result_index_url"]) if st.get("result_index_url") else None
    check("L2 sites: once the page exists the job links it and the app serves it", page is not None and page.status_code == 200 and b"SITES-PAGE" in page.data, st)
    code, j, st, calls = run_ok("normality", force=True)
    page = client.get(st["result_index_url"]) if st.get("result_index_url") else None
    check("L3 normality links its own page", page is not None and page.status_code == 200 and b"NORM-PAGE" in page.data, st)
    RC[0] = 1
    code, j, st, calls = run_ok("sites", force=True)
    RC[0] = 0
    check("L4 a FAILED tool run never links an older page", st["status"] == "failed" and not st.get("result_index_url"), st)
    code, j, st, calls = run_ok("bundle")
    check("L5 bundle / reduce / verify have no single result page", not st.get("result_index_url"), st)

    # ------------------------------------------------------------------ refusals
    r = post(job, "nope")
    check("R1 an unknown tool is refused (400)", r.status_code == 400 and "unknown tool" in r.get_json()["error"], r.get_json())
    for field, val in (("scenario", "--force"), ("scenario", "-x"), ("scenario", "a\nb"), ("scenario", "x" * 201), ("primary", "-A")):
        r = post(job, "sites", **{field: val})
        check("R2 sites refuses %s=%r (flag-looking / multi-line / too long)" % (field, val[:12]), r.status_code == 400, (r.status_code, r.get_json()))
    for a in ("abc", "0", "1", "-0.1", "2", "nan"):
        r = post(job, "normality", alpha=a)
        check("R3 normality refuses alpha %r" % a, r.status_code == 400, (r.status_code, r.get_json()))
    plot = _TMP / "plain_v2_job.json"
    plot.write_text(json.dumps({"csv_path": "x.csv"}), encoding="utf-8")
    for bad in (plot, _TMP / "missing_assess_job.json", HERE / "qa" / "assess_fixtures.py", _TMP.parent / "outside_assess_job.json"):
        r = client.post("/api/assess-tool", json={"path": str(bad), "tool": "normality"})
        check("R4 a path that is not an assessment job in the Data folder is refused: %s" % Path(bad).name, r.status_code == 400, (r.status_code, r.get_json()))
    outside_dir = Path(tempfile.mkdtemp(prefix="qa_webtools_out_"))
    (outside_dir / "x_assess_job.json").write_text((job).read_text(encoding="utf-8"), encoding="utf-8")
    sub = _TMP / "sub"
    sub.mkdir(exist_ok=True)
    (sub / "y_assess_job.json").write_text(job.read_text(encoding="utf-8"), encoding="utf-8")
    for bad in (outside_dir / "x_assess_job.json", sub / "y_assess_job.json"):
        r = client.post("/api/assess-tool", json={"path": str(bad), "tool": "reduce"})
        check("R4b a real assessment job OUTSIDE the Data folder is refused: %s" % bad.parent.name, r.status_code == 400, (r.status_code, r.get_json()))
        r = client.get("/api/assess-bundles", query_string={"path": str(bad)})
        check("R4c the bundle list refuses it too: %s" % bad.parent.name, r.status_code == 400, (r.status_code, r.get_json()))
    r = client.get("/api/assess-bundles", query_string={"path": str(plot)})
    check("R4d the bundle list refuses a plot job", r.status_code == 400, r.get_json())
    broken = _TMP / "broken_assess_job.json"
    broken.write_text(json.dumps({"analysis": "spec_assessment"}), encoding="utf-8")     # no data source: load_assess_job reports an error
    for call in (lambda: client.post("/api/assess-tool", json={"path": str(broken), "tool": "reduce"}), lambda: client.get("/api/assess-bundles", query_string={"path": str(broken)})):
        r = call()
        check("R4e an assessment job with an error (no data source) is refused (400) by both routes", r.status_code == 400 and "not a valid assessment job" in r.get_json()["error"], (r.status_code, r.get_json()))
    notassess = _TMP / "notassess_assess_job.json"
    notassess.write_text(json.dumps({"analysis": "something_else", "parquet_path": "x.parquet"}), encoding="utf-8")
    r = client.post("/api/assess-tool", json={"path": str(notassess), "tool": "reduce"})
    check("R4f a job whose analysis is not spec_assessment is refused", r.status_code == 400, r.get_json())
    long_ok = "s" * 100
    n0 = len(CALLS)
    r = post(job, "sites", scenario=long_ok)
    wait(r.get_json()["job_ids"][0])
    check("R6 a 100-character scenario is accepted (the limit is 200, not tighter), and 200 / 201 are the boundary",
          r.status_code == 200 and CALLS[n0][-2:] == ["--scenario", long_ok] and post(job, "sites", scenario="s" * 200).status_code == 200 and post(job, "sites", scenario="s" * 201).status_code == 400)
    wait(list(padb_web._jobs)[-1])
    check("R5 a non-JSON-object options value is tolerated as no options (still builds the default command)",
          client.post("/api/assess-tool", json={"path": str(job), "tool": "reduce", "options": "x"}).status_code == 200)
    wait(list(padb_web._jobs)[-1])

    # ------------------------------------------------------------------ pre-test / sensitivity / early warning / rolled-up yield
    for k, f in (("pretest", "padb_assess_pretest.py"), ("sensitivity", "padb_assess_sensitivity.py"),
                 ("earlywarn", "padb_assess_earlywarn.py"), ("rollup", "padb_assess_rollup.py")):
        tools[k] = str(HERE / f)
    second = _TMP / "second_assess_job.json"
    second.write_text(job.read_text(encoding="utf-8"), encoding="utf-8")
    third = _TMP / "third_assess_job.json"
    third.write_text(job.read_text(encoding="utf-8"), encoding="utf-8")
    code, j, st, calls = run_ok("pretest")
    check("N1 pretest with no options: just the job", code == 200 and calls == [[py, tools["pretest"], str(job)]], (code, calls))
    code, j, st, calls = run_ok("pretest", scenario="s one", min_fail="5", seconds_per_point="2.5", force=True)
    check("N2 pretest with every option: --scenario, --force, --min-fail, --seconds-per-point; scenario is ONE argument",
          calls == [[py, tools["pretest"], str(job), "--scenario", "s one", "--force", "--min-fail", "5", "--seconds-per-point", "2.5"]], calls)
    code, j, st, calls = run_ok("sensitivity")
    check("N3 sensitivity with no options: just the job", calls == [[py, tools["sensitivity"], str(job)]], calls)
    code, j, st, calls = run_ok("sensitivity", scenario="datasheet", target_yield="0.95", force=True)
    check("N4 sensitivity with every option", calls == [[py, tools["sensitivity"], str(job), "--scenario", "datasheet", "--force", "--target-yield", "0.95"]], calls)
    code, j, st, calls = run_ok("earlywarn")
    check("N5 earlywarn with no options: just the job", calls == [[py, tools["earlywarn"], str(job)]], calls)
    code, j, st, calls = run_ok("earlywarn", scenario="datasheet", points="100, 480.5", every="2", min_fail="4", force=True)
    check("N6 earlywarn with every option: points joined as ONE --points= argument, then --every, --min-fail",
          calls == [[py, tools["earlywarn"], str(job), "--scenario", "datasheet", "--force", "--points=100.0,480.5", "--every", "2", "--min-fail", "4"]], calls)
    code, j, st, calls = run_ok("earlywarn", points="-5,3")
    check("N7 a negative first point cannot be read as a flag (--points=-5.0,3.0)", calls == [[py, tools["earlywarn"], str(job), "--points=-5.0,3.0"]], calls)
    code, j, st, calls = run_ok("rollup")
    check("N8 rollup with no options: job, --by slice, --mode all", calls == [[py, tools["rollup"], str(job), "--by", "slice", "--mode", "all"]], calls)
    code, j, st, calls = run_ok("rollup", scenario="datasheet", jobs=[str(second), str(third)], by="job", mode="any", collected=True, confidence="0.95", force=True)
    check("N9 rollup with every option: the extra jobs follow the job in the order given, then the options",
          calls == [[py, tools["rollup"], str(job), str(second), str(third), "--scenario", "datasheet", "--by", "job", "--mode", "any", "--collected", "--confidence", "0.95", "--force"]], calls)
    for tool_, opt_, vals in (("pretest", "min_fail", ("0", "x", "2.5", "-1")), ("pretest", "seconds_per_point", ("0", "-1", "abc", "nan", "inf")),
                              ("sensitivity", "target_yield", ("0", "1", "1.5", "abc", "nan", "-0.2")),
                              ("earlywarn", "every", ("0", "x", "1.5")), ("earlywarn", "min_fail", ("0", "y")),
                              ("earlywarn", "points", ("a,b", "nan", "inf", "1,,x")),
                              ("rollup", "confidence", ("0.4", "1", "1.5", "abc", "nan")), ("rollup", "by", ("x", "slices")), ("rollup", "mode", ("x", "both"))):
        for v in vals:
            r = post(job, tool_, **{opt_: v})
            check("N10 %s refuses %s=%r (400, nothing queued)" % (tool_, opt_, v), r.status_code == 400 and "error" in r.get_json(), (r.status_code, r.get_json()))
    for tool_ in ("pretest", "sensitivity", "earlywarn", "rollup"):
        for f_, v in (("scenario", "--force"), ("scenario", "a\nb")):
            r = post(job, tool_, **{f_: v})
            check("N11 %s refuses a flag-looking / multi-line scenario" % tool_, r.status_code == 400, (r.status_code, r.get_json()))
    check("N11b rollup boundary: confidence 0.5 is accepted, 0.999 is accepted",
          all(post(job, "rollup", confidence=c).status_code == 200 for c in ("0.5", "0.999")))
    wait(list(padb_web._jobs)[-1])
    check("N11c pretest min_fail 1 and sensitivity target 0.001 / 0.999 are accepted (the open ends are exclusive, not tighter)",
          _post_wait(job, "pretest", min_fail="1") == 200 and _post_wait(job, "sensitivity", target_yield="0.001") == 200
          and _post_wait(job, "sensitivity", target_yield="0.999") == 200)
    wait(list(padb_web._jobs)[-1])
    for bad_jobs, why in (("x", "not a list"), ([str(job)], "the chosen job listed again"), ([str(second), str(second)], "a job twice"),
                          ([str(plot)], "a plot job"), ([str(_TMP / "missing_assess_job.json")], "a missing file"), ([str(HERE / "qa" / "assess_fixtures.py")], "a file outside the job set")):
        r = post(job, "rollup", jobs=bad_jobs)
        check("N12 rollup refuses extra jobs: %s" % why, r.status_code == 400 and "error" in r.get_json(), (r.status_code, r.get_json()))
    html_ = (WEBAPP / "templates" / "index.html").read_text(encoding="utf-8")
    js_ = (WEBAPP / "static" / "app.js").read_text(encoding="utf-8")
    for pv in (",", " , ,"):
        r = post(job, "earlywarn", points=pv)
        check("N12b earlywarn refuses a points list with no numbers in it (%r)" % pv, r.status_code == 400 and "error" in r.get_json(), (r.status_code, r.get_json()))
    for jv in (5, True, {"a": 1}):
        r = post(job, "rollup", jobs=jv)
        check("N12c rollup refuses jobs=%r (not a list) with a 400, not a server error" % (jv,), r.status_code == 400 and "error" in r.get_json(), (r.status_code, r.get_data()[:200]))
    rl = [ln for ln in js_.splitlines() if 'runAssessTool("rollup"' in ln]
    check("N12d the rolled-up-yield button sends the ticked jobs from the list and every one of its options",
          len(rl) == 1 and all(x in rl[0] for x in ('jobs: [...document.getElementById("toolRollJobs").selectedOptions].map(o => o.value)', "toolRollBy", "toolRollMode", "toolRollCollected", "toolRollConf", "toolRollForce", "toolScenario")), rl)
    padb_web._jobs["__busy2"] = {"status": "running", "path": str(second), "name": "other assessment run", "log": []}
    r = post(job, "rollup", jobs=[str(second)])
    check("N13 rollup is refused (409) while one of the JOINED assessments is running", r.status_code == 409 and "queued or running" in r.get_json()["error"], (r.status_code, r.get_json()))
    r = post(job, "pretest")
    check("N14 ...but a single-job tool on the chosen job is not blocked by the other job's run", r.status_code == 200, (r.status_code, r.get_json()))
    wait(r.get_json()["job_ids"][0])
    del padb_web._jobs["__busy2"]
    for k_, label in (("pretest", "pretest"), ("sensitivity", "sensitivity"), ("earlywarn", "earlywarn"), ("rollup", "rollup")):
        (results / ("assess_fixture_%s.html" % label)).write_text("<html>%s-PAGE</html>" % label.upper(), encoding="utf-8")
        code, j, st, calls = run_ok(k_, force=True)
        page = client.get(st["result_index_url"]) if st.get("result_index_url") else None
        check("N15 %s: the finished job links its own page, served by the app" % k_, page is not None and page.status_code == 200 and (label.upper() + "-PAGE").encode() in page.data, st)
    code, j, st, calls = run_ok("rollup", jobs=[str(second)])
    check("N16 the job entry for a rollup is named '<job> -- Rolled-up yield'", padb_web._jobs[j["job_ids"][0]]["name"] == "%s -- Rolled-up yield" % job.name)
    # the page: every control exists and is wired
    ids_ = ("toolPtBtn", "toolPtMinFail", "toolPtSec", "toolPtForce", "toolSensBtn", "toolSensTarget", "toolSensForce", "toolEwBtn", "toolEwPoints",
            "toolEwEvery", "toolEwMinFail", "toolEwForce", "toolRollBtn", "toolRollJobs", "toolRollBy", "toolRollMode", "toolRollCollected", "toolRollConf", "toolRollForce")
    check("N17 every new control id is in the page and used by app.js", all(('id="%s"' % i) in html_ and i in js_ for i in ids_), [i for i in ids_ if ('id="%s"' % i) not in html_ or i not in js_])
    check("N18 each button posts its own tool name", all(('runAssessTool("%s"' % n_) in js_ for n_ in ("pretest", "sensitivity", "earlywarn", "rollup")))
    check("N19 the buttons are disabled with no assessment job (in the same list as the older tools)", all(('"%s"' % i) in js_[js_.index("function fillToolJobs"):js_.index("async function loadToolBundles")] for i in ("toolPtBtn", "toolSensBtn", "toolEwBtn", "toolRollBtn")))
    check("N20 the extra-jobs list leaves out the chosen job (it cannot be joined with itself)", "j.path !== main" in js_)

    # ------------------------------------------------------------------ queue rules
    padb_web._jobs["__busy"] = {"status": "running", "path": str(job), "name": "assessment run", "log": []}
    r = post(job, "reduce")
    check("Q1 refused (409) while the assessment itself is running", r.status_code == 409 and "queued or running" in r.get_json()["error"], (r.status_code, r.get_json()))
    cmd = [py, tools["reduce"], str(job)]
    padb_web._jobs["__busy"] = {"status": "queued", "path": str(job), "name": "x", "action": "assess_tool", "cmd": cmd, "log": []}
    r = post(job, "reduce")
    check("Q2 the same tool + options already queued is re-attached to (same id, no second job)", r.status_code == 200 and r.get_json()["job_ids"] == ["__busy"], r.get_json())
    r = post(job, "reduce", allow_stale=True)
    check("Q3 the same tool with DIFFERENT options while one is queued is refused (409), not doubled", r.status_code == 409, (r.status_code, r.get_json()))
    del padb_web._jobs["__busy"]
    n_before = len(padb_web._jobs)
    r = post(job, "reduce")
    wait(r.get_json()["job_ids"][0])
    j2 = padb_web._jobs[r.get_json()["job_ids"][0]]
    check("Q4 the job entry is named '<job> -- <tool label>' and records action / tool / cmd", j2["name"] == "%s -- Reduce test points on cleaned data" % job.name and j2["action"] == "assess_tool" and j2["tool"] == "reduce" and j2["cmd"] == cmd, j2["name"])
    check("Q5 running a tool does NOT write webapp_console.log into the results folder", not (results / "webapp_console.log").exists())
    src = (WEBAPP / "padb_web.py").read_text(encoding="utf-8")
    seg = src[src.index("def _assess_tool_plan"):src.index('@app.route("/api/assess-bundles")')]
    check("Q6 the plan builder never uses a shell (no shell=True, no os.system, no string-joined command)", "shell=True" not in seg and "os.system" not in seg and '" ".join' not in seg)

    # ------------------------------------------------------------------ watcher
    LAUNCHED.clear()
    out = _TMP / "wout"
    client.post("/api/watcher/run-once", json={"out": str(out)})
    check("W1 run-once without the box: no --assess flag", LAUNCHED and "--assess" not in LAUNCHED[-1] and "--assess-purpose" not in LAUNCHED[-1], LAUNCHED)
    client.post("/api/watcher/run-once", json={"out": str(out), "assess": True})
    check("W2 with assess ticked: --assess, and no purpose flag when the purpose is empty", "--assess" in LAUNCHED[-1] and "--assess-purpose" not in LAUNCHED[-1], LAUNCHED[-1])
    for purp in ("NPI", "Case study"):
        client.post("/api/watcher/run-once", json={"out": str(out), "assess": True, "assess_purpose": purp})
        i_ = LAUNCHED[-1].index("--assess-purpose")
        check("W3 purpose %r -> --assess --assess-purpose <purpose>, the purpose as ONE argument" % purp, LAUNCHED[-1][i_ - 1] == "--assess" and LAUNCHED[-1][i_ + 1] == purp and len(LAUNCHED[-1]) == i_ + 2, LAUNCHED[-1])
    n = len(LAUNCHED)
    r = client.post("/api/watcher/run-once", json={"out": str(out), "assess": True, "assess_purpose": "--evil"})
    check("W4 a flag-looking purpose is refused (400) and nothing is launched", r.status_code == 400 and len(LAUNCHED) == n, (r.status_code, r.get_json()))
    client.post("/api/watcher/run-once", json={"out": str(out), "assess_purpose": "NPI"})
    check("W5 a purpose without the assess box does nothing", "--assess-purpose" not in LAUNCHED[-1] and "--assess" not in LAUNCHED[-1], LAUNCHED[-1])

    import padb_watch as W
    import pyarrow as pa
    import pyarrow.parquet as pq
    src_dir = _TMP / "wsrc" / "Spurs - me"
    src_dir.mkdir(parents=True)
    pq.write_table(pa.table({"a": [1, 2, 3]}), str(src_dir / "Spurs_20261124-100000.parquet"))
    time.sleep(0.05)

    def runner(snapshot, out_dir, opts, timeout_s):
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "index.html").write_text("<html>IDX</html>")
        return {"ok": True, "error": None, "analyses": [{"name": "A1", "status": "ok", "views": ["scatter"], "index": str(Path(out_dir) / "index.html")},
                                                       {"name": "A2", "status": "ok", "views": ["scatter"], "index": str(Path(out_dir) / "index.html")}]}
    wout = _TMP / "wreal"
    w = W.Watcher([_TMP / "wsrc"], wout, settle_s=0, recheck_s=0, runner=runner, log=lambda m: None, max_attempts=1, opts={"views": ["scatter"]})
    w.run_pass()
    led_p = wout / W.LEDGER
    led = json.loads(led_p.read_text())
    ent = next(iter(led["entries"].values()))
    rep = _TMP / "assess_report.html"
    rep.write_text("<html>ASSESS-REPORT</html>", encoding="utf-8")
    ent["assess"] = [{"name": "A1", "status": "ok", "assess_job": "j", "report": str(rep), "decisions": None, "problems": []},
                     {"name": "A2", "status": "failed", "assess_job": None, "report": None, "decisions": None,
                      "problems": ["padb_assess exited 2: boom", "second", "third", "fourth"]}]
    led_p.write_text(json.dumps(led))
    r = client.get("/api/watcher?out=" + str(wout)).get_json()
    res = {x["name"]: x for x in r["runs"][0]["results"]}
    pg = client.get(res["A1"]["assess"]["url"]) if res["A1"]["assess"] and res["A1"]["assess"]["url"] else None
    check("W6 the watcher status carries each analysis' assessment: status, a report link the app serves", res["A1"]["assess"]["status"] == "ok" and pg is not None and pg.status_code == 200 and b"ASSESS-REPORT" in pg.data, res["A1"])
    check("W7 a failed assessment shows its status, no link, and at most 3 problems", res["A2"]["assess"]["status"] == "failed" and res["A2"]["assess"]["url"] is None
          and res["A2"]["assess"]["problems"] == ["padb_assess exited 2: boom", "second", "third"], res["A2"])
    check("W7b problems of a NAMED analysis stay with that analysis (the run level is empty)", r["runs"][0]["assess_problems"] == [], r["runs"][0]["assess_problems"])
    ent["assess"][0]["report"] = str(_TMP / "deleted_report.html")
    led_p.write_text(json.dumps(led))
    r = client.get("/api/watcher?out=" + str(wout)).get_json()
    check("W7c a report that no longer exists on disk gets no link (status kept)", {x["name"]: x for x in r["runs"][0]["results"]}["A1"]["assess"]["url"] is None
          and {x["name"]: x for x in r["runs"][0]["results"]}["A1"]["assess"]["status"] == "ok", r["runs"][0]["results"])
    ent["assess"] = [{"status": "failed", "problems": ["RuntimeError: hook broke"]}]
    led_p.write_text(json.dumps(led))
    r = client.get("/api/watcher?out=" + str(wout)).get_json()
    check("W8 a hook-level failure (no analysis name) is reported at run level, and results carry assess None", r["runs"][0]["assess_problems"] == ["RuntimeError: hook broke"] and all(a["assess"] is None for a in r["runs"][0]["results"]), r["runs"][0])
    ent.pop("assess")
    led_p.write_text(json.dumps(led))
    r = client.get("/api/watcher?out=" + str(wout)).get_json()
    check("W9 a run with no assessment: assess None, no run-level problems (existing output unchanged)", all(a["assess"] is None for a in r["runs"][0]["results"]) and r["runs"][0]["assess_problems"] == [], r["runs"][0])

    # ------------------------------------------------------------------ the page
    html = client.get("/").data.decode("utf-8")
    ids = ["assessToolsDetails", "toolJob", "toolScenario", "toolPdf", "toolStrict", "toolBundleForce", "toolBundleBtn", "toolBundleSel", "toolVerifyBtn", "toolStale", "toolReduceBtn",
           "toolPrimary", "toolSitesForce", "toolSitesBtn", "toolAlpha", "toolNormForce", "toolNormBtn", "toolHint", "watcherAssess", "watcherPurpose"]
    miss = [i for i in ids if 'id="%s"' % i not in html]
    check("P1 the page has every control id (panel 3c and the two watcher controls)", not miss, miss)
    check("P2 the ids are unique", all(html.count('id="%s"' % i) == 1 for i in ids))
    js = (WEBAPP / "static" / "app.js").read_text(encoding="utf-8")
    check("P3 app.js posts to /api/assess-tool and reads /api/assess-bundles, passes assess + purpose to the watcher, refreshes the tool list on every job load",
          "/api/assess-tool" in js and "/api/assess-bundles" in js and 'assess: document.getElementById("watcherAssess").checked' in js and "fillToolJobs()" in js.split("async function loadJobs()")[1][:400], "")
    check("P3b loadJobs refreshes the tool list right after the purpose list", re.search(r"refreshAssessSources\(\); fillPurposeJobs\(\); fillToolJobs\(\);", js) is not None)
    hand = {t: re.search(r'runAssessTool\("%s", \{([^}]*)\}\)' % t, js).group(1) for t in ("bundle", "verify", "reduce", "sites", "normality")}
    check("P3c each handler sends all its options (bundle pdf/strict/force, verify bundle, reduce allow_stale, sites scenario/primary/force, normality scenario/alpha/force)",
          all(k in hand["bundle"] for k in ("pdf:", "strict:", "force:")) and "bundle:" in hand["verify"] and "allow_stale:" in hand["reduce"]
          and all(k in hand["sites"] for k in ("scenario:", "primary:", "force:")) and all(k in hand["normality"] for k in ("scenario:", "alpha:", "force:")), hand)
    body_ = js[js.index("async function runAssessTool"):js.index("const _tv")]
    check("P3d runAssessTool sends the chosen job path, polls every queued job and scrolls to the first", "body: JSON.stringify({ path, tool, options })" in body_
          and "startPolling(id)" in body_ and "scrollJobStatusIntoView(data.job_ids[0])" in body_ and "const path = document.getElementById(\"toolJob\").value" in body_, body_[:300])
    check("P3e changing the assessment job reloads its bundle list and the rolled-up-yield job list", 'getElementById("toolJob").addEventListener("change", () => { fillRollJobs(); loadToolBundles(); })' in js)
    wired = [i for i in ("toolBundleBtn", "toolVerifyBtn", "toolReduceBtn", "toolSitesBtn", "toolNormBtn") if 'getElementById("%s").addEventListener("click"' % i in js]
    check("P4 every tool button has a click handler", len(wired) == 5, wired)
    for tool in ("bundle", "verify", "reduce", "sites", "normality"):
        check("P5 the handler for %s asks the server for exactly that tool" % tool, re.search(r'runAssessTool\("%s",' % tool, js) is not None)
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            pgx = b.new_page()
            r = pgx.evaluate("s=>{try{new Function(s);return 'ok'}catch(e){return String(e)}}", js)
            b.close()
        check("P6 app.js parses (new Function in a real browser)", r == "ok", r)
    except Exception as exc:     # noqa: BLE001 -- the browser tier is optional; say so rather than pass silently
        print("  NOTE  no browser available for the app.js parse check: %s" % str(exc)[:100])
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
