"""qa_refdata -- the per-user reference-data registry (padb_refdata) and the places that read it.

    py qa/qa_refdata.py

Every check works in a temporary folder with PADB_CONFIG_PATH / PADB_REFDATA_PATH pointed there: it never touches the real registry or
the real data folder.  Teeth: each rule is pinned by a case that must FAIL on the broken behaviour (see the mutation notes in QA_GUIDE).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

_PASS: list = []
_FAIL: list = []


def check(desc, cond, detail=""):
    if cond:
        _PASS.append(desc)
        print("  PASS  " + desc)
    else:
        _FAIL.append(desc)
        print("  FAIL  " + desc + (" -- " + str(detail) if detail else ""))


def _padb_csv(path: Path, duts: int, temps=("Room",), limits=True):
    import pandas as pd
    rows = []
    for t in temps:
        for d in range(duts):
            for x in (10.0, 20.0, 30.0):
                r = {"Analysis Type": "ScatterPlot", "Group": "Serial Number: US%d  Frequency (MHz):  %d" % (d, x),
                     "Frequency (MHz)": x, "Value (dBc)": -60.0 - d * 0.1 - x * 0.01, "Serial Number": "US%d" % d, "Test Step": t}
                if limits:
                    r["Upper Limit"] = -50.0
                rows.append(r)
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def main():
    tmp = Path(tempfile.mkdtemp(prefix="qa_refdata_"))
    os.environ["PADB_CONFIG_PATH"] = str(tmp / "padb_config.json")
    os.environ["PADB_REFDATA_PATH"] = str(tmp / "padb_reference_data.json")
    dd = tmp / "data"
    dd.mkdir()
    (tmp / "padb_config.json").write_text(json.dumps({"data_dir": str(dd)}), encoding="utf-8")
    import padb_refdata as R

    ents, bad = R.load()
    check("RD-EMPTY: no registry file is an empty registry with no complaint", ents == [] and bad == "", (ents, bad))

    import pandas as _pd
    gin = tmp / "group_serial.csv"
    _pd.read_csv(_padb_csv(tmp / "gs_src.csv", 3)).drop(columns=["Serial Number"]).to_csv(gin, index=False)
    gf = R.facts({"name": "gs", "kind": "csv", "path": str(gin), "roles": ["audit"]})
    check("RD-GROUPSER: a PADB CSV whose serial is only inside Group is a padb-style table, serials counted from the Group (3)",
          gf.get("format") == "padb-style" and gf.get("serials") == 3 and not gf.get("problems"), {k: gf.get(k) for k in ("format", "serials", "problems")})
    nof = tmp / "no_serial.csv"
    _pd.DataFrame({"Group": ["Mode: 0"] * 2, "Frequency (MHz)": [1, 2], "V": [1.0, 2.0]}).to_csv(nof, index=False)
    nf = R.facts({"name": "ns", "kind": "csv", "path": str(nof), "roles": ["audit"]})
    check("RD-GROUPSER: a Group with no serial anywhere is still refused", nf.get("format") == "unknown" and nf.get("problems"), nf.get("format"))

    ok, why = R.add({"name": "good1", "kind": "csv", "path": str(_padb_csv(tmp / "good.csv", 4, ("Room", "0.0 Deg C"))),
                     "family": "Test", "roles": ["audit"]})
    check("RD-ADD: a well-formed entry is saved and read back", ok and [e["name"] for e in R.load()[0]] == ["good1"], why)
    for desc, e in (("a bad name", {"name": "../x", "kind": "csv", "path": "a", "roles": ["audit"]}),
                    ("an unknown kind", {"name": "x", "kind": "xls", "path": "a", "roles": ["audit"]}),
                    ("no roles", {"name": "x", "kind": "csv", "path": "a", "roles": []}),
                    ("an unknown role", {"name": "x", "kind": "csv", "path": "a", "roles": ["ship"]}),
                    ("no path", {"name": "x", "kind": "csv", "path": " ", "roles": ["audit"]}),
                    ("a csv as a gate dataset", {"name": "x", "kind": "csv", "path": "a", "roles": ["gate"]})):
        ok, why = R.add(e)
        check("RD-REJECT: %s is refused with a reason" % desc, (not ok) and bool(why), why)
    check("RD-REJECT-STATE: nothing refused was saved", [e["name"] for e in R.load()[0]] == ["good1"])
    R.add({"name": "good1", "kind": "csv", "path": str(tmp / "good.csv"), "family": "Renamed", "roles": ["audit"]})
    ents = R.load()[0]
    check("RD-REPLACE: adding an existing name replaces it (no duplicate)", len(ents) == 1 and ents[0]["family"] == "Renamed", ents)
    check("RD-REMOVE: remove deletes by name and says False for an unknown one", R.remove("good1") and not R.remove("good1") and R.load()[0] == [])

    (tmp / "padb_reference_data.json").write_text("{not json", encoding="utf-8")
    ents, bad = R.load()
    ok, why = R.add({"name": "a", "kind": "csv", "path": "p", "roles": ["audit"]})
    check("RD-CORRUPT: an unreadable registry reads as empty WITH a problem text, and add refuses to overwrite it",
          ents == [] and bad != "" and not ok and "unreadable" in why, (bad, why))
    (tmp / "padb_reference_data.json").unlink()

    f1 = R.facts({"name": "n1", "kind": "csv", "path": str(_padb_csv(tmp / "n1.csv", 1, ("Room",)))})
    check("RD-FACTS-N1: one DUT per cell is reported and the limits of proof say std/quartiles cannot be verified",
          f1["max_duts_per_cell"] == 1 and any("standard deviation" in t for t in f1["limits_of_proof"]), f1)
    f5 = R.facts({"name": "n5", "kind": "csv", "path": str(_padb_csv(tmp / "n5.csv", 5, ("Room", "0.0 Deg C")))})
    check("RD-FACTS-N5: 5 DUTs, 2 temperatures, limits: counted and no spread warning",
          f5["serials"] == 5 and f5["temps"] == 2 and f5["has_limits"] and f5["median_duts_per_cell"] == 5.0
          and not any("standard deviation" in t for t in f5["limits_of_proof"]), f5)
    check("RD-CELLGROUP: the serial key is stripped from Group (also when PADB pads its value), the other keys and their padding are kept",
          R.cell_group("Serial Number:  US1  Mode: 0  Frequency (MHz):  10") == "Mode: 0  Frequency (MHz):  10"
          and R.cell_group("Mode: 0  DUT ID: A7") == "Mode: 0", R.cell_group("Serial Number:  US1  Mode: 0  Frequency (MHz):  10"))
    f0 = R.facts({"name": "nl", "kind": "csv", "path": str(_padb_csv(tmp / "nl.csv", 3, limits=False))})
    check("RD-FACTS-NOLIM: no limits in the data is reported", f0["has_limits"] is False and any("no limits" in t for t in f0["limits_of_proof"]), f0)
    fm = R.facts({"name": "gone", "kind": "csv", "path": str(tmp / "nope.csv")})
    check("RD-FACTS-MISSING: a missing file is exists=False with a problem, never an exception", fm["exists"] is False and fm["problems"], fm)
    (tmp / "junk.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    fj = R.facts({"name": "junk", "kind": "csv", "path": str(tmp / "junk.csv")})
    check("RD-FACTS-UNKNOWN: a table that is neither PADB-style nor padbloader is flagged, not guessed", fj["format"] == "unknown" and fj["problems"], fj)

    s5, _ = R.score(f5)
    s1, _ = R.score(f1)
    sm, _ = R.score(fm)
    check("RD-SCORE: more DUTs/temperatures outrank one DUT per cell; an unusable file scores below both", s5 > s1 > sm, (s5, s1, sm))

    # a job in the data folder: resolved by file name, data located through the job
    csv = _padb_csv(dd / "d.csv", 4)
    (dd / "Alpha_v2_job.json").write_text(json.dumps({"csv_path": "d.csv", "views": ["scatter"]}), encoding="utf-8")
    fjob = R.facts({"name": "alpha", "kind": "job", "path": "Alpha_v2_job.json"})
    check("RD-JOB: a job given by bare file name is found in the data folder and its data file is read",
          fjob["exists"] and fjob.get("serials") == 4 and Path(fjob["data_path"]).name == "d.csv", fjob)
    (dd / "NoData_v2_job.json").write_text(json.dumps({"views": ["scatter"]}), encoding="utf-8")
    fnd = R.facts({"name": "nd", "kind": "job", "path": "NoData_v2_job.json"})
    check("RD-JOB-NODATA: a job that names no data file is reported, not crashed on", fnd["problems"] and "csv_path" in fnd["problems"][0], fnd)

    # discovery and recommendation
    disc = R.discover([tmp])
    names = [c["name"] for c in disc]
    check("RD-DISCOVER: unregistered jobs and parquets are offered, best first", "Alpha" in names and disc == sorted(disc, key=lambda r: -r["score"]), names)
    R.add({"name": "alpha", "kind": "job", "path": "Alpha_v2_job.json", "roles": ["gate", "audit"]})
    check("RD-DISCOVER-SKIP: a registered dataset is no longer offered",
          "Alpha" not in [c["name"] for c in R.discover([tmp])])
    rec = R.recommend()
    check("RD-RECOMMEND: registered entries come back scored with reasons", rec and rec[0]["score"] >= 0 and rec[0]["reasons"], rec)

    # the gate reads it
    base = {"data_dir": str(dd), "jobs": ["Builtin_v2_job.json"], "parquets": ["C:/x.parquet"]}
    R.remove("alpha")
    new, notes = R.gate_overrides(base)
    check("RD-GATE-EMPTY: with no gate entry the gate's own list is used unchanged", new == base and notes == [], (new, notes))
    R.add({"name": "alpha", "kind": "job", "path": "Alpha_v2_job.json", "roles": ["gate"]})
    R.add({"name": "pq", "kind": "parquet", "path": str(tmp / "p.parquet"), "roles": ["gate"]})
    R.add({"name": "onlyaudit", "kind": "csv", "path": str(tmp / "good.csv"), "roles": ["audit"]})
    new, notes = R.gate_overrides(base)
    check("RD-GATE: gate entries replace the lists (a job in the data folder by name, a parquet by path); audit-only entries are not gate data",
          new["jobs"] == ["Alpha_v2_job.json"] and new["parquets"] == [str(tmp / "p.parquet")] and notes, (new, notes))
    check("RD-GATE-PURE: gate_overrides does not modify the dict it was given", base["jobs"] == ["Builtin_v2_job.json"])

    # the audit reads it
    sys.path.insert(0, str(HERE / "qa"))
    import master_audit as M
    src = M.registered_sources()
    check("RD-AUDIT-ROLE: a gate-only entry is not an audit data set", "alpha" not in src and "pq" not in src, src)
    R.add({"name": "alpha2", "kind": "job", "path": "Alpha_v2_job.json", "roles": ["audit"]})
    src = M.registered_sources()
    check("RD-AUDIT-JOB: an audit job resolves to the data file the job names", Path(src.get("alpha2", "")).name == "d.csv", src)
    R.add({"name": "ghost", "kind": "csv", "path": str(tmp / "ghost.csv"), "roles": ["audit"]})
    check("RD-AUDIT-MISSING: a registered but missing file is left out of the sources and named in the problems",
          "ghost" not in M.registered_sources() and any(m.startswith("ghost") for m in M.registered_problems()), M.registered_problems())
    ds = M.default_datasets().split(",")
    check("RD-AUDIT-DEFAULT: the default list is syn1, syn2 and every usable registered set", ds[:2] == ["syn1", "syn2"] and "alpha2" in ds and "ghost" not in ds, ds)

    print("\nPASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    sys.exit(1 if _FAIL else 0)


if __name__ == "__main__":
    main()
