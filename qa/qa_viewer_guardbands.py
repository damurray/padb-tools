"""qa_viewer_guardbands.py -- QA for the named-band buttons on the viewer's "Band too large" card.

A band view over the row cap used to say "narrow the band" and nothing else. The card now offers one button per named band (a single
named band always opens, whatever the cap) with the points it holds under the CURRENT filters, plus "Render this band anyway".

  GB-CARD     the guard card lists every named band with its own point count, from an independent pandas count
  GB-FILTER   the counts follow the filters in the request (a Site filter changes them)
  GB-NONE     a dataset with no named bands gets the card as before (no empty button row) and still the render-anyway button
  GB-UI       real browser: clicking a band button moves the main window to that band's first..last data point (the Segment-step window; Band B holds one x, 100) and the open view re-renders there as a real
              plot; "Render this band anyway" ticks the force box and renders the plot

Run:  py qa/qa_viewer_guardbands.py        (exit 1 on FAIL; the browser tier honest-exits as [ENV] with no browser)
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
_PASS: list = []
_FAIL: list = []


def check(desc, cond, detail=""):
    if cond:
        _PASS.append(desc)
        print("  PASS  " + desc)
    else:
        _FAIL.append(desc)
        print("  FAIL  " + desc + (" -- " + str(detail) if detail else ""))


def make(d: Path, bands=True):
    import pandas as pd
    rows = []
    # three x clusters; band A has sites S1+S2, B only S1, C only S2
    layout = {1.0: ("A", ["S1", "S2"]), 100.0: ("B", ["S1"]), 10000.0: ("C", ["S2"])}
    for x, (_n, sites) in layout.items():
        for site in sites:
            for ser in ("U1", "U2", "U3"):
                for rep in range(12 if x == 10000.0 else 4):      # C is the largest band, so the cap floors at C (36) and a filter keeping A + C (48) still trips the guard
                    rows.append({"Group": "Site: %s  Serial Number: %s" % (site, ser), "Frequency Offset (Hz)": x,
                                 "Phase Noise (dBc/Hz)": -80.0 - rep, "Upper Limit": -60.0, "Test Step": "Room"})
    df = pd.DataFrame(rows)
    df.to_parquet(d / "fx.parquet")
    if bands:
        (d / "bands.json").write_text(json.dumps({"unit": "Hz", "bands": [
            {"name": "Band A", "lo": 0.5, "hi": 2.0}, {"name": "Band B", "lo": 50.0, "hi": 200.0},
            {"name": "Band C", "lo": 5000.0, "hi": 20000.0}]}), encoding="utf-8")
    return df


def start(d: Path, port: int):
    env = dict(os.environ, PADB_VIEW_BAND_MAX_ROWS="5")
    srv = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(d), "--port", str(port), "--no-open"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(HERE), env=env)
    base = "http://127.0.0.1:%d" % port
    for _ in range(240):
        try:
            urllib.request.urlopen(base + "/api/meta", timeout=10).read()
            return srv, base
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    srv.terminate()
    raise RuntimeError("viewer did not start")


def card(base, spec):
    sp = urllib.parse.quote(json.dumps(spec))
    return urllib.request.urlopen(base + "/view?view=scatter&full=0&spec=" + sp, timeout=300).read().decode("utf-8")


def counts_in(html):
    import re
    return {m.group(1): int(m.group(2).replace(",", "")) for m in re.finditer(r"class='bb'[^>]*>([^<]+?) <small>\(([\d,]+) points\)", html)}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="qa_guardbands_"))
    d1 = tmp / "withbands"
    d1.mkdir()
    df = make(d1)
    srv, base = start(d1, 8791)
    try:
        html = card(base, {"lo": 0, "hi": 1e9})
        got = counts_in(html)
        exp = {"Band A": int(((df["Frequency Offset (Hz)"] >= 0.5) & (df["Frequency Offset (Hz)"] <= 2.0)).sum()),
               "Band B": int(((df["Frequency Offset (Hz)"] >= 50) & (df["Frequency Offset (Hz)"] <= 200)).sum()),
               "Band C": int(((df["Frequency Offset (Hz)"] >= 5000) & (df["Frequency Offset (Hz)"] <= 20000)).sum())}
        check("GB-CARD: the card is the guard ('Band too large') and lists each named band with its own point count (pandas count)",
              "Band too large" in html and got == exp, (got, exp))
        check("GB-CARD: it also offers 'Render this band anyway'", "renderAnyway" in html and "Render this band anyway" in html)
        card_s2 = card(base, {"lo": 0, "hi": 1e9, "sites": ["S2"]})
        got_s2 = counts_in(card_s2)
        s2 = df["Group"].str.contains("S2")
        x = df["Frequency Offset (Hz)"]
        exp_s2 = {"Band A": int((s2 & (x >= 0.5) & (x <= 2.0)).sum()), "Band B": 0,
                  "Band C": int((s2 & (x >= 5000) & (x <= 20000)).sum())}
        check("GB-FILTER: the counts follow the request's filters (Site S2: Band B has no points and its button is disabled)",
              "Band too large" in card_s2 and got_s2 == exp_s2 and card_s2.count(" disabled ") == 1, (got_s2, exp_s2, card_s2.count(" disabled ")))
        try:
            from playwright.sync_api import sync_playwright
            pw = sync_playwright().start()
            b = pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            print("  [ENV] no browser for the click tier (%s): skipped (environment, not a failure)" % str(exc)[:90])
        else:
            try:
                pg = b.new_page(viewport={"width": 1400, "height": 900})
                errs = []
                pg.on("pageerror", lambda e: errs.append(str(e)))
                pg.goto(base + "/", timeout=120000)
                pg.wait_for_selector("#plot .main-svg", timeout=120000)
                pg.evaluate("localStorage.clear()")
                pg.evaluate("() => openView('scatter')")
                fr = pg.frame_locator("#vframe")
                fr.locator("button.bb", has_text="Band B").wait_for(timeout=120000)
                fr.locator("button.bb", has_text="Band B").click()
                pg.wait_for_function("() => { var d=document.getElementById('vframe').contentDocument; return d && d.body && d.body.innerText.indexOf('Band too large')===-1 && d.documentElement.innerHTML.indexOf('var DATA=')>=0; }", timeout=180000)
                win = pg.evaluate("() => [document.getElementById('flo').value, document.getElementById('fhi').value]")
                check("GB-UI: clicking Band B moves the main window to that band's first..last data point (the Segment-step window; Band B holds one x, 100) and the view re-renders there as a real plot (not the card)",
                      float(win[0]) == 100.0 and float(win[1]) == 100.0 and not errs, (win, errs[:2]))
                pg.evaluate("() => resetView()")
                pg.evaluate("() => openView('scatter')")
                fr.locator("button.ra").wait_for(timeout=120000)
                fr.locator("button.ra").click()
                pg.wait_for_function("() => { var d=document.getElementById('vframe').contentDocument; return d && d.body && d.body.innerText.indexOf('Band too large')===-1 && d.documentElement.innerHTML.indexOf('var DATA=')>=0; }", timeout=180000)
                forced = pg.evaluate("() => document.getElementById('forcerender').checked")
                check("GB-UI: 'Render this band anyway' ticks Render-even-if-too-large and the whole range renders as a plot", forced is True and not errs, (forced, errs[:2]))
            except Exception as exc:  # noqa: BLE001
                check("GB-UI: the browser steps ran without error", False, str(exc)[:240])
            finally:
                b.close()
                pw.stop()
    finally:
        srv.terminate()

    d2 = tmp / "nobands"
    d2.mkdir()
    make(d2, bands=False)
    srv2, base2 = start(d2, 8790)
    try:
        h2 = card(base2, {"lo": 0, "hi": 1e9})
        check("GB-NONE: no named bands -> the card as before: no band button row, the render-anyway button still there",
              "Band too large" in h2 and "class='bb'" not in h2 and "Open one named band" not in h2 and "Render this band anyway" in h2)
    finally:
        srv2.terminate()
    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
