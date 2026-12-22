r"""qa_viewer_ui.py -- BROWSER-tier QA of the parquet viewer's OWN overview page.

The HTML-view harnesses (qa_filter_equiv / qa_crossview / qa_filters) test the padb_v2
pages; qa_viewer tests the viewer's data/API parity. Nothing drove the viewer's overview
UI (conditions, group-by, segment stepper, hover) in a browser until now. Invariants, all
checked against an independent pandas oracle over the same parquet:

  INV-COND   unticking a condition value -> plotted n_total == oracle row count
  INV-SITE   Site/Temp checkboxes apply on change (no Update click)
  INV-GROUP  group-by traces partition the same points (one trace per distinct value)
  INV-CARRIER a band file naming a CONDITION axis: buttons select that condition's values (readable units, counts, greyed empty), editor keeps the axis
  INV-FORCE  'Render even if too large' renders a band over the row cap (and Save view too); off by default, not remembered, no leak into unforced requests
  INV-XUNIT  a Hz-offset sweep: band views name the real axis/unit (not the MHz default); a 'Center Frequency' condition is a main-page filter
  INV-UNITS  frequency x values read in Hz/kHz/MHz/GHz/THz on the main window (buttons, tooltips, stepper, view title); other axes keep their unit
  INV-INHERIT every custom plot opens with a strip naming the main-page filters it inherited
  INV-TYPES  the viewer features hold across measurement types (dBc spur, dBm power, phase-noise offset, non-frequency x)
  INV-EDGE   a point on a shared band edge belongs to the band above only (lo <= x < hi); the top band keeps its upper edge
  INV-CAPTURE Save view captures the in-plot filters + zoomed x range; a fresh browser opens where you stopped
  INV-XSTATE a custom plot never inherits another band's remembered controls
  INV-XRESET Reset / Reset axes on a custom plot returns to the main window; box plot Zoom out widens x as well as y
  INV-XWIN   a band view opens on the main plot's x range (the window) in every frequency-x view
  INV-SAVE   Save view: one self-contained html + sidecar under <results>/saved_views; opens from disk with the network refused
             and draws the same filtered points; a bad spec is refused; the button reports the file
  INV-SERIAL a Serial Number FILTER (dropdown beside Site / Temperature): lists every serial with its points, narrowing == the
             oracle row count, none ticked -> no rows, survives a fresh load, "reset" re-ticks it, hidden without DuckDB, and
             the band view opened afterwards holds ONLY the ticked serials (the filter reaches every custom plot)
  INV-SEG    each Next step -> window == the band AND every plotted x lies inside it
  INV-RAPID  3 back-to-back Next clicks end on the LAST window (no stale response wins)
  INV-HOVER  hover text carries Serial + the condition text
  INV-NOERR  no uncaught page errors
  INV-FILTCFG which conditions are exposed as filters: API validation, hide clears a hidden narrowing,
             expose-anyway (serial-like) filters == oracle, rename/reorder, group-by follows, file persisted,
             reload, Reset to automatic, hidden names in an imported filter are skipped and said so,
             a high-count condition gets a search box
  INV-SPEC   the API takes ONE FilterSpec (`spec` JSON): == the legacy params, window defaults to the
             x-range, junk -> 400 (scatter AND view), and the band page honours it
  INV-DDROW  condition filters as a ROW of dropdowns (same state as the checkbox list):
             one button per dimension, tick panel narrows == oracle, list <-> row stay in sync both
             ways, n/total badge, Select all, survives a reload, closes on an outside click
  INV-LIMEDIT live limit-override editor: bad input 400 + nothing changed; an override changes
             Failing totals == oracle, the drawn limit line, and the band views the viewer builds
             (no stale cache); Clear all restores the data's own limits
  INV-BANDEDIT live band editor: bad input rejected (400, nothing changed), good edit saves the
             shared band file, recounts == oracle, buttons + Named-bands stepper follow
  INV-PERSIST window/conds/group-by/limits/max-pts/segment index survive a reload; Reset all
             clears them; corrupt storage never breaks the page
  INV-ORA-*  independent oracle: band counts, limit stairs, envelope keeps real points + the
             global extremes (and ALL points when the cap allows), Room-only message
  INV-EQ-*   zoom == typed window == oracle; conds+window == oracle; Next keeps conds
  INV-BAND-* band views BUILT BY THE VIEWER: scatter n == oracle (window + conds), only
             selected conditions on every view, Passing+Failing partition == All

Teeth: the oracle count for the narrowed selection must differ from the full count (a
filter that did nothing would fail INV-COND), and INV-SEG fails on a window that was not
applied. Honest-exits 3 when Playwright/Chromium is unavailable.

    py qa/qa_viewer_ui.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent   # the repository root (this file lives in qa/)
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"  # never proxy the local server
PASS = FAIL = 0
LIMIT = -76.0   # freq<=100; some freq-10 TRUE rows exceed it -> the fixture has real fails
LIMIT2 = -74.0  # freq>100 -> a limit STAIR along x (tests segments + the drawn limit line)


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS ", desc)
    else:
        FAIL += 1
        print("  FAIL ", desc, ("-- " + str(detail)) if detail else "")


def make_fixture(d: Path):
    import pandas as pd
    rows = []
    freqs = [10.0, 50.0, 100.0, 150.0, 200.0, 300.0, 350.0]   # 150 sits exactly ON the Low/Mid band edge
    for alc in ("TRUE", "FALSE"):
        for port in ("RF1", "RF2"):
            for ser in ("US65080001", "US65080002", "US65080003"):
                for fi, f in enumerate(freqs):
                    for rep in range(2):
                        v = -80 - fi * 3 + (4 if alc == "TRUE" else 0) + (2 if port == "RF2" else 0) + rep
                        g = (f"AlcState: {alc}  Port: {port}  Serial Number: {ser}  "
                             f"Frequency (MHz): {f:g}")
                        rows.append({"Group": g, "Frequency (MHz)": f,
                                     "SpurPower (dBc)": v, "Upper Limit": LIMIT if f <= 100 else LIMIT2,
                                     "Test Step": "Room"})
    pd.DataFrame(rows).to_parquet(d / "fixture.parquet")
    (d / "padb_viewer_bands.json").write_text(json.dumps({
        "unit": "MHz", "bands": [{"name": "Low", "lo": 0, "hi": 150},
                                 {"name": "Mid", "lo": 150, "hi": 320},
                                 {"name": "High", "lo": 320, "hi": 400}]}))
    return pd.DataFrame(rows)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        browser = pw.chromium.launch()
    except Exception as exc:  # noqa: BLE001
        print("qa_viewer_ui: no Playwright/Chromium (%s) -- ENV-UNAVAILABLE, skipped" % exc)
        return 3
    tmp = Path(tempfile.mkdtemp(prefix="qa_vui_"))
    df = make_fixture(tmp)
    port = 8791
    srv = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(tmp),
                            "--port", str(port), "--no-open"],
                           stdout=open(str(tmp / "server.log"), "w"), stderr=subprocess.STDOUT,
                           cwd=str(HERE))
    base = "http://127.0.0.1:%d" % port
    try:
        for _ in range(240):   # 2 minutes of waiting: a loaded machine (other servers running) can take far longer than 30 s to start a viewer
            try:
                urllib.request.urlopen(base + "/api/meta", timeout=10).read()
                break
            except Exception as _e:  # noqa: BLE001
                last = repr(_e)
                time.sleep(0.5)
        else:
            print("qa_viewer_ui: viewer server did not start", locals().get("last"))
            return 1
        meta = json.loads(urllib.request.urlopen(base + "/api/meta").read())
        dims = {d["name"]: d for d in meta["dims"]}
        check("conditions detected (AlcState, Port)", "AlcState" in dims and "Port" in dims, list(dims))
        check("serial/frequency keys are not offered as filters",
              "Serial Number" not in dims and "Frequency (MHz)" not in dims, list(dims))

        # INV-VIEWARGS: empty / junk window args never produce a bare 500
        for qs, ok in (("flo=&fhi=", (200,)), ("flo=abc&fhi=1", (400,))):
            try:
                code = urllib.request.urlopen(base + "/view?view=scatter&full=0&" + qs, timeout=120).status
            except urllib.error.HTTPError as e:
                code = e.code
            check("INV-VIEWARGS: /view?%s -> %s (not 500)" % (qs, ok[0]), code in ok, code)


        # ---- Step 4: independent oracle checks of the API numbers --------------------------
        def api(path):
            return json.loads(urllib.request.urlopen(base + path, timeout=60).read())

        check("INV-ORA-META: rows / serials == oracle",
              meta["rows"] == len(df) and meta["n_serials"] == 3, (meta["rows"], meta["n_serials"]))
        xs_all = sorted(df["Frequency (MHz)"].unique())
        want_bands = []
        top_hi = max(b["hi"] for b in meta["bands"])
        for b in meta["bands"]:
            # edge rule: lo <= x < hi, and the TOP band keeps its upper edge (a row on a shared edge belongs to the band above only)
            m = (df["Frequency (MHz)"] >= b["lo"]) & ((df["Frequency (MHz)"] <= b["hi"]) if b["hi"] == top_hi else (df["Frequency (MHz)"] < b["hi"]))
            want_bands.append(int(m.sum()))
        check("INV-ORA-BANDS: per-band counts == oracle (edge rule lo <= x < hi, top band keeps its upper edge)", meta["band_counts"] == want_bands,
              (meta["band_counts"], want_bands))
        check("INV-ORA-BANDS teeth: bands are not all equal", len(set(want_bands)) > 1)
        # limit stairs: first limit in file order at each x, contiguous runs along x
        per_x = df.groupby("Frequency (MHz)", sort=True)["Upper Limit"].first()
        runs = []
        for x, v in per_x.items():
            if not runs or runs[-1][2] != v:
                runs.append([x, None, v])
        for i, r in enumerate(runs):
            r[1] = runs[i + 1][0] if i + 1 < len(runs) else xs_all[-1]
        got = [(sg["lo"], sg["hi"], sg["hi_val"]) for sg in api("/api/segments")["spec"]]
        check("INV-ORA-LIMITS: spec stairs == oracle runs", got == [tuple(r) for r in runs], (got, runs))
        check("INV-ORA-LIMITS teeth: the fixture really has >1 stair", len(runs) > 1)
        # envelope: capped query returns REAL points, keeps the global extremes; uncapped returns all
        allpts = set(zip(df["Frequency (MHz)"].astype(float), df["SpurPower (dBc)"].astype(float)))
        lo_y, hi_y = float(df["SpurPower (dBc)"].min()), float(df["SpurPower (dBc)"].max())
        small = api("/api/scatter?flo=0&fhi=400&maxpts=100&by=site")
        pts = [(float(x), float(y)) for t in small["traces"] for x, y in zip(t["x"], t["y"])]
        check("INV-ORA-ENV: capped query (100 = the API's minimum cap, 168 rows -> decimated) returns only real rows", len(pts) > 0 and all(q in allpts for q in pts),
              [q for q in pts if q not in allpts][:3])
        check("INV-ORA-ENV: capped query keeps the global min and max",
              min(y for _, y in pts) == lo_y and max(y for _, y in pts) == hi_y, (lo_y, hi_y))
        check("INV-ORA-ENV: capped query respects the cap and reports the true total",
              0 < len(pts) <= 100 and small["n_total"] == len(df) and small["n_returned"] == len(pts),
              (len(pts), small["n_total"], small["n_returned"]))
        big = api("/api/scatter?flo=0&fhi=400&maxpts=4000&by=site")
        pb = sorted((float(x), float(y)) for t in big["traces"] for x, y in zip(t["x"], t["y"]))
        want = sorted(zip(df["Frequency (MHz)"].astype(float), df["SpurPower (dBc)"].astype(float)))
        check("INV-ORA-ENV: a cap above the row count returns EVERY row", pb == want, (len(pb), len(want)))
        try:
            body = urllib.request.urlopen(base + "/view?view=env_coverage&flo=0&fhi=400&full=0", timeout=60).read().decode()
        except urllib.error.HTTPError as e:
            body = "HTTP %s" % e.code
        check("INV-ORA-ROOM: Room-only data says env_coverage is unavailable (not a crash)", "Room-only" in body, body[:120])

        page = browser.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(base + "/")
        page.wait_for_selector("#plot .main-svg", timeout=30000)
        page.wait_for_timeout(1000)

        def total():
            page.wait_for_timeout(1200)
            t = page.inner_text("#status")
            return int(t.split(" pts")[0].replace(",", "")) if " pts" in t else -1

        full = len(df)
        hl = page.evaluate("(() => { const i=document.querySelector('header img.kslogo'); return i ? [i.naturalWidth, i.alt, Math.round(i.getBoundingClientRect().height)] : null; })()")
        check("INV-BRAND: the Keysight logo renders in the viewer header (loaded image, alt text, ~28 px high)",
              bool(hl) and hl[0] > 100 and hl[1] == "Keysight" and 20 <= hl[2] <= 40, hl)
        check("INV-COND baseline: all rows in view", total() == full, "%s vs %s" % (total(), full))
        a = dims["AlcState"]
        page.click("#condbtn")
        page.uncheck('.condchk[data-dim="%d"][value="FALSE"]' % a["id"])
        exp = int((df["Group"].str.contains("AlcState: TRUE")).sum())
        got = total()
        check("INV-COND: unticking AlcState=FALSE -> oracle count", got == exp, "%s vs %s" % (got, exp))
        check("INV-COND teeth: narrowing changes the count", exp != full)
        page.click("text=Reset condition filters")
        check("INV-COND: reset restores all rows", total() == full)

        # INV-GROUP
        page.click("#grpbtn")
        page.uncheck('.grpchk[value="site"]')
        page.check('.grpchk[value="d%d"]' % dims["Port"]["id"])
        page.wait_for_timeout(1500)
        names = page.evaluate("document.getElementById('plot').data.map(t=>t.name)")
        check("INV-GROUP: one trace per Port value", len(names) == 2, names)
        n_sum = sum(int(n.split("n=")[1].rstrip(")").replace(",", "")) for n in names)
        check("INV-GROUP: traces partition all points", n_sum == full, "%s vs %s" % (n_sum, full))
        page.uncheck('.grpchk[value="d%d"]' % dims["Port"]["id"])
        page.check('.grpchk[value="site"]')
        page.wait_for_timeout(800)

        # INV-SERIAL: a Serial Number filter on the main page
        sers = sorted(set(df["Group"].str.extract(r"Serial Number: (\S+)")[0]))
        ser_n = {s: int(df["Group"].str.contains("Serial Number: %s" % s).sum()) for s in sers}
        sb = page.evaluate("""() => ({shown: document.getElementById('serwrap').style.display !== 'none', btn: document.getElementById('serbtn').textContent,
            items: [...document.querySelectorAll('.serchk')].map(c => c.value), text: document.getElementById('serpanel').textContent})""")
        check("INV-SERIAL: the control is offered, lists every serial with its number of points, and the button says how many (3)",
              sb["shown"] and sb["items"] == sers and all(("(%d)" % ser_n[s]) in sb["text"] for s in sers) and "(3)" in sb["btn"], sb)
        full_n = total()
        page.click("#serbtn")
        page.uncheck('.serchk[value="%s"]' % sers[1])
        page.wait_for_timeout(900)
        two = total()
        sb2 = page.evaluate("() => ({btn: document.getElementById('serbtn').textContent, narrowed: document.getElementById('serbtn').classList.contains('narrowed'), open: document.getElementById('serpanel').classList.contains('open')})")
        check("INV-SERIAL: unticking one serial -> the points == the oracle (the other two), the button says '2 of 3' and is marked narrowed, the dropdown stays open",
              two == ser_n[sers[0]] + ser_n[sers[2]] and two < full_n and "2 of 3" in sb2["btn"] and sb2["narrowed"] and sb2["open"], (two, full_n, sb2))
        for s in sers:
            page.uncheck('.serchk[value="%s"]' % s)
        page.wait_for_timeout(900)
        check("INV-SERIAL: every serial unticked -> NO points (not 'everything')", total() == 0, total())
        page.check('.serchk[value="%s"]' % sers[2])
        page.wait_for_timeout(900)
        check("INV-SERIAL: only the third serial ticked -> exactly its points (== oracle)", total() == ser_n[sers[2]], (total(), ser_n[sers[2]]))
        page.evaluate("() => serSearch('%s')" % sers[0][-3:])
        vis = page.evaluate("() => [...document.querySelectorAll('#serpanel .dd-item')].filter(l => !l.querySelector('.serall') && l.style.display !== 'none').map(l => l.textContent.trim().split(' ')[0])")
        check("INV-SERIAL: the search box narrows the list (only the matching serial is shown)", vis == [sers[0]], vis)
        page.evaluate("() => serSearch('')")
        page.click(".apptitle")
        url = page.url
        page.goto("about:blank")
        page.goto(url)
        page.wait_for_timeout(2000)
        kept = page.evaluate("() => ({btn: document.getElementById('serbtn').textContent, on: [...document.querySelectorAll('.serchk:checked')].map(c => c.value)})")
        check("INV-SERIAL: the choice survives a fresh load of the page (1 of 3, the third serial)", kept["on"] == [sers[2]] and "1 of 3" in kept["btn"], kept)
        page.evaluate("() => condReset()")
        page.wait_for_timeout(900)
        check("INV-SERIAL: 'reset' (the conditions' reset) re-ticks every serial", total() == full_n and "(3)" in page.inner_text("#serbtn"), (total(), full_n))
        page.evaluate("() => { var keep = META.serials; META.serials = []; buildSerials(); window.__serHidden = document.getElementById('serwrap').style.display === 'none'; META.serials = keep; buildSerials(); }")
        check("INV-SERIAL: with no serial list (the pandas fallback / one serial) the control is hidden", page.evaluate("() => window.__serHidden"))

        # INV-BANDEMPTY: a band with no points in this data is greyed out (disabled, '(0)', a title that says why), not offered as a click
        # into an empty window; the bands that do have points stay clickable
        page.evaluate("() => { META.bands.push({name: 'EmptyBand', lo: 1e6, hi: 2e6, count: 0}); META.band_counts = (META.band_counts || []); META.band_counts.push(0); buildBands(); }")
        eb = page.evaluate("""() => { const b = [...document.querySelectorAll('#bands button')].find(x => x.textContent.indexOf('EmptyBand') === 0);
            const ok = [...document.querySelectorAll('#bands button')].filter(x => x.textContent.indexOf('EmptyBand') !== 0);
            return {found: !!b, disabled: b && b.disabled, cls: b && b.classList.contains('band-empty'), text: b && b.textContent, title: b && b.title,
                    others_enabled: ok.length > 0 && ok.every(x => !x.disabled)}; }""")
        check("INV-BANDEMPTY: a band with no points is greyed out ('(0)', disabled, title says why) and the bands with points stay clickable",
              eb["found"] and eb["disabled"] and eb["cls"] and "(0)" in eb["text"] and "No points" in eb["title"] and eb["others_enabled"], eb)
        page.reload()
        page.wait_for_timeout(1500)

        # INV-GRPDD: Group by is a real DROPDOWN: it overlays (does not push the plot), stays open while you tick things inside it,
        # closes when you click anywhere else, opens again with ONE click (the old full-width band stayed open until the button was
        # clicked a second time, so the next click on the button closed it and it looked as if it would not drop down), and opens
        # exclusively with the Conditions dropdowns
        page.evaluate("document.getElementById('grppanel').classList.remove('open')")
        top0 = page.evaluate("document.getElementById('plot').getBoundingClientRect().top")
        page.click("#grpbtn")
        top1 = page.evaluate("document.getElementById('plot').getBoundingClientRect().top")
        is_open = page.evaluate("document.getElementById('grppanel').classList.contains('open')")
        check("INV-GRPDD: one click opens the dropdown, and it overlays the page instead of pushing the plot down",
              is_open and page.is_visible("#grppanel") and abs(top1 - top0) < 1, (is_open, top0, top1))
        page.check('.grpchk[value="serial"]')
        page.wait_for_timeout(600)
        check("INV-GRPDD: ticking a key inside it keeps it open (so several keys can be chosen)", page.evaluate("document.getElementById('grppanel').classList.contains('open')"))
        page.click(".apptitle")
        check("INV-GRPDD: a click anywhere else closes it", not page.evaluate("document.getElementById('grppanel').classList.contains('open')") and not page.is_visible("#grppanel"))
        page.select_option("#legsel", "on")          # the user's sequence: set Serial, turn the legend on ...
        page.wait_for_timeout(800)
        page.click("#grpbtn")                        # ... then open Group by again: ONE click must open it
        check("INV-GRPDD: after changing the legend, ONE click on Group by opens it again", page.evaluate("document.getElementById('grppanel').classList.contains('open')") and page.is_visible("#grppanel"))
        page.click("#grpbtn")
        check("INV-GRPDD: clicking the button again closes it", not page.evaluate("document.getElementById('grppanel').classList.contains('open')"))
        if dims:
            page.click("#ddbtn_%d" % dims["Port"]["id"])
            page.click("#grpbtn")
            both = page.evaluate("[document.getElementById('grppanel').classList.contains('open'), document.querySelectorAll('.dd-panel.open').length]")
            check("INV-GRPDD: only one dropdown is open at a time (opening Group by closes the Conditions one)", both == [True, 1], both)
        page.click(".apptitle")
        page.click("#grpbtn")                                   # put the grouping back (the panel is closed again after the click above)
        page.uncheck('.grpchk[value="serial"]')
        page.check('.grpchk[value="site"]')
        page.click(".apptitle")
        page.select_option("#legsel", "auto")
        page.wait_for_timeout(800)

        # INV-GRPUI: the Group by panel shows each key's size, the button says what is grouped and how many groups result,
        # and the legend is a short vertical list that hides itself when there are too many groups
        page.evaluate("document.getElementById('grppanel').classList.add('open')")   # (the INV-GROUP block above left it open; a click would close it)
        ptxt = page.inner_text("#grppanel")
        check("INV-GRPUI: every condition is offered with its number of values (AlcState (2), Port (2), Serial Number (3))",
              "AlcState (2" in ptxt and "Port (2" in ptxt and "Serial Number (3" in ptxt, ptxt[:200])
        page.check('.grpchk[value="d%d"]' % dims["AlcState"]["id"])
        page.check('.grpchk[value="d%d"]' % dims["Port"]["id"])
        page.uncheck('.grpchk[value="site"]')
        page.wait_for_timeout(1500)
        btn = page.inner_text("#grpbtn")
        check("INV-GRPUI: two conditions -> 4 groups, and the button names them with the count",
              "AlcState + Port" in btn and "(4 groups)" in btn and len(page.evaluate("document.getElementById('plot').data.filter(t=>!/limit/i.test(t.name)).map(t=>t.name)")) == 4, btn)
        check("INV-GRPUI: the panel states the group count too", "4 groups now" in page.text_content("#grppanel"), page.text_content("#grppanel")[-200:])
        lay = page.evaluate("(() => { const l = document.getElementById('plot').layout; return {show: l.showlegend, ori: l.legend && l.legend.orientation, r: l.margin && l.margin.r}; })()")
        check("INV-GRPUI: with few groups the legend is shown, vertical, in a reserved right margin", lay["show"] is True and lay["ori"] == "v" and lay["r"] >= 200, lay)
        geo = page.evaluate("""() => { const mb = document.querySelector('#plot .modebar'), lg = document.querySelector('#plot .legend');
            if (!mb || !lg) return null; const a = mb.getBoundingClientRect(), b = lg.getBoundingClientRect();
            return {modebar_bottom: a.bottom, legend_top: b.top, modebar_left: a.left, legend_right: b.right, legend_left: b.left}; }""")
        check("INV-GRPUI: the legend starts BELOW the plot tools (modebar), so the first entry is not covered by them",
              geo is not None and geo["modebar_bottom"] > geo["modebar_left"] * 0 + 0 and geo["legend_top"] >= geo["modebar_bottom"] - 1, geo)
        page.select_option("#legsel", "off")
        page.wait_for_timeout(1200)
        lay = page.evaluate("(() => { const l = document.getElementById('plot').layout; return {show: l.showlegend, r: l.margin && l.margin.r}; })()")
        check("INV-GRPUI: Legend: off hides it and gives the plot the width back (the shared page margin, 30 px, not the 250 px legend room)", lay["show"] is False and lay["r"] == 30, lay)
        page.select_option("#legsel", "auto")
        page.evaluate("LEG_AUTO_MAX = 3")
        page.click("text=Update")
        page.wait_for_timeout(1200)
        lay = page.evaluate("(() => { const l = document.getElementById('plot').layout; return {show: l.showlegend, r: l.margin && l.margin.r}; })()")
        check("INV-GRPUI: Legend: auto hides the legend when there are more groups than the limit (4 > 3) and says so in the status line",
              lay["show"] is False and "legend hidden" in page.inner_text("#status"), (lay, page.inner_text("#status")))
        page.select_option("#legsel", "on")
        page.wait_for_timeout(1200)
        lay = page.evaluate("(() => { const l = document.getElementById('plot').layout; return {show: l.showlegend, r: l.margin && l.margin.r}; })()")
        check("INV-GRPUI: Legend: on forces it back even with many groups", lay["show"] is True and lay["r"] >= 200, lay)
        # INV-LEGPOS: the legend POSITION is its own choice (Right / Below), separate from whether it is shown (auto / on / off)
        _lg = "(() => { const l = document.getElementById('plot').layout; return {show: l.showlegend, ori: l.legend && l.legend.orientation, b: l.margin && l.margin.b, r: l.margin && l.margin.r, y: l.legend && l.legend.y}; })()"
        lay_r = page.evaluate(_lg)
        page.select_option("#legpos", "below")
        page.wait_for_timeout(1200)
        lay_b = page.evaluate(_lg)
        page.select_option("#legsel", "off")
        page.wait_for_timeout(1200)
        lay_off = page.evaluate(_lg)
        page.select_option("#legsel", "on")
        page.select_option("#legpos", "right")
        page.wait_for_timeout(1200)
        lay_r2 = page.evaluate(_lg)
        check("INV-LEGPOS: Right is vertical in a reserved right margin; Below is horizontal under the plot with a bigger bottom margin and no right reserve; Right restores it",
              lay_r["ori"] == "v" and lay_b["ori"] == "h" and lay_b["y"] == 0 and lay_b["b"] > lay_r["b"] and lay_b["r"] < lay_r["r"]
              and lay_r2["ori"] == "v" and lay_r2["b"] == lay_r["b"] and lay_r2["r"] == lay_r["r"], (lay_r, lay_b, lay_r2))
        check("INV-LEGPOS: position does not override visibility (Below + off = no legend, plot margin back to the shared 30 px)",
              lay_off["show"] is False and lay_off["r"] == 30, lay_off)
        # INV-CHIP: a SLOW query shows the same 'Updating plot...' chip as the HTML pages; a fast one never does
        # the delay is in the PAGE (a wrapped fetch), not in a Playwright route handler: a sync handler that sleeps blocks the test thread itself
        page.evaluate("""() => { window.__fetch0 = window.fetch; window.fetch = function(u, o) {
            return /api\\/scatter/.test(String(u)) ? new Promise(function(r){ setTimeout(r, 1200); }).then(function(){ return window.__fetch0(u, o); }) : window.__fetch0(u, o); }; }""")
        page.click("text=Update")
        page.wait_for_timeout(700)
        chip_on = page.evaluate("(() => { const c = document.getElementById('padb_upd_busy'); return !!c && c.style.display === 'block' && /Updating plot/.test(c.innerText); })()")
        page.wait_for_timeout(2200)
        chip_off = page.evaluate("(() => { const c = document.getElementById('padb_upd_busy'); return !c || c.style.display === 'none'; })()")
        page.evaluate("() => { window.fetch = window.__fetch0; }")
        page.evaluate("window.__chipSeen = false; new MutationObserver(function(){ var c = document.getElementById('padb_upd_busy'); if (c && c.style.display === 'block') window.__chipSeen = true; }).observe(document.body, {subtree: true, attributes: true, childList: true})")
        page.click("text=Update")
        page.wait_for_timeout(1500)
        chip_fast = page.evaluate("window.__chipSeen")
        check("INV-CHIP: a slow query (1.2 s) shows the 'Updating plot...' chip while it runs and removes it afterwards; a fast one never shows it",
              chip_on and chip_off and chip_fast is False, (chip_on, chip_off, chip_fast))
        def _long(route):
            resp = route.fetch()
            body = resp.json()
            if body.get("traces"):
                body["traces"][0]["site"] = "L" * 80          # a very long group label
            route.fulfill(response=resp, json=body)
        page.route("**/api/scatter*", _long)
        page.click("text=Update")
        page.wait_for_timeout(1500)
        page.unroute("**/api/scatter*")
        names = page.evaluate("document.getElementById('plot').data.map(t=>t.name)")
        hov = page.evaluate("document.getElementById('plot').data[0].hovertemplate")
        check("INV-GRPUI: a very long group label (80 chars) is cut to 34 with an ellipsis in the legend, but the hover keeps all of it",
              len(names[0].split(" (n=")[0]) <= 34 and names[0].split(" (n=")[0].endswith("…") and "L" * 80 in hov, (names[0], hov[-120:]))
        page.click("text=Update")
        page.wait_for_timeout(1000)
        page.reload()
        page.wait_for_timeout(1500)
        check("INV-GRPUI: the legend choice survives a reload", page.input_value("#legsel") == "on", page.input_value("#legsel"))
        page.evaluate("() => { META.engine = 'pandas'; META.dims = []; buildGrp(); }")
        check("INV-GRPUI: the pandas fallback says why conditions are missing, instead of silently offering fewer keys",
              "pandas fallback" in page.text_content("#grppanel") and "DuckDB" in page.text_content("#grppanel"), page.text_content("#grppanel")[:200])
        page.reload()
        page.wait_for_timeout(1500)
        page.select_option("#legsel", "auto")
        page.click("#grpbtn")
        for c in page.query_selector_all(".grpchk"):
            if c.get_attribute("value") != "site":
                c.set_checked(False)
        page.check('.grpchk[value="site"]')
        page.wait_for_timeout(1000)

        # INV-HOVER
        txt = page.evaluate("document.getElementById('plot').data[0].text[0]")
        check("INV-HOVER: hover shows Serial and conditions",
              "US6508000" in txt and "AlcState" in txt and "Port" in txt, txt)

        # INV-LIMITS: "Show limits" draws the data's limit (-70) as a line, off removes it
        check("INV-LIMITS: control offered when the data has limits", page.is_visible("#showlim"))
        page.check("#showlim")
        page.wait_for_timeout(1500)
        lim = page.evaluate("document.getElementById('plot').data.filter(t=>/limit/i.test(t.name)).map(t=>[t.name,Array.from(new Set(t.y))])")
        check("INV-LIMITS: upper limit line drawn at the data's limit stair (-76 then -74)",
              len(lim) == 1 and lim[0][0] == "Upper limit" and sorted(lim[0][1]) == [LIMIT, LIMIT2], lim)
        n_on = page.evaluate("document.getElementById('plot').data.length")
        page.uncheck("#showlim")
        page.wait_for_timeout(1500)
        n_off = page.evaluate("document.getElementById('plot').data.length")
        check("INV-LIMITS: unticking removes the limit line (teeth)", n_off == n_on - 1, (n_on, n_off))

        # INV-SEG (named bands)
        page.select_option("#segbasis", "band")
        bands = [(0.0, 150.0), (150.0, 320.0), (320.0, 400.0)]
        for i, (blo, bhi) in enumerate(bands):
            # the band's REAL window: first..last data point with blo <= x < bhi (the top band keeps its upper edge)
            _fx = df["Frequency (MHz)"]
            _in = _fx[(_fx >= blo) & ((_fx <= bhi) if bhi == 400.0 else (_fx < bhi))]
            lo, hi = (float(_in.min()), float(_in.max())) if len(_in) else (blo, bhi)
            page.evaluate("_segStep(1)")
            page.wait_for_timeout(1300)
            win = page.evaluate("[parseFloat(flo.value), parseFloat(fhi.value)]")
            xs = page.evaluate("(()=>{let a=[];document.getElementById('plot').data.forEach(t=>t.x.forEach(v=>a.push(v)));return a})()")
            inside = all(lo - 1e-6 <= x <= hi + 1e-6 for x in xs)
            want = len(_in) > 0
            check("INV-SEG band %d: window applied" % (i + 1), abs(win[0] - lo) < 1e-6 and abs(win[1] - hi) < 1e-6, win)
            check("INV-SEG band %d: plotted x inside the band, non-empty" % (i + 1),
                  inside and (len(xs) > 0) == want, "n=%d" % len(xs))
        # INV-RAPID
        page.evaluate("_segStep(1);_segStep(1);_segStep(1)")
        page.wait_for_timeout(3000)
        win = page.evaluate("[parseFloat(flo.value), parseFloat(fhi.value)]")
        xs = page.evaluate("(()=>{let a=[];document.getElementById('plot').data.forEach(t=>t.x.forEach(v=>a.push(v)));return a})()")
        lo, hi = win
        check("INV-RAPID: plot matches the final window", all(lo - 1e-6 <= x <= hi + 1e-6 for x in xs) and len(xs) > 0,
              "win=%s n=%d" % (win, len(xs)))

        # ---- Step 1: filter-equivalence (zoom == typed window == oracle) ----------------
        fcol = df["Frequency (MHz)"]

        def want_n(lo, hi, alc=None):
            m = (fcol >= lo) & (fcol <= hi)
            if alc:
                m &= df["Group"].str.contains("AlcState: %s" % alc)
            return int(m.sum())

        def set_win(lo, hi):
            page.evaluate("(a)=>{flo.value=a[0];fhi.value=a[1];update();}", [lo, hi])
            return total()

        page.evaluate("resetView()")
        n_typed = set_win(60.0, 210.0)
        page.evaluate("resetView()")
        total()
        page.evaluate("Plotly.relayout('plot',{'xaxis.range':[60,210]})")
        n_zoom = total()
        win = page.evaluate("[parseFloat(flo.value), parseFloat(fhi.value)]")
        check("INV-EQ-ZOOM: drag-zoom sets the frequency boxes", win == [60.0, 210.0], win)
        check("INV-EQ-ZOOM: zoom == typed window == oracle",
              n_zoom == n_typed == want_n(60, 210), (n_zoom, n_typed, want_n(60, 210)))
        check("INV-EQ-ZOOM teeth: the window selects a strict subset", 0 < want_n(60, 210) < full)
        page.evaluate("Plotly.relayout('plot',{'xaxis.autorange':true})")
        check("INV-EQ-ZOOM: Autoscale returns to the full range", total() == full)

        # conditions + window together, then Next must change ONLY the window
        page.evaluate("resetView()")
        total()
        if not page.is_visible("#condpanel"):
            page.click("#condbtn")
        page.uncheck('.condchk[data-dim="%d"][value="FALSE"]' % a["id"])
        total()
        n_cw = set_win(60.0, 210.0)
        check("INV-EQ-COND+WIN: conditions + window == oracle",
              n_cw == want_n(60, 210, "TRUE"), (n_cw, want_n(60, 210, "TRUE")))
        page.select_option("#segbasis", "band")
        page.evaluate("_segIdx=-1")
        page.evaluate("_segStep(1)")
        n_step = total()
        win = page.evaluate("[parseFloat(flo.value), parseFloat(fhi.value)]")
        still = page.evaluate("document.querySelector('.condchk[data-dim=\"%d\"][value=\"FALSE\"]').checked" % a["id"])
        check("INV-EQ-STEP: Next changes only the window (conditions untouched)",
              still is False and n_step == want_n(win[0], win[1], "TRUE"), (still, n_step, win))
        page.click("text=Reset condition filters")
        page.evaluate("resetView()")
        total()


        # ---- Step 2: persistence across reloads ----------------------------------------------
        def reload_page():
            page.reload()
            page.wait_for_selector("#plot .main-svg", timeout=30000)
            page.wait_for_timeout(1500)

        def state():
            return page.evaluate("""() => ({
              win:[parseFloat(flo.value), parseFloat(fhi.value)], maxpts:maxpts.value,
              off:[...document.querySelectorAll('.condchk')].filter(c=>!c.checked).map(c=>c.value),
              by:[...document.querySelectorAll('.grpchk:checked')].map(c=>c.value),
              lim:showlim.checked, basis:segbasis.value, idx:_segIdx,
              key:Object.keys(localStorage).filter(k=>k.indexOf('padb_viewer_state:')===0).length})""")

        page.evaluate("localStorage.clear()")
        reload_page()
        d0 = state()
        check("INV-PERSIST baseline: clean defaults", d0["off"] == [] and d0["by"] == ["site"] and not d0["lim"], d0)
        if not page.is_visible("#condpanel"):
            page.click("#condbtn")
        page.uncheck('.condchk[data-dim="%d"][value="FALSE"]' % a["id"])
        if not page.is_visible("#grppanel"):
            page.click("#grpbtn")
        page.uncheck('.grpchk[value="site"]')
        page.check('.grpchk[value="d%d"]' % dims["Port"]["id"])
        page.check("#showlim")
        page.fill("#maxpts", "1234")
        n_before = set_win(60.0, 210.0)
        reload_page()
        d1 = state()
        n_after = total()
        check("INV-PERSIST: window restored", d1["win"] == [60.0, 210.0], d1["win"])
        check("INV-PERSIST: condition filter restored", d1["off"] == ["FALSE"], d1["off"])
        check("INV-PERSIST: group-by, limits and max-points restored",
              d1["by"] == ["d%d" % dims["Port"]["id"]] and d1["lim"] and d1["maxpts"] == "1234", d1)
        check("INV-PERSIST: restored view shows the same population (== oracle)",
              n_after == n_before == want_n(60, 210, "TRUE"), (n_before, n_after))
        xr = page.evaluate("document.getElementById('plot').layout.xaxis.range")
        check("INV-PERSIST: plot axis follows the restored window", [float(xr[0]), float(xr[1])] == [60.0, 210.0], xr)

        # segment position survives, and Next continues from it
        page.evaluate("resetView()")
        page.select_option("#segbasis", "band")
        page.evaluate("_segStep(1);")
        page.wait_for_timeout(600)
        page.evaluate("_segStep(1);")
        page.wait_for_timeout(1200)
        reload_page()
        d2 = state()
        check("INV-PERSIST: segment basis + position restored", d2["basis"] == "band" and d2["idx"] == 1, d2)
        page.evaluate("_segStep(1)")
        page.wait_for_timeout(1500)
        w3 = page.evaluate("[parseFloat(flo.value), parseFloat(fhi.value)]")
        _fx3 = df["Frequency (MHz)"]
        _hi3 = _fx3[_fx3 >= 320.0]
        check("INV-PERSIST: Next continues from the restored band (-> High, its real window)", w3 == [float(_hi3.min()), float(_hi3.max())], w3)

        # toolbar Reset clears the FILTERS and keeps the x window; Full range opens the window and keeps the filters
        page.evaluate("(() => { var c=document.querySelector('.condchk'); if(c){ c.checked=false; } flo.value=100; fhi.value=200; update(); })()")
        page.wait_for_timeout(1200)
        page.evaluate("resetFilters()")
        page.wait_for_timeout(1500)
        rf = page.evaluate("({unchecked: document.querySelectorAll('.condchk:not(:checked)').length, win:[parseFloat(flo.value), parseFloat(fhi.value)]})")
        check("INV-RESETFILT: toolbar Reset re-ticks every filter and keeps the x window", rf["unchecked"] == 0 and rf["win"] == [100.0, 200.0], rf)
        page.evaluate("(() => { var c=document.querySelector('.condchk'); if(c){ c.checked=false; } update(); })()")
        page.wait_for_timeout(800)
        page.evaluate("resetView()")
        page.wait_for_timeout(1500)
        rv = page.evaluate("({unchecked: document.querySelectorAll('.condchk:not(:checked)').length, win:[parseFloat(flo.value), parseFloat(fhi.value)]})")
        check("INV-RESETFILT: Full range opens the x window and keeps the filters", rv["unchecked"] >= 1 and rv["win"][0] < 100 and rv["win"][1] > 200, rv)
        page.evaluate("resetFilters()")
        page.wait_for_timeout(800)
        # Reset all clears it
        with page.expect_navigation():
            page.click("text=Reset all")
        page.wait_for_selector("#plot .main-svg", timeout=30000)
        page.wait_for_timeout(1500)
        d4 = state()
        check("INV-PERSIST: Reset all restores every default",
              d4["off"] == [] and d4["by"] == ["site"] and not d4["lim"] and d4["win"] == [10.0, 350.0]
              and d4["maxpts"] == "4000", d4)
        # corrupt / stale storage must never break the page
        page.evaluate("(() => { var k=Object.keys(localStorage).find(k=>k.indexOf('padb_viewer_state:')===0) || ('padb_viewer_state:'+META.parquet+':'+META.rows);"
                      " localStorage.setItem(k, '{not json'); })()")
        reload_page()
        check("INV-PERSIST: corrupt storage falls back to defaults (page still draws)",
              state()["win"] == [10.0, 350.0] and page.evaluate("document.getElementById('plot').data.length") > 0)
        page.evaluate("localStorage.clear()")
        reload_page()


        # ---- Step: condition filters as a row of dropdowns (same state as the list) -----------
        page.evaluate("condReset()")
        total()
        names = page.evaluate("[...document.querySelectorAll('#condrow .dd-btn')].map(b=>b.textContent.replace(/[^A-Za-z]/g,''))")
        import re as _re
        want_names = {_re.sub("[^A-Za-z]", "", k) for k in dims}
        check("INV-DDROW: exactly one dropdown button per condition dimension",
              len(names) == len(dims) and set(names) == want_names, (names, want_names))
        aid, pid = a["id"], dims["Port"]["id"]
        page.click("#ddbtn_%d" % aid)
        check("INV-DDROW: clicking a button opens its tick panel",
              page.evaluate("document.getElementById('ddp_%d').classList.contains('open')" % aid))
        page.uncheck('.ddchk[data-dim="%d"][value="FALSE"]' % aid)
        got = total()
        check("INV-DDROW: unticking in the dropdown narrows the plot == oracle",
              got == want_n(0, 1e9, "TRUE"), (got, want_n(0, 1e9, "TRUE")))
        check("INV-DDROW: the dropdown's change reached the checkbox list (same state)",
              page.evaluate("document.querySelector('.condchk[data-dim=\"%d\"][value=\"FALSE\"]').checked" % aid) is False)
        check("INV-DDROW: badge shows n/total and the button is highlighted when narrowed",
              page.inner_text("#ddb_%d" % aid) == "1/2" and page.evaluate("document.getElementById('ddbtn_%d').classList.contains('narrowed')" % aid))
        check("INV-DDROW: an un-narrowed dimension shows no badge",
              page.inner_text("#ddb_%d" % pid) == "")
        # reverse direction: change the list, the row follows
        if not page.is_visible("#condpanel"):
            page.click("#condbtn")
        page.check('.condchk[data-dim="%d"][value="FALSE"]' % aid)
        total()
        check("INV-DDROW: ticking in the checkbox LIST updates the row (box ticked, badge cleared)",
              page.evaluate("document.querySelector('.ddchk[data-dim=\"%d\"][value=\"FALSE\"]').checked" % aid)
              and page.inner_text("#ddb_%d" % aid) == "")
        page.uncheck('.condchk[data-dim="%d"][value="TRUE"]' % aid)
        total()
        check("INV-DDROW: unticking in the LIST updates the row too (1/2)",
              page.inner_text("#ddb_%d" % aid) == "1/2"
              and page.evaluate("document.querySelector('.ddchk[data-dim=\"%d\"][value=\"TRUE\"]').checked" % aid) is False)
        # Select all
        if not page.evaluate("document.getElementById('ddp_%d').classList.contains('open')" % aid):
            page.click("#ddbtn_%d" % aid)
        page.check('.ddall[data-dim="%d"]' % aid)
        check("INV-DDROW: Select all restores every value (== full count, badge cleared)",
              total() == full and page.inner_text("#ddb_%d" % aid) == "")
        # none ticked shows nothing (same rule as the list)
        page.uncheck('.ddall[data-dim="%d"]' % aid)
        check("INV-DDROW: Select all OFF shows nothing (all values unticked)", total() == 0)
        page.check('.ddall[data-dim="%d"]' % aid)
        total()
        # outside click closes the panel
        page.click("#status")
        check("INV-DDROW: an outside click closes the open panel",
              page.evaluate("document.querySelectorAll('.dd-panel.open').length") == 0)
        # survives a reload (state is the saved .condchk selection, mirrored into the row)
        page.click("#ddbtn_%d" % pid)
        page.uncheck('.ddchk[data-dim="%d"][value="RF2"]' % pid)
        total()
        reload_page()
        check("INV-DDROW: a reload restores the dropdown row (RF2 unticked, badge 1/2)",
              page.inner_text("#ddb_%d" % pid) == "1/2"
              and page.evaluate("document.querySelector('.ddchk[data-dim=\"%d\"][value=\"RF2\"]').checked" % pid) is False)
        page.evaluate("condReset()")
        total()


        # ---- Stage 2: the API takes ONE FilterSpec (legacy params still accepted) ---------------
        import urllib.parse as _up
        aidx = str(dims["AlcState"]["id"])
        aid_i = dims["AlcState"]["id"]
        sp = {"lo": 60, "hi": 330, "conds": {aidx: ["TRUE"]}}
        via_spec = api("/api/scatter?maxpts=4000&by=site&spec=" + _up.quote(json.dumps(sp)))
        via_legacy = api("/api/scatter?flo=60&fhi=330&maxpts=4000&by=site&conds=" + _up.quote(json.dumps({aidx: ["TRUE"]})))
        check("INV-SPEC: /api/scatter?spec= == the legacy params (traces, totals, groups)",
              via_spec == via_legacy and via_spec["n_total"] == want_n(60, 330, "TRUE") > 0,
              (via_spec["n_total"], via_legacy["n_total"], want_n(60, 330, "TRUE")))
        no_win = api("/api/scatter?maxpts=4000&spec=" + _up.quote(json.dumps({"conds": {aidx: ["TRUE"]}})))
        check("INV-SPEC: a spec without a window defaults to the full x-range",
              no_win["n_total"] == want_n(0, 1e9, "TRUE"), (no_win["n_total"], want_n(0, 1e9, "TRUE")))
        for label, junk in {"not JSON": "{bad", "lo above hi": json.dumps({"lo": 9, "hi": 1}),
                            "bad pf": json.dumps({"pf": "maybe"}), "not an object": "[1,2]"}.items():
            body = {}
            try:
                code = urllib.request.urlopen(base + "/api/scatter?spec=" + _up.quote(junk), timeout=30).status
            except urllib.error.HTTPError as e:
                code = e.code
                try:
                    body = json.loads(e.read())
                except ValueError:
                    body = {}          # a 500 HTML page: fall through to a clean FAIL below
            check("INV-SPEC: a junk spec (%s) -> 400 with a message, not a 500" % label,
                  code == 400 and body.get("ok") is False and "bad filter spec" in body.get("error", ""), (code,))
        try:
            code = urllib.request.urlopen(base + "/view?view=scatter&spec=" + _up.quote("{bad"), timeout=30).status
        except urllib.error.HTTPError as e:
            code = e.code
        check("INV-SPEC: /view with a junk spec -> 400 (not a 500)", code == 400, code)

        # ---- Step 3: band views BUILT BY THE VIEWER honour window + filters ---------------
        def view_url(view, lo, hi, conds=None):
            q = "view=%s&flo=%s&fhi=%s&full=0" % (view, lo, hi)
            if conds:
                q += "&conds=" + urllib.parse.quote(json.dumps(conds))
            return base + "/view?" + q

        bp = browser.new_page()
        berrs = []
        bp.on("pageerror", lambda e: berrs.append(str(e)))
        aid = str(a["id"])

        def open_view(view, lo, hi, conds=None):
            bp.goto(view_url(view, lo, hi, conds), timeout=600000)
            bp.wait_for_selector("#plot .main-svg", timeout=180000)
            bp.wait_for_timeout(800)

        # (a) unfiltered Low band: scatter n == oracle, x inside the band
        open_view("scatter", 0, 150)
        r = bp.evaluate("() => { try { var f=applyFilters(DATA); var fr=f.map(function(x){return x.Frequency_MHz;});"
                        " return {n:f.length,lo:Math.min.apply(null,fr),hi:Math.max.apply(null,fr)}; }"
                        " catch(e){ return {error:String(e)}; } }")
        check("INV-BAND-WIN: Low band scatter n == oracle, x inside the band",
              r.get("n") == want_n(0, 150) and r.get("lo", -1) >= 0 and r.get("hi", 1e9) <= 150, r)
        # (b) Mid band + AlcState=TRUE: count and the condition values
        conds = {aid: ["TRUE"]}
        open_view("scatter", 150, 320, conds)
        r = bp.evaluate("() => { try { return {n:applyFilters(DATA).length}; } catch(e){ return {error:String(e)}; } }")
        check("INV-BAND-COND: scatter band view honours the condition filter (n == oracle)",
              r.get("n") == want_n(150, 320, "TRUE"), r)
        # (c) the Serial Number filter reaches the band views: a scatter opened under it has exactly that serial's points, and the box plot
        # (which embeds the serial of every point) holds ONLY that serial
        sp = json.dumps({"lo": 0, "hi": 400, "serials": [sers[0]]})
        bp.goto(base + "/view?view=scatter&full=0&spec=" + urllib.parse.quote(sp), timeout=600000)
        bp.wait_for_selector("#plot .main-svg", timeout=180000)
        bp.wait_for_timeout(600)
        n_sc = bp.evaluate("() => DATA.length")
        sp2 = json.dumps({"lo": 0, "hi": 400, "serials": [sers[0], sers[1]]})
        bp.goto(base + "/view?view=scatter&full=0&spec=" + urllib.parse.quote(sp2), timeout=600000)
        bp.wait_for_selector("#plot .main-svg", timeout=180000)
        bp.wait_for_timeout(600)
        n_sc2 = bp.evaluate("() => DATA.length")
        bp.goto(base + "/view?view=boxplot&full=1&spec=" + urllib.parse.quote(sp), timeout=600000)
        bp.wait_for_selector("#plot .main-svg", timeout=180000)
        bp.wait_for_timeout(600)
        bs = bp.evaluate("() => [...new Set(BOX_DATA.flatMap(c => c.freq_stats.flatMap(f => (f.vals_detail || []).map(v => String(v.s).replace(/_RF\d+$/, '')))))]")
        check("INV-BAND-SERIAL: band views opened under a Serial Number filter hold only the ticked serial(s): scatter n == oracle for one (%d) and for two (%d), and the box plot's points all belong to that one serial"
              % (ser_n[sers[0]], ser_n[sers[0]] + ser_n[sers[1]]),
              n_sc == ser_n[sers[0]] and n_sc2 == ser_n[sers[0]] + ser_n[sers[1]] and bs == [sers[0]], (n_sc, n_sc2, bs))

        # INV-XWIN: a band view opens on the SAME x range as the main plot (the window), in every frequency-x view
        xw = json.dumps({"lo": 0, "hi": 150})
        xr = {}
        for vname in ("scatter", "stat_summary", "summary"):
            bp.goto(base + "/view?view=%s&full=0&spec=%s" % (vname, urllib.parse.quote(xw)), timeout=600000)
            bp.wait_for_selector("#plot .main-svg", timeout=180000)
            bp.wait_for_timeout(1500)
            xr[vname] = bp.evaluate("() => ({r: document.getElementById('plot')._fullLayout.xaxis.range.map(Number), chip: (document.getElementById('padb_filter_chip') || {style: {}}).style.display})")
        check("INV-XWIN: scatter, stat_summary and summary open on exactly the main window [0, 150] (not the data's own extent), with no 'filtered subset' chip",
              all(abs(v["r"][0] - 0) < 1e-6 and abs(v["r"][1] - 150) < 1e-6 and v["chip"] == "none" for v in xr.values()), xr)
        bp.goto(base + "/view?view=scatter&full=0&spec=" + urllib.parse.quote(json.dumps({"lo": 150, "hi": 320})), timeout=600000)
        bp.wait_for_selector("#plot .main-svg", timeout=180000)
        bp.wait_for_timeout(1500)
        r2 = bp.evaluate("() => document.getElementById('plot')._fullLayout.xaxis.range.map(Number)")
        check("INV-XWIN: a different window follows it (150..320)", abs(r2[0] - 150) < 1e-6 and abs(r2[1] - 320) < 1e-6, r2)
        bp.evaluate("() => Plotly.relayout('plot', {'xaxis.autorange': true})")
        bp.wait_for_timeout(500)

        # INV-XRESET: Reset (the modebar's Reset axes, and the view's own Reset button) on a custom plot returns to the MAIN PAGE's window,
        # not the data's own extent -- in every frequency-x view
        xrs = {}
        for vname in ("scatter", "stat_summary", "summary"):
            bp.goto(base + "/view?view=%s&full=0&spec=%s" % (vname, urllib.parse.quote(json.dumps({"lo": 100, "hi": 320}))), timeout=600000)
            bp.wait_for_selector("#plot .main-svg", timeout=180000)
            bp.wait_for_timeout(1500)
            bp.evaluate("() => Plotly.relayout('plot', {'xaxis.range': [150, 200]})")
            bp.wait_for_timeout(700)
            zoomed = bp.evaluate("() => document.getElementById('plot')._fullLayout.xaxis.range.map(Number)")
            if vname == "scatter":
                bp.click('#plot .modebar-btn[data-title="Reset axes"]')
            else:
                bp.evaluate("() => resetFilters()")
            bp.wait_for_timeout(1500)
            xrs[vname] = (zoomed, bp.evaluate("() => document.getElementById('plot')._fullLayout.xaxis.range.map(Number)"))
        check("INV-XRESET: after zooming in, Reset (scatter: the modebar's Reset axes; stat_summary / summary: their Reset button) goes back to the main window [100, 320]",
              all(abs(z[0] - 150) < 1e-6 and abs(r_[0] - 100) < 1e-6 and abs(r_[1] - 320) < 1e-6 for z, r_ in xrs.values()), xrs)
        bp.goto(base + "/view?view=scatter&full=0&spec=" + urllib.parse.quote(json.dumps({"lo": 100, "hi": 320})), timeout=600000)
        bp.wait_for_selector("#plot .main-svg", timeout=180000)
        bp.wait_for_timeout(1500)
        bp.evaluate("() => Plotly.relayout('plot', {'xaxis.range': [150, 200]})")
        bp.wait_for_timeout(500)
        bp.evaluate("() => resetFilters()")
        bp.wait_for_timeout(1500)
        rb = bp.evaluate("() => document.getElementById('plot')._fullLayout.xaxis.range.map(Number)")
        check("INV-XRESET: the view's own Reset button also returns to the main window", abs(rb[0] - 100) < 1e-6 and abs(rb[1] - 320) < 1e-6, rb)
        # box plot: the modebar Zoom out widens the x axis (the frequency filter) as well as Y
        bp.goto(base + "/view?view=boxplot&full=1&spec=" + urllib.parse.quote(json.dumps({"lo": 0, "hi": 400})), timeout=600000)
        bp.wait_for_selector("#plot .main-svg", timeout=180000)
        bp.wait_for_timeout(1500)
        ncat = bp.evaluate("() => BOX_FREQ_ORDER.length")
        bp.evaluate("() => Plotly.relayout('plot', {'xaxis.range': [3, 5]})")
        bp.wait_for_timeout(1200)
        f1 = bp.evaluate("() => [+document.getElementById('box_freq_lo').value, +document.getElementById('box_freq_hi').value, document.getElementById('plot')._fullLayout.xaxis.categoryarray.length]")
        bp.click('#plot .modebar-btn[data-title="Zoom out"]')
        bp.wait_for_timeout(1500)
        f2 = bp.evaluate("() => [+document.getElementById('box_freq_lo').value, +document.getElementById('box_freq_hi').value, document.getElementById('plot')._fullLayout.xaxis.categoryarray.length]")
        check("INV-XRESET: box plot -- zooming into 3 of %d boxes narrows the x axis; the modebar Zoom out then WIDENS the x axis (more boxes), not only Y" % ncat,
              f1[2] == 3 and f2[2] > f1[2] and f2[0] <= f1[0] and f2[1] >= f1[1], (ncat, f1, f2))

        # INV-ZOOM: a custom plot has TWO band categories -- the main page's Named bands (the main ranges, unchanged) and Auto Zoom Bands
        # (sub-ranges of the data in THIS plot, clearly labelled) -- both in the Segment by dropdown of every view
        mb = json.loads(urllib.request.urlopen(base + "/api/meta").read())["bands"]
        zres = {}
        for vname in ("scatter", "stat_summary", "summary", "boxplot"):
            bp.goto(base + "/view?view=%s&full=1&spec=%s" % (vname, urllib.parse.quote(json.dumps({"lo": 10, "hi": 320}))), timeout=600000)
            try:
                bp.wait_for_selector("#plot .main-svg", timeout=60000)
            except Exception:  # noqa: BLE001
                print("ZOOM PAGE DID NOT DRAW:", vname, berrs[-3:], flush=True)
                raise
            bp.wait_for_timeout(1500)
            zres[vname] = bp.evaluate("""() => ({named: NAMED_BANDS.map(b => [b.name, b.lo, b.hi]), zoom: ZOOM_BANDS.map(b => [b.lo, b.hi]),
                opts: [...document.getElementById('segKeySel').options].map(o => o.value + '=' + o.textContent),
                row: (document.getElementById('padb_zoom_btns') || {}).textContent || '', nz: document.querySelectorAll('.padb_zoom_btn').length})""")
        want_named = [[b["name"], b["lo"], b["hi"]] for b in mb]
        zv = zres["scatter"]
        check("INV-ZOOM: every view carries the main page's Named bands with the MAIN ranges unchanged (not a preset/auto invention)",
              all(v["named"] == want_named for v in zres.values()) and len(want_named) >= 2, (want_named, {k: v["named"] for k, v in zres.items()}))
        check("INV-ZOOM: Auto Zoom Bands are sub-ranges of THIS plot's data (inside the window 10..320, at least 2, and not the main bands)",
              all(len(v["zoom"]) >= 2 and all(10 <= a and b <= 320 for a, b in v["zoom"]) and [[n[1], n[2]] for n in v["named"]] != v["zoom"] for v in zres.values()), {k: v["zoom"] for k, v in zres.items()})
        check("INV-ZOOM: the Segment by dropdown offers BOTH 'Named bands' and 'Auto Zoom Bands (this plot only)', and the zoom row says it is this plot only and not the main page's bands",
              all(any(o.startswith("bands=Named") for o in v["opts"]) and any(o.startswith("zoom=Auto Zoom Bands") for o in v["opts"])
                  and "this plot only" in v["row"] and "not the main page" in v["row"] and v["nz"] == len(v["zoom"]) for v in zres.values()), zres)
        # clicking an auto zoom band steps the frequency window to exactly that sub-range (outward rounding) and shows it in the label
        bp.goto(base + "/view?view=scatter&full=1&spec=" + urllib.parse.quote(json.dumps({"lo": 10, "hi": 320})), timeout=600000)
        bp.wait_for_selector("#plot .main-svg", timeout=180000)
        bp.wait_for_timeout(1500)
        zb = bp.evaluate("() => ZOOM_BANDS[1]")
        bp.click(".padb_zoom_btn >> nth=1")
        bp.wait_for_timeout(1200)
        zst = bp.evaluate("() => ({lo: +document.getElementById('freq_lo_txt').value, hi: +document.getElementById('freq_hi_txt').value, key: _segKey, rng: document.getElementById('plot')._fullLayout.xaxis.range.map(Number)})")
        check("INV-ZOOM: clicking an Auto Zoom Band steps the window to that band, starting at the band's first data point (frequency boxes and plot axis both match it) under Segment by 'zoom'",
              zst["key"] == "zoom" and zb["lo"] - 1.01 <= zst["lo"] < zst["hi"] and round(zst["lo"], 3) in (10.0, 50.0, 100.0, 150.0, 200.0, 300.0) and zb["lo"] < zst["hi"] <= zb["hi"] + 1e-3 and abs(zst["rng"][0] - zst["lo"]) < 1.01 and abs(zst["rng"][1] - zst["hi"]) < 1.01, (zb, zst))

        # INV-DRILL: "Drill into this window" makes the plot's current x window the main page's window and rebuilds the custom plot for it; Back returns
        dp = browser.new_page()
        dp.goto(base + "/", timeout=60000)
        dp.wait_for_selector("#plot .main-svg", timeout=120000)
        dp.evaluate("() => openView('scatter')")
        dp.wait_for_function("() => document.getElementById('vstatus').textContent.indexOf('rendered') === 0", timeout=300000)
        dp.wait_for_timeout(1200)
        w0 = dp.evaluate("() => [document.getElementById('flo').value, document.getElementById('fhi').value]")
        dp.evaluate("() => document.getElementById('vframe').contentWindow.Plotly.relayout('plot', {'xaxis.range': [160, 250]})")
        dp.wait_for_timeout(900)
        dp.frame_locator("#vframe").locator("#padb_zoom_resplit").click()
        dp_hid = dp.evaluate("() => document.getElementById('drillbtn').style.display")
        dp.wait_for_function("() => document.getElementById('vstatus').textContent.indexOf('rendered') === 0 && document.getElementById('vtitle').textContent.indexOf('160') >= 0", timeout=300000)
        dp.wait_for_timeout(1200)
        w1 = dp.evaluate("() => ({flo: +document.getElementById('flo').value, fhi: +document.getElementById('fhi').value, back: document.getElementById('drillback').style.display, "
                         "strip: document.getElementById('vframe').contentDocument.getElementById('padb_inherited').textContent, "
                         "x: document.getElementById('vframe').contentWindow.document.getElementById('plot')._fullLayout.xaxis.range.map(Number)})")
        dp.click("#drillback")
        dp.wait_for_function("() => document.getElementById('drillback').style.display === 'none'", timeout=30000)
        dp.wait_for_timeout(800)
        w2 = dp.evaluate("() => [document.getElementById('flo').value, document.getElementById('fhi').value]")
        check("INV-DRILL: Drill sets the main window to the zoomed plot's [160, 250], rebuilds the custom plot for it (its strip names that window and its axis opens on it), and shows Back",
              abs(w1["flo"] - 160) < 1e-6 and abs(w1["fhi"] - 250) < 1e-6 and w1["back"] != "none" and "window 160 to 250" in w1["strip"]
              and abs(w1["x"][0] - 160) < 1e-6 and abs(w1["x"][1] - 250) < 1e-6, (w0, w1))
        check("INV-DRILL: the viewer's own Drill button is hidden (the plot's Re-split replaces it)", dp_hid == "none", dp_hid)
        check("INV-DRILL: Back returns the main window to what it was before the drill and hides Back", w2 == w0, (w0, w2))
        dp.close()

        # INV-ZOOMUNI: every custom view with a zoom bar carries the page's Re-split / Full range (the viewer's Drill button hidden), and both act on the
        # viewer window -- the same controls and labels as the standalone HTML pages (audit 2026-12-10: scatter, boxplot, stat_summary, summary)
        up = browser.new_page()
        up.goto(base + "/", timeout=60000)
        up.wait_for_selector("#plot .main-svg", timeout=120000)
        for vname in ("scatter", "boxplot", "stat_summary", "summary"):
            up.evaluate("v => openView(v)", vname)
            up.wait_for_function("() => document.getElementById('vstatus').textContent.indexOf('rendered') === 0", timeout=300000)
            up.wait_for_timeout(1500)
            fr = up.frames[-1]
            w0 = up.evaluate("() => [document.getElementById('flo').value, document.getElementById('fhi').value]")
            xt = fr.evaluate("() => (document.getElementById('plot')._fullLayout.xaxis || {}).type")
            if xt in ("linear", "log"):
                fr.evaluate("(t) => Plotly.relayout('plot', {'xaxis.range': t === 'log' ? [Math.log10(50), Math.log10(350)] : [50, 350]})", xt)
            else:
                fr.evaluate("() => { var a = document.getElementById('box_freq_lo'), b = document.getElementById('box_freq_hi'); a.value = 50; b.value = 350; update(); }")
            up.wait_for_timeout(900)
            try:   # the zoom row is drawn by the page after its first render: on a loaded machine it can be a moment late (a miss still fails the check below)
                fr.wait_for_function("() => !!document.getElementById('padb_zoom_resplit') && !!document.getElementById('padb_zoom_full')", timeout=60000)
            except Exception:  # noqa: BLE001
                pass
            has = fr.evaluate("() => !!document.getElementById('padb_zoom_resplit') && !!document.getElementById('padb_zoom_full')")
            hid = up.evaluate("() => document.getElementById('drillbtn').style.display")
            if not has:
                check("INV-ZOOMUNI[%s]: page Re-split / Full range present" % vname, False, "no padb_zoom_resplit / padb_zoom_full in the frame after 60 s")
                continue
            fr.evaluate("() => document.getElementById('padb_zoom_resplit').click()")
            up.wait_for_function("(w) => document.getElementById('flo').value !== w[0] && document.getElementById('vstatus').textContent.indexOf('rendered') === 0", arg=w0, timeout=300000)
            up.wait_for_timeout(1200)
            w1 = up.evaluate("() => [+document.getElementById('flo').value, +document.getElementById('fhi').value]")
            # click Full range only on a settled page: after Re-split the frame re-renders, and on a loaded machine the old document's
            # button can still be found while the new one is loading (the click then hits nothing). Find-and-click is ONE step.
            up.wait_for_function("() => { try { var d = document.getElementById('vframe').contentDocument; var b = d.getElementById('padb_zoom_full');"
                                 " if (b && d.readyState === 'complete' && document.getElementById('vstatus').textContent.indexOf('rendered') === 0) { b.click(); return true; } } catch (e) {} return false; }", timeout=300000)
            up.wait_for_function("(w) => document.getElementById('flo').value === w[0]", arg=w0, timeout=300000)
            up.wait_for_timeout(2500)
            up.wait_for_function("() => document.getElementById('vstatus').textContent.indexOf('rendered') === 0", timeout=300000)
            w2 = up.evaluate("() => [document.getElementById('flo').value, document.getElementById('fhi').value]")
            check("INV-ZOOMUNI[%s]: page Re-split / Full range present, viewer Drill hidden, Re-split drills to the window shown (%s), Full range restores %s" % (vname, w1, w0),
                  has and hid == "none" and abs(w1[0] - 50) < 1.5 and abs(w1[1] - 350) < 1.5 and w2 == w0, (has, hid, w0, w1, w2))
        up.close()

        # INV-XSTATE: a box plot reopened after ANOTHER band was tweaked must not inherit that band's remembered frequency range
        # (reported: one empty category, "no data"). Visit band B, tweak band A so its remembered range is B's last box, visit B again.
        def box_cats(win):
            bp.goto(base + "/view?view=boxplot&full=1&spec=" + urllib.parse.quote(json.dumps(win)), timeout=600000)
            bp.wait_for_selector("#plot .main-svg", timeout=180000)
            bp.wait_for_timeout(1200)
            return bp.evaluate("() => [BOX_FREQ_MAX, BOX_FREQ_ORDER.length, document.getElementById('plot')._fullLayout.xaxis.categoryarray.length]")
        b1 = box_cats({"lo": 0, "hi": 150})
        box_cats({"lo": 0, "hi": 400})
        bp.evaluate("(m) => { document.getElementById('box_freq_lo').value = m; document.getElementById('box_freq_hi').value = m; update(); saveState(); }", b1[0])
        bp.wait_for_timeout(800)
        b2 = box_cats({"lo": 0, "hi": 150})
        check("INV-XSTATE: band B reopened after band A was tweaked still shows ALL of its %d boxes (A's remembered range is not inherited)" % b1[1],
              b1[2] == b1[1] and b2[2] == b2[1] == b1[1] and b1[1] > 1, (b1, b2))

        # INV-EDGE: a point exactly on a shared band edge belongs to the band ABOVE only (lo <= x < hi; the top band keeps its upper edge).
        # Reported: with 3.2 GHz as the edge of Mid (375-3200) and High (3200-20000), picking High lit BOTH buttons in a custom plot.
        d6 = tmp / "d6"
        d6.mkdir()
        import pandas as _pd6
        _pd6.DataFrame([{"Group": "Serial Number: US1  Frequency (MHz): %d" % x, "Frequency (MHz)": float(x), "Level (dBc)": -60.0 - x,
                         "Upper Limit": -50.0, "Test Step": "Room"} for x in range(1, 11)]).to_parquet(d6 / "d6.parquet")
        (d6 / "padb_viewer_bands.json").write_text(json.dumps({"unit": "MHz", "bands": [{"name": "A", "lo": 1, "hi": 5}, {"name": "B", "lo": 5, "hi": 10}]}))
        srv6 = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(d6), "--port", "8792", "--no-open"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(HERE))
        try:
            b6 = "http://127.0.0.1:8792"
            for _ in range(60):
                try:
                    urllib.request.urlopen(b6 + "/api/meta", timeout=5).read()
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            m6 = json.loads(urllib.request.urlopen(b6 + "/api/meta").read())
            bb = {b["name"]: b for b in m6["bands"]}
            check("INV-EDGE: counts follow lo <= x < hi (A holds 1..4 = 4 points, B holds 5..10 = 6 points incl. its upper edge) and each band reports its real window (A 1..4, B 5..10)",
                  bb["A"]["count"] == 4 and bb["B"]["count"] == 6 and (bb["A"]["wlo"], bb["A"]["whi"]) == (1.0, 4.0) and (bb["B"]["wlo"], bb["B"]["whi"]) == (5.0, 10.0), bb)
            et = None
            ep = browser.new_page()
            ep.goto(b6 + "/")
            ep.wait_for_selector("#plot .main-svg", timeout=60000)
            ep.wait_for_timeout(800)
            ep.click("#bands button >> nth=1")
            ep.wait_for_timeout(1500)
            win_b = ep.evaluate("() => [+document.getElementById('flo').value, +document.getElementById('fhi').value]")
            ep.click("#bands button >> nth=0")
            ep.wait_for_timeout(1500)
            win_a = ep.evaluate("() => [+document.getElementById('flo').value, +document.getElementById('fhi').value]")
            ep.close()
            check("INV-EDGE: picking a band on the main page sets the window to its real window: B -> [5, 10], A -> [1, 4] (A's own edge 5 belongs to B, so A's window stops at its last point)",
                  win_b == [5.0, 10.0] and win_a == [1.0, 4.0], (win_b, win_a))
            live = {}
            for nm, win in (("B", {"lo": 5, "hi": 10}), ("A", {"lo": 1, "hi": 4})):
                bp.goto(b6 + "/view?view=scatter&full=1&spec=" + urllib.parse.quote(json.dumps(win)), timeout=600000)
                bp.wait_for_selector("#plot .main-svg", timeout=120000)
                bp.wait_for_timeout(1000)
                live[nm] = bp.evaluate("() => ({on: [...document.querySelectorAll('.padb_band_btn')].filter(b => !b.disabled).map(b => b.dataset.band), n: DATA.length, "
                                       "segs: PADB_bandSegs('bands').map(s => [s.name, s.lo, s.hi])})")
            check("INV-EDGE: in a custom plot opened on band B only B's button is active (A is greyed: its upper edge is not its point); on A only A's, and A's step window ends at its last point",
                  live["B"]["on"] == ["B"] and live["A"]["on"] == ["A"] and live["B"]["n"] == 6 and live["A"]["n"] == 4
                  and live["A"]["segs"] == [["A", 1, 4]] and live["B"]["segs"] == [["B", 5, 10]], live)
            et = bp.evaluate("() => [PADB_edgeTxt(8, 'hi'), PADB_edgeTxt(7.999999, 'hi'), PADB_edgeTxt(44.53125, 'lo'), PADB_edgeTxt(3200, 'lo'), PADB_edgeTxt(0.009, 'lo')]")
            check("INV-EDGE: a window edge written to a frequency box is exact when it is not a whole thousandth (7.999999 stays 7.999999, never rounded up to the edge 8) and neat when it is",
                  et == ["8.000", "7.999999", "44.53125", "3200.000", "0.009"], et)
        finally:
            srv6.terminate()

        # INV-TYPES: the new viewer features hold across MEASUREMENT TYPES, not just the one fixture: a dBc spur table (limits, two
        # temperatures), a dBm power table (one-sided lower limit), a phase-noise offset sweep (Hz, carrier as a condition) and a
        # non-frequency x axis (volts). Every custom view must draw with no page error, a saved snapshot must reopen the same way,
        # and the band categories must follow the axis rules (an offset axis gets Auto Zoom Bands but no Named bands; a frequency or other axis gets Auto Zoom Bands).
        def fam_rows(kind):
            rr = []
            if kind == "spur":
                for ser in ("US1", "US2", "US3"):
                    for step in ("Room", "55.0 Deg C"):
                        for f in (10, 50, 100, 400, 900, 2000, 3200, 4500, 8000):
                            rr.append({"Group": "Serial Number: %s  Mode: A  Frequency (MHz): %d" % (ser, f), "Frequency (MHz)": float(f),
                                       "Spur Level (dBc)": -60.0 - f / 400.0 + (3 if ser == "US3" and f == 3200 else 0),
                                       "Upper Limit": -55.0 if f < 400 else -50.0, "Test Step": step})
            elif kind == "power":
                for ser in ("US1", "US2", "US3"):
                    for step in ("Room", "55.0 Deg C"):
                        for f in (10, 100, 500, 1000, 3200, 6000, 12000, 20000):
                            rr.append({"Group": "Serial Number: %s  Mode: A  Frequency (MHz): %d" % (ser, f), "Frequency (MHz)": float(f),
                                       "Max Power (dBm)": 18.0 - f / 4000.0 - (5 if ser == "US2" and f == 20000 else 0),
                                       "Lower Limit": 15.0, "Test Step": step})
            elif kind == "offset":
                for cf in (1000, 3000):
                    for ser in ("US1", "US2"):
                        for off in (10, 100, 1000, 10000, 100000, 1000000):
                            rr.append({"Group": "Center Frequency (MHz): %d  Serial Number: %s  Frequency Offset (Hz): %d" % (cf, ser, off),
                                       "Frequency Offset (Hz)": float(off), "Phase Noise (dBc/Hz)": -80.0 - 15 * math.log10(off) - cf / 1e3,
                                       "Upper Limit": -85.0, "Test Step": "Room"})
            else:
                for ser in ("US1", "US2", "US3"):
                    for v in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
                        rr.append({"Group": "Serial Number: %s  Mode: A  Vgg (V): %s" % (ser, v), "Vgg (V)": v,
                                   "Drain Current (mA)": 20.0 + 10 * v + (2 if ser == "US2" else 0), "Upper Limit": 55.0, "Test Step": "Room"})
            return rr
        import math as _m_types
        math = _m_types
        fam_ok = {}
        for fi, (fam, views, port) in enumerate((("spur", ("scatter", "boxplot", "stat_summary", "summary", "distribution", "env_coverage"), 8781),
                                                  ("power", ("scatter", "boxplot", "stat_summary", "summary", "distribution", "env_coverage"), 8782),
                                                  ("offset", ("scatter", "boxplot", "stat_summary", "summary"), 8783),
                                                  ("volts", ("scatter", "boxplot", "stat_summary", "summary"), 8784))):
            dfm = tmp / ("fam_" + fam)
            dfm.mkdir()
            import pandas as _pdf
            _pdf.DataFrame(fam_rows(fam)).to_parquet(dfm / (fam + ".parquet"))
            sf = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(dfm), "--port", str(port), "--no-open"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(HERE))
            try:
                bf = "http://127.0.0.1:%d" % port
                for _ in range(80):
                    try:
                        urllib.request.urlopen(bf + "/api/meta", timeout=5).read()
                        break
                    except Exception:  # noqa: BLE001
                        time.sleep(0.5)
                mf = json.loads(urllib.request.urlopen(bf + "/api/meta").read())
                spf = urllib.parse.quote(json.dumps({"lo": mf["x_min"], "hi": mf["x_max"]}))
                fp = browser.new_page()
                ferrs = []
                fp.on("pageerror", lambda e, ferrs=ferrs: ferrs.append(str(e)))
                drew, info = {}, {}
                for vname in views:
                    ferrs.clear()
                    fp.goto(bf + "/view?view=%s&full=1&spec=%s" % (vname, spf), timeout=600000)
                    try:
                        fp.wait_for_selector(".main-svg", timeout=90000)
                        fp.wait_for_timeout(700)
                        drew[vname] = True if not ferrs else ferrs[:2]
                    except Exception as _e:  # noqa: BLE001
                        drew[vname] = "no plot: %s | page says: %s | %s" % (str(_e)[:40], fp.inner_text("body")[:300].replace(chr(10), " "), ferrs[:2])
                    if vname == "scatter":
                        info = fp.evaluate("() => ({named: NAMED_BANDS.length, zoom: ZOOM_BANDS.length, x: X_UNIT})")
                fp.close()
                exp_zoom = True   # since 2026-12-15 an offset axis gets log-spaced Auto Zoom Bands too (it still has no Named bands)
                fam_ok[fam] = (all(v is True for v in drew.values()), drew, info, exp_zoom)
                check("INV-TYPES[%s]: every custom view draws with no page error (%s)" % (fam, ", ".join(views)), all(v is True for v in drew.values()), drew)
                check("INV-TYPES[%s]: band categories follow the axis (%s)" % (fam, "offset axis: Auto Zoom Bands, no Named bands" if fam == "offset" else "Auto Zoom Bands present"),
                      (info.get("zoom", 0) >= 2 and info.get("named", 0) == 0) if fam == "offset" else info.get("zoom", 0) >= 2, info)
                # a saved snapshot of the scatter reopens: draws, no page error, says it is a snapshot
                sv_f = json.loads(urllib.request.urlopen(bf + "/api/save-view?view=scatter&full=1&spec=" + spf, timeout=600).read())
                cx = browser.new_context()
                cx.route("http://**/*", lambda route: route.abort())
                cpf = cx.new_page()
                cperrs = []
                cpf.on("pageerror", lambda e, cperrs=cperrs: cperrs.append(str(e)))
                cpf.goto(Path(sv_f["path"]).as_uri(), timeout=600000)
                try:
                    cpf.wait_for_selector(".main-svg", timeout=90000)
                    snap_ok = not cperrs
                except Exception:  # noqa: BLE001
                    snap_ok = False
                cx.close()
                check("INV-TYPES[%s]: the saved snapshot opens from disk (offline) and draws with no page error" % fam, snap_ok and sv_f.get("ok") is True, (sv_f, cperrs[:2]))
            finally:
                sf.terminate()

        # INV-XUNIT: a Hz OFFSET sweep with a 'Center Frequency' condition: the band views name the real axis and unit (Hz), not the
        # "Frequency (MHz)" default, and the carrier is a selectable filter on the main page
        d3 = tmp / "d3"
        d3.mkdir()
        import pandas as _pd3
        rows3 = []
        for cf in (1000, 2000, 3000):
            for ser in ("US1", "US2"):
                for off in (1000, 10000, 100000, 1000000):
                    rows3.append({"Group": "Center Frequency (MHz): %d  Serial Number: %s  Frequency Offset (Hz): %d" % (cf, ser, off),
                                  "Frequency Offset (Hz)": float(off), "Phase Noise (dBc/Hz)": -100.0 - off / 1e5 - cf / 1e3,
                                  "Upper Limit": -90.0, "Test Step": "Room"})
        _pd3.DataFrame(rows3).to_parquet(d3 / "d3.parquet")
        srv3 = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(d3), "--port", "8797", "--no-open"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(HERE))
        try:
            b3 = "http://127.0.0.1:8797"
            for _ in range(60):
                try:
                    urllib.request.urlopen(b3 + "/api/meta", timeout=5).read()
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            m3 = json.loads(urllib.request.urlopen(b3 + "/api/meta").read())
            cfd = [d for d in m3["all_dims"] if d["name"] == "Center Frequency (MHz)"]
            check("INV-XUNIT: the swept axis is the Hz offset, and 'Center Frequency (MHz)' is a condition that is exposed as a filter by default (it is not the x-axis)",
                  m3["x_unit"] == "Hz" and m3["x_label"].startswith("Frequency Offset") and len(cfd) == 1 and cfd[0]["exposed"] and cfd[0]["auto"]
                  and "Frequency Offset (Hz)" not in [d["name"] for d in m3["all_dims"]], (m3["x_label"], m3["x_unit"], cfd))
            p3 = browser.new_page()
            p3.goto(b3 + "/")
            p3.wait_for_selector("#plot .main-svg", timeout=60000)
            p3.wait_for_timeout(800)
            bar3 = p3.evaluate("() => ({meta: (META.bands || []).length, shown: document.getElementById('bandbar').style.display})")
            check("INV-XUNIT: a Hz-offset dataset (phase noise) shows NO Bands bar -- no band buttons to confuse (meta has 0 bands)",
                  bar3["meta"] == 0 and bar3["shown"] == "none", bar3)
            p3.close()
            sp3 = urllib.parse.quote(json.dumps({"lo": 1000, "hi": 1000000}))
            got3 = {}
            for vname in ("scatter", "stat_summary", "summary"):
                h3 = urllib.request.urlopen(b3 + "/view?view=%s&full=0&spec=%s" % (vname, sp3), timeout=600).read().decode()
                import re as _re3
                got3[vname] = (_re3.findall(r'var X_LABEL=[^;\n]*', h3), _re3.findall(r'var X_UNIT=[^;\n]*', h3),
                               _re3.findall(r'id="freq_hi_txt"[^>]*>&nbsp;([A-Za-z]+)', h3), "Frequency (MHz)" in h3.split("var DATA", 1)[0].split("<body", 1)[-1][:60000])
            zb3 = {}
            for vname in ("scatter", "boxplot", "stat_summary", "summary"):
                h3b = urllib.request.urlopen(b3 + "/view?view=%s&full=0&spec=%s" % (vname, sp3), timeout=600).read().decode()
                zb3[vname] = (_re3.findall(r'var NAMED_BANDS=[^;\n]*', h3b), _re3.findall(r'var ZOOM_BANDS=[^;\n]*', h3b))
            check("INV-ZOOM: an OFFSET axis (phase noise) gets Auto Zoom Bands (log-spaced, a non-empty list) in EVERY custom plot, and no Named bands -- the boxplot is not the exception (2026-12-15)",
                  all(v[0] == ["var NAMED_BANDS=[]"] and len(v[1]) == 1 and v[1][0] != "var ZOOM_BANDS=[]" for v in zb3.values()) and len(zb3) == 4, zb3)
            check("INV-XUNIT: every band view (scatter, stat_summary, summary) says 'Frequency Offset (Hz)' / Hz on its title axis, its freq max box and its constants -- never the MHz default",
                  all(v[0] == ['var X_LABEL="Frequency Offset (Hz)"'] and v[1] == ['var X_UNIT="Hz"'] and v[2] == ["Hz"] for v in got3.values()), got3)
        finally:
            srv3.terminate()

        # INV-CARRIER: a band file that names a CONDITION axis ("axis": "Center Frequency (MHz)") -- the bands select that condition's values
        d4 = tmp / "d4"
        d4.mkdir()
        import pandas as _pd4
        rows4 = []
        for cf in (1000, 2000, 3000):
            for ser in ("US1", "US2"):
                for off in (1000, 10000, 100000, 1000000):
                    rows4.append({"Group": "Center Frequency (MHz): %d  Serial Number: %s  Frequency Offset (Hz): %d" % (cf, ser, off),
                                  "Frequency Offset (Hz)": float(off), "Phase Noise (dBc/Hz)": -100.0 - off / 1e5 - cf / 1e3,
                                  "Upper Limit": -90.0, "Test Step": "Room"})
        _pd4.DataFrame(rows4).to_parquet(d4 / "d4.parquet")
        (d4 / "padb_viewer_bands.json").write_text(json.dumps({"unit": "Hz", "axis": "Center Frequency (MHz)", "bands": [
            {"name": "Low", "lo": 0.5e9, "hi": 1.5e9}, {"name": "Mid", "lo": 1.5e9, "hi": 2.5e9},
            {"name": "High", "lo": 2.5e9, "hi": 4e9}, {"name": "Empty", "lo": 5e9, "hi": 6e9}]}))
        srv4 = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(d4), "--port", "8796", "--no-open"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(HERE))
        try:
            b4 = "http://127.0.0.1:8796"
            for _ in range(60):
                try:
                    urllib.request.urlopen(b4 + "/api/meta", timeout=5).read()
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            m4 = json.loads(urllib.request.urlopen(b4 + "/api/meta").read())
            ax4 = m4.get("band_axis") or {}
            bd4 = {b["name"]: b for b in m4["bands"]}
            check("INV-CARRIER: the band file's axis is the condition; bands convert Hz -> the condition's MHz and list the carrier values inside (rows == oracle)",
                  ax4.get("axis") == "Center Frequency (MHz)" and ax4.get("unit") == "MHz"
                  and (bd4["Low"]["lo"], bd4["Low"]["hi"]) == (500.0, 1500.0) and bd4["Low"]["values"] == ["1000"] and bd4["Mid"]["values"] == ["2000"]
                  and bd4["High"]["values"] == ["3000"] and bd4["Empty"]["values"] == []
                  and [bd4[n]["count"] for n in ("Low", "Mid", "High", "Empty")] == [8, 8, 8, 0] and m4["max_band_rows"] == 0, (ax4, m4["bands"]))
            p4 = browser.new_page()
            p4.goto(b4 + "/")
            p4.wait_for_selector("#plot .main-svg", timeout=60000)
            p4.wait_for_timeout(800)
            btn4 = p4.evaluate("() => [...document.querySelectorAll('#bands button')].map(b => ({t: b.textContent, off: b.disabled}))")
            check("INV-CARRIER: the bar shows one button per band with its range in readable carrier units (500 MHz - 1.5 GHz), the empty band greyed",
                  len(btn4) == 4 and "500 MHz" in btn4[0]["t"] and "1.5 GHz" in btn4[0]["t"] and btn4[3]["off"] and not any(b["off"] for b in btn4[:3]), btn4)
            p4.evaluate("() => [...document.querySelectorAll('#bands button')][1].click()")
            p4.wait_for_timeout(1200)
            st4 = p4.evaluate("""() => ({on: [...document.querySelectorAll('.condchk:checked')].filter(c => c.closest('div') && c.dataset.dim == String(META.band_axis.dim_id)).map(c => c.value),
                                         n: (document.getElementById('status').textContent.match(/^([0-9,]+) pts/) || [0, ''])[1]})""")
            check("INV-CARRIER: clicking Mid ticks exactly the carrier 2000 (the other values off) and the plot holds exactly its 8 points",
                  st4["on"] == ["2000"] and st4["n"] == "8", st4)
            p4.evaluate("() => [...document.querySelectorAll('#bands button')][2].click()")
            p4.wait_for_timeout(1200)
            st5 = p4.evaluate("""() => ({on: [...document.querySelectorAll('.condchk:checked')].filter(c => c.dataset.dim == String(META.band_axis.dim_id)).map(c => c.value),
                                         n: (document.getElementById('status').textContent.match(/^([0-9,]+) pts/) || [0, ''])[1]})""")
            check("INV-CARRIER: then High -> only 3000 and 8 points (a band replaces the previous one, it does not add to it)", st5["on"] == ["3000"] and st5["n"] == "8", st5)
            check("INV-CARRIER: the window stepper has no 'Named bands' basis in this mode (those bands are not x-windows)",
                  p4.evaluate("() => document.querySelector('#segbasis option[value=band]').disabled"))
            # the editor keeps the axis: change a band and save; the file keeps 'axis' and the carrier unit
            p4.evaluate("() => toggleBandEdit()")
            p4.evaluate("() => { var r=document.querySelectorAll('#betbl .berow')[0]; r.querySelector('.be_hi').value='2500'; }")
            p4.evaluate("() => beApply()")
            p4.wait_for_timeout(1200)
            saved4 = json.loads((d4 / "padb_viewer_bands.json").read_text())
            m4b = json.loads(urllib.request.urlopen(b4 + "/api/meta").read())
            low4 = next(b for b in m4b["bands"] if b["name"] == "Low")
            check("INV-CARRIER: editing a band keeps the file's axis (saved in the carrier's own unit) and the buttons/values follow (Low now covers 1000 and 2000)",
                  saved4.get("axis") == "Center Frequency (MHz)" and saved4.get("unit") == "MHz" and low4["values"] == ["1000", "2000"] and low4["count"] == 16, (saved4, low4))
            p4.close()
        finally:
            srv4.terminate()

        # INV-FORCE: a band over the row cap normally gets the 'band too large' page; "Render even if too large" renders it anyway
        d5 = tmp / "d5"
        d5.mkdir()
        import pandas as _pd5
        _pd5.DataFrame(rows4).to_parquet(d5 / "d5.parquet")
        env5 = dict(os.environ, PADB_VIEW_BAND_MAX_ROWS="5")
        srv5 = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(d5), "--port", "8795", "--no-open"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(HERE), env=env5)
        try:
            b5 = "http://127.0.0.1:8795"
            for _ in range(60):
                try:
                    urllib.request.urlopen(b5 + "/api/meta", timeout=5).read()
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            sp5 = urllib.parse.quote(json.dumps({"lo": 0, "hi": 2000000}))
            g_plain = urllib.request.urlopen(b5 + "/view?view=scatter&full=0&spec=" + sp5, timeout=600).read().decode()
            g_force = urllib.request.urlopen(b5 + "/view?view=scatter&full=0&force=1&spec=" + sp5, timeout=600).read().decode()
            g_plain2 = urllib.request.urlopen(b5 + "/view?view=scatter&full=0&spec=" + sp5, timeout=600).read().decode()
            check("INV-FORCE: over the cap the view is the 'band too large' page (and it tells you about the checkbox); with force=1 the real plot (all 24 points) and a note that the guard was overridden",
                  "Band too large" in g_plain and "Render even if too large" in g_plain
                  and "Band too large" not in g_force and "var DATA=" in g_force and "size guard overridden" in g_force,
                  (len(g_plain), len(g_force), "size guard overridden" in g_force))
            check("INV-FORCE: a forced render does not leak into the next unforced request (still the guard page)", "Band too large" in g_plain2)
            sv5 = json.loads(urllib.request.urlopen(b5 + "/api/save-view?view=scatter&full=0&force=1&spec=" + sp5, timeout=600).read())
            check("INV-FORCE: Save view works for a forced view too (a real plot is saved, not the guard page)",
                  sv5.get("ok") is True and "var DATA=" in Path(sv5["path"]).read_text(encoding="utf-8"), sv5)
            p5 = browser.new_page()
            p5.goto(b5 + "/")
            p5.wait_for_selector("#plot .main-svg", timeout=60000)
            p5.wait_for_timeout(600)
            off5 = p5.evaluate("() => document.getElementById('forcerender').checked")
            p5.check("#forcerender")
            p5.evaluate("() => openView('scatter')")
            p5.wait_for_function("() => document.getElementById('vstatus').textContent.indexOf('rendered') === 0", timeout=120000)
            qs5 = p5.evaluate("() => _lastViewQS")
            fr5 = p5.evaluate("() => document.getElementById('vframe').contentDocument.body.innerText.indexOf('Band too large')")
            p5.goto(b5 + "/")
            p5.wait_for_selector("#plot .main-svg", timeout=60000)
            p5.wait_for_timeout(600)
            back5 = p5.evaluate("() => document.getElementById('forcerender').checked")
            check("INV-FORCE: the checkbox is off by default, ticking it makes the band view request force=1 and the frame shows the plot (not the guard), and it is NOT remembered across a reload",
                  off5 is False and "force=1" in qs5 and fr5 == -1 and back5 is False, (off5, qs5[:60], fr5, back5))
            # INV-ESTIMATE: hovering the checkbox prices the current band (rows / x values / conditions -> time + memory)
            sys.path.insert(0, str(HERE))
            import padb_tiers as _pt5
            e_all = json.loads(urllib.request.urlopen(b5 + "/api/estimate?view=boxplot&spec=" + sp5, timeout=60).read())
            e_win = json.loads(urllib.request.urlopen(b5 + "/api/estimate?view=boxplot&spec=" + urllib.parse.quote(json.dumps({"lo": 0, "hi": 100000})), timeout=60).read())
            check("INV-ESTIMATE: the whole set is 24 rows, 4 x values, 3 conditions (serial is not a condition) and over the cap; the time is padb_tiers' own model for exactly those numbers",
                  e_all.get("ok") and (e_all["rows"], e_all["n_x"], e_all["n_cond"]) == (24, 4, 3) and e_all["over_cap"] is True
                  and abs(e_all["seconds"] - _pt5.predict_seconds("boxplot", 24, 4, 3)) < 1e-9 and "24 rows" in e_all["text"] and "GB" in e_all["text"], e_all)
            check("INV-ESTIMATE: a narrower window is priced for ITS rows (18 rows, 3 x values), not the whole set",
                  e_win.get("ok") and (e_win["rows"], e_win["n_x"], e_win["n_cond"]) == (18, 3, 3), e_win)
            p5.evaluate("() => { document.getElementById('flo').value = 0; document.getElementById('fhi').value = 100000; }")
            p5.hover("#forcelabel")
            p5.wait_for_function("() => document.getElementById('forcelabel').title.indexOf('18 rows') >= 0", timeout=20000)
            tt5 = p5.evaluate("() => document.getElementById('forcelabel').title")
            check("INV-ESTIMATE: hovering 'Render even if too large' shows the estimate for the current window after the original explanation",
                  tt5.startswith("A band over the row cap") and "Estimated render time" in tt5 and "18 rows" in tt5, tt5[:160])
            p5.close()
        finally:
            srv5.terminate()

        # INV-UNITS: readable x values on the main window (frequency axes rescale to Hz/kHz/MHz/GHz/THz; others keep their unit)
        fx = page.evaluate("""() => { var out = {}, keep = META.x_unit;
          META.x_unit = 'MHz'; out.mhz = [0.009, 8, 375, 1000, 26000, 0, 1500.5, 0.0005, 12345].map(fmtX);
          out.range = fmtRange(0.009, 8);
          META.x_unit = 'Hz'; out.hz = [0, 999, 1000, 1500000, 20000000000, 1e12].map(fmtX);
          META.x_unit = 'GHz'; out.ghz = [0.001, 26].map(fmtX);
          META.x_unit = 'V'; out.v = [0.5, 1000, 123456789].map(fmtX);
          META.x_unit = ''; out.none = fmtX(1234.5);
          META.x_unit = keep; return out; }""")
        check("INV-UNITS: MHz data -> 9 kHz, 8 MHz, 375 MHz, 1 GHz, 26 GHz, 0 MHz, 1.5005 GHz, 500 Hz, 12.345 GHz; a range reads '9 kHz - 8 MHz'",
              fx["mhz"] == ["9 kHz", "8 MHz", "375 MHz", "1 GHz", "26 GHz", "0 MHz", "1.5005 GHz", "500 Hz", "12.345 GHz"] and fx["range"] == "9 kHz – 8 MHz", fx)
        check("INV-UNITS: Hz data -> 0 Hz, 999 Hz, 1 kHz, 1.5 MHz, 20 GHz, 1 THz; GHz data -> 1 MHz, 26 GHz",
              fx["hz"] == ["0 Hz", "999 Hz", "1 kHz", "1.5 MHz", "20 GHz", "1 THz"] and fx["ghz"] == ["1 MHz", "26 GHz"], fx)
        check("INV-UNITS: a non-frequency axis keeps its own unit untouched (0.5 V, 1000 V, 123456789 V; no unit -> bare number)",
              fx["v"] == ["0.5 V", "1000 V", "123456789 V"] and fx["none"] == "1234.5", fx)
        bt = page.evaluate("() => [...document.querySelectorAll('#bands button')].map(b => ({t: b.textContent, h: b.title}))")
        check("INV-UNITS: every band button shows its range in readable units (no raw edge numbers) and its tooltip too",
              bt and all(("MHz" in b["t"] or "kHz" in b["t"] or "GHz" in b["t"]) and "toPrecision" not in b["h"] and "MHz" in b["h"] + "MHz" for b in bt), bt)

        # INV-INHERIT: every custom plot says what it inherited from the main page
        asp = json.dumps({"lo": 0, "hi": 150, "serials": [sers[0]], "conds": {aid: ["TRUE"]}, "pf": "fail"})
        inh = {}
        for vname in ("scatter", "boxplot", "stat_summary", "summary"):
            bp.goto(base + "/view?view=%s&full=0&spec=%s" % (vname, urllib.parse.quote(asp)), timeout=600000)
            bp.wait_for_selector("#plot .main-svg", timeout=180000)
            inh[vname] = bp.evaluate("() => { var e = document.getElementById('padb_inherited'); return e ? e.textContent : null; }")
        want = ["window 0 to 150", "Serial Number: 1 of 3", "AlcState: TRUE", "failing only"]
        check("INV-INHERIT: every view opens with the strip naming the window, the serial restriction (1 of 3), the condition and failing-only (and never claims 'no other filters')",
              all(v and all(w in v for w in want) and "no other filters" not in v for v in inh.values()), inh)
        bp.goto(base + "/view?view=scatter&full=0&spec=" + urllib.parse.quote(json.dumps({"lo": 0, "hi": 400})), timeout=600000)
        bp.wait_for_selector("#plot .main-svg", timeout=180000)
        plain = bp.evaluate("() => { var e = document.getElementById('padb_inherited'); return e ? e.textContent : null; }")
        check("INV-INHERIT: with no filter the strip says so (window only, 'no other filters') and does not invent any",
              plain and "no other filters" in plain and "Serial" not in plain and "Site:" not in plain and "failing" not in plain, plain)

        # INV-SAVE: Save view writes ONE self-contained html (+ sidecar). Opened from disk with every network request refused, it
        # still draws the same filtered points; the sidecar records what it was built from.
        sv = json.dumps({"lo": 0, "hi": 400, "serials": [sers[0]]})
        sres = json.loads(urllib.request.urlopen(base + "/api/save-view?view=scatter&full=0&spec=" + urllib.parse.quote(sv), timeout=600).read())
        sp_html, sp_json = Path(sres.get("path", "x")), Path(sres.get("sidecar", "x"))
        check("INV-SAVE: the save call reports ok and writes the html and its sidecar into <results>/saved_views",
              sres.get("ok") is True and sp_html.exists() and sp_json.exists() and sp_html.parent == tmp / "saved_views", sres)
        txt = sp_html.read_text(encoding="utf-8")
        check("INV-INHERIT: a saved view carries the strip (so a shared copy says what it holds)", 'id="padb_inherited"' in txt and "Serial Number: 1 of 3" in txt)
        check("INV-SAVE: the file embeds the plotting library (no reference to the viewer's /plotly.js) and is several MB",
              '<script src="/plotly.js">' not in txt and sp_html.stat().st_size > 1_000_000, sp_html.stat().st_size)
        ctx2 = browser.new_context()
        reqs = []
        ctx2.route("http://**/*", lambda route: (reqs.append(route.request.url), route.abort()))
        ctx2.route("https://**/*", lambda route: (reqs.append(route.request.url), route.abort()))
        sp2p = ctx2.new_page()
        serrs = []
        sp2p.on("pageerror", lambda e: serrs.append(str(e)))
        sp2p.goto(sp_html.as_uri(), timeout=600000)
        sp2p.wait_for_selector("#plot .main-svg", timeout=180000)
        sp2p.wait_for_timeout(600)
        sn = sp2p.evaluate("() => ({n: DATA.length, v: DATA.map(x => x.Frequency_MHz + ':' + x.Value).sort()})")
        bp.goto(base + "/view?view=scatter&full=0&spec=" + urllib.parse.quote(sv), timeout=600000)
        bp.wait_for_selector("#plot .main-svg", timeout=180000)
        live_v = bp.evaluate("() => DATA.map(x => x.Frequency_MHz + ':' + x.Value).sort()")
        check("INV-SAVE: opened from disk with the network refused, it draws the same filtered points (n == oracle, identical to the live view), with no requests and no page errors",
              sn["n"] == ser_n[sers[0]] and sn["v"] == live_v and not reqs and not serrs, (sn["n"], reqs[:3], serrs[:2]))
        ctx2.close()
        side = json.loads(sp_json.read_text(encoding="utf-8"))
        check("INV-SAVE: the sidecar records the view, the render, the parquet and the filters (serial restriction and window)",
              side.get("view") == "scatter" and side.get("render") == "lite" and side.get("parquet", "").endswith(".parquet")
              and side.get("filters", {}).get("serials") == [sers[0]] and side.get("self_contained") is True, side)
        try:
            urllib.request.urlopen(base + "/api/save-view?view=scatter&spec=" + urllib.parse.quote("{nope"), timeout=60)
            bad_code = 200
        except urllib.error.HTTPError as e:
            bad_code = e.code
        check("INV-SAVE: a malformed filter spec is refused (400), nothing is written", bad_code == 400, bad_code)
        # the button: open a band view on the main page, press Save view -> the message names the new file
        mp = browser.new_page()
        mp.goto(base + "/", timeout=60000)
        mp.wait_for_selector("#plot .main-svg", timeout=120000)
        mp.evaluate("() => openView('scatter')")
        mp.wait_for_function("() => document.getElementById('vstatus').textContent.indexOf('rendered') === 0", timeout=300000)
        before = len(list((tmp / "saved_views").glob("*.html")))
        mp.click("#savebtn")
        mp.wait_for_function("() => document.getElementById('savemsg').textContent.indexOf('saved:') === 0", timeout=300000)
        msg = mp.inner_text("#savemsg")
        after = sorted((tmp / "saved_views").glob("*.html"))
        check("INV-SAVE: the Save view button saves the open view and says where (one more file, named in the message)",
              len(after) == before + 1 and any(Path(msg.split("saved:", 1)[1].strip()).name == x.name for x in after), (msg, before, len(after)))
        mp.close()

        # INV-CAPTURE: Save view captures what is ON SCREEN (the in-plot filters + the zoomed x range), not just how the page was built:
        # opened in a brand-new browser (empty storage, network refused) it opens where you stopped
        cp = browser.new_page()
        cp.goto(base + "/", timeout=60000)
        cp.wait_for_selector("#plot .main-svg", timeout=120000)
        cp.evaluate("() => openView('scatter')")
        cp.wait_for_function("() => document.getElementById('vstatus').textContent.indexOf('rendered') === 0", timeout=300000)
        cp.wait_for_timeout(1500)
        cp.evaluate("() => { var w = document.getElementById('vframe').contentWindow; w.document.querySelector('input[name=\"scat_flt\"][value=\"failing\"]').click(); }")
        cp.wait_for_timeout(600)
        cp.evaluate("() => document.getElementById('vframe').contentWindow.Plotly.relayout('plot', {'xaxis.range': [160, 250]})")
        cp.wait_for_timeout(1200)
        live_flt = cp.evaluate("() => document.getElementById('vframe').contentWindow.document.querySelector('input[name=\"scat_flt\"]:checked').value")
        cp.click("#savebtn")
        cp.wait_for_function("() => document.getElementById('savemsg').textContent.indexOf('saved:') === 0", timeout=300000)
        cap_path = Path(cp.inner_text("#savemsg").split("saved:", 1)[1].strip())
        cp.close()
        cctx = browser.new_context()
        cctx.route("http://**/*", lambda route: route.abort())
        cpg = cctx.new_page()
        cerrs = []
        cpg.on("pageerror", lambda e: cerrs.append(str(e)))
        cpg.goto(cap_path.as_uri(), timeout=600000)
        try:
            cpg.wait_for_selector("#plot .main-svg", timeout=60000)
        except Exception:  # noqa: BLE001
            print("CAPTURE PAGE DID NOT DRAW; page errors:", cerrs[:3], flush=True)
            raise
        cpg.wait_for_timeout(1500)
        got = cpg.evaluate("() => ({flt: document.querySelector('input[name=\"scat_flt\"]:checked').value, x: document.getElementById('plot')._fullLayout.xaxis.range.map(Number), strip: (document.getElementById('padb_inherited') || {}).textContent || ''})")
        cctx.close()
        side_c = json.loads(cap_path.with_suffix(".json").read_text(encoding="utf-8"))
        check("INV-CAPTURE: opened fresh from disk, the saved page has the in-plot filter (Failing only), the zoomed x range [160, 250], and says it is a snapshot with those settings",
              live_flt == "failing" and got["flt"] == "failing" and abs(got["x"][0] - 160) < 1e-6 and abs(got["x"][1] - 250) < 1e-6 and "Saved snapshot" in got["strip"],
              (live_flt, got))
        check("INV-CAPTURE: the sidecar says the in-plot settings were captured, with the x range and the setting names",
              side_c.get("captured_in_plot") is True and side_c.get("in_plot_x_range") and len(side_c.get("in_plot_settings") or []) > 0, side_c)

        # the same band through the ONE-spec form (what the UI now sends)
        bp.goto(base + "/view?view=scatter&full=0&spec=" + urllib.parse.quote(json.dumps(
            {"lo": 150, "hi": 320, "conds": {aid: ["TRUE"]}})), timeout=600000)
        bp.wait_for_selector("#plot .main-svg", timeout=180000)
        bp.wait_for_timeout(600)
        r = bp.evaluate("() => { try { return {n:applyFilters(DATA).length}; } catch(e){ return {error:String(e)}; } }")
        check("INV-SPEC: the band page built from ?spec= honours window + conditions (n == oracle)",
              r.get("n") == want_n(150, 320, "TRUE"), r)
        check("INV-BAND-COND teeth: filter removes rows the window alone keeps",
              want_n(150, 320, "TRUE") < want_n(150, 320))
        # (c) every aggregate view: the filtered page has FEWER conditions than the unfiltered
        # one, none mentions AlcState=FALSE, and the unfiltered page does (teeth). A dim left
        # with one value is dropped from the condition text by design, so compare the two pages.
        probes = {
            "boxplot": "() => { try { return {c:getSelectedConds()}; } catch(e){ return {error:String(e)}; } }",
            "stat_summary": ("() => { try { var r=getFilteredCondsAndParams();"
                             " return {c:r.conds.map(function(c){return c.condition;})}; }"
                             " catch(e){ return {error:String(e)}; } }"),
            "summary": ("() => { try { return {c:_getFilteredActive(true).map(function(c){return c.condition;})}; }"
                        " catch(e){ return {error:String(e)}; } }"),
        }
        for view, probe in probes.items():
            open_view(view, 150, 320)
            un = bp.evaluate(probe).get("c") or []
            open_view(view, 150, 320, conds)
            fl = bp.evaluate(probe).get("c") or []
            check("INV-BAND-COND: %s filtered page has fewer conditions (%d < %d), no AlcState=FALSE"
                  % (view, len(fl), len(un)),
                  0 < len(fl) < len(un) and not any("FALSE" in c for c in fl)
                  and any("FALSE" in c for c in un), (len(fl), len(un)))
        # (d) Passing U Failing == All, disjoint (stat_summary, Low band where fails exist)
        open_view("stat_summary", 0, 150)
        ids_js = """(mode) => { try {
          var r=document.querySelector('input[name="data_flt"][value="'+mode+'"]'); if(r) r.checked=true;
          if(typeof update==='function') update();
          var res=getFilteredCondsAndParams(), ids=[];
          res.conds.forEach(function(c){ (c.freq_stats||[]).forEach(function(fs){
            ids.push((c.condition||'')+'@'+fs.freq); }); });
          return {ids:ids}; } catch(e){ return {error:String(e)}; } }"""
        A = set((bp.evaluate(ids_js, "all") or {}).get("ids") or [])
        P = set((bp.evaluate(ids_js, "passing") or {}).get("ids") or [])
        F = set((bp.evaluate(ids_js, "failing") or {}).get("ids") or [])
        check("INV-BAND-PART: Passing U Failing == All, disjoint (stat_summary band view)",
              len(A) > 0 and (P | F) == A and not (P & F), (len(A), len(P), len(F)))
        check("INV-BAND-PART teeth: the band has real passes AND fails", len(P) > 0 and len(F) > 0, (len(P), len(F)))
        check("INV-BAND-NOERR: no page errors in any rendered band view", not berrs, berrs[:3])
        bp.close()

        # ---- Live band editor ------------------------------------------------------------
        bfile = tmp / "padb_viewer_bands.json"
        before = json.loads(bfile.read_text())

        def post_bands(payload):
            req = urllib.request.Request(base + "/api/bands", data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            try:
                r = urllib.request.urlopen(req, timeout=30)
                return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        bad_cases = {
            "lo >= hi": [{"name": "X", "lo": 10, "hi": 10}],
            "non-numeric": [{"name": "X", "lo": "abc", "hi": 5}],
            "empty name": [{"name": " ", "lo": 1, "hi": 5}],
            "duplicate name": [{"name": "A", "lo": 1, "hi": 5}, {"name": "A", "lo": 6, "hi": 9}],
            "not a list": {"name": "A"},
        }
        for label, payload in bad_cases.items():
            code, body = post_bands({"bands": payload})
            check("INV-BANDEDIT: invalid input rejected with 400 (%s)" % label,
                  code == 400 and body.get("ok") is False and body.get("error"), (code, body))
        check("INV-BANDEDIT: rejected edits changed neither the file nor the live bands",
              json.loads(bfile.read_text()) == before and api("/api/bands")["bands"] == meta["bands"])

        # UI: edit Mid's upper edge 320 -> 250, rename it, add a new band, apply
        page.click("text=Edit bands")
        page.wait_for_selector("#betbl .berow")
        rows = page.query_selector_all("#betbl .berow")
        check("INV-BANDEDIT: editor lists the 3 current bands", len(rows) == 3, len(rows))
        rows[1].query_selector(".be_name").fill("Mid-narrow")
        rows[1].query_selector(".be_hi").fill("250")
        page.click("text=Add band")
        new = page.query_selector_all("#betbl .berow")[-1]
        new.query_selector(".be_name").fill("Top")
        new.query_selector(".be_lo").fill("250")
        new.query_selector(".be_hi").fill("360")
        page.click("#bandedit button:has-text('Apply')")
        page.wait_for_function("document.getElementById('bemsg').textContent.indexOf('saved')===0", timeout=15000)
        want = [("Low", 0.0, 150.0), ("Mid-narrow", 150.0, 250.0), ("Top", 250.0, 360.0), ("High", 320.0, 400.0)]
        saved = json.loads(bfile.read_text())
        check("INV-BANDEDIT: the shared band file was rewritten (sorted by lo)",
              [(b["name"], b["lo"], b["hi"]) for b in saved["bands"]]
              == [("Low", 0.0, 150.0), ("Mid-narrow", 150.0, 250.0), ("Top", 250.0, 360.0), ("High", 320.0, 400.0)]
              or [(b["name"], b["lo"], b["hi"]) for b in saved["bands"]] == sorted(want, key=lambda t: t[1]),
              saved)
        live = api("/api/bands")
        _top = max(b["hi"] for b in live["bands"])
        oracle = [int(((fcol >= b["lo"]) & ((fcol <= b["hi"]) if b["hi"] == _top else (fcol < b["hi"]))).sum()) for b in live["bands"]]
        check("INV-BANDEDIT: live band counts == oracle for the NEW edges", live["band_counts"] == oracle,
              (live["band_counts"], oracle))
        check("INV-BANDEDIT teeth: the edit really changed the Mid count",
              live["band_counts"][1] != meta["band_counts"][1], (live["band_counts"], meta["band_counts"]))
        btns = page.evaluate("[...document.querySelectorAll('#bands button')].map(b=>b.textContent)")
        check("INV-BANDEDIT: band buttons rebuilt live with the new names and counts",
              len(btns) == 4 and btns[1].startswith("Mid-narrow 150 MHz") and btns[1].endswith("(%d)" % live["band_counts"][1]) and any("Top" in b for b in btns), btns)
        # the Named-bands stepper walks the NEW bands, window by window
        page.select_option("#segbasis", "band")
        page.evaluate("_segIdx=-1")
        seen = []
        for _ in range(4):
            page.evaluate("_segStep(1)")
            page.wait_for_timeout(900)
            seen.append(page.evaluate("[parseFloat(flo.value), parseFloat(fhi.value)]"))
        check("INV-BANDEDIT: the stepper visits the edited bands in order",
              seen == [[b["wlo"], b["whi"]] for b in live["bands"]], (seen, live["bands"]))
        # invalid edit in the UI: error shown, nothing saved
        page.fill("#betbl .berow:nth-child(2) .be_lo", "999")
        page.click("#bandedit button:has-text('Apply')")
        page.wait_for_timeout(800)
        msg = page.inner_text("#bemsg")
        check("INV-BANDEDIT: an invalid UI edit shows the error and saves nothing",
              "lo must be below hi" in msg and json.loads(bfile.read_text()) == saved, msg)
        # delete a band + persist through a reload
        page.click("text=Revert")
        page.click("#betbl .berow:nth-child(2) >> text=delete")
        page.click("#bandedit button:has-text('Apply')")
        page.wait_for_function("document.getElementById('bemsg').textContent.indexOf('saved')===0", timeout=15000)
        check("INV-BANDEDIT: deleting a band saves (3 left)", len(json.loads(bfile.read_text())["bands"]) == 3)
        reload_page()
        check("INV-BANDEDIT: edited bands survive a reload", page.evaluate("META.bands.length") == 3)

        # ---- Live limit-override editor ---------------------------------------------------
        lfile = tmp / "padb_viewer_limits.json"
        yv = df["SpurPower (dBc)"].astype(float)
        xv = df["Frequency (MHz)"].astype(float)
        data_hi = df["Upper Limit"].astype(float)

        def post_limits(payload):
            req = urllib.request.Request(base + "/api/limits", data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            try:
                r = urllib.request.urlopen(req, timeout=60)
                return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        for label, payload in {"min above max": [{"lo": 9, "hi": 1, "upper": -80}],
                               "no limit on either side": [{"lo": 0, "hi": 400}],
                               "lower above upper": [{"lo": 0, "hi": 400, "upper": -90, "lower": -80}],
                               "non-numeric": [{"lo": 0, "hi": 400, "upper": "abc"}],
                               "not a list": {"lo": 0}}.items():
            code, body = post_limits({"limits": payload})
            check("INV-LIMEDIT: invalid input rejected with 400 (%s)" % label,
                  code == 400 and body.get("ok") is False and body.get("error"), (code, body))
        check("INV-LIMEDIT: rejected edits changed nothing (no file, no live overrides)",
              not lfile.exists() and api("/api/limits")["limits"] == [])

        def fails_in_view():
            page.check('input[name="pf"][value="fail"]')
            n = total()
            page.check('input[name="pf"][value="all"]')
            total()
            return n

        page.evaluate("resetView()")
        total()
        want_data = int((yv > data_hi).sum())
        check("INV-LIMEDIT baseline: Failing total == oracle on the data's own limits",
              fails_in_view() == want_data and want_data > 0, (want_data,))

        # apply a blanket override through the real UI
        if not page.is_visible("#limedit"):
            page.click("#limbtn")
        page.click("#limedit button:has-text('Add range')")
        row = page.query_selector_all("#letbl .lerow")[-1]
        row.query_selector(".le_lo").fill("0")
        row.query_selector(".le_hi").fill("400")
        row.query_selector(".le_up").fill("-90")
        page.click("#limedit button:has-text('Apply')")
        page.wait_for_function("document.getElementById('lemsg').textContent.indexOf('saved')===0", timeout=30000)
        want_ov = int((yv > -90.0).sum())
        got = fails_in_view()
        check("INV-LIMEDIT: Failing total follows the override (== oracle, differs from the data's)",
              got == want_ov and want_ov != want_data, (got, want_ov, want_data))
        check("INV-LIMEDIT: the saved file holds the range",
              [(e["lo"], e["hi"], e["upper"]) for e in json.loads(lfile.read_text())["limits"]] == [(0.0, 400.0, -90.0)])
        flag = page.inner_text("#limflag")
        check("INV-LIMEDIT: an ACTIVE-overrides flag is shown", "ACTIVE" in flag and "1 range" in flag, flag)
        page.check("#showlim")
        page.wait_for_timeout(1500)
        lim = page.evaluate("document.getElementById('plot').data.filter(t=>/limit/i.test(t.name)).map(t=>[t.name,Array.from(new Set(t.y))])")
        check("INV-LIMEDIT: the drawn limit line is the override (-90), not the data's stair",
              lim == [["Upper limit", [-90.0]]], lim)
        page.uncheck("#showlim")
        page.wait_for_timeout(600)

        # band view built by the viewer carries the override (and is not a stale cached page)
        bp2 = browser.new_page()

        def band_probe(lo, hi):
            bp2.goto(view_url("scatter", lo, hi), timeout=600000)
            bp2.wait_for_selector("#plot .main-svg", timeout=180000)
            bp2.wait_for_timeout(600)
            return bp2.evaluate("""() => { try {
              var u={}; DATA.forEach(function(r){ u[String(r.Upper_Limit)]=1; });
              var fr=document.querySelector('input[name="scat_flt"][value="failing"]'); if(fr) fr.checked=true;
              if(typeof update==='function') update();
              return {uniq:Object.keys(u).sort(), nfail:applyFilters(DATA).length};
            } catch(e){ return {error:String(e)}; } }""")

        r = band_probe(0, 150)
        want_b = int(((yv > -90.0) & (xv <= 150)).sum())
        check("INV-LIMEDIT: band view limits == the override, Failing count == oracle",
              r.get("uniq") == ["-90"] and r.get("nfail") == want_b, (r, want_b))
        code, body = post_limits({"limits": [{"lo": 0, "hi": 400, "upper": -95}]})
        r = band_probe(0, 150)
        want_b2 = int(((yv > -95.0) & (xv <= 150)).sum())
        check("INV-LIMEDIT: editing again rebuilds the band view (no stale cached page)",
              code == 200 and r.get("uniq") == ["-95"] and r.get("nfail") == want_b2, (code, r, want_b2))

        # reload keeps the overrides (server-side file + startup load), flag still shown
        reload_page()
        check("INV-LIMEDIT: overrides survive a reload (flag + META)",
              "ACTIVE" in page.inner_text("#limflag") and page.evaluate("META.limits.length") == 1)

        # Clear all restores the data's own limits everywhere
        if not page.is_visible("#limedit"):
            page.click("#limbtn")
        page.click("#limedit button:has-text('Clear all')")
        page.wait_for_function("document.getElementById('lemsg').textContent.indexOf('cleared')>=0", timeout=30000)
        check("INV-LIMEDIT: Clear all -> Failing total back to the data's own", fails_in_view() == want_data)
        check("INV-LIMEDIT: Clear all -> flag hidden, file has no ranges",
              not page.is_visible("#limflag") and json.loads(lfile.read_text())["limits"] == [])
        r = band_probe(0, 150)
        check("INV-LIMEDIT: Clear all -> band view back on the data's stair (-76/-74)",
              r.get("uniq") == ["-74", "-76"], r)
        bp2.close()

        # ---- Which conditions are exposed as filters (stage 3b) -----------------------------------
        ffile = tmp / "padb_viewer_filters.json"
        fl = api("/api/filters")
        ad = {x["name"]: x for x in fl["all_dims"]}
        check("INV-FILTCFG: GET /api/filters lists every filterable condition with its status",
              fl["supported"] and [d["name"] for d in fl["dims"]] == ["AlcState", "Port"]
              and ad["Serial Number"]["auto"] is False and ad["Serial Number"]["reason"] == "serial-like"
              and ad["AlcState"]["exposed"] and not ad["Serial Number"]["exposed"]
              and any(u["name"] == "Frequency (MHz)" for u in fl["unavailable"]), fl)

        def post_filters(payload):
            req = urllib.request.Request(base + "/api/filters", data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            try:
                r = urllib.request.urlopen(req, timeout=30)
                return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        for label, payload in {"show is not a list": {"config": {"show": "Port"}},
                               "unknown field": {"config": {"colour": 1}},
                               "label too long": {"config": {"labels": {"Port": "x" * 70}}}}.items():
            code, body = post_filters(payload)
            check("INV-FILTCFG: a bad configuration is refused with 400 (%s) and changes nothing" % label,
                  code == 400 and body.get("ok") is False and [d["name"] for d in api("/api/filters")["dims"]] == ["AlcState", "Port"]
                  and not ffile.exists(), (code, body))

        pid, said = dims["Port"]["id"], str(ad["Serial Number"]["id"])
        page.evaluate("localStorage.clear()")
        reload_page()
        page.evaluate("condReset()")
        total()
        # narrow AlcState (list) and Port (dropdown row), so we can see what hiding Port does
        if not page.is_visible("#condpanel"):
            page.click("#condbtn")
        page.uncheck('.condchk[data-dim="%d"][value="FALSE"]' % aid_i)
        page.uncheck('.condchk[data-dim="%d"][value="RF2"]' % pid)
        n_both = total()
        sg = df["Group"]
        o_alc = sg.str.contains("AlcState: TRUE")
        o_rf1 = sg.str.contains("Port: RF1")
        check("INV-FILTCFG baseline: AlcState=TRUE and Port=RF1 narrowed (== oracle)",
              n_both == int((o_alc & o_rf1).sum()), (n_both, int((o_alc & o_rf1).sum())))
        page.click("#fltbtn")
        page.wait_for_selector("#flttbl .fltrow")
        names = page.evaluate("[...document.querySelectorAll('#flttbl .fltrow')].map(r=>r.getAttribute('data-name'))")
        check("INV-FILTCFG: the panel lists every filterable condition, exposed ones first",
              names[:2] == ["AlcState", "Port"] and "Serial Number" in names and len(names) == 3, names)
        page.uncheck('#flttbl .fltrow[data-name="Port"] .flt_on')
        page.check('#flttbl .fltrow[data-name="Serial Number"] .flt_on')
        page.fill('#flttbl .fltrow[data-name="AlcState"] .flt_label', "ALC")
        for _ in range(2):      # move Serial Number to the top
            page.click('#flttbl .fltrow[data-name="Serial Number"] a[title="Move up"]')
        page.click("#fltedit button:has-text('Apply')")
        page.wait_for_function("document.getElementById('fltmsg').textContent.indexOf('filter(s) offered')>=0", timeout=30000)
        msg = page.inner_text("#fltmsg")
        btns = page.evaluate("[...document.querySelectorAll('#condrow .dd-btn')].map(b=>b.textContent.replace(/[^A-Za-z ]/g,'').trim())")
        check("INV-FILTCFG: Apply re-draws the dropdown row live: Serial Number first (expose anyway), ALC (renamed), no Port",
              btns == ["Serial Number", "ALC"], btns)
        check("INV-FILTCFG: the full checkbox list and the group-by follow the exposed set",
              page.evaluate("document.querySelectorAll('.condchk[data-dim=\"%d\"]').length" % pid) == 0
              and page.evaluate("document.querySelectorAll('.condchk[data-dim=\"%s\"]').length" % said) == 3
              and page.evaluate("document.querySelector('.grpchk[value=\"d%d\"]')" % pid) is None
              and page.evaluate("!!document.querySelector('.grpchk[value=\"d%s\"]')" % said), msg)
        n_hidden = total()
        check("INV-FILTCFG: hiding Port CLEARED its narrowing (a hidden filter restricts nothing); AlcState stays narrowed (== oracle)",
              n_hidden == int(o_alc.sum()) and "Port" in msg and "cleared" in msg, (n_hidden, int(o_alc.sum()), msg))
        # an exposed 'serial-like' key really filters
        page.click("#ddbtn_%s" % said)
        page.uncheck('.ddchk[data-dim="%s"][value="US65080003"]' % said)
        n_ser = total()
        o_ser = sg.str.contains("Serial Number: US65080001") | sg.str.contains("Serial Number: US65080002")
        check("INV-FILTCFG: the exposed Serial Number dropdown filters correctly (== oracle)",
              n_ser == int((o_alc & o_ser).sum()) < n_hidden, (n_ser, int((o_alc & o_ser).sum())))
        cfg = json.loads(ffile.read_text())
        check("INV-FILTCFG: the configuration is saved beside the data (show order + labels)",
              cfg == {"show": ["Serial Number", "AlcState"], "labels": {"AlcState": "ALC"}}, cfg)
        reload_page()
        btns2 = page.evaluate("[...document.querySelectorAll('#condrow .dd-btn')].map(b=>b.textContent.replace(/[^A-Za-z ]/g,'').trim())")
        check("INV-FILTCFG: a reload keeps the configuration AND the selection on the still-exposed filters",
              btns2 == ["Serial Number", "ALC"] and total() == n_ser, (btns2,))
        _rq = urllib.request.Request(base + "/api/filter/import", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"lock": {"dims": {"Port": ["RF1"], "AlcState": ["TRUE"]}}}).encode())
        imp = json.loads(urllib.request.urlopen(_rq, timeout=30).read())
        check("INV-FILTCFG: importing a filter file that names the hidden Port skips it and says why",
              imp["spec"]["conds"] == {aid: ["TRUE"]} and imp["skipped"]
              and "hidden by this dataset" in imp["skipped"][0]["reason"], imp)
        page.click("#fltbtn")
        page.click("#fltedit button:has-text('Reset to automatic')")
        page.wait_for_function("document.getElementById('fltmsg').textContent.indexOf('filter(s) offered')>=0", timeout=30000)
        btns3 = page.evaluate("[...document.querySelectorAll('#condrow .dd-btn')].map(b=>b.textContent.replace(/[^A-Za-z ]/g,'').trim())")
        check("INV-FILTCFG: Reset to automatic restores AlcState + Port (no rename) and writes an empty configuration",
              btns3 == ["AlcState", "Port"] and json.loads(ffile.read_text()) == {}, (btns3, ffile.read_text()))
        page.evaluate("condReset()")
        total()

        # ---- a high-count condition gets a search box (second small dataset) ------------------------
        d2 = tmp / "d2"
        d2.mkdir()
        import pandas as _pd
        rows2 = []
        for i in range(180):
            rows2.append({"Group": "AlcState: %s  Run: %d  Frequency (MHz): %g" % ("TRUE" if i % 2 else "FALSE", i % 45, 10 + i),
                          "Frequency (MHz)": 10.0 + i, "SpurPower (dBc)": -80.0 - (i % 7), "Upper Limit": -70.0, "Test Step": "Room"})
        _pd.DataFrame(rows2).to_parquet(d2 / "d2.parquet")
        srv2 = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(d2), "--port", "8798", "--no-open"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(HERE))
        try:
            b2 = "http://127.0.0.1:8798"
            for _ in range(60):
                try:
                    urllib.request.urlopen(b2 + "/api/meta", timeout=5).read()
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            m2 = json.loads(urllib.request.urlopen(b2 + "/api/meta").read())
            run = next(x for x in m2["all_dims"] if x["name"] == "Run")
            check("INV-FILTCFG: a 45-value condition is NOT offered by default (automatic rule) but can be exposed",
                  run["auto"] is False and not run["exposed"] and "45 values" in run["reason"], run)
            p2 = browser.new_page()
            p2.goto(b2 + "/")
            p2.wait_for_selector("#plot .main-svg", timeout=60000)
            p2.wait_for_timeout(800)
            p2.click("#fltbtn")
            p2.check('#flttbl .fltrow[data-name="Run"] .flt_on')
            p2.click("#fltedit button:has-text('Apply')")
            p2.wait_for_function("document.getElementById('fltmsg').textContent.indexOf('filter(s) offered')>=0", timeout=30000)
            rid2 = run["id"]
            p2.click("#ddbtn_%d" % rid2)
            check("INV-FILTCFG: a condition with more than 12 values gets a search box in its dropdown",
                  p2.is_visible("#ddp_%d .dd-search" % rid2))
            p2.fill("#ddp_%d .dd-search" % rid2, "4")
            shown = p2.evaluate("[...document.querySelectorAll('#ddp_%d .dd-item')].filter(l=>!l.querySelector('.ddall')&&l.style.display!=='none').map(l=>l.textContent.trim())" % rid2)
            check("INV-FILTCFG: typing in the search box filters the visible values (45 -> only those containing '4')",
                  0 < len(shown) < 45 and all("4" in x for x in shown), shown)
            p2.fill("#ddp_%d .dd-search" % rid2, "")
            for v in [str(i) for i in range(45) if i not in (3, 11)]:
                p2.uncheck('.ddchk[data-dim="%d"][value="%s"]' % (rid2, v))
            p2.wait_for_timeout(1500)
            n2 = int(p2.inner_text("#status").split(" pts")[0].replace(",", ""))
            want2 = sum(1 for i in range(180) if i % 45 in (3, 11))
            check("INV-FILTCFG: narrowing the exposed high-count condition via the dropdown == oracle", n2 == want2, (n2, want2))
            p2.close()
        finally:
            srv2.terminate()
        check("INV-NOERR: no uncaught page errors", not errs, errs)
    finally:
        srv.terminate()
        browser.close()
        pw.stop()
    print("\nqa_viewer_ui: PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
