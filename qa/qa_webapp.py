#!/usr/bin/env python3
r"""qa_webapp.py -- hermetic Flask test-client coverage for the web app routes.

The web app (webapp/padb_web.py) is a thin layer over the CLI tools: every route
parses a request, does some bookkeeping, and either shells out or calls a pure
function. The bugs that actually happened there were in the ROUTE logic --
sibling-glob stem collisions, a run job's Results link pointing at the wrong page,
deleting a results_dir still shared by a surviving job.json, the publish-gate
flag precedence -- not in the CLI tools it calls. This gate exercises that route
logic with the Flask test client, with every real side effect neutralized:

  * DATA_DIR is redirected to a throwaway temp dir (patched BEFORE importing
    padb_web, so the module-level DATA_DIR and the import-time resume scan both
    see the empty temp dir -- never this workstation's real job folder).
  * The worker's subprocess launcher (_stream) is replaced with a recorder that
    returns success without spawning anything -- so /api/execute-job exercises the
    real queue + worker + run/plot dispatch WITHOUT running PADB-R.exe or padb_v2.
  * schtasks (create_task/delete_task/discover), taskkill (subprocess.run),
    padb_config.save_config (writes under $HOME), and padb_batch's process-table
    probes are all stubbed -- no Windows Scheduled Task, no killed process, no
    config file written, no dependence on what's actually running.

Nothing here touches the network share, the real data dir, Task Scheduler, or any
real process. Browser-free and deterministic, so it belongs in qa_selfcheck's core.

Usage:  python qa/qa_webapp.py
Exit codes: 0 = all checks pass, 1 = one or more failures.
"""
from __future__ import annotations

