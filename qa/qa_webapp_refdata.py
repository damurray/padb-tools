r"""qa_webapp_refdata.py -- the web app's "Reference data" panel and its API (padb_refdata): the per-user registry of real datasets the
gate and the audits compare against.

  RF-API      list / add / refuse / facts / discover / delete against a throwaway registry and Data folder: a bad entry is refused with
              a reason and saves nothing; a file that does not exist is refused; a name that is taken is replaced, not duplicated;
              facts carry what the file cannot prove; discover offers only unregistered datasets, best first; delete says 404 for an unknown
              name; the registry file on disk equals what the API says
  RF-GUARD    a cross-origin POST / DELETE is refused and changes nothing (the loopback guard covers the new routes)
  RF-UI       a REAL browser: the panel is on the page, starts "none registered" with the explanatory text, a bad name shows the error, a good
              entry appears in the table with its facts, Suggest lists candidates with their reasons, Remove deletes it; no page error

    py qa/qa_webapp_refdata.py   -> exit 1 on a failure, 3 if no browser could run (environment)
"""
from __future__ import annotations

import json
import os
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


_TMP = Path(tempfile.mkdtemp(prefix="qa_refweb_"))
os.environ["PADB_CONFIG_PATH"] = str(_TMP / "padb_config.json")
os.environ["PADB_REFDATA_PATH"] = str(_TMP / "padb_reference_data.json")
(_TMP / "padb_config.json").write_text(json.dumps({"data_dir": str(_TMP / "data")}), encoding="utf-8")
DATA = _TMP / "data"
DATA.mkdir()
import padb_config  # noqa: E402
_d = {**padb_config.load_defaults(), "data_dir": str(DATA)}
padb_config.load_defaults = lambda: dict(_d)
padb_config.save_config = lambda updates: padb_config.CONFIG_PATH
import padb_batch  # noqa: E402
padb_batch._running_batch_pids = lambda exe: []
padb_batch._process_command_lines = lambda exe: {}
padb_batch._orphaned_host_pids = lambda: []
import padb_web  # noqa: E402
padb_web.DATA_DIR = DATA
padb_web.query_task = lambda name: {}
padb_web.format_schedule_summary = lambda info: "weekly"
padb_web.discover_all_padb_tasks = lambda: set()
padb_web._refdata_dirs = lambda: [DATA]            # never the real Downloads folder
import padb_refdata  # noqa: E402


def _csv(path: Path, duts: int, temps=("Room",)):
    import pandas as pd
    rows = [{"Analysis Type": "ScatterPlot", "Group": "Serial Number: US%d  Frequency (MHz):  %d" % (d, x), "Frequency (MHz)": float(x),
             "Value (dBc)": -60.0 - d * 0.1, "Serial Number": "US%d" % d, "Test Step": t, "Upper Limit": -50.0}
            for t in temps for d in range(duts) for x in (10, 20, 30)]
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def api():
    cl = padb_web.app.test_client()
    reg = Path(os.environ["PADB_REFDATA_PATH"])
    d = cl.get("/api/refdata").get_json()
    check("RF-API-EMPTY: nothing registered reads as an empty list with the registry path and no problem",
          d["entries"] == [] and d["problem"] == "" and d["registry_path"] == str(reg), d)
    good = _csv(DATA / "good.csv", 4, ("Room", "0.0 Deg C"))
    r = cl.post("/api/refdata", json={"name": "good", "kind": "csv", "path": str(good), "family": "Test", "roles": ["audit"]})
    j = r.get_json()
    check("RF-API-ADD: a good entry is accepted and comes back with its facts and score",
          r.status_code == 200 and j["ok"] and j["facts"]["serials"] == 4 and j["score"] >= 0, j)
    check("RF-API-DISK: the registry file on disk equals what the API lists",
          [e["name"] for e in json.loads(reg.read_text(encoding="utf-8"))["datasets"]] == [e["name"] for e in cl.get("/api/refdata").get_json()["entries"]] == ["good"])
    for desc, body in (("a bad name", {"name": "../x", "kind": "csv", "path": str(good), "roles": ["audit"]}),
                       ("no roles", {"name": "x", "kind": "csv", "path": str(good), "roles": []}),
                       ("a csv for the gate", {"name": "x", "kind": "csv", "path": str(good), "roles": ["gate"]}),
                       ("a missing file", {"name": "x", "kind": "csv", "path": str(DATA / "nope.csv"), "roles": ["audit"]})):
        r = cl.post("/api/refdata", json=body)
        check("RF-API-REFUSE: %s is refused (400) with a reason" % desc, r.status_code == 400 and bool(r.get_json().get("error")), r.get_json())
    check("RF-API-REFUSE-STATE: nothing refused was saved", [e["name"] for e in cl.get("/api/refdata").get_json()["entries"]] == ["good"])
    cl.post("/api/refdata", json={"name": "good", "kind": "csv", "path": str(good), "family": "Renamed", "roles": ["audit"]})
    es = cl.get("/api/refdata").get_json()["entries"]
    check("RF-API-REPLACE: the same name replaces, never duplicates", len(es) == 1 and es[0]["family"] == "Renamed", es)
    f = cl.get("/api/refdata/facts?name=good").get_json()
    check("RF-API-FACTS: facts say 4 serials, 2 temperatures, limits, and what the set cannot prove",
          f["facts"]["serials"] == 4 and f["facts"]["temps"] == 2 and f["facts"]["has_limits"] and "limits_of_proof" in f["facts"], f)
    check("RF-API-FACTS-404: facts of an unknown name is 404", cl.get("/api/refdata/facts?name=zzz").status_code == 404)
    (DATA / "Alpha_v2_job.json").write_text(json.dumps({"csv_path": "good.csv", "views": ["scatter"]}), encoding="utf-8")
    one = _csv(DATA / "one.csv", 1)
    (DATA / "Beta_v2_job.json").write_text(json.dumps({"csv_path": "one.csv", "views": ["scatter"]}), encoding="utf-8")
    c = cl.get("/api/refdata/discover").get_json()["candidates"]
    names = [x["name"] for x in c]
    check("RF-API-DISCOVER: unregistered jobs are offered, the better-exercising one (4 DUTs, 2 temperatures) first",
          names[:2] == ["Alpha", "Beta"] and c[0]["score"] > c[1]["score"], [(x["name"], x["score"]) for x in c])
    r = cl.post("/api/refdata", json={"name": "alpha", "kind": "job", "path": "Alpha_v2_job.json", "roles": ["gate", "audit"]})
    check("RF-API-JOB: a job by bare file name is accepted (looked up in the Data folder)", r.status_code == 200, r.get_json())
    check("RF-API-DISCOVER-SKIP: a registered job is no longer offered",
          "Alpha" not in [x["name"] for x in cl.get("/api/refdata/discover").get_json()["candidates"]])
    r = cl.delete("/api/refdata/alpha")
    check("RF-API-DELETE: delete removes it", r.status_code == 200 and "alpha" not in [e["name"] for e in cl.get("/api/refdata").get_json()["entries"]])
    check("RF-API-DELETE-404: deleting an unknown name is 404", cl.delete("/api/refdata/alpha").status_code == 404)
    before = reg.read_text(encoding="utf-8")
    h = {"Origin": "http://evil.example", "Host": "127.0.0.1:5000"}
    r1 = cl.post("/api/refdata", json={"name": "evil", "kind": "csv", "path": str(good), "roles": ["audit"]}, headers=h)
    r2 = cl.delete("/api/refdata/good", headers=h)
    check("RF-GUARD: a cross-origin POST and DELETE are refused and change nothing",
          r1.status_code in (400, 403) and r2.status_code in (400, 403) and reg.read_text(encoding="utf-8") == before, (r1.status_code, r2.status_code))
    reg.unlink()


