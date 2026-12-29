"""qa_pooled_sweep.py -- the "possible pooled sweep" advisory (padb_pooled_sweep).

A test that sweeps one thing (amplitude, 150 values) at a few frequencies (12): the adapter takes frequency as x and keeps the
many-valued amplitude out of Group (> 100 distinct), so every power step is silently pooled into each frequency.  The advisory
SAYS so; it never changes the x axis, a Group key or a page.

  PS-UNIT    the rule on its own: flags the finer sweep, not a measured/derived name, not below the ratio, not a filter (<= 100
             values), not the chosen x
  PS-REPORT  a LevAcc-style file: the sidecar carries a flagged "Possible pooled sweep" decision naming amplitude; the job's x is
             still frequency; the job file carries nothing new
  PS-GUARD   phase noise (x = offset with an 11-value carrier), a spur-style file (impurity_frequency has many values but is a
             measured quantity) and an explicit x_col raise no such decision
  PS-STREAM  the streaming path reaches the same decision
  PS-SETUP   the Data setup panel's options carry the note and mark the column; absent when there is nothing to say
  PS-PAGE    the panel's script shows it
Exit code 0 = all pass.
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

HERE = Path(__file__).resolve().parent.parent   # the repository root (this file lives in qa/)
sys.path.insert(0, str(HERE))
import padb_first_contact as fc
import padb_loader_adapter as ad
import padb_pooled_sweep as ps

_PASS, _FAIL = [], []


def check(desc, cond, detail=""):
    (_PASS if cond else _FAIL).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, "" if cond or not detail else " -- " + detail))


def _write(rows, path, labels):
    tbl = pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False)
    md = dict(tbl.schema.metadata or {})
    for c, (lab, unit) in labels.items():
        md[("label." + c).encode()] = lab.encode()
        if unit:
            md[("units." + c).encode()] = unit.encode()
    pq.write_table(tbl.replace_schema_metadata(md), str(path))
    return path


def _base(algo, sn, v):
    return {"algorithm": algo, "result": algo, "units": "dB", "device": "SG6311A", "serial": sn, "run_status": "P",
            "run_datetime": pd.Timestamp("2026-12-01 06:00:00"), "value": float(v), "limit_upper": 0.75, "limit_lower": -0.75,
            "r_site": "SR", "r_process_center": "SR"}


def make_levacc(path, seed=3):
    """Power sweep: 12 spot frequencies x 150 amplitudes, 3 serials."""
    rnd = np.random.default_rng(seed)
    rows = []
    for sn in ("US1", "US2", "US3"):
        for f in np.linspace(100.0, 1200.0, 12):
            for a in np.linspace(-20.0, 10.0, 150):
                r = _base("LevAcc Power", sn, rnd.normal(0, 0.2))
                r.update({"c_frequency": float(f), "c_amplitude": float(a)})
                rows.append(r)
    return _write(rows, path, {"c_frequency": ("Frequency", "MHz"), "c_amplitude": ("Amplitude", "dBm")})


def make_phase_noise(path, seed=5):
    """Offsets (many) with a carrier of 11 values: the carrier is small, the offset is x."""
    rnd = np.random.default_rng(seed)
    rows = []
    for sn in ("US1", "US2"):
        for car in np.linspace(100.0, 1100.0, 11):
            for off in np.logspace(1, 6, 150):
                r = _base("Phase Noise", sn, -120 + rnd.normal(0, 2))
                r.update({"c_frequency": float(car), "c_frequency_offset": float(off)})
                rows.append(r)
    return _write(rows, path, {"c_frequency": ("Frequency", "MHz"), "c_frequency_offset": ("Frequency Offset", "Hz")})


def make_spurs(path, seed=7):
    """Spurs: frequency (30 values) and a MEASURED impurity frequency with many distinct values."""
    rnd = np.random.default_rng(seed)
    rows = []
    for sn in ("US1", "US2"):
        for f in np.linspace(100.0, 3000.0, 30):
            for k in range(40):
                r = _base("Spurs", sn, -60 + rnd.normal(0, 3))
                r.update({"c_frequency": float(f), "c_impurity_frequency": float(f + rnd.uniform(1, 50)), "c_expectedlevel": float(k % 3)})
                rows.append(r)
    return _write(rows, path, {"c_frequency": ("Frequency", "MHz"), "c_impurity_frequency": ("Impurity Frequency", "MHz"),
                               "c_expectedlevel": ("Expected Level", "dBc")})


def run_convert(src, td, tag, **kw):
    out, jobs = td / (tag + "_out"), td / (tag + "_jobs")
    with contextlib.redirect_stdout(io.StringIO()):
        made = ad.convert(str(src), str(out), str(jobs), log=print, **kw)
    ok = [m for m in made if m["status"] == "ok"]
    jp = ok[0]["job_path"]
    job = json.load(open(jp, encoding="utf-8"))
    side = Path(fc.sidecar_path(jp))
    rep = json.load(open(side, encoding="utf-8")) if side.exists() else None
    return job, rep, jp, jobs


def dec(rep, topic):
    return next((d for d in (rep or {}).get("decisions", []) if d["topic"] == topic), None)


def test_unit():
    cand = {"c_frequency": 12, "c_amplitude": 301}
    f = ps.find(cand, "c_frequency", 12)
    check("PS-UNIT the finer sweep is named", f == [("c_amplitude", 301)], str(f))
    check("PS-UNIT the chosen x is never named", not ps.find({"c_frequency": 500}, "c_frequency", 12))
    check("PS-UNIT a measured / derived name is not named even with many values",
          not ps.find({"c_impurity_frequency": 12927, "c_cross_cal_correction": 10351, "c_measured_power": 900}, "c_frequency", 599))
    check("PS-UNIT a column that is already a filter (<= 100 values) is not named", not ps.find({"c_amplitude": 100}, "c_frequency", 12))
    check("PS-UNIT below the ratio it is not named (x 366, other 323)", not ps.find({"c_vna": 323}, "c_mp", 366))
    check("PS-UNIT exactly at the ratio it is named", ps.find({"c_amplitude": 240}, "c_frequency", 120) == [("c_amplitude", 240)])
    check("PS-UNIT the message is empty when nothing is found and names the column when something is",
          ps.message([], "Frequency", 12) == "" and "Amplitude (301 values)" in ps.message(f, "Frequency", 12, lambda c: "Amplitude"))


def test_report(td):
    src = make_levacc(td / "lev.parquet")
    job, rep, jp, _jobs = run_convert(src, td, "lev", stream="off")
    d = dec(rep, "Possible pooled sweep")
    check("PS-REPORT a flagged 'Possible pooled sweep' decision names amplitude", bool(d) and d["flag"] and "Amplitude" in d["chosen"] and "301" not in d["chosen"] and "150" in d["chosen"],
          str(d))
    check("PS-REPORT the adapter's x is unchanged (still frequency)", job.get("x_col") == "Frequency (MHz)" and (dec(rep, "Swept x axis") or {}).get("chosen", "").startswith("Frequency"), str(job.get("x_col")))
    check("PS-REPORT the report lists it under flagged", "Possible pooled sweep" in (rep or {}).get("flagged", []))
    raw = Path(jp).read_text(encoding="utf-8")
    check("PS-REPORT the job file itself carries nothing about it (the report is a sidecar)", "pooled" not in raw.lower())
    return src


def test_guard(td):
    for name, mk in (("phase noise", make_phase_noise), ("spurs", make_spurs)):
        src = mk(td / (name.replace(" ", "_") + ".parquet"))
        _job, rep, _jp, _j = run_convert(src, td, name.replace(" ", "_"), stream="off")
        check("PS-GUARD %s raises no pooled-sweep decision" % name, dec(rep, "Possible pooled sweep") is None, str(dec(rep, "Possible pooled sweep")))
    src = td / "lev.parquet"
    _job, rep, _jp, _j = run_convert(src, td, "levx", stream="off", x_col="c_amplitude")
    check("PS-GUARD an explicit x_col (the user chose) raises none", dec(rep, "Possible pooled sweep") is None)


def test_stream(td, src):
    a = dec(run_convert(src, td, "lm", stream="off")[1], "Possible pooled sweep")
    b = dec(run_convert(src, td, "ls", stream="always")[1], "Possible pooled sweep")
    check("PS-STREAM the streaming path reaches the same decision", bool(a) and bool(b) and a["chosen"] == b["chosen"] and a["flag"] == b["flag"], "%s / %s" % (a, b))


def test_setup(td, src):
    job, rep, jp, jobs = run_convert(src, td, "su", stream="off")
    algo = json.load(open(jp, encoding="utf-8")).get("_adapter_algorithm") or "LevAcc Power"
    opts = ad.setup_options(str(src), "LevAcc Power", str(jobs))
    amp = next((c for c in opts["conditions"] if c["col"] == "c_amplitude"), {})
    check("PS-SETUP the panel's options carry the note and mark the column", "pooled_sweep" in opts and amp.get("possible_sweep") is True
          and "Amplitude" in opts.get("pooled_sweep", ""), str({k: opts.get(k) for k in ("pooled_sweep",)}))
    spurs = make_spurs(td / "sp2.parquet")
    o2 = ad.setup_options(str(spurs), "Spurs", str(jobs))
    check("PS-SETUP no note and no mark when there is nothing to say", "pooled_sweep" not in o2 and not any(c.get("possible_sweep") for c in o2["conditions"]))


def test_page():
    js = (HERE / "webapp" / "static" / "app.js").read_text(encoding="utf-8")
    check("PS-PAGE the Data setup script shows the note and marks the column", "data.pooled_sweep" in js and "js-pooled-sweep" in js and "c.possible_sweep" in js)


def main():
    test_unit()
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        src = test_report(td)
        test_guard(td)
        test_stream(td, src)
        test_setup(td, src)
    test_page()
    print("\n" + "=" * 60)
    print("PASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
