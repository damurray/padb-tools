"""qa_segment_steps -- the scatter page's "Segment by: Spec / Limit / Uncertainty" steps (2026-12-30).

Found on the real Clock Leakage scatter (several SpurTypes with different specs at the same frequency): with a dropdown narrowed to a few
values there were no Prev/Next buttons, and stepping made the list shrink (9 -> 5 -> 2 segments) until Prev stuck.

  SS-STABLE    stepping Next through every segment and back keeps the list the same length (the step's own narrowing must not
               rebuild the list) and reaches the last segment and returns
  SS-PRECISION a segment that starts at 10.53688 MHz is reachable (the old lookup rounded the boundary UP to 10.537 and never matched)
  SS-UNCHANGED an un-narrowed page whose tightest spec never changes still shows NO step bar (behaviour that existed before)
  SS-NARROWED  the same page with one SpurType unchecked shows the bar, with a label naming every value ("-60 / -50")
  SS-REBUILD   a filter change made by the user after a step rebuilds the list from that selection (it is not kept stale)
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


def make_page(tmp: Path, name: str, spec_a) -> Path:
    """Three SpurTypes at every x: A (spec_a(x)), B (-50 below 10 MHz, -55 above), C (-40 always)."""
    rows = []
    for st, fn in (("A", spec_a), ("B", lambda x: -50.0 if x < 10 else -55.0), ("C", lambda x: -40.0)):
        for ser in ("S1", "S2"):
            for x in XS:
                sp = fn(x)
                grp = "Serial Number: %s  SpurType: %s  Port: RF1  Upper Spec (<=): %.2f" % (ser, st, sp)
                rows.append((grp, x, sp - 20.0, ser, sp))
    df = pd.DataFrame(rows, columns=["Group", "Frequency (MHz)", "Level (dBc)", "Serial Number", "Upper Limit (<=)"])
    csv = tmp / (name + ".csv")
    df.to_csv(csv, index=False)
    cfg = {"title": name, "x_unit": "MHz", "y_label": "Level (dBc)", "spec_direction": "hi", "scatter_decimate": "off"}
    out = tmp / (name + "_scatter.html")
    V.render_scatter(V.load_scatter(csv, cfg), cfg, out)
    return out


READY = "typeof DATA!=='undefined' && typeof _recomputeSpecSegments==='function' && document.getElementById('plot') && document.getElementById('plot').data"


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        print("  SKIP (browser tier): Playwright not importable (%s)." % exc)
        return 3
    print("qa_segment_steps")
    tmp = Path(tempfile.mkdtemp(prefix="seg_steps_"))
    stair = make_page(tmp, "stair", lambda x: -60.0 if x < 5 else (-65.0 if x < 10.53688 else -70.0))
    flat = make_page(tmp, "flat", lambda x: -60.0)
    try:
        pw = sync_playwright().start()
        browser = pw.chromium.launch()
    except Exception as exc:
        print("  SKIP (browser tier): chromium launch failed (%s)." % exc)
        return 3
    try:
        ctx = browser.new_context()
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))

        def open_page(p):
            pg.goto(p.as_uri())
            pg.evaluate("() => localStorage.clear()")
            pg.goto(p.as_uri())
            pg.wait_for_function(READY, timeout=60000)
            pg.wait_for_timeout(600)

        def basis(k):
            pg.evaluate("(k) => { const s=document.getElementById('segKeySel'); s.value=k; segKeyChange(); }", k)
            pg.wait_for_timeout(500)

        def step(d):
            pg.evaluate("(d) => segTab(d)", d)
            pg.wait_for_timeout(500)

        STATE = "() => ({n:_specSegments.length, i:_segIdx, shown:document.getElementById('segTabBar').style.display!=='none', label:document.getElementById('segTabLabel')?document.getElementById('segTabLabel').textContent:''})"

        # ---- SS-STABLE / SS-PRECISION on the stair-step page
        open_page(stair)
        basis("spec")
        s0 = pg.evaluate(STATE)
        check("SS-STABLE    the stair-step page starts with 3 segments and the bar showing", s0["n"] == 3 and s0["shown"], s0)
        seen = [s0["i"]]
        lens = [s0["n"]]
        for _ in range(4):
            step(1)
            st = pg.evaluate(STATE)
            seen.append(st["i"])
            lens.append(st["n"])
        check("SS-STABLE    Next x4 walks 0,1,2 and stops on the last segment", seen[:3] == [0, 1, 2] and seen[-1] == 2, seen)
        check("SS-STABLE    the list never shrinks while stepping", set(lens) == {3}, lens)
        check("SS-PRECISION the last segment starts at 10.53688 MHz and Next reaches it",
              pg.evaluate("() => Math.abs(_specSegments[2].lo-10.53688)<1e-9") and seen[2] == 2, seen)
        back = []
        for _ in range(3):
            step(-1)
            back.append(pg.evaluate(STATE)["i"])
        check("SS-STABLE    Prev walks back 1,0,0", back == [1, 0, 0], back)

        # ---- SS-UNCHANGED / SS-NARROWED / SS-REBUILD on the flat page (tightest spec never changes)
        open_page(flat)
        basis("spec")
        s1 = pg.evaluate(STATE)
        check("SS-UNCHANGED an un-narrowed page whose tightest spec never changes shows no step bar", s1["n"] < 2 and not s1["shown"], s1)
        pg.evaluate("""() => { const b=[...document.querySelectorAll('.fchk[data-col="_grp_SpurType"]')]; b.forEach(c=>{c.checked=(c.value!=='C');}); b[0].dispatchEvent(new Event('change',{bubbles:true})); }""")
        pg.wait_for_timeout(1200)
        s2 = pg.evaluate(STATE)
        check("SS-NARROWED  with SpurType C unchecked the step bar appears (2 segments)", s2["n"] == 2 and s2["shown"], s2)
        check("SS-NARROWED  the label names every selected value", "-60 / -50" in s2["label"], s2)
        step(1)
        s3 = pg.evaluate(STATE)
        check("SS-NARROWED  Next moves to segment 2 and the list stays at 2", s3["i"] == 1 and s3["n"] == 2, s3)
        # user edit after a step: only SpurType A selected -> its tightest spec never changes -> no bar, list rebuilt (not kept)
        pg.evaluate("""() => { const b=[...document.querySelectorAll('.fchk[data-col="_grp_SpurType"]')]; b.forEach(c=>{c.checked=(c.value==='A');}); b[0].dispatchEvent(new Event('change',{bubbles:true})); }""")
        pg.wait_for_timeout(1200)
        s4 = pg.evaluate(STATE)
        check("SS-REBUILD   a user filter change after a step rebuilds the list from the new selection", s4["n"] < 2 and not s4["shown"], s4)
        check("SS-NOERR     no page errors", not errs, errs)
        ctx.close()
    finally:
        browser.close()
        pw.stop()
    print("\nPASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
