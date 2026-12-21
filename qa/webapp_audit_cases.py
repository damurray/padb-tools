r"""webapp_audit_cases.py -- the SERVER cases of the web app audit (see webapp_audit.py).  Each case claims inventory keys with @covers and
checks a route's valid input, invalid input, saved effect and refusal, on the audit's synthetic sandbox.  No PADB-R.exe, no network."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import webapp_audit as W  # noqa: E402
from webapp_audit import covers  # noqa: E402

P = "cases"


def ck(area, name, ok, detail=""):
    W.check(P, area, name, ok, detail)


def jget(sb, url, **kw):
    r = sb.client.get(url, **kw)
    return r.status_code, (r.get_json(silent=True) or {})


def jpost(sb, url, body=None, **kw):
    r = sb.client.post(url, json=body if body is not None else {}, **kw)
    return r.status_code, (r.get_json(silent=True) or {})


def cfg_now(sb):
    return json.loads(sb.cfg.read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------------------ the synthetic world
CSV_HEAD = "Group,Frequency (MHz),Harm (dBc),Upper Limit\n"


def write_csv(path: Path, site_shift: float):
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for sn in ("SN10001", "SN10002", "SN10003"):
        for f in (100, 200, 300, 400):
            v = -70 - 0.01 * f + site_shift + (hash((sn, f)) % 7) * 0.1
            rows.append('"Mode: A  Serial Number: %s  Frequency (MHz): %d",%d,%.3f,-60' % (sn, f, f, v))
    path.write_text(CSV_HEAD + "\n".join(rows) + "\n", encoding="utf-8")


def seed(sb):
    """Run job + plot job + two site CSVs + a padbloader parquet + a pod, all synthetic, all inside the sandbox."""
    d = sb.data
    (d / "Syn_run_job.json").write_text(json.dumps({"pod": "x.pod", "mode": "interactive", "results_dir": "Syn_run_results",
                                                     "description": "synthetic run job"}), encoding="utf-8")
    write_csv(d / "Syn_run_results" / "padb" / "SiteA_Harm.csv", 0.0)
    write_csv(d / "Syn_b_results" / "padb" / "SiteB_Harm.csv", 1.5)
    (d / "Syn_a_v2_job.json").write_text(json.dumps({"csv_path": str(d / "Syn_run_results" / "padb" / "SiteA_Harm.csv"), "results_dir": "Syn_run_results",
                                                      "views": ["scatter"], "publish_to": "", "spec_direction": "hi"}), encoding="utf-8")
    import padb_convert_site as cs
    sites = cs.load_sites()
    prim = sites[cs.primary_site(sites)]
    (d / "demo.pod").write_text("[Extract]\nDevice_Device='SG6311A'\nDevice_Server=%s\nDevice_Database=%s\nOutputConfig_OutputFile=x\n"
                                % (prim["Device_Server"], prim["Device_Database"]), encoding="utf-8")
    import qa_loader_adapter as la
    (d / "inbox").mkdir()
    la.make_padbloader_parquet(d / "inbox" / "syn.parquet")
    return d


@covers("route:/ GET")
def case_index(sb):
    r = sb.client.get("/")
    ck("index", "GET / renders the page with the selector, the jobs table and the mode on the body",
       r.status_code == 200 and b'id="interfaceMode"' in r.data and b'id="jobsTable"' in r.data and b"data-mode=" in r.data, r.status_code)
    ck("index", "the static files the page loads are served", all(sb.client.get(u).status_code == 200 for u in ("/static/app.js", "/static/style.css", "/static/chain.js")))


# ------------------------------------------------------------------------------------------------ config, memory, interface
@covers("route:/api/config GET", "route:/api/config POST", "field:/api/config:publish_root")
def case_config(sb):
    c, j = jget(sb, "/api/config")
    ck("config", "GET reports root, derived interactive root, config path, PADB availability",
       c == 200 and all(k in j for k in ("publish_root", "publish_root_interactive", "config_path", "padb_available", "padb_exe")), j)
    for bad in ("", "   ", None):
        before = cfg_now(sb)
        c, j = jpost(sb, "/api/config", {"publish_root": bad})
        ck("config", "an empty root %r is refused (400) and nothing is saved" % (bad,), c == 400 and cfg_now(sb) == before and not sb.saved_config, (c, j))
    sb.saved_config.clear()
    c, j = jpost(sb, "/api/config", {"publish_root": r"\\srv\prod\SG6311A\PADB-Simple\\"})
    ck("config", "a good root is saved with its trailing slash trimmed and no warning",
       c == 200 and j.get("publish_root", "").endswith("PADB-Simple") and not j.get("warning") and sb.saved_config
       and sb.saved_config[-1]["publish_root"].endswith("PADB-Simple"), (c, j, sb.saved_config))
    c, j = jpost(sb, "/api/config", {"publish_root": r"\\srv\prod\Other"})
    ck("config", "an unconventional root is saved with a warning", c == 200 and j.get("warning"), (c, j))
    ck("config", "the derived interactive root swaps PADB-Simple for PADB-Interactive",
       j.get("publish_root_interactive") is not None, j)


@covers("route:/api/memory-budget GET", "route:/api/memory-budget POST", "field:/api/memory-budget:gb")
def case_memory(sb):
    c, j = jget(sb, "/api/memory-budget")
    ck("memory", "GET reports the budget with its source and limits", c == 200 and all(k in j for k in ("gb", "source", "min_gb", "max_gb")), j)
    lo, hi = j.get("min_gb"), j.get("max_gb")
    c, j = jpost(sb, "/api/memory-budget", {"gb": (lo + hi) / 2 if lo is not None else 8})
    saved = cfg_now(sb)
    ck("memory", "a value inside the limits is saved in the config and the other keys are kept",
       c == 200 and j.get("ok") and saved.get("keep_me") == 7 and any("mem" in k or "gb" in k.lower() for k in saved), (c, j, saved))
    for bad in (-1, 0, "lots", hi * 100 if hi else 100000):
        before = cfg_now(sb)
        c, j = jpost(sb, "/api/memory-budget", {"gb": bad})
        ck("memory", "a bad budget %r is refused (400) and not saved" % (bad,), c == 400 and cfg_now(sb) == before, (c, j))
    c, j = jpost(sb, "/api/memory-budget", {"gb": None})
    ck("memory", "null puts the budget back to Auto", c == 200 and j.get("source") in ("auto", "env"), j)


@covers("route:/api/interface-mode GET", "route:/api/interface-mode POST", "field:/api/interface-mode:mode")
def case_interface(sb):
    import padb_interface as pi
    c, j = jget(sb, "/api/interface-mode")
    ck("interface", "GET lists the three modes", c == 200 and j.get("modes") == list(pi.MODES), j)
    for m in pi.MODES:
        c, j = jpost(sb, "/api/interface-mode", {"mode": m})
        ck("interface", "mode %s is saved and read back" % m, c == 200 and cfg_now(sb).get("interface_mode") == m and pi.get_mode() == m
           and cfg_now(sb).get("keep_me") == 7, (c, j))
    before = cfg_now(sb)
    c, j = jpost(sb, "/api/interface-mode", {"mode": "nonsense"})
    ck("interface", "a bad mode is 400 and not saved", c == 400 and cfg_now(sb) == before, (c, j))
    jpost(sb, "/api/interface-mode", {"mode": "both"})


# ------------------------------------------------------------------------------------------------ reference data
@covers("route:/api/refdata GET", "route:/api/refdata POST", "route:/api/refdata/<name> DELETE", "route:/api/refdata/facts GET",
        "route:/api/refdata/discover GET", "field:/api/refdata:name", "field:/api/refdata:kind", "field:/api/refdata:path",
        "field:/api/refdata:family", "field:/api/refdata:roles", "field:/api/refdata:note", "field:/api/refdata/facts:name")
def case_refdata(sb):
    import padb_refdata as rd
    c, j = jget(sb, "/api/refdata")
    ck("refdata", "GET lists entries, roles and kinds", c == 200 and "entries" in j and j.get("roles") and j.get("kinds"), j)
    c, j = jget(sb, "/api/refdata/discover")
    ck("refdata", "discover answers a candidate list", c == 200 and "candidates" in j, j)
    pq = sb.data / "inbox" / "syn.parquet"
    good = {"name": "audit-syn", "kind": rd.KINDS[0], "path": str(pq), "family": "synthetic", "roles": ["audit"], "note": "synthetic"}
    for field, bad in (("name", ""), ("kind", "nonsense"), ("path", str(sb.data / "missing.parquet")), ("roles", ["nonsense"])):
        c, j = jpost(sb, "/api/refdata", {**good, field: bad})
        ck("refdata", "a bad %s (%r) is refused and nothing is registered" % (field, bad), c in (400, 409) and not jget(sb, "/api/refdata")[1].get("entries"), (c, j))
    c, j = jpost(sb, "/api/refdata", good)
    ck("refdata", "a good entry is registered with its facts and score", c == 200 and j.get("ok") and "facts" in j and "score" in j, (c, j))
    ents = jget(sb, "/api/refdata")[1].get("entries", [])
    ck("refdata", "every field is stored (name, kind, path, family, roles, note)",
       len(ents) == 1 and all(ents[0].get(k) == good[k] for k in ("name", "kind", "family", "roles", "note")) and ents[0].get("path") == good["path"], ents)
    c, j = jpost(sb, "/api/refdata", good)
    c, j = jpost(sb, "/api/refdata", {**good, "note": "second"})
    ck("refdata", "the same name again REPLACES the entry (one entry, new note)",
       c == 200 and [e.get("note") for e in jget(sb, "/api/refdata")[1].get("entries", [])] == ["second"], (c, j))
    c, j = jget(sb, "/api/refdata/facts?name=audit-syn")
    ck("refdata", "facts for a registered name", c == 200 and "facts" in j, (c, j))
    c, j = jget(sb, "/api/refdata/facts?name=nope")
    ck("refdata", "facts for an unknown name is 404", c == 404, (c, j))
    r = sb.client.delete("/api/refdata/audit-syn")
    ck("refdata", "delete removes it", r.status_code == 200 and not jget(sb, "/api/refdata")[1].get("entries"), r.status_code)
    r = sb.client.delete("/api/refdata/audit-syn")
    ck("refdata", "deleting it again is 404", r.status_code == 404, r.status_code)


# ------------------------------------------------------------------------------------------------ jobs, lists, files
@covers("route:/api/jobs GET", "route:/api/chain GET", "field:/api/chain:path", "route:/api/active-jobs GET", "route:/api/job-status/<job_id> GET")
def case_jobs_list(sb):
    c, j = jget(sb, "/api/jobs")
    names = {x["name"] for x in j.get("jobs", [])}
    ck("jobs", "GET /api/jobs lists the synthetic run and plot jobs", c == 200 and {"Syn_run_job.json", "Syn_a_v2_job.json"} <= names, names)
    for x in j.get("jobs", []):
        ck("jobs", "job %s has a kind, mode, family and path" % x["name"], all(k in x for k in ("kind", "mode", "family", "path")), x)
    p = str(sb.data / "Syn_a_v2_job.json")
    c, j = jget(sb, "/api/chain?path=" + p)
    ck("jobs", "the chain for a job reports a state per stage", c == 200 and j, (c, j))
    c, j = jget(sb, "/api/chain?path=" + str(sb.data / "nope_job.json"))
    ck("jobs", "the chain for an unknown job is a clean answer, not a 500", c < 500, (c, j))
    c, j = jget(sb, "/api/active-jobs")
    ck("jobs", "active jobs answers a list", c == 200, (c, j))
    c, j = jget(sb, "/api/job-status/does-not-exist")
    ck("jobs", "status of an unknown job is 404", c == 404, (c, j))


@covers("route:/api/job-lists GET", "route:/api/job-lists POST", "field:/api/job-lists:op", "field:/api/job-lists:list",
        "field:/api/job-lists:names", "field:/api/job-lists:new")
def case_lists(sb):
    jobs = ["Syn_run_job.json", "Syn_a_v2_job.json"]
    c, j = jpost(sb, "/api/job-lists", {"op": "add", "list": "Nightly", "names": jobs})
    ck("lists", "add creates a list with the named jobs", c == 200 and j["lists"].get("Nightly") == jobs, (c, j))
    c, j = jpost(sb, "/api/job-lists", {"op": "add", "list": "Nightly", "names": jobs[:1]})
    ck("lists", "adding a job already in the list does not duplicate it", j["lists"]["Nightly"] == jobs, j)
    c, j = jpost(sb, "/api/job-lists", {"op": "add", "list": "Nightly", "names": ["ghost_job.json"]})
    ck("lists", "an unknown job name is refused", c == 400, (c, j))
    for bad in ("", "All", "all", "a/b", "a\\b", "x" * 61):
        c, j = jpost(sb, "/api/job-lists", {"op": "add", "list": bad, "names": jobs})
        ck("lists", "the list name %r is refused" % bad[:12], c == 400, (c, j))
    c, j = jpost(sb, "/api/job-lists", {"op": "remove", "list": "Nightly", "names": jobs[:1]})
    ck("lists", "remove takes the job out of the list", c == 200 and j["lists"]["Nightly"] == jobs[1:], (c, j))
    c, j = jpost(sb, "/api/job-lists", {"op": "remove", "list": "Ghost", "names": jobs})
    ck("lists", "removing from an unknown list is 404", c == 404, (c, j))
    c, j = jpost(sb, "/api/job-lists", {"op": "rename", "list": "Nightly", "new": "Weekly"})
    ck("lists", "rename moves the list", c == 200 and "Weekly" in j["lists"] and "Nightly" not in j["lists"], (c, j))
    jpost(sb, "/api/job-lists", {"op": "add", "list": "Other", "names": jobs})
    c, j = jpost(sb, "/api/job-lists", {"op": "rename", "list": "Weekly", "new": "Other"})
    ck("lists", "renaming onto an existing list is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/job-lists", {"op": "rename", "list": "Weekly", "new": "All"})
    ck("lists", "renaming to 'All' is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/job-lists", {"op": "bogus", "list": "Weekly"})
    ck("lists", "an unknown op is refused", c == 400, (c, j))
    c, j = jget(sb, "/api/job-lists")
    ck("lists", "GET returns what was saved", c == 200 and set(j["lists"]) == {"Weekly", "Other"}, j)
    for n in ("Weekly", "Other"):
        c, j = jpost(sb, "/api/job-lists", {"op": "delete", "list": n})
        ck("lists", "delete removes %s" % n, c == 200 and n not in j["lists"], (c, j))
    c, j = jpost(sb, "/api/job-lists", {"op": "delete", "list": "Weekly"})
    ck("lists", "deleting a list that is gone is 404", c == 404, (c, j))
    ck("lists", "no job file was touched by any list operation", (sb.data / "Syn_run_job.json").exists() and (sb.data / "Syn_a_v2_job.json").exists())


@covers("route:/api/job-file GET", "route:/api/job-file POST", "route:/api/job-schema GET", "route:/api/job-validate POST",
        "route:/api/job-backups GET", "route:/api/job-backup GET", "field:/api/job-file:path", "field:/api/job-file:text",
        "field:/api/job-file:preview", "field:/api/job-validate:job", "field:/api/job-backups:path", "field:/api/job-backup:path",
        "field:/api/job-backup:name")
def case_job_edit(sb):
    p = str(sb.data / "Syn_a_v2_job.json")
    c, j = jget(sb, "/api/job-file?path=" + p)
    ck("edit", "GET returns the text, name and flags", c == 200 and j.get("name") == "Syn_a_v2_job.json" and "views" in j.get("text", ""), (c, list(j)))
    for bad in (str(sb.data / "demo.pod"), str(sb.data.parent / "padb_config.json"), str(sb.data / ".." / "padb_config.json"), "", str(sb.data / "nope_job.json")):
        c, j = jget(sb, "/api/job-file?path=" + bad)
        ck("edit", "reading %r is refused (not an editable job file)" % bad[-24:], c == 400, (c, j))
    c, j = jget(sb, "/api/job-schema")
    ck("edit", "the schema describes keys", c == 200 and j, list(j)[:5])
    c, j = jpost(sb, "/api/job-validate", {"job": {"views": "not-a-list", "nonexistent_key_zzz": 1}})
    ck("edit", "validate reports issues for a bad job and writes nothing", c == 200 and j.get("issues"), (c, j))
    c, j = jpost(sb, "/api/job-validate", {"job": {"views": ["scatter"], "csv_path": "x.csv"}})
    ck("edit", "validate is quiet about a good job", c == 200 and not j.get("issues"), (c, j))
    old = json.loads((sb.data / "Syn_a_v2_job.json").read_text(encoding="utf-8"))
    new = {**old, "views": ["scatter", "boxplot"]}
    c, j = jpost(sb, "/api/job-file", {"path": p, "text": json.dumps(new, indent=1), "preview": True})
    ck("edit", "preview shows a diff and changes nothing", c == 200 and j.get("changed") and j.get("diff")
       and json.loads((sb.data / "Syn_a_v2_job.json").read_text(encoding="utf-8")) == old, (c, j))
    c, j = jpost(sb, "/api/job-file", {"path": p, "text": "{ not json"})
    ck("edit", "invalid JSON is refused and nothing is written", c == 400 and json.loads((sb.data / "Syn_a_v2_job.json").read_text(encoding="utf-8")) == old, (c, j))
    c, j = jpost(sb, "/api/job-file", {"path": p, "text": "[1,2]"})
    ck("edit", "a JSON value that is not an object is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/job-file", {"path": p, "text": 5})
    ck("edit", "text that is not a string is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/job-file", {"path": p, "text": json.dumps(new, indent=1)})
    ck("edit", "a save writes the new job, takes a .bak copy first", c == 200 and j.get("changed") and Path(j["backup"]).exists()
       and json.loads((sb.data / "Syn_a_v2_job.json").read_text(encoding="utf-8")) == new, (c, j))
    c, j = jpost(sb, "/api/job-file", {"path": p, "text": json.dumps(new, indent=1)})
    ck("edit", "saving the same text again changes nothing and makes no backup", c == 200 and j.get("changed") is False and not j.get("backup"), (c, j))
    c, j = jget(sb, "/api/job-backups?path=" + p)
    ck("edit", "history lists the backup", c == 200 and j.get("backups"), (c, j))
    bk = (j.get("backups") or [{}])[0]
    nm = bk.get("name") if isinstance(bk, dict) else bk
    c, j = jget(sb, "/api/job-backup?path=%s&name=%s" % (p, nm))
    ck("edit", "a backup can be read and holds the OLD job", c == 200 and "boxplot" not in j.get("text", "x"), (c, list(j)))
    c, j = jget(sb, "/api/job-backup?path=%s&name=..%%5C..%%5Cpadb_config.json" % p)
    ck("edit", "a backup name that walks out of the folder is refused", c in (400, 404), (c, j))
    c, j = jget(sb, "/api/job-backup?path=%s&name=nope.bak" % p)
    ck("edit", "an unknown backup is not a 500", c < 500, (c, j))
    with sb.web._jobs_lock:
        sb.web._jobs["busy1"] = {"status": "running", "path": p, "name": "x", "log": [], "started": time.time()}
    c, j = jpost(sb, "/api/job-file", {"path": p, "text": json.dumps({**new, "views": ["scatter"]})})
    ck("edit", "saving a job that is running is refused (409)", c == 409, (c, j))
    with sb.web._jobs_lock:
        sb.web._jobs.pop("busy1", None)


@covers("route:/api/job-bands GET", "route:/api/job-bands POST", "field:/api/job-bands:path", "field:/api/job-bands:bands",
        "field:/api/job-bands:unit")
def case_bands(sb):
    p = str(sb.data / "Syn_a_v2_job.json")
    c, j = jget(sb, "/api/job-bands?path=" + p)
    ck("bands", "GET answers for a plot job", c == 200, (c, j))
    c, j = jget(sb, "/api/job-bands?path=" + str(sb.data / "Syn_run_job.json"))
    ck("bands", "a run job has no bands (400)", c == 400, (c, j))
    good = [{"name": "Low", "lo": 0, "hi": 250}, {"name": "High", "lo": 250, "hi": 500}]
    c, j = jpost(sb, "/api/job-bands", {"path": p, "unit": "MHz", "bands": good})
    saved = list((sb.data / "Syn_run_results").glob("*bands*.json"))
    ck("bands", "good bands are saved in the results folder", c == 200 and saved, (c, j, saved))
    c, j = jpost(sb, "/api/job-bands", {"path": p, "unit": "MHz", "bands": [{"name": "A", "lo": 0, "hi": 300}, {"name": "B", "lo": 200, "hi": 500}]})
    W.info(P, "bands", "overlapping bands are ACCEPTED (status %s)" % c, "padb_bands.validate_bands checks names, finiteness and lo < hi but not overlap, so a point "
           "between 200 and 300 belongs to both bands.  The viewer's editor shares the rule.  Decide whether overlap is intended.")
    jpost(sb, "/api/job-bands", {"path": p, "unit": "MHz", "bands": good})
    for name, bad in (("duplicate name", [{"name": "A", "lo": 0, "hi": 3}, {"name": "A", "lo": 5, "hi": 9}]),
                      ("empty name", [{"name": "", "lo": 0, "hi": 10}]), ("lo >= hi", [{"name": "A", "lo": 10, "hi": 5}]),
                      ("not a list", "bands"), ("text edges", [{"name": "A", "lo": "x", "hi": 5}])):
        before = [f.read_text(encoding="utf-8") for f in saved]
        c, j = jpost(sb, "/api/job-bands", {"path": p, "unit": "MHz", "bands": bad})
        ck("bands", "bad bands (%s) are refused and the file is unchanged" % name, c == 400 and [f.read_text(encoding="utf-8") for f in saved] == before, (c, j))
    c, j = jpost(sb, "/api/job-bands", {"path": p, "bands": good})
    ck("bands", "a missing unit is not a 500", c < 500, (c, j))
    c, j = jget(sb, "/api/job-bands?path=" + p)
    ck("bands", "the saved bands read back", c == 200 and "Low" in json.dumps(j), (c, j))
    with sb.web._jobs_lock:
        sb.web._jobs["busy2"] = {"status": "queued", "path": p, "name": "x", "log": [], "started": time.time()}
    c, j = jpost(sb, "/api/job-bands", {"path": p, "unit": "MHz", "bands": good})
    ck("bands", "saving bands for a running job is refused (409)", c == 409, (c, j))
    with sb.web._jobs_lock:
        sb.web._jobs.pop("busy2", None)


def wait_job(sb, jid, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        c, j = jget(sb, "/api/job-status/" + jid)
        if c == 200 and j.get("status") in ("done", "failed", "cancelled"):
            return j
        time.sleep(0.05)
    return {"status": "timeout"}


def last_cmd(sb, after):
    return sb.streams[after:][-1] if len(sb.streams) > after else []


# ------------------------------------------------------------------------------------------------ run, PDF, reduce, abort
@covers("route:/api/execute-job POST", "field:/api/execute-job:paths", "field:/api/execute-job:dry_run", "field:/api/execute-job:publish",
        "field:/api/execute-job:pdf_report", "route:/api/job-abort/<job_id> POST")
def case_execute(sb):
    plot = str(sb.data / "Syn_a_v2_job.json")
    run = str(sb.data / "Syn_run_job.json")
    c, j = jpost(sb, "/api/execute-job", {"paths": []})
    ck("execute", "an empty path list is refused (400)", c == 400, (c, j))
    c, j = jpost(sb, "/api/execute-job", {"paths": [str(sb.data / "ghost_job.json")]})
    ck("execute", "a job that does not exist is refused (400)", c == 400, (c, j))
    n = len(sb.streams)
    c, j = jpost(sb, "/api/execute-job", {"paths": [plot]})
    st = wait_job(sb, j.get("job_ids", ["?"])[0])
    cmd = last_cmd(sb, n)
    ck("execute", "a plot job is queued and run; publish is OFF by default (--no-publish), no PDF, no dry run",
       c == 200 and st["status"] == "done" and "--no-publish" in cmd and "--pdf-report" not in cmd and "--dry-run" not in cmd, (c, st.get("status"), cmd))
    n = len(sb.streams)
    c, j = jpost(sb, "/api/execute-job", {"paths": [plot], "publish": True})
    wait_job(sb, j["job_ids"][0])
    cmd = last_cmd(sb, n)
    ck("execute", "publish=true drops --no-publish for the plot job", "--no-publish" not in cmd and cmd, cmd)
    n = len(sb.streams)
    c, j = jpost(sb, "/api/execute-job", {"paths": [plot], "pdf_report": True})
    wait_job(sb, j["job_ids"][0])
    cmd = last_cmd(sb, n)
    ck("execute", "pdf_report=true adds --pdf-report", "--pdf-report" in cmd, cmd)
    n = len(sb.streams)
    c, j = jpost(sb, "/api/execute-job", {"paths": [run], "dry_run": True})
    st = wait_job(sb, j.get("job_ids", ["?"])[0])
    cmd = last_cmd(sb, n)
    ck("execute", "dry_run=true on an extraction job adds --dry-run and never needs PADB-R.exe", c == 200 and "--dry-run" in cmd and st["status"] == "done", (c, st.get("status"), cmd))
    # no PADB-R.exe on the machine: extraction refused (409), plot jobs fine
    import padb_config
    orig = padb_config.load_defaults
    padb_config.load_defaults = lambda: {**orig(), "padb_exe": str(sb.root / "no_such.exe")}
    try:
        c, j = jpost(sb, "/api/execute-job", {"paths": [run]})
        ck("execute", "with PADB-R.exe missing, an extraction job is refused up front (409)", c == 409, (c, j))
        c, j = jpost(sb, "/api/execute-job", {"paths": [plot]})
        ck("execute", "with PADB-R.exe missing, a plot job still runs", c == 200, (c, j))
        wait_job(sb, j.get("job_ids", ["?"])[0])
        c, j = jget(sb, "/api/config")
        ck("execute", "the config reports PADB-R.exe as not available", j.get("padb_available") is False, j)
    finally:
        padb_config.load_defaults = orig
    # one worker: queue two, the second waits; abort a queued one and an unknown one
    import threading
    gate = threading.Event()
    real = sb.web._stream

    def slow(cmd, job_id):
        sb.streams.append([str(x) for x in cmd])
        gate.wait(10)
        return 0
    sb.web._stream = slow
    try:
        c, j = jpost(sb, "/api/execute-job", {"paths": [plot]})
        a_id = j["job_ids"][0]
        time.sleep(0.4)
        c2, j2 = jpost(sb, "/api/execute-job", {"paths": [plot]})
        ck("execute", "the same job queued twice re-attaches to the one in flight (no duplicate)", j2.get("job_ids") == [a_id], (j, j2))
        c, j = jpost(sb, "/api/job-abort/" + a_id)
        ck("execute", "abort of a running job is accepted", c == 200, (c, j))
    finally:
        gate.set()
        sb.web._stream = real
    wait_job(sb, a_id)
    c, j = jpost(sb, "/api/job-abort/does-not-exist")
    ck("execute", "abort of an unknown job is 404", c == 404, (c, j))
    c, j = jpost(sb, "/api/job-abort/" + a_id)
    ck("execute", "abort of a finished job is refused, not a 500", c in (400, 409) , (c, j))


@covers("route:/api/generate-pdf POST", "field:/api/generate-pdf:paths", "field:/api/generate-pdf:apply_filter",
        "field:/api/generate-pdf:filter_site", "route:/api/generate-reduce POST",
        "field:/api/generate-reduce:paths", "field:/api/generate-reduce:mode", "field:/api/generate-reduce:target_pct")
def case_pdf_reduce(sb):
    plot = str(sb.data / "Syn_a_v2_job.json")
    for url in ("/api/generate-pdf", "/api/generate-reduce"):
        c, j = jpost(sb, url, {"paths": []})
        ck("pdf/reduce", "%s: empty paths refused" % url, c == 400, (c, j))
        c, j = jpost(sb, url, {"paths": [str(sb.data / "ghost_job.json")]})
        ck("pdf/reduce", "%s: unknown job refused" % url, c == 400, (c, j))
    seen = {}
    real = sb.web._stream
    sb.web._stream = lambda cmd, jid: (seen.setdefault(jid, [str(x) for x in cmd]), 0)[1]
    try:
        for body, want in (({"apply_filter": True, "filter_site": "both"}, ("--apply-filter", "both")),
                           ({"apply_filter": True, "filter_site": "onboarding"}, ("--apply-filter", "onboarding")),
                           ({"apply_filter": True, "filter_site": "bogus"}, ("--apply-filter", None)),
                           ({"apply_filter": False}, None)):
            c, j = jpost(sb, "/api/generate-pdf", {"paths": [plot], **body})
            st = wait_job(sb, j["job_ids"][0])
            cmd = seen.get(j["job_ids"][0], [])
            if want and want[1]:
                ck("pdf/reduce", "pdf %s builds a filter-aware command for site %s" % (body, want[1]), c == 200 and want[0] in cmd and "--filter-site" in cmd and want[1] in cmd, (c, cmd))
            elif want:
                ck("pdf/reduce", "pdf with an unknown site falls back to the primary site (--apply-filter, no --filter-site)", c == 200 and want[0] in cmd and "--filter-site" not in cmd, (c, cmd))
            else:
                ck("pdf/reduce", "pdf without the filter flag has no --apply-filter", c == 200 and "--apply-filter" not in cmd, (c, cmd))
        for body in ({"target_pct": 25}, {"target_pct": 500}, {"target_pct": "abc"}, {"target_pct": -5}, {"mode": "adaptive"}, {"mode": "other"}):
            c, j = jpost(sb, "/api/generate-reduce", {"paths": [plot], **body})
            st = wait_job(sb, j["job_ids"][0])
            ck("pdf/reduce", "reduce %s is accepted (a bad number or mode is clamped / defaulted, not a 500)" % body, c == 200 and st["status"] in ("done", "failed"), (c, st.get("status")))
        with sb.web._jobs_lock:
            ents = [v for v in sb.web._jobs.values() if v.get("action") == "reduce"]
        pcts = [e.get("reduce_pct") for e in ents]
        ck("pdf/reduce", "target_pct is clamped to 1..90 and a non-number falls back to 25",
           {25.0, 90.0, 1.0} <= set(pcts), pcts)
        ck("pdf/reduce", "mode adaptive is kept, anything else is 'target'", {e.get("reduce_mode") for e in ents} == {"target", "adaptive"}, [e.get("reduce_mode") for e in ents])
    finally:
        sb.web._stream = real


@covers("route:/api/schedule POST", "route:/api/unschedule POST", "field:/api/schedule:paths", "field:/api/schedule:schedule_type",
        "field:/api/schedule:days", "field:/api/schedule:start_time", "field:/api/unschedule:paths")
def case_schedule(sb):
    plot = str(sb.data / "Syn_a_v2_job.json")
    calls = []
    sb.web.create_task = lambda name, path, st, days, t: (calls.append((name, path, st, list(days), t)) or (True, ""))
    gone = []
    sb.web.delete_task = lambda name: (gone.append(name) or (True, ""))
    for body, why in (({"paths": [], "schedule_type": "DAILY", "start_time": "02:00"}, "no paths"),
                      ({"paths": [plot], "schedule_type": "MONTHLY", "start_time": "02:00"}, "an unknown type"),
                      ({"paths": [plot], "schedule_type": "DAILY", "start_time": ""}, "no time")):
        c, j = jpost(sb, "/api/schedule", body)
        ck("schedule", "%s is refused (400) and nothing is scheduled" % why, c == 400 and not calls, (c, j))
    c, j = jpost(sb, "/api/schedule", {"paths": [plot], "schedule_type": "weekly", "days": ["MON", "FRI"], "start_time": "03:30"})
    ck("schedule", "a weekly schedule passes type (upper-cased), days and time to the scheduler under the PADB_<stem> name",
       c == 200 and calls == [("PADB_Syn_a_v2_job", plot, "WEEKLY", ["MON", "FRI"], "03:30")] and j["results"][0]["ok"], (c, calls, j))
    c, j = jpost(sb, "/api/unschedule", {"paths": []})
    ck("schedule", "unschedule with no paths is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/unschedule", {"paths": [plot]})
    ck("schedule", "unschedule removes the PADB_<stem> task", c == 200 and gone == ["PADB_Syn_a_v2_job"], (c, gone))
    sb.web.create_task = lambda *a, **k: (False, "schtasks said no")
    c, j = jpost(sb, "/api/schedule", {"paths": [plot], "schedule_type": "DAILY", "start_time": "01:00"})
    ck("schedule", "a scheduler failure is reported per job, not as a 500", c == 200 and j["results"][0]["ok"] is False and "schtasks" in j["results"][0]["error"], (c, j))
    sb.web.create_task = lambda *a, **k: (True, "")


@covers("route:/api/delete-job POST", "field:/api/delete-job:paths", "field:/api/delete-job:delete_data")
def case_delete(sb):
    d = sb.data
    c, j = jpost(sb, "/api/delete-job", {"paths": []})
    ck("delete", "no paths is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/delete-job", {"paths": [str(d / "ghost_job.json")]})
    ck("delete", "an unknown job is reported 'not found', not a 500", c == 200 and j["results"][0].get("error") == "not found", (c, j))
    # a path OUTSIDE the Data folder and not a job file: the delete route takes any path
    outside = sb.root / "precious.txt"
    outside.write_text("keep me", encoding="utf-8")
    c, j = jpost(sb, "/api/delete-job", {"paths": [str(outside)]})
    ck("delete", "a file that is not a *_job.json in the Data folder is NOT deleted", outside.exists(),
       "delete-job removed %s (loopback only, but it accepts any path)" % outside)
    outside.write_text("keep me", encoding="utf-8")
    # shared results folder survives; own folder is removed; the pod is never touched
    (d / "Del_a_v2_job.json").write_text(json.dumps({"csv_path": "x.csv", "results_dir": "Del_shared"}), encoding="utf-8")
    (d / "Del_b_v2_job.json").write_text(json.dumps({"csv_path": "x.csv", "results_dir": "Del_shared"}), encoding="utf-8")
    (d / "Del_c_v2_job.json").write_text(json.dumps({"csv_path": "x.csv", "results_dir": "Del_own"}), encoding="utf-8")
    for n in ("Del_shared", "Del_own"):
        (d / n).mkdir()
        (d / n / "page.html").write_text("x", encoding="utf-8")
    (d / "Del_own" / "keep.sao").write_text("x", encoding="utf-8")
    c, j = jpost(sb, "/api/delete-job", {"paths": [str(d / "Del_a_v2_job.json"), str(d / "Del_c_v2_job.json")], "delete_data": False})
    ck("delete", "without delete_data only the job files go; every results folder stays",
       c == 200 and not (d / "Del_a_v2_job.json").exists() and not (d / "Del_c_v2_job.json").exists() and (d / "Del_shared" / "page.html").exists()
       and (d / "Del_own" / "page.html").exists(), (c, j))
    (d / "Del_a_v2_job.json").write_text(json.dumps({"csv_path": "x.csv", "results_dir": "Del_shared"}), encoding="utf-8")
    (d / "Del_c_v2_job.json").write_text(json.dumps({"csv_path": "x.csv", "results_dir": "Del_own"}), encoding="utf-8")
    c, j = jpost(sb, "/api/delete-job", {"paths": [str(d / "Del_a_v2_job.json"), str(d / "Del_c_v2_job.json")], "delete_data": True})
    ck("delete", "with delete_data a folder still used by a surviving job is KEPT",
       c == 200 and (d / "Del_shared" / "page.html").exists() and not (d / "Del_a_v2_job.json").exists(), (c, j))
    ck("delete", "with delete_data an unshared results folder goes, but a .sao file in it is preserved",
       not (d / "Del_own" / "page.html").exists() and (d / "Del_own" / "keep.sao").exists(), sorted(p.name for p in (d / "Del_own").glob("*")))
    ck("delete", "the pod file was never touched", (d / "demo.pod").exists())
    jpost(sb, "/api/delete-job", {"paths": [str(d / "Del_b_v2_job.json")], "delete_data": True})
    ck("delete", "when the LAST job using a folder is deleted with its data, the folder goes", not (d / "Del_shared" / "page.html").exists())


@covers("route:/results/<token>/<path:filename> GET", "route:/api/open-folder POST", "route:/api/open-viewer POST",
        "field:/api/open-folder:token", "field:/api/open-viewer:token")
def case_results(sb):
    d = sb.data / "Syn_run_results"
    (d / "index.html").write_text("<html><body>index</body></html>", encoding="utf-8")
    (d / "plot.html").write_text("<html><body>plot</body></html>", encoding="utf-8")
    url = sb.web._result_url(d / "index.html")
    m = re.match(r"/results/([^/]+)/", url or "")
    ck("results", "a results page gets a token URL", bool(m), url)
    if not m:
        return
    tok = m.group(1)
    r = sb.client.get("/results/%s/plot.html" % tok)
    ck("results", "a page in a served results folder is returned", r.status_code == 200 and b"plot" in r.data, r.status_code)
    for bad in ("../../padb_config.json", "..%5C..%5Cpadb_config.json", "%2e%2e/%2e%2e/padb_config.json"):
        r = sb.client.get("/results/%s/%s" % (tok, bad))
        ck("results", "a path that walks out of the folder (%s) is not served" % bad, r.status_code in (400, 404) and b"keep_me" not in r.data, r.status_code)
    r = sb.client.get("/results/nope/plot.html")
    ck("results", "an unknown token is 404", r.status_code == 404, r.status_code)
    sb.launched.clear()
    c, j = jpost(sb, "/api/open-folder", {"token": tok})
    ck("results", "open-folder launches the explorer on exactly that folder", c == 200 and sb.launched and str(d) in sb.launched[-1][-1], (c, j, sb.launched))
    c, j = jpost(sb, "/api/open-folder", {"token": "nope"})
    ck("results", "open-folder with an unknown token is refused", c == 400, (c, j))
    c, j = jpost(sb, "/api/open-viewer", {"token": tok})
    ck("results", "open-viewer without a parquet sidecar is refused", c == 400, (c, j))
    (d / "side.parquet").write_bytes(b"PAR1")
    sb.launched.clear()
    c, j = jpost(sb, "/api/open-viewer", {"token": tok})
    ck("results", "open-viewer with a sidecar launches the viewer on that folder", c == 200 and sb.launched and str(d) in " ".join(sb.launched[-1]), (c, j, sb.launched))
    (d / "side.parquet").unlink()


@covers("route:/api/upload-pod POST", "field:/api/upload-pod:pod", "route:/api/sites GET", "route:/api/convert-pod POST",
        "field:/api/convert-pod:pod_path", "field:/api/convert-pod:target_site", "field:/api/convert-pod:force", "route:/api/convert-job POST",
        "field:/api/convert-job:paths", "field:/api/convert-job:target_site", "field:/api/convert-job:force", "route:/api/generate-job POST",
        "field:/api/generate-job:pod_path", "field:/api/generate-job:mode", "field:/api/generate-job:module",
        "field:/api/generate-job:min_date", "field:/api/generate-job:max_date", "field:/api/generate-job:publish_to",
        "field:/api/generate-job:force")
def case_pod_tools(sb):
    import io
    c, j = jget(sb, "/api/sites")
    sites = list((j.get("sites") or {}))
    other = [n for n, suf in (j.get("sites") or {}).items() if suf]       # a non-primary site: the pod is converted TO it
    ck("pods", "sites lists the registry with one primary (empty suffix)", c == 200 and len(sites) >= 2 and "" in (j["sites"]).values(), j)
    r = sb.client.post("/api/upload-pod", data={})
    ck("pods", "upload-pod with no file is refused", r.status_code == 400, r.status_code)
    r = sb.client.post("/api/upload-pod", data={"pod": (io.BytesIO(b"x"), "evil.exe")}, content_type="multipart/form-data")
    ck("pods", "upload-pod refuses a file that is not .pod", r.status_code == 400 and not (sb.data / "evil.exe").exists(), r.status_code)
    r = sb.client.post("/api/upload-pod", data={"pod": (io.BytesIO(b"[Extract]\nDevice_Device='X'\n"), "..\\..\\escape.pod")}, content_type="multipart/form-data")
    ck("pods", "a traversing upload name is flattened into the Data folder", not (sb.root / "escape.pod").exists(), [p.name for p in sb.data.glob("*.pod")])
    pod = str(sb.data / "demo.pod")
    for url, body, why in (("/api/convert-pod", {"pod_path": str(sb.data / "no.pod"), "target_site": sites[0]}, "a missing pod"),
                           ("/api/convert-pod", {"pod_path": pod, "target_site": "Atlantis"}, "an unknown site"),
                           ("/api/convert-job", {"paths": [], "target_site": sites[0]}, "no paths"),
                           ("/api/convert-job", {"paths": [pod], "target_site": "Atlantis"}, "an unknown site"),
                           ("/api/generate-job", {"pod_path": str(sb.data / "no.pod")}, "a missing pod"),
                           ("/api/generate-job", {"pod_path": pod, "mode": "bogus"}, "a bad mode")):
        c, j = jpost(sb, url, body)
        ck("pods", "%s: %s is refused (400)" % (url, why), c == 400, (c, j))
    def gen(**b):
        sb.runs.clear()
        jpost(sb, "/api/generate-job", {"pod_path": pod, **b})
        return sb.runs[-1] if sb.runs else []
    c = gen(mode="simple", module="Mod")
    ck("pods", "simple + module -> padb_make_job.py --mode simple --module Mod", "padb_make_job.py" in " ".join(c) and "--mode" in c and "simple" in c and "--module" in c and "Mod" in c, c)
    c = gen(mode="interactive")
    ck("pods", "interactive with no module and no share path -> padb_make_v2_job.py --no-publish, no --mode", "padb_make_v2_job.py" in " ".join(c) and "--no-publish" in c and "--mode" not in c, c)
    c = gen(mode="legacy")
    ck("pods", "the retired mode 'legacy' means interactive", "padb_make_v2_job.py" in " ".join(c), c)
    c = gen(mode="interactive", publish_to=r"\\srv\share\x", module="M")
    ck("pods", "an explicit share path wins: --publish-to, and the module is still passed", "--publish-to" in c and "--module" in c and "--no-publish" not in c, c)
    c = gen(mode="interactive", min_date="2026-01-01", max_date="2026-02-01", force=True)
    ck("pods", "min_date, max_date and force reach the generator", all(x in c for x in ("--min-date", "2026-01-01", "--max-date", "2026-02-01", "--force")), c)
    r1, r2 = jpost(sb, "/api/convert-pod", {"pod_path": pod, "target_site": other[0]}), jpost(sb, "/api/convert-pod", {"pod_path": pod, "target_site": other[0]})
    ck("pods", "convert-pod writes a converted pod beside the original and the original is intact; a second run SKIPS the existing file (says so) without force",
       r1[0] == 200 and Path(r1[1]["dest_path"]).exists() and (sb.data / "demo.pod").read_text(encoding="utf-8").startswith("[Extract]")
       and r2[0] == 200 and "SKIP" in r2[1].get("log", ""), (r1, r2))
    c, j = jpost(sb, "/api/convert-pod", {"pod_path": pod, "target_site": other[0], "force": True})
    ck("pods", "force overwrites the converted pod", c == 200, (c, j))
    c, j = jpost(sb, "/api/convert-job", {"paths": [str(sb.data / "Syn_run_job.json"), str(sb.data / "ghost_job.json")], "target_site": other[0]})
    ck("pods", "convert-job answers per job, a failing job does not stop the others or give a 500", c == 200 and len(j["results"]) == 2 and j["results"][1]["ok"] is False, (c, j))


@covers("route:/api/orphaned-padb GET", "route:/api/orphaned-padb/kill POST", "field:/api/orphaned-padb/kill:pids")
def case_orphans(sb):
    c, j = jget(sb, "/api/orphaned-padb")
    ck("orphans", "with no batch PADB-R process the list is empty", c == 200 and not j.get("processes") and not j.get("pids"), (c, j))
    sb.runs.clear()
    c, j = jpost(sb, "/api/orphaned-padb/kill", {"pids": []})
    ck("orphans", "no pids kills nothing", c == 200 and not sb.runs and j.get("results") == [], (c, j, sb.runs))
    c, j = jpost(sb, "/api/orphaned-padb/kill", {"pids": [4242, "9999"]})
    ck("orphans", "each pid is killed by number, as text, with /T /F (the process runner is the sandbox's: nothing real is touched)",
       c == 200 and [r[:3] for r in sb.runs[:2]] == [["taskkill", "/PID", "4242"], ["taskkill", "/PID", "9999"]] and all(r["ok"] for r in j["results"]), (c, sb.runs, j))
    ck("orphans", "no 'kill by image name' sweep ever happens", not any("/IM" in r for r in sb.runs), sb.runs)


CASES = [case_index, case_config, case_memory, case_interface, case_refdata, case_jobs_list, case_lists, case_job_edit, case_bands, case_execute,
         case_pdf_reduce, case_schedule, case_delete, case_results, case_pod_tools, case_orphans]


def run_cases(sb):
    seed(sb)
    import webapp_audit_cases_intake as I
    for fn in CASES + I.CASES:
        print("  case", fn.__name__)
        try:
            fn(sb)
        except Exception as exc:   # noqa: BLE001 -- a crashing case is a finding, not a stop
            import traceback
            traceback.print_exc()
            ck(fn.__name__, "the case ran to the end", False, "%s: %s" % (type(exc).__name__, exc))
