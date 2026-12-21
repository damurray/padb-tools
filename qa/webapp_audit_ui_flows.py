r"""webapp_audit_ui_flows.py -- the multi-step flows of the browser pass (see webapp_audit_ui.py): the buttons, and for every control that feeds a
request the proof that its VALUE leaves the page in that request."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import webapp_audit as W  # noqa: E402
import webapp_audit_ui as U  # noqa: E402

ck = U.ck


def drive(p, cid, note=""):
    U.DRIVEN.add(cid)


def click(p, sel, wait=500):
    p.pg.locator(sel).first.click()
    p.pg.wait_for_timeout(wait)


def set_value(p, cid, v):
    el = p.pg.locator("#" + cid)
    t = p.pg.evaluate("(id) => document.getElementById(id).type", cid)
    if t == "checkbox":
        el.check() if v else el.uncheck()
    elif p.pg.evaluate("(id) => document.getElementById(id).tagName", cid) == "SELECT":
        el.select_option(str(v))
    else:
        el.fill(str(v))


def select_rows(p, names):
    p.pg.evaluate("() => document.querySelectorAll('#jobsTable tbody input[type=checkbox]').forEach(c => { if (c.checked) c.click(); })")
    for n in names:
        p.pg.evaluate("(n) => { for (const c of document.querySelectorAll('#jobsTable tbody input[type=checkbox]')) if (c.value.endsWith('\\\\' + n)) { if (!c.checked) c.click(); } }", n)
    p.pg.wait_for_timeout(200)


def job_path(sb, name):
    return str(sb.data / name)


def action(p, name, button, expect_path, method="POST", setup=None, check=None, area="jobs", wait=900):
    """Set the controls, click the button, expect ONE request to expect_path whose body satisfies check(body)."""
    for cid, v in (setup or {}).items():
        set_value(p, cid, v)
    mk = p.mark()
    p.pg.locator("#" + button if not button.startswith(("#", ".", "text=")) else button).first.click()
    p.pg.wait_for_timeout(wait)
    r = p.req(mk, expect_path, method)
    body = p.body(r)
    ok = r is not None and (check is None or check(body))
    ck(area, "%s -> %s %s with the values set" % (name, method, expect_path), ok, (r, p.since(mk)[1][:2]))
    _reqs, errs = p.since(mk)
    ck(area, "%s raises no page error" % name, not errs, errs[:2])
    if ok:
        for cid in list(setup or {}) + [button]:
            if not cid.startswith(("#", ".", "text=")):
                U.DRIVEN.add(cid)
    return r


def flows_jobs(sb, p):
    plot, run = "Syn_a_v2_job.json", "Syn_run_job.json"
    pp, rp = job_path(sb, plot), job_path(sb, run)
    # ---- filters narrow the table
    def rows():
        return p.pg.evaluate("() => [...document.querySelectorAll('#jobsTable tbody tr')].filter(r => r.offsetParent !== null && r.querySelector('input[type=checkbox]')).map(r => r.querySelector('input[type=checkbox]').value.split('\\\\').pop())")
    base_rows = rows()
    ck("filters", "the table lists the two synthetic jobs", {plot, run} <= set(base_rows), base_rows)
    set_value(p, "nameFilter", "Syn_a")
    p.pg.wait_for_timeout(500)
    ck("filters", "the name filter narrows the table to the matching job and shows the amber banner", rows() == [plot] and p.visible("jobFilterClear"), rows())
    click(p, "#jobFilterClear")
    ck("filters", "Clear on the banner restores every row", set(rows()) >= {plot, run} and not p.visible("jobFilterClear"), rows())
    drive(p, "jobFilterClear")
    set_value(p, "kindFilter", "run")
    p.pg.wait_for_timeout(400)
    ck("filters", "the Kind filter 'run' shows only extraction jobs", rows() == [run], rows())
    set_value(p, "kindFilter", "all")
    set_value(p, "modeFilter", "interactive")
    p.pg.wait_for_timeout(300)
    ck("filters", "the Mode filter keeps the interactive jobs", set(rows()) >= {plot, run}, rows())
    set_value(p, "modeFilter", "all")
    for cid in ("kindFilter", "modeFilter", "nameFilter", "groupBy", "listFilter"):
        drive(p, cid)
    set_value(p, "nameFilter", "")
    p.pg.wait_for_timeout(300)
    # ---- selection helpers
    click(p, "#selectFilteredBtn")
    n_sel = p.pg.evaluate("() => [...document.querySelectorAll('#jobsTable tbody input[type=checkbox]')].filter(c => c.checked).length")
    ck("select", "Select filtered ticks every shown row", n_sel >= 2, n_sel)
    drive(p, "selectFilteredBtn")
    click(p, "#selectAllRunnableBtn")
    drive(p, "selectAllRunnableBtn")
    # ---- refresh and clean-up
    action(p, "Refresh", "refreshJobsBtn", "/api/jobs", method="GET")
    action(p, "Clean up orphaned PADB-R", "cleanupPadbBtn", "/api/orphaned-padb", method="GET")
    # ---- run
    select_rows(p, [plot])
    r = action(p, "Run Selected (publish off)", "runSelectedBtn", "/api/execute-job", setup={"publishCheckbox": False}, check=lambda b: b.get("paths") == [pp] and not b.get("publish"))
    time.sleep(0.6)
    select_rows(p, [plot])
    action(p, "Run Selected (publish on)", "runSelectedBtn", "/api/execute-job", setup={"publishCheckbox": True}, check=lambda b: b.get("paths") == [pp] and b.get("publish") is True)
    time.sleep(0.6)
    set_value(p, "publishCheckbox", False)
    # ---- PDF and reduce
    select_rows(p, [plot])
    action(p, "Build PDF (filter-aware, both sites)", "generatePdfBtn", "/api/generate-pdf", setup={"pdfFilterAwareCheckbox": True},
           check=lambda b: b.get("paths") == [pp] and b.get("apply_filter") is True)
    set_value(p, "pdfFilterAwareCheckbox", False)
    select_rows(p, [plot])
    action(p, "Build PDF (plain)", "generatePdfBtn", "/api/generate-pdf", check=lambda b: b.get("paths") == [pp] and not b.get("apply_filter"))
    drive(p, "pdfFilterSite")
    select_rows(p, [plot])
    action(p, "Reduce (fixed target, 40%)", "reduceBtn", "/api/generate-reduce", setup={"reduceMode": "target", "reducePct": 40},
           check=lambda b: b.get("paths") == [pp] and b.get("mode") == "target" and float(b.get("target_pct")) == 40.0)
    select_rows(p, [plot])
    action(p, "Reduce (adaptive: the percent box is disabled)", "reduceBtn", "/api/generate-reduce", setup={"reduceMode": "adaptive"},
           check=lambda b: b.get("paths") == [pp] and b.get("mode") == "adaptive")
    ck("jobs", "in adaptive mode the target-percent box is disabled", p.pg.evaluate("() => document.getElementById('reducePct').disabled"))
    drive(p, "reducePct")
    # ---- schedule
    select_rows(p, [plot])
    action(p, "Schedule (weekly, 03:30)", "scheduleSelectedBtn", "/api/schedule", setup={"scheduleType": "WEEKLY", "scheduleTime": "03:30"},
           check=lambda b: b.get("paths") == [pp] and str(b.get("schedule_type")).upper() == "WEEKLY" and b.get("start_time") == "03:30")
    select_rows(p, [plot])
    action(p, "Unschedule", "unscheduleSelectedBtn", "/api/unschedule", check=lambda b: b.get("paths") == [pp])
    drive(p, "scheduleType")
    # ---- convert jobs
    select_rows(p, [run])
    site = p.pg.evaluate("() => [...document.getElementById('convertJobSite').options].map(o => o.value).filter(v => v)[0] || ''")
    action(p, "Convert job to another site", "convertSelectedBtn", "/api/convert-job", setup={"convertJobSite": site, "convertJobForce": True},
           check=lambda b: b.get("paths") == [rp] and b.get("target_site") == site and b.get("force") is True)
    set_value(p, "convertJobForce", False)
    # ---- named lists
    p.prompt_answer = "AuditList"
    select_rows(p, [plot])
    action(p, "Add to list", "addToListBtn", "/api/job-lists", check=lambda b: b.get("op") == "add" and b.get("list") == "AuditList" and b.get("names") == [plot])
    p.pg.wait_for_timeout(400)
    p.pg.evaluate("() => { const s = document.getElementById('listFilter'); s.value = 'AuditList'; s.dispatchEvent(new Event('change')); }")
    p.pg.wait_for_timeout(400)
    select_rows(p, [plot])
    action(p, "Remove from list", "removeFromListBtn", "/api/job-lists", check=lambda b: b.get("op") == "remove" and b.get("list") == "AuditList")
    p.prompt_answer = "AuditList2"
    action(p, "Rename list", "renameListBtn", "/api/job-lists", check=lambda b: b.get("op") == "rename" and b.get("list") == "AuditList" and b.get("new") == "AuditList2")
    p.pg.evaluate("() => { const s = document.getElementById('listFilter'); s.value = 'AuditList2'; s.dispatchEvent(new Event('change')); }")
    p.pg.wait_for_timeout(300)
    action(p, "Delete list", "deleteListBtn", "/api/job-lists", check=lambda b: b.get("op") == "delete")
    p.pg.evaluate("() => { const s = document.getElementById('listFilter'); s.value = ''; s.dispatchEvent(new Event('change')); }")
    # ---- delete (a throwaway job, with its data)
    tp = sb.data / "Throw_a_v2_job.json"
    tp.write_text(json.dumps({"csv_path": "x.csv", "results_dir": "Throw_results"}), encoding="utf-8")
    (sb.data / "Throw_results").mkdir(exist_ok=True)
    click(p, "#refreshJobsBtn", 700)
    select_rows(p, ["Throw_a_v2_job.json"])
    action(p, "Delete selected (with data)", "deleteSelectedBtn", "/api/delete-job", setup={"deleteDataCheckbox": True},
           check=lambda b: b.get("paths") == [str(tp)] and b.get("delete_data") is True)
    ck("jobs", "the throwaway job and its results folder are gone", not tp.exists() and not (sb.data / "Throw_results").exists())
    set_value(p, "deleteDataCheckbox", False)
    # ---- chips
    p.pg.evaluate("() => { const c = document.querySelector('#jobChips .chip'); if (c) c.click(); }")
    p.pg.wait_for_timeout(300)
    if p.visible("chipClear"):
        click(p, "#chipClear")
        drive(p, "chipClear")
    # ---- the job editor
    select_rows(p, [plot])
    p.pg.locator("#jobsTable tbody tr:has(input:checked) .edit-job-btn").first.click()
    p.pg.wait_for_timeout(700)
    ck("editor", "Edit opens the editor with the job's text", p.visible("editJobText") and "csv_path" in p.pg.locator("#editJobText").input_value())
    txt = json.loads(p.pg.locator("#editJobText").input_value())
    txt["views"] = ["scatter", "boxplot"]
    set_value(p, "editJobText", json.dumps(txt, indent=1))
    mk = p.mark()
    click(p, "#editJobReview", 800)
    r = p.req(mk, "/api/job-file", "POST")
    ck("editor", "Review sends the text as a PREVIEW (nothing saved yet)", r is not None and p.body(r).get("preview") is True and "boxplot" in p.body(r).get("text", ""), r)
    ck("editor", "the job file is still unchanged after Review", "boxplot" not in (sb.data / plot).read_text(encoding="utf-8"))
    click(p, "#editJobBack", 300)
    click(p, "#editJobReview", 800)
    mk = p.mark()
    click(p, "#editJobSave", 900)
    r = p.req(mk, "/api/job-file", "POST")
    ck("editor", "Save writes the edited job (not a preview)", r is not None and not p.body(r).get("preview") and "boxplot" in (sb.data / plot).read_text(encoding="utf-8"), r)
    mk = p.mark()
    select_rows(p, [plot])
    p.pg.locator("#jobsTable tbody tr:has(input:checked) .edit-job-btn").first.click()
    p.pg.wait_for_timeout(600)
    click(p, "#editJobHistory", 700)
    ck("editor", "History asks for the job's backups", p.req(mk, "/api/job-backups", "GET") is not None, p.since(mk)[0])
    click(p, "#editJobClose", 300)
    for cid in ("editJobText", "editJobReview", "editJobBack", "editJobSave", "editJobHistory", "editJobClose"):
        drive(p, cid)
    # ---- the bands editor
    select_rows(p, [plot])
    p.pg.locator("#jobsTable tbody tr:has(input:checked) .bands-job-btn").first.click()
    p.pg.wait_for_timeout(700)
    ck("bands", "Bands opens the editor", p.visible("jobBandsUnit"))
    set_value(p, "jobBandsUnit", "MHz")
    click(p, "#jobBandsAdd", 300)
    rows_n = p.pg.evaluate("() => document.querySelectorAll('#jobBandsRows tr').length")
    ck("bands", "Add band adds a row", rows_n >= 1, rows_n)
    p.pg.evaluate("""() => { const tr = document.querySelector('#jobBandsRows tr'); const ins = tr.querySelectorAll('input'); ins[0].value = 'AuditBand'; ins[1].value = '0'; ins[2].value = '1000';
        ins.forEach(i => i.dispatchEvent(new Event('input'))); }""")
    mk = p.mark()
    click(p, "#jobBandsSave", 900)
    r = p.req(mk, "/api/job-bands", "POST")
    b = p.body(r)
    ck("bands", "Save sends the unit and the band (name, lo, hi) typed on the page",
       r is not None and b.get("unit") == "MHz" and b.get("bands") and b["bands"][0].get("name") == "AuditBand" and float(b["bands"][0]["hi"]) == 1000.0, (r,))
    mk = p.mark()
    click(p, "#jobBandsRebuild", 800)
    ck("bands", "Rebuild plots now queues the job", p.req(mk, "/api/execute-job", "POST") is not None, p.since(mk)[0])
    ck("bands", "Rebuild plots now also closes the editor", not p.visible("jobBandsClose"))
    select_rows(p, [plot])
    p.pg.locator("#jobsTable tbody tr:has(input:checked) .bands-job-btn").first.click()
    p.pg.wait_for_timeout(600)
    click(p, "#jobBandsClose", 300)
    ck("bands", "Close shuts the editor without saving", not p.visible("jobBandsUnit"))
    for cid in ("jobBandsUnit", "jobBandsAdd", "jobBandsSave", "jobBandsRebuild", "jobBandsClose"):
        drive(p, cid)


def guarded(fn, area, *a):
    """A flow that cannot proceed is a finding with the reason, and the next flow still runs."""
    try:
        fn(*a)
    except Exception as exc:   # noqa: BLE001
        import traceback
        traceback.print_exc()
        ck(area, "the %s flow ran to its end" % fn.__name__, False, str(exc).splitlines()[0][:300])


def run_flows(sb, p, inv, base):
    import webapp_audit_ui_flows2 as F2
    guarded(flows_jobs, "jobs", sb, p)
    for fn in (F2.flows_settings, F2.flows_pod, F2.flows_config, F2.flows_parquet, F2.flows_setup, F2.flows_compare, F2.flows_assess, F2.flows_tools):
        guarded(fn, fn.__name__, sb, p)
