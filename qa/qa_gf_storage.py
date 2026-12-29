"""qa_gf_storage -- the Global Filter fits in the browser's storage, says so when it does not, and shows it is working (2026-12-28).

Found on the real Harmonics boxplot: "Keep only what's shown" made 88,243 point entries (each carrying the whole ~280 character condition
text, ~28 MB as text) and the browser's ~5 MB quota per address refused the save -- and the next dialog still claimed success.

  GS-ROUNDTRIP  a long list is STORED as a dictionary (v:2) yet every reader still gets the ordinary {v:1, excluded:[...]} text, equal to
                what was written, including keys that are not 4 parts, empty parts and non-ASCII text
  GS-SMALL      a short list is stored exactly as before (v:1)
  GS-QUOTA      88,000 realistic keys: the plain JSON is refused by the quota (control), the Global Filter key accepts it
  GS-SAVEFAIL   storage full: the save reports failure (False), changes nothing, and does not claim success
  GS-FALLBACK   Keep only what's shown with storage full: the dialog says the list was too big, the filters are LOCKED instead, and the
                dialog never says "added N exclusion entries"
  GS-BUSY       the Global Filter buttons run behind the busy chip with their own wording; the chip is gone afterwards
Honest-exits 3 with no browser.
"""
from __future__ import annotations

import re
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
        print("  FAIL  " + desc + (" -- " + str(detail)[:300] if detail else ""))