import json
import subprocess as _subprocess
import sys
import os
import shutil
import tempfile
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent   # the repository root (this file lives in qa/)
WEBAPP = HERE / "webapp"
for _p in (str(HERE), str(WEBAPP)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_PASS: list[str] = []
_FAIL: list[str] = []


def check(desc: str, cond: bool, detail: str = "") -> None:
    if cond:
        _PASS.append(desc)
        print(f"  PASS  {desc}")
    else:
        _FAIL.append(desc)
        print(f"  FAIL  {desc}" + (f" -- {detail}" if detail else ""))


# ---------------------------------------------------------------------------
# Redirect DATA_DIR to a temp dir BEFORE importing padb_web (its module-level
# DATA_DIR and the import-time resume scan both read padb_config.load_defaults()).
# ---------------------------------------------------------------------------
_TMP = Path(tempfile.mkdtemp(prefix="qa_webapp_"))
import padb_config  # noqa: E402
_orig_defaults = padb_config.load_defaults()
# padb_exe is pinned to a file that exists so the suite does not depend on PADB being installed here (test_no_padb below flips it)
_test_defaults = {**_orig_defaults, "data_dir": str(_TMP), "padb_exe": sys.executable}
padb_config.load_defaults = lambda: dict(_test_defaults)
_saved_config: list[dict] = []
padb_config.save_config = lambda updates: (_saved_config.append(dict(updates)) or padb_config.CONFIG_PATH)

import padb_batch  # noqa: E402
# Read-only process probes -> deterministic empties (no dependence on what's running).
padb_batch._running_batch_pids = lambda exe: []
padb_batch._process_command_lines = lambda exe: {}
padb_batch._orphaned_host_pids = lambda: []

import padb_web  # noqa: E402  (starts the worker thread + resume scan against the temp dir)

# Neutralise every side-effecting seam in padb_web's own namespace.
_stream_calls: list[list[str]] = []


def _fake_stream(cmd, job_id):
    _stream_calls.append(list(cmd))
    return 0   # pretend the subprocess ran and succeeded, without spawning it


padb_web._stream = _fake_stream
padb_web.create_task = lambda *a, **k: (True, "")
padb_web.delete_task = lambda *a, **k: (True, "")
padb_web.discover_all_padb_tasks = lambda: []
padb_web.query_task = lambda name: {}
padb_web.format_schedule_summary = lambda info: ""

_subprocess_calls: list[list[str]] = []


def _fake_run(cmd, *a, **k):
    _subprocess_calls.append(list(cmd))
    return _subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


padb_web.subprocess.run = _fake_run   # generate-job cmd build, taskkill, _pid_running

_popen_calls: list[list[str]] = []
# Mock the viewer-launch helper (NOT subprocess.Popen globally -- asyncio subclasses
# subprocess.Popen, so replacing it with a function breaks unrelated imports).
padb_web._launch_detached = lambda cmd, cwd: _popen_calls.append([str(x) for x in cmd])
padb_web._open_in_explorer = lambda path: _popen_calls.append(["explorer", str(path)])

padb_web.DATA_DIR = _TMP
client = padb_web.app.test_client()


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _write_job(name: str, cfg: dict) -> Path:
    p = _TMP / name
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p


def _clear_jobs_dir() -> None:
    for p in _TMP.glob("*_job.json"):
        # Windows can hold a just-written file for a moment (antivirus / indexer / the worker's last read): retry, don't fail the suite.
        for attempt in range(40):
            try:
                p.unlink()
                break
            except FileNotFoundError:
                break
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(0.25)


def _wait_terminal(job_id: str, timeout: float = 5.0) -> str:
    end = time.time() + timeout
    while time.time() < end:
        r = client.get(f"/api/job-status/{job_id}")
        if r.status_code == 200 and r.get_json()["status"] in ("done", "failed", "cancelled"):
            return r.get_json()["status"]
        time.sleep(0.05)
    return "timeout"


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------

def test_index():
    r = client.get("/")
    check("GET / renders the page", r.status_code == 200 and b"<" in r.data, f"status={r.status_code}")
    check("GET / shows the Keysight logo in the header", b"keysight-logo.png" in r.data and b'alt="Keysight"' in r.data)
    lg = client.get("/static/keysight-logo.png")
    check("the logo asset is served as a PNG", lg.status_code == 200 and lg.data[:8] == b"\x89PNG\r\n\x1a\n", f"status={lg.status_code}")


def test_sites():
    r = client.get("/api/sites")
    j = r.get_json() if r.status_code == 200 else {}
    sites = j.get("sites", {})
    primary = [n for n, suf in sites.items() if suf == ""]
    check("GET /api/sites returns the site registry (one primary)",
          r.status_code == 200 and len(sites) >= 1 and len(primary) == 1,
          f"status={r.status_code} sites={list(sites)} primary={primary}")


def test_config():
    r = client.get("/api/config")
    j = r.get_json() if r.status_code == 200 else {}
    check("GET /api/config returns publish roots + derived interactive root",
          r.status_code == 200 and "publish_root" in j and "publish_root_interactive" in j
          and j["publish_root_interactive"] == j["publish_root"].replace("PADB-Simple", "PADB-Interactive"),
          f"j={j}")
    # POST empty -> 400
    r = client.post("/api/config", json={"publish_root": ""})
    check("POST /api/config rejects empty publish_root", r.status_code == 400, f"status={r.status_code}")
    # POST valid PADB-Simple root -> saved, no warning
    _saved_config.clear()
    r = client.post("/api/config", json={"publish_root": r"\\srv\prod\SG6311A\PADB-Simple"})
    j = r.get_json()
    check("POST /api/config saves a valid root (no warning, save_config called)",
          r.status_code == 200 and j.get("ok") and j.get("warning") is None and len(_saved_config) == 1
          and _saved_config[0]["publish_root"].endswith("PADB-Simple"),
          f"status={r.status_code} saved={_saved_config} j={j}")
    # POST non-conventional root -> saved WITH warning
    r = client.post("/api/config", json={"publish_root": r"\\srv\prod\Other"})
    j = r.get_json()
    check("POST /api/config warns on a root not ending in PADB-Simple (still saves)",
          r.status_code == 200 and j.get("ok") and bool(j.get("warning")),
          f"j={j}")


def test_edit_job_file():
    _clear_jobs_dir()
    for b in _TMP.glob("*.bak_*"):
        b.unlink()
    jp = _write_job("edt_v2_job.json", {"csv_path": "x.csv", "views": ["scatter"]})
    q = str(jp)
    g = client.get("/api/job-file", query_string={"path": q})
    check("GET /api/job-file returns the file text", g.status_code == 200 and "scatter" in g.get_json()["text"])
    check("GET /api/job-file rejects a non-job path",
          client.get("/api/job-file", query_string={"path": str(_TMP / "nope.txt")}).status_code == 400)
    outside = _TMP.parent / "evil_job.json"
    outside.write_text("{}", encoding="utf-8")
    check("job-file rejects a *_job.json outside DATA_DIR",
          client.get("/api/job-file", query_string={"path": str(outside)}).status_code == 400)
    outside.unlink()
    new = json.dumps({"csv_path": "x.csv", "views": ["scatter", "boxplot"]}, indent=2)
    bad = client.post("/api/job-file", json={"path": q, "text": "{not json"})
    check("invalid JSON is rejected (400) and file untouched",
          bad.status_code == 400 and "scatter" in jp.read_text(encoding="utf-8")
          and "boxplot" not in jp.read_text(encoding="utf-8"))
    check("non-object JSON rejected",
          client.post("/api/job-file", json={"path": q, "text": "[1]"}).status_code == 400)
    pv = client.post("/api/job-file", json={"path": q, "text": new, "preview": True})
    check("preview returns a diff and writes nothing",
          pv.status_code == 200 and pv.get_json()["changed"] and "boxplot" in pv.get_json()["diff"]
          and "boxplot" not in jp.read_text(encoding="utf-8"))
    # active-job guard
    padb_web._jobs["__edit_t"] = {"status": "running", "path": q}
    blocked = client.post("/api/job-file", json={"path": q, "text": new})
    del padb_web._jobs["__edit_t"]
    check("save blocked (409) while the job is running",
          blocked.status_code == 409 and "boxplot" not in jp.read_text(encoding="utf-8"))
    ok = client.post("/api/job-file", json={"path": q, "text": new})
    j = ok.get_json()
    baks = list(_TMP.glob("edt_v2_job.json.bak_*"))
    check("save writes the new text, a .bak of the old, no temp left",
          ok.status_code == 200 and j["changed"] and "boxplot" in jp.read_text(encoding="utf-8")
          and len(baks) == 1 and "boxplot" not in baks[0].read_text(encoding="utf-8")
          and not list(_TMP.glob("*.tmp")), f"{j} baks={baks}")
    check(".bak files are not picked up as jobs",
          all(".bak_" not in x["name"] for x in client.get("/api/jobs").get_json()["jobs"]))
    CRLF = bytes([13, 10])
    # CRLF file edited via an LF textarea: diff must show only the real change and
    # the saved file must keep its CRLF line endings.
    cp = _TMP / "crlf_v2_job.json"
    cp.write_bytes(b'{' + CRLF + b'  "csv_path": "x.csv",' + CRLF + b'  "views": ["scatter"]' + CRLF + b'}' + CRLF)
    edited = "\n".join(['{', '  "csv_path": "x.csv",', '  "views": ["scatter", "boxplot"]', '}', ''])
    pvc = client.post("/api/job-file", json={"path": str(cp), "text": edited, "preview": True}).get_json()
    plus = [l for l in pvc["diff"].splitlines() if l.startswith("+") and not l.startswith("+++")]
    check("CRLF file: diff shows only the changed line, not the whole file", len(plus) == 1, f"{plus}")
    client.post("/api/job-file", json={"path": str(cp), "text": edited})
    raw = cp.read_bytes()
    check("CRLF file keeps CRLF after save", b"boxplot" in raw and raw.count(CRLF) == raw.count(bytes([10])), f"{raw!r}")
    for b in _TMP.glob("crlf_v2_job.json.bak_*"):
        b.unlink()
    cp.unlink()

    same = client.post("/api/job-file", json={"path": q, "text": new}).get_json()
    check("saving identical text is a no-op (no extra backup)",
          same["changed"] is False and len(list(_TMP.glob("edt_v2_job.json.bak_*"))) == 1)


def test_save_survives_transient_lock():
    """A Windows scanner / indexer / OneDrive can hold a freshly written file for a moment, and os.replace then raises PermissionError.
    Saves (job editor, assessment purpose, bands, lists) retry briefly; a lock that never clears is reported, not swallowed."""
    _clear_jobs_dir()
    jp = _write_job("lock_v2_job.json", {"csv_path": "x.csv", "views": ["v0"]})
    q = str(jp)
    real = padb_web.os.replace
    calls = {"n": 0}

    def flaky(a, b, _fails=[2]):
        calls["n"] += 1
        if _fails[0] > 0:
            _fails[0] -= 1
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real(a, b)
    padb_web.os.replace = flaky
    try:
        r = client.post("/api/job-file", json={"path": q, "text": json.dumps({"csv_path": "x.csv", "views": ["v9"]})})
    finally:
        padb_web.os.replace = real
    check("a save that meets a brief file lock is retried and succeeds (2 refusals, then the write)",
          r.status_code == 200 and json.loads(jp.read_text(encoding="utf-8"))["views"] == ["v9"] and calls["n"] == 3,
          (r.status_code, calls, jp.read_text(encoding="utf-8")[:80]))
    def never(a, b):
        raise PermissionError(13, "locked")
    padb_web.os.replace = never
    try:
        r2 = client.post("/api/job-file", json={"path": q, "text": json.dumps({"csv_path": "x.csv", "views": ["v10"]})})
    finally:
        padb_web.os.replace = real
    check("a lock that never clears is reported (HTTP 500), and the job file keeps its last good content",
          r2.status_code == 500 and json.loads(jp.read_text(encoding="utf-8"))["views"] == ["v9"], (r2.status_code, jp.read_text(encoding="utf-8")[:80]))


def test_job_history_and_restore():
    _clear_jobs_dir()
    for b in _TMP.glob("*.bak_*"):
        b.unlink()
    jp = _write_job("hist_v2_job.json", {"csv_path": "x.csv", "views": ["v0"]})
    q = str(jp)
    # three rapid saves (same second) must give three distinct backups
    for v in ("v1", "v2", "v3"):
        r = client.post("/api/job-file", json={"path": q, "text": json.dumps({"csv_path": "x.csv", "views": [v]})})
        assert r.status_code == 200, (r.status_code, r.get_data(as_text=True)[:300])
    lst = client.get("/api/job-backups", query_string={"path": q}).get_json()
    names = [b["name"] for b in lst["backups"]]
    check("3 rapid saves keep 3 distinct backups (none overwritten)", len(names) == 3 == len(set(names)), f"{names}")
    check("history is newest-first", names == sorted(names, reverse=True))
    texts = [client.get("/api/job-backup", query_string={"path": q, "name": n}).get_json()["text"] for n in names]
    check("backups hold the prior versions (v2, v1, v0 newest-first)",
          ["v2" in texts[0], "v1" in texts[1], "v0" in texts[2]] == [True, True, True], f"{texts}")
    check("backup read rejects an unknown / traversal name",
          client.get("/api/job-backup", query_string={"path": q, "name": "../../x"}).status_code == 404
          and client.get("/api/job-backup", query_string={"path": q, "name": "hist_v2_job.json"}).status_code == 404)
    # restore = load backup text through the normal save: itself backed up (undoable)
    r = client.post("/api/job-file", json={"path": q, "text": texts[2]})
    check("restoring v0 writes it and backs up the version it replaced",
          r.status_code == 200 and "v0" in jp.read_text(encoding="utf-8")
          and len(client.get("/api/job-backups", query_string={"path": q}).get_json()["backups"]) == 4)
    # prune: cap at MAX_JOB_BACKUPS
    for i in range(padb_web.MAX_JOB_BACKUPS + 5):
        (_TMP / f"hist_v2_job.json.bak_20200101_{i:06d}").write_text("{}", encoding="utf-8")
    client.post("/api/job-file", json={"path": q, "text": json.dumps({"csv_path": "x.csv", "views": ["v9"]})})
    n = len(client.get("/api/job-backups", query_string={"path": q}).get_json()["backups"])
    check("backups are pruned to the cap", n == padb_web.MAX_JOB_BACKUPS, f"n={n}")
    check("pruning keeps the newest (the just-made backup survives)",
          any("v0" in (_TMP / x["name"]).read_text(encoding="utf-8")
              for x in client.get("/api/job-backups", query_string={"path": q}).get_json()["backups"][:1]))
    for b in _TMP.glob("hist_v2_job.json.bak_*"):
        b.unlink()


def test_job_lists():
    _clear_jobs_dir()
    lp = _TMP / "job_lists.json"
    if lp.exists():
        lp.unlink()
    a = _write_job("p1_run_job.json", {"pod": "a.pod"})
    b = _write_job("p2_v2_job.json", {"csv_path": "b.csv"})
    c = _write_job("n1_run_job.json", {"pod": "c.pod"})

    def post(**kw):
        return client.post("/api/job-lists", json=kw)

    check("no lists file -> empty lists", client.get("/api/job-lists").get_json()["lists"] == {})
    r = post(op="add", list="Production", names=[a.name, b.name])
    check("add creates a list", r.status_code == 200 and client.get("/api/job-lists").get_json()["lists"]
          == {"Production": [a.name, b.name]})
    post(op="add", list="NPI", names=[c.name, a.name])
    lists = client.get("/api/job-lists").get_json()["lists"]
    check("a job can be in several lists", a.name in lists["Production"] and a.name in lists["NPI"])
    post(op="add", list="Production", names=[a.name])
    check("adding twice does not duplicate", client.get("/api/job-lists").get_json()["lists"]["Production"].count(a.name) == 1)
    check("add rejects an unknown job file",
          post(op="add", list="X", names=["nope_job.json"]).status_code == 400)
    check("add rejects a path-like job name",
          post(op="add", list="X", names=["../p1_run_job.json"]).status_code == 400)
    check("list name 'All' / slash / empty rejected",
          all(post(op="add", list=n, names=[a.name]).status_code == 400 for n in ("All", "a/b", "")))
    post(op="remove", list="Production", names=[b.name])
    check("remove takes a job out of the list only",
          client.get("/api/job-lists").get_json()["lists"]["Production"] == [a.name] and b.exists())
    check("rename moves a list", post(op="rename", list="NPI", new="Pilot").status_code == 200
          and "Pilot" in client.get("/api/job-lists").get_json()["lists"])
    check("rename onto an existing name rejected", post(op="rename", list="Pilot", new="Production").status_code == 400)
    c.unlink()
    check("a deleted job file disappears from list output",
          c.name not in client.get("/api/job-lists").get_json()["lists"]["Pilot"])
    post(op="add", list="Production", names=[a.name])
    check("stale names are pruned from the file on the next write", c.name not in lp.read_text(encoding="utf-8"))
    check("delete removes only the list", post(op="delete", list="Pilot").status_code == 200
          and "Pilot" not in client.get("/api/job-lists").get_json()["lists"] and a.exists())
    check("delete of an unknown list -> 404", post(op="delete", list="Pilot").status_code == 404)
    lp.write_text("{ not json", encoding="utf-8")
    check("corrupt lists file degrades to empty, not a 500", client.get("/api/job-lists").status_code == 200)
    check("job_lists.json is not mistaken for a job",
          all(x["name"].endswith("_job.json") for x in client.get("/api/jobs").get_json()["jobs"]))
    lp.unlink()


def test_jobs_listing_and_kind():
    _clear_jobs_dir()
    _write_job("aaa_run_job.json", {"pod": "x.pod", "mode": "legacy", "description": "a run job"})
    _write_job("bbb_plot_v2_job.json", {"csv_path": str(_TMP / "b.csv"), "description": "a plot job"})
    _write_job("ccc_compare_v2_job.json",
               {"compare_csv": {"SR": str(_TMP / "sr.csv"), "AMC": str(_TMP / "amc.csv")},
                "primary_site": "SR", "description": "a compare job"})
    r = client.get("/api/jobs")
    j = r.get_json() if r.status_code == 200 else {}
    jobs = {x["name"]: x for x in j.get("jobs", [])}
    check("GET /api/jobs lists all job files", r.status_code == 200 and len(jobs) == 3,
          f"names={list(jobs)}")
    check("GET /api/jobs classifies a pod job as kind=run",
          jobs.get("aaa_run_job.json", {}).get("kind") == "run", f"{jobs.get('aaa_run_job.json')}")
    check("GET /api/jobs classifies a csv_path job as kind=plot",
          jobs.get("bbb_plot_v2_job.json", {}).get("kind") == "plot", f"{jobs.get('bbb_plot_v2_job.json')}")
    # is_compare drives the PDF "site" dropdown greying (compare jobs only).
    check("GET /api/jobs flags a compare_csv job is_compare=True",
          jobs.get("ccc_compare_v2_job.json", {}).get("is_compare") is True,
          f"{jobs.get('ccc_compare_v2_job.json')}")
    check("GET /api/jobs flags a non-compare job is_compare=False",
          jobs.get("bbb_plot_v2_job.json", {}).get("is_compare") is False,
          f"{jobs.get('bbb_plot_v2_job.json')}")


def test_results_token_roundtrip():
    _clear_jobs_dir()
    rd = _TMP / "rt_results"
    rd.mkdir(exist_ok=True)
    (rd / "index.html").write_text("<html>RESULT-SENTINEL</html>", encoding="utf-8")
    _write_job("rt_plot_v2_job.json", {"csv_path": str(_TMP / "rt.csv"), "results_dir": str(rd)})
    r = client.get("/api/jobs")
    job = next((x for x in r.get_json()["jobs"] if x["name"] == "rt_plot_v2_job.json"), {})
    url = job.get("index_url")
    check("GET /api/jobs sets a served index_url when the results index exists",
          bool(url) and url.startswith("/results/"), f"index_url={url}")
    if url:
        r2 = client.get(url)
        check("GET /results/<token>/index.html serves the real file (token round-trip)",
              r2.status_code == 200 and b"RESULT-SENTINEL" in r2.data, f"status={r2.status_code}")
    # a bad token -> 404
    r3 = client.get("/results/deadbeefdeadbeef/index.html")
    check("GET /results/<bad-token>/... is 404", r3.status_code == 404, f"status={r3.status_code}")


def test_schedule():
    p = _write_job("sch_run_job.json", {"pod": "x.pod"})
    check("POST /api/schedule rejects empty paths",
          client.post("/api/schedule", json={"paths": []}).status_code == 400)
    check("POST /api/schedule rejects a bad schedule_type",
          client.post("/api/schedule", json={"paths": [str(p)], "schedule_type": "HOURLY",
                                             "start_time": "02:00"}).status_code == 400)
    check("POST /api/schedule rejects a missing start_time",
          client.post("/api/schedule", json={"paths": [str(p)], "schedule_type": "DAILY"}).status_code == 400)
    r = client.post("/api/schedule", json={"paths": [str(p)], "schedule_type": "DAILY", "start_time": "02:00"})
    j = r.get_json()
    res = (j.get("results") or [{}])[0]
    check("POST /api/schedule (valid) returns ok with TASK_PREFIX task name",
          r.status_code == 200 and res.get("ok") and res.get("task_name") == padb_web.TASK_PREFIX + "sch_run_job",
          f"j={j}")


def test_unschedule():
    p = _write_job("unsch_run_job.json", {"pod": "x.pod"})
    check("POST /api/unschedule rejects empty paths",
          client.post("/api/unschedule", json={"paths": []}).status_code == 400)
    r = client.post("/api/unschedule", json={"paths": [str(p)]})
    res = (r.get_json().get("results") or [{}])[0]
    check("POST /api/unschedule (valid) returns ok", r.status_code == 200 and res.get("ok"),
          f"j={r.get_json()}")


def test_delete_shared_results_dir():
    _clear_jobs_dir()
    shared = _TMP / "shared_v2_results"
    shared.mkdir(exist_ok=True)
    (shared / "index.html").write_text("x", encoding="utf-8")
    a = _write_job("pod_A_v2_job.json", {"csv_path": str(_TMP / "a.csv"), "results_dir": str(shared)})
    b = _write_job("pod_B_v2_job.json", {"csv_path": str(_TMP / "b.csv"), "results_dir": str(shared)})
    # missing paths -> 400
    check("POST /api/delete-job rejects empty paths",
          client.post("/api/delete-job", json={"paths": []}).status_code == 400)
    # delete A with data: shared results_dir must be KEPT (B still references it)
    r = client.post("/api/delete-job", json={"paths": [str(a)], "delete_data": True})
    entry = (r.get_json().get("results") or [{}])[0]
    check("delete-job keeps a results_dir still referenced by a surviving job.json",
          entry.get("ok") and not entry.get("deleted_results") and "kept" in (entry.get("note") or "")
          and shared.is_dir() and not a.exists() and b.exists(),
          f"entry={entry} shared_exists={shared.is_dir()}")
    # now delete B with data: nothing else references it -> removed
    r = client.post("/api/delete-job", json={"paths": [str(b)], "delete_data": True})
    entry = (r.get_json().get("results") or [{}])[0]
    check("delete-job removes a results_dir once no job.json references it",
          entry.get("ok") and entry.get("deleted_results") and not shared.is_dir(),
          f"entry={entry} shared_exists={shared.is_dir()}")
    # not-found path -> per-entry error, not a 500
    r = client.post("/api/delete-job", json={"paths": [str(_TMP / "nope_job.json")]})
    entry = (r.get_json().get("results") or [{}])[0]
    check("delete-job reports 'not found' for a missing path (no crash)",
          r.status_code == 200 and entry.get("error") == "not found", f"entry={entry}")
    # only a *_job.json directly in the Data folder can be deleted: any other path is refused per entry and left alone
    keep = _TMP.parent / "qa_webapp_keepme.txt"
    keep.write_text("keep", encoding="utf-8")
    inner = _TMP / "sub"
    inner.mkdir(exist_ok=True)
    (inner / "x_job.json").write_text("{}", encoding="utf-8")
    pod = _TMP / "keep.pod"
    pod.write_text("x", encoding="utf-8")
    r = client.post("/api/delete-job", json={"paths": [str(keep), str(pod), str(inner / "x_job.json")]})
    res = r.get_json().get("results") or []
    check("delete-job refuses a file outside the Data folder, a non-job file, and a job file in a sub-folder (nothing removed)",
          r.status_code == 200 and len(res) == 3 and all(e.get("ok") is False and "refused" in str(e.get("error")) for e in res)
          and keep.exists() and pod.exists() and (inner / "x_job.json").exists(), f"res={res}")
    keep.unlink()


def test_no_padb():
    """A machine without PADB-R.exe (R&D users): extraction (Run) jobs are refused up front with a clear 409 instead of queuing and failing,
    the config says so (the page greys those rows), and plot / dry-run requests are unaffected. Teeth: with PADB present the same request is accepted."""
    _clear_jobs_dir()
    _stream_calls.clear()
    run = _write_job("np_run_job.json", {"pod": "x.pod", "mode": "legacy", "results_dir": str(_TMP / "np_run_results")})
    plot = _write_job("np_plot_v2_job.json", {"csv_path": str(_TMP / "np.csv"), "results_dir": str(_TMP / "np_plot_results")})
    saved = _test_defaults["padb_exe"]
    accepted = []
    try:
        r = client.get("/api/config"); j = r.get_json()
        check("no_padb: /api/config reports padb_available true when the exe exists", j.get("padb_available") is True and j.get("padb_exe") == saved, j)
        r = client.post("/api/execute-job", json={"paths": [str(run)]})
        check("no_padb: with PADB present the run job is accepted (control for the refusal below)", r.status_code == 200, r.get_json())
        accepted += (r.get_json() or {}).get("job_ids", [])
        for i in accepted: _wait_terminal(i)   # let the worker finish (and release) the accepted run before counting what is active
        _test_defaults["padb_exe"] = str(_TMP / "nowhere" / "PADB-R.exe")
        j = client.get("/api/config").get_json()
        check("no_padb: /api/config reports padb_available false when the exe is missing", j.get("padb_available") is False, j)
        ids0 = sorted(client.get("/api/active-jobs").get_json().get("job_ids") or [])
        r = client.post("/api/execute-job", json={"paths": [str(plot), str(run)]})
        body = r.get_json() or {}
        ids1 = sorted(client.get("/api/active-jobs").get_json().get("job_ids") or [])
        check("no_padb: a run (extraction) job is refused with 409 naming the job and the missing exe, and nothing is queued",
              r.status_code == 409 and "np_run_job.json" in body.get("error", "") and "PADB-R.exe" in body.get("error", "") and ids0 == ids1,
              (r.status_code, body, ids0, ids1))
        r = client.post("/api/execute-job", json={"paths": [str(plot)]})
        check("no_padb: a plot job alone is still accepted", r.status_code == 200, r.get_json())
        accepted += (r.get_json() or {}).get("job_ids", [])
        r = client.post("/api/execute-job", json={"paths": [str(run)], "dry_run": True})
        check("no_padb: a dry run of a run job is still accepted (it never starts PADB)", r.status_code == 200, r.get_json())
        accepted += (r.get_json() or {}).get("job_ids", [])
    finally:
        for i in accepted:
            try: _wait_terminal(i)
            except Exception: pass
        _test_defaults["padb_exe"] = saved
        _clear_jobs_dir()


def test_execute_and_status():
    _clear_jobs_dir()
    _stream_calls.clear()
    run = _write_job("ex_run_job.json", {"pod": "x.pod", "mode": "legacy", "results_dir": str(_TMP / "ex_run_results")})
    plot = _write_job("ex_plot_v2_job.json", {"csv_path": str(_TMP / "ex.csv"), "results_dir": str(_TMP / "ex_plot_results")})
    check("POST /api/execute-job rejects empty paths",
          client.post("/api/execute-job", json={"paths": []}).status_code == 400)
    check("POST /api/execute-job rejects a missing job path",
          client.post("/api/execute-job", json={"paths": [str(_TMP / "ghost_job.json")]}).status_code == 400)
    # Submit plot BEFORE run; execute-job must reorder run ahead of plot (kind-rank).
    r = client.post("/api/execute-job", json={"paths": [str(plot), str(run)], "publish": False})
    j = r.get_json()
    ids = j.get("job_ids", [])
    check("POST /api/execute-job returns a job_id per path", r.status_code == 200 and len(ids) == 2, f"j={j}")
    states = [_wait_terminal(i) for i in ids]
    check("execute-job's queued jobs reach a terminal state via the worker",
          all(s == "done" for s in states), f"states={states}")
    # dispatch: the run job -> padb_run.py, the plot job -> padb_v2.py, both --no-publish
    scripts = [c for c in _stream_calls]
    ran_run = any(any("padb_run.py" in a for a in c) and "--no-publish" in c for c in scripts)
    ran_plot = any(any("padb_v2.py" in a for a in c) and "--no-publish" in c for c in scripts)
    check("worker dispatches a pod job via padb_run.py --no-publish", ran_run, f"stream_calls={scripts}")
    check("worker dispatches a plot job via padb_v2.py --no-publish", ran_plot, f"stream_calls={scripts}")
    # unknown job-status id -> 404
    check("GET /api/job-status/<unknown> is 404",
          client.get("/api/job-status/does-not-exist").status_code == 404)
    # queue-position ("N ahead") is derived from the real FIFO queue + the
    # actively-running job, so it stays sequential and monotonic. Regression for
    # the insertion-order scan, which counted side-thread resume jobs and could
    # be non-sequential / non-monotonic. _queue_ahead is pure -> test directly.
    qa = padb_web._queue_ahead
    fifo = ["a", "b", "c", "d"]  # worker-queue FIFO snapshot (front = a)
    # nothing running yet: positions equal the queue index -> 0,1,2,3 (sequential)
    check("queue-pos: FIFO index with idle worker is 0,1,2,3",
          [qa(j, fifo, None) for j in fifo] == [0, 1, 2, 3])
    # a job running (not in the FIFO): every waiting job gains exactly one -> 1,2,3,4
    check("queue-pos: a running job adds exactly one to each waiter",
          [qa(j, fifo, "run") for j in fifo] == [1, 2, 3, 4])
    # monotonic drain: as the front runs and leaves the FIFO, a fixed job's count
    # only ever decreases (never jumps around).
    seq = [qa("c", ["a", "b", "c", "d"], None),   # 2 (a,b ahead)
           qa("c", ["b", "c", "d"], "a"),          # 1 (b) + 1 (a running) = 2
           qa("c", ["c", "d"], "b"),               # 0 + 1 (b running) = 1
           qa("c", ["d"], "c")]                     # c now running: 0 (+0, it's itself)
    check("queue-pos: a job's count is monotonic non-increasing as the queue drains",
          all(seq[i] >= seq[i + 1] for i in range(len(seq) - 1)) and seq == [2, 2, 1, 0],
          f"seq={seq}")
    # The helper considers ONLY the FIFO snapshot + the single worker-current
    # job -- it never looks at _jobs. So a startup auto-resume job (which lives in
    # _jobs and may be "running" on its own thread, but is neither in _job_queue
    # nor the worker-current slot) cannot inflate any waiter's count: the front of
    # an otherwise-idle queue is 0 regardless of how many such jobs exist.
    check("queue-pos: front of an idle queue is 0 (side-thread resume jobs can't inflate it)",
          qa("a", fifo, None) == 0)
    # de-dup: re-submitting the SAME path while its entry exists reuses the id
    r2 = client.post("/api/execute-job", json={"paths": [str(run)]})
    _wait_terminal(r2.get_json()["job_ids"][0])
    r3 = client.post("/api/execute-job", json={"paths": [str(run)]})
    # (can't assert same id across terminal states, but must still succeed and be a single id)
    check("re-submitting a job path returns exactly one job_id",
          r3.status_code == 200 and len(r3.get_json().get("job_ids", [])) == 1, f"j={r3.get_json()}")


def test_generate_job_cmd_build():
    pod = _TMP / "demo.pod"
    pod.write_text("[Extract]\nDevice_Device='SG6311A'\n", encoding="utf-8")
    check("POST /api/generate-job rejects a missing pod_path",
          client.post("/api/generate-job", json={"pod_path": str(_TMP / "nope.pod")}).status_code == 400)
    check("POST /api/generate-job rejects an invalid mode",
          client.post("/api/generate-job", json={"pod_path": str(pod), "mode": "bogus"}).status_code == 400)

    def _cmd_for(body):
        _subprocess_calls.clear()
        client.post("/api/generate-job", json={**{"pod_path": str(pod)}, **body})
        return _subprocess_calls[-1] if _subprocess_calls else []

    c = _cmd_for({"mode": "simple", "module": "MyMod"})
    check("generate-job: module (no override) -> --module, no --no-publish",
          any("padb_make_job.py" in a for a in c) and "--module" in c and "--no-publish" not in c, f"cmd={c}")
    c = _cmd_for({"mode": "simple"})
    check("generate-job: no module/override -> --no-publish",
          "--no-publish" in c and "--module" not in c, f"cmd={c}")
    c = _cmd_for({"mode": "simple", "publish_to": r"\\srv\custom\path"})
    check("generate-job: explicit share-path -> --publish-to (wins over --no-publish)",
          "--publish-to" in c and "--no-publish" not in c, f"cmd={c}")
    c = _cmd_for({"mode": "interactive", "module": "MyMod"})
    check("generate-job: interactive -> padb_make_v2_job.py, no --mode",
          any("padb_make_v2_job.py" in a for a in c) and "--mode" not in c, f"cmd={c}")


def test_convert_validation():
    check("POST /api/convert-pod rejects a missing pod_path",
          client.post("/api/convert-pod", json={"pod_path": str(_TMP / "no.pod"), "target_site": "X"}).status_code == 400)
    pod = _TMP / "conv.pod"
    pod.write_text("[Extract]\n", encoding="utf-8")
    check("POST /api/convert-pod rejects an unknown target site",
          client.post("/api/convert-pod", json={"pod_path": str(pod), "target_site": "NoSuchSite"}).status_code == 400)
    check("POST /api/convert-job rejects empty paths",
          client.post("/api/convert-job", json={"paths": [], "target_site": "X"}).status_code == 400)
    check("POST /api/convert-job rejects an unknown target site",
          client.post("/api/convert-job", json={"paths": [str(_TMP / "j_job.json")], "target_site": "NoSuchSite"}).status_code == 400)


def test_orphaned_and_active():
    r = client.get("/api/orphaned-padb")
    j = r.get_json() if r.status_code == 200 else {}
    check("GET /api/orphaned-padb returns processes + has_running_job_here",
          r.status_code == 200 and isinstance(j.get("processes"), list) and "has_running_job_here" in j,
          f"j={j}")
    # kill with no pids -> empty results, no taskkill invoked
    _subprocess_calls.clear()
    r = client.post("/api/orphaned-padb/kill", json={"pids": []})
    check("POST /api/orphaned-padb/kill with no pids is a no-op (no taskkill)",
          r.status_code == 200 and r.get_json().get("results") == [] and not _subprocess_calls,
          f"j={r.get_json()} calls={_subprocess_calls}")
    # kill a specific pid -> taskkill invoked (mocked rc 0 -> ok)
    r = client.post("/api/orphaned-padb/kill", json={"pids": [999999]})
    res = (r.get_json().get("results") or [{}])[0]
    check("POST /api/orphaned-padb/kill invokes taskkill per pid",
          res.get("pid") == "999999" and res.get("ok")
          and any("taskkill" in a for c in _subprocess_calls for a in c),
          f"res={res} calls={_subprocess_calls}")
    r = client.get("/api/active-jobs")
    check("GET /api/active-jobs returns a job_ids list",
          r.status_code == 200 and isinstance(r.get_json().get("job_ids"), list), f"j={r.get_json()}")


def test_upload_validation():
    check("POST /api/upload-pod rejects a request with no file",
          client.post("/api/upload-pod", data={}).status_code == 400)


def test_padbloader_picker():
    """/api/padbloader-files -- the "Browse PadbLoader files" picker. A fake PadbLoader tree (PADBLOADER_DATA_DIR) holds a
    manual export, a scheduled run, scratch folders PadbLoader writes parts into, a half-written file, a just-written
    file and a non-parquet; the route must list only real candidates, newest first, say which are finished, honour the
    limit, never list outside PadbLoader's folder, and the page must wire the button to it."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    root = Path(tempfile.mkdtemp(prefix="qa_pbpick_"))
    data = root / "Exports" / "PadbLoader Data"
    (data / "Scheduled" / "Spurs - damurray").mkdir(parents=True)
    (data / ".staging-abc").mkdir()
    (data / "Run.parquet.parts").mkdir()
    tbl = pa.table({"algorithm": ["A"] * 5, "value": [1.0] * 5})
    now = time.time()

    def mk(path, age_s, rows=5):
        pq.write_table(pa.table({"algorithm": ["A"] * rows, "value": [1.0] * rows}), str(path))
        os.utime(path, (now - age_s, now - age_s))
    mk(data / "padbloader_20261120_090000.parquet", 7200)
    mk(data / "Scheduled" / "Spurs - damurray" / "Spurs_20261124-115925.parquet", 3600, rows=7)
    mk(data / "padbloader_20261124_150000.parquet", 60)
    mk(data / ".staging-abc" / "hidden.parquet", 3600)
    mk(data / "Run.parquet.parts" / "part-0.parquet", 3600)
    (data / "trunc.parquet").write_bytes(b"PAR1" + b"\0" * 200)
    os.utime(data / "trunc.parquet", (now - 3600, now - 3600))
    mk(data / "justnow.parquet", 0)
    (data / "export.csv").write_text("a,b\n1,2\n")
    elsewhere = Path(tempfile.mkdtemp(prefix="qa_pbpick_other_"))
    mk(elsewhere / "outside.parquet", 3600)
    old = os.environ.get("PADBLOADER_DATA_DIR")
    os.environ["PADBLOADER_DATA_DIR"] = str(root)
    try:
        r = client.get("/api/padbloader-files").get_json()
        names = [f["name"] for f in r["files"]]
        check("picker lists the real candidates only: manual + scheduled + truncated + just-written; not scratch folders, "
              "not a csv, not another folder", sorted(names) == sorted(["padbloader_20261120_090000.parquet",
                                                                        "Spurs_20261124-115925.parquet", "padbloader_20261124_150000.parquet",
                                                                        "trunc.parquet", "justnow.parquet"]), names)
        check("picker is newest first", names[0] == "justnow.parquet" and names.index("padbloader_20261124_150000.parquet")
              < names.index("Spurs_20261124-115925.parquet") < names.index("padbloader_20261120_090000.parquet"), names)
        by = {f["name"]: f for f in r["files"]}
        check("picker marks finished files complete, with their row count (read from the footer)",
              by["Spurs_20261124-115925.parquet"]["complete"] and by["Spurs_20261124-115925.parquet"]["rows"] == 7
              and by["padbloader_20261120_090000.parquet"]["rows"] == 5, by["Spurs_20261124-115925.parquet"])
        check("picker flags a truncated file and a just-written one as NOT finished, with a reason, and no row count",
              not by["trunc.parquet"]["complete"] and not by["justnow.parquet"]["complete"]
              and by["trunc.parquet"]["note"] and by["justnow.parquet"]["note"] and by["trunc.parquet"]["rows"] is None,
              (by["trunc.parquet"], by["justnow.parquet"]))
        check("picker names the schedule folder for a scheduled run, '(manual export)' otherwise",
              by["Spurs_20261124-115925.parquet"]["stream"] == "Spurs - damurray" and by["Spurs_20261124-115925.parquet"]["scheduled"]
              and by["padbloader_20261120_090000.parquet"]["stream"] == "(manual export)", by["Spurs_20261124-115925.parquet"]["stream"])
        r2 = client.get("/api/padbloader-files?limit=2").get_json()
        check("picker honours ?limit and reports the total", len(r2["files"]) == 2 and r2["total"] == 5, (len(r2["files"]), r2["total"]))
        r3 = client.get("/api/padbloader-files?dir=" + str(elsewhere)).get_json()
        check("picker cannot be pointed at another folder (a ?dir= parameter is ignored)",
              "outside.parquet" not in [f["name"] for f in r3["files"]] and r3["data_dir"] == str(data), r3["data_dir"])
        chosen = client.post("/api/upload-parquet", json={"path": by["padbloader_20261120_090000.parquet"]["path"]})
        check("a listed path is accepted by the existing 'use in place' route, which still does its own validation "
              "(this fixture is not a padbloader file, so a clear error, not a crash)", chosen.status_code in (200, 400, 422),
              chosen.status_code)
        shutil.rmtree(root / "Exports")
        r4 = client.get("/api/padbloader-files").get_json()
        check("picker with no PadbLoader folder yet: exists false, empty list, no error", r4["exists"] is False and r4["files"] == [], r4)
    finally:
        if old is None:
            os.environ.pop("PADBLOADER_DATA_DIR", None)
        else:
            os.environ["PADBLOADER_DATA_DIR"] = old
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(elsewhere, ignore_errors=True)
    html = (HERE / "webapp" / "templates" / "index.html").read_text(encoding="utf-8")
    js = (HERE / "webapp" / "static" / "app.js").read_text(encoding="utf-8")
    check("page wires the Browse button to /api/padbloader-files, escapes file names and uses the existing in-place route",
          'id="padbloaderBrowseBtn"' in html and 'id="padbloaderPickerBody"' in html and "/api/padbloader-files" in js
          and "_esc(f.name)" in js and "_esc(f.stream)" in js and "usePathParquet(f.path)" in js
          and "f.complete" in js)


def test_watcher_panel():
    """/api/watcher + /api/watcher/run-once -- the 'PadbLoader watcher' panel: status from a REAL watcher ledger (written by
    padb_watch.Watcher with a stub runner), a link per result that the app really serves, a viewer hint for a giant result,
    the live-lock check, and the one-pass launcher's validation."""
    import padb_watch as W
    root = Path(tempfile.mkdtemp(prefix="qa_wpanel_"))
    src = root / "in"
    out = root / "out"
    import pyarrow as pa
    import pyarrow.parquet as pq

    def mk(stream, name, age):
        d = src / stream
        d.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.table({"a": [1, 2, 3]}), str(d / name))
        os.utime(d / name, (time.time() - age, time.time() - age))

    mk("Spurs - damurray", "Spurs_20261124-100000.parquet", 7200)
    mk("Spurs - damurray", "Spurs_20261124-110000.parquet", 7100)
    mk("Phase - damurray", "Phase_20261124-120000.parquet", 7000)
    mk("Phase - damurray", "Phase_20261124-130000.parquet", 6900)

    def runner(snapshot, out_dir, opts, timeout_s):
        stem = Path(out_dir).name
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        if stem.startswith("Phase_20261124-130000"):
            return {"ok": True, "error": None, "analyses": [{"name": "PN", "status": "giant", "views": [], "index": None,
                                                           "viewer": 'py padb_viewer.py "X"'}]}
        if stem.startswith("Phase_20261124-120000"):
            return {"ok": False, "error": "boom", "analyses": []}
        (Path(out_dir) / "index.html").write_text("<html><body>RESULT-PAGE-" + stem + "</body></html>")
        return {"ok": True, "error": None, "analyses": [{"name": stem, "status": "ok", "views": ["scatter"],
                                                       "index": str(Path(out_dir) / "index.html")}]}
    w = W.Watcher([src], out, settle_s=0, recheck_s=0, runner=runner, log=lambda m: None, max_attempts=1,
                  opts={"views": ["scatter"]})
    w.run_pass()
    led_p = out / W.LEDGER
    led_d = json.loads(led_p.read_text())
    for e_ in led_d["entries"].values():                     # distinct finish times (a real run spans hours; this one a second)
        e_["finished"] = "2026-11-24 %02d:00:00" % {"Spurs_20261124-100000": 10, "Spurs_20261124-110000": 11,
                                                    "Phase_20261124-120000": 12, "Phase_20261124-130000": 13}[e_["stem"]]
    led_p.write_text(json.dumps(led_d))
    gone = out / "Spurs - damurray" / "Spurs_20261124-110000" / "index.html"
    gone.unlink()                                            # a result page that has been deleted by hand
    r = client.get("/api/watcher?out=" + str(out)).get_json()
    by = {x["stem"]: x for x in r["runs"]}
    check("watcher panel lists every run with its status, NEWEST first (13:00, 12:00, 11:00, 10:00), and counts them",
          r["total"] == 4 and r["counts"] == {"done": 3, "gave_up": 1} and r["exists"]
          and [x["stem"] for x in r["runs"]] == ["Phase_20261124-130000", "Phase_20261124-120000", "Spurs_20261124-110000", "Spurs_20261124-100000"],
          ([x["stem"] for x in r["runs"]], r["counts"]))
    check("a result whose page no longer exists gets no link (not a dead one)", by["Spurs_20261124-110000"]["results"][0]["url"] is None,
          by["Spurs_20261124-110000"]["results"])
    ok_run = by["Spurs_20261124-100000"]
    page = client.get(ok_run["results"][0]["url"])
    check("each finished result has a link the app really serves (the watcher's own index page)",
          ok_run["results"][0]["url"] and page.status_code == 200 and b"RESULT-PAGE-Spurs_20261124-100000" in page.data, ok_run["results"])
    check("a giant result has no page link but carries the viewer command; a failed run shows its error",
          by["Phase_20261124-130000"]["results"][0]["url"] is None and "padb_viewer.py" in by["Phase_20261124-130000"]["results"][0]["viewer"]
          and by["Phase_20261124-120000"]["status"] == "gave_up" and by["Phase_20261124-120000"]["error"] == "boom", by["Phase_20261124-130000"])
    check("the options each run used are shown", ok_run["opts"].get("views") == ["scatter"], ok_run["opts"])
    check("the watcher is reported not running when nothing holds its lock", r["running"] is None and "padb_watch.py --padbloader" in r["command"], r["running"])
    (out / W.LOCK).write_text(json.dumps({"pid": os.getpid(), "started": "now"}))
    r2 = client.get("/api/watcher?out=" + str(out)).get_json()
    check("a live lock holder is reported as running", r2["running"] and r2["running"]["pid"] == os.getpid(), r2["running"])
    before = len(_popen_calls)
    rr = client.post("/api/watcher/run-once", json={"out": str(out)})
    check("'Check now' is refused (409) while a watcher already holds the folder, and starts nothing",
          rr.status_code == 409 and "already running" in rr.get_json()["error"] and len(_popen_calls) == before, rr.get_json())
    (out / W.LOCK).unlink()
    (out / W.LOCK).write_text(json.dumps({"pid": 99999999, "started": "long ago"}))          # a dead holder does not block
    sf = root / "streams.json"
    sf.write_text("{}")
    rr = client.post("/api/watcher/run-once", json={"out": str(out), "streams_file": str(sf), "include_manual": True})
    cmd = _popen_calls[-1] if len(_popen_calls) > before else []
    check("'Check now' launches one `padb_watch --padbloader --once --out <dir>` pass, with the streams file and manual exports when asked",
          rr.status_code == 200 and "--padbloader" in cmd and "--once" in cmd and cmd[cmd.index("--out") + 1] == str(out)
          and cmd[cmd.index("--streams-file") + 1] == str(sf) and "--padbloader-manual" in cmd, (rr.status_code, cmd))
    n0 = len(_popen_calls)
    r_rel = client.post("/api/watcher/run-once", json={"out": "relative\\folder"})
    r_sf = client.post("/api/watcher/run-once", json={"out": str(out), "streams_file": str(root / "nope.json")})
    check("'Check now' rejects a relative output folder and a missing streams file (400) and launches nothing",
          r_rel.status_code == 400 and r_sf.status_code == 400 and len(_popen_calls) == n0, (r_rel.status_code, r_sf.status_code))
    nolog = client.get("/api/watcher?out=" + str(root / "empty")).get_json()
    check("a folder with no ledger yet: exists false, no runs, no error", nolog["exists"] is False and nolog["runs"] == [] and "error" not in nolog, nolog)
    (out / W.LEDGER).write_text("{broken")
    bad = client.get("/api/watcher?out=" + str(out))
    check("a damaged ledger gives a message, not a server error", bad.status_code == 200 and bad.get_json().get("error"), bad.status_code)
    dflt = client.get("/api/watcher").get_json()
    check("with no folder given the default is <Data folder>/padbloader_watch", dflt["out"] == str(_TMP / "padbloader_watch"), dflt["out"])
    html = (HERE / "webapp" / "templates" / "index.html").read_text(encoding="utf-8")
    js = (HERE / "webapp" / "static" / "app.js").read_text(encoding="utf-8")
    check("page wires the watcher panel (status + check-now) and escapes what the ledger holds",
          'id="watcherPanel"' in html and 'id="watcherRunOnce"' in html and "/api/watcher/run-once" in js and "/api/watcher?out=" in js
          and "_esc(x.stream" in js and "_esc(x.stem" in js and "_esc(x.error" in js)
    shutil.rmtree(root, ignore_errors=True)


