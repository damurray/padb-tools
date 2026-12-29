r"""qa_pdf_protocol_error.py -- the PDF report survives a DevTools "Protocol error" on a big page.

A fake Playwright (no browser needed) raises Chromium's "Protocol error (Page.printToPDF)" on chosen views:

  PE-RETRY    a protocol error on the first try relaunches the browser and the retry succeeds -> the view IS in the PDF
  PE-SKIP     a protocol error on every try leaves that ONE view out, the other views and the cover are still printed
  PE-MESSAGE  the skip line names the view and its size in MB and says it was too large to print (no raw DevTools text alone)
  PE-ORDINARY an ordinary error (not a browser failure) is skipped WITHOUT a relaunch
  PE-PRED     the failure predicate: protocol error / crash / target closed -> True; an ordinary error -> False

    py qa/qa_pdf_protocol_error.py
"""
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
PASS = FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS ", desc)
    else:
        FAIL += 1
        print("  FAIL ", desc, ("-- " + str(detail)) if detail else "")


def main() -> int:
    try:
        import pypdf
    except Exception as exc:  # noqa: BLE001
        print("qa_pdf_protocol_error: pypdf unavailable (%s) -- ENV-UNAVAILABLE, skipped" % exc)
        return 3
    import padb_pdf_report as R

    launches = []
    plan = {}          # slug -> list of exceptions to raise on successive attempts (then success)
    attempts = {}

    class Page:
        def __init__(self, url):
            self.url = url
        def close(self):
            pass

    class Browser:
        def new_page(self, viewport=None):
            return Page(None)
        def close(self):
            pass

    class Chromium:
        def launch(self, args=None):
            launches.append(1)
            return Browser()

    class PW:
        chromium = Chromium()
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    def fake_prepare(page, url, out_pdf, profile, log, do_filter, filter_site):
        key = Path(url.replace("file:///", "")).stem if url.startswith("file") else url
        from urllib.parse import unquote
        key = unquote(key)
        attempts[key] = attempts.get(key, 0) + 1
        errs = plan.get(key, [])
        if attempts[key] <= len(errs):
            raise errs[attempts[key] - 1]
        w = pypdf.PdfWriter()
        w.add_blank_page(width=612, height=792)
        with open(out_pdf, "wb") as fh:
            w.write(fh)
        return True, None

    mod = types.ModuleType("playwright.sync_api")
    mod.sync_playwright = lambda: PW()
    pkg = types.ModuleType("playwright")
    sys.modules["playwright"] = pkg
    sys.modules["playwright.sync_api"] = mod
    R.check_environment = lambda: (True, "")
    R._prepare_and_print = fake_prepare

    check("PE-PRED: protocol error / crash / target closed are browser failures",
          all(R._is_browser_failure(m) for m in ("Protocol error (Page.printToPDF): Printing failed", "Page crashed!",
                                                 "Target closed", "Browser has been closed")))
    check("PE-PRED: an ordinary error is not", not R._is_browser_failure("ValueError: bad number"))

    PROTO = Exception("Protocol error (Page.printToPDF): Printing failed")
    tmp = Path(tempfile.mkdtemp(prefix="qa_pdfpe_"))
    pairs = []
    for slug in ("scatter", "boxplot", "summary"):
        f = tmp / ("v_%s.html" % slug)
        f.write_text("<html></html>")
        pairs.append((slug, f))
    (tmp / "v_boxplot.html").write_bytes(b"x" * 3_000_000)   # a "3 MB" page, to check the size in the message
    meta = {"view_labels": {"scatter": "Scatter", "boxplot": "Box plot", "summary": "Summary"}, "title": "t"}

    # PE-RETRY
    plan.clear(); attempts.clear(); launches.clear()
    plan["v_scatter"] = [PROTO]            # fails once, succeeds after a relaunch
    logs = []
    out = R.generate_multiview_pdf(pairs, tmp / "a.pdf", meta, log=logs.append)
    check("PE-RETRY: the retry after a relaunch succeeds and the view is printed",
          out is not None and attempts["v_scatter"] == 2 and len(launches) == 2 and not any("Scatter" in l and "!" in l for l in logs),
          (attempts, launches, logs))
    pages_a = len(pypdf.PdfReader(str(out)).pages) if out else 0
    check("PE-RETRY: cover + 3 views in the PDF", pages_a == 4, pages_a)

    # PE-SKIP + PE-MESSAGE
    plan.clear(); attempts.clear(); launches.clear()
    plan["v_boxplot"] = [PROTO, PROTO, PROTO]   # every try fails
    logs = []
    out = R.generate_multiview_pdf(pairs, tmp / "b.pdf", meta, log=logs.append)
    pages_b = len(pypdf.PdfReader(str(out)).pages) if out else 0
    check("PE-SKIP: only the failing view is left out (cover + 2 views)", pages_b == 3, (pages_b, logs))
    line = [l for l in logs if "Box plot" in l and "!" in l]
    check("PE-MESSAGE: the skip line names the view, its size and says too large",
          len(line) == 1 and "too large" in line[0] and "3 MB" in line[0], line)

    # PE-ORDINARY
    plan.clear(); attempts.clear(); launches.clear()
    plan["v_summary"] = [ValueError("boom")]
    logs = []
    R.generate_multiview_pdf(pairs, tmp / "c.pdf", meta, log=logs.append)
    check("PE-ORDINARY: an ordinary error is skipped without a relaunch",
          attempts["v_summary"] == 1 and len(launches) == 1 and any("boom" in l and "skipped" in l for l in logs), (attempts, launches, logs))

    print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
