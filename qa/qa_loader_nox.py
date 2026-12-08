"""qa_loader_nox.py -- a padbloader file with NO swept x (no c_frequency column at all: sensor readings, times, slopes).

Real case: the web app said "Generate failed: Adapter failed: KeyError: 'c_frequency'" for such a file (the same on the v4.0
release). The adapter now writes no x column for it, the job carries no x keys and goes to the histogram view.

  NX-PD / NX-ST   both conversion paths convert it (no KeyError), the output has no frequency column, the job is histogram only
                  with no x_col / x_label / x_unit, and the values are all there
  NX-BUILD        padb_v2 builds the histogram page from the generated job
  NX-SWEEP        a file WITH a sweep is unchanged (still has its x column and x keys)
  TEETH           putting the missing-column lookup back (the old behaviour) is caught

Run:  py qa/qa_loader_nox.py   (exit 1 on FAIL)
"""
import glob
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import padb_loader_adapter as ad

_P, _F = [], []


def check(desc, cond, detail=""):
    (_P if cond else _F).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, (" -- " + detail) if (detail and not cond) else ""))


def make(path, sweep=False):
    rows = []
    t0 = pd.Timestamp("2026-12-01 06:00:00")
    for sn in ("US1", "US2", "US3"):
        for i in range(4):
            r = {"algorithm": "Sensor", "result": "Sensor Reading", "units": "C", "device": "XA", "serial": sn,
                 "run_status": "P", "run_datetime": t0, "value": 30.0 + i, "limit_upper": 50.0, "limit_lower": None,
                 "c_sensor_name": "S%d" % i, "r_site": "SR"}
            if sweep:
                r["c_frequency"] = 100.0 * (i + 1)
            rows.append(r)
    tbl = pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False)
    md = dict(tbl.schema.metadata or {})
    md.update({b"label.c_sensor_name": b"Sensor", b"label.c_frequency": b"Frequency", b"units.c_frequency": b"MHz"})
    pq.write_table(tbl.replace_schema_metadata(md), str(path))
    return path


def conv(src, out, engine):
    return ad.convert(str(src), str(out / "r"), str(out / "j"), force=True, log=lambda *a: None, stream=engine, publish_to="")


def run_all():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        src = make(td / "nox.parquet")
        for eng, tag in (("off", "NX-PD"), ("always", "NX-ST")):
            try:
                made = conv(src, td / eng, eng)
            except KeyError as e:
                check("%s: converts without KeyError" % tag, False, repr(e)); continue
            check("%s: converts" % tag, len(made) == 1 and made[0]["status"] == "ok")
            job = json.load(open(made[0]["job_path"]))
            t = pq.read_table(job["parquet_path"]).to_pandas()
            check("%s: no frequency/x column in the output" % tag, not any(c.startswith("Frequency") for c in t.columns), str(list(t.columns)))
            check("%s: job is histogram-only with no x keys" % tag,
                  job.get("views") == ["histogram"] and not any(k in job for k in ("x_col", "x_label", "x_unit")), str(job))
            check("%s: every value is there" % tag, len(t) == 12 and sorted(t.filter(like="Sensor").iloc[:, 0].unique()) == [30.0, 31.0, 32.0, 33.0])
            if eng == "off":
                jp = made[0]["job_path"]; job["results_dir"] = str(td / "out"); json.dump(job, open(jp, "w"))
                r = subprocess.run([sys.executable, str(HERE / "padb_v2.py"), jp, "--no-publish"], capture_output=True, text=True)
                check("NX-BUILD: padb_v2 builds the histogram page", r.returncode == 0 and bool(glob.glob(str(td / "out" / "*_histogram.html"))),
                      (r.stdout + r.stderr)[-200:])
        sw = make(td / "sweep.parquet", sweep=True)
        made = conv(sw, td / "sw", "off")
        job = json.load(open(made[0]["job_path"]))
        t = pq.read_table(job["parquet_path"]).to_pandas()
        check("NX-SWEEP: a swept file keeps its x column and x keys", any(c.startswith("Frequency") for c in t.columns)
              and job.get("x_unit") == "MHz")


def teeth():
    orig = ad._facts_from_primitives

    def old(P, *a, **k):
        P = dict(P); P["columns"] = list(P["columns"]) + ["c_frequency"]      # pretend the column exists, as the old code did
        return orig(P, *a, **k)
    ad._facts_from_primitives = old
    try:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            try:
                conv(make(td / "nox.parquet"), td / "o", "off"); caught = False
            except KeyError:
                caught = True
        check("TEETH: the old behaviour (assume c_frequency exists) raises the original KeyError", caught)
    finally:
        ad._facts_from_primitives = orig


if __name__ == "__main__":
    run_all(); teeth()
    print("\nqa_loader_nox: %d passed, %d failed" % (len(_P), len(_F)))
    sys.exit(1 if _F else 0)
