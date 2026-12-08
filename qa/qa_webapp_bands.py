r"""qa_webapp_bands.py -- editing a plot job's NAMED BANDS from the web app (Bands button -> /api/job-bands).

The band file (padb_viewer_bands.json / bands.json) lives in the job's results folder; the HTML pages read it when they are
built, the parquet viewer reads it live.  The web app reads and writes that same file.

  WB-GET     GET: the file's bands / unit / path, 'exists' false and the default path when there is none, the jobs that
             share the results folder, refusal of a run job, a job outside the Data folder, a results folder outside it
  WB-SAVE    POST: validated bands are written (sorted), the unit kept, other keys kept, _auto_generated dropped, a timestamped
             backup of the old file made, the write atomic (no .part left), a first save creates the file
  WB-REJECT  every invalid band list is refused with 400 and the file is untouched (empty / duplicate / lo>=hi / non-number /
             too many / not a list); a condition-axis file is refused
  WB-GUARD   409 while the job is queued or running, file untouched
  WB-SAME    the validator equals the parquet viewer's own _validate_bands on a table of cases
  WB-BUILD   a saved edit is what the build reads: padb_bands.find_or_create_bands returns the edited bands
  WB-UI      real browser: the Bands button shows only on a selected PLOT job, the modal lists the bands, an edit + Save
             writes the file, an invalid edit shows the error and writes nothing, Rebuild appears after a save
  TEETH      validation bypassed -> WB-REJECT fails; the active-job guard removed -> WB-GUARD fails

    py qa/qa_webapp_bands.py        -> exit 1 on a failure, 3 if the browser tier could not run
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


_TMP = Path(tempfile.mkdtemp(prefix="qa_webapp_bands_"))
import padb_config  # noqa: E402
_d = {**padb_config.load_defaults(), "data_dir": str(_TMP)}
padb_config.load_defaults = lambda: dict(_d)
padb_config.save_config = lambda updates: padb_config.CONFIG_PATH
import padb_batch  # noqa: E402
padb_batch._running_batch_pids = lambda exe: []
padb_batch._process_command_lines = lambda exe: {}
padb_batch._orphaned_host_pids = lambda: []
import padb_web  # noqa: E402
import padb_bands  # noqa: E402

padb_web.DATA_DIR = _TMP
padb_web.query_task = lambda name: {}
padb_web.format_schedule_summary = lambda info: ""
padb_web.discover_all_padb_tasks = lambda: set()
client = padb_web.app.test_client()

BANDS = [{"name": "Low", "lo": 8.0, "hi": 375.0}, {"name": "Mid", "lo": 375.0, "hi": 3200.0}]


def write_job(name, cfg):
    p = _TMP / name
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return str(p)


def post(path, bands, **kw):
    r = client.post("/api/job-bands", json={"path": path, "bands": bands, **kw})
    return r.status_code, (r.get_json() or {})


def build_fixture():
    (_TMP / "A_v2_results").mkdir()
    (_TMP / "A_v2_results" / "padb_viewer_bands.json").write_text(json.dumps(
        {"_comment": "keep me", "_auto_generated": True, "unit": "MHz", "bands": [{"name": "Band 1 (x)", "lo": 1.0, "hi": 2.0}]}), encoding="utf-8")
    pa = write_job("A_v2_job.json", {"csv_path": "a.csv", "results_dir": "A_v2_results", "x_unit": "MHz"})
    pb = write_job("B_v2_job.json", {"csv_path": "b.csv", "results_dir": "A_v2_results"})            # shares A's folder
    pn = write_job("N_v2_job.json", {"csv_path": "n.csv", "results_dir": "N_v2_results", "x_unit": "GHz"})   # no band file yet
    pr = write_job("R_run_job.json", {"pod": "r.pod", "results_dir": "R_results"})
    po = write_job("O_v2_job.json", {"csv_path": "o.csv", "results_dir": str(Path(tempfile.gettempdir()) / "qa_wb_outside")})
    (_TMP / "X_v2_results").mkdir()
    (_TMP / "X_v2_results" / "bands.json").write_text(json.dumps({"axis": "Center Frequency", "unit": "Hz", "bands": [{"name": "c", "lo": 1, "hi": 2}]}), encoding="utf-8")
    px = write_job("X_v2_job.json", {"csv_path": "x.csv", "results_dir": "X_v2_results"})
    return pa, pb, pn, pr, po, px


def api_tests(pa, pb, pn, pr, po, px):
    r = client.get("/api/job-bands", query_string={"path": pa})
    j = r.get_json()
    check("WB-GET: bands, unit, file and sharing jobs of a job with a band file",
          r.status_code == 200 and j["exists"] and j["unit"] == "MHz" and j["bands"][0]["name"] == "Band 1 (x)"
          and j["shared_with"] == ["B_v2_job.json"] and j["file"].endswith("padb_viewer_bands.json"), j)
    j = client.get("/api/job-bands", query_string={"path": pn}).get_json()
    check("WB-GET: no band file yet -> exists false, default path, the job's x_unit",
          j["exists"] is False and j["bands"] == [] and j["unit"] == "GHz" and j["file"].endswith("padb_viewer_bands.json"), j)
    check("WB-GET: a run job is refused", client.get("/api/job-bands", query_string={"path": pr}).status_code == 400)
    check("WB-GET: a job whose results folder is outside the Data folder is refused",
          client.get("/api/job-bands", query_string={"path": po}).status_code == 400)
    check("WB-GET: a path outside the Data folder is refused",
          client.get("/api/job-bands", query_string={"path": str(HERE / "padb_bands.py")}).status_code == 400)

    f = _TMP / "A_v2_results" / "padb_viewer_bands.json"
    code, j = post(pa, [BANDS[1], BANDS[0]])
    doc = json.loads(f.read_text(encoding="utf-8"))
    baks = sorted(p.name for p in f.parent.glob("padb_viewer_bands.json.bak_*"))
    check("WB-SAVE: bands written sorted by lower edge, unit and other keys kept, _auto_generated dropped",
          code == 200 and [b["name"] for b in doc["bands"]] == ["Low", "Mid"] and doc["unit"] == "MHz"
          and doc.get("_comment") == "keep me" and "_auto_generated" not in doc, (code, doc))
    check("WB-SAVE: a timestamped backup of the old file was made and no .part is left", len(baks) == 1 and not list(f.parent.glob("*.part")), baks)
    check("WB-SAVE: the reply names the jobs sharing the folder", j.get("shared_with") == ["B_v2_job.json"], j)
    code, j = post(pn, [{"name": "Only", "lo": 1, "hi": 4}])
    nf = _TMP / "N_v2_results" / "padb_viewer_bands.json"
    check("WB-SAVE: a first save creates the folder and file, in the job's unit",
          code == 200 and nf.exists() and json.loads(nf.read_text())["unit"] == "GHz" and j["backup"] is None, (code, j))
    # WB-BUILD
    got, path, created = padb_bands.find_or_create_bands([10.0, 5000.0], "MHz", [_TMP / "A_v2_results"], allow_create=False)
    check("WB-BUILD: the build reads the edited bands", [b["name"] for b in got] == ["Low", "Mid"] and not created, got)

    before = f.read_text(encoding="utf-8")
    bad = {"not a list": "x", "empty name": [{"name": " ", "lo": 1, "hi": 2}], "duplicate": [BANDS[0], dict(BANDS[0])],
           "lo>=hi": [{"name": "z", "lo": 5, "hi": 5}], "non-number": [{"name": "z", "lo": "a", "hi": 2}],
           "missing hi": [{"name": "z", "lo": 1}], "too many": [{"name": "b%d" % i, "lo": i, "hi": i + 1} for i in range(65)],
           "infinite": [{"name": "z", "lo": 0, "hi": float("inf")}], "name > 60": [{"name": "n" * 61, "lo": 1, "hi": 2}]}
    res = {k: post(pa, v)[0] for k, v in bad.items() if k != "infinite"}
    # json cannot carry inf through jsonify; send it as text the way a browser would (null) -> a number error as well
    res["infinite"] = post(pa, [{"name": "z", "lo": 0, "hi": None}])[0]
    check("WB-REJECT: every invalid band list is refused with 400", all(c == 400 for c in res.values()), res)
    check("WB-REJECT: the file is untouched by the refusals", f.read_text(encoding="utf-8") == before)
    code, j = post(px, BANDS)
    check("WB-REJECT: a condition-axis band file is refused", code == 400 and "condition" in j.get("error", ""), (code, j))

    with padb_web._jobs_lock:
        padb_web._jobs["wb1"] = {"status": "running", "path": pa, "name": "A", "log": [], "started": 1.0}
    code, j = post(pa, [BANDS[0]])
    check("WB-GUARD: 409 while the job is running, file untouched", code == 409 and f.read_text(encoding="utf-8") == before, (code, j))
    with padb_web._jobs_lock:
        padb_web._jobs.pop("wb1")


def same_as_viewer():
    try:
        import padb_viewer
    except Exception as exc:  # noqa: BLE001
        print("  SKIP WB-SAME (viewer import: %s)" % exc)
        return
    cases = [BANDS, [], "x", [{"name": "", "lo": 1, "hi": 2}], [BANDS[0], BANDS[0]], [{"name": "a", "lo": 3, "hi": 3}],
             [{"name": "a", "lo": "q", "hi": 3}], [{"name": "a", "lo": 1}], [{"name": "n" * 61, "lo": 1, "hi": 2}],
             [{"name": "b%d" % i, "lo": i, "hi": i + 1} for i in range(65)], [{"name": "b%d" % i, "lo": i, "hi": i + 1} for i in range(64)],
             [{"name": "z", "lo": 9, "hi": 10}, {"name": "y", "lo": 1, "hi": 2}], [1, 2]]
    same = all(padb_bands.validate_bands(c) == padb_viewer._validate_bands(c) for c in cases)
    check("WB-SAME: the validator equals the parquet viewer's _validate_bands on %d cases" % len(cases), same)


def ui_tests(pa, pn, pr):
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = pw.chromium.launch()
    except Exception as exc:  # noqa: BLE001
        print("\n  SKIP (browser tier): %s" % exc)
        return False
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, padb_web.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        page = br.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto("http://127.0.0.1:%d/" % srv.server_port)
        page.wait_for_selector("#jobsTable tbody tr")
        row = lambda n: page.locator("#jobsTable tbody tr", has=page.locator("td", has_text=n)).first
        ra, rr = row("A_v2_job.json"), row("R_run_job.json")
        check("WB-UI: no Bands button before a row is selected", not ra.locator(".bands-job-btn").is_visible())
        ra.locator('input[type="checkbox"]').check()
        rr.locator('input[type="checkbox"]').check()
        check("WB-UI: the Bands button shows on a selected plot job", ra.locator(".bands-job-btn").is_visible())
        check("WB-UI: a run job has no Bands button", rr.locator(".bands-job-btn").count() == 0)
        ra.locator(".bands-job-btn").click()
        page.wait_for_selector("#jobBandsModal", state="visible")
        names = page.locator("#jobBandsRows .jb-name").evaluate_all("els => els.map(e => e.value)")
        check("WB-UI: the modal lists the job's bands", names == ["Low", "Mid"], names)
        page.locator("#jobBandsRows .jb-name").first.fill("Edited low")
        page.locator("#jobBandsSave").click()
        page.wait_for_selector("#jobBandsRebuild", state="visible")
        f = _TMP / "A_v2_results" / "padb_viewer_bands.json"
        check("WB-UI: an edit + Save writes the file and Rebuild plots now appears",
              [b["name"] for b in json.loads(f.read_text())["bands"]] == ["Edited low", "Mid"])
        before = f.read_text()
        page.locator("#jobBandsAdd").click()
        page.locator("#jobBandsSave").click()
        page.wait_for_function("document.getElementById('jobBandsErr').textContent.length > 0")
        check("WB-UI: an invalid edit shows the error and writes nothing", f.read_text() == before and "name" in page.locator("#jobBandsErr").inner_text())
        # the parquet panel: non-measurements are listed but NOT ticked
        page.evaluate("""() => showParquetAnalytics({kind: 'padbloader', parquet_path: 'x.parquet', parquet_name: 'x.parquet', analytics: [
            {algorithm: 'EVM (dB)', rows: 5, units: 'dB', has_limits: true, x_col: 'c_f', n_x: 40, wide: false, n_steps: 1, kind: 'measurement', note: ''},
            {algorithm: 'Duration', rows: 5, units: '', has_limits: false, x_col: 'c_f', n_x: 0, wide: false, n_steps: 1, kind: 'timing', note: 'bookkeeping'},
            {algorithm: 'Receiver Range (dBm)', rows: 5, units: 'dBm', has_limits: true, x_col: 'c_f', n_x: 40, wide: false, n_steps: 1, kind: 'setting', note: 'a setting'}]})""")
        ticked = page.locator(".algoChk:checked").evaluate_all("els => els.map(e => e.dataset.algo)")
        check("WB-UI: only the measurement is ticked by default (timing and setting rows are listed, unticked, with a tag)",
              ticked == ["EVM (dB)"] and "[timing: not ticked]" in page.locator("#analyticsTable tbody").inner_text()
              and "[setting: not ticked]" in page.locator("#analyticsTable tbody").inner_text(), ticked)
        check("WB-UI: no page errors", not errs, errs)
        page.close()
    finally:
        srv.shutdown()
        br.close()
        pw.stop()
    return True


def teeth(pa):
    f = _TMP / "A_v2_results" / "padb_viewer_bands.json"
    before = f.read_text(encoding="utf-8")
    orig = padb_bands.validate_bands
    padb_bands.validate_bands = lambda raw, max_bands=64: (raw, None)
    try:
        code, _j = post(pa, [{"name": "z", "lo": 5, "hi": 5}])
        check("TEETH: validation bypassed -> an invalid band is accepted (WB-REJECT would fail)", code == 200)
    finally:
        padb_bands.validate_bands = orig
        f.write_text(before, encoding="utf-8")
    orig_active = padb_web._job_is_active
    padb_web._job_is_active = lambda p: False
    try:
        with padb_web._jobs_lock:
            padb_web._jobs["wb2"] = {"status": "running", "path": pa, "name": "A", "log": [], "started": 1.0}
        code, _j = post(pa, [BANDS[0]])
        check("TEETH: active-job guard removed -> the save goes through while running (WB-GUARD would fail)", code == 200)
    finally:
        padb_web._job_is_active = orig_active
        with padb_web._jobs_lock:
            padb_web._jobs.pop("wb2", None)
        f.write_text(before, encoding="utf-8")


def main() -> int:
    pa, pb, pn, pr, po, px = build_fixture()
    api_tests(pa, pb, pn, pr, po, px)
    same_as_viewer()
    ran = ui_tests(pa, pn, pr)
    teeth(pa)
    print("\nqa_webapp_bands: %d passed, %d failed" % (PASS, FAIL))
    if FAIL:
        return 1
    return 0 if ran else 3


if __name__ == "__main__":
    sys.exit(main())
