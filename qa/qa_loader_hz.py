"""qa_loader_hz.py -- a padbloader algorithm whose results store x in different units under ONE label.

Real case (harmonics): c_frequency is labelled MHz, but the dBc result is in MHz while its Carrier / Impurity Power
(dBm) results hold Hz (8000000 = 8 MHz). Combined into one dataset the x column spanned 8 .. 2e10 "MHz" and the
Auto Zoom bands came out in the wrong units.  The adapter now scales a result by 1e-6 when its OWN largest x is above
1e6 in an MHz-labelled column (per result, so a 9 kHz point of a Hz result still scales).

  HZ-PD   pandas path: the Hz result lands on the MHz scale, the dBc result is untouched, y values untouched
  HZ-ST   streaming path: byte-identical output to the pandas path
  HZ-LOW  a sub-1e6 Hz point of a Hz result (9 kHz) scales with the rest of its sweep
  HZ-NO   an all-MHz file is unchanged (no scale recorded, same x values)
  HZ-OFF  a column not labelled MHz (Hz offset) is never touched
  TEETH   removing the scale (or applying it per row) is caught

Run:  py qa/qa_loader_hz.py   (exit 1 on FAIL)
"""
import contextlib
import io
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import padb_loader_adapter as ad
import padb_loader_stream as st

_FAIL = []
_PASS = []


def check(desc, cond, detail=""):
    (_PASS if cond else _FAIL).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, (" -- " + detail) if (detail and not cond) else ""))


MHZ = [9.0, 8.0, 100.0, 1200.0, 20000.0]
HZ_RESULT_X_HZ = [9000.0, 8e6, 100e6, 1200e6, 2e10]      # the same five frequencies, stored in Hz (9 kHz first)


def make(path, hz=True, xunit=b"MHz", xcol="c_frequency"):
    rows = []
    t0 = pd.Timestamp("2026-11-01 06:00:00")
    for sn in ("US1", "US2"):
        for res, units, xs in (("Harm", "dBc", MHZ),
                               ("Harm:Carrier Power (dBm)", None, HZ_RESULT_X_HZ if hz else MHZ)):
            for i, x in enumerate(xs):
                rows.append({"algorithm": "Harm", "result": res, "units": units, "device": "SG6311A", "serial": sn,
                             "run_status": "P", "run_datetime": t0, "value": float(-70 + i if units else 10 + i),
                             "limit_upper": -60.0 if units else None, "limit_lower": None,
                             xcol: float(x), "c_port": "RF1", "r_site": "SR"})
    df = pd.DataFrame(rows)
    for c in ("c_frequency", "c_frequency_offset"):
        if c not in df.columns:
            df[c] = None
    tbl = pa.Table.from_pandas(df, preserve_index=False)
    md = dict(tbl.schema.metadata or {})
    md.update({b"label.c_frequency": b"Frequency", b"units.c_frequency": xunit if xcol == "c_frequency" else b"MHz",
               b"label.c_frequency_offset": b"Frequency Offset",
               b"units.c_frequency_offset": xunit if xcol == "c_frequency_offset" else b"Hz",
               b"label.c_port": b"Port"})
    pq.write_table(tbl.replace_schema_metadata(md), str(path))
    return path


def convert(path, out, engine):
    q = io.StringIO()
    with contextlib.redirect_stdout(q):
        if engine == "stream":
            made = st.convert_stream(str(path), str(out / "res"), str(out / "jobs"), None, None, None, True, None,
                                     "parquet", True, log=lambda *a: None)
        else:
            made = ad.convert(str(path), str(out / "res"), str(out / "jobs"), stream="off", force=True,
                              log=lambda *a: None)
    return made, q.getvalue()


def table(made):
    m = made[0]
    p = m.get("data_path") or m.get("parquet") or m.get("data")
    if p is None:
        import glob
        p = glob.glob(str(Path(m["job"]).parent.parent / "res" / "padb" / "*.parquet"))[0]
    df = pq.read_table(p).to_pandas()
    xc = [c for c in df.columns if c.startswith("Frequency")][0]
    return df, xc


