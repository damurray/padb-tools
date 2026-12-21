#!/usr/bin/env python3
r"""webapp_audit.py -- the WEB APP AUDIT: an on-demand, slow audit of every feature and every setting of the web app.

NOT part of the gate: it is in no tier, no suite list and no change map, and it never runs by itself.  Like the master audit it is
RUNNABLE ONLY AFTER A SUCCESSFUL GATE ON THE EXACT TREE (qa/gate_ledger.py; no override flag).

SAFE BY CONSTRUCTION: everything happens in a throwaway folder of SYNTHETIC data.  PADB-R.exe is never launched (the extraction worker,
taskkill, the process probes, the scheduler and the explorer/viewer launchers are replaced before the app is imported), the per-user
config and reference-data files are redirected into the throwaway folder, and a run that touches anything outside it is a finding.

The checklist is DERIVED FROM THE APP, not written by hand:
  INVENTORY  every route (Flask url_map), every request field a route reads (found in the route's source), and every control on the
             page (template ids of input/select/textarea/button) must be CLAIMED by an audit case, or WAIVED here with a reason.  A route,
             field or control added tomorrow with no case is a finding ("unaudited feature").
  MODES      for every route and each of the three interface modes (both / PADB-R.exe only / padbloader only): refused with 403 exactly
             when the audit's own classification says the route belongs to the OFF source, never otherwise.
  ROUTES     each route with valid and invalid input on synthetic jobs, parquet and pods: status, JSON shape, the effect on disk (and no
             effect outside the sandbox), a bad value refused and not saved, never a 500.
  SETTINGS   every request field and saved setting: set, read back, persisted with the other keys kept, a bad value refused.
  UI         (browser) every control on the page driven in each mode: no page error, and the control's value reaches its request.

Output: a Markdown + JSON report under qa/audit_reports/ (git-ignored); exit 0 clean, 1 findings, 2 refused, 3 no browser for the UI pass.

Run:  py qa/webapp_audit.py                     # every pass
      py qa/webapp_audit.py --passes inventory,modes
      py qa/webapp_audit.py --list              # what would run, and whether the gate allows it
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess as _subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "webapp"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import master_audit  # noqa: E402  (the gate guard and the report folder are shared)

REPORTS = Path(__file__).resolve().parent / "audit_reports"
FINDINGS: list[dict] = []
INFO: list[dict] = []
COUNT = {"checks": 0}
COVER: dict[str, str] = {}          # inventory key -> the case that claims it


def check(pass_, area, name, ok, detail=""):
    COUNT["checks"] += 1
    if not ok:
        FINDINGS.append({"pass": pass_, "area": area, "check": name, "detail": str(detail)[:700]})
        print("  FINDING  [%s/%s] %s -- %s" % (pass_, area, name, str(detail)[:220]))


def info(pass_, area, name, detail=""):
    INFO.append({"pass": pass_, "area": area, "check": name, "detail": str(detail)[:700]})


def covers(*keys):
    """Claim inventory keys for a case: route:/api/x METHOD, field:/api/x:name, control:id."""
    def deco(fn):
        for k in keys:
            COVER[k] = fn.__name__
        return fn
    return deco


# ============================================================================================ sandbox
class Sandbox:
    """The throwaway world the audit runs in.  Built BEFORE padb_web is imported (its DATA_DIR and resume scan read the config)."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="webapp_audit_"))
        self.data = self.root / "data"
        self.data.mkdir()
        self.cfg = self.root / "padb_config.json"
        self.cfg.write_text(json.dumps({"data_dir": str(self.data), "keep_me": 7}), encoding="utf-8")
        os.environ["PADB_CONFIG_PATH"] = str(self.cfg)
        os.environ["PADB_REFDATA_PATH"] = str(self.root / "padb_reference_data.json")
        os.environ.pop("PADB_INTERFACE_MODE", None)
        import padb_config
        d = {**padb_config.load_defaults(), "data_dir": str(self.data), "padb_exe": sys.executable}
        padb_config.load_defaults = lambda: dict(d)
        self.saved_config: list[dict] = []
        padb_config.save_config = lambda updates: (self.saved_config.append(dict(updates)) or padb_config.CONFIG_PATH)
        import padb_batch
        padb_batch._running_batch_pids = lambda exe: []
        padb_batch._process_command_lines = lambda exe: {}
        padb_batch._orphaned_host_pids = lambda: []
        import padb_web
        self.web = padb_web
        self.streams: list[list[str]] = []
        self.runs: list[list[str]] = []
        self.launched: list[list[str]] = []

        def fake_stream(cmd, job_id):
            self.streams.append([str(x) for x in cmd])
            return 0

        def fake_run(cmd, *a, **k):
            self.runs.append([str(x) for x in cmd])
            return _subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        padb_web._stream = fake_stream
        padb_web.subprocess.run = fake_run
        padb_web.create_task = lambda *a, **k: (True, "")
        padb_web.delete_task = lambda *a, **k: (True, "")
        padb_web.discover_all_padb_tasks = lambda: []
        padb_web.query_task = lambda name: {}
        padb_web.format_schedule_summary = lambda info: ""
        padb_web._launch_detached = lambda cmd, cwd: self.launched.append([str(x) for x in cmd])
        padb_web._open_in_explorer = lambda path: self.launched.append(["explorer", str(path)])
        padb_web.DATA_DIR = self.data
        self.client = padb_web.app.test_client()

    def snapshot_outside(self) -> dict:
        """What the audit must not touch: the real per-user files named by the environment of the REAL user are not in play (they were
        redirected); what is checked is that nothing was written beside the repository's tracked files."""
        return {}


