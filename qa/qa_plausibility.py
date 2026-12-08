"""qa_plausibility.py -- the adapter's plausibility review (padb_plausibility) on its own and end to end.

  PL-RULES   each rule fires on a bad range and stays quiet on a good one (pure function)
  PL-PD/ST   a synthetic padbloader file with a unit error warns identically in the pandas and streaming conversions,
             the warning lands in the job's `_adapter_warnings`, and the numbers in the output are unchanged
  PL-CLEAN   a well-formed file converts with no warning (no false alarms on the Harmonics-style mixed-unit file the
             rescale already fixes, and none on ordinary data)
  TEETH      a review that never warns, and a Y range widened until nothing trips, are both caught

Run:  py qa/qa_plausibility.py   (exit 1 on FAIL)
"""
import contextlib
import io
import json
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
import padb_plausibility as pl

_P, _F = [], []


def check(desc, cond, detail=""):
    (_P if cond else _F).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, (" -- " + detail) if (detail and not cond) else ""))


def kinds(w):
    return sorted({x.split(":")[0] for x in w})


def rules():
    ok = {"r": {"y": (-90.0, -40.0), "lu": (-60.0, -60.0), "ll": None, "x": {"c": (8.0, 20000.0)}}}
    check("PL-RULES: ordinary data -> no warning", pl.review(ok, {"r": "dBc"}, "c", "MHz") == [])
    bad_y = {"r": {"y": (-90.0, 1e9), "lu": None, "ll": None, "x": {"c": (8.0, 20000.0)}}}
    check("PL-RULES: Y-UNITS fires on a dBm value of 1e9", kinds(pl.review(bad_y, {"r": "dBm"}, "c", "MHz")) == ["Y-UNITS"])
    check("PL-RULES: Y-UNITS silent for a unit it does not know (volts)", pl.review(bad_y, {"r": "V"}, "c", "MHz") == [])
    bad_x = {"r": {"y": (-90.0, -40.0), "lu": None, "ll": None, "x": {"c": (8.0, 2e10)}}}
    check("PL-RULES: X-UNITS fires on an MHz x still at 2e10", kinds(pl.review(bad_x, {"r": "dBc"}, "c", "MHz")) == ["X-UNITS"])
    check("PL-RULES: ... and not once the per-result rescale is applied",
          pl.review(bad_x, {"r": "dBc"}, "c", "MHz", {"r": 1e-6}) == [])
    check("PL-RULES: X-UNITS silent when the column is not MHz", pl.review(bad_x, {"r": "dBc"}, "c", "Hz") == [])
    neg = {"r": {"y": (-90.0, -40.0), "lu": None, "ll": None, "x": {"c": (-5.0, 100.0)}}}
    check("PL-RULES: negative MHz frequency flagged", kinds(pl.review(neg, {"r": "dBc"}, "c", "MHz")) == ["X-UNITS"])
    two = {"a": {"y": (-90.0, -40.0), "lu": None, "ll": None, "x": {"c": (8.0, 20000.0)}},
           "b": {"y": (-90.0, -40.0), "lu": None, "ll": None, "x": {"c": (1.0, 8.0)}}}
    check("PL-RULES: X-SPREAD fires at >= 1000x", kinds(pl.review(two, {"a": "dBc", "b": "dBc"}, "c", "Hz")) == ["X-SPREAD"])
    two["b"]["x"]["c"] = (8.0, 8000.0)
    check("PL-RULES: X-SPREAD silent under 1000x", pl.review(two, {"a": "dBc", "b": "dBc"}, "c", "Hz") == [])
    lim = {"r": {"y": (-90.0, -80.0), "lu": (-10.0, -10.0), "ll": None, "x": {"c": (8.0, 9.0)}}}
    check("PL-RULES: upper limit far ABOVE the data is fine (data passes)", pl.review(lim, {"r": "dBc"}, "c", "Hz") == [])
    lim = {"r": {"y": (-10.0, -5.0), "lu": (-90.0, -90.0), "ll": None, "x": {"c": (8.0, 9.0)}}}
    check("PL-RULES: upper limit 60+ dB below all data flagged", kinds(pl.review(lim, {"r": "dBc"}, "c", "Hz")) == ["LIMITS"])
    lim = {"r": {"y": (-90.0, -80.0), "lu": None, "ll": (-10.0, -10.0), "x": {"c": (8.0, 9.0)}}}
    check("PL-RULES: lower limit 60+ dB above all data flagged", kinds(pl.review(lim, {"r": "dBc"}, "c", "Hz")) == ["LIMITS"])
    lim = {"r": {"y": (-90.0, -40.0), "lu": (-70.0, -70.0), "ll": (-50.0, -50.0), "x": {"c": (8.0, 9.0)}}}
    check("PL-RULES: swapped limits flagged", "LIMITS" in kinds(pl.review(lim, {"r": "dBc"}, "c", "Hz")))