def test_generate_reduce():
    """PROTOTYPE test-point reduce action: /api/generate-reduce resolves the job's
    extracted CSV, queues a 'reduce' action, and the worker dispatches
    padb_testpoint_reduce.py --mode target --target-pct (subprocess mocked)."""
    _clear_jobs_dir()
    _stream_calls.clear()
    rd = _TMP / "red_run_results"
    (rd / "padb").mkdir(parents=True, exist_ok=True)
    csvp = rd / "padb" / "MyAnalytic.csv"
    csvp.write_text("Frequency (MHz),Value,Group\n1,-70,Amp State: 0\n", encoding="utf-8")
    run = _write_job("red_run_job.json", {"pod": "x.pod", "mode": "interactive",
                                          "results_dir": "red_run_results"})
    # _reduce_targets resolves the run job's padb CSV (and skips reducer output)
    tgts = padb_web._reduce_targets(run, json.loads(run.read_text(encoding="utf-8")))
    check("_reduce_targets finds the run job's extracted CSV",
          len(tgts) == 1 and tgts[0].name == "MyAnalytic.csv", f"tgts={tgts}")
    # validation
    check("POST /api/generate-reduce rejects empty paths",
          client.post("/api/generate-reduce", json={"paths": []}).status_code == 400)
    check("POST /api/generate-reduce rejects a missing job path",
          client.post("/api/generate-reduce", json={"paths": [str(_TMP / "ghost_job.json")]}).status_code == 400)
    # happy path: queue + worker dispatch
    r = client.post("/api/generate-reduce", json={"paths": [str(run)], "target_pct": 30})
    j = r.get_json()
    ids = j.get("job_ids", [])
    check("POST /api/generate-reduce returns a job_id", r.status_code == 200 and len(ids) == 1, f"j={j}")
    state = _wait_terminal(ids[0]) if ids else "?"
    check("reduce job reaches a terminal state via the worker", state == "done", f"state={state}")
    call = next((c for c in _stream_calls if any("padb_testpoint_reduce.py" in a for a in c)), None)
    check("worker dispatches padb_testpoint_reduce.py --mode target --target-pct",
          call is not None and "--mode" in call and "target" in call
          and "--target-pct" in call and "30" in " ".join(call), f"call={call}")
    # Auto (adaptive) mode: --mode adaptive, and NO --target-pct (the % is an outcome).
    _stream_calls.clear()
    r2 = client.post("/api/generate-reduce", json={"paths": [str(run)], "mode": "adaptive"})
    ids2 = r2.get_json().get("job_ids", [])
    if ids2:
        _wait_terminal(ids2[0])
    call2 = next((c for c in _stream_calls if any("padb_testpoint_reduce.py" in a for a in c)), None)
    check("adaptive mode dispatches --mode adaptive with NO --target-pct",
          call2 is not None and "adaptive" in call2 and "--target-pct" not in call2, f"call2={call2}")


