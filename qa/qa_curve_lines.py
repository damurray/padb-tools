"""qa_curve_lines -- scatter page job key `curve_lines`: one limit / spec / uncertainty line per DISTINCT curve.

  CL-OFF     a page built without the key carries none of it (no control, no note, no script) -- existing pages unchanged
  CL-GROUP   Group by Site: sites that share a curve share ONE grey line ("shared by 2 groups"), the others get their own,
             and every line's points equal the pandas oracle (a step curve stays a step)
  CL-POOL    no grouping: one pooled line at the most stringent value per x (min of the upper limits), and the page says
             the group pools differing conditions
  CL-NOFLAT  the merged flat spec shapes are gone while the per-curve lines are on
  CL-KIND    Lines: Spec on data with no spec values -> no lines and a note saying so; back to Limit restores them
  CL-HIDE    "Hide spec lines" hides the curve lines too
  CL-CAP     more than 20 curves -> 20 drawn and the note says how many are not
Honest-exits 3 with no browser.   Run: py qa/qa_curve_lines.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
_PASS: list = []
_FAIL: list = []


def check(desc, cond, detail=None):
    (_PASS if cond else _FAIL).append(desc)
    print(("  PASS  " if cond else "  FAIL  ") + desc + ("" if cond or detail is None else " -- " + str(detail)[:400]))


XS = (10.0, 100.0, 1000.0)


def make(d: Path, n_sites=None):
    import pandas as pd
    rows = []
    sites = n_sites or (("S1", None), ("S2", None), ("S3", None), ("S4", None))
    for i, (site, _) in enumerate(sites):
        for ser in ("U1", "U2"):
            for x in XS:
                if n_sites:
                    lim = -60.0 - i
                else:
                    lim = {"S1": -60.0, "S2": -60.0, "S3": -70.0}.get(site, -75.0 if x < 500 else -65.0)
                rows.append({"Group": "Site: %s  Serial Number: %s" % (site, ser), "Frequency Offset (Hz)": x,
                             "Phase Noise (dBc/Hz)": -85.0 - x / 1000, "Upper Limit": lim, "Test Step": "Room"})
    df = pd.DataFrame(rows)
    df.to_parquet(d / "fx.parquet")
    return df


def build(d: Path, name: str, on: bool):
    job = {"parquet_path": str(d / "fx.parquet"), "results_dir": str(d / name), "views": ["scatter"], "curve_lines": on,
           "publish_to": "", "x_label": "Offset (Hz)", "x_unit": "Hz"}
    jp = d / (name + "_v2_job.json")
    jp.write_text(json.dumps(job), encoding="utf-8")
    r = subprocess.run([sys.executable, str(HERE / "padb_v2.py"), str(jp), "--no-publish"], capture_output=True, text=True, timeout=600, cwd=str(HERE))
    out = d / name / "fx_scatter.html"
    assert out.exists(), r.stdout[-500:] + r.stderr[-500:]
    return out


PROBE = """() => { var g=document.getElementById('plot'); var n=document.getElementById('curve_lines_note');
  return {tr:g.data.map(t=>({name:t.name,x:t.x,y:t.y,vis:t.visible})), note:n?n.innerText:null, shown:n?n.style.display!=='none':false,
          shapes:(g.layout.shapes||[]).length}; }"""


def setgroup(pg, col):
    pg.evaluate("""(c) => { var s=document.getElementById('groupby'); Array.from(s.options).forEach(o=>{o.selected=(o.value===c);}); update(); }""", col)
    pg.wait_for_timeout(600)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as exc:  # noqa: BLE001
        print("qa_curve_lines: no Playwright/Chromium (%s) -- ENV-UNAVAILABLE, skipped" % exc)
        return 3
    tmp = Path(tempfile.mkdtemp(prefix="qa_cl_"))
    make(tmp)
    on, off = build(tmp, "on", True), build(tmp, "off", False)
    try:
        h_off = off.read_text(encoding="utf-8")
        check("CL-OFF: a page built without the key has no per-curve control, note or script",
              "curve_kind_sel" not in h_off and "curve_lines_note" not in h_off and "_curveTraces" not in h_off)
        h_on = on.read_text(encoding="utf-8")
        check("CL-OFF teeth: the page built with the key does carry them", "curve_kind_sel" in h_on and "_curveTraces" in h_on)

        pg = b.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(on.as_uri())
        pg.wait_for_selector("#plot .main-svg", timeout=120000)
        pg.wait_for_timeout(800)
        opts = pg.evaluate("Array.from(document.getElementById('groupby').options).map(o=>o.value)")
        site_col = next((o for o in opts if "site" in o.lower()), None)
        check("CL-GROUP: the page offers Site as a Group-by column", site_col is not None, opts)
        setgroup(pg, site_col)
        r = pg.evaluate(PROBE)
        lines = [t for t in r["tr"] if "limit" in (t["name"] or "").lower()]
        shared = [t for t in lines if "shared by 2 groups" in t["name"]]
        own = {t["name"]: t for t in lines if "shared" not in t["name"]}
        check("CL-GROUP: 3 distinct curves: S1+S2 share one grey line, S3 and S4 have their own",
              len(lines) == 3 and len(shared) == 1 and len(own) == 2, [t["name"] for t in lines])
        check("CL-GROUP: the shared line is the flat -60 curve; S3 flat -70; S4 steps -75, -75, -65 (pandas oracle)",
              shared and shared[0]["y"] == [-60.0, -60.0, -60.0] and shared[0]["x"] == list(XS)
              and sorted(map(tuple, (t["y"] for t in own.values()))) == [(-75.0, -75.0, -65.0), (-70.0, -70.0, -70.0)], [(t["name"], t["y"]) for t in lines])
        check("CL-NOFLAT: no merged flat spec shapes are drawn alongside them", r["shapes"] == 0, r["shapes"])
        setgroup(pg, "")
        r = pg.evaluate(PROBE)
        lines = [t for t in r["tr"] if "limit" in (t["name"] or "").lower()]
        check("CL-POOL: no grouping -> one pooled line at the most stringent value per x (-75, -75, -70)",
              len(lines) == 1 and lines[0]["y"] == [-75.0, -75.0, -70.0], [(t["name"], t["y"]) for t in lines])
        check("CL-POOL: the page says the group pools conditions whose limits differ", "pools conditions" in (r["note"] or ""), r["note"])
        pg.evaluate("() => { var s=document.getElementById('curve_kind_sel'); s.value='spec'; s.onchange(); }")
        pg.wait_for_timeout(600)
        r = pg.evaluate(PROBE)
        check("CL-KIND: Lines: Spec on data with no spec values -> no lines, and the note says so",
              not [t for t in r["tr"] if "spec" in (t["name"] or "").lower()] and "No spec values" in (r["note"] or ""), (r["note"], [t["name"] for t in r["tr"]]))
        pg.evaluate("() => { var s=document.getElementById('curve_kind_sel'); s.value='limit'; s.onchange(); }")
        pg.wait_for_timeout(600)
        pg.evaluate("() => { var c=document.getElementById('hide_spec_chk'); c.checked=true; toggleHideSpec(); }")
        pg.wait_for_timeout(400)
        r = pg.evaluate(PROBE)
        lines = [t for t in r["tr"] if "limit" in (t["name"] or "").lower()]
        check("CL-KIND: back to Limit restores the line, and CL-HIDE: Hide spec lines hides it",
              len(lines) == 1 and lines[0]["vis"] is False, [(t["name"], t["vis"]) for t in lines])
        check("no page errors", not errs, errs[:2])
        pg.close()

        many = tmp / "many"
        many.mkdir()
        make(many, n_sites=tuple(("S%d" % i, None) for i in range(25)))
        mp = build(many, "on", True)
        pg = b.new_page()
        pg.goto(mp.as_uri())
        pg.wait_for_selector("#plot .main-svg", timeout=120000)
        pg.wait_for_timeout(800)
        opts = pg.evaluate("Array.from(document.getElementById('groupby').options).map(o=>o.value)")
        setgroup(pg, next(o for o in opts if "site" in o.lower()))
        r = pg.evaluate(PROBE)
        lines = [t for t in r["tr"] if "limit" in (t["name"] or "").lower()]
        check("CL-CAP: 25 distinct curves -> 20 drawn and the note says 5 more are not", len(lines) == 20 and "5 more not drawn" in (r["note"] or ""), (len(lines), r["note"]))
    finally:
        b.close()
        pw.stop()
    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
