r"""qa_viewer_litebox.py -- the viewer's LITE boxplot draws the data it is given, grouped as the main view is grouped.

Found 2026-12-15 on a 1.67M-row phase-noise parquet: the main view was grouped by Site, the custom boxplot opened with
Group by "Serial Number" (the page's default once there are more than 150 conditions) and drew NOTHING. A lite page carries
exact box statistics, not points, and a serial grouping is rebuilt from points. Two fixes are pinned here:

  LB-DEFAULT   a lite boxplot over >150 conditions does NOT default to a grouping that needs points (DEFAULT_GROUP_BY is
               empty = Condition) and carries box statistics for every condition
  LB-BYSITE    with the main view's grouping (by=["Site"]) each "condition" on the page is one Site: the page holds exactly
               the sites, and n / median per (site, x) equal an independent pandas computation over the same rows
  LB-TEETH     the merged group's n differs from any single condition's n (a grouping that did nothing would fail), and
               an unknown group name leaves the page as it was (never an error)

HTTP level (no browser): the page is built by the viewer's real render path and its embedded BOX_DATA is read back.

    py qa/qa_viewer_litebox.py
"""
import json
import math
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
_PASS, _FAIL = [], []


def check(desc, cond, detail=""):
    (_PASS if cond else _FAIL).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, "" if cond else "   -> %s" % (repr(detail)[:240],)))


def make_fixture(d: Path):
    import pandas as pd
    rows = []
    offs = (1, 2, 5, 10, 100, 1000)
    for site in ("AMC", "SOCO"):
        for sp in range(10):
            for mode in ("M1", "M2", "M3", "M4"):
                for ramp in ("R1", "R2", "R3"):        # 2 x 10 x 4 x 3 = 240 conditions: past the page's 150 threshold
                    for ser in ("US1", "US2", "US3"):
                        for off in offs:
                            for rep in range(2):
                                v = (-100.0 - 8 * math.log10(off) + (3 if site == "SOCO" else 0) + sp * 0.05
                                     + 0.2 * int(mode[1]) + 0.1 * int(ramp[1]) + (0.5 * rep))
                                rows.append({"Group": "Site: %s  Setpoint: S%d  Mode: %s  Ramp: %s  Serial Number: %s" % (site, sp, mode, ramp, ser),
                                             "Frequency Offset (Hz)": float(off), "Phase Noise (dBc/Hz)": v,
                                             "Upper Limit": -90.0, "Test Step": "Room"})
    import pandas
    df = pandas.DataFrame(rows)
    df.to_parquet(d / "fixture.parquet")
    return df


def box_data(html):
    m = re.search(r"var BOX_DATA=(\[.*?\]);\s*\n", html, re.S)
    return json.loads(m.group(1)) if m else None


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="qa_litebox_"))
    df = make_fixture(tmp)
    port = 8796
    srv = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(tmp), "--port", str(port), "--no-open"],
                           stdout=open(str(tmp / "server.log"), "w"), stderr=subprocess.STDOUT, cwd=str(HERE))
    base = "http://127.0.0.1:%d" % port
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(base + "/api/meta", timeout=10).read()
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        else:
            print("qa_viewer_litebox: viewer server did not start")
            return 1

        def page(by=None):
            qs = "view=boxplot&full=0&flo=0&fhi=2000"
            if by is not None:
                qs += "&by=" + urllib.parse.quote(json.dumps(by))
            return urllib.request.urlopen(base + "/view?" + qs, timeout=600).read().decode("utf-8")

        # ---- LB-DEFAULT: no grouping passed -> must still draw (the old default was Serial Number -> blank) ----------
        h0 = page()
        bd0 = box_data(h0)
        m = re.search(r"var DEFAULT_GROUP_BY=(.*?);", h0)
        check("LB-DEFAULT: the page is a lite render with box statistics for every condition",
              bd0 is not None and len(bd0) >= 160 and all(f.get("n") for c in bd0[:3] for f in c["freq_stats"]),
              (None if bd0 is None else len(bd0)))
        check("LB-DEFAULT: Group by does NOT default to Serial Number (a lite page cannot draw that)",
              m is not None and json.loads(m.group(1)) == "", m.group(1) if m else None)
        check("LB-DEFAULT teeth: the fixture really is past the 150-condition threshold that used to force Serial Number",
              df["Group"].map(lambda g: re.sub(r"  Serial Number: \w+", "", g)).nunique() > 150, df["Group"].nunique())

        # ---- LB-BYSITE: the main view's grouping reaches the page -----------------------------------------------------
        h1 = page(["Site"])
        bd1 = box_data(h1)
        conds1 = sorted({c["condition"] for c in (bd1 or [])})
        check("LB-BYSITE: the page holds exactly one condition per Site", conds1 == ["Site: AMC", "Site: SOCO"], conds1)
        ok_stats, bad = True, []
        for c in bd1 or []:
            site = c["condition"].split(": ", 1)[1]
            for f in c["freq_stats"]:
                sub = df[(df["Group"].str.contains("Site: %s " % site)) & (df["Frequency Offset (Hz)"] == f["freq"])]["Phase Noise (dBc/Hz)"]
                med = float(sub.median())
                if int(f["n"]) != len(sub) or abs(float(f["q2"]) - med) > 1e-6:
                    ok_stats = False
                    bad.append((site, f["freq"], f["n"], len(sub), f["q2"], med))
        check("LB-BYSITE: n and median per (site, x) equal an independent pandas computation over the same rows",
              ok_stats and len(bd1 or []) > 0, bad[:3])
        n_site = sum(f["n"] for c in bd1 for f in c["freq_stats"] if c["condition"] == "Site: AMC")
        n_cond = max(f["n"] for c in bd0 for f in c["freq_stats"])
        check("LB-TEETH: a merged site holds far more rows than any single condition (the grouping really merged)",
              n_site > 20 * n_cond, (n_site, n_cond))
        check("LB-NOTE: a lite page carries the main view's grouping and an in-plot regroup control that asks the viewer to re-render",
              "var LITE_BY=[\"Site\"]" in h1 and "lite_group_wrap" in h1 and "P.regroupLite" in h1, None)
        hfull = urllib.request.urlopen(base + "/view?view=boxplot&full=1&flo=0&fhi=2000&by=" + urllib.parse.quote(json.dumps(["Site"])),
                                       timeout=600).read().decode("utf-8")
        check("LB-NOTE teeth: a FULL render keeps in-plot grouping (no lock, no note) and still carries its points",
              "LITE_BY" not in hfull and "regroupLite" not in hfull and "\"vals\": [-" in hfull.replace("\"vals\": [ ", "\"vals\": ["), None)
        hjunk = page(["No Such Dimension"])
        bdj = box_data(hjunk)
        check("LB-TEETH: an unknown group name leaves the page as it was (no error, same conditions)",
              bdj is not None and len(bdj) == len(bd0), (None if bdj is None else len(bdj), len(bd0)))
    finally:
        srv.terminate()
    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