def test_compare_reduce_on_merged():
    """PROTOTYPE (2026-09-17): the compare panel can request test-point reduction on
    the MERGED (both-sites-combined) data. compare_create persists reduce_on_merged/
    reduce_pct (panel authoritative -- unchecking clears it); _reduce_targets resolves
    _compare_merged.csv for the compare job; and the worker chains the reducer after a
    successful compare build."""
    _clear_jobs_dir()
    a = _TMP / "siteA.csv"; a.write_text(
        "Frequency (MHz),Value,Group\n1,-70,Amp State: 0\n2,-71,Amp State: 0\n", encoding="utf-8")
    b = _TMP / "siteB.csv"; b.write_text(
        "Frequency (MHz),Value,Group\n1,-69,Amp State: 0\n2,-68,Amp State: 0\n", encoding="utf-8")
    r = client.post("/api/compare-create", json={
        "csv_a": str(a), "site_a": "SR", "csv_b": str(b), "site_b": "AMC",
        "primary_site": "SR", "reduce_on_merged": True, "reduce_pct": 30,
        "reduce_mode": "adaptive"})
    j = r.get_json()
    check("compare-create with reduce_on_merged succeeds", r.status_code == 200 and j.get("path"), f"j={j}")
    jobp = Path(j["path"])
    cfg = json.loads(jobp.read_text(encoding="utf-8"))
    check("compare job persists reduce_on_merged=True, reduce_pct=30, reduce_mode=adaptive",
          cfg.get("reduce_on_merged") is True and cfg.get("reduce_pct") == 30
          and cfg.get("reduce_mode") == "adaptive", f"cfg={cfg}")
    check("compare job persists compare_csv (two sites)",
          isinstance(cfg.get("compare_csv"), dict) and len(cfg["compare_csv"]) == 2, f"cfg={cfg}")
    # _reduce_targets resolves the merged CSV for a compare job once it exists.
    rd = jobp.parent / cfg["results_dir"]; rd.mkdir(parents=True, exist_ok=True)
    (rd / "_compare_merged.csv").write_text("Frequency (MHz),Value,Group\n1,-70,Site: SR\n", encoding="utf-8")
    tgts = padb_web._reduce_targets(jobp, cfg)
    check("_reduce_targets resolves _compare_merged.csv for a compare job",
          len(tgts) == 1 and tgts[0].name == "_compare_merged.csv", f"tgts={tgts}")
    # TEETH: unchecking the box on a re-create clears the flag (panel authoritative).
    r2 = client.post("/api/compare-create", json={
        "csv_a": str(a), "site_a": "SR", "csv_b": str(b), "site_b": "AMC",
        "primary_site": "SR", "reduce_on_merged": False})
    cfg2 = json.loads(Path(r2.get_json()["path"]).read_text(encoding="utf-8"))
    check("re-create with box unchecked clears reduce_on_merged (panel authoritative)",
          cfg2.get("reduce_on_merged") is False, f"cfg2={cfg2}")
    # Worker source pin: the post-build reduce chain exists, gated on compare + flag.
    src = Path(padb_web.__file__).read_text(encoding="utf-8")
    check("worker chains the reducer after a successful compare build",
          'cfg.get("reduce_on_merged")' in src and 'cfg.get("compare_csv")' in src
          and "_generate_reduce_task(" in src)


