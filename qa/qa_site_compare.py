"""qa_site_compare -- the opt-in "treat sites as a compare" option for a padbloader file that already carries several sites.

A padbloader file's `r_site` run attribute becomes a `Site:` condition in every row's Group, so the two sites are ALREADY in one dataset
(pooled). The option only names the reference site (job key `primary_site`), which switches on the Site Population Check. Nothing is merged.

  SC-DETECT   detect_sites lists the sites of a file (sorted); one site / no column -> that / none; never raises
  SC-OFF      without the option the job has NO primary_site (the build is unchanged)
  SC-SET      set_primary_site writes the key into new jobs only -- not into a kept ('exists') job; refuses an unknown site or a
              one-site file, and writes nothing then
  SC-CLI      `padb_loader_adapter --primary-site X` end to end; `--sites` lists; a bad site exits non-zero
  SC-WEB      upload reply carries the sites; Generate with primary_site writes the key; a wrong site is refused BEFORE any job is made
  SC-PAGE     a real boxplot build: with the key the page carries PRIMARY_SITE, without it the Site Population Check is off
  teeth       a set_primary_site that writes nothing, and one that ignores the refusal rules, are each caught
"""
import json
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "webapp"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd  # noqa: E402
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

import padb_loader_adapter as ad  # noqa: E402

_P, _F = [], []


def check(desc, cond, detail=""):
    (_P if cond else _F).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, (" -- " + detail) if (detail and not cond) else ""))


def write(path, sites=("SOCO", "AMC"), site_col=True, site_label="Site"):
    rows = []
    t0 = pd.Timestamp("2026-12-01 06:00:00")
    for si, site in enumerate(sites):
        for k in range(3):
            sn = "%s%d" % (site[:2], k)
            for fi, f in enumerate([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]):
                r = {"algorithm": "Meas Level", "result": "Level (dB)", "units": "dB", "device": "XA", "serial": sn,
                     "run_status": "P", "run_datetime": t0, "value": -30.0 + si * 3 + 0.1 * fi + 0.2 * k, "limit_upper": -10.0,
                     "limit_lower": None, "step": "Room", "c_frequency_ghz": f, "run_id": "%s-0" % sn, "point_seq": fi + 1,
                     "server": "PADB ORACLE " + site}
                if site_col:
                    r["r_site"] = site
                rows.append(r)
    tbl = pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False)
    md = dict(tbl.schema.metadata or {})
    md[b"label.c_frequency_ghz"] = b"Frequency (GHz)"
    md[b"units.c_frequency_ghz"] = b" "
    if site_col and site_label:
        md[b"label.r_site"] = site_label.encode()
    pq.write_table(tbl.replace_schema_metadata(md), str(path))
    return str(path)


def convert(parq, td, tag, **kw):
    jd = Path(td) / ("j_" + tag)
    rd = Path(td) / ("r_" + tag)
    jd.mkdir(exist_ok=True)
    return ad.convert(parq, str(rd), str(jd), force=True, log=lambda *a: None, publish_to="", stream="off", **kw)


def run_checks(set_fn, td, two, one, tag):
    """The checks that depend on set_primary_site, parametrised so the teeth can swap in a broken one."""
    made = convert(two, td, "set_" + tag)
    jp = made[0]["job_path"]
    before = json.load(open(jp))
    try:
        set_fn(two, made, "SOCO")
        wrote = json.load(open(jp)).get("primary_site") == "SOCO"
    except Exception as exc:  # noqa: BLE001
        wrote = False
        print("   (set raised %s)" % exc)
    check("SC-SET: primary_site is written into the new job", wrote)
    other = {k: v for k, v in json.load(open(jp)).items() if k != "primary_site"}
    check("SC-SET: nothing else in the job file changed", other == before)
    kept = [dict(made[0], status="exists")]
    before2 = open(jp, encoding="utf-8").read()
    try:
        set_fn(two, kept, "AMC")
    except Exception:  # noqa: BLE001
        pass
    check("SC-SET: a kept (status exists) job is not edited", open(jp, encoding="utf-8").read() == before2)
    m2 = convert(two, td, "bad_" + tag)
    snap = open(m2[0]["job_path"], encoding="utf-8").read()
    try:
        set_fn(two, m2, "NOPE")
        refused = False
    except ValueError:
        refused = True
    check("SC-SET: an unknown site is refused", refused)
    check("SC-SET: ... and nothing was written", open(m2[0]["job_path"], encoding="utf-8").read() == snap)
    m3 = convert(one, td, "one_" + tag)
    try:
        set_fn(one, m3, "SOCO")
        refused1 = False
    except ValueError:
        refused1 = True
    check("SC-SET: a one-site file is refused", refused1)


