r"""qa_histogram.py -- the histogram view judges every measurement against its OWN
limit and names the failing units.

Real bug (RF detectors pod): ten detectors, each with its own Lower/Upper Limit,
were plotted on one histogram that took the FIRST row's limit as one global spec,
so 179 good measurements showed as failing and the one real failure was lost in
them. Here an independent oracle (plain python over the CSV) gives the failing
rows per serial; the rendered page must agree.

Honest-exits 3 when no browser is available. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
PASS = FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s -- %s" % (desc, detail))


HDR = ('"Analysis Type","Model(s)","Algorithm -> Result","Units","Group","Serial Number",'
       '"Det (V)","Name","Lower Limit (>=)","Upper Limit (<=)"')


def write_csv(path, rows):
    """rows: (serial, name, value, lo, hi) -> the PADB scatter-CSV layout."""
    def f(x):
        return "NA" if x is None else repr(x)
    lines = [HDR]
    for ser, name, v, lo, hi in rows:
        lines.append('"ScatterPlot","SG6311A","Det","V","Name: %s  Test Event Status: P","%s",%s,"%s",%s,%s'
                     % (name, ser, f(v), name, f(lo), f(hi)))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def oracle(rows):
    """failing rows -> {serial: {name: count}} using each row's OWN limit."""
    out = {}
    for ser, name, v, lo, hi in rows:
        if v is None:
            continue
        if (hi is not None and v > hi) or (lo is not None and v < lo):
            out.setdefault(ser, {})
            out[ser][name] = out[ser].get(name, 0) + 1
    return out


SERIALS = ["US%d" % (100 + i) for i in range(6)]


def varied_rows():
    # three detectors with DIFFERENT limits; the first row's limit (0.9..1.2) is
    # wrong for the other two, so a global spec fails all of 'B' and some of 'C'.
    rows = []
    lim = {"A Det": (0.9, 1.2), "B Det": (0.1, 0.5), "C Det": (None, 0.9), "D NoLimit": (None, None)}
    base = {"A Det": 1.05, "B Det": 0.3, "C Det": 0.6, "D NoLimit": 7.0}
    for s_i, ser in enumerate(SERIALS):
        for name, (lo, hi) in lim.items():
            for rep in range(3):
                v = round(base[name] + 0.01 * rep + 0.001 * s_i, 4)
                rows.append([ser, name, v, lo, hi])
    # real failures: US102 A high (x2); US104 B low (x1) and C high (x1)
    for r in rows:
        if r[0] == "US102" and r[1] == "A Det" and r[2] >= 1.06:
            r[2] = 1.31
        if r[0] == "US104" and r[1] == "B Det" and r[2] < 0.31:
            r[2] = 0.05
        if r[0] == "US104" and r[1] == "C Det" and r[2] < 0.61:
            r[2] = 0.95
    # an unmeasured row (NA value) must be ignored, a limitless detector never fails
    rows.append(["US100", "A Det", None, 0.9, 1.2])
    return [tuple(r) for r in rows]


def uniform_rows():
    rows = []
    for s_i, ser in enumerate(SERIALS):
        for name in ("A Det", "B Det"):
            for rep in range(3):
                rows.append((ser, name, round(0.5 + 0.1 * rep + 0.01 * s_i, 4), 0.4, 0.8))
    rows[3] = (rows[3][0], rows[3][1], 0.95, 0.4, 0.8)
    return rows


def build(work, tag, rows):
    csv = work / ("%s.csv" % tag)
    write_csv(csv, rows)
    job = work / ("%s_job.json" % tag)
    job.write_text(json.dumps({"description": tag, "title_prefix": tag, "y_label": "Det",
                               "csv_path": str(csv).replace("\\", "/"), "results_dir": tag + "_out",
                               "spec_direction": "auto", "views": ["histogram"], "publish_to": ""}), encoding="utf-8")
    r = subprocess.run([sys.executable, str(HERE / "padb_v2.py"), str(job), "--no-publish"],
                       capture_output=True, text=True, cwd=str(work))
    page = next((work / (tag + "_out")).glob("*_histogram.html"), None)
    return page, r