def test_link_reduce_report_in_index():
    """The reduction report must be reachable from the results folder: after the
    reducer runs, its .txt/.csv is linked into the results index.html. Idempotent --
    a re-run replaces the marked block, never duplicates it."""
    rd = _TMP / "rr_link_results"; rd.mkdir(parents=True, exist_ok=True)
    (rd / "index.html").write_text(
        "<html><body><h1>Results</h1></body></html>", encoding="utf-8")
    rep_txt = rd / "_compare_merged_testpoint_reduction.txt"; rep_txt.write_text("report", encoding="utf-8")
    rep_csv = rd / "_compare_merged_testpoint_reduction.csv"; rep_csv.write_text("a,b\n", encoding="utf-8")
    padb_web._link_reduce_reports_in_index(rd, [rep_txt, rep_csv])
    html = (rd / "index.html").read_text(encoding="utf-8")
    check("reduction report section injected with links to both report files",
          "Test-point reduction report" in html
          and 'href="_compare_merged_testpoint_reduction.txt"' in html
          and 'href="_compare_merged_testpoint_reduction.csv"' in html)
    # TEETH: a second call must not duplicate the block.
    padb_web._link_reduce_reports_in_index(rd, [rep_txt, rep_csv])
    html2 = (rd / "index.html").read_text(encoding="utf-8")
    check("re-linking is idempotent (single marked block, no duplication)",
          html2.count("<!--padb-reduce-report-start-->") == 1
          and html2.count("Test-point reduction report") == 1)
    # A missing report / missing index is a safe no-op.
    (rd / "index.html").unlink()
    padb_web._link_reduce_reports_in_index(rd, [rep_txt])  # no index -> no crash
    check("no index.html -> safe no-op", not (rd / "index.html").exists())


