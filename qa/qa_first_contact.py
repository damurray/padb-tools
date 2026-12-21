"""qa_first_contact.py -- the centre-plus-offset axis rule and the first-contact report (padb_first_contact).

Pins, on synthetic padbloader files that mimic a test the adapter has never seen:
  FC-DET    the detector: fires on total = centre + offset, not on one-sided offsets, harmonics (a product), near-misses, or when
            which part is the offset cannot be decided
  FC-RULE   an IF-flatness style file (centre x offset grid, the sum stored too, a reference copy of the centre, two devices, rows
            with no frequency): x = the offset, the centre is the outer loop (step_default), the sum and the copy leave Group
  FC-USER   an explicit x_col wins over the rule and the report says the user chose
  FC-GUARD  phase noise (carrier constant, one-sided offsets), harmonics and a near-miss sum do NOT fire the rule
  FC-STREAM the streaming path reaches the same decisions as the in-memory path
  FC-REPORT the sidecar names what was chosen, rule vs guess, what was passed over, and flags the rows it could not place
  FC-SEP    the job file carries no report keys (the report is a sidecar; pages and jobs stay as they were)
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


def _base(algo, sn, dev, v, lim=True):
    return {"algorithm": algo, "result": algo, "units": "dB", "device": dev, "serial": sn, "run_status": "P",
            "run_datetime": pd.Timestamp("2026-12-01 06:00:00"), "value": float(v), "limit_upper": 0.75 if lim else None, "limit_lower": -0.75 if lim else None,
            "r_site": "SR", "r_process_center": "SR"}


def make_ifflat(path, seed=4, sum_error=0.0):
    """Centres 100..800 (8) x offsets -40..40 (9); c_frequency = centre + offset (+ sum_error); a reference-frequency copy of the
    centre; two devices; five rows with no frequency at all (like an error-check row)."""
    rnd = np.random.default_rng(seed)
    rows = []
    for si, sn in enumerate(("US1", "US2", "US3")):
        for ci, cen in enumerate(np.arange(100.0, 801.0, 100.0)):
            for off in np.arange(-40.0, 41.0, 10.0):
                r = _base("IF Flat", sn, "MM2" if ci % 4 else "MM1", rnd.normal(0, 0.2))
                r.update({"c_ifflatnesscenterfrequency": float(cen), "c_offsetfrequency": float(off),
                          "c_frequency": float(cen + off + sum_error * (1 if rnd.random() < 0.3 else 0)),
                          "c_reference_frequency": float(cen), "c_port": "RF1"})
                rows.append(r)
    for k in range(5):
        r = _base("IF Flat", "US1", "MM2", 0.0)
        r.update({"c_ifflatnesscenterfrequency": None, "c_offsetfrequency": None, "c_frequency": None,
                  "c_reference_frequency": None, "c_port": "RF1"})
        rows.append(r)
    lab = {"c_ifflatnesscenterfrequency": ("IF Flatness Center Frequency", "MHz"), "c_offsetfrequency": ("Offset Frequency", "MHz"),
           "c_frequency": ("Frequency", "MHz"), "c_reference_frequency": ("Reference Frequency", "MHz"), "c_port": ("Port", None)}
    return _write(rows, path, lab)


def make_phase_noise(path, seed=5):
    """One-sided offsets (10 Hz..1 MHz), a CONSTANT carrier: nothing is a sum of two varying columns."""
    rnd = np.random.default_rng(seed)
    rows = []
    for sn in ("US1", "US2"):
        for port in ("RF1", "RF2"):
            for off in np.logspace(1, 6, 40):
                r = _base("Phase Noise", sn, "SG6311A", -120 + rnd.normal(0, 2), lim=False)
                r.update({"c_frequency": 1000.0, "c_frequency_offset": float(off), "c_port": port})
                rows.append(r)
    return _write(rows, path, {"c_frequency": ("Frequency", "MHz"), "c_frequency_offset": ("Frequency Offset", "Hz"), "c_port": ("Port", None)})


def make_harmonics(path, seed=6):
    """Harmonic frequency = harmonic number x carrier (a PRODUCT): no pair of columns sums to a third."""
    rnd = np.random.default_rng(seed)
    rows = []
    for sn in ("US1", "US2"):
        for car in np.arange(100.0, 1101.0, 100.0):
            for h in (2, 3, 4, 5):
                r = _base("Harmonics", sn, "SG6311A", -50 + rnd.normal(0, 3))
                r.update({"c_frequency": float(car), "c_harmonic": float(h), "c_harmonic_frequency": float(car * h), "c_port": "RF1"})
                rows.append(r)
    return _write(rows, path, {"c_frequency": ("Frequency", "MHz"), "c_harmonic": ("Harmonic", None),
                               "c_harmonic_frequency": ("Harmonic Frequency", "MHz"), "c_port": ("Port", None)})


def run_convert(src, td, tag, **kw):
    out, jobs = td / (tag + "_out"), td / (tag + "_jobs")
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        made = ad.convert(str(src), str(out), str(jobs), log=print, **kw)
    ok = [m for m in made if m["status"] == "ok"]
    job = json.load(open(ok[0]["job_path"], encoding="utf-8")) if ok else {}
    side = Path(fc.sidecar_path(ok[0]["job_path"])) if ok else None
    rep = json.load(open(side, encoding="utf-8")) if side and side.exists() else None
    return job, rep, buf.getvalue()


def dec(rep, topic):
    return next((d for d in (rep or {}).get("decisions", []) if d["topic"] == topic), None)


def test_detector():
    cols = {"t": 72, "c": 8, "o": 9}
    data = {"t": [], "c": [], "o": []}
    for cen in range(8):
        for off in range(-4, 5):
            data["c"].append(cen * 100.0), data["o"].append(off * 10.0), data["t"].append(cen * 100.0 + off * 10.0)
    df = pd.DataFrame(data)

    def mk(frame):
        def match(t, a, b):
            T, A, B = frame[t].to_numpy(), frame[a].to_numpy(), frame[b].to_numpy()
            nm = int((np.abs(T - (A + B)) <= 1e-6 * np.maximum(1, np.abs(T))).sum())
            return len(T), nm, float(A.min()), float(A.max()), float(B.min()), float(B.max())
        return match
    co = fc.detect_centre_offset(cols, mk(df))
    check("FC-DET fires on total = centre + offset", bool(co) and (co["total"], co["centre"], co["offset"]) == ("t", "c", "o"), str(co))
    check("FC-DET the offset is the part that straddles zero, not the larger set", bool(co) and co["n_offset"] == 9 and co["n_centre"] == 8)
    bad = df.copy()
    bad.loc[3, "t"] += 0.5
    check("FC-DET one row off the sum -> no rule (every row must satisfy it)", fc.detect_centre_offset(cols, mk(bad)) is None)
    pos = df.copy()
    pos["o"] = pos["o"].abs()
    pos["t"] = pos["c"] + pos["o"]
    check("FC-DET a one-sided offset set -> not decidable -> no rule", fc.detect_centre_offset(cols, mk(pos)) is None)
    prod = df.copy()
    prod["t"] = prod["c"] * (1 + prod["o"].abs())
    check("FC-DET a product is not a sum", fc.detect_centre_offset(cols, mk(prod)) is None)
    few = df[df["o"].isin([-10.0, 10.0])].copy().reset_index(drop=True)
    check("FC-DET fewer than three offset values -> no rule", fc.detect_centre_offset({"t": 16, "c": 8, "o": 2}, mk(few)) is None)
    tiny = df.head(6).copy().reset_index(drop=True)
    check("FC-DET too few rows prove nothing", fc.detect_centre_offset({"t": 6, "c": 2, "o": 6}, mk(tiny)) is None)


def test_rule(td):
    src = make_ifflat(td / "ifflat.parquet")
    job, rep, log = run_convert(src, td, "rule")
    xd = dec(rep, "Swept x axis")
    check("FC-RULE x axis is the offset", job.get("x_col", "").startswith("Offset Frequency"), str(job.get("x_col")))
    check("FC-RULE centre is the outer loop (step_default)", str(job.get("step_default", "")).startswith("IF Flatness Center Frequency"),
          str(job.get("step_default")))
    check("FC-RULE the step bar is on", job.get("step_by_condition") is True)
    check("FC-RULE all views stay available (9 offsets is not a wide sweep)", "views" not in job, str(job.get("views")))
    check("FC-RULE the report says a RULE chose x and flags it (the name rule would have picked Frequency)",
          bool(xd) and xd["how"] == fc.HOW_RULE and xd["flag"] and any("Frequency" in a for a in xd["alternatives"]), str(xd))
    check("FC-RULE the log names the rule", "centre + offset rule" in log, log[-300:])
    out = pd.read_parquet(next((td / "rule_out" / "padb").glob("*.parquet")))
    grp = " ".join(out["Group"].astype(str).head(40))
    check("FC-RULE the summed column and the reference copy leave Group", "Reference Frequency" not in grp and "Frequency:" not in grp.replace("Offset Frequency:", "").replace("Center Frequency:", ""),
          grp[:200])
    check("FC-RULE the centre stays in Group (it is the outer-loop condition)", "IF Flatness Center Frequency" in grp)
    check("FC-RULE the report records the derived and the equal columns",
          bool(dec(rep, "Derived column")) and bool(dec(rep, "Columns equal to an axis")))
    nx = dec(rep, "Rows with no x value")
    check("FC-REPORT rows with no x are counted and flagged", bool(nx) and nx["chosen"].startswith("5 of") and nx["flag"], str(nx))
    dv = dec(rep, "Several devices in one test")
    check("FC-REPORT two devices under one title are flagged", bool(dv) and dv["flag"] and dv["chosen"].startswith("2 devices"), str(dv))
    check("FC-REPORT the report lists what is flagged", "Swept x axis" in rep["flagged"] and "Rows with no x value" in rep["flagged"])
    txt = fc.render_text(rep)
    check("FC-REPORT the text rendering is ASCII and names the rule", all(ord(ch) < 128 for ch in txt) and "[rule]" in txt)
    check("FC-SEP the job carries no report keys", not [k for k in job if "first_contact" in k or "decision" in k.lower()], str(list(job)))
    return src


def test_user(td, src):
    job, rep, _log = run_convert(src, td, "user", x_col="c_frequency")
    xd = dec(rep, "Swept x axis")
    check("FC-USER explicit x_col wins over the rule", job.get("x_col", "").startswith("Frequency") and bool(xd) and xd["how"] == fc.HOW_USER, str(xd))
    check("FC-USER no rule decision is recorded", dec(rep, "Derived column") is None)


def test_guards(td):
    for name, maker in (("phase", make_phase_noise), ("harm", make_harmonics)):
        src = maker(td / (name + ".parquet"))
        job, rep, _log = run_convert(src, td, name)
        xd = dec(rep, "Swept x axis")
        check("FC-GUARD %s: the rule does not fire" % name, bool(xd) and xd["how"] != fc.HOW_RULE and dec(rep, "Derived column") is None, str(xd))
    pj, prep, _l = run_convert(td / "phase.parquet", td, "phase2")
    check("FC-GUARD phase noise keeps the offset as x (as before)", pj.get("x_col", "").startswith("Frequency Offset"), str(pj.get("x_col")))
    nsrc = make_ifflat(td / "nearmiss.parquet", sum_error=0.25)
    _nj, nrep, _l = run_convert(nsrc, td, "nearmiss")
    nd = dec(nrep, "Swept x axis")
    check("FC-GUARD a sum that is wrong on some rows does not fire the rule", bool(nd) and nd["how"] != fc.HOW_RULE, str(nd))


def test_stream(td, src):
    a_job, a_rep, _l = run_convert(src, td, "mem", stream="off")
    b_job, b_rep, _l2 = run_convert(src, td, "stm", stream="always")
    check("FC-STREAM same x and outer loop as in memory", a_job.get("x_col") == b_job.get("x_col") and a_job.get("step_default") == b_job.get("step_default")
          and bool(b_job.get("x_col")), "%s / %s" % (a_job.get("x_col"), b_job.get("x_col")))
    ta = [(d["topic"], d["how"], d["flag"]) for d in a_rep["decisions"]]
    tb = [(d["topic"], d["how"], d["flag"]) for d in b_rep["decisions"]]
    check("FC-STREAM same decisions, same hows, same flags", ta == tb, "%s\n%s" % (ta, tb))
    check("FC-STREAM the rows with no x and the devices are found by DuckDB too",
          (dec(b_rep, "Rows with no x value") or {}).get("chosen", "").startswith("5 of") and bool(dec(b_rep, "Several devices in one test")))


def main():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        test_detector()
        src = test_rule(td)
        test_user(td, src)
        test_guards(td)
        test_stream(td, src)
    print("\n" + "=" * 60)
    print("  PASS: %d    FAIL: %d" % (len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