def ui_tier(td, two, one):
    """A real browser: the option appears only for a multi-site file, is off by default, and Generate carries the choice."""
    print("\n[UI] (browser tier)")
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001
        print("  SKIP  playwright not installed (env, not a gap)")
        return 3
    data = Path(td) / "uidata"
    data.mkdir()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    code = ("import sys; sys.path.insert(0, r'%s'); import padb_web; from pathlib import Path; padb_web.DATA_DIR = Path(r'%s'); "
            "padb_web.app.run(host='127.0.0.1', port=%d, threaded=True, debug=False)" % (HERE / "webapp", data, port))
    srv = subprocess.Popen([sys.executable, "-c", code], cwd=str(HERE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                socket.create_connection(("127.0.0.1", port), 0.5).close()
                break
            except OSError:
                time.sleep(0.5)
        try:
            pw = sync_playwright().start()
            br = pw.chromium.launch()
        except Exception as e:  # noqa: BLE001
            print("  SKIP  chromium unavailable (%s) (env, not a gap)" % str(e)[:80])
            return 3
        try:
            errs = []
            pg = br.new_page()
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("dialog", lambda d: (errs.append("dialog: " + d.message), d.dismiss()))
            pg.goto("http://127.0.0.1:%d/" % port)
            pg.set_input_files("#fileInput", str(one))
            pg.wait_for_selector(".algoChk", timeout=20000)
            check("SC-UI: a one-site file does not offer the option", not pg.locator("#siteCompareLabel").is_visible())
            pg.reload()
            pg.set_input_files("#fileInput", str(two))
            pg.wait_for_selector(".algoChk", timeout=20000)
            check("SC-UI: a two-site file offers it, UNTICKED, with the sites to choose from",
                  pg.locator("#siteCompareLabel").is_visible() and not pg.locator("#siteCompareChk").is_checked()
                  and pg.locator("#siteCompareSel option").all_inner_texts() == ["AMC", "SOCO"], pg.locator("#siteCompareLabel").inner_text())
            check("SC-UI: the site list is disabled until the box is ticked", pg.locator("#siteCompareSel").is_disabled())
            pg.locator("#runAfterChk").uncheck()
            pg.locator("#generateForm button[type=submit]").click()
            pg.wait_for_selector("#generatedJobs details", timeout=60000)
            j0 = [json.load(open(p)) for p in data.glob("*_v2_job.json")]
            check("SC-UI: Generate with the box unticked writes no primary_site", bool(j0) and all("primary_site" not in j for j in j0))
            pg.locator("#siteCompareChk").check()
            check("SC-UI: ticking enables the site list", pg.locator("#siteCompareSel").is_enabled())
            pg.locator("#siteCompareSel").select_option("SOCO")
            pg.locator("#forceCheckbox").check()
            pg.locator("#generateForm button[type=submit]").click()
            pg.wait_for_timeout(4000)
            for _ in range(40):
                j1 = [json.load(open(p)) for p in data.glob("*_v2_job.json")]
                if j1 and all(j.get("primary_site") == "SOCO" for j in j1):
                    break
                time.sleep(0.5)
            check("SC-UI: Generate with the box ticked writes primary_site = the chosen site", bool(j1) and all(j.get("primary_site") == "SOCO" for j in j1), str(j1)[:200])
            check("SC-UI: no page errors or dialogs", not errs, "; ".join(errs))
        finally:
            br.close()
            pw.stop()
    finally:
        srv.terminate()
    return 0


def main():
    td = tempfile.mkdtemp(prefix="qa_site_")
    two = write(Path(td) / "two.parquet")
    one = write(Path(td) / "one.parquet", sites=("SOCO",))
    nocol = write(Path(td) / "nocol.parquet", site_col=False)
    oddlab = write(Path(td) / "oddlab.parquet", site_label="Location")

    check("SC-DETECT: two sites listed, sorted", ad.detect_sites(two) == ["AMC", "SOCO"], str(ad.detect_sites(two)))
    check("SC-DETECT: one site", ad.detect_sites(one) == ["SOCO"])
    check("SC-DETECT: no r_site column -> none", ad.detect_sites(nocol) == [])
    check("SC-DETECT: r_site labelled something other than Site -> none (the pages could not match it)", ad.detect_sites(oddlab) == [])
    check("SC-DETECT: unreadable file -> none, no raise", ad.detect_sites(str(Path(td) / "missing.parquet")) == [])

    made0 = convert(two, td, "off")
    check("SC-OFF: without the option the job has no primary_site", "primary_site" not in json.load(open(made0[0]["job_path"])))

    run_checks(ad.set_primary_site, td, two, one, "real")

    # ---- CLI
    out = Path(td) / "cli"
    out.mkdir()
    py = [sys.executable, str(HERE / "padb_loader_adapter.py")]
    r = subprocess.run(py + [two, "--sites"], capture_output=True, text=True)
    check("SC-CLI: --sites lists them", "AMC" in r.stdout and "SOCO" in r.stdout, r.stdout + r.stderr)
    r = subprocess.run(py + [two, "--out", str(out / "r"), "--jobs-dir", str(out / "j"), "--no-publish", "--force",
                             "--primary-site", "SOCO"], capture_output=True, text=True)
    jobs = list((out / "j").glob("*_v2_job.json"))
    check("SC-CLI: --primary-site writes the key into the job",
          r.returncode == 0 and bool(jobs) and json.load(open(jobs[0])).get("primary_site") == "SOCO", (r.stdout + r.stderr)[-300:])
    out2 = Path(td) / "cli2"
    out2.mkdir()
    r = subprocess.run(py + [two, "--out", str(out2 / "r"), "--jobs-dir", str(out2 / "j"), "--no-publish", "--force",
                             "--primary-site", "NOPE"], capture_output=True, text=True)
    check("SC-CLI: a wrong site exits non-zero", r.returncode != 0, r.stderr[-200:])
    r = subprocess.run(py + [one, "--out", str(out2 / "r1"), "--jobs-dir", str(out2 / "j1"), "--no-publish", "--force",
                             "--primary-site", "SOCO"], capture_output=True, text=True)
    check("SC-CLI: a one-site file exits non-zero", r.returncode != 0, r.stderr[-200:])

    # ---- web routes
    import padb_web
    data = Path(td) / "data"
    data.mkdir()
    padb_web.DATA_DIR = data
    c = padb_web.app.test_client()
    rep = c.post("/api/upload-parquet", json={"path": two}).get_json()
    check("SC-WEB: the upload reply carries the sites", rep.get("sites") == ["AMC", "SOCO"], str(rep.get("sites")))
    rep1 = c.post("/api/upload-parquet", json={"path": one}).get_json()
    check("SC-WEB: a one-site file carries one site (the page offers nothing)", rep1.get("sites") == ["SOCO"])
    body = {"parquet_path": two, "algorithms": [a["algorithm"] for a in rep["analytics"]], "views": ["boxplot"], "force": True}
    resp = c.post("/api/generate-parquet-jobs", json=dict(body, primary_site="SOCO"))
    js = resp.get_json() or {}
    wrote = [json.loads(j["content"]).get("primary_site") for j in js.get("jobs", [])]
    check("SC-WEB: Generate with primary_site writes the key", resp.status_code == 200 and bool(wrote) and all(w == "SOCO" for w in wrote), str(js)[:300])
    check("SC-WEB: the log says what happened", "primary site SOCO" in js.get("stdout", ""))
    data2 = Path(td) / "data2"
    data2.mkdir()
    padb_web.DATA_DIR = data2
    bad = c.post("/api/generate-parquet-jobs", json=dict(body, primary_site="NOPE"))
    check("SC-WEB: a wrong site is refused (400)", bad.status_code == 400, str(bad.status_code))
    check("SC-WEB: ... before any job file is made", not list(data2.glob("*_job.json")), str(list(data2.glob("*"))))
    off = c.post("/api/generate-parquet-jobs", json=body).get_json() or {}
    check("SC-WEB: without primary_site no key is written",
          bool(off.get("jobs")) and all("primary_site" not in json.loads(j["content"]) for j in off.get("jobs", [])))

    # ---- a real build
    tdb = Path(td) / "build"
    tdb.mkdir()
    pages = {}
    for tag, with_site in (("with", True), ("without", False)):
        m = convert(two, td, "pg_" + tag, views=["boxplot"])
        if with_site:
            ad.set_primary_site(two, m, "SOCO")
        j = json.load(open(m[0]["job_path"]))
        j["results_dir"] = str(tdb / tag)
        j["publish_to"] = ""
        j["export_parquet"] = False
        jp = tdb / (tag + "_job.json")
        jp.write_text(json.dumps(j), encoding="utf-8")
        rc = subprocess.run([sys.executable, str(HERE / "padb_v2.py"), str(jp), "--no-publish"], capture_output=True, text=True, cwd=str(HERE))
        htmls = list((tdb / tag).glob("*boxplot*.html"))
        pages[tag] = htmls[0].read_text(encoding="utf-8", errors="replace").replace(" ", "") if htmls else ""
        if not htmls:
            print("   build output:", (rc.stdout + rc.stderr)[-400:])
    check("SC-PAGE: with primary_site the page carries PRIMARY_SITE", 'varPRIMARY_SITE="SOCO"' in pages["with"])
    check("SC-PAGE: without it the Site Population Check is off", bool(pages["without"]) and "varPRIMARY_SITE=null" in pages["without"])

    # ---- teeth
    def noop(parq, made, site):
        return []

    def lax(parq, made, site):                       # ignores the unknown-site / one-site rule
        for r in made:
            if r.get("status") != "exists":
                j = json.load(open(r["job_path"]))
                j["primary_site"] = site
                json.dump(j, open(r["job_path"], "w"))
    for name, fn, tg in (("a set_primary_site that writes nothing", noop, "t1"), ("one that skips the refusal rules", lax, "t2")):
        before_f = len(_F)
        run_checks(fn, td, two, one, tg)
        caught = len(_F) > before_f
        del _F[before_f:]                              # the expected failures are not failures of this suite
        check("teeth: %s is caught" % name, caught)

    ui_rc = ui_tier(td, two, one)
    print("\nqa_site_compare: %d passed, %d failed" % (len(_P), len(_F)))
    for f in _F:
        print("  FAILED:", f)
    sys.exit(1 if _F else (3 if ui_rc == 3 else 0))


if __name__ == "__main__":
    main()
