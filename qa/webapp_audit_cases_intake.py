r"""webapp_audit_cases_intake.py -- the padbloader intake, compare and assessment cases of the web app audit (see webapp_audit.py)."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import webapp_audit as W  # noqa: E402
from webapp_audit import covers  # noqa: E402
from webapp_audit_cases import ck, jget, jpost, wait_job, last_cmd  # noqa: E402

SHARE = "\\\\srv\\share\\Z"


# ------------------------------------------------------------------------------------------------ padbloader intake
@covers("route:/api/upload-parquet POST", "field:/api/upload-parquet:parquet", "field:/api/upload-parquet:path",
        "route:/api/generate-parquet-jobs POST", "route:/api/generate-task/<tid> GET", "field:/api/generate-parquet-jobs:parquet_path",
        "field:/api/generate-parquet-jobs:algorithms", "field:/api/generate-parquet-jobs:async", "field:/api/generate-parquet-jobs:module",
        "field:/api/generate-parquet-jobs:publish_to", "field:/api/generate-parquet-jobs:force", "field:/api/generate-parquet-jobs:combine_results",
        "field:/api/generate-parquet-jobs:primary_site", "field:/api/generate-parquet-jobs:views", "field:/api/generate-parquet-jobs:run_from",
        "field:/api/generate-parquet-jobs:run_to")
def case_parquet(sb):
    import io
    pq = str(sb.data / "inbox" / "syn.parquet")
    c, j = jpost(sb, "/api/upload-parquet", {})
    ck("parquet", "upload with neither a file nor a path is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/upload-parquet", {"path": str(sb.data / "demo.pod")})
    ck("parquet", "a path that is not a .parquet is refused", c == 400, (c, j))
    r = sb.client.post("/api/upload-parquet", data={"parquet": (io.BytesIO(b"x"), "a.txt")}, content_type="multipart/form-data")
    ck("parquet", "an uploaded file that is not .parquet is refused", r.status_code == 400, r.status_code)
    r = sb.client.post("/api/upload-parquet", data={"parquet": (io.BytesIO(b"not parquet"), "bad.parquet")}, content_type="multipart/form-data")
    ck("parquet", "a .parquet that is not a table is refused with a reason, not a 500", r.status_code == 400 and "error" in (r.get_json() or {}), r.status_code)
    c, j = jpost(sb, "/api/upload-parquet", {"path": pq})
    algos = [a["algorithm"] for a in j.get("analytics", [])]
    ck("parquet", "a path is used IN PLACE and lists the algorithms, kind, sites and run range",
       c == 200 and j.get("parquet_path") == pq and j.get("kind") == "padbloader" and {"Narrow Test", "Wide Test"} <= set(algos) and "sites" in j and "run_range" in j, (c, j))
    data = (sb.data / "inbox" / "syn.parquet").read_bytes()
    r = sb.client.post("/api/upload-parquet", data={"parquet": (io.BytesIO(data), "up.parquet")}, content_type="multipart/form-data")
    ck("parquet", "an uploaded parquet is staged under the Data folder's padbloader_parquet folder",
       r.status_code == 200 and (sb.data / "padbloader_parquet" / "up.parquet").exists(), r.status_code)
    for body, why in (({"parquet_path": str(sb.data / "nope.parquet"), "algorithms": ["Narrow Test"]}, "a missing file"),
                      ({"parquet_path": pq, "algorithms": []}, "no algorithm"),
                      ({"parquet_path": pq, "algorithms": ["Narrow Test"], "views": ["nonsense"]}, "an unknown view"),
                      ({"parquet_path": pq, "algorithms": ["Narrow Test"], "views": []}, "an empty view list"),
                      ({"parquet_path": pq, "algorithms": ["Narrow Test"], "run_from": "not-a-date"}, "a bad run date"),
                      ({"parquet_path": pq, "algorithms": ["Narrow Test"], "primary_site": "Atlantis"}, "a primary site the file does not have")):
        before = sorted(p.name for p in sb.data.glob("*_job.json"))
        c, j = jpost(sb, "/api/generate-parquet-jobs", body)
        ck("parquet", "generate: %s is refused (400) and no job is written" % why, c == 400 and sorted(p.name for p in sb.data.glob("*_job.json")) == before, (c, j))
    c, j = jpost(sb, "/api/generate-parquet-jobs", {"parquet_path": pq, "algorithms": ["Narrow Test"], "views": ["scatter", "boxplot"], "force": True})
    jobs = j.get("jobs", [])
    ck("parquet", "generate writes one plot job for the chosen algorithm only", c == 200 and len(jobs) == 1 and jobs[0]["name"].endswith("_v2_job.json"), (c, j))
    cfg = json.loads(jobs[0]["content"]) if jobs else {}
    ck("parquet", "the views chosen reach the job, the job is local-only (no module, no share path -> no publish) and records its padbloader source",
       cfg.get("views") == ["scatter", "boxplot"] and not cfg.get("publish_to") and isinstance(cfg.get("padbloader_source"), dict), cfg)
    c, j = jpost(sb, "/api/generate-parquet-jobs", {"parquet_path": pq, "algorithms": ["Narrow Test"]})
    ck("parquet", "without force an existing job is skipped and reported, not overwritten", c == 200 and j["jobs"][0]["status"] == "exists", (c, j.get("stdout", "")[-200:]))
    c, j = jpost(sb, "/api/generate-parquet-jobs", {"parquet_path": pq, "algorithms": ["Narrow Test"], "force": True, "module": "ModX"})
    cfg = json.loads(j["jobs"][0]["content"]) if j.get("jobs") else {}
    ck("parquet", "a Folder name (module) publishes under the Interactive root / module / <stem>_<algo>", "ModX" in str(cfg.get("publish_to")), cfg.get("publish_to"))
    c, j = jpost(sb, "/api/generate-parquet-jobs", {"parquet_path": pq, "algorithms": ["Narrow Test"], "force": True, "publish_to": SHARE, "module": "ModX"})
    cfg = json.loads(j["jobs"][0]["content"]) if j.get("jobs") else {}
    ck("parquet", "an explicit share path wins over the module", str(cfg.get("publish_to")) == SHARE, cfg.get("publish_to"))
    c, j = jpost(sb, "/api/generate-parquet-jobs", {"parquet_path": pq, "algorithms": ["Narrow Test", "Wide Test"], "force": True, "publish_to": SHARE})
    ps = sorted(str(json.loads(x["content"]).get("publish_to")) for x in j.get("jobs", []))
    ck("parquet", "with several algorithms the share path gets one sub-folder per algorithm", len(ps) == 2 and len(set(ps)) == 2, ps)
    c, j = jpost(sb, "/api/generate-parquet-jobs", {"parquet_path": pq, "algorithms": ["Narrow Test"], "force": True, "run_from": "2026-11-01", "run_to": "2026-11-02"})
    cfg = json.loads(j["jobs"][0]["content"]) if j.get("jobs") else {}
    ck("parquet", "run_from and run_to reach the job as a run-date slice", "2026-11-01" in json.dumps(cfg) and "2026-11-02" in json.dumps(cfg), cfg)
    c, j = jpost(sb, "/api/generate-parquet-jobs", {"parquet_path": pq, "algorithms": ["Narrow Test"], "force": True, "combine_results": False})
    ck("parquet", "combine_results=false is accepted", c == 200, (c, j))
    c, j = jpost(sb, "/api/generate-parquet-jobs", {"parquet_path": pq, "algorithms": ["Narrow Test"], "force": True, "async": True})
    tid = j.get("task")
    ck("parquet", "async answers a task id at once", c == 200 and tid, (c, j))
    t = {}
    for _ in range(300):
        c, t = jget(sb, "/api/generate-task/%s" % tid)
        if t.get("state") != "running":
            break
        time.sleep(0.1)
    ck("parquet", "the task finishes 'done' with the same result as the synchronous call", t.get("state") == "done" and t.get("http_status") == 200 and t["result"]["jobs"], t)
    c, j = jget(sb, "/api/generate-task/nope")
    ck("parquet", "an unknown task is 404", c == 404, (c, j))
    c, j = jpost(sb, "/api/generate-parquet-jobs", {"parquet_path": str(sb.data / "nope.parquet"), "algorithms": ["x"], "async": True})
    ck("parquet", "async with a missing file is refused up front (400)", c == 400, (c, j))
    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pqt
    two = pd.read_parquet(pq)
    two["r_site"] = ["SR" if i % 2 == 0 else "AMC2" for i in range(len(two))]
    twop = sb.data / "inbox" / "two.parquet"
    md = dict(pqt.read_schema(pq).metadata or {})
    md[b"label.r_site"] = b"Site"
    pqt.write_table(pa.Table.from_pandas(two, preserve_index=False).replace_schema_metadata(md), str(twop))
    c, j = jpost(sb, "/api/upload-parquet", {"path": str(twop)})
    ck("parquet", "a file with two sites lists both", set(j.get("sites") or []) >= {"SR", "AMC2"}, j.get("sites"))
    c, j = jpost(sb, "/api/generate-parquet-jobs", {"parquet_path": str(twop), "algorithms": ["Narrow Test"], "force": True, "primary_site": "SR"})
    cfg = json.loads(j["jobs"][0]["content"]) if j.get("jobs") else {}
    ck("parquet", "primary_site is written to the job and the cross-site check is on", c == 200 and "SR" in json.dumps(cfg), (c, cfg))


@covers("route:/api/job-setup GET", "route:/api/job-setup POST", "field:/api/job-setup:path", "field:/api/job-setup:setup")
def case_setup(sb):
    jobs = [p for p in sorted(sb.data.glob("*_v2_job.json")) if "padbloader_source" in p.read_text(encoding="utf-8")]
    ck("setup", "there is a generated job with a recorded padbloader source to set up", bool(jobs), [p.name for p in sb.data.glob("*job.json")])
    if not jobs:
        return
    p = str(jobs[0])
    c, j = jget(sb, "/api/job-setup?path=" + p)
    ck("setup", "GET offers the x candidates, results and conditions", c == 200 and j.get("x") and j.get("results") is not None and j.get("conditions") is not None, (c, list(j)))
    c, j2 = jget(sb, "/api/job-setup?path=" + str(sb.data / "Syn_a_v2_job.json"))
    ck("setup", "a job that does not record a padbloader source says so (400)", c == 400, (c, j2))
    before = Path(p).read_text(encoding="utf-8")
    for body, why in (({"x_col": "no_such_col"}, "an unknown x column"), ({"result_default": "no such result"}, "an unknown result"),
                      ({"drop_keys": ["no_such_key"]}, "an unknown condition"), ("text", "a setup that is not an object")):
        c, jj = jpost(sb, "/api/job-setup", {"path": p, "setup": body})
        ck("setup", "%s is refused (400) and the job is unchanged" % why, c == 400 and Path(p).read_text(encoding="utf-8") == before, (c, jj))
    xs = [x["col"] for x in j.get("x", [])]
    c, jj = jpost(sb, "/api/job-setup", {"path": p, "setup": {"x_col": xs[0]}} if xs else {"path": p})
    ck("setup", "a valid x column is applied: the job is regenerated and a .bak copy taken first",
       c == 200 and list(sb.data.glob(Path(p).name + ".bak_*")), (c, jj))
    with sb.web._jobs_lock:
        sb.web._jobs["busy3"] = {"status": "running", "path": p, "name": "x", "log": [], "started": time.time()}
    c, jj = jpost(sb, "/api/job-setup", {"path": p, "setup": {"x_col": xs[0]} if xs else {}})
    ck("setup", "applying to a running job is refused (409)", c == 409, (c, jj))
    with sb.web._jobs_lock:
        sb.web._jobs.pop("busy3", None)


@covers("route:/api/padbloader-files GET", "field:/api/padbloader-files:limit", "route:/api/watcher GET", "field:/api/watcher:out",
        "route:/api/watcher/run-once POST", "field:/api/watcher/run-once:out", "field:/api/watcher/run-once:include_manual",
        "field:/api/watcher/run-once:streams_file", "field:/api/watcher/run-once:assess", "field:/api/watcher/run-once:assess_purpose")
def case_watcher(sb):
    import padb_watch
    folder = sb.root / "padbloader_home"
    (folder / "Scheduled" / "Nightly - tester").mkdir(parents=True)
    shutil.copy2(sb.data / "inbox" / "syn.parquet", folder / "Scheduled" / "Nightly - tester" / "run1.parquet")
    shutil.copy2(sb.data / "inbox" / "syn.parquet", folder / "manual1.parquet")
    padb_watch.discover_padbloader = lambda *a, **k: {"data_dir": str(folder), "source": "audit sandbox", "notes": [], "scheduled_dir": str(folder / "Scheduled")}
    c, j = jget(sb, "/api/padbloader-files")
    ck("watcher", "the picker lists the sandbox's parquet files, scheduled and manual, with rows", c == 200 and j.get("total") == 2 and len(j.get("files", [])) == 2, (c, j))
    c, j = jget(sb, "/api/padbloader-files?limit=1")
    ck("watcher", "limit=1 lists one file", len(j.get("files", [])) == 1, j.get("files"))
    for lim in ("0", "-4", "abc", "9999"):
        c, j = jget(sb, "/api/padbloader-files?limit=" + lim)
        ck("watcher", "limit=%s is clamped or defaulted, not an error" % lim, c == 200, (c, j))
    out = sb.root / "watch_out"
    c, j = jget(sb, "/api/watcher?out=" + str(out))
    ck("watcher", "status of a folder that does not exist yet says so", c == 200 and j.get("exists") is False and "padb_watch.py" in (j.get("command") or ""), (c, j))
    out.mkdir()
    (out / padb_watch.LEDGER).write_text(json.dumps({"entries": {"k1": {"stream": "Nightly", "stem": "run1", "status": "done", "attempts": 1,
                                                                        "finished": "2026-12-20 02:00", "analyses": []}}}), encoding="utf-8")
    c, j = jget(sb, "/api/watcher?out=" + str(out))
    ck("watcher", "a folder with a ledger lists its runs and counts them by status", c == 200 and j.get("total") == 1 and j.get("counts", {}).get("done") == 1, (c, j))
    (out / padb_watch.LEDGER).write_text("{ broken", encoding="utf-8")
    c, j = jget(sb, "/api/watcher?out=" + str(out))
    ck("watcher", "a broken ledger is reported, not a 500", c == 200 and j.get("error"), (c, j))
    (out / padb_watch.LEDGER).unlink()
    sb.launched.clear()
    c, j = jpost(sb, "/api/watcher/run-once", {"out": "relative\\folder"})
    ck("watcher", "run-once with a relative output folder is refused", c == 400 and not sb.launched, (c, j))
    c, j = jpost(sb, "/api/watcher/run-once", {"out": str(out), "streams_file": str(sb.root / "none.txt")})
    ck("watcher", "run-once with a missing streams file is refused", c == 400 and not sb.launched, (c, j))
    c, j = jpost(sb, "/api/watcher/run-once", {"out": str(out), "assess": True, "assess_purpose": "--evil"})
    ck("watcher", "an assess purpose that looks like a flag is refused", c == 400 and not sb.launched, (c, j))
    sf = sb.root / "streams.txt"
    sf.write_text("Nightly\n", encoding="utf-8")
    c, j = jpost(sb, "/api/watcher/run-once", {"out": str(out), "include_manual": True, "streams_file": str(sf), "assess": True, "assess_purpose": "release"})
    cmd = sb.launched[-1] if sb.launched else []
    ck("watcher", "run-once launches padb_watch --padbloader --once with every option on the command line",
       c == 200 and all(x in cmd for x in ("--padbloader", "--once", "--out", str(out), "--padbloader-manual", "--streams-file", str(sf), "--assess", "--assess-purpose", "release")), (c, cmd))
    sb.launched.clear()
    c, j = jpost(sb, "/api/watcher/run-once", {"out": str(out)})
    cmd = sb.launched[-1] if sb.launched else []
    ck("watcher", "with no options the command has none of the optional flags", c == 200 and not any(x in cmd for x in ("--padbloader-manual", "--streams-file", "--assess")), cmd)
    (out / padb_watch.LOCK).write_text(json.dumps({"pid": os.getpid(), "started": "now"}), encoding="utf-8")
    sb.launched.clear()
    c, j = jpost(sb, "/api/watcher/run-once", {"out": str(out)})
    ck("watcher", "a watcher already holding the folder makes run-once 409 and launches nothing", c == 409 and not sb.launched, (c, j))
    (out / padb_watch.LOCK).unlink()


# ------------------------------------------------------------------------------------------------ compare
@covers("route:/api/compare-csvs GET", "route:/api/compare-preview POST", "field:/api/compare-preview:csv_a", "field:/api/compare-preview:csv_b",
        "route:/api/compare-create POST", "field:/api/compare-create:csv_a", "field:/api/compare-create:csv_b", "field:/api/compare-create:site_a",
        "field:/api/compare-create:site_b", "field:/api/compare-create:primary_site", "field:/api/compare-create:override",
        "field:/api/compare-create:description", "field:/api/compare-create:reduce_on_merged", "field:/api/compare-create:reduce_pct",
        "field:/api/compare-create:reduce_mode")
def case_compare(sb):
    a = str(sb.data / "Syn_run_results" / "padb" / "SiteA_Harm.csv")
    b = str(sb.data / "Syn_b_results" / "padb" / "SiteB_Harm.csv")
    c, j = jget(sb, "/api/compare-csvs")
    names = {Path(x["path"]).name if isinstance(x, dict) and "path" in x else str(x) for x in j.get("csvs", [])}
    ck("compare", "the extracted CSVs are listed for the pickers", c == 200 and {"SiteA_Harm.csv", "SiteB_Harm.csv"} <= names, (c, j))
    c, j = jpost(sb, "/api/compare-preview", {"csv_a": a})
    ck("compare", "preview needs both CSVs", c == 400, (c, j))
    c, j = jpost(sb, "/api/compare-preview", {"csv_a": a, "csv_b": str(sb.data / "nope.csv")})
    ck("compare", "preview with a missing CSV is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/compare-preview", {"csv_a": a, "csv_b": b})
    ck("compare", "preview of two like CSVs reports its checks and is not blocked", c == 200 and j.get("blocked") is False, (c, j))
    base = {"csv_a": a, "csv_b": b, "site_a": "SiteA", "site_b": "SiteB", "primary_site": "SiteA"}
    for field, bad, why in (("site_a", "", "a missing site name"), ("site_b", "SiteA", "two equal site names"), ("primary_site", "Other", "a primary that is neither site"),
                            ("csv_b", str(sb.data / "nope.csv"), "a missing CSV")):
        before = sorted(p.name for p in sb.data.glob("*_job.json"))
        c, j = jpost(sb, "/api/compare-create", {**base, field: bad})
        ck("compare", "create with %s is refused (400), no job written" % why, c == 400 and sorted(p.name for p in sb.data.glob("*_job.json")) == before, (c, j))
    c, j = jpost(sb, "/api/compare-create", {**base, "description": "audit compare", "reduce_on_merged": True, "reduce_pct": "40", "reduce_mode": "adaptive"})
    ck("compare", "a good compare writes a job", c == 200, (c, j))
    jobs = sorted(sb.data.glob("compare_*_job.json"))
    cfg = json.loads(jobs[0].read_text(encoding="utf-8")) if jobs else {}
    txt = json.dumps(cfg)
    ck("compare", "the job names both CSVs, both sites, the primary, the description and the reduce settings",
       bool(jobs) and "SiteB" in txt and "SiteA" in txt and "audit compare" in txt and "adaptive" in txt and "40" in txt, cfg)
    for jb in jobs:
        jb.unlink()
    c, j = jpost(sb, "/api/compare-create", {**base, "override": True})
    ck("compare", "override=true is accepted for a compare", c == 200, (c, j))


# ------------------------------------------------------------------------------------------------ assessment
@covers("route:/api/assess-create POST", "route:/api/purposes GET", "route:/api/assess-purpose POST", "route:/api/assess-bundles GET",
        "route:/api/assess-tool POST", "field:/api/assess-create:from_job", "field:/api/assess-create:name", "field:/api/assess-create:slice_by",
        "field:/api/assess-create:min_units", "field:/api/assess-create:confidence", "field:/api/assess-create:reliability",
        "field:/api/assess-create:target_yield", "field:/api/assess-create:description", "field:/api/assess-create:force",
        "field:/api/assess-create:purpose", "field:/api/assess-create:purpose_file", "field:/api/purposes:file", "field:/api/purposes:purpose",
        "field:/api/purposes:purpose_file", "field:/api/assess-purpose:path", "field:/api/assess-purpose:purpose", "field:/api/assess-purpose:purpose_file",
        "field:/api/assess-bundles:path", "field:/api/assess-tool:path", "field:/api/assess-tool:tool", "field:/api/assess-tool:options",
        "field:/api/assess-tool:bundle", "field:/api/assess-tool:scenario",
        "field:/api/assess-tool:force", "field:/api/assess-tool:pdf", "field:/api/assess-tool:strict", "field:/api/assess-tool:allow_stale",
        "field:/api/assess-tool:primary", "field:/api/assess-tool:alpha", "field:/api/assess-tool:min_fail",
        "field:/api/assess-tool:seconds_per_point", "field:/api/assess-tool:target_yield", "field:/api/assess-tool:every",
        "field:/api/assess-tool:points", "field:/api/assess-tool:by", "field:/api/assess-tool:mode", "field:/api/assess-tool:collected",
        "field:/api/assess-tool:confidence", "field:/api/assess-tool:jobs")
def case_assess(sb):
    src = "Syn_a_v2_job.json"
    for body, why in (({"from_job": str(sb.data / "Syn_run_job.json")}, "a run job as the source"), ({"from_job": str(sb.data / "ghost_job.json")}, "a missing job"),
                      ({"from_job": str(sb.data / src), "min_units": "abc"}, "a text min_units"), ({"from_job": str(sb.data / src), "confidence": "high"}, "a text confidence"),
                      ({"from_job": str(sb.data / src), "purpose_file": "..\\x.json"}, "a purpose file outside the Data folder")):
        before = sorted(p.name for p in sb.data.glob("*_assess_job.json"))
        c, j = jpost(sb, "/api/assess-create", body)
        ck("assess", "create with %s is refused (400), no job written" % why, c == 400 and sorted(p.name for p in sb.data.glob("*_assess_job.json")) == before, (c, j))
    c, j = jpost(sb, "/api/assess-create", {"from_job": str(sb.data / src), "name": "AuditAssess", "slice_by": "Mode, Port", "min_units": 5,
                                            "confidence": 0.9, "reliability": 0.95, "target_yield": 0.99, "description": "audit", "purpose": "release"})
    ck("assess", "a good assessment job is created, never run", c == 200 and j.get("created") and Path(j["path"]).exists(), (c, j))
    ap = j.get("path", "")
    cfg = json.loads(Path(ap).read_text(encoding="utf-8")) if ap and Path(ap).exists() else {}
    txt = json.dumps(cfg)
    ck("assess", "every setting reaches the job file (slice, min units, confidence, reliability, target, description, purpose)",
       all(x in txt for x in ("Mode", "Port", "0.9", "0.95", "0.99", "audit", "release")), cfg)
    c, j = jpost(sb, "/api/assess-create", {"from_job": str(sb.data / src), "name": "AuditAssess"})
    ck("assess", "without force an existing assessment job is kept (created=false)", c == 200 and j.get("created") is False, (c, j))
    c, j = jpost(sb, "/api/assess-create", {"from_job": str(sb.data / src), "name": "AuditAssess", "force": True})
    ck("assess", "with force it is rewritten", c == 200 and j.get("created") is True, (c, j))
    c, j = jget(sb, "/api/purposes")
    ck("assess", "the built-in purpose profiles are listed", c == 200 and j.get("profiles"), (c, j))
    c, j = jget(sb, "/api/purposes?file=..%5Cx.json")
    ck("assess", "a purposes file outside the Data folder is refused", c == 400, (c, j))
    (sb.data / "my_purposes.json").write_text(json.dumps({"profiles": {"audit_only": {"label": "Audit only"}}}), encoding="utf-8")
    c, j = jget(sb, "/api/purposes?file=my_purposes.json")
    ck("assess", "a purposes file in the Data folder is read (with its problems listed, not a 500)", c == 200 and "problems" in j, (c, j))
    c, j = jpost(sb, "/api/assess-purpose", {"path": ap, "purpose": "release", "purpose_file": "my_purposes.json"})
    cfg = json.loads(Path(ap).read_text(encoding="utf-8"))
    ck("assess", "assess-purpose sets purpose and purpose_file on the job and takes a backup",
       c == 200 and cfg.get("purpose_file") == "my_purposes.json" and bool(list(sb.data.glob(Path(ap).name + ".bak_*"))), (c, j, cfg))
    c, j = jpost(sb, "/api/assess-purpose", {"path": ap, "purpose": "", "purpose_file": ""})
    cfg = json.loads(Path(ap).read_text(encoding="utf-8"))
    ck("assess", "an empty purpose removes both keys", c == 200 and "purpose" not in cfg and "purpose_file" not in cfg, (c, cfg))
    c, j = jpost(sb, "/api/assess-purpose", {"path": str(sb.data / src), "purpose": "release"})
    ck("assess", "assess-purpose on a plot job is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/assess-purpose", {"path": ap, "purpose_file": "..\\x.json"})
    ck("assess", "a purpose file path outside the Data folder is refused", c == 400, (c, j))
    c, j = jget(sb, "/api/assess-bundles?path=" + ap)
    ck("assess", "bundles of a fresh assessment job: an empty list", c == 200 and j.get("bundles") == [], (c, j))
    c, j = jget(sb, "/api/assess-bundles?path=" + str(sb.data / src))
    ck("assess", "bundles of a plot job: refused", c == 400, (c, j))

    def tool(t, **o):
        n = len(sb.streams)
        c, j = jpost(sb, "/api/assess-tool", {"path": ap, "tool": t, "options": o})
        if c == 200:
            wait_job(sb, j["job_ids"][0])
        return c, j, (last_cmd(sb, n) if c == 200 else [])
    c, j, cmd = tool("nonsense")
    ck("assess", "an unknown tool is refused", c == 400, (c, j))
    c, j, cmd = tool("bundle", pdf=True, strict=True, force=True)
    ck("assess", "bundle: pdf, strict and force become flags", c == 200 and all(x in cmd for x in ("--pdf", "--strict", "--force")), (c, cmd))
    c, j, cmd = tool("bundle")
    ck("assess", "bundle with no options has no flags", c == 200 and not any(x in cmd for x in ("--pdf", "--strict", "--force")), cmd)
    c, j, cmd = tool("verify", bundle="")
    ck("assess", "verify needs a bundle", c == 400, (c, j))
    c, j, cmd = tool("verify", bundle="..\\x_signoff_1")
    ck("assess", "verify refuses a bundle name that walks out of the folder", c == 400, (c, j))
    rd = json.loads(Path(ap).read_text(encoding="utf-8"))["results_dir"]
    ((sb.data / rd) if not Path(rd).is_absolute() else Path(rd)).joinpath("x_signoff_20261201").mkdir(parents=True, exist_ok=True)
    c, j, cmd = tool("verify", bundle="x_signoff_20261201")
    ck("assess", "verify of an existing bundle builds --verify <folder> --job", c == 200 and "--verify" in cmd and "--job" in cmd, (c, j, cmd))
    c, j, cmd = tool("reduce", allow_stale=True)
    ck("assess", "reduce: allow_stale becomes --allow-stale", c == 200 and "--allow-stale" in cmd, (c, cmd))
    c, j, cmd = tool("sites", primary="SiteA", scenario="Base", force=True)
    ck("assess", "sites: primary, scenario and force reach the command", c == 200 and all(x in cmd for x in ("--primary", "SiteA", "--scenario", "Base", "--force")), (c, cmd))
    c, j, cmd = tool("sites", primary="--evil")
    ck("assess", "a free-text option that looks like a flag is refused", c == 400, (c, j))
    c, j, cmd = tool("normality", alpha=0.01)
    ck("assess", "normality: alpha reaches the command", c == 200 and "--alpha" in cmd and "0.01" in cmd, (c, cmd))
    for al in (0, 1, "x", 1.5):
        c, j, cmd = tool("normality", alpha=al)
        ck("assess", "normality: alpha %r is refused" % (al,), c == 400, (c, j))
    c, j, cmd = tool("pretest", min_fail=3, seconds_per_point=2.5)
    ck("assess", "pretest: min_fail and seconds_per_point reach the command", c == 200 and "--min-fail" in cmd and "--seconds-per-point" in cmd, (c, cmd))
    for kw in ({"min_fail": 0}, {"min_fail": "x"}, {"seconds_per_point": 0}, {"seconds_per_point": -1}):
        c, j, cmd = tool("pretest", **kw)
        ck("assess", "pretest: %s is refused" % kw, c == 400, (c, j))
    c, j, cmd = tool("sensitivity", target_yield=0.97)
    ck("assess", "sensitivity: target_yield reaches the command", c == 200 and "--target-yield" in cmd, (c, cmd))
    for ty in (0, 1, "x"):
        c, j, cmd = tool("sensitivity", target_yield=ty)
        ck("assess", "sensitivity: target_yield %r is refused" % (ty,), c == 400, (c, j))
    c, j, cmd = tool("earlywarn", every=2, min_fail=2, points="10, 20,30")
    ck("assess", "earlywarn: every, min_fail and points reach the command", c == 200 and "--every" in cmd and "--min-fail" in cmd and any(x.startswith("--points=") for x in cmd), (c, cmd))
    for kw in ({"points": "a,b"}, {"points": "nan"}, {"every": 0}, {"every": "x"}):
        c, j, cmd = tool("earlywarn", **kw)
        ck("assess", "earlywarn: %s is refused" % kw, c == 400, (c, j))
    c, j, cmd = tool("rollup", by="job", mode="any", collected=True, confidence=0.9, force=True, scenario="Base")
    ck("assess", "rollup: by, mode, collected, confidence, force and scenario reach the command",
       c == 200 and all(x in cmd for x in ("--by", "job", "--mode", "any", "--collected", "--confidence", "--force", "--scenario")), (c, cmd))
    for kw in ({"by": "other"}, {"mode": "other"}, {"confidence": 0.2}, {"confidence": 1}, {"jobs": "notalist"}, {"jobs": [str(sb.data / src)]}, {"jobs": [ap]}):
        c, j, cmd = tool("rollup", **kw)
        ck("assess", "rollup: %s is refused" % (list(kw.items())[0],), c == 400, (c, j))
    c, j = jpost(sb, "/api/assess-tool", {"path": str(sb.data / src), "tool": "bundle"})
    ck("assess", "a tool on a plot job (not an assessment job) is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/assess-tool", {"path": ap, "tool": "sites", "options": "not-an-object"})
    ck("assess", "options that are not an object are treated as no options, not a 500", c < 500, (c, j))


CASES = [case_parquet, case_setup, case_watcher, case_compare, case_assess]