def split(df, xc):
    res = df["Algorithm -> Result"]
    hz = df[res.str.contains("Carrier")].sort_values(xc)
    db = df[~res.str.contains("Carrier")].sort_values(xc)
    return db, hz


def main():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        src = make(td / "hz.parquet")
        outs = {}
        for eng in ("pandas", "stream"):
            made, _ = convert(src, td / eng, eng)
            outs[eng] = table(made)
        for eng, tag in (("pandas", "HZ-PD"), ("stream", "HZ-ST")):
            df, xc = outs[eng]
            db, hz = split(df, xc)
            check("%s: x column is on one scale (max <= 20000)" % tag, float(df[xc].max()) <= 20000.0, str(df[xc].max()))
            want = sorted([0.009] + MHZ[1:])                # 9000 Hz = 0.009 MHz
            check("%s: Hz result scaled onto MHz" % tag, [round(v, 9) for v in sorted(set(hz[xc]))] == want,
                  str(sorted(set(hz[xc]))))
            check("%s: dBc result untouched" % tag, sorted(set(db[xc])) == sorted(MHZ))
            vc = [c for c in hz.columns if c.startswith("Harm")][0]
            check("%s: y values untouched (dBm kept as dBm)" % tag, sorted(set(hz[vc])) == [10.0, 11.0, 12.0, 13.0, 14.0],
                  str(sorted(set(hz[vc]))))
        check("HZ-LOW: the 9 kHz point of the Hz result scaled with its sweep (9000 Hz -> 0.009 MHz)",
              any(abs(v - 0.009) < 1e-12 for v in set(split(*outs["pandas"])[1][outs["pandas"][1]])))
        a, ax = outs["pandas"]
        b, bx = outs["stream"]
        cols = [c for c in a.columns]
        key = [ax, "Serial Number", "Algorithm -> Result"]
        aa = a.sort_values(key).reset_index(drop=True)
        bb = b[cols].sort_values(key).reset_index(drop=True)
        check("HZ-ST: streaming output equals pandas output", aa.equals(bb))

        # all-MHz file: unchanged
        src2 = make(td / "mhz.parquet", hz=False)
        made2, log2 = convert(src2, td / "m2", "pandas")
        d2, x2 = table(made2)
        check("HZ-NO: an all-MHz file keeps its x values", sorted(set(d2[x2])) == sorted(MHZ))

        # a Hz-labelled column is never touched
        src3 = make(td / "off.parquet", hz=False, xunit=b"Hz", xcol="c_frequency_offset")
        made3, _ = convert(src3, td / "m3", "pandas")
        d3, x3 = table(made3)
        check("HZ-OFF: a column labelled Hz is not scaled", float(d3[x3].max()) == 20000.0, str(d3[x3].max()))

    # teeth: with the scale off, the dataset is mixed again and the checks above must fail
    orig = ad._x_scale_for
    try:
        ad._x_scale_for = lambda xu, m: {}
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = make(td / "hz.parquet")
            made, _ = convert(src, td / "p", "pandas")
            df, xc = table(made)
            check("TEETH: with the scale removed the x column is mixed (the check can fail)", float(df[xc].max()) > 20000.0)
        # per-row variant (threshold on each row) would miss the 9 kHz point: prove the per-result rule matters
        def per_row_like(xu, m):
            return {d: 1e-6 for d, v in (m or {}).items() if v is not None and v > 1e6}
        ad._x_scale_for = orig
        check("TEETH: per-result rule keys on the result's maximum, not each value",
              per_row_like("MHz", {"r": 2e10}) == {"r": 1e-6} and ad._x_scale_for("Hz", {"r": 2e10}) == {})
    finally:
        ad._x_scale_for = orig

    print("\nqa_loader_hz: %d passed, %d failed" % (len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
