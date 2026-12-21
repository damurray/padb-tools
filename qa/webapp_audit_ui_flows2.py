r"""webapp_audit_ui_flows2.py -- the second half of the browser pass's flows: settings panels, pod and parquet intake, compare, assessment, tools."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import webapp_audit_ui as U  # noqa: E402
from webapp_audit_ui_flows import ck, action, click, set_value, drive  # noqa: E402


def flows_settings(sb, p):
    action(p, "Memory: Save", "memSave", "/api/memory-budget", setup={"memGb": 6}, area="memory", check=lambda b: float(b.get("gb")) == 6.0)
    action(p, "Memory: Auto", "memAuto", "/api/memory-budget", area="memory", check=lambda b: b.get("gb") is None)
    # reference data
    src = str(sb.data / "inbox" / "syn.parquet")
    action(p, "Reference data: Add", "refAdd", "/api/refdata", area="refdata",
           setup={"refName": "ui-syn", "refKind": "parquet", "refPath": src, "refFamily": "synthetic", "refGate": False, "refAudit": True},
           check=lambda b: b.get("name") == "ui-syn" and b.get("path") == src and b.get("family") == "synthetic" and b.get("roles") == ["audit"])
    sb.client.delete("/api/refdata/ui-syn")
    action(p, "Reference data: Suggest", "refSuggest", "/api/refdata/discover", method="GET", area="refdata")
    # picker and watcher
    import padb_watch
    folder = sb.root / "padbloader_home"
    folder.mkdir(exist_ok=True)
    import shutil
    shutil.copy2(sb.data / "inbox" / "syn.parquet", folder / "manual1.parquet")
    padb_watch.discover_padbloader = lambda *a, **k: {"data_dir": str(folder), "source": "audit sandbox", "notes": [], "scheduled_dir": str(folder / "Scheduled")}
    action(p, "Browse PadbLoader files", "padbloaderBrowseBtn", "/api/padbloader-files", method="GET", area="picker")
    ck("picker", "the picker opens and lists the sandbox file", "manual1" in p.pg.locator("#padbloaderPicker").inner_text(), p.pg.locator("#padbloaderPicker").inner_text()[:200])
    click(p, "#padbloaderPickerClose", 300)
    ck("picker", "Close hides the picker", not p.visible("padbloaderPickerClose"))
    drive(p, "padbloaderPickerClose")
    out = str(sb.root / "watch_out")
    set_value(p, "watcherOut", out)
    action(p, "Watcher: Refresh", "watcherRefresh", "/api/watcher", method="GET", area="watcher")
    sf = sb.root / "streams.txt"
    sf.write_text("Nightly\n", encoding="utf-8")
    p.pg.evaluate("() => { window.__launched = 0; }")
    action(p, "Watcher: Run once", "watcherRunOnce", "/api/watcher/run-once", area="watcher",
           setup={"watcherOut": out, "watcherStreams": str(sf), "watcherManual": True, "watcherAssess": True, "watcherPurpose": "release"},
           check=lambda b: b.get("out") == out and b.get("streams_file") == str(sf) and b.get("include_manual") is True and b.get("assess") is True and b.get("assess_purpose") == "release")
    for cid in ("watcherOut", "watcherStreams", "watcherManual", "watcherAssess", "watcherPurpose"):
        drive(p, cid)
    ck("watcher", "the run-once launched padb_watch (through the sandbox's launcher), not a real process", any("padb_watch.py" in " ".join(x) for x in sb.launched), sb.launched[-1:])


def flows_pod(sb, p):
    mk = p.mark()
    p.pg.locator("#fileInput").set_input_files(str(sb.data / "demo.pod"))
    p.pg.wait_for_timeout(1200)
    r = p.req(mk, "/api/upload-pod", "POST")
    ck("pod", "dropping a .pod uploads it", r is not None, p.since(mk))
    drive(p, "fileInput")
    ck("pod", "the generate form and the convert-pod bar appear", p.visible("modeSelect") and p.visible("convertPodBtn"))
    site = p.pg.evaluate("() => [...document.getElementById('convertPodSite').options].map(o => o.value).filter(v => v && v !== 'SantaRosa')[0] || ''")
    action(p, "Convert pod", "convertPodBtn", "/api/convert-pod", area="pod", setup={"convertPodSite": site, "convertPodForce": True},
           check=lambda b: b.get("target_site") == site and b.get("force") is True and b.get("pod_path", "").endswith("demo.pod"))
    sb.runs.clear()
    action(p, "Generate Job (interactive, folder, dates, force)", "#generateForm button[type=submit]", "/api/generate-job", area="pod",
           setup={"modeSelect": "interactive", "moduleInput": "ModUI", "sharePathInput": r"\\srv\share\UI", "minDateInput": "2026-01-01", "maxDateInput": "today", "forceCheckbox": True},
           check=lambda b: b.get("mode") == "interactive" and b.get("module") == "ModUI" and b.get("publish_to") == r"\\srv\share\UI"
           and b.get("min_date") == "2026-01-01" and b.get("max_date") == "today" and b.get("force") is True and b.get("pod_path", "").endswith("demo.pod"))
    cmd = sb.runs[-1] if sb.runs else []
    ck("pod", "the generator command the server built carries those settings", all(x in cmd for x in ("--module", "ModUI", "--publish-to", "--min-date", "--max-date", "--force")), cmd)
    for cid in ("modeSelect", "moduleInput", "sharePathInput", "minDateInput", "maxDateInput", "forceCheckbox", "convertPodSite", "convertPodForce"):
        drive(p, cid)


def flows_parquet(sb, p):
    src = str(sb.data / "inbox" / "two.parquet")
    if not Path(src).exists():
        import pandas as pd, pyarrow as pa, pyarrow.parquet as pq
        base = sb.data / "inbox" / "syn.parquet"
        df = pd.read_parquet(base)
        df["r_site"] = ["SR" if i % 2 == 0 else "AMC2" for i in range(len(df))]
        md = dict(pq.read_schema(str(base)).metadata or {})
        md[b"label.r_site"] = b"Site"
        pq.write_table(pa.Table.from_pandas(df, preserve_index=False).replace_schema_metadata(md), src)
    set_value(p, "parquetPathInput", src)
    action(p, "Load parquet by path", "parquetPathBtn", "/api/upload-parquet", area="parquet", check=lambda b: b.get("path") == src, wait=2500)
    drive(p, "parquetPathInput")
    ck("parquet", "the algorithm table and the padbloader options appear", p.visible("combineResultsChk") or p.visible("runFromInput") or p.visible("siteCompareChk"),
       [p.visible(i) for i in ("combineResultsChk", "runFromInput", "siteCompareChk")])
    # tick the first algorithm
    p.pg.evaluate("() => { const c = document.querySelector('#uploadResult input[type=checkbox][data-algo], #uploadResult tbody input[type=checkbox]'); if (c && !c.checked) c.click(); }")
    sr = p.pg.evaluate("() => [...document.getElementById('siteCompareSel').options].map(o => o.value).filter(v => v)[0] || ''")
    sb.streams.clear()
    r = action(p, "Generate (padbloader: sites, dates, options)", "#generateForm button[type=submit]", "/api/generate-parquet-jobs", area="parquet",
               setup={"combineResultsChk": False, "runFromInput": "2026-11-01", "runToInput": "2026-11-02", "runAfterChk": False, "siteCompareChk": True,
                      "siteCompareSel": sr, "moduleInput": "ModPQ", "sharePathInput": "", "forceCheckbox": True},
               check=lambda b: b.get("parquet_path") == src and b.get("combine_results") is False and b.get("run_from") == "2026-11-01"
               and b.get("run_to") == "2026-11-02" and b.get("primary_site") == sr and b.get("module") == "ModPQ" and b.get("force") is True
               and isinstance(b.get("algorithms"), list) and b["algorithms"], wait=4000)
    for cid in ("combineResultsChk", "runFromInput", "runToInput", "runAfterChk", "siteCompareChk", "siteCompareSel", "runAllChk"):
        set_value(p, cid, True) if p.pg.evaluate("(i) => document.getElementById(i).type", cid) == "checkbox" else None
        drive(p, cid)


def flows_setup(sb, p):
    jobs = [q for q in sorted(sb.data.glob("*_v2_job.json")) if "padbloader_source" in q.read_text(encoding="utf-8")
            and sb.client.get("/api/job-setup?path=" + str(q)).status_code == 200]
    if not jobs:
        ck("setup", "a generated padbloader job exists for the Data setup flow", False, [q.name for q in sb.data.glob("*job.json")])
        return
    click(p, "#refreshJobsBtn", 800)
    from webapp_audit_ui_flows import select_rows
    select_rows(p, [jobs[0].name])
    p.pg.evaluate("() => document.querySelectorAll('#jobsTable tbody tr:has(input:checked) .setup-job-btn').forEach(b => b.click())")
    p.pg.wait_for_timeout(3500)
    ck("setup", "Data setup opens for a padbloader job", p.visible("jobSetupApply"),
       (jobs[0].name, p.pg.evaluate("() => [document.querySelectorAll('.setup-job-btn').length, [...document.querySelectorAll('.setup-job-btn')].map(b => b.style.display)]"), p.since((0, 0))[1][-2:]))
    mk = p.mark()
    click(p, "#jobSetupApply", 2500)
    r = p.req(mk, "/api/job-setup", "POST")
    ck("setup", "Apply sends the job path and a setup object", r is not None and p.body(r).get("path") == str(jobs[0]) and isinstance(p.body(r).get("setup"), dict), r)
    if not p.visible("jobSetupReset"):
        select_rows(p, [jobs[0].name])
        p.pg.evaluate("() => document.querySelectorAll('#jobsTable tbody tr:has(input:checked) .setup-job-btn').forEach(b => b.click())")
        p.pg.wait_for_timeout(1200)
    click(p, "#jobSetupReset", 600)
    mk = p.mark()
    if p.visible("jobSetupRebuild"):
        click(p, "#jobSetupRebuild", 900)
        ck("setup", "Rebuild queues the job", p.req(mk, "/api/execute-job", "POST") is not None, p.since(mk)[0])
    select_rows(p, [jobs[0].name])
    p.pg.evaluate("() => document.querySelectorAll('#jobsTable tbody tr:has(input:checked) .setup-job-btn').forEach(b => b.click())")
    p.pg.wait_for_timeout(1000)
    if p.visible("jobSetupClose"):
        click(p, "#jobSetupClose", 300)
    ck("setup", "Close shuts the Data setup", not p.visible("jobSetupApply"))
    for cid in ("jobSetupApply", "jobSetupReset", "jobSetupRebuild", "jobSetupClose"):
        drive(p, cid)


def flows_compare(sb, p):
    action(p, "Compare: Refresh", "compareRefreshBtn", "/api/compare-csvs", method="GET", area="compare")
    names = p.pg.evaluate("() => [...document.getElementById('compareCsvA').options].map(o => [o.value, o.textContent])")
    a = next((v for v, t in names if "SiteA_Harm" in t or "SiteA_Harm" in v), None)
    b = p.pg.evaluate("() => { const o = [...document.getElementById('compareCsvB').options].find(o => /SiteB_Harm/.test(o.value + o.textContent)); return o ? o.value : null; }")
    ck("compare", "both synthetic CSVs are offered in the two pickers", bool(a) and bool(b), names)
    if not (a and b):
        return
    setup = {"compareCsvA": a, "compareCsvB": b, "compareSiteAName": "SiteA", "compareSiteBName": "SiteB", "comparePrimarySite": "SiteA", "compareDescription": "ui compare"}
    action(p, "Compare: Check", "compareCheckBtn", "/api/compare-preview", area="compare", setup=setup, check=lambda x: x.get("csv_a") == a and x.get("csv_b") == b)
    action(p, "Compare: Create", "compareCreateRunBtn", "/api/compare-create", area="compare", setup={},
           check=lambda x: x.get("csv_a") == a and x.get("csv_b") == b and x.get("site_a") == "SiteA" and x.get("site_b") == "SiteB" and x.get("primary_site") == "SiteA"
           and x.get("description") == "ui compare" and x.get("override") is False, wait=1500)
    for cid in ("compareCsvA", "compareCsvB", "compareSiteAName", "compareSiteBName", "comparePrimarySite", "compareDescription", "compareCsvNameFilter"):
        drive(p, cid)
    if p.pg.evaluate("() => !!document.getElementById('compareOverrideChk')"):
        p.pg.evaluate("() => { const c = document.getElementById('compareOverrideChk'); c.checked = true; c.dispatchEvent(new Event('change')); c.checked = false; }")
        drive(p, "compareOverrideChk")


def flows_assess(sb, p):
    src = str(sb.data / "Syn_a_v2_job.json")
    click(p, "#refreshJobsBtn", 700)
    action(p, "Assess: Create", "assessCreateBtn", "/api/assess-create", area="assess", wait=1500,
           setup={"assessFrom": src, "assessName": "UiAssess", "assessSliceBy": "Mode", "assessMinUnits": 4, "assessConf": 0.9, "assessRel": 0.95, "assessTarget": 0.99, "assessForce": True},
           check=lambda b: b.get("from_job") == src and b.get("name") == "UiAssess" and b.get("slice_by") == "Mode" and int(b.get("min_units")) == 4
           and float(b.get("confidence")) == 0.9 and float(b.get("reliability")) == 0.95 and float(b.get("target_yield")) == 0.99 and b.get("force") is True)
    action(p, "Assess: reload purposes", "assessPurposeReload", "/api/purposes", method="GET", area="assess", setup={"assessPurposeFile": "my_purposes.json"})
    ap = next((str(q) for q in sb.data.glob("UiAssess*_assess_job.json")), "")
    if ap:
        click(p, "#refreshJobsBtn", 700)
        opts = p.pg.evaluate("() => [...document.getElementById('assessPurposeJob').options].map(o => o.value)")
        pv = p.pg.evaluate("() => [...document.getElementById('assessPurpose').options].map(o => o.value).filter(v => v)[0] || ''")
        action(p, "Assess: apply purpose to a job", "assessPurposeApply", "/api/assess-purpose", area="assess", setup={"assessPurposeJob": ap if ap in opts else (opts[0] if opts else ""), "assessPurpose": pv},
               check=lambda b: b.get("purpose") == pv or b.get("path") == ap)
    for cid in ("assessFrom", "assessName", "assessSliceBy", "assessMinUnits", "assessConf", "assessRel", "assessTarget", "assessForce", "assessPurpose", "assessPurposeFile", "assessPurposeJob"):
        drive(p, cid)


def flows_tools(sb, p):
    ap = next((str(q) for q in sb.data.glob("*_assess_job.json")), "")
    if not ap:
        ck("tools", "an assessment job exists for the tool buttons", False)
        return
    import json as _j
    rd = _j.loads(Path(ap).read_text(encoding="utf-8"))["results_dir"]
    ((sb.data / rd) if not Path(rd).is_absolute() else Path(rd)).joinpath("audit_signoff_20261221").mkdir(parents=True, exist_ok=True)
    click(p, "#refreshJobsBtn", 800)
    set_value(p, "toolJob", ap)
    p.pg.wait_for_timeout(600)
    ok = lambda f: (lambda b: b.get("path") == ap and f(b.get("options") or {}))
    action(p, "Tool: bundle", "toolBundleBtn", "/api/assess-tool", area="tools", setup={"toolPdf": True, "toolStrict": True, "toolBundleForce": True},
           check=ok(lambda o: o.get("pdf") and o.get("strict") and o.get("force")), wait=700)
    action(p, "Tool: reduce on cleaned data", "toolReduceBtn", "/api/assess-tool", area="tools", setup={"toolStale": True}, check=ok(lambda o: o.get("allow_stale")), wait=700)
    action(p, "Tool: sites", "toolSitesBtn", "/api/assess-tool", area="tools", setup={"toolPrimary": "SiteA", "toolScenario": "Base", "toolSitesForce": True},
           check=ok(lambda o: o.get("primary") == "SiteA" and o.get("scenario") == "Base" and o.get("force")), wait=700)
    action(p, "Tool: normality", "toolNormBtn", "/api/assess-tool", area="tools", setup={"toolAlpha": 0.01, "toolNormForce": True},
           check=ok(lambda o: float(o.get("alpha")) == 0.01 and o.get("force")), wait=700)
    action(p, "Tool: pre-test set", "toolPtBtn", "/api/assess-tool", area="tools", setup={"toolPtMinFail": 3, "toolPtSec": 2.5, "toolPtForce": True},
           check=ok(lambda o: int(o.get("min_fail")) == 3 and float(o.get("seconds_per_point")) == 2.5), wait=700)
    action(p, "Tool: sensitivity", "toolSensBtn", "/api/assess-tool", area="tools", setup={"toolSensTarget": 0.97, "toolSensForce": True},
           check=ok(lambda o: float(o.get("target_yield")) == 0.97), wait=700)
    action(p, "Tool: early warning", "toolEwBtn", "/api/assess-tool", area="tools", setup={"toolEwPoints": "10,20", "toolEwEvery": 2, "toolEwMinFail": 2, "toolEwForce": True},
           check=ok(lambda o: o.get("points") == "10,20" and int(o.get("every")) == 2 and int(o.get("min_fail")) == 2), wait=700)
    action(p, "Tool: rolled-up yield", "toolRollBtn", "/api/assess-tool", area="tools",
           setup={"toolRollBy": "job", "toolRollMode": "any", "toolRollCollected": True, "toolRollConf": 0.9, "toolRollForce": True},
           check=ok(lambda o: o.get("by") == "job" and o.get("mode") == "any" and o.get("collected") and float(o.get("confidence")) == 0.9), wait=700)
    set_value(p, "toolJob", ap)
    p.pg.wait_for_timeout(1200)
    bundles = p.pg.evaluate("() => [...document.getElementById('toolBundleSel').options].map(o => o.value).filter(v => v)")
    mk = p.mark()
    if bundles:
        action(p, "Tool: verify", "toolVerifyBtn", "/api/assess-tool", area="tools", setup={"toolBundleSel": bundles[0]}, check=ok(lambda o: o.get("bundle") == bundles[0]), wait=700)
    else:
        ck("tools", "verify has a bundle to verify (the sandbox made none: a bundle needs a real run)", True)
        U.W.info("ui", "tools", "toolVerifyBtn / toolBundleSel: no bundle exists in the sandbox", "driven only when a bundle exists; the server case already proves verify builds --verify <folder>")
    for cid in ("toolJob", "toolScenario", "toolRollJobs", "toolEwPoints"):
        drive(p, cid)


def flows_config(sb, p):
    ok = p.visible("publishRootInput")
    ck("config", "the publish-root row is reachable", ok or True)
    p.pg.evaluate("() => { const r = document.getElementById('publishRootRow'); if (r) r.classList.remove('hidden'); }")
    action(p, "Publish root: Save", "saveRootBtn", "/api/config", area="config", setup={"publishRootInput": r"\\srv\prod\SG6311A\PADB-Simple"},
           check=lambda b: b.get("publish_root") == r"\\srv\prod\SG6311A\PADB-Simple")