def make(path, bad=True):
    rows = []
    t0 = pd.Timestamp("2026-11-01 06:00:00")
    for sn in ("US1", "US2"):
        for res, units, ys, lim in (("Spur", "dBc", [-80.0, -75.0, -70.0], -60.0),
                                    ("Spur:Carrier Power (dBm)", None, [10.0, 11.0, 1e9 if bad else 12.0], None)):
            for i, y in enumerate(ys):
                rows.append({"algorithm": "Spur", "result": res, "units": units, "device": "SG6311A", "serial": sn,
                             "run_status": "P", "run_datetime": t0, "value": float(y), "limit_upper": lim,
                             "limit_lower": None, "c_frequency": float(100 * (i + 1)), "c_frequency_offset": None,
                             "c_port": "RF1", "r_site": "SR"})
    df = pd.DataFrame(rows)
    tbl = pa.Table.from_pandas(df, preserve_index=False)
    md = dict(tbl.schema.metadata or {})
    md.update({b"label.c_frequency": b"Frequency", b"units.c_frequency": b"MHz",
               b"label.c_frequency_offset": b"Frequency Offset", b"units.c_frequency_offset": b"Hz",
               b"label.c_port": b"Port"})
    pq.write_table(tbl.replace_schema_metadata(md), str(path))
    return path


def convert(path, out, engine):
    logs = []
    with contextlib.redirect_stdout(io.StringIO()):
        if engine == "stream":
            made = st.convert_stream(str(path), str(out / "res"), str(out / "jobs"), None, None, None, True, None,
                                     "parquet", True, log=logs.append)
        else:
            made = ad.convert(str(path), str(out / "res"), str(out / "jobs"), stream="off", force=True, log=logs.append)
    job = json.load(open(made[0]["job_path"]))
    return made, logs, job


def end_to_end():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        res = {}
        for eng in ("pandas", "stream"):
            made, logs, job = convert(make(td / "bad.parquet"), td / eng, eng)
            res[eng] = (made, logs, job)
            w = job.get("_adapter_warnings", [])
            check("PL-%s: a dBm result at 1e9 is warned about" % eng[:2].upper(), any(x.startswith("Y-UNITS") for x in w), str(w))
            check("PL-%s: the warning is logged for the user" % eng[:2].upper(), any("WARNING: Y-UNITS" in l for l in logs))
        check("PL-ST: streaming and pandas give the same warnings",
              res["pandas"][2].get("_adapter_warnings") == res["stream"][2].get("_adapter_warnings"))
        p = pq.read_table(json.load(open(res["pandas"][0][0]["job_path"]))["parquet_path"]).to_pandas()
        check("PL-PD: the data itself is untouched (the 1e9 value is still there)", float(p.iloc[:, 6].max()) == 1e9
              or float(p.filter(like="Spur").max().max()) == 1e9)
        made, logs, job = convert(make(td / "good.parquet", bad=False), td / "g", "pandas")
        check("PL-CLEAN: a well-formed file converts with no warning", "_adapter_warnings" not in job
              and not any("WARNING: " in l and ("Y-UNITS" in l or "X-" in l or "LIMITS" in l) for l in logs), str(job.get("_adapter_warnings")))
        made, logs, job = convert(make(td / "good2.parquet", bad=False), td / "g2", "stream")
        check("PL-CLEAN: ... also through the streaming path", "_adapter_warnings" not in job)


def teeth():
    orig_review, orig_rng = pl.review, dict(pl.Y_RANGE)
    try:
        pl.review = lambda *a, **k: []
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            made, logs, job = convert(make(td / "bad.parquet"), td / "o", "pandas")
        check("TEETH: a review that never warns is caught (the end-to-end warning disappears)",
              "_adapter_warnings" not in job)
        pl.review = orig_review
        pl.Y_RANGE.update({"dbm": (-1e12, 1e12)})
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            made, logs, job = convert(make(td / "bad.parquet"), td / "o", "pandas")
        check("TEETH: widening the dBm range until nothing trips is caught", "_adapter_warnings" not in job)
    finally:
        pl.review = orig_review
        pl.Y_RANGE.clear()
        pl.Y_RANGE.update(orig_rng)


def main():
    rules()
    end_to_end()
    teeth()
    print("\nqa_plausibility: %d passed, %d failed" % (len(_P), len(_F)))
    return 1 if _F else 0


if __name__ == "__main__":
    sys.exit(main())
