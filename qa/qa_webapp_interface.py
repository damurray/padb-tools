r"""qa_webapp_interface.py -- the web app's interface mode (padb_interface): PADB-R.exe only, padbloader only, or both.

  IM-UNIT    the mode logic: default "both", the environment override, an unknown saved value is "both", a bad name is refused; the route table
             refuses a data source's operations only in the OTHER single-source mode, never in "both", never a shared operation, and a prefix
             never over-matches (generate-job is not generate-parquet-jobs)
  IM-API     GET / POST /api/interface-mode: saved to padb_config.json with every other key kept, a bad mode is 400 and saves nothing, the
             environment override is reported; a cross-origin POST is refused and changes nothing
  IM-SERVER  every operation of the OFF source answers 403 with the reason (a hidden button is not a guard), in both single-source modes; the
             ON source and the shared operations never do; an extraction job cannot be queued in padbloader-only mode
  IM-PAGE    the page carries the mode; "both" is byte-identical to the page before this feature (apart from the selector itself); the single
             modes change the text and file filter; every data-source tag in the template names a real source; the tagged blocks are the ones
             the table says
  IM-UI      a REAL browser in each mode: what is off is not visible, what is on is, the Kind filter has no "Run jobs" in padbloader-only mode,
             changing the selector saves and reloads into the new mode; no page error

    py qa/qa_webapp_interface.py   -> exit 1 on a failure, 3 if no browser could run (environment)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "webapp"))
PASS = FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS ", desc)
    else:
        FAIL += 1
        print("  FAIL ", desc, ("-- " + str(detail))[:600] if detail else "")


_TMP = Path(tempfile.mkdtemp(prefix="qa_iface_"))
CFG = _TMP / "padb_config.json"
os.environ["PADB_CONFIG_PATH"] = str(CFG)
os.environ["PADB_REFDATA_PATH"] = str(_TMP / "padb_reference_data.json")
os.environ.pop("PADB_INTERFACE_MODE", None)
DATA = _TMP / "data"
DATA.mkdir()
CFG.write_text(json.dumps({"data_dir": str(DATA), "keep_me": 7}), encoding="utf-8")
import padb_config  # noqa: E402
_d = {**padb_config.load_defaults(), "data_dir": str(DATA)}
padb_config.load_defaults = lambda: dict(_d)
import padb_batch  # noqa: E402
padb_batch._running_batch_pids = lambda exe: []
padb_batch._process_command_lines = lambda exe: {}
padb_batch._orphaned_host_pids = lambda: []
import padb_interface as pi  # noqa: E402
import padb_web  # noqa: E402
padb_web.DATA_DIR = DATA
padb_web.query_task = lambda name: {}
padb_web.format_schedule_summary = lambda info: "weekly"
padb_web.discover_all_padb_tasks = lambda: set()
# a loader route (POST /api/watcher/run-once) would start a REAL padb_watch --padbloader --once on the user's real export folder and analyse
# every file in it: the suite's run time then depends on the user's data and the processes outlive the suite. Record, never launch.
LAUNCHED = []
padb_web._launch_detached = lambda cmd, cwd: LAUNCHED.append([str(x) for x in cmd])

PADB_R_OPS = [("POST", "/api/upload-pod"), ("POST", "/api/convert-pod"), ("POST", "/api/convert-job"), ("POST", "/api/generate-job"),
              ("POST", "/api/schedule"), ("POST", "/api/unschedule"), ("GET", "/api/orphaned-padb"), ("POST", "/api/orphaned-padb/kill"),
              ("GET", "/api/sites"), ("GET", "/api/compare-csvs"), ("POST", "/api/compare-preview"), ("POST", "/api/compare-create")]
LOADER_OPS = [("POST", "/api/upload-parquet"), ("POST", "/api/generate-parquet-jobs"), ("GET", "/api/generate-task/x"),
              ("GET", "/api/watcher"), ("POST", "/api/watcher/run-once"), ("GET", "/api/padbloader-files"), ("GET", "/api/memory-budget"),
              ("POST", "/api/memory-budget"), ("GET", "/api/job-setup"), ("POST", "/api/job-setup")]
SHARED_OPS = [("GET", "/api/jobs"), ("POST", "/api/execute-job"), ("GET", "/api/refdata"), ("GET", "/api/job-lists"), ("GET", "/api/chain"),
              ("POST", "/api/generate-pdf"), ("GET", "/api/config"), ("GET", "/api/job-file"), ("POST", "/api/assess-create"),
              ("GET", "/api/interface-mode")]


def unit():
    check("IM-UNIT default is both", pi.get_mode() == "both")
    CFG.write_text(json.dumps({"data_dir": str(DATA), "interface_mode": "padb_r"}), encoding="utf-8")
    check("IM-UNIT a saved mode is read", pi.get_mode() == "padb_r")
    os.environ[pi.ENV] = "padbloader"
    check("IM-UNIT the environment overrides the saved mode", pi.get_mode() == "padbloader")
    os.environ[pi.ENV] = "nonsense"
    check("IM-UNIT a bad environment value is ignored", pi.get_mode() == "padb_r")
    os.environ.pop(pi.ENV)
    CFG.write_text(json.dumps({"data_dir": str(DATA), "interface_mode": "garbage"}), encoding="utf-8")
    check("IM-UNIT an unknown saved value means both", pi.get_mode() == "both")
    try:
        pi.set_mode("everything")
        bad = False
    except ValueError:
        bad = True
    check("IM-UNIT set_mode refuses a name that is not a mode", bad)
    check("IM-UNIT names are forgiving of case, spaces and dashes", pi.normalise("PADB-R") == "padb_r" and pi.normalise(" Padbloader ") == "padbloader"
          and pi.normalise("PADB R") == "padb_r")
    for _m, _ops in (("padb_r", PADB_R_OPS), ("padbloader", LOADER_OPS)):
        pass
    check("IM-UNIT both refuses nothing", not [p for _m, p in PADB_R_OPS + LOADER_OPS + SHARED_OPS if pi.refused(p, "both")])
    check("IM-UNIT padb_r refuses every padbloader operation and no PADB-R one",
          all(pi.refused(p, "padb_r") for _m, p in LOADER_OPS) and not [p for _m, p in PADB_R_OPS if pi.refused(p, "padb_r")])
    check("IM-UNIT padbloader refuses every PADB-R operation and no padbloader one",
          all(pi.refused(p, "padbloader") for _m, p in PADB_R_OPS) and not [p for _m, p in LOADER_OPS if pi.refused(p, "padbloader")])
    check("IM-UNIT no shared operation is refused in any mode", not [p for _m, p in SHARED_OPS for m in pi.MODES if pi.refused(p, m)])
    check("IM-UNIT a prefix does not over-match (generate-job vs generate-parquet-jobs; schedule vs schedules)",
          pi.source_of("/api/generate-job") == "padb_r" and pi.source_of("/api/generate-parquet-jobs") == "padbloader"
          and pi.source_of("/api/schedules") is None and pi.source_of("/api/sitesX") is None)
    import padb_settings as ps
    real, calls = os.replace, []

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("locked")
        return real(a, b)
    src, dst = _TMP / "r_src.txt", _TMP / "r_dst.txt"
    src.write_text("x", encoding="utf-8")
    os.replace = flaky
    try:
        ps.replace_file(src, dst, tries=5, delay=0.001)
        ok_retry = dst.exists() and len(calls) == 3
        os.replace = lambda a, b: (_ for _ in ()).throw(PermissionError("always"))
        try:
            ps.replace_file(src, dst, tries=3, delay=0.001)
            raised = False
        except PermissionError:
            raised = True
    finally:
        os.replace = real
    check("IM-UNIT a save retries a transient Windows file lock, and still raises when the lock never clears", ok_retry and raised, (ok_retry, raised))
    check("IM-UNIT the reason names the switched-off source and the way back",
          "PADB-R.exe is switched off" in (pi.refused("/api/upload-pod", "padbloader") or "")
          and "interface mode" in (pi.refused("/api/upload-pod", "padbloader") or ""))


def api_and_server():
    cl = padb_web.app.test_client()
    CFG.write_text(json.dumps({"data_dir": str(DATA), "keep_me": 7}), encoding="utf-8")
    r = cl.get("/api/interface-mode").get_json()
    check("IM-API GET reports both by default with the three modes", r["mode"] == "both" and r["modes"] == list(pi.MODES) and not r["from_env"], r)
    r = cl.post("/api/interface-mode", json={"mode": "padbloader"})
    saved = json.loads(CFG.read_text(encoding="utf-8"))
    check("IM-API POST saves the mode and keeps every other key", r.status_code == 200 and saved.get("interface_mode") == "padbloader"
          and saved.get("keep_me") == 7 and saved.get("data_dir") == str(DATA), (r.status_code, saved))
    before = CFG.read_text(encoding="utf-8")
    r = cl.post("/api/interface-mode", json={"mode": "everything"})
    check("IM-API a bad mode is 400 and saves nothing", r.status_code == 400 and "error" in r.get_json() and CFG.read_text(encoding="utf-8") == before)
    r = cl.post("/api/interface-mode", json={"mode": "padb_r"}, headers={"Origin": "http://evil.example"})
    check("IM-API a cross-origin POST is refused and changes nothing", r.status_code in (400, 403) and CFG.read_text(encoding="utf-8") == before, r.status_code)
    os.environ[pi.ENV] = "both"
    r = cl.get("/api/interface-mode").get_json()
    note = cl.post("/api/interface-mode", json={"mode": "padb_r"}).get_json().get("note", "")
    check("IM-API the environment override is reported, with a note on save", r["from_env"] and r["mode"] == "both" and "PADB_INTERFACE_MODE" in note, (r, note))
    os.environ.pop(pi.ENV)

    def call(m, p):
        return cl.open(p, method=m, json={}) if m == "POST" else cl.open(p, method=m)

    for mode, off, on in (("padb_r", LOADER_OPS, PADB_R_OPS), ("padbloader", PADB_R_OPS, LOADER_OPS)):
        cl.post("/api/interface-mode", json={"mode": mode})
        bad = [(m, p, call(m, p).status_code) for m, p in off if call(m, p).status_code != 403]
        check("IM-SERVER %s: every operation of the OFF source answers 403" % mode, not bad, bad)
        r = call(*off[0])
        check("IM-SERVER %s: the refusal says why and which mode" % mode, "switched off" in r.get_json().get("error", "") and r.get_json().get("interface_mode") == mode)
        cheap = [(m, p) for m, p in on if "orphaned-padb" not in p and "kill" not in p]
        live = [(m, p, call(m, p).status_code) for m, p in cheap if call(m, p).status_code == 403]
        check("IM-SERVER %s: the ON source is never refused by the mode" % mode, not live, live)
        sh = [(m, p) for m, p in SHARED_OPS if call(m, p).status_code == 403]
        check("IM-SERVER %s: shared operations are never refused" % mode, not sh, sh)
    check("IM-SERVER no real process is started: the loader routes only reached the (stubbed) launcher",
          bool(LAUNCHED) and all(c[0] == sys.executable for c in LAUNCHED) and padb_web._launch_detached.__name__ == "<lambda>", LAUNCHED[:2])
    cl.post("/api/interface-mode", json={"mode": "padbloader"})
    runj = DATA / "pod_run_job.json"
    runj.write_text(json.dumps({"pod": "x.pod", "results_dir": "r", "analytics": []}), encoding="utf-8")
    plotj = DATA / "plot_v2_job.json"
    plotj.write_text(json.dumps({"csv_path": "nofile.csv", "results_dir": "r2"}), encoding="utf-8")
    r = cl.post("/api/execute-job", json={"paths": [str(runj)]})
    check("IM-SERVER padbloader: an extraction (Run) job cannot be queued", r.status_code == 403 and "pod_run_job.json" in r.get_json().get("error", ""),
          (r.status_code, r.get_json()))
    r = cl.post("/api/execute-job", json={"paths": [str(runj)], "dry_run": True})
    check("IM-SERVER padbloader: a dry run of it only prints the command and stays allowed", r.status_code == 200, (r.status_code, r.get_json()))
    cl.post("/api/interface-mode", json={"mode": "padb_r"})
    r = cl.post("/api/execute-job", json={"paths": [str(runj)], "dry_run": True})
    check("IM-SERVER padb_r: a Run job is not refused by the mode", r.status_code != 403, (r.status_code, r.get_json()))
    cl.post("/api/interface-mode", json={"mode": "both"})


def _page(cl):
    return cl.get("/").get_data(as_text=True)


def page():
    cl = padb_web.app.test_client()
    tpl = (HERE / "webapp" / "templates" / "index.html").read_text(encoding="utf-8")
    css = (HERE / "webapp" / "static" / "style.css").read_text(encoding="utf-8")
    cl.post("/api/interface-mode", json={"mode": "both"})
    both = _page(cl)
    check("IM-PAGE both: the body carries the mode and the original wording is intact",
          'data-mode="both"' in both and "Drop a .pod file (or a padbloader .parquet)" in both and 'accept=".pod,.parquet"' in both
          and "drop a pod or a parquet, generate jobs, run them." in both)
    try:
        old = subprocess.run(["git", "show", "58ba496:webapp/templates/index.html"], cwd=str(HERE), capture_output=True, text=True, timeout=60, encoding="utf-8")
        old_tpl = old.stdout if old.returncode == 0 and old.stdout else None
    except Exception:  # noqa: BLE001
        old_tpl = None
    if old_tpl:
        with padb_web.app.test_request_context("/"):
            from flask import render_template_string
            ref = render_template_string(old_tpl)
        norm = re.sub(r'\n  <div id="interfaceModeRow".*?</div>\n', "\n", both, flags=re.S).replace(' data-mode="both"', "", 1)
        norm = norm.replace(' data-source="padb_r"', "").replace(' data-source="padbloader"', "")
        # the one wording change made on request (2026-12-29): panel 3a is named for what it takes, PADB-R CSVs
        norm = norm.replace("3a. Compare sites (two extracted PADB-R CSVs)", "3a. Compare sites (two extracted files)")
        check("IM-PAGE both is byte-identical to the page before this feature (selector, mode attribute and source tags aside)", norm == ref,
              "first difference near: %r" % next(((a[max(0, i - 40):i + 60]) for i, (a, b) in enumerate(zip([norm] * len(norm), ref)) if norm[i] != ref[i]), "length"))
    else:
        print("  note: git history not available -- byte-identity check against the previous page skipped")
    cl.post("/api/interface-mode", json={"mode": "padb_r"})
    pr = _page(cl)
    check("IM-PAGE padb_r: pod wording and file filter only, the selector shows it",
          'data-mode="padb_r"' in pr and "Drop a .pod file</h2>" in pr and 'accept=".pod"' in pr and "padbloader .parquet" not in pr.split("<main>")[1].split("</h2>")[0]
          and re.search(r'<option value="padb_r" selected>', pr) is not None)
    cl.post("/api/interface-mode", json={"mode": "padbloader"})
    pl = _page(cl)
    check("IM-PAGE padbloader: parquet wording and file filter only, no Schedule / Convert site in the more-actions line",
          'data-mode="padbloader"' in pl and "Drop a padbloader .parquet</h2>" in pl and 'accept=".parquet"' in pl and "Schedule, Convert site" not in pl
          and re.search(r'<option value="padbloader" selected>', pl) is not None)
    cl.post("/api/interface-mode", json={"mode": "both"})
    srcs = set(re.findall(r'data-source="([^"]*)"', tpl))
    check("IM-PAGE every data-source tag in the template names a real source", srcs == {"padb_r", "padbloader"}, srcs)
    must = {"padbloader": ["parquetPathRow", "padbloaderPicker", "watcherPanel", "memoryPanel"],
            "padb_r": ["padbMissingNote", "selectAllRunnableBtn", "convertPodLog", "cleanupPadbBtn", "scheduleSelectedBtn", "convertSelectedBtn"]}
    for src, ids in must.items():
        for i in ids:
            m = re.search(r'<(?:div|details|button|pre|p)\b[^>]*\bid="%s"[^>]*>' % i, tpl)
            tag_here = bool(m and 'data-source="%s"' % src in m.group(0))
            if not tag_here and src == "padb_r" and i in ("cleanupPadbBtn", "scheduleSelectedBtn", "convertSelectedBtn"):
                # these buttons sit in a toolbar that carries the tag
                pos = m.start() if m else -1
                before = tpl[:pos]
                tb = before.rfind('<div class="toolbar"')
                tag_here = tb >= 0 and 'data-source="padb_r"' in before[tb:tb + 60]
            check("IM-PAGE %s is tagged for %s" % (i, src), tag_here)
    check("IM-PAGE the style sheet hides the other source's tags (and 'both' matches nothing)",
          'body[data-mode="padb_r"] [data-source="padbloader"]' in css and 'body[data-mode="padbloader"] [data-source="padb_r"]' in css
          and 'data-mode="both"' not in css)


def ui():
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        print("qa_webapp_interface: no Playwright (%s) -- browser tier skipped (environment, not a gap)" % exc)
        return 3
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, padb_web.app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/" % port
    cl = padb_web.app.test_client()
    OFF_FOR = {"padb_r": ["#parquetPathRow", "#watcherPanel", "#memoryPanel"],
               "padbloader": ["#cleanupPadbBtn", "#scheduleSelectedBtn", "#convertSelectedBtn", "#selectAllRunnableBtn", "#compare-section"]}
    ON_FOR = {"padb_r": ["#dropzone", "#cleanupPadbBtn", "#scheduleSelectedBtn", "#selectAllRunnableBtn", "#compare-section"],
              "padbloader": ["#dropzone", "#parquetPathRow", "#watcherPanel", "#memoryPanel"],
              "both": ["#dropzone", "#parquetPathRow", "#watcherPanel", "#memoryPanel", "#cleanupPadbBtn", "#selectAllRunnableBtn", "#compare-section"]}
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            pg = b.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            for mode in ("both", "padb_r", "padbloader"):
                cl.post("/api/interface-mode", json={"mode": mode})
                pg.goto(url, timeout=60000)
                pg.wait_for_selector("#jobsTable", state="attached", timeout=30000)
                pg.wait_for_timeout(500)
                if mode == "padbloader":
                    pg.evaluate("document.getElementById('optionalActions').open = true")
                if mode == "padb_r":
                    pg.evaluate("document.getElementById('optionalActions').open = true")
                if mode == "both":
                    pg.evaluate("document.getElementById('optionalActions').open = true")
                    pg.evaluate("for (const id of ['watcherPanel','memoryPanel']) document.getElementById(id).open = true")
                bad_on = [s for s in ON_FOR[mode] if not pg.is_visible(s)]
                check("IM-UI %s: what the mode uses is visible" % mode, not bad_on, bad_on)
                bad_off = [s for s in OFF_FOR.get(mode, []) if pg.is_visible(s)]
                check("IM-UI %s: what the mode does not use is not visible" % mode, not bad_off, bad_off)
                kinds = pg.eval_on_selector_all("#kindFilter option", "els => els.map(e => e.value)")
                check("IM-UI %s: the Kind filter %s Run jobs" % (mode, "has no" if mode == "padbloader" else "offers"),
                      ("run" not in kinds) == (mode == "padbloader"), kinds)
                sel = pg.input_value("#interfaceMode")
                check("IM-UI %s: the selector shows the mode in force" % mode, sel == mode, sel)
            cl.post("/api/interface-mode", json={"mode": "both"})
            pg.goto(url, timeout=60000)
            pg.wait_for_selector("#interfaceMode", timeout=30000)
            pg.select_option("#interfaceMode", "padbloader")
            pg.wait_for_function("document.body.dataset.mode === 'padbloader'", timeout=20000)
            check("IM-UI changing the selector saves it and reloads into the new mode",
                  pi.get_mode() == "padbloader" and not pg.is_visible("#cleanupPadbBtn") and pg.is_visible("#watcherPanel"), pi.get_mode())
            check("IM-UI no page error through all of that", not errs, errs[:2])
            b.close()
    except Exception as exc:  # noqa: BLE001
        check("IM-UI the browser tier ran", False, exc)
    finally:
        srv.shutdown()
        padb_web.app.test_client().post("/api/interface-mode", json={"mode": "both"})
    return 0


def main():
    unit()
    api_and_server()
    page()
    rc = ui()
    print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
    sys.exit(1 if FAIL else rc)


if __name__ == "__main__":
    main()