def ui():
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        print("qa_webapp_refdata: no Playwright (%s) -- browser tier skipped (environment, not a gap)" % exc)
        return 3
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, padb_web.app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    csv = _csv(DATA / "ui.csv", 3, ("Room", "0.0 Deg C"))
    (DATA / "Gamma_v2_job.json").write_text(json.dumps({"csv_path": "ui.csv", "views": ["scatter"]}), encoding="utf-8")
    rc = 0
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            pg = b.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto("http://127.0.0.1:%d/" % port, timeout=60000)
            pg.wait_for_selector("#refdataPanel", state="attached", timeout=30000)
            pg.evaluate("document.getElementById('refdataPanel').open = true")
            pg.wait_for_timeout(800)
            check("RF-UI-PANEL: the panel is on the page and starts 'none registered' with its explanatory text",
                  "none registered" in pg.inner_text("#refSummary") and pg.is_visible("#refNone"), pg.inner_text("#refSummary"))
            pg.fill("#refName", "../bad"); pg.fill("#refPath", str(csv)); pg.select_option("#refKind", "csv")
            pg.click("#refAdd"); pg.wait_for_timeout(600)
            check("RF-UI-ERROR: a bad name shows the server's reason and registers nothing",
                  "name must be" in pg.inner_text("#refMsg") and not pg.is_visible("#refTable"), pg.inner_text("#refMsg"))
            pg.fill("#refName", "ui"); pg.fill("#refFamily", "UI test")
            pg.uncheck("#refGate")
            pg.click("#refAdd"); pg.wait_for_selector("#refBody tr", timeout=20000)
            pg.wait_for_function("document.querySelector('.reffacts') && !/checking/.test(document.querySelector('.reffacts').textContent)", timeout=20000)
            txt = pg.inner_text("#refBody")
            check("RF-UI-ADD: the entry appears with its facts (rows, serials, temperatures)", "ui" in txt and "3 serials" in txt and "2 temps" in txt, txt)
            check("RF-UI-SUMMARY: the summary counts it", "1 registered" in pg.inner_text("#refSummary"), pg.inner_text("#refSummary"))
            pg.click("#refSuggest"); pg.wait_for_selector("#refSuggestions table", timeout=30000)
            st = pg.inner_text("#refSuggestions")
            check("RF-UI-SUGGEST: Suggest lists the unregistered candidate with a score and reasons", "Gamma" in st and "temperatures" in st, st[:300])
            pg.click("#refSuggestions tr:has-text(\"Gamma\") .refuse")
            check("RF-UI-USE: Use fills the form from the candidate", pg.input_value("#refName") == "Gamma" and pg.input_value("#refKind") == "job"
                  and pg.input_value("#refPath") == "Gamma_v2_job.json")
            pg.click("#refBody .refdel"); pg.wait_for_function("!document.querySelector('#refBody tr')", timeout=20000)
            check("RF-UI-REMOVE: Remove deletes it and the panel returns to 'none registered'",
                  "none registered" in pg.inner_text("#refSummary") and padb_refdata.load()[0] == [], pg.inner_text("#refSummary"))
            check("RF-UI-NOERR: no page error through all of that", not errs, errs[:2])
            b.close()
    except Exception as exc:  # noqa: BLE001
        check("RF-UI-RUN: the browser tier ran", False, exc)
    finally:
        srv.shutdown()
    return rc


def main():
    api()
    rc = ui()
    print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
    sys.exit(1 if FAIL else rc)


if __name__ == "__main__":
    main()
