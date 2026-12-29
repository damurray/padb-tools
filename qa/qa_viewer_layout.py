r"""qa_viewer_layout.py -- BROWSER-tier QA of the parquet viewer's one-screen layout.

The control rows and the plot must fit ONE screen (no scrolling up and down to pick a button and then read the plot):

  VL-FIT      at 1366x768 and 1920x1080 the page does not scroll and the plot's bottom edge is inside the window
  VL-PLOT     the plot is a usable size (>= 360 px high; fills the space the controls leave)
  VL-GROW     a taller window gives a taller plot (the plot takes the leftover space, it is not a fixed height)
  VL-RESIZE   the drawn Plotly graph follows its box (no blank band / overflow) after a window resize
  VL-SMALL    a very small window keeps a 360 px plot and scrolls instead of squashing it
  VL-NOERR    no uncaught page errors

Honest-exits 3 when Playwright/Chromium is unavailable.   py qa/qa_viewer_layout.py
"""
import json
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


MEASURE = """() => { const p=document.getElementById('plot').getBoundingClientRect();
  const g=document.querySelector('#plot .main-svg');
  return {ih:innerHeight, sh:document.documentElement.scrollHeight, bottom:p.bottom, ph:p.height,
          svgh:g?g.getBoundingClientRect().height:-1}; }"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        browser = pw.chromium.launch()
    except Exception as exc:  # noqa: BLE001
        print("qa_viewer_layout: no Playwright/Chromium (%s) -- ENV-UNAVAILABLE, skipped" % exc)
        return 3
    from qa_viewer_ui import make_fixture
    tmp = Path(tempfile.mkdtemp(prefix="qa_vlay_"))
    make_fixture(tmp)
    port = 8793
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
            print("qa_viewer_layout: viewer server did not start")
            return 1
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(base + "/")
        page.wait_for_selector("#plot .main-svg", timeout=60000)
        page.wait_for_timeout(1200)

        m1 = page.evaluate(MEASURE)
        check("VL-FIT: 1366x768 -- no scrolling, plot bottom inside the window", m1["sh"] <= m1["ih"] + 1 and m1["bottom"] <= m1["ih"] + 1, m1)
        check("VL-PLOT: 1366x768 -- plot at least 360 px high", m1["ph"] >= 359, m1)

        page.set_viewport_size({"width": 1920, "height": 1080})
        page.wait_for_timeout(1200)
        m2 = page.evaluate(MEASURE)
        check("VL-FIT: 1920x1080 -- no scrolling, plot bottom inside the window", m2["sh"] <= m2["ih"] + 1 and m2["bottom"] <= m2["ih"] + 1, m2)
        check("VL-GROW: the taller window gives a taller plot", m2["ph"] > m1["ph"] + 100, (m1["ph"], m2["ph"]))
        check("VL-RESIZE: the drawn graph follows its box", abs(m2["svgh"] - m2["ph"]) <= 4, m2)

        page.set_viewport_size({"width": 1366, "height": 420})
        page.wait_for_timeout(1200)
        m3 = page.evaluate(MEASURE)
        check("VL-SMALL: a very small window keeps a 360 px plot and scrolls", m3["ph"] >= 359 and m3["sh"] > m3["ih"], m3)

        check("VL-NOERR: no uncaught page errors", not errs, errs[:2])
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except Exception:  # noqa: BLE001
            srv.kill()
        browser.close()
        pw.stop()
    print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