def main():
    global PASS, FAIL
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = pw.chromium.launch()
    except Exception as exc:
        print("  SKIP (browser tier): %s" % exc)
        print("PASS=0 FAIL=0")
        return 3
    work = Path(tempfile.mkdtemp(prefix="qa_hist_"))

    def probe(page_path, js):
        pg = br.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("file:///" + str(page_path).replace("\\", "/"))
        pg.wait_for_timeout(1500)
        return pg, errs

    # ---- limits that differ by condition ---------------------------------
    rows = varied_rows()
    page, r = build(work, "varied", rows)
    check("varied-limit CSV builds a histogram page", page is not None, (r.stdout + r.stderr)[-300:])
    if page:
        want = oracle(rows)
        n_fail = sum(sum(d.values()) for d in want.values())
        pg, errs = probe(page, "")
        check("per-row limits detected (limits differ by condition)", pg.evaluate("_hPerRow()") is True)
        check("no single global limit is applied", pg.evaluate("LIMIT_HI===null&&LIMIT_LO===null"))
        pg.select_option("#h_pf", "fail")
        pg.wait_for_timeout(500)
        got = pg.evaluate("_hFilteredIdx().length")
        check("'Fail only' shows exactly the %d measurements failing their OWN limit (a global first-row limit would show more)" % n_fail,
              got == n_fail, got)
        pg.select_option("#h_pf", "pass")
        pg.wait_for_timeout(300)
        total = pg.evaluate("VALUES.length")
        check("'Pass only' is the exact complement", pg.evaluate("_hFilteredIdx().length") == total - n_fail)
        pg.select_option("#h_pf", "all")
        pg.wait_for_timeout(300)
        # failing-units panel == oracle
        panel = pg.evaluate("""(function(){ _hFailPanel(); var out={};
            document.querySelectorAll('#h_fail_panel tbody tr').forEach(function(tr){ var td=tr.children;
              out[td[0].textContent]={f:parseInt(td[1].textContent),n:parseInt(td[2].textContent),c:td[3].textContent}; });
            return out; })()""")
        check("failing-units panel lists exactly the failing serials %s" % sorted(want),
              sorted(panel) == sorted(want), sorted(panel))
        check("per-serial failure counts match the oracle",
              all(panel.get(s, {}).get("f") == sum(d.values()) for s, d in want.items()),
              {s: panel.get(s, {}).get("f") for s in want})
        meas = {}
        for ser, name, v, lo, hi in rows:
            if v is not None:
                meas[ser] = meas.get(ser, 0) + 1
        check("measured count is the unit's real total (not just its failures)",
              all(panel[s]["n"] == meas[s] for s in panel), {s: panel[s]["n"] for s in panel})
        check("each failing unit names WHICH conditions failed",
              all(any(name in panel[s]["c"] for name in want[s]) and all(n in panel[s]["c"] for n in want[s]) for s in want),
              {s: panel[s]["c"] for s in panel})
        # stats table out-of-spec % (All row)
        pg.evaluate("toggleStats()")
        pg.wait_for_timeout(700)
        allrow = pg.evaluate("""(function(){ var tr=document.querySelector('#h_stats tbody tr'); return tr?tr.children[7].textContent:null; })()""")
        nmeas = sum(1 for r_ in rows if r_[2] is not None)
        check("stats 'All' out-of-spec pct == oracle (%.1f%%)" % (100.0 * n_fail / nmeas),
              allrow == "%.1f%%" % (100.0 * n_fail / nmeas), allrow)
        # per-condition rows of the stats table == oracle
        byname = {}
        for ser, name, v, lo, hi in rows:
            if v is not None:
                e = byname.setdefault(name, [0, 0])
                e[0] += 1
                if (hi is not None and v > hi) or (lo is not None and v < lo):
                    e[1] += 1
        tbl = pg.evaluate("""(function(){ var o={}; document.querySelectorAll('#h_stats tbody tr').forEach(function(tr){ o[tr.children[0].textContent]=tr.children[7].textContent; }); return o; })()""")
        bad_rows = []
        for name, (n_, f_) in byname.items():
            key = next((k for k in tbl if k.startswith("Name=" + name)), None)
            if key is None or tbl[key] != "%.1f%%" % (100.0 * f_ / n_):
                bad_rows.append((name, key and tbl[key], "%.1f%%" % (100.0 * f_ / n_)))
        check("each condition's % out-of-spec in the stats table == its own-limit oracle", not bad_rows, bad_rows)
        # failing-units panel keeps the units' real totals even while 'Fail only' is selected
        pg.select_option("#h_pf", "fail")
        pg.wait_for_timeout(400)
        panel2 = pg.evaluate("""(function(){ var out={}; document.querySelectorAll('#h_fail_panel tbody tr').forEach(function(tr){ var td=tr.children; out[td[0].textContent]=parseInt(td[2].textContent); }); return out; })()""")
        check("with 'Fail only' selected the panel still shows each unit's full measured count",
              all(panel2.get(s_) == meas[s_] for s_ in want), panel2)
        pg.select_option("#h_pf", "all")
        pg.wait_for_timeout(300)
        # export carries each row's own limit + verdict
        with pg.expect_download() as dl:
            pg.evaluate("hExportCsv()")
        text = Path(dl.value.path()).read_text(encoding="utf-8").splitlines()
        hdr = text[0].split(",")
        check("export has Upper/Lower limit columns and an Out of spec flag", "Upper limit" in hdr and "Lower limit" in hdr and "Out of spec" in hdr, hdr)
        ys = sum(1 for ln in text[1:] if ln.rstrip().endswith(",Y"))
        check("export flags exactly the failing rows Y (%d)" % n_fail, ys == n_fail, ys)
        # hover over a bar names the units in that bin (serial, repeat count, FAIL) -- vs an independent binning
        hv = pg.evaluate("""(function(){ var gd=document.getElementById('plot'); var h=gd.data.filter(function(t){return t.type==='histogram';});
            return {start:h[0].xbins.start,size:h[0].xbins.size,skip:h.every(function(t){return t.hoverinfo==='skip';}),
              lay:gd.data.filter(function(t){return t.meta==='serialhover';}).map(function(t){return {name:t.name,x:t.x,y:t.y,txt:t.customdata,leg:t.showlegend};})}; })()""")
        check("hover layer: one invisible bar layer per condition, hidden from the legend, and the bars' own hover is silenced",
              hv["skip"] and len(hv["lay"]) == 4 and not any(l["leg"] for l in hv["lay"]), (hv["skip"], len(hv["lay"])))
        import math
        bad_h = []
        for lay in hv["lay"]:
            cname = lay["name"].replace("Name=", "")
            exp = {}
            for ser, name, v, lo, hi in rows:
                if v is None or name != cname:
                    continue
                bi = int(math.floor((v - hv["start"]) / hv["size"]))
                e = exp.setdefault(bi, {})
                u = e.setdefault(ser, [0, 0])
                u[0] += 1
                if (hi is not None and v > hi) or (lo is not None and v < lo):
                    u[1] += 1
            got = {}
            for x, y, t in zip(lay["x"], lay["y"], lay["txt"]):
                bi = int(math.floor((x - hv["start"]) / hv["size"]))
                lines = t.split("<br>")
                units = {}
                for ln in lines[3:]:
                    if ln.startswith("+"):
                        continue
                    f = ln.endswith(" FAIL")
                    ln = ln[:-5] if f else ln
                    n = 1
                    if ln.endswith(")") and " (" in ln:
                        ln, n = ln[:ln.rindex(" (")], int(ln[ln.rindex(" (") + 2:-1])
                    units[ln] = [n, 1 if f else 0]
                got[bi] = (y, units)
            if sorted(got) != sorted(exp):
                bad_h.append((cname, "bins", sorted(got), sorted(exp)))
                continue
            for bi, e in exp.items():
                y, units = got[bi]
                if y != sum(u[0] for u in e.values()) or {k_: [v_[0], 1 if v_[1] else 0] for k_, v_ in e.items()} != units:
                    bad_h.append((cname, bi, y, units, e))
        check("each bar's hover lists exactly its units with repeat counts and FAIL marks (independent binning)", not bad_h, bad_h[:2])
        # the layer follows the filters: Fail only -> only the failing units remain in the hover
        pg.select_option("#h_pf", "fail")
        pg.wait_for_timeout(500)
        fl_units = pg.evaluate("""(function(){ var o=[]; document.getElementById('plot').data.filter(function(t){return t.meta==='serialhover';}).forEach(function(t){ t.customdata.forEach(function(x){ x.split('<br>').slice(3).forEach(function(l){ o.push(l); }); }); }); return o; })()""")
        import re as _re
        fl_n = sum(int(m.group(1)) if (m := _re.search(r" \((\d+)\) FAIL$", l)) else 1 for l in fl_units)
        check("hover follows 'Fail only': every unit listed is a failing one and they account for all %d failures" % n_fail,
              fl_n == n_fail and all(l.endswith(" FAIL") for l in fl_units), fl_units)
        pg.select_option("#h_pf", "all")
        pg.wait_for_timeout(300)
        # Clear auto-exclusion: restores the data AND refreshes the (otherwise stale) preview
        pg.select_option("#h_auto_basis", "iqr")
        pg.select_option("#h_auto_level", "moderate")
        pg.evaluate("hAutoFilterPreview(); _hMergeAuto(['0','1','2']); window._histAutoResult='STALE';")
        n_ex = pg.evaluate("document.getElementById('h_n').textContent")
        check("header names the auto-excluded count (3)", "3 auto-excluded" in n_ex, n_ex)
        pg.evaluate("[].slice.call(document.querySelectorAll('button')).filter(function(b){return /Clear auto-exclusion/.test(b.textContent);})[0].click()")
        pg.wait_for_timeout(300)
        st = pg.evaluate("({ex:_hAutoExcl.size, n:_hFilteredIdx().length, hn:document.getElementById('h_n').textContent, res:window._histAutoResult})")
        check("Clear auto-exclusion empties the set and restores every measurement",
              st["ex"] == 0 and st["n"] == total and "auto-excluded" not in st["hn"], st)
        check("Clear auto-exclusion recomputes the preview (not left stale)", st["res"] != "STALE", st)
        check("no page errors (varied)", not errs, errs)
        pg.close()

    # ---- uniform limits keep the scalar path -------------------------------
    rows_u = uniform_rows()
    page_u, r2 = build(work, "uniform", rows_u)
    check("uniform-limit CSV builds", page_u is not None, (r2.stdout + r2.stderr)[-300:])
    if page_u:
        want_u = oracle(rows_u)
        n_u = sum(sum(d.values()) for d in want_u.values())
        pg, errs = probe(page_u, "")
        check("uniform limits stay the single page limit (no per-row arrays)",
              pg.evaluate("_hPerRow()") is False and pg.evaluate("LIMIT_HI===0.8&&LIMIT_LO===0.4"))
        pg.select_option("#h_pf", "fail")
        pg.wait_for_timeout(400)
        check("uniform: 'Fail only' count == oracle (%d)" % n_u, pg.evaluate("_hFilteredIdx().length") == n_u)
        pg.select_option("#h_pf", "all")
        pg.wait_for_timeout(300)
        pg.evaluate("_hFailPanel()")
        names = pg.evaluate("Array.from(document.querySelectorAll('#h_fail_panel tbody tr td:first-child')).map(function(t){return t.textContent;})")
        check("uniform: failing-units panel == oracle serials", sorted(names) == sorted(want_u), names)
        check("no page errors (uniform)", not errs, errs)
        pg.close()

    br.close()
    pw.stop()
    print("\nqa_histogram: %d passed, %d failed" % (PASS, FAIL))
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