def test_open_viewer():
    """POST /api/open-viewer launches the large-dataset viewer server-side for a results
    token -- a browser can't execute Open_in_viewer.bat from a link, so the local web app
    launches it. Validates the token + that the folder actually has a parquet; the
    subprocess launch is mocked (_fake_popen)."""
    _popen_calls.clear()
    rd = _TMP / "ov_results"; rd.mkdir(parents=True, exist_ok=True)
    (rd / "x.parquet").write_bytes(b"PAR1")
    token = padb_web._result_url(str(rd / "index.html")).split("/")[2]  # registers token
    check("open-viewer rejects an unknown token",
          client.post("/api/open-viewer", json={"token": "nope"}).status_code == 400)
    r = client.post("/api/open-viewer", json={"token": token})
    check("open-viewer launches the viewer for a token with a parquet",
          r.status_code == 200 and r.get_json().get("ok") is True
          and any("padb_viewer" in " ".join(c).lower() for c in _popen_calls))
    rd2 = _TMP / "ov_noparq"; rd2.mkdir(parents=True, exist_ok=True)
    token2 = padb_web._result_url(str(rd2 / "index.html")).split("/")[2]
    check("open-viewer rejects a results folder with no parquet",
          client.post("/api/open-viewer", json={"token": token2}).status_code == 400)
    # /api/open-folder opens the results dir in Explorer (launch mocked via Popen stub).
    _popen_calls.clear()
    check("open-folder rejects an unknown token",
          client.post("/api/open-folder", json={"token": "nope"}).status_code == 400)
    r3 = client.post("/api/open-folder", json={"token": token2})  # any real dir works
    check("open-folder opens the folder for a valid token",
          r3.status_code == 200 and r3.get_json().get("ok") is True
          and any("explorer" in " ".join(c).lower() for c in _popen_calls))


