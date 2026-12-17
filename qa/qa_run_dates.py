"""qa_run_dates.py -- QA for the run-date window (--run-from / --run-to, slice keys run_from / run_to) of padb_loader_adapter.

A padbloader parquet holds every run ever loaded; most analyses only want the recent ones.  The window keeps the runs whose
`run_datetime` falls on or after From (00:00) and on or before To (the WHOLE day).  No window = every run (unchanged behaviour).

  RD-NORM     validation: a bad date, From after To, and "all" / blank = no bound
  RD-ROWS     the in-memory path keeps exactly the rows an independent pandas count says (both day boundaries, a run with no date is out)
  RD-STREAM   the streaming path (the big-file route) gives the SAME output rows as the in-memory path
  RD-NONE     no window = every row, and the output equals a conversion with no slice at all (nothing else changes)
  RD-JOB      the job file says which runs it holds and records the window in padbloader_source (Data setup keeps it)
  RD-SETUP    regenerating from the Data setup panel keeps the window
  RD-NOCOL    a file with no run date column is converted whole, with a note saying the window could not apply
  RD-EMPTY    a window with no runs fails with a message that names the window
  RD-CLI      the command line takes --run-from / --run-to and --run-from after --run-to is refused

Run:  py qa/qa_run_dates.py        (exit 1 on FAIL)
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import padb_loader_adapter as ad  # noqa: E402

_PASS: list = []
_FAIL: list = []


def check(desc, cond, detail=""):
    if cond:
        _PASS.append(desc)
        print("  PASS  " + desc)
    else:
        _FAIL.append(desc)
        print("  FAIL  " + desc + (" -- " + str(detail) if detail else ""))


RUNS = [  # label, run_datetime, in the window 2026-07-01 .. 2026-12-17 ?
    ("before", "2026-06-30 23:59:59", False),
    ("first_moment", "2026-07-01 00:00:00", True),
    ("middle", "2026-08-15 12:00:00", True),
    ("last_moment", "2026-12-17 23:59:59", True),
    ("after", "2026-12-18 00:00:00", False),
    ("nodate", None, False),
]


def make(path: Path, with_dates=True) -> pd.DataFrame:
    rnd = np.random.default_rng(4)
    rows = []
    for si, (lab, ts, _inw) in enumerate(RUNS):
        for port in ("RF1", "RF2"):
            for x in np.linspace(100, 1200, 12):
                r = {"algorithm": "Narrow Test", "result": "Narrow Test", "units": "dBc", "device": "SG6311A",
                     "serial": "US%06d" % (100 + si), "run_status": "P", "value": float(-80 + rnd.normal(0, 3)),
                     "limit_upper": -60.0, "limit_lower": None, "c_frequency": float(x), "c_port": port,
                     "r_site": "SR", "r_process_center": "SR"}
                if with_dates:
                    r["run_datetime"] = pd.Timestamp(ts) if ts else pd.NaT
                rows.append(r)
    df = pd.DataFrame(rows)
    tbl = pa.Table.from_pandas(df, preserve_index=False)
    md = dict(tbl.schema.metadata or {})
    md.update({b"label.c_frequency": b"Frequency", b"units.c_frequency": b"MHz", b"label.c_port": b"Port"})
    pq.write_table(tbl.replace_schema_metadata(md), str(path))
    return df


def run_convert(pqf, tmp, tag, **kw):
    out = tmp / ("out_" + tag)
    jobs = tmp / ("jobs_" + tag)
    buf = io.StringIO()
    log = []
    with contextlib.redirect_stdout(buf):
        made = ad.convert(str(pqf), str(out), str(jobs), algorithms=["Narrow Test"], publish_to="", log=log.append, **kw)
    return made, log


def out_df(made):
    return pq.read_table(made[0]["data_path"]).to_pandas()


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="qa_rundates_"))
    pqf = tmp / "padbloader_test.parquet"
    df = make(pqf)
    inwin = df[df["run_datetime"].notna() & (df["run_datetime"] >= "2026-07-01") & (df["run_datetime"] < "2026-12-18")]
    want_rows = len(inwin)
    win = {"run_from": "2026-07-01", "run_to": "2026-12-17"}

    # ---- RD-NORM
    check("RD-NORM: 'all', blank and None are no bound", ad._run_dates("all", "") == (None, None) and ad._run_dates(None, "ALL") == (None, None))
    check("RD-NORM: dates are normalised to YYYY-MM-DD", ad._run_dates("2026-7-1", "2026-12-17 08:00") == ("2026-07-01", "2026-12-17"))
    for bad, what in (({"run_from": "not-a-date"}, "a bad date"), ({"run_from": "2026-12-18", "run_to": "2026-07-01"}, "From after To")):
        try:
            ad._slice_names(bad)
            ok = False
        except ValueError:
            ok = True
        check("RD-NORM: %s is refused" % what, ok)
    check("RD-NORM: only a From is allowed (open end)", ad._slice_names({"run_from": "2026-07-01"}) == {"run_from": "2026-07-01"})

    # ---- RD-ROWS
    made, _log = run_convert(pqf, tmp, "mem", stream="off", slice_=win)
    o_mem = out_df(made)
    check("RD-ROWS: in-memory conversion keeps exactly the rows an independent pandas count gives (%d)" % want_rows,
          len(o_mem) == want_rows and want_rows > 0, (len(o_mem), want_rows))
    sers = sorted(set(o_mem["Serial Number"].dropna()))
    exp_sers = sorted("US%06d" % (100 + i) for i, (_l, _t, inw) in enumerate(RUNS) if inw)
    check("RD-ROWS: both day boundaries are inclusive (00:00:00 of From and 23:59:59 of To), the run before / after / with no date is out",
          sers == exp_sers, (sers, exp_sers))

    # ---- RD-STREAM
    made_s, _l = run_convert(pqf, tmp, "str", stream="always", slice_=win)
    o_str = out_df(made_s)
    key = [c for c in o_mem.columns]
    same = len(o_str) == len(o_mem) and o_str.sort_values(key).reset_index(drop=True).equals(o_mem.sort_values(key).reset_index(drop=True))
    check("RD-STREAM: the streaming path gives the same output as the in-memory path", same, (len(o_str), len(o_mem)))

    check("RD-STREAM: the facts the streaming path decides on (serial count) come from the window too (3, not all 6)",
          made_s[0]["serials"] == made[0]["serials"] == 3, (made_s[0]["serials"], made[0]["serials"]))

    # an algorithm whose runs are ALL outside the window must not appear at all (no job, no empty page), on either path
    two = tmp / "two_algos.parquet"
    d3 = make(two)
    old_only = d3[d3["run_datetime"] == pd.Timestamp("2026-06-30 23:59:59")].copy()
    old_only["algorithm"] = old_only["result"] = "Old Only"
    mixed = pd.concat([d3, old_only], ignore_index=True)
    tb = pa.Table.from_pandas(mixed, preserve_index=False)
    md = dict(tb.schema.metadata or {})
    md.update({b"label.c_frequency": b"Frequency", b"units.c_frequency": b"MHz", b"label.c_port": b"Port"})
    pq.write_table(tb.replace_schema_metadata(md), str(two))
    # facts must come from the window only: an old run with 350 distinct x values would make the sweep "wide" (scatter+summary only)
    wide_old = d3[(d3["run_datetime"] == pd.Timestamp("2026-06-30 23:59:59")) & (d3["c_port"] == "RF1")].copy()
    wide_old = pd.concat([wide_old.assign(c_frequency=wide_old["c_frequency"] + 0.01 * k) for k in range(1, 30)], ignore_index=True)
    mixed = pd.concat([d3, old_only, wide_old], ignore_index=True)
    tb = pa.Table.from_pandas(mixed, preserve_index=False)
    pq.write_table(tb.replace_schema_metadata(md), str(two))
    for st_mode in ("off", "always"):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            mm = ad.convert(str(two), str(tmp / ("o2_" + st_mode)), str(tmp / ("j2_" + st_mode)), publish_to="", stream=st_mode,
                            slice_=win, log=lambda *a: None)
        jb = json.load(open([m for m in mm if m["algorithm"] == "Narrow Test"][0]["job_path"]))
        check("RD-FACTS[%s]: sweep facts (wide or not) come from the window, not from older runs outside it" % st_mode,
              jb.get("views") != ad.WIDE_VIEWS, jb.get("views"))
        check("RD-ALGO[%s]: an algorithm whose runs are all outside the window gets no job (only Narrow Test)" % st_mode,
              sorted(m["algorithm"] for m in mm) == ["Narrow Test"], [m["algorithm"] for m in mm])

    # ---- RD-NONE
    made_n, _l = run_convert(pqf, tmp, "none", stream="off", slice_=None)
    made_a, _l = run_convert(pqf, tmp, "all", stream="off", slice_={"run_from": "all", "run_to": ""})
    check("RD-NONE: no window keeps every row (%d)" % len(df), len(out_df(made_n)) == len(df), len(out_df(made_n)))
    check("RD-NONE: a window of 'all' / blank equals no slice at all (same data, same job file)",
          out_df(made_a).equals(out_df(made_n))
          and json.load(open(made_a[0]["job_path"]))["description"] == json.load(open(made_n[0]["job_path"]))["description"]
          and "padbloader_source" in json.load(open(made_n[0]["job_path"]))
          and set(json.load(open(made_n[0]["job_path"]))["padbloader_source"]) == {"path", "algorithm"})

    # ---- RD-JOB
    job = json.load(open(made[0]["job_path"]))
    check("RD-JOB: the description and index title say which runs the job holds",
          "[runs 2026-07-01..2026-12-17]" in job["description"] and "[runs 2026-07-01..2026-12-17]" in job["index_title"],
          (job["description"], job["index_title"]))
    check("RD-JOB: padbloader_source records the window", job["padbloader_source"].get("run_from") == "2026-07-01"
          and job["padbloader_source"].get("run_to") == "2026-12-17", job["padbloader_source"])
    jobs_stream = json.load(open(made_s[0]["job_path"]))
    check("RD-JOB: the streaming path records the same", jobs_stream["padbloader_source"] == job["padbloader_source"]
          and jobs_stream["description"] == job["description"], (jobs_stream["padbloader_source"], job["padbloader_source"]))

    # ---- RD-SETUP
    src = job["padbloader_source"]
    out = tmp / "out_mem"
    with contextlib.redirect_stdout(io.StringIO()):
        made_u = ad.apply_setup(str(tmp / "jobs_mem"), src["path"], src["algorithm"], {}, str(out), publish_to="",
                                run_from=src.get("run_from"), run_to=src.get("run_to"))
    check("RD-SETUP: regenerating from the Data setup keeps the window (same rows)", len(out_df(made_u)) == want_rows,
          len(out_df(made_u)))
    with contextlib.redirect_stdout(io.StringIO()):
        made_x = ad.apply_setup(str(tmp / "jobs_mem"), src["path"], src["algorithm"], {}, str(out), publish_to="")
    check("RD-SETUP: control -- without passing the window the regenerate holds every row", len(out_df(made_x)) == len(df),
          len(out_df(made_x)))

    # ---- RD-NOCOL
    nod = tmp / "nodates.parquet"
    d2 = make(nod, with_dates=False)
    made_c, log_c = run_convert(nod, tmp, "nocol", stream="off", slice_=win, use_runtime=False)
    check("RD-NOCOL: a file with no run date column converts whole and says the window could not apply",
          len(out_df(made_c)) == len(d2) and any("no run date column" in str(x) for x in log_c), (len(out_df(made_c)), log_c[-3:]))

    # ---- RD-EMPTY
    try:
        run_convert(pqf, tmp, "empty", stream="off", slice_={"run_from": "2030-01-01"})
        msg = ""
    except ValueError as exc:
        msg = str(exc)
    check("RD-EMPTY: a window with no runs fails and names the window", "no rows" in msg and "2030-01-01" in msg, msg)

    try:
        run_convert(pqf, tmp, "empty2", stream="always", slice_={"run_from": "2030-01-01"})
        msg2 = ""
    except ValueError as exc:
        msg2 = str(exc)
    check("RD-EMPTY: the streaming path also refuses a window with no runs", "no rows" in msg2, msg2)

    # ---- RD-CLI
    base = [sys.executable, str(HERE / "padb_loader_adapter.py"), str(pqf), "--out", str(tmp / "cli_out"), "--jobs-dir", str(tmp / "cli_jobs"),
            "--no-publish", "--algorithm", "Narrow"]
    r = subprocess.run(base + ["--run-from", "2026-07-01", "--run-to", "2026-12-17"], capture_output=True, text=True, timeout=300)
    jp = sorted((tmp / "cli_jobs").glob("*_v2_job.json"))
    cli_ok = r.returncode == 0 and bool(jp) and "[runs 2026-07-01..2026-12-17]" in json.load(open(jp[0]))["description"]
    check("RD-CLI: --run-from / --run-to convert only that window", cli_ok, (r.returncode, (r.stderr or r.stdout)[-200:]))
    r2 = subprocess.run(base + ["--run-from", "2026-12-18", "--run-to", "2026-07-01", "--force"], capture_output=True, text=True, timeout=300)
    check("RD-CLI: From after To is refused (non-zero exit, says so)", r2.returncode != 0 and "after" in (r2.stderr + r2.stdout), (r2.returncode, r2.stderr[-200:]))

    # ---- RD-ROUTE (web app, Flask test client)
    sys.path.insert(0, str(HERE / "webapp"))
    import padb_web
    data = tmp / "webdata"
    data.mkdir()
    old_dd = padb_web.DATA_DIR
    padb_web.DATA_DIR = data
    try:
        c = padb_web.app.test_client()
        r = c.post("/api/upload-parquet", json={"path": str(pqf)})
        rr = (r.get_json() or {}).get("run_range")
        check("RD-ROUTE: the upload answer says which run dates the file holds",
              r.status_code == 200 and rr == {"min": "2026-06-30", "max": "2026-12-18"}, (r.status_code, rr))
        r = c.post("/api/generate-parquet-jobs", json={"parquet_path": str(pqf), "algorithms": ["Narrow Test"], "run_from": "2026-07-01",
                                                       "run_to": "2026-12-17"})
        jp = sorted(data.glob("*_v2_job.json"))
        jb = json.load(open(jp[0])) if jp else {}
        check("RD-ROUTE: Generate with a window writes a job that holds only that window and records it",
              r.status_code == 200 and "[runs 2026-07-01..2026-12-17]" in jb.get("description", "")
              and jb.get("padbloader_source", {}).get("run_from") == "2026-07-01", (r.status_code, jb.get("description")))
        n_rows = pq.read_table(jb["parquet_path"]).num_rows if jb else -1
        check("RD-ROUTE: ... and its data file has exactly the window's rows (%d)" % want_rows, n_rows == want_rows, n_rows)
        r = c.post("/api/generate-parquet-jobs", json={"parquet_path": str(pqf), "algorithms": ["Narrow Test"], "run_from": "yesterday-ish"})
        check("RD-ROUTE: a bad date is refused with 400 and nothing is written", r.status_code == 400 and "Run dates" in (r.get_json() or {}).get("error", ""),
              (r.status_code, r.get_json()))
        r = c.post("/api/generate-parquet-jobs", json={"parquet_path": str(pqf), "algorithms": ["Narrow Test"], "force": True})
        jb2 = json.load(open(sorted(data.glob("*_v2_job.json"))[0]))
        check("RD-ROUTE: control -- Generate with no window keeps every run (no [runs ...] tag)",
              r.status_code == 200 and "[runs" not in jb2.get("description", "") and "run_from" not in jb2.get("padbloader_source", {}),
              jb2.get("description"))
    finally:
        padb_web.DATA_DIR = old_dd

    # ---- RD-PAGE (static: the controls exist and the Generate request carries them; qa_jobs_table syntax-checks app.js)
    html = (HERE / "webapp" / "templates" / "index.html").read_text(encoding="utf-8")
    js = (HERE / "webapp" / "static" / "app.js").read_text(encoding="utf-8")
    check("RD-PAGE: the page has From / To / All runs controls and the Generate request sends the window",
          all(k in html for k in ('id="runFromInput"', 'id="runToInput"', 'id="runAllChk"'))
          and "...runDatesBody()," in js and "run_from" in js and 'RUN_FROM_DEFAULT = "2026-07-01"' in js
          and "setupRunDates(data)" in js)

    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
