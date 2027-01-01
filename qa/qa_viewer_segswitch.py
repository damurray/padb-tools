r"""qa_viewer_segswitch.py -- BROWSER-tier QA of the parquet viewer's Segment-step basis switch (2026-12-31).

After a band (or any) step the x window stayed on that band when another basis was chosen, without saying so (David 2026-12-31).

  VS-WINDOW   band step -> choose Spec/limit stairs: the x window is the full range again
  VS-STEP     ... and the first stair step then moves the window to that stair (the restore did not break stepping)
  VS-USER     a filter the user changed AFTER a step is left alone on a basis change (window not forced back either)
  VS-NOERR    no uncaught page errors

Honest-exits 3 when Playwright/Chromium is unavailable.   py qa/qa_viewer_segswitch.py
"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
sys.path.insert(0, str(Path(__file__).resolve().parent))
PASS = FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS ", desc)
    else:
        FAIL += 1
        print("  FAIL ", desc, ("-- " + str(detail)) if detail else "")


WIN = "() => [+document.getElementById('flo').value, +document.getElementById('fhi').value, META.x_min, META.x_max]"


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        browser = pw.chromium.launch()
    except Exception as exc:  # noqa: BLE001
        print("qa_viewer_segswitch: no Playwright/Chromium (%s) -- ENV-UNAVAILABLE, skipped" % exc)
        return 3
    from qa_viewer_ui import make_fixture
    tmp = Path(tempfile.mkdtemp(prefix="qa_vsw_"))
    make_fixture(tmp)
    port = 8799
    srv = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(tmp), "--port", str(port), "--no-open"],
                           stdout=open(str(tmp / "server.log"), "w"), stderr=subprocess.STDOUT, cwd=str(HERE))
    base = "http://127.0.0.1:%d" % port
    try:
        for _ in range(240):
            try:
                urllib.request.urlopen(base + "/api/meta", timeout=10).read()
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        else:
            print("qa_viewer_segswitch: viewer server did not start")
            return 1
        page = browser.new_page(viewport={"width": 1366, "height": 900})
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))

        def fresh():
            page.goto(base + "/")
            page.evaluate("() => localStorage.clear()")
            page.goto(base + "/")
            page.wait_for_selector("#plot .main-svg", timeout=60000)
            page.wait_for_timeout(1000)

        def basis(k):
            page.evaluate("async (k) => { const s=document.getElementById('segbasis'); s.value=k; await _segChanged(); }", k)
            page.wait_for_timeout(900)

        def step(d):
            page.evaluate("async (d) => { await _segStep(d); }", d)
            page.wait_for_timeout(900)

        fresh()
        basis("band")
        step(1)
        w1 = page.evaluate(WIN)
        check("VS-WINDOW precondition: a band step moved the window off the full range", (w1[0], w1[1]) != (w1[2], w1[3]), w1)
        basis("spec")
        w2 = page.evaluate(WIN)
        check("VS-WINDOW choosing Spec/limit stairs after a band step restores the full x window", (w2[0], w2[1]) == (w2[2], w2[3]), w2)
        step(1)
        w3 = page.evaluate(WIN)
        check("VS-STEP   the first stair step then moves the window (stepping still works)", (w3[0], w3[1]) != (w3[2], w3[3]) or page.evaluate("() => _segs.length") < 2, w3)

        fresh()
        basis("band")
        step(1)
        page.evaluate("() => { const c=[...document.querySelectorAll('.condchk')][0]; c.checked=!c.checked; syncCondRow(); }")
        before = page.evaluate("() => [...document.querySelectorAll('.condchk')].map(c=>c.checked?1:0).join('')")
        w4 = page.evaluate(WIN)
        basis("spec")
        after = page.evaluate("() => [...document.querySelectorAll('.condchk')].map(c=>c.checked?1:0).join('')")
        w5 = page.evaluate(WIN)
        check("VS-USER   a condition filter the user changed after a step is left alone", before == after, (before, after))
        check("VS-USER   ... and the window is not forced back either (the selection is the user's now)", (w5[0], w5[1]) == (w4[0], w4[1]), (w4, w5))
        check("VS-NOERR  no uncaught page errors", not errs, errs[:3])
    finally:
        srv.terminate()
        browser.close()
        pw.stop()
    print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
