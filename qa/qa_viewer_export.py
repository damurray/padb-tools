"""qa_viewer_export -- the viewer's "Export data (CSV)": the filtered population behind the overview plot.

  EX-ALL     no filter: every row and every original column of the dataset
  EX-SITE    Site filter: exactly the rows pandas selects
  EX-WINDOW  x window: lo <= x <= hi
  EX-PF      Passing / Failing: exact complement of each other, failing rows really exceed the limit
  EX-PARITY  rows exported == the plot's n_total for the same spec (one population: plot, counts, export)
  EX-HEADER  the X-Rows header says how many rows the file holds
  EX-UI      the button is on the page and a click downloads the file (browser tier; honest skip with no browser)

Run: py qa/qa_viewer_export.py
"""
from __future__ import annotations

import io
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


def check(desc, cond, detail=None):
    if cond:
        _PASS.append(desc)
        print("  PASS  " + desc)
    else:
        _FAIL.append(desc)
        print("  FAIL  " + desc + (" -- " + str(detail) if detail else ""))


def make(d: Path):
    import pandas as pd
    rows = []
    for x in (1.0, 100.0, 10000.0):
        for site in ("S1", "S2"):
            for ser in ("U1", "U2", "U3"):
                for rep in range(4):
                    v = -80.0 - rep
                    if ser == "U3" and rep == 0 and site == "S2":
                        v = -50.0                      # exceeds the -60 limit: a failing row
                    rows.append({"Group": "Site: %s  Serial Number: %s" % (site, ser), "Frequency Offset (Hz)": x,
                                 "Phase Noise (dBc/Hz)": v, "Upper Limit": -60.0, "Test Step": "Room"})
    df = pd.DataFrame(rows)
    df.to_parquet(d / "fx.parquet")
    return df


def start(d: Path, port: int):
    srv = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(d), "--port", str(port), "--no-open"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(HERE))
    base = "http://127.0.0.1:%d" % port
    for _ in range(240):
        try:
            urllib.request.urlopen(base + "/api/meta", timeout=10).read()
            return srv, base
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    srv.terminate()
    raise RuntimeError("viewer did not start")


def export(base, spec):
    r = urllib.request.urlopen(base + "/api/export?spec=" + urllib.parse.quote(json.dumps(spec)), timeout=300)
    import pandas as pd
    body = r.read()
    return pd.read_csv(io.BytesIO(body)), r.headers.get("X-Rows"), r.headers.get("Content-Disposition")


def nplot(base, spec):
    r = urllib.request.urlopen(base + "/api/scatter?maxpts=4000&spec=" + urllib.parse.quote(json.dumps(spec)), timeout=300)
    return json.loads(r.read())["n_total"]


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="qa_export_"))
    df = make(tmp)
    srv, base = start(tmp, 8792)
    try:
        X = "Frequency Offset (Hz)"
        V = "Phase Noise (dBc/Hz)"
        a, hdr, cd = export(base, {"lo": 0, "hi": 1e9})
        check("EX-ALL: no filter -> every row and every original column",
              len(a) == len(df) and list(a.columns) == list(df.columns), (len(a), len(df), list(a.columns)))
        check("EX-HEADER: X-Rows says how many rows the file holds, and it downloads as a .csv attachment",
              hdr == str(len(a)) and cd and "attachment" in cd and ".csv" in cd, (hdr, cd))
        s2, _, _ = export(base, {"lo": 0, "hi": 1e9, "sites": ["S2"]})
        exp = df[df["Group"].str.contains("S2")]
        check("EX-SITE: Site S2 -> exactly the S2 rows", len(s2) == len(exp) and s2["Group"].str.contains("S2").all(), (len(s2), len(exp)))
        w, _, _ = export(base, {"lo": 50, "hi": 200})
        check("EX-WINDOW: the x window 50..200 -> only x=100 rows", len(w) == int(((df[X] >= 50) & (df[X] <= 200)).sum()) and set(w[X]) == {100.0}, (len(w), set(w[X])))
        p, _, _ = export(base, {"lo": 0, "hi": 1e9, "pf": "pass"})
        f, _, _ = export(base, {"lo": 0, "hi": 1e9, "pf": "fail"})
        nfail = int((df[V] > df["Upper Limit"]).sum())
        check("EX-PF: Failing = the rows above the limit, Passing = the rest, together the whole dataset",
              len(f) == nfail and nfail > 0 and (f[V] > f["Upper Limit"]).all() and len(p) + len(f) == len(df), (len(f), nfail, len(p)))
        ok = True
        detail = []
        for sp in ({"lo": 0, "hi": 1e9}, {"lo": 0, "hi": 1e9, "sites": ["S1"]}, {"lo": 50, "hi": 20000, "pf": "fail"},
                   {"lo": 0, "hi": 1e9, "pf": "pass", "sites": ["S2"]}):
            e, _, _ = export(base, sp)
            n = nplot(base, sp)
            detail.append((len(e), n))
            ok = ok and len(e) == n
        check("EX-PARITY: rows exported == the plot's n_total for the same spec (plot, counts and export are one population)", ok, detail)
        try:
            from playwright.sync_api import sync_playwright
            pw = sync_playwright().start()
            b = pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            print("  [ENV] no browser for the click tier (%s): skipped (environment, not a failure)" % str(exc)[:90])
        else:
            try:
                pg = b.new_page(viewport={"width": 1400, "height": 900}, accept_downloads=True)
                errs = []
                pg.on("pageerror", lambda e: errs.append(str(e)))
                pg.goto(base + "/", timeout=120000)
                pg.wait_for_selector("#plot .main-svg", timeout=120000)
                with pg.expect_download(timeout=60000) as dl:
                    pg.click("#expdata")
                path = dl.value.path()
                import pandas as pd
                got = pd.read_csv(path)
                pg.wait_for_function("() => window.__lastExportRows > 0", timeout=10000)
                check("EX-UI: clicking Export data downloads the whole filtered population and the status line says how many rows",
                      len(got) == len(df) and dl.value.suggested_filename.endswith(".csv") and not errs, (len(got), errs[:2]))
            except Exception as exc:  # noqa: BLE001
                check("EX-UI: the browser steps ran without error", False, str(exc)[:240])
            finally:
                b.close()
                pw.stop()
    finally:
        srv.terminate()
    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
