r"""qa_assess_stage7g_web.py -- v4.0 stage 7g, web app side: purpose profiles chosen from a collapsed panel.

Layers (each against something the code under test did not produce):
  GEN   padb_make_assess_job: `purpose` / `purpose_file` reach the job file only when given (a job made without them has exactly
        the keys it had before), the schema accepts them, the CLI flags work
  WEB   Flask test client: /api/purposes (built-ins, a profiles file in the Data folder merged, invalid ones reported, path
        confinement), /api/assess-create with a purpose, /api/assess-purpose (set / clear / only those two keys change / backup /
        the file's own line endings / unchanged = no write / refused for a plot job, a file outside the Data folder, a bad file
        name, a queued job, unreadable JSON / the loopback guard / no temp file left) and a REAL report built from the job it wrote
  UI    a real browser: the section is closed by default and costs nothing, opening it lists None + the profiles, a choice previews
        its steps, hostile profile text stays text, Create with a purpose and Apply to an existing job write the files, no page errors
Honest-exits 3 for the browser tier when no browser can run. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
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


_TMP = Path(tempfile.mkdtemp(prefix="qa_assess7gw_"))
import padb_config  # noqa: E402
_d = {**padb_config.load_defaults(), "data_dir": str(_TMP)}
padb_config.load_defaults = lambda: dict(_d)
padb_config.save_config = lambda updates: padb_config.CONFIG_PATH
import padb_batch  # noqa: E402
padb_batch._running_batch_pids = lambda exe: []
padb_batch._process_command_lines = lambda exe: {}
padb_batch._orphaned_host_pids = lambda: []
import padb_web  # noqa: E402

padb_web._stream = lambda cmd, job_id: 0
padb_web.DATA_DIR = _TMP
padb_web.create_task = lambda *a, **k: (True, "")
padb_web.discover_all_padb_tasks = lambda: []
padb_web.query_task = lambda name: {}
padb_web.format_schedule_summary = lambda info: ""
client = padb_web.app.test_client()

import assess_fixtures as A  # noqa: E402
import padb_make_assess_job as MK  # noqa: E402
import padb_jobschema as SCH  # noqa: E402
from padb_assess import purpose as P  # noqa: E402

GOOD = {"title": "Mine", "goal": "G", "steps": [{"section": "Export", "look": "l"}], "cautions": ["c"]}


def wjson(path, obj):
    Path(path).write_text(json.dumps(obj), encoding="utf-8")
    return Path(path)


def setup():
    fx_dir = Path(tempfile.mkdtemp(prefix="qa_assess7gw_fx_"))
    A.write_all(fx_dir)
    plot = fx_dir / "fx_v2_job.json"
    wjson(plot, {"parquet_path": "assess_fixture.parquet", "x_col": A.X_COL, "x_label": A.X_COL, "x_unit": "MHz",
                 "results_dir": "fx_results", "description": "fixture plot"})
    for f in ("assess_fixture.parquet", "bands.json"):
        (_TMP / f).write_bytes((fx_dir / f).read_bytes())
    return fx_dir, wjson(_TMP / "fx_v2_job.json", json.loads(plot.read_text(encoding="utf-8")))


def gen_tests(fx_dir, plot):
    base = json.loads(Path(MK.make_assess_job(plot, out_dir=fx_dir, name="plain")["path"]).read_text(encoding="utf-8"))
    r = MK.make_assess_job(plot, out_dir=fx_dir, name="withp", purpose="NPI", purpose_file="pp.json")
    cfg = json.loads(Path(r["path"]).read_text(encoding="utf-8"))
    check("GEN1 a job made without purpose has neither key; with them it has exactly those two more keys, as given", "purpose" not in base and "purpose_file" not in base and set(cfg) - set(base) == {"purpose", "purpose_file"} and cfg["purpose"] == "NPI" and cfg["purpose_file"] == "pp.json", (set(cfg) - set(base)))
    check("GEN2 the schema accepts what it wrote", not [i for i in SCH.validate(cfg) if i["level"] == "error"], SCH.validate(cfg))
    r2 = MK.make_assess_job(plot, out_dir=fx_dir, name="onlyp", purpose="Production")
    c2 = json.loads(Path(r2["path"]).read_text(encoding="utf-8"))
    check("GEN3 a purpose alone writes no purpose_file", c2["purpose"] == "Production" and "purpose_file" not in c2, c2)
    rc = subprocess.run([sys.executable, str(HERE / "padb_make_assess_job.py"), str(plot), "--out", str(fx_dir), "--name", "cli", "--purpose", "Onboarding", "--purpose-file", "x.json"],
                        capture_output=True, text=True).returncode
    cc = json.loads((fx_dir / "cli_assess_job.json").read_text(encoding="utf-8"))
    check("GEN4 the CLI flags --purpose / --purpose-file are written to the job", rc == 0 and cc.get("purpose") == "Onboarding" and cc.get("purpose_file") == "x.json", (rc, cc))


def web_tests(plot):
    r = client.get("/api/purposes")
    j = r.get_json()
    check("W1 /api/purposes lists the four built-in profiles in full, no problems", r.status_code == 200 and j["profiles"] == json.loads(json.dumps(P.DEFAULTS)) and j["problems"] == [], (r.status_code, list(j)))
    wjson(_TMP / "pp.json", {"profiles": {"Mine": GOOD, "Bad": {"title": "x"}}})
    j = client.get("/api/purposes?file=pp.json").get_json()
    check("W2 a profiles file in the Data folder is merged (Mine added, Bad reported once and left out, built-ins kept)",
          "Mine" in j["profiles"] and "Bad" not in j["profiles"] and set(P.DEFAULTS) <= set(j["profiles"]) and len(j["problems"]) == 1 and "'Bad'" in j["problems"][0], j)
    for bad in ("../pp.json", "sub/pp.json", "pp.txt", "C:\\x\\pp.json", "/etc/pp.json"):
        check("W3 purposes?file=%r is refused (a plain .json name in the Data folder only)" % bad, client.get("/api/purposes", query_string={"file": bad}).status_code == 400)
    j = client.get("/api/purposes?file=missing.json").get_json()
    check("W3b a file that is not there gives the built-ins and one warning", set(j["profiles"]) == set(P.DEFAULTS) and len(j["problems"]) == 1, j)
    r = client.post("/api/assess-create", json={"from_job": str(plot), "name": "wc", "purpose": "NPI", "purpose_file": "pp.json"})
    c = json.loads((_TMP / "wc_assess_job.json").read_text(encoding="utf-8"))
    check("W4 assess-create writes the purpose and the file name", r.status_code == 200 and c["purpose"] == "NPI" and c["purpose_file"] == "pp.json", (r.status_code, c))
    r = client.post("/api/assess-create", json={"from_job": str(plot), "name": "wbad", "purpose": "NPI", "purpose_file": "../x.json"})
    check("W4b a bad purpose_file is refused with a message and nothing is written", r.status_code == 400 and "purpose_file" in r.get_json()["error"] and not (_TMP / "wbad_assess_job.json").exists())
    r = client.post("/api/assess-create", json={"from_job": str(plot), "name": "wplain"})
    check("W4c without purpose fields the job has neither key (the old behaviour)", "purpose" not in json.loads((_TMP / "wplain_assess_job.json").read_text(encoding="utf-8")) and "purpose_file" not in json.loads((_TMP / "wplain_assess_job.json").read_text(encoding="utf-8")))

    ap = _TMP / "wplain_assess_job.json"
    before = json.loads(ap.read_text(encoding="utf-8"))
    r = client.post("/api/assess-purpose", json={"path": str(ap), "purpose": "Production"})
    after = json.loads(ap.read_text(encoding="utf-8"))
    baks = sorted(_TMP.glob("wplain_assess_job.json.bak_*"))
    check("W5 setting a purpose changes only `purpose`, keeps a backup that equals the old file, leaves no temp file",
          r.status_code == 200 and r.get_json()["changed"] and after == {**before, "purpose": "Production"} and len(baks) == 1
          and json.loads(baks[0].read_text(encoding="utf-8")) == before and not list(_TMP.glob("*.tmp")), (r.status_code, after))
    r = client.post("/api/assess-purpose", json={"path": str(ap), "purpose": "Production"})
    check("W5b setting the same value again changes nothing and makes no second backup", r.get_json() == {"ok": True, "changed": False, "backup": None} and len(list(_TMP.glob("wplain_assess_job.json.bak_*"))) == 1, r.get_json())
    r = client.post("/api/assess-purpose", json={"path": str(ap), "purpose": "  NPI  "})
    check("W5a-1 the purpose is stored stripped (padding in the request never reaches the job file)", json.loads(ap.read_text(encoding="utf-8")).get("purpose") == "NPI", json.loads(ap.read_text(encoding="utf-8")))
    r = client.post("/api/assess-purpose", json={"path": str(ap), "purpose": "NPI", "purpose_file": "pp.json"})
    after = json.loads(ap.read_text(encoding="utf-8"))
    _want = {**before, "purpose": "NPI", "purpose_file": "pp.json"}
    # on a failure say WHICH keys differ (this check failed once in a fast-tier run and passed 11 of 11 alone: keep the evidence next time)
    check("W5c both keys can be set together; the other keys are untouched", after == _want,
          {"status": r.status_code, "body": r.get_json(silent=True),
           "differs": {k: (after.get(k, "<absent>"), _want.get(k, "<absent>")) for k in set(after) | set(_want) if after.get(k, "<absent>") != _want.get(k, "<absent>")}})
    r = client.post("/api/assess-purpose", json={"path": str(ap), "purpose": "", "purpose_file": ""})
    after = json.loads(ap.read_text(encoding="utf-8"))
    check("W5d an empty purpose removes both keys and restores the original content", r.status_code == 200 and after == before, after)
    crlf = _TMP / "crlf_assess_job.json"
    crlf.write_bytes(json.dumps(before, indent=2).replace("\n", "\r\n").encode("utf-8") + b"\r\n")
    client.post("/api/assess-purpose", json={"path": str(crlf), "purpose": "NPI"})
    raw = crlf.read_bytes()
    check("W6 a CRLF job file stays CRLF (no bare LF) after the change", raw.count(b"\r\n") == raw.count(b"\n") > 3 and json.loads(raw.decode("utf-8"))["purpose"] == "NPI", raw[:80])
    lf = _TMP / "lf_assess_job.json"
    lf.write_bytes(json.dumps(before, indent=2).encode("utf-8") + b"\n")
    client.post("/api/assess-purpose", json={"path": str(lf), "purpose": "NPI"})
    check("W6b an LF job file stays LF (no CR written)", b"\r" not in lf.read_bytes())
    check("W7 a plot job is refused (not an assessment) and is not modified", client.post("/api/assess-purpose", json={"path": str(plot), "purpose": "NPI"}).status_code == 400
          and "purpose" not in json.loads(plot.read_text(encoding="utf-8")))
    outside = _TMP.parent / "outside_assess_job.json"
    wjson(outside, before)
    check("W7b a job outside the Data folder is refused and untouched", client.post("/api/assess-purpose", json={"path": str(outside), "purpose": "NPI"}).status_code == 400 and json.loads(outside.read_text(encoding="utf-8")) == before)
    check("W7c a missing path / not a job file name is refused", client.post("/api/assess-purpose", json={}).status_code == 400 and client.post("/api/assess-purpose", json={"path": str(_TMP / "pp.json")}).status_code == 400)
    check("W7d a bad purpose_file name is refused and the job is untouched", client.post("/api/assess-purpose", json={"path": str(ap), "purpose_file": "..\\x.json"}).status_code == 400 and json.loads(ap.read_text(encoding="utf-8")) == before)
    broken = _TMP / "broken_assess_job.json"
    broken.write_text("{nope", encoding="utf-8")
    check("W7e an unreadable job file is refused with 400, not an error page, and left as it was", client.post("/api/assess-purpose", json={"path": str(broken), "purpose": "NPI"}).status_code == 400 and broken.read_text(encoding="utf-8") == "{nope")
    with padb_web._jobs_lock:
        padb_web._jobs["qa-active"] = {"path": str(ap.resolve()), "status": "running"}
    r = client.post("/api/assess-purpose", json={"path": str(ap), "purpose": "NPI"})
    with padb_web._jobs_lock:
        padb_web._jobs.pop("qa-active", None)
    check("W8 a queued / running job is refused with 409 and not changed", r.status_code == 409 and json.loads(ap.read_text(encoding="utf-8")) == before, (r.status_code, r.get_json()))
    r = client.post("/api/assess-purpose", json={"path": str(ap), "purpose": "NPI"}, headers={"Origin": "http://evil.example"})
    check("W9 the loopback guard covers the new route: a cross-origin post is refused and changes nothing", r.status_code in (400, 403) and json.loads(ap.read_text(encoding="utf-8")) == before, r.status_code)
    r = client.get("/api/purposes", headers={"Host": "evil.example"})
    check("W9b ... and a non-loopback Host is refused on the read route too", r.status_code in (400, 403), r.status_code)
    # the file written by the web app drives a real report
    from padb_assess.job import load_assess_job
    from padb_assess.report import build_report
    client.post("/api/assess-purpose", json={"path": str(ap), "purpose": "case study"})
    cfg, pr = load_assess_job(ap)
    out = build_report(cfg)
    page = Path(out["written"]).read_text(encoding="utf-8")
    check("W10 a REAL report built from the job the web app edited carries the panel for that purpose, and the job has no schema error",
          out["written"] and 'data-purpose="Case study"' in page and not [x for x in pr + out["problems"] if x.startswith("error")], (pr, out["problems"]))
    client.post("/api/assess-purpose", json={"path": str(ap), "purpose": ""})
    cfg, pr = load_assess_job(ap)
    page2 = Path(build_report(cfg)["written"]).read_text(encoding="utf-8")
    check("W10b clearing it from the web app gives a report with no panel", 'id="workflow"' not in page2)


def ui_tests(plot):
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = pw.chromium.launch()
    except Exception as exc:
        print("  SKIP (browser tier): %s" % exc)
        return False
    from werkzeug.serving import make_server
    for p in _TMP.glob("*_assess_job.json*"):
        p.unlink()
    wjson(_TMP / "evil.json", {"profiles": {"Evil": {"title": "<img src=x onerror=window.PWN=1>", "goal": "</script><b id=pwn>g</b>",
                                                     "steps": [{"section": "Export", "look": "<script>window.PWN=2</script><img src=x onerror=window.PWN=3>"}], "cautions": ["<i id=pwn2>c</i>"]}}})
    existing = wjson(_TMP / "ex_assess_job.json", {"analysis": "spec_assessment", "from_job": plot.name, "results_dir": "ex_assess_results"})
    srv = make_server("127.0.0.1", 0, padb_web.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    page = br.new_page()
    errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    reqs = []
    page.on("request", lambda rq: reqs.append(rq.url))
    page.goto("http://127.0.0.1:%d/" % srv.server_port)
    page.wait_for_function("() => document.querySelectorAll('#jobsTable tbody tr').length >= 2", timeout=30000)
    page.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
    check("U1 the section is closed by default, inside the (closed) assessment panel, and the purpose list was not even fetched",
          page.evaluate("() => !document.getElementById('purposeDetails').open && !document.getElementById('assessDetails').open") and not any("/api/purposes" in u for u in reqs), reqs[-3:])
    page.evaluate("() => document.getElementById('assessDetails').open = true")
    check("U1b opening the assessment panel alone still keeps the purpose section collapsed and unfetched",
          page.evaluate("() => !document.getElementById('purposeDetails').open") and not any("/api/purposes" in u for u in reqs))
    page.evaluate("() => document.getElementById('purposeDetails').open = true")
    page.wait_for_function("() => document.querySelectorAll('#assessPurpose option').length >= 5", timeout=15000)
    opts = page.evaluate("() => [...document.querySelectorAll('#assessPurpose option')].map(o => o.textContent)")
    check("U2 opening it lists None first, then the four built-in purposes (alphabetical: the server sorts JSON keys)", opts[0] == "None" and sorted(opts[1:]) == sorted(P.DEFAULTS), opts)
    check("U2b the existing-assessment list holds the assessment jobs only", page.evaluate("() => [...document.querySelectorAll('#assessPurposeJob option')].map(o => o.textContent)") == ["ex_assess_job.json"])
    page.select_option("#assessPurpose", "NPI")
    pv = page.inner_text("#assessPurposePreview")
    check("U3 choosing NPI previews its goal, every step and its cautions", P.DEFAULTS["NPI"]["goal"] in pv and all(s["look"] in pv for s in P.DEFAULTS["NPI"]["steps"]) and all(c in pv for c in P.DEFAULTS["NPI"]["cautions"]), pv[:200])
    n_fetch = sum("/api/purposes" in u for u in reqs)
    page.evaluate("() => { document.getElementById('purposeDetails').open = false; }")
    page.wait_for_timeout(300)
    check("U3a closing the section does not fetch again (one fetch per opening)", sum("/api/purposes" in u for u in reqs) == n_fetch, (n_fetch, reqs[-3:]))
    page.evaluate("() => { document.getElementById('purposeDetails').open = true; }")
    page.wait_for_function("(n) => true", arg=0)
    page.click("#assessPurposeReload")
    page.wait_for_timeout(400)
    check("U3c Reload keeps the purpose that was chosen", page.input_value("#assessPurpose") == "NPI", page.input_value("#assessPurpose"))
    page.select_option("#assessPurpose", "")
    check("U3b choosing None clears the preview", page.inner_text("#assessPurposePreview").strip() == "")
    page.fill("#assessPurposeFile", "evil.json")
    page.click("#assessPurposeReload")
    page.wait_for_function("() => [...document.querySelectorAll('#assessPurpose option')].some(o => o.textContent === 'Evil')", timeout=15000)
    page.select_option("#assessPurpose", "Evil")
    check("U4 hostile profile text stays text in the preview: no <img>, <b id=pwn>, <i id=pwn2>, window.PWN unset",
          page.locator("#assessPurposePreview img").count() == 0 and page.locator("#pwn").count() == 0 and page.locator("#pwn2").count() == 0 and page.locator("#assessPurposePreview li img").count() == 0 and page.evaluate("window.PWN") is None
          and "<img src=x onerror=window.PWN=1>" in page.inner_text("#assessPurposePreview"), page.inner_text("#assessPurposePreview")[:200])
    page.fill("#assessPurposeFile", "../x.json")
    page.click("#assessPurposeReload")
    page.wait_for_function("() => document.getElementById('assessPurposeHint').textContent.length > 0", timeout=15000)
    check("U5 a bad profiles-file name shows the server's message and keeps the list", "purpose_file" in page.inner_text("#assessPurposeHint") and page.evaluate("() => document.querySelectorAll('#assessPurpose option').length") >= 5)
    page.fill("#assessPurposeFile", "")
    page.click("#assessPurposeReload")
    page.wait_for_function("() => ![...document.querySelectorAll('#assessPurpose option')].some(o => o.textContent === 'Evil')", timeout=15000)
    page.select_option("#assessPurpose", "Production")
    page.select_option("#assessPurposeJob", str(existing))
    page.click("#assessPurposeApply")
    page.wait_for_function("() => /Saved/.test(document.getElementById('assessPurposeHint').textContent)", timeout=15000)
    check("U6 Apply writes the purpose onto the chosen assessment job (and nothing else changes)", json.loads(existing.read_text(encoding="utf-8")) == {"analysis": "spec_assessment", "from_job": plot.name, "results_dir": "ex_assess_results", "purpose": "Production"})
    page.click("#assessPurposeApply")
    page.wait_for_function("() => /Already set/.test(document.getElementById('assessPurposeHint').textContent)", timeout=15000)
    check("U6b applying the same again says so and makes no second backup", len(list(_TMP.glob("ex_assess_job.json.bak_*"))) == 1)
    page.select_option("#assessPurpose", "")
    page.click("#assessPurposeApply")
    page.wait_for_function("() => /Saved/.test(document.getElementById('assessPurposeHint').textContent)", timeout=15000)
    check("U6c None removes it again", "purpose" not in json.loads(existing.read_text(encoding="utf-8")))
    page.select_option("#assessFrom", str(plot))
    page.fill("#assessName", "uic")
    page.select_option("#assessPurpose", "Onboarding")
    page.click("#assessCreateBtn")
    page.wait_for_function("() => /Created/.test(document.getElementById('assessHint').textContent)", timeout=15000)
    check("U7 Create assessment job carries the chosen purpose into the new job", json.loads((_TMP / "uic_assess_job.json").read_text(encoding="utf-8")).get("purpose") == "Onboarding")
    page.select_option("#assessPurpose", "")
    page.fill("#assessName", "uin")
    page.click("#assessCreateBtn")
    page.wait_for_function("() => /Created/.test(document.getElementById('assessHint').textContent) && /uin_assess_job/.test(document.getElementById('assessHint').textContent)", timeout=15000)
    check("U7b with None chosen the new job has no purpose key", "purpose" not in json.loads((_TMP / "uin_assess_job.json").read_text(encoding="utf-8")))
    page.wait_for_function("() => [...document.querySelectorAll('#assessPurposeJob option')].some(o => o.textContent === 'uin_assess_job.json')", timeout=15000)
    check("U7c a job created in the page appears in the existing-assessment list without a reload", True)
    check("U8 no page errors", errs == [], errs)
    srv.shutdown()
    br.close()
    pw.stop()
    return True


def main():
    fx_dir, plot = setup()
    gen_tests(fx_dir, plot)
    web_tests(plot)
    ran = ui_tests(plot)
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    if FAIL:
        return 1
    return 0 if ran else 3


if __name__ == "__main__":
    sys.exit(main())
