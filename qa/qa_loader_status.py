"""qa_loader_status.py -- two faults a padbloader reference-accuracy file exposed.

  1. run_status EMPTY (the verdict is in `status`): a pandas string column keeps NA through the Group concatenation, so EVERY
     Group came out NaN -- the Result dimension vanished and results in different units (Hz and minutes) were pooled on one
     histogram axis.  Group now falls back to `status`, then to blank; it is never NA.
  2. Histogram lower limit: a negative lower limit was always read as "no lower spec" (a switching-time rule), so a reference
     error of -0.77 Hz against a -0.3999 Hz limit passed.  It is dropped only while the data cannot go negative.

  ST-PD / ST-ST   Group never NA; carries the Result dimension and 'Test Event Status' from `status`; run_status wins when present
  ST-NOTEARS      pandas == streaming output, row for row
  HL-NEG          negative lower limit kept when the data has negatives; dropped (switching-speed rule) when all data >= 0
  TEETH           the old line (astype(str) alone) is caught; the old unconditional drop is caught

Run:  py qa/qa_loader_status.py   (exit 1 on FAIL)
"""
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import padb_loader_adapter as ad
import padb_plots

_P, _F = [], []


def check(desc, cond, detail=""):
    (_P if cond else _F).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, (" -- " + detail) if (detail and not cond) else ""))


def make(path, run_status_empty=True):
    rows = []
    t0 = pd.Timestamp("2026-12-01 06:00:00")
    for i, sn in enumerate(("US1", "US2", "US3")):
        for res, units, val, lu, ll in (("Meas Ref Accy", "Hz", [-0.001, -0.77, 0.002][i], 0.3999, -0.3999),
                                        ("Test Time", "min", 0.45 + i / 10, None, None)):
            rows.append({"algorithm": "REF", "result": res, "units": units, "device": "XA", "serial": sn,
                         "run_status": None if run_status_empty else "P", "status": "F" if val == -0.77 else "P",
                         "run_datetime": t0, "value": val, "limit_upper": lu, "limit_lower": ll, "step": "ROOM",
                         "c_ref_freq": 10.0 if res == "Meas Ref Accy" else None})
    df = pd.DataFrame(rows)
    tbl = pa.Table.from_pandas(df, preserve_index=False)
    md = dict(tbl.schema.metadata or {})
    md.update({b"label.c_ref_freq": b"Ref Freq", b"units.c_ref_freq": b"MHz"})
    pq.write_table(tbl.replace_schema_metadata(md), str(path))
    return path


def conv(src, out, engine):
    made = ad.convert(str(src), str(out / "r"), str(out / "j"), force=True, log=lambda *a: None, stream=engine, publish_to="")
    import json
    job = json.load(open(made[0]["job_path"]))
    return pq.read_table(job["parquet_path"]).to_pandas(), job


def groups():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        src = make(td / "a.parquet")
        outs = {}
        for eng, tag in (("off", "ST-PD"), ("always", "ST-ST")):
            t, job = conv(src, td / eng, eng)
            outs[eng] = t
            g = t["Group"]
            check("%s: no Group is NA" % tag, g.notna().all() and (g != "").all(), str(g.head(2).tolist()))
            check("%s: Result dimension present" % tag, g.str.contains("Result: ").all(), str(g.head(2).tolist()))
            check("%s: Test Event Status comes from `status` when run_status is empty" % tag,
                  g.str.contains("Test Event Status: F").sum() == 1 and g.str.contains("Test Event Status: P").sum() == 5,
                  str(g.tolist()))
        a = outs["off"].sort_values(["Serial Number", "Group"]).reset_index(drop=True)
        b = outs["on"] if "on" in outs else outs["always"].sort_values(["Serial Number", "Group"]).reset_index(drop=True)
        check("ST-NOTEARS: streaming output equals pandas output", a.equals(b[a.columns]))
        src2 = make(td / "b.parquet", run_status_empty=False)
        t, _ = conv(src2, td / "p2", "off")
        check("ST-PD: run_status wins when present (all P even where status is F)",
              t["Group"].str.contains("Test Event Status: P").all(), str(t["Group"].head(3).tolist()))


def hist(lo_vals, tmp):
    csv = tmp / "h.csv"
    pd.DataFrame({"Group": ["Serial Number: S%d" % i for i in range(len(lo_vals))], "Meas (Hz)": lo_vals,
                  "Lower Limit": [-0.3999] * len(lo_vals), "Upper Limit": [0.3999] * len(lo_vals)}).to_csv(csv, index=False)
    return padb_plots._load_histogram_csv(csv)


def hist_limits():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        d = hist([-0.77, 0.001, 0.002], td)
        check("HL-NEG: a negative lower limit is kept when the data has negative values", d.get("limit_lo") == -0.3999, str(d.get("limit_lo")))
        d = hist([0.4, 0.5, 0.6], td)
        check("HL-NEG: dropped (the switching-time rule) while every value is >= 0", d.get("limit_lo") is None, str(d.get("limit_lo")))


def hist_rows():
    """per-row limits: Hz rows carry +-0.3999, the minutes rows none -> per-row arrays; the negative lower must survive."""
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / "r.csv"
        pd.DataFrame({"Group": ["Result: A  Serial Number: S1", "Result: B  Serial Number: S1", "Result: A  Serial Number: S2", "Result: B  Serial Number: S2"],
                      "Meas": [-0.77, 0.45, 0.001, 0.5], "Lower Limit": [-0.3999, None, -0.3999, None],
                      "Upper Limit": [0.3999, None, 0.3999, None]}).to_csv(csv, index=False)
        d = padb_plots._load_histogram_csv(csv)
        check("HL-ROW: per-row lower limit keeps -0.3999 for the rows that have it", d.get("lim_lo_row") == [-0.3999, None, -0.3999, None], str(d.get("lim_lo_row")))
        check("HL-ROW: per-row upper limit unchanged", d.get("lim_hi_row") == [0.3999, None, 0.3999, None], str(d.get("lim_hi_row")))
        pd.DataFrame({"Group": ["Result: A  Serial Number: S1", "Result: B  Serial Number: S1"], "Meas": [0.4, 0.5],
                      "Lower Limit": [-1, None], "Upper Limit": [5000, None]}).to_csv(csv, index=False)
        d = padb_plots._load_histogram_csv(csv)
        check("HL-ROW: all-positive data still treats a -1 lower limit as none", all(x is None for x in (d.get("lim_lo_row") or [None])) and d.get("limit_lo") is None)


def teeth():
    import inspect
    src = inspect.getsource(ad._build_output)
    check("TEETH: the NA-propagating line is gone (guard against reverting)", 'grp + "Test Event Status: " + g["run_status"].astype(str)' not in src)
    psrc = inspect.getsource(padb_plots._load_histogram_csv)
    check("TEETH: the unconditional negative-lower drop is gone", "if lo is not None and lo < 0:      #" not in psrc)


if __name__ == "__main__":
    groups(); hist_limits(); hist_rows(); teeth()
    print("\nqa_loader_status: %d passed, %d failed" % (len(_P), len(_F)))
    sys.exit(1 if _F else 0)
