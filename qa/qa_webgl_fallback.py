"""qa_webgl_fallback -- the scatter view and the viewer still work when the browser has no WebGL (2026-12-28).

Managed Edge often blocklists WebGL; Plotly's scattergl then shows "WebGL is not supported".  The scatter page now probes WebGL
(PADB_webglOk) and, with none, draws SVG traces (type 'scatter'), keeps the lowest and highest value of every x range plus EVERY failing
point when there are too many points for SVG, and shows a banner with the count and the Edge steps.  Tables and statistics are untouched.

  NG-ON      WebGL available: every trace is scattergl, all points drawn, no banner (nothing changes for a working browser)
  NG-OFF     getContext returns null for webgl (the real no-WebGL path): every trace is SVG 'scatter', fewer points than the data,
             banner names the count and the edge://flags fix
  NG-FORCE   "?nogl=1" forces the same fallback on a machine that has WebGL
  NG-FAILS   every failing point survives the reduction; the global minimum and maximum survive
  NG-SMALL   a small dataset is drawn whole (no reduction), banner still explains how to turn WebGL on
  NG-VIEWER  the parquet viewer's page carries the same probe, the SVG fallback type and the banner
Honest-exits 3 with no browser.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import padb_v2 as V  # noqa: E402

_PASS: list = []
_FAIL: list = []


def check(desc, ok, detail=""):
    if ok:
        _PASS.append(desc)
        print("  PASS  " + desc)
    else:
        _FAIL.append(desc)
        print("  FAIL  " + desc + (" -- " + str(detail) if detail else ""))


def make_csv(path: Path, n_per: int, serials=("S1", "S2", "S3", "S4")) -> int:
    rng = np.random.default_rng(7)
    rows = []
    for si, s in enumerate(serials):
        for i in range(n_per):
            f = 10.0 + i * 0.5
            v = -90.0 + rng.normal(0, 2.0) + si
            rows.append(("Serial Number: %s  Mode: 0" % s, f, v, s))
    df = pd.DataFrame(rows, columns=["Group", "Frequency (MHz)", "Level (dBc)", "Serial Number"])
    # a few failing points (limit -60) scattered through the sweep, plus an extreme low
    for k in range(0, len(df), max(1, len(df) // 40)):
        df.loc[k, "Level (dBc)"] = -55.0 - (k % 7)
        df.loc[k + 1, "Level (dBc)"] = -57.5 - (k % 5)     # two failing points side by side: only one can be the bucket maximum
    df.loc[5, "Level (dBc)"] = -140.0
    df["Upper Limit (<=)"] = -60.0
    df.to_csv(path, index=False)
    return len(df)


def build(tmp: Path, name: str, n_per: int) -> tuple:
    csv = tmp / (name + ".csv")
    n = make_csv(csv, n_per)
    cfg = {"title": name, "x_unit": "MHz", "y_label": "Level (dBc)", "spec_direction": "hi", "scatter_decimate": "off"}
    df = V.load_scatter(csv, cfg)
    out = tmp / (name + "_scatter.html")
    V.render_scatter(df, cfg, out)
    return out, n


PROBE = """() => { const gd=document.getElementById('plot'); let pts=0; const ty={};
  gd.data.forEach(t=>{ if(t.name==='Spec (Hi)'||t.name==='Spec (Lo)') return; pts+=(t.x||[]).length; ty[t.type]=(ty[t.type]||0)+1; });
  const nb=document.getElementById('nogl_note');
  return {pts, ty, banner: nb && nb.style.display!=='none' ? nb.textContent : '', gl: PADB_webglOk()}; }"""

FAILS = """() => { const gd=document.getElementById('plot'); let f=0, mn=Infinity, mx=-Infinity;
  gd.data.forEach(t=>{ if(t.name==='Spec (Hi)'||t.name==='Spec (Lo)') return; (t.y||[]).forEach(y=>{ if(y===null) return; if(y>-60) f++; if(y<mn)mn=y; if(y>mx)mx=y; }); });
  return {f, mn, mx}; }"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        print("  SKIP (browser tier): Playwright not importable (%s)." % exc)
        return 3
    print("qa_webgl_fallback")
    tmp = Path(tempfile.mkdtemp(prefix="webgl_fb_"))
    big, n_big = build(tmp, "big", 10000)      # 40,000 rows > the 30,000 SVG cap
    small, n_small = build(tmp, "small", 300)  # 1,200 rows
    df = pd.read_csv(tmp / "big.csv")
    true_fail = int((df["Level (dBc)"] > -60).sum())
    true_min, true_max = float(df["Level (dBc)"].min()), float(df["Level (dBc)"].max())
    STUB_ON = "(()=>{const o=HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext=function(t,...a){ if(/webgl/.test(t)) return {}; return o.call(this,t,...a); };})()"
    STUB_OFF = "(()=>{const o=HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext=function(t,...a){ if(/webgl/.test(t)) return null; return o.call(this,t,...a); };})()"
    try:
        pw = sync_playwright().start()
        browser = pw.chromium.launch()
    except Exception as exc:
        print("  SKIP (browser tier): chromium launch failed (%s)." % exc)
        return 3
    try:
        def load(path, stub=None, query=""):
            ctx = browser.new_context()
            if stub:
                ctx.add_init_script(stub)
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(path.as_uri() + query)
            pg.wait_for_function("document.getElementById('n_points') && /pts/.test(document.getElementById('n_points').textContent)", timeout=60000)
            pg.wait_for_timeout(1500)
            return ctx, pg, errs

        ctx, pg, errs = load(big, STUB_ON)
        r = pg.evaluate(PROBE)
        check("NG-ON    WebGL available: every trace is scattergl", r["gl"] and list(r["ty"]) == ["scattergl"], r)
        check("NG-ON    all %d points drawn, no banner" % n_big, r["pts"] == n_big and r["banner"] == "", r)
        check("NG-ON    no page errors", not errs, errs)
        ctx.close()

        ctx, pg, errs = load(big, STUB_OFF)
        r = pg.evaluate(PROBE)
        check("NG-OFF   no WebGL: every trace is SVG 'scatter'", (not r["gl"]) and list(r["ty"]) == ["scatter"], r)
        check("NG-OFF   fewer points drawn than the data (%d of %d)" % (r["pts"], n_big), 0 < r["pts"] < n_big * 0.9, r)
        check("NG-OFF   banner names the count and the Edge fix",
              ("of %s points" % format(n_big, ",")) in r["banner"] and "edge://flags" in r["banner"]
              and "Override software rendering list" in r["banner"], r["banner"][:200])
        k = pg.evaluate(FAILS)
        check("NG-FAILS every failing point is drawn (%d of %d)" % (k["f"], true_fail), k["f"] == true_fail, k)
        check("NG-FAILS the global min and max survive", abs(k["mn"] - true_min) < 1e-9 and abs(k["mx"] - true_max) < 1e-9, (k, true_min, true_max))
        pg.evaluate("() => update()")           # a re-render keeps the fallback (no flip back to WebGL traces)
        r2 = pg.evaluate(PROBE)
        check("NG-OFF   a later update() keeps SVG traces and the banner", list(r2["ty"]) == ["scatter"] and r2["banner"] != "", r2)
        check("NG-OFF   no page errors", not errs, errs)
        ctx.close()

        ctx, pg, errs = load(big, STUB_ON, "?nogl=1")
        r = pg.evaluate(PROBE)
        check("NG-FORCE ?nogl=1 forces the fallback even with WebGL", (not r["gl"]) and list(r["ty"]) == ["scatter"] and r["banner"] != "", r)
        ctx.close()

        ctx, pg, errs = load(small, STUB_OFF)
        r = pg.evaluate(PROBE)
        check("NG-SMALL small data is drawn whole", r["pts"] == n_small and " of " not in r["banner"].split("To get")[0], r)
        check("NG-SMALL banner still gives the Edge fix", "edge://flags" in r["banner"], r["banner"][:160])
        ctx.close()
    finally:
        browser.close()
        pw.stop()

    try:
        import padb_viewer as VW
        page = VW._PAGE
    except Exception as exc:
        page = ""
        print("  could not import padb_viewer: %s" % exc)
    check("NG-VIEWER viewer page probes WebGL, falls back to SVG and shows the banner",
          "function webglOk()" in page and "webglOk()?'scattergl':'scatter'" in page and "id=\"nogl_note\"" in page
          and "edge://flags" in page, "")
    print("\nPASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
