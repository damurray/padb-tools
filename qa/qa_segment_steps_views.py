"""qa_segment_steps_views -- "Segment by: Spec / Limit / Uncertainty" steps on the non-scatter views (2026-12-31).

The scatter page's three problems (qa_segment_steps) also existed on stat_summary, boxplot, summary, the Environmental
Distribution (KDE) page and Environmental Coverage:

  SV-STABLE    stepping Next through every segment keeps the list the same length (a step's own condition narrowing must
               not rebuild it, also after a later plain update()), reaches the last segment, and Prev walks back
  SV-PRECISION the last segment starts at 10.53688 MHz and is reachable (the lookup rounded the boundary UP and Next stuck)
  SV-UNCHANGED an un-narrowed page whose tightest spec never changes still shows NO step bar (unchanged behaviour)
  SV-NARROWED  the same page with one SpurType unchecked shows the bar (2 segments)
  SV-REBUILD   a user filter change made after a step rebuilds the list from the live selection (not kept stale)
Honest-exits 3 with no browser.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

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
        print("  FAIL  " + desc + (" -- " + str(detail)[:300] if detail else ""))


XS = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 10.53688, 11.0, 12.0, 13.0]
VIEWS = ["scatter", "stat_summary", "boxplot", "summary", "distribution", "env_coverage"]
TEMPS = ("Room", "0.0 Deg C", "55.0 Deg C")


def make_page(tmp: Path, view: str, kind: str) -> Path:
    """kind 'cov': SpurTypes A, B, C each cover one frequency range with their own spec (-60 / -65 / -70), so the tightest
    spec steps three times and a step that narrows SpurType to the one type present would collapse the list.
    kind 'flat': A -60 everywhere, B -50 below 10 MHz / -55 above, C -40 -- the tightest spec (A) never changes."""
    cov = {"A": (lambda x: x < 5, lambda x: -60.0), "B": (lambda x: 5 <= x < 10.5, lambda x: -65.0), "C": (lambda x: x >= 10.5, lambda x: -70.0)}
    flat = {"A": (lambda x: True, lambda x: -60.0), "B": (lambda x: True, lambda x: -50.0 if x < 10 else -55.0), "C": (lambda x: True, lambda x: -40.0)}
    rows = []
    for st, (inr, fn) in (cov if kind == "cov" else flat).items():
        for ser in ("S1", "S2", "S3"):
            for t in TEMPS:
                for x in XS:
                    if not inr(x):
                        continue
                    sp = fn(x)
                    grp = "Serial Number: %s  SpurType: %s  Port: RF1  Test Step: %s  Upper Spec (<=): %.2f" % (ser, st, t, sp)
                    rows.append((grp, x, sp - 20.0 - (hash((ser, x)) % 7), ser, sp))
    df = pd.DataFrame(rows, columns=["Group", "Frequency (MHz)", "Level (dBc)", "Serial Number", "Upper Limit (<=)"])
    csv = tmp / ("%s_%s.csv" % (view, kind))
    df.to_csv(csv, index=False)
    cfg = {"title": view, "x_unit": "MHz", "y_label": "Level (dBc)", "spec_direction": "hi", "scatter_decimate": "off"}
    out = tmp / ("%s_%s.html" % (view, kind))
    getattr(V, "render_" + view)(V.load_scatter(csv, cfg), cfg, out)
    return out


READY = "typeof _recomputeSpecSegments==='function' && typeof _specSegments!=='undefined' && document.getElementById('segKeySel')"
STATE = "() => ({n:_specSegments.length,i:_segIdx,shown:document.getElementById('segTabBar').style.display!=='none'})"
SPURS = "() => [...document.querySelectorAll('input[type=checkbox]')].filter(c => ['A','B','C'].includes(c.value) && c.checked).map(c => c.value).join('')"
SETVALS = """(keep) => { const b=[...document.querySelectorAll('input[type=checkbox]')].filter(c=>['A','B','C'].includes(c.value));
  b.forEach(c=>{ const want=keep.includes(c.value); if(c.checked!==want){ c.checked=want; c.dispatchEvent(new Event('change',{bubbles:true})); } }); }"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        print("  SKIP (browser tier): Playwright not importable (%s)." % exc)
        return 3
    print("qa_segment_steps_views")
    tmp = Path(tempfile.mkdtemp(prefix="seg_views_"))
    try:
        pw = sync_playwright().start()
        browser = pw.chromium.launch()
    except Exception as exc:
        print("  SKIP (browser tier): chromium launch failed (%s)." % exc)
        return 3
    try:
        pg = browser.new_context().new_page()
        errs: list = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:200]))

        def open_page(p):
            pg.goto(p.as_uri())
            pg.evaluate("() => localStorage.clear()")
            pg.goto(p.as_uri())
            pg.wait_for_function(READY, timeout=60000)
            pg.wait_for_timeout(1200)
            pg.evaluate("() => { const s=document.getElementById('segKeySel'); s.value='spec'; segKeyChange(); }")
            pg.wait_for_timeout(500)

        for v in VIEWS:
            cov = make_page(tmp, v, "cov")
            flat = make_page(tmp, v, "flat")
            open_page(cov)
            s0 = pg.evaluate(STATE)
            check("SV-STABLE    %-12s starts with 3 segments and the bar showing" % v, s0["n"] == 3 and s0["shown"], s0)
            seen, lens = [s0["i"]], [s0["n"]]
            for _ in range(4):
                pg.evaluate("() => segTab(1)")
                pg.wait_for_timeout(600)
                st = pg.evaluate(STATE)
                seen.append(st["i"])
                lens.append(st["n"])
            pg.evaluate("() => { try { update(); } catch (e) {} }")
            pg.wait_for_timeout(900)
            st = pg.evaluate(STATE)
            lens.append(st["n"])
            check("SV-STABLE    %-12s Next x4 walks 0,1,2 and stops on the last" % v, seen[:3] == [0, 1, 2] and seen[-1] == 2, seen)
            check("SV-STABLE    %-12s the list never shrinks while stepping or on a later update()" % v, set(lens) == {3}, lens)
            # the Environmental Distribution page keys its raw points to 0.1 MHz, so its boundary is 10.5, not 10.53688 (existing behaviour)
            check("SV-PRECISION %-12s the third segment (starts 10.53688 MHz) is reached" % v,
                  pg.evaluate("(tol) => !!_specSegments[2] && Math.abs(_specSegments[2].lo-10.53688)<tol", 0.06 if v == "distribution" else 1e-9) and seen[2] == 2, seen)
            back = []
            for _ in range(3):
                pg.evaluate("() => segTab(-1)")
                pg.wait_for_timeout(600)
                back.append(pg.evaluate(STATE)["i"])
            check("SV-STABLE    %-12s Prev walks back 1,0,0" % v, back == [1, 0, 0], back)

            # SV-SWITCH: after a Spec step narrowed SpurType, switching the basis (zoom or limit) and back must restore the filters and
            # the full list -- David 2026-12-31: after Auto Zoom the filters had to be reset by hand to get the Spec steps back
            open_page(cov)
            win0 = pg.evaluate("() => PADB_segFreqVals()")
            pg.evaluate("() => segTab(1)")
            pg.wait_for_timeout(700)
            narrowed = pg.evaluate(SPURS)
            win1 = pg.evaluate("() => PADB_segFreqVals()")
            other = pg.evaluate("() => [...document.getElementById('segKeySel').options].map(o=>o.value).includes('zoom') ? 'zoom' : 'limit'")
            for k in (other, "spec"):
                pg.evaluate("(k) => { const s=document.getElementById('segKeySel'); s.value=k; segKeyChange(); }", k)
                pg.wait_for_timeout(1200)
                if k == other:
                    pg.evaluate("() => segTab(1)")     # step in the other basis too (zoom moves the window to its band)
                    pg.wait_for_timeout(700)
            sw = pg.evaluate(STATE)
            win2 = pg.evaluate("() => PADB_segFreqVals()")
            check("SV-SWITCH    %-12s a step moved the frequency window off the full range" % v, win1 != win0, (win0, win1))
            num = lambda w: [round(float(x.split("=")[1]), 3) for x in w]   # a view may re-format the box text (13.0 -> 13.000)
            check("SV-SWITCH    %-12s ... and after %s and back to spec the window is the full range again" % (v, other), num(win2) == num(win0), (win0, win2))
            check("SV-SWITCH    %-12s a step narrowed SpurType to '%s'" % (v, narrowed), narrowed == "B", narrowed)
            check("SV-SWITCH    %-12s after %s and back to spec the filters are restored (SpurType ABC)" % (v, other), pg.evaluate(SPURS) == "ABC", pg.evaluate(SPURS))
            check("SV-SWITCH    %-12s ... and the full 3-segment list is back with the bar showing" % v, sw["n"] == 3 and sw["shown"], sw)
            # a filter the user changed AFTER a step is never put back
            open_page(cov)
            pg.evaluate("() => segTab(1)")
            pg.wait_for_timeout(700)
            pg.evaluate(SETVALS, ["A", "B"])
            pg.wait_for_timeout(1200)
            pg.evaluate("(k) => { const s=document.getElementById('segKeySel'); s.value=k; segKeyChange(); }", other)
            pg.wait_for_timeout(1000)
            check("SV-SWITCH    %-12s a user edit made after the step is left alone on a basis change" % v, pg.evaluate(SPURS) == "AB", pg.evaluate(SPURS))

            open_page(flat)
            s1 = pg.evaluate(STATE)
            check("SV-UNCHANGED %-12s an un-narrowed page whose tightest spec never changes shows no step bar" % v, s1["n"] < 2 and not s1["shown"], s1)
            pg.evaluate(SETVALS, ["A", "B"])
            pg.wait_for_timeout(1500)
            s2 = pg.evaluate(STATE)
            check("SV-NARROWED  %-12s with SpurType C unchecked the step bar appears (2 segments)" % v, s2["n"] == 2 and s2["shown"], s2)
            pg.evaluate("() => segTab(1)")
            pg.wait_for_timeout(700)
            s3 = pg.evaluate(STATE)
            check("SV-NARROWED  %-12s Next moves to segment 2 and the list stays at 2" % v, s3["i"] == 1 and s3["n"] == 2, s3)
            pg.evaluate(SETVALS, ["A"])
            pg.wait_for_timeout(1500)
            s4 = pg.evaluate(STATE)
            check("SV-REBUILD   %-12s a user filter change after a step rebuilds the list from the new selection" % v, s4["n"] < 2 and not s4["shown"], s4)
        check("SV-NOERR     no page errors on any view", not errs, errs[:3])
    finally:
        browser.close()
        pw.stop()
    print("\nPASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
