r"""qa_webapp_chain.py -- the web app's dependency-chain helper (webapp/static/chain.js + /api/chain): a strip of the six
stages Source -> Dataset -> Plots -> Assessment -> Derived -> Publish, a tag on every panel saying what it needs and makes,
a highlight of those stages while a panel or button is pointed at, and the state of the ONE ticked job.

  CH-API     /api/chain stage states == an independent reading of a throwaway Data folder whose files are KNOWN (full chain,
             stale plots, missing data, publish off, no results yet, an assessment job, a missing pod); a path outside the
             Data folder is refused; the route never writes
  CH-STRIP   six stages in order, one arrow between each
  CH-TAGS    every panel / button the page marks carries the tag or tooltip; the declared reads / makes of each equal an
             independent table kept here (so a stage cannot drift from what the operation really does)
  CH-HOVER   pointing at a panel lights exactly its read stages (dashed) and make stages (solid); leaving clears them;
             a checkbox's label counts as the checkbox; keyboard focus does the same
  CH-STATE   ticking one job shows its states; ticking two says to tick one; unticking clears
  CH-RO      nothing in the data folder changed (name / size / mtime) by any of the above

    py qa/qa_webapp_chain.py        -> exit 1 on a failure, 3 if no browser could run (environment)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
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


_TMP = Path(tempfile.mkdtemp(prefix="qa_chain_"))
import padb_config  # noqa: E402
_d = {**padb_config.load_defaults(), "data_dir": str(_TMP)}
padb_config.load_defaults = lambda: dict(_d)
padb_config.save_config = lambda updates: padb_config.CONFIG_PATH
import padb_batch  # noqa: E402
padb_batch._running_batch_pids = lambda exe: []
padb_batch._process_command_lines = lambda exe: {}
padb_batch._orphaned_host_pids = lambda: []
import padb_web  # noqa: E402

padb_web.DATA_DIR = _TMP
padb_web.query_task = lambda name: {}
padb_web.format_schedule_summary = lambda info: "weekly"
padb_web.discover_all_padb_tasks = lambda: set()

STAGES = ["source", "dataset", "plots", "assess", "derived", "publish"]
HOUR = 3600


def touch(p, age_h=0.0, text="x"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    t = time.time() - age_h * HOUR
    os.utime(p, (t, t))


def wj(name, cfg):
    (_TMP / name).write_text(json.dumps(cfg), encoding="utf-8")


def build_fixture():
    # A: the full chain
    touch(_TMP / "A.pod", 10)
    wj("A_run_job.json", {"pod": "A.pod", "results_dir": "A_run_results", "mode": "interactive"})
    touch(_TMP / "A_run_results" / "padb" / "d.csv", 5)
    wj("A_G_v2_job.json", {"csv_path": "A_run_results/padb/d.csv", "results_dir": "A_plots", "publish_to": "\\\\nowhere\\share"})
    touch(_TMP / "A_plots" / "index.html", 2)
    wj("A_G_v2_assess_job.json", {"analysis": "spec_assessment", "from_job": "A_G_v2_job.json", "results_dir": "A_assess_results"})
    touch(_TMP / "A_assess_results" / "A_G_v2_assess.html", 1)
    touch(_TMP / "A_assess_results" / "A_G_v2_normality.csv", 0.5)
    # B: plots OLDER than the data (stale), no publish key (= default location), pod missing
    wj("B_run_job.json", {"pod": "NoSuch.pod", "results_dir": "B_run_results", "mode": "interactive"})
    touch(_TMP / "B_run_results" / "padb" / "d.csv", 1)
    wj("B_G_v2_job.json", {"csv_path": "B_run_results/padb/d.csv", "results_dir": "B_plots", "publish_to": ""})
    touch(_TMP / "B_plots" / "index.html", 20)
    # C: a plot job whose data file is gone, publishing switched off
    wj("C_v2_job.json", {"csv_path": "gone.csv", "results_dir": "C_plots", "publish_to": ""})
    # E: plots fresh, but the assessment is OLDER than the data (stale); its derived output is newer than the report
    touch(_TMP / "E_data.csv", 1)
    wj("E_v2_job.json", {"csv_path": "E_data.csv", "results_dir": "E_plots", "publish_to": ""})
    touch(_TMP / "E_plots" / "index.html", 0.1)
    wj("E_v2_assess_job.json", {"analysis": "spec_assessment", "from_job": "E_v2_job.json", "results_dir": "E_assess_results"})
    touch(_TMP / "E_assess_results" / "E_v2_assess.html", 3)
    touch(_TMP / "E_assess_results" / "E_v2_sites.csv", 0.5)
    # F: assessment fresh, derived output OLDER than the report (stale)
    touch(_TMP / "F_data.csv", 10)
    wj("F_v2_job.json", {"csv_path": "F_data.csv", "results_dir": "F_plots", "publish_to": ""})
    touch(_TMP / "F_plots" / "index.html", 9)
    wj("F_v2_assess_job.json", {"analysis": "spec_assessment", "from_job": "F_v2_job.json", "results_dir": "F_assess_results"})
    touch(_TMP / "F_assess_results" / "F_v2_assess.html", 1)
    touch(_TMP / "F_assess_results" / "F_v2_rollup.csv", 5)
    (_TMP / "notes.txt").write_text("{}", encoding="utf-8")   # a non-job file: the route must refuse it
    # D: nothing built at all
    touch(_TMP / "D.pod", 3)
    wj("D_run_job.json", {"pod": "D.pod", "results_dir": "D_run_results", "mode": "interactive"})


def expect(name):
    """What each fixture job SHOULD read as, written from how the folder was built (not from the app's code)."""
    S = lambda s: {"state": s}
    return {
        "A_run_job.json": ("run", {"source": "built", "dataset": "built", "plots": "built", "assess": "built", "derived": "built", "publish": "configured"}),
        "A_G_v2_job.json": ("plot", {"source": "na", "dataset": "built", "plots": "built", "assess": "built", "derived": "built", "publish": "configured"}),
        "A_G_v2_assess_job.json": ("assess", {"source": "na", "dataset": "built", "plots": "na", "assess": "built", "derived": "built", "publish": "na"}),
        "B_run_job.json": ("run", {"source": "missing", "dataset": "built", "plots": "stale", "assess": "missing", "derived": "missing", "publish": "configured"}),
        "B_G_v2_job.json": ("plot", {"source": "na", "dataset": "built", "plots": "stale", "assess": "missing", "derived": "missing", "publish": "off"}),
        "C_v2_job.json": ("plot", {"source": "na", "dataset": "missing", "plots": "missing", "assess": "missing", "derived": "missing", "publish": "off"}),
        "E_v2_job.json": ("plot", {"source": "na", "dataset": "built", "plots": "built", "assess": "stale", "derived": "built", "publish": "off"}),
        "F_v2_job.json": ("plot", {"source": "na", "dataset": "built", "plots": "built", "assess": "built", "derived": "stale", "publish": "off"}),
        "D_run_job.json": ("run", {"source": "built", "dataset": "missing", "plots": "missing", "assess": "missing", "derived": "missing", "publish": "configured"}),
    }[name]


# the independent table: element id -> (reads, makes).  Written from what each operation does, NOT from the page.
TABLE = {
    "upload-section": ({"source"}, {"dataset"}),
    "generate-section": ({"source"}, set()),
    "compareDetails": ({"dataset"}, set()),
    "assessDetails": ({"dataset"}, set()),
    "assessToolsDetails": ({"assess"}, {"derived"}),
    "jobs-section": ({"source", "dataset"}, {"dataset", "plots", "assess", "publish"}),
    "generatePdfBtn": ({"plots"}, {"plots"}),
    "reduceBtn": ({"dataset"}, {"derived"}),
    "scheduleSelectedBtn": (set(), {"source", "dataset", "plots"}),
    "convertSelectedBtn": ({"source"}, {"source"}),
    "deleteSelectedBtn": (set(), {"dataset", "plots", "assess", "derived"}),
    "publishCheckbox": ({"plots", "assess"}, {"publish"}),
}


def snapshot():
    out = {}
    for p in _TMP.rglob("*"):
        if p.is_file():
            st = p.stat()
            out[str(p.relative_to(_TMP))] = (st.st_size, int(st.st_mtime * 1000))
    return out


def main() -> int:
    build_fixture()
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, padb_web.app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/" % port
    import urllib.error
    import urllib.parse
    import urllib.request

    before = snapshot()
    for name in ("A_run_job.json", "A_G_v2_job.json", "A_G_v2_assess_job.json", "B_run_job.json", "B_G_v2_job.json", "C_v2_job.json", "D_run_job.json", "E_v2_job.json", "F_v2_job.json"):
        kind, want = expect(name)
        j = json.loads(urllib.request.urlopen(base + "api/chain?path=" + urllib.parse.quote(str(_TMP / name))).read())
        got = {k: v["state"] for k, v in j["stages"].items()}
        check("CH-API: %s reads as a %s job with stages %s" % (name, kind, want), j["kind"] == kind and got == want, (j["kind"], got))
        check("CH-API: %s has all six stages, each with a detail string" % name,
              sorted(j["stages"]) == sorted(STAGES) and all(isinstance(v["detail"], str) for v in j["stages"].values()))
    other = Path(tempfile.mkdtemp(prefix="qa_chain_other_"))
    (other / "Z_v2_job.json").write_text(json.dumps({"csv_path": "z.csv"}), encoding="utf-8")
    for bad in (str(other / "Z_v2_job.json"), str(_TMP / "notes.txt"), str(_TMP.parent / "x_job.json"), str(_TMP / ".." / "A_run_job.json"), "", str(_TMP / "nosuch_job.json")):
        try:
            code = urllib.request.urlopen(base + "api/chain?path=" + urllib.parse.quote(bad)).status
        except urllib.error.HTTPError as e:
            code = e.code
        check("CH-API: a path that is not a job file in the Data folder is refused (%r)" % bad[-30:], code == 400, code)

    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = pw.chromium.launch()
    except Exception as exc:
        print("\n  SKIP (browser tier): %s" % exc)
        srv.shutdown()
        print("PASS=%d FAIL=%d" % (PASS, FAIL))
        return 1 if FAIL else 3
    page = br.new_page()
    errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.goto(base)
    page.wait_for_function("() => document.querySelectorAll('#jobsTable tbody tr').length >= 11", timeout=30000)
    page.wait_for_function("() => window.PADB_chain", timeout=10000)

    # ---- strip
    order = page.evaluate("() => [...document.querySelectorAll('#chainStrip .chain-stage')].map(e => e.dataset.stage)")
    arrows = page.evaluate("() => document.querySelectorAll('#chainStrip .chain-arrow').length")
    check("CH-STRIP: six stages in the order %s with five arrows between them" % STAGES, order == STAGES and arrows == 5, (order, arrows))

    # ---- tags
    for eid, (r, w) in TABLE.items():
        info = page.evaluate("""(id) => { const e = document.getElementById(id); if (!e) return null;
            const h2 = e.matches('section,details') ? e.querySelector('h2') : null;
            const host = h2 ? (h2.closest('summary') || h2) : null;
            const tag = host && host.nextElementSibling && host.nextElementSibling.classList.contains('chain-tag') ? host.nextElementSibling.textContent : null;
            return {r: e.dataset.chainReads || '', w: e.dataset.chainWrites || '', tag: tag, title: e.title || ''}; }""", eid)
        got_r = {x for x in (info or {}).get("r", "").split(",") if x}
        got_w = {x for x in (info or {}).get("w", "").split(",") if x}
        check("CH-TAGS: #%s reads %s and makes %s" % (eid, sorted(r), sorted(w)), info is not None and got_r == r and got_w == w, info)
        if info is not None:
            visible = info["tag"] if info["tag"] is not None else info["title"]
            check("CH-TAGS: #%s shows it (%s)" % (eid, "tag under the heading" if info["tag"] is not None else "tooltip"),
                  "Needs:" in visible and "Makes:" in visible and (info["tag"] is not None or "Chain --" in visible), visible[:120])
    n_marked = page.evaluate("() => document.querySelectorAll('[data-chain-reads],[data-chain-writes]').length")
    check("CH-TAGS: the page marks exactly the %d operations in the table (none unlisted)" % len(TABLE), n_marked == len(TABLE), n_marked)

    # ---- hover
    def lit():
        return page.evaluate("""() => ({r: [...document.querySelectorAll('#chainStrip .hl-read')].map(e => e.dataset.stage),
                                         w: [...document.querySelectorAll('#chainStrip .hl-write')].map(e => e.dataset.stage),
                                         note: document.getElementById('chainNote').textContent})""")

    def over(sel):
        page.evaluate("(s) => document.querySelector(s).dispatchEvent(new MouseEvent('mouseover', {bubbles: true}))", sel)

    def leave():
        page.evaluate("() => document.dispatchEvent(new MouseEvent('mouseout', {bubbles: true, relatedTarget: null}))")

    for eid, (r, w) in TABLE.items():
        over("#" + eid)
        s = lit()
        check("CH-HOVER: pointing at #%s lights read %s and make %s" % (eid, sorted(r), sorted(w)),
              set(s["r"]) == r and set(s["w"]) == w and ("Needs:" in s["note"]), s)
        leave()
        s = lit()
        check("CH-HOVER: leaving #%s clears the highlight and the note" % eid, s["r"] == [] and s["w"] == [] and s["note"] == "", s)
    over("#publishCheckbox")
    page.evaluate("() => document.getElementById('publishCheckbox').closest('label').dispatchEvent(new MouseEvent('mouseover', {bubbles: true}))")
    s = lit()
    check("CH-HOVER: pointing at the checkbox's LABEL text counts as the checkbox", set(s["w"]) == {"publish"} and set(s["r"]) == {"plots", "assess"}, s)
    leave()
    over("#jobsTable")
    s = lit()
    check("CH-HOVER: a control inside Jobs with no mark of its own uses the Jobs panel's chain (innermost mark wins)",
          set(s["r"]) == {"source", "dataset"} and set(s["w"]) == {"dataset", "plots", "assess", "publish"}, s)
    leave()
    page.evaluate("() => document.getElementById('runSelectedBtn').focus()")
    s = lit()
    check("CH-HOVER: keyboard focus on Run Selected lights the Jobs chain too", set(s["w"]) == {"dataset", "plots", "assess", "publish"}, s)
    page.evaluate("() => document.activeElement.blur()")
    leave()

    # ---- state of the ticked job
    def states():
        return page.evaluate("""() => ({ s: Object.fromEntries([...document.querySelectorAll('#chainStrip .chain-stage')].map(e => [e.dataset.stage, e.querySelector('.chain-state').dataset.state])),
                                         which: document.getElementById('chainWhich').textContent })""")

    def tick(name, on=True):
        page.evaluate("""([n, on]) => { const cb = [...document.querySelectorAll('#jobsTable tbody input[type=checkbox]')].find(c => c.value.endsWith(n));
            cb.checked = on; cb.dispatchEvent(new Event('change', {bubbles: true})); }""", [name, on])

    def wait_for(pred_js, arg=None):
        page.wait_for_function(pred_js, arg=arg, timeout=8000)

    s0 = states()
    check("CH-STATE: nothing ticked -> no states and the hint to tick one job", all(v == "unknown" for v in s0["s"].values()) and "Tick one job" in s0["which"], s0)
    for name in ("A_run_job.json", "B_run_job.json", "C_v2_job.json", "D_run_job.json", "A_G_v2_assess_job.json"):
        kind, want = expect(name)
        tick(name)
        wait_for("(n) => document.getElementById('chainWhich').textContent.indexOf(n) === 0", name)
        s = states()
        check("CH-STATE: ticking %s shows %s" % (name, want), s["s"] == want and ("(%s job)" % kind) in s["which"], s)
        tick(name, False)
        wait_for("() => document.getElementById('chainWhich').textContent.indexOf('Tick one job') === 0")
    tick("A_run_job.json")
    wait_for("() => document.getElementById('chainWhich').textContent.indexOf('A_run_job') === 0")
    tick("D_run_job.json")
    wait_for("() => document.getElementById('chainWhich').textContent.indexOf('2 jobs') === 0")
    s = states()
    check("CH-STATE: two jobs ticked -> says to tick just one and shows no states", all(v == "unknown" for v in s["s"].values()) and "tick just one" in s["which"], s)
    tick("A_run_job.json", False)
    tick("D_run_job.json", False)
    check("CH-RO: no uncaught page errors", not errs, errs)
    after = snapshot()
    check("CH-RO: nothing in the Data folder changed (name / size / mtime) -- %d files" % len(before), before == after,
          sorted(set(before) ^ set(after))[:5] or [k for k in before if before[k] != after.get(k)][:5])
    br.close()
    pw.stop()
    srv.shutdown()
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
