#!/usr/bin/env python3
r"""qa_nodata -- the instrument's 9.91E+37 "not a number" is NO MEASUREMENT everywhere a value is read (padb_nodata.py).

Found by the master audit on the Harmonics data set: 153 rows of -9.91e37 dBc were plotted as data, which made 63 of 26 452
cells' mean and SD ~1e36..1e37 (n=15 with one marker: mean -6.6e36), would PASS every upper limit, and blew the y-range up.

  ND-RULE     the narrow test: either sign, float32 round trip; NOT 9.5e37, INT_MAX, NaN, text, a normal value
  ND-LOAD     the page loaders drop the marker row exactly like INT_MAX, keep every other row; a marker in a LIMIT column is no limit
  ND-STATS    a cell holding one DUT with the marker has a sane mean / SD / n (the marker DUT is not a DUT there)
  ND-DUCK     the viewer's DuckDB engine (padb_core.Dataset and the viewer's own) leaves the marker out
  ND-PANDAS   the viewer's pandas engine does too (engine parity)
  ND-STREAM   the streaming loader's "present" predicate excludes it
  ND-SAME     data WITHOUT the marker loads byte-identically (the change is additive)

Run: py qa/qa_nodata.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

_PASS: list = []
_FAIL: list = []


def check(desc, cond, detail=None):
    (_PASS if cond else _FAIL).append(desc)
    print(("  PASS  " if cond else "  FAIL  ") + desc + ("" if cond or detail is None else " -- " + str(detail)[:300]))


def main() -> int:
    import numpy as np
    import pandas as pd
    import duckdb
    import padb_nodata as nd
    import padb_plots as pp
    import padb_viewer as ov
    from padb_core import Dataset, FilterSpec

    tmp = Path(tempfile.mkdtemp(prefix="qa_nodata_"))

    # ---------------------------------------------------------------- ND-RULE
    check("ND-RULE: -9.91e37, +9.91e37 and the float32 round trip are the marker",
          nd.is_marker(-9.91e37) and nd.is_marker(9.91e37) and nd.is_marker(float(np.float32(-9.91e37))))
    check("ND-RULE: nothing else is: 9.5e37, INT_MAX, NaN, text, a normal dB value, 1e38",
          not any(nd.is_marker(v) for v in (-9.5e37, 2147483647, float("nan"), "x", None, -110.0, 0.0, -1e38, 9.8e37, 9.93e37)))
    m = nd.np_mask(np.array([1.0, -9.91e37, np.nan, 9.91e37, -9.5e37]))
    check("ND-RULE: the numpy mask agrees with the scalar rule (NaN is not the marker)", m.tolist() == [False, True, False, True, False], m)
    con = duckdb.connect()
    got = con.execute("SELECT v, %s FROM (VALUES (-9.91e37), (1.5), (NULL), (-9.5e37)) t(v)" % nd.sql_is_marker("v")).fetchall()
    check("ND-RULE: the SQL form agrees with the scalar rule (NULL stays unknown)", [r[1] for r in got] == [True, False, None, False], got)

    # ---------------------------------------------------------------- fixture: 4 DUTs x 2 frequencies, one marker
    def fixture(marker: bool):
        rows = []
        for s in ("S1", "S2", "S3", "S4"):
            for f in (10.0, 20.0):
                v = -100.0 - int(s[1])
                if marker and (s, f) == ("S2", 20.0):
                    v = -9.91e37
                rows.append({"Group": "Mode: A  Port: RF1  Serial Number: %s" % s, "Frequency (MHz)": f, "Level (dBc)": v,
                             "Serial Number": s, "Upper Limit (<=)": -60.0})
        return pd.DataFrame(rows)

    csv_m, csv_c = tmp / "marker.csv", tmp / "clean.csv"
    fixture(True).to_csv(csv_m, index=False)
    fixture(False).to_csv(csv_c, index=False)

    # ---------------------------------------------------------------- ND-LOAD
    dm = pp._load_scatter_for_stats(csv_m)
    check("ND-LOAD: the marker row is dropped like INT_MAX (7 of 8 rows left), every value finite and below 0",
          len(dm) == 7 and np.isfinite(dm["Value"]).all() and (dm["Value"] > -1e6).all(), (len(dm), dm["Value"].min()))
    d_int = tmp / "intmax.csv"
    x = fixture(False)
    x.loc[3, "Level (dBc)"] = 2147483647
    x.to_csv(d_int, index=False)
    check("ND-LOAD: INT_MAX is still dropped (the older rule is intact)", len(pp._load_scatter_for_stats(d_int)) == 7)
    d_lim = tmp / "limmarker.csv"
    x = fixture(False)
    x.loc[0, "Upper Limit (<=)"] = -9.91e37
    x.to_csv(d_lim, index=False)
    dl = pp._load_scatter_for_stats(d_lim)
    check("ND-LOAD: a marker in the limit column is NO limit (NaN), the row and its value are kept",
          len(dl) == 8 and int(dl["Upper_Limit"].isna().sum()) == 1, (len(dl), dl["Upper_Limit"].tolist()))
    d_v2 = None
    try:
        import padb_v2
        d_v2 = padb_v2.load_scatter(csv_m)
    except Exception as exc:  # noqa: BLE001
        check("ND-LOAD: padb_v2.load_scatter runs on the marker file", False, exc)
    if d_v2 is not None:
        check("ND-LOAD: ... and so does the V2 loader the pages are built from (7 rows)", len(d_v2) == 7, len(d_v2))

    # ---------------------------------------------------------------- ND-STATS
    if d_v2 is not None:
        sd = pp._aggregate_stat_data(d_v2, {})
        cells = {fs["freq"]: fs for cd in sd for fs in cd["freq_stats"]}
        c20 = cells.get(20.0, {})
        check("ND-STATS: the cell that held the marker has n = 3 DUTs and a sane mean (-102.67), SD small, nothing beyond 1e30",
              c20.get("n") == 3 and abs(c20.get("mean", 0) - (-101.0 - 103.0 - 104.0) / 3) < 1e-5 and abs(c20.get("s", 1e99)) < 10
              and all(abs(d["v"]) < 1e30 for d in c20.get("dut_vals", [])), c20.get("mean"))
        c10 = cells.get(10.0, {})
        check("ND-STATS: the other frequency is untouched (n = 4)", c10.get("n") == 4, c10.get("n"))

    # ---------------------------------------------------------------- ND-DUCK / ND-PANDAS
    pq_m, pq_c = tmp / "marker.parquet", tmp / "clean.parquet"
    fixture(True).to_parquet(pq_m)
    fixture(False).to_parquet(pq_c)
    core = Dataset(pq_m)
    check("ND-DUCK: padb_core.Dataset counts 7 points (the marker row is not a point)", core.counts(FilterSpec(lo=0, hi=1e9)) == 7,
          core.counts(FilterSpec(lo=0, hi=1e9)))
    vd = ov.DataSet(pq_m, engine="duckdb")
    n_vd = vd._all("SELECT count(*) FROM pts")[0][0]
    ymin = vd._all("SELECT min(y) FROM pts")[0][0]
    check("ND-DUCK: the viewer's DuckDB engine: 7 points, lowest y is a real reading", n_vd == 7 and ymin > -1e6, (n_vd, ymin))
    vp = ov.DataSet(pq_m, engine="pandas")
    check("ND-PANDAS: the viewer's pandas engine: 7 points, lowest y is a real reading (parity with DuckDB)",
          len(vp.df) == 7 and float(vp.df["y"].min()) > -1e6, (len(vp.df), float(vp.df["y"].min())))
    # a marker in a limit column is no limit in both engines
    pq_l = tmp / "lim.parquet"
    x = fixture(False)
    x["Upper Limit (<=)"] = [-9.91e37] + [-60.0] * 7
    x.to_parquet(pq_l)
    vdl, vpl = ov.DataSet(pq_l, engine="duckdb"), ov.DataSet(pq_l, engine="pandas")
    nd_lim = vdl._all("SELECT count(*) FROM pts WHERE yhi0 IS NULL")[0][0]
    check("ND-DUCK/ND-PANDAS: a marker in the upper-limit column is NO limit in both engines (1 row without a limit)",
          nd_lim == 1 and int(vpl.df["yhi0"].isna().sum()) == 1, (nd_lim, int(vpl.df["yhi0"].isna().sum())))

    # ---------------------------------------------------------------- ND-STREAM
    import padb_loader_stream as ls
    src = object.__new__(ls._Src)
    src.types = {"value": pa_double()}
    pred = src.present("value")
    got = con.execute("SELECT %s FROM (VALUES (-9.91e37::DOUBLE), (-112.5::DOUBLE), (NULL::DOUBLE), ('nan'::DOUBLE)) t(value)" % pred).fetchall()
    check("ND-STREAM: 'present' is false for the marker, NULL and NaN and true for a reading", [r[0] for r in got] == [False, True, False, False], got)

    # ---------------------------------------------------------------- ND-SAME
    dc = pp._load_scatter_for_stats(csv_c)
    raw = pd.read_csv(csv_c)
    check("ND-SAME: data without the marker loads unchanged (8 rows, every value equal to the file's)",
          len(dc) == 8 and np.allclose(dc["Value"].to_numpy(), raw["Level (dBc)"].to_numpy()), len(dc))
    check("ND-SAME: ... and the viewer engines hold all 8 points",
          Dataset(pq_c).counts(FilterSpec(lo=0, hi=1e9)) == 8 and len(ov.DataSet(pq_c, engine="pandas").df) == 8)

    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


def pa_double():
    import pyarrow as pa
    return pa.float64()


if __name__ == "__main__":
    sys.exit(main())