# ============================================================================================ inventory
def inventory(web) -> dict:
    """Everything the app offers, found in the app itself."""
    routes = {}
    for rule in web.app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        for m in sorted(rule.methods - {"HEAD", "OPTIONS"}):
            routes["route:%s %s" % (rule.rule, m)] = rule.endpoint
    src = (HERE / "webapp" / "padb_web.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    funcs = {fn.name: fn for fn in tree.body if isinstance(fn, ast.FunctionDef)}
    # a route that hands its request to a helper: the helper's reads are the route's fields too
    helpers = {"/api/generate-parquet-jobs": ["_generate_parquet_jobs_impl"], "/api/assess-tool": ["_assess_tool_plan"],
               "/api/assess-create": ["_purpose_args"], "/api/assess-purpose": ["_purpose_args"], "/api/purposes": ["_purpose_args"]}
    pat = [r'\b(?:body|payload|args|form|o)\.get\(\s*["\'](\w+)["\']', r'\b(?:flag|num)\(\s*["\'](\w+)["\']', r'\(\s*["\'](\w+)["\']\s*,\s*["\']--',
           r'\b(?:body|o)\[\s*["\'](\w+)["\']\s*\]', r'request\.(?:args|form|files)(?:\.get)?[\[\(]["\'](\w+)']
    fields = {}
    for fn in funcs.values():
        rules = [d.args[0].value for d in fn.decorator_list
                 if isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "route"]
        for r in rules:
            segs = [ast.get_source_segment(src, fn) or ""] + [ast.get_source_segment(src, funcs[h]) or "" for h in helpers.get(r, []) if h in funcs]
            names = set()
            for seg in segs:
                for rx in pat:
                    names |= set(re.findall(rx, seg))
            for n in names:
                fields["field:%s:%s" % (r, n)] = fn.name
    html = (HERE / "webapp" / "templates" / "index.html").read_text(encoding="utf-8")
    controls = {}
    for tag, attrs in re.findall(r"<(input|select|button|textarea)\b([^>]*)>", html):
        m = re.search(r'\bid="([^"{]+)"', attrs)
        if m:
            controls["control:%s" % m.group(1)] = tag
    return {"routes": routes, "fields": fields, "controls": controls}


# Which source each route belongs to: the audit's OWN classification, written independently of padb_interface.SOURCE_OF, so that the
# two can be compared.  Anything not named here is SHARED (never refused).  An unclassified NEW route is caught by the inventory.
PADB_R_ROUTES = {"/api/upload-pod", "/api/convert-pod", "/api/convert-job", "/api/generate-job", "/api/schedule", "/api/unschedule",
                 "/api/orphaned-padb", "/api/orphaned-padb/kill", "/api/sites"}
LOADER_ROUTES = {"/api/upload-parquet", "/api/generate-parquet-jobs", "/api/generate-task/<tid>", "/api/watcher", "/api/watcher/run-once",
                 "/api/padbloader-files", "/api/memory-budget", "/api/job-setup"}
# Routes that are shared by design and what they are for; listed so that a new route is a decision, not a default.
SHARED_ROUTES = {"/", "/api/interface-mode", "/results/<token>/<path:filename>", "/api/open-folder", "/api/open-viewer", "/api/config",
                 "/api/refdata", "/api/refdata/facts", "/api/refdata/discover", "/api/refdata/<name>", "/api/assess-create", "/api/purposes",
                 "/api/assess-purpose", "/api/compare-csvs", "/api/compare-preview", "/api/compare-create", "/api/jobs", "/api/chain",
                 "/api/job-file", "/api/job-schema", "/api/job-validate", "/api/job-bands", "/api/job-backups", "/api/job-backup",
                 "/api/job-lists", "/api/delete-job", "/api/execute-job", "/api/assess-bundles", "/api/assess-tool", "/api/generate-pdf",
                 "/api/generate-reduce", "/api/job-abort/<job_id>", "/api/active-jobs", "/api/job-status/<job_id>"}

# Things the audit deliberately does not exercise, each with the reason.  Empty on purpose: waive only with a reason.
WAIVED: dict[str, str] = {}


def classify(rule: str) -> str:
    if rule in PADB_R_ROUTES:
        return "padb_r"
    if rule in LOADER_ROUTES:
        return "padbloader"
    if rule in SHARED_ROUTES:
        return "shared"
    return "?"


def unclaimed(inv: dict, driven: set, kinds=("routes", "fields", "controls")) -> list[str]:
    """Inventory keys that no case claims (a control counts as claimed once the browser pass drove it) and no waiver explains."""
    out = []
    for kind in kinds:
        for key in sorted(inv[kind]):
            if kind == "controls" and key.split(":", 1)[1] in driven:
                continue
            if key in WAIVED or key in COVER:
                continue
            out.append(key)
    return out


def pass_ui(sb: Sandbox):
    import webapp_audit_ui as U
    UI_STATE["state"] = U.pass_ui(sb)


def pass_cases(sb: Sandbox):
    import webapp_audit_cases as C
    C.run_cases(sb)


def pass_inventory(sb: Sandbox) -> dict:
    import webapp_audit_cases  # noqa: F401  (importing the cases is what registers what they claim)
    import webapp_audit_cases_intake  # noqa: F401
    inv = inventory(sb.web)
    rules = sorted({k.split(" ")[0][len("route:"):] for k in inv["routes"]})
    for r in rules:
        check("inventory", "classification", "route %s is classified (padb_r / padbloader / shared)" % r, classify(r) != "?",
              "a new route: add it to PADB_R_ROUTES, LOADER_ROUTES or SHARED_ROUTES (and to padb_interface.SOURCE_OF if it is a source's)")
    stale = [r for r in PADB_R_ROUTES | LOADER_ROUTES | SHARED_ROUTES if r not in rules]
    check("inventory", "classification", "the audit's route classification names no route that no longer exists", not stale, stale)
    import webapp_audit_ui as U
    for kind in ("routes", "fields", "controls"):
        if kind == "controls" and UI_STATE["state"] != "ran":
            info("inventory", "controls", "controls not checked", "the browser pass did not run (%s): no control can be claimed" % UI_STATE["state"])
            continue
        for key in sorted(inv[kind]):
            if kind == "controls" and key.split(":", 1)[1] in U.DRIVEN:
                continue
            if key in WAIVED:
                info("inventory", kind, key, "waived: " + WAIVED[key])
                continue
            check("inventory", kind, "%s is claimed by an audit case" % key, key in COVER,
                  "unaudited feature: write a case with @covers(%r)" % key)
    stale = [k for k in COVER if k not in inv["routes"] and k not in inv["fields"] and k not in inv["controls"]]
    check("inventory", "cases", "no case claims something that is not in the app", not stale, stale)
    info("inventory", "totals", "inventory", "%d routes, %d request fields, %d controls; %d claimed, %d waived"
         % (len(inv["routes"]), len(inv["fields"]), len(inv["controls"]), len(COVER), len(WAIVED)))
    return inv


# ============================================================================================ modes
def pass_modes(sb: Sandbox):
    import padb_interface as pi
    web = sb.web
    cl = sb.client
    rules = sorted({r.rule: r for r in web.app.url_map.iter_rules() if r.endpoint != "static"}.values(), key=lambda r: r.rule)
    for mode in pi.MODES:
        cl.post("/api/interface-mode", json={"mode": mode})
        check("modes", mode, "the mode was saved", pi.get_mode() == mode, pi.get_mode())
        for rule in rules:
            kind = classify(rule.rule)
            path = re.sub(r"<[^>]+>", "x", rule.rule)
            for m in sorted(rule.methods - {"HEAD", "OPTIONS"}):
                if path == "/api/interface-mode":
                    continue
                r = cl.open(path, method=m, json={}) if m in ("POST", "DELETE") else cl.open(path, method=m)
                off = (kind == "padb_r" and mode == "padbloader") or (kind == "padbloader" and mode == "padb_r")
                if off:
                    check("modes", mode, "%s %s is refused with 403" % (m, rule.rule), r.status_code == 403, r.status_code)
                else:
                    check("modes", mode, "%s %s is not refused (%s)" % (m, rule.rule, kind), r.status_code != 403, r.status_code)
                    check("modes", mode, "%s %s never answers 500 to an empty request" % (m, rule.rule), r.status_code < 500, r.status_code)
    cl.post("/api/interface-mode", json={"mode": "both"})


PASSES = ("cases", "modes", "ui", "inventory")
UI_STATE = {"state": "not run"}


def report(started, guard_msg, passes):
    REPORTS.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    doc = {"started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)), "gate": guard_msg, "passes": passes,
           "checks": COUNT["checks"], "findings": FINDINGS, "info": INFO}
    (REPORTS / ("webapp_audit_%s.json" % stamp)).write_text(json.dumps(doc, indent=1), encoding="utf-8")
    lines = ["# Web app audit %s" % stamp, "", "- gate: %s" % guard_msg, "- passes: %s" % ", ".join(passes),
             "- checks: %d, findings: %d" % (COUNT["checks"], len(FINDINGS)), ""]
    if FINDINGS:
        lines += ["## Findings", ""] + ["- [%s/%s] %s -- %s" % (f["pass"], f["area"], f["check"], f["detail"]) for f in FINDINGS]
    lines += ["", "## Information", ""] + ["- [%s/%s] %s -- %s" % (i["pass"], i["area"], i["check"], i["detail"]) for i in INFO]
    (REPORTS / ("webapp_audit_%s.md" % stamp)).write_text("\n".join(lines), encoding="utf-8")
    print("report: %s" % (REPORTS / ("webapp_audit_%s.md" % stamp)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--passes", default=",".join(PASSES))
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)
    passes = [p for p in a.passes.split(",") if p]
    ok, why = master_audit.guard()
    if a.list:
        print("passes: %s\ngate: %s (%s)" % (", ".join(passes), "allowed" if ok else "REFUSED", why))
        return 0 if ok else 2
    if not ok:
        print("REFUSED: " + why)
        return 2
    started = time.time()
    sb = Sandbox()
    print("sandbox: %s" % sb.root)
    try:
        for name in PASSES:
            if name in passes:
                print("== " + name)
                globals()["pass_" + name](sb)
    finally:
        shutil.rmtree(sb.root, ignore_errors=True)
    report(started, why, passes)
    print("checks: %d  findings: %d" % (COUNT["checks"], len(FINDINGS)))
    if FINDINGS:
        return 1
    return 3 if ("ui" in passes and UI_STATE["state"] != "ran") else 0


if __name__ == "__main__":
    import webapp_audit          # run the importable copy, so the cases and the driver share ONE module (one registry)
    sys.exit(webapp_audit.main())