def test_single_instance_guard():
    """A second webapp instance must NOT linger + run jobs in parallel with the real
    one (the 'multiple webapp generations' hole). main() refuses to start when :5000
    is already served, and the resume scan (which would re-queue/run jobs) moved out
    of module-import into main() behind that guard -- so only the port-owning server
    resumes work. The worker still starts at import (this test client needs it)."""
    import socket
    from pathlib import Path as _P
    # free port -> not in use
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0)); free_port = probe.getsockname()[1]
    check("_port_in_use False for a free port", padb_web._port_in_use(port=free_port) is False)
    # a live listener -> in use
    lsock = socket.socket(); lsock.bind(("127.0.0.1", 0)); lsock.listen(1)
    used = lsock.getsockname()[1]
    try:
        check("_port_in_use True when a server is listening", padb_web._port_in_use(port=used) is True)
    finally:
        lsock.close()
    src = _P(padb_web.__file__).read_text(encoding="utf-8")
    check("main() refuses a second instance (port guard + exit)",
          "if _port_in_use():" in src and "sys.exit(1)" in src)
    check("resume scan is gated in main(), not run at module import",
          "\n_resume_incomplete_v2_chains()\n" not in src
          and "    _resume_incomplete_v2_chains()" in src)


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print("qa_webapp -- Flask test-client route coverage (hermetic)")
    for fn in (test_index, test_sites, test_config, test_jobs_listing_and_kind,
               test_edit_job_file, test_job_history_and_restore, test_job_lists, test_results_token_roundtrip, test_schedule, test_unschedule,
               test_delete_shared_results_dir, test_execute_and_status, test_no_padb,
               test_padbloader_picker, test_watcher_panel, test_generate_reduce, test_compare_reduce_on_merged,
               test_link_reduce_report_in_index, test_open_viewer,
               test_single_instance_guard, test_save_survives_transient_lock,
               test_generate_job_cmd_build, test_convert_validation,
               test_orphaned_and_active, test_upload_validation):
        try:
            fn()
        except Exception as exc:
            import traceback
            check(f"{fn.__name__} raised", False, repr(exc) + " @ " + " <- ".join(
                f"{f.name}:{f.lineno}" for f in reversed(traceback.extract_tb(exc.__traceback__)[-3:])))
    print(f"\n{'=' * 60}\n  PASS: {len(_PASS)}    FAIL: {len(_FAIL)}")
    if _FAIL:
        print("\nFailed checks:")
        for f in _FAIL:
            print(f"  - {f}")
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