def make_page(tmp: Path) -> Path:
    rng = np.random.default_rng(3)
    rows = []
    for s in ("S1", "S2", "S3"):
        for mode in (0, 1):
            for i in range(120):
                f = 10.0 + i
                rows.append(("Serial Number: %s  Mode: %d  Port: RF1" % (s, mode), f, -80 + rng.normal(0, 2), s))
    df = pd.DataFrame(rows, columns=["Group", "Frequency (MHz)", "Level (dBc)", "Serial Number"])
    df["Upper Limit (<=)"] = -60.0
    csv = tmp / "gs.csv"
    df.to_csv(csv, index=False)
    cfg = {"title": "gs", "x_unit": "MHz", "y_label": "Level (dBc)", "spec_direction": "hi"}
    out = tmp / "gs_boxplot.html"
    V.render_boxplot(V.load_scatter(csv, cfg), cfg, out)
    return out


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        print("  SKIP (browser tier): Playwright not importable (%s)." % exc)
        return 3
    print("qa_gf_storage")
    tmp = Path(tempfile.mkdtemp(prefix="gf_store_"))
    page_file = make_page(tmp)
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
        dialogs = []
        pg.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
        pg.goto(page_file.as_uri())
        pg.wait_for_function("typeof BOX_DATA!=='undefined' && document.getElementById('plot') && document.getElementById('plot').data", timeout=60000)
        pg.wait_for_timeout(800)

        r = pg.evaluate("""() => {
          const keys=[]; for(let i=0;i<20000;i++) keys.push('US'+(60000000+i%50)+'||Mode: '+(i%3)+'  Port: RF1  Datapack: dp'+(i%7)+'||'+['0.0','20.0','55.0'][i%3]+'||'+(1000+i)+' MHz');
          keys.push('odd-key-without-parts'); keys.push('a||b'); keys.push('\\u00e9\\u00e8||c\\u00fc||t||f'); keys.push('x||||y||');
          localStorage.setItem(GF_KEY, JSON.stringify({v:1,excluded:keys}));
          const stored=PADB_gfRawForTest(GF_KEY);
          const back=JSON.parse(localStorage.getItem(GF_KEY));
          const a=keys.slice().sort(), b=back.excluded.slice().sort();
          return {v:JSON.parse(stored).v, storedLen:stored.length, plainLen:JSON.stringify({v:1,excluded:keys}).length, same:JSON.stringify(a)===JSON.stringify(b), n:back.excluded.length, nIn:keys.length};
        }""")
        check("GS-ROUNDTRIP a 20,000-key list is stored as v2", r["v"] == 2, r)
        check("GS-ROUNDTRIP the stored text is less than half the plain size (%d vs %d chars)" % (r["storedLen"], r["plainLen"]), r["storedLen"] * 2 < r["plainLen"], r)
        check("GS-ROUNDTRIP readers get the same %d keys back (odd and non-ASCII keys included)" % r["nIn"], r["same"] and r["n"] == r["nIn"], r)

        r = pg.evaluate("""() => { localStorage.setItem(GF_KEY, JSON.stringify({v:1,excluded:['A||c||manual||0','B||c||manual||0']}));
          const s=JSON.parse(PADB_gfRawForTest(GF_KEY)); return {v:s.v, n:(s.excluded||[]).length}; }""")
        check("GS-SMALL  a short list stays v1 exactly as before", r["v"] == 1 and r["n"] == 2, r)

        r = pg.evaluate("""() => {
          localStorage.clear();
          const keys=[]; for(let i=0;i<88000;i++) keys.push('US'+(60000000+i%56)+'||Mode: '+(i%5)+'  Port: RF1  Test Event Status: P  Datapack: '+('dp'+(i%40)).padEnd(60,'x')+'  Process Center: '+('pc'+(i%9)).padEnd(80,'y')+'  Vernier: '+('v'+(i%11)).padEnd(60,'z')+'||'+['0.0','20.0','55.0'][i%3]+'||'+(1000+i%373)+' MHz');
          const plain=JSON.stringify({v:1,excluded:keys});
          let plainFail=false; try{ localStorage.setItem('control_plain_copy',plain); }catch(e){ plainFail=true; }
          localStorage.removeItem('control_plain_copy');
          let gfOk=true; try{ localStorage.setItem(GF_KEY,plain); }catch(e){ gfOk=false; }
          const n=gfOk?JSON.parse(localStorage.getItem(GF_KEY)).excluded.length:-1;
          const storedLen=gfOk?PADB_gfRawForTest(GF_KEY).length:-1;
          return {plainMB:Math.round(plain.length/1e5)/10, plainFail, gfOk, n, ratio:gfOk?Math.round(plain.length/storedLen):0, storedMB:Math.round(storedLen/1e5)/10};
        }""")
        check("GS-QUOTA  control: the plain %.1f MB list is refused by the quota" % r["plainMB"], r["plainFail"], r)
        check("GS-QUOTA  the Global Filter key accepts the same 88,000 keys and returns all of them", r["gfOk"] and r["n"] == 88000, r)
        check("GS-QUOTA  stored at %.1f MB, %dx smaller than the plain text (well inside a 5 MB quota)" % (r["storedMB"], r["ratio"]), r["ratio"] >= 10 and r["storedMB"] < 3, r)
        pg.evaluate("() => localStorage.clear()")

        # fill the storage to the brim, then try to save
        r = pg.evaluate("""() => {
          localStorage.clear(); const chunk='x'.repeat(100000);
          try{ for(let i=0;i<200;i++) localStorage.setItem('fill'+i,chunk); }catch(e){}
          let nb=0; try{ for(;nb<5000;nb++) localStorage.setItem('fillb'+nb,'y'.repeat(1000)); }catch(e){}
          try{ for(let j=0;j<5000;j++) localStorage.setItem('fillc'+j,'y'.repeat(50)); }catch(e){}
          try{ for(let j=0;j<5000;j++) localStorage.setItem('filld'+j,'y'); }catch(e){}
          const ok=_mergeGf(['S1||c||55.0||10 MHz','S2||c||55.0||11 MHz'],true);
          return {ok, has: localStorage.getItem(GF_KEY)};
        }""")
        check("GS-SAVEFAIL storage full: _mergeGf returns false and stores nothing", r["ok"] is False and r["has"] is None, r)
        n0 = len(dialogs)
        pg.evaluate("() => { _mergeGf(['S1||c||55.0||10 MHz']); }")
        check("GS-SAVEFAIL a non-quiet failure tells the user nothing was changed (never 'added')",
              len(dialogs) == n0 + 1 and "could not be saved" in dialogs[-1] and "added" not in dialogs[-1], dialogs[n0:])

        # Keep only what's shown with storage full -> fallback (free a little room for the lock itself)
        pg.evaluate("""() => { for(let j=0;j<3;j++) localStorage.removeItem('fillb'+j); document.getElementById('box_freq_lo').value=10; document.getElementById('box_freq_hi').value=14; update(); }""")
        pg.wait_for_timeout(500)
        n0 = len(dialogs)
        pg.evaluate("() => keepPopulationAsGf()")
        msg = dialogs[n0] if len(dialogs) > n0 else ""
        check("GS-FALLBACK the dialog says the list was too big and what was done instead", "too big" in msg and "LOCKED" in msg, msg[:200])
        check("GS-FALLBACK the dialog never claims entries were added", not re.search(r"added \d+ exclusion", msg), msg[:200])
        lock = pg.evaluate("() => (typeof PADB_lockGet==='function')?PADB_lockGet():null")
        check("GS-FALLBACK the filters are locked", bool(lock), lock)
        pg.evaluate("() => localStorage.clear()")

        # busy chip with the button's own wording
        r = pg.evaluate("""() => new Promise(res=>{
          let seen=null;
          PADB_busyRun('Applying test action&hellip;', function(){ const c=document.getElementById('padb_upd_busy'); seen={shown:c&&c.style.display==='block', txt:c?c.textContent:''}; });
          setTimeout(()=>{ const c=document.getElementById('padb_upd_busy'); res({seen, after:c?c.style.display:'none'}); },400);
        })""")
        check("GS-BUSY   the chip shows with the action's wording while it runs", r["seen"] and r["seen"]["shown"] and "Applying test action" in r["seen"]["txt"], r)
        check("GS-BUSY   the chip is gone afterwards", r["after"] == "none", r)
        html = page_file.read_text(encoding="utf-8", errors="replace")
        wired = all(("PADB_busyRun(\\'" in html) and (fn in html) for fn in ("keepPopulationAsGf", "setFilterAsGf", "applyGlobalFilter", "_boxAddLockToGf"))
        btns = re.findall(r'onclick="PADB_busyRun\(\'([^\']+)\',([A-Za-z_]+)\)"', html)
        check("GS-BUSY   the four boxplot Global Filter buttons run behind the chip (%d found)" % len(btns),
              sorted(b[1] for b in btns) == sorted(["keepPopulationAsGf", "setFilterAsGf", "applyGlobalFilter", "_boxAddLockToGf"]), btns)
        check("GS-NOERR  no page errors", not errs, errs)
        ctx.close()
    finally:
        browser.close()
        pw.stop()
    print("\nPASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
