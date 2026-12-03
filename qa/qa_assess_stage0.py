r"""qa_assess_stage0.py -- v4.0 stage 0: the assessment job kind, the scenario / decision formats, the job loader and
the synthetic fixtures with known yields (docs/V4_PLAN.md).

Teeth: the fixtures' expected results are stated BY CONSTRUCTION and re-derived here by an independent brute-force
recount of the generated CSV (plain `csv` module, no pandas, no padb code); a deliberately broken fixture must be
caught by that recount. The validators are driven with deliberately broken documents, one defect each.

Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import csv
import json
import statistics
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

PASS = FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s -- %s" % (desc, str(detail)[:300]))


def recount(csv_path, fx):
    """Independent recount of the fixture CSV: per (band, mode) the units, the failing units and the unit yield;
    per (serial, run) whether any point fails. Uses only the csv module and the band EDGES (not the generator)."""
    edges = [("Low", 100.0, 300.0), ("Mid", 300.0, 600.0), ("High", 600.0, 1000.0), ("Top", 1000.0, 1200.0)]

    def band(x):
        for i, (n, lo, hi) in enumerate(edges):
            if lo <= x < hi or (i == len(edges) - 1 and x == hi):
                return n

    units, fails, runfail = defaultdict(set), defaultdict(set), {}
    npts = 0
    with open(csv_path, encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            npts += 1
            g = dict(p.split(": ", 1) for p in r["Group"].split("  "))
            b, m, s = band(float(r["Frequency (MHz)"])), g["Mode"], r["Serial Number"]
            run = 0 if g["Test Run Datetime"].startswith("2026-07-22") else 1
            units[(b, m)].add(s)
            bad = float(r["Spur (dBc)"]) > float(r["Upper Limit (<=)"])
            if bad:
                fails[(b, m)].add(s)
            runfail[(s, run)] = runfail.get((s, run), False) or bad
    return {"npts": npts, "n_units": {k: len(v) for k, v in units.items()},
            "fail_units": {k: sorted(fails.get(k, ())) for k in units},
            "unit_yield": {k: 1.0 - len(fails.get(k, ())) / len(units[k]) for k in units}, "run_fail": runfail}


def main() -> int:
    import assess_fixtures as fx
    import padb_jobschema as S
    from padb_assess import formats as F
    from padb_assess import job as J

    work = Path(tempfile.mkdtemp(prefix="qa_assess0_"))

    # ================= A. the job kind and its schema =================
    ok_job = {"analysis": "spec_assessment", "parquet_path": "a.parquet", "confidence": 0.9, "reliability": 0.95,
              "min_units_per_slice": 6, "target_yield": 0.95, "slice_by": ["Band", "Mode"]}
    check("A1 a tagged job is kind 'assess'", S.job_kind(ok_job) == "assess")
    check("A2 a tagged job with a source validates clean", S.validate(ok_job) == [], S.validate(ok_job))
    check("A3 an ordinary plot job is still 'plot' (nothing changes for existing jobs)",
          S.job_kind({"csv_path": "a.csv"}) == "plot" and S.validate({"csv_path": "a.csv"}) == [])
    check("A4 an extraction job is still 'run'", S.job_kind({"pod": "x.pod"}) == "run")
    iss = S.validate({"analysis": "spec_assessment"})
    check("A5 an assessment with no data source is an error", any(i["level"] == "error" and "data source" in i["message"] for i in iss), iss)
    check("A6 from_job counts as a data source", S.validate({"analysis": "spec_assessment", "from_job": "j.json"}) == [])
    iss = S.validate({"analysis": "nonsense", "csv_path": "a"})
    check("A7 an unknown analysis tag is an error", any(i["level"] == "error" and i["key"] == "analysis" for i in iss), iss)
    for bad in ({"confidence": 1.0}, {"confidence": 0}, {"reliability": 1.5}, {"target_yield": 0}, {"min_units_per_slice": 0},
                {"min_units_per_slice": "six"}, {"slice_by": "Band"}):
        j = dict(ok_job, **bad)
        e = [i for i in S.validate(j) if i["level"] == "error"]
        check("A8 out-of-range / wrong-type %s is an error" % json.dumps(bad), bool(e))
    check("A9 target_yield == 1.0 is allowed (100%% yield target)", S.validate(dict(ok_job, target_yield=1.0)) == [])
    t = [i for i in S.validate(dict(ok_job, min_units_per_slic=3)) if "min_units" in i["key"]]
    check("A10 a mistyped assess key is flagged with a did-you-mean", bool(t) and t[0]["suggestion"] == "min_units_per_slice", t)
    iss = S.validate(dict(ok_job, pod="x.pod"))
    check("A11 a pod on an assessment is a warning (it does not extract)", any(i["level"] == "warn" and i["key"] == "pod" for i in iss), iss)

    # ================= B. scenario format =================
    check("B1 the default scenarios file is valid", F.validate_scenarios(F.default_scenarios()) == [])
    good = {"scenarios": {"datasheet": {"spec_hi": None, "spec_lo": None, "uncertainty": "stored"},
                          "proposed-A": {"spec_hi": -52.0, "uncertainty": {"mode": "split", "mu": 1.2, "denv": 1.0, "gb": 0.5},
                                         "ranges": [{"lo": 100, "hi": 300, "upper": -50}]},
                          "tot": {"spec_lo": 1, "spec_hi": 2, "uncertainty": {"mode": "total", "value": 2.3}}}}
    check("B2 a full scenario file is valid", F.validate_scenarios(good) == [], F.validate_scenarios(good))
    broken = {
        "split missing DEnv": {"x": {"uncertainty": {"mode": "split", "mu": 1, "gb": 1}}},
        "negative total": {"x": {"uncertainty": {"mode": "total", "value": -1}}},
        "unknown mode": {"x": {"uncertainty": {"mode": "magic", "value": 1}}},
        "stored written as a mode": {"x": {"uncertainty": {"mode": "stored"}}},
        "value used by split": {"x": {"uncertainty": {"mode": "split", "mu": 1, "denv": 1, "gb": 1, "value": 3}}},
        "spec_hi below spec_lo": {"x": {"spec_hi": 1, "spec_lo": 2}},
        "spec not a number": {"x": {"spec_hi": "30"}},
        "unknown scenario key": {"x": {"spec_high": 3}},
        "range lo > hi": {"x": {"ranges": [{"lo": 5, "hi": 1}]}},
        "range missing hi": {"x": {"ranges": [{"lo": 5}]}},
        "ranges not a list": {"x": {"ranges": {"lo": 1, "hi": 2}}},
        "scenario not an object": {"x": 3},
        "bad uncertainty type": {"x": {"uncertainty": 5}},
    }
    for name, sc in broken.items():
        check("B3 scenario defect caught: %s" % name, bool(F.validate_scenarios({"scenarios": sc})), name)
    check("B4 a non-object / empty scenarios file is reported", bool(F.validate_scenarios([])) and bool(F.validate_scenarios({"scenarios": {}})))
    check("B5 uncertainty_total: stored -> None, total -> value, split -> M.U.+DEnv+GB",
          F.uncertainty_total("stored") is None and F.uncertainty_total({"mode": "total", "value": 2.3}) == 2.3
          and abs(F.uncertainty_total({"mode": "split", "mu": 1.2, "denv": 1.0, "gb": 0.5}) - 2.7) < 1e-12)

    # ================= C. decision format =================
    d1 = F.new_decision("US003", {"Band": "High", "Mode": "1"}, "remove", "outlier", {"sigma": 18.5})
    check("C1 a new decision starts UNAPPROVED", d1["approved"] is False and d1["by"] == "" and d1["source"] == "recommended")
    check("C2 a valid decisions file validates", F.validate_decisions({"decisions": [d1]}) == [])
    for name, mut in (("bad action", {"action": "delete"}), ("empty serial", {"serial": " "}),
                      ("bad source", {"source": "robot"}), ("approved not bool", {"approved": "yes"}),
                      ("approved without by", {"approved": True}), ("slice not an object", {"slice": ["High"]})):
        d = dict(d1, **mut)
        check("C3 decision defect caught: %s" % name, bool(F.validate_decisions({"decisions": [d]})), name)
    approved = dict(d1, approved=True, by="David", when="2026-12-02")
    check("C4 an approved decision naming who approved it is valid", F.validate_decisions({"decisions": [approved]}) == [])
    clash = {"decisions": [d1, dict(d1, action="keep")]}
    check("C5 two conflicting actions for one (serial, slice) are caught", any("conflicting" in p for p in F.validate_decisions(clash)))
    check("C6 the same action twice is not a conflict", F.validate_decisions({"decisions": [d1, dict(d1)]}) == [])
    check("C7 slice_key is order-insensitive and stringifies values",
          F.slice_key({"Mode": 1, "Band": "High"}) == F.slice_key({"Band": "High", "Mode": "1"}) and F.slice_key(None) == F.slice_key({}))
    rows = {"decisions": [dict(d1, approved=True, by="d"),                                   # approved remove -> yes
                          dict(d1, serial="US004", approved=False),                           # unapproved remove -> no
                          dict(d1, serial="US005", action="rerun", approved=True, by="d"),    # approved rerun -> no (not a removal)
                          dict(d1, serial="US006", action="keep", approved=True, by="d")]}    # keep -> no
    check("C8 approved_removals = approved `remove` rows ONLY",
          F.approved_removals(rows) == [("US003", {"Band": "High", "Mode": "1"})], F.approved_removals(rows))
    bom = work / "bom.json"
    bom.write_bytes(b"\xef\xbb\xbf" + json.dumps({"decisions": []}).encode())
    doc, pr = F.load_json(bom, "decisions")
    check("C9 load_json tolerates a BOM", doc == {"decisions": []} and not pr)
    doc, pr = F.load_json(work / "missing.json", "decisions")
    check("C10 a missing file is reported, not raised", doc is None and pr)
    (work / "bad.json").write_text("{nope", encoding="utf-8")
    doc, pr = F.load_json(work / "bad.json", "decisions")
    check("C11 invalid JSON is reported, not raised", doc is None and "not valid JSON" in pr[0])

    # ================= D. the fixtures: known truth, independently recounted =================
    paths = fx.write_all(work / "fix")
    truth = fx.make_truth()
    rc = recount(paths["csv"], fx)
    exp_rows = sum(len(fx.FREQS[b]) * (3 if b == "Top" else 12) * len(fx.MODES) * len(fx.RUNS) for b, _, _ in fx.BANDS)
    check("D1 row count = bands x freqs x units x modes x runs (%d)" % exp_rows, rc["npts"] == exp_rows, rc["npts"])
    check("D2 units per slice: by construction == independent recount", rc["n_units"] == truth["n_units"], (rc["n_units"], truth["n_units"]))
    check("D3 failing units per slice: by construction == independent recount",
          rc["fail_units"] == truth["fail_units"], {k: (rc["fail_units"][k], truth["fail_units"][k]) for k in rc["fail_units"] if rc["fail_units"][k] != truth["fail_units"][k]})
    check("D4 unit yield per slice: by construction == independent recount",
          all(abs(rc["unit_yield"][k] - truth["unit_yield"][k]) < 1e-12 for k in truth["unit_yield"]) and set(rc["unit_yield"]) == set(truth["unit_yield"]))
    check("D5 the yields are non-trivial (not all 100% and not all equal)",
          len({round(v, 6) for v in truth["unit_yield"].values()}) >= 4 and min(truth["unit_yield"].values()) < 0.6)
    check("D6 US002 fails run 1 only; US001 fails both runs",
          all(rc["run_fail"].get(k) is v for k, v in truth["run_fail"].items()), rc["run_fail"])
    check("D7 only the Top band is inconclusive (3 units < %d)" % fx.MIN_UNITS,
          truth["inconclusive"] == [("Top", "1"), ("Top", "2")], truth["inconclusive"])
    # the cast's behaviour, read from the CSV
    vals, lim = defaultdict(list), {}
    with open(paths["csv"], encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            vals[r["Serial Number"]].append((float(r["Frequency (MHz)"]), float(r["Spur (dBc)"]), float(r["Upper Limit (<=)"]), r["Group"]))
    margin = {s: statistics.mean(l - v for _, v, l, _ in pts) for s, pts in vals.items()}
    peers = statistics.median(margin[s] for s in ("US011", "US012", "US007", "US008"))
    check("D8 US006 passes every point but sits >= 8 dB below its peers (a statistical outlier, not a failure)",
          all(v <= l for _, v, l, _ in vals["US006"]) and margin["US006"] - peers >= 8, (margin["US006"], peers))
    sysfail = {s: sorted({f for f, v, l, g in vals[s] if v > l}) for s in fx.SYSTEMIC_SERIALS}
    check("D9 US007-US010 fail ONLY at 480 MHz (a common cause)", all(v == [480.0] for v in sysfail.values()), sysfail)
    clean = [s for s in ("US011", "US012") if all(v <= l for _, v, l, _ in vals[s])]
    check("D10 US011 and US012 are clean", clean == ["US011", "US012"])
    u4 = sorted({round(f) for f, v, l, g in vals["US004"] if v > l})
    check("D11 US004 fails only in the High band", u4 and min(u4) >= 600 and max(u4) < 1000, u4[:3])
    u5 = {g.split("  ")[0] for f, v, l, g in vals["US005"] if v > l}
    check("D12 US005 fails only in Mode 2", u5 == {"Mode: 2"}, u5)
    check("D13 band edges: a band owns its lower edge (300 -> Mid, 600 -> High) and the top band keeps its upper edge (1200 -> Top)",
          fx.band_of(300.0) == "Mid" and fx.band_of(299.99) == "Low" and fx.band_of(600.0) == "High" and fx.band_of(1200.0) == "Top" and fx.band_of(1200.01) is None)
    # TEETH: a deliberately broken generator must be caught by the independent recount
    orig = fx.value_for

    def broken(serial, band, f, f_i, mode, run):
        v = orig(serial, band, f, f_i, mode, run)
        return round(v - 12.0, 2) if serial == "US005" and mode == "2" else v          # US005 stops failing
    fx.value_for = broken
    try:
        paths_b = fx.write_all(work / "fix_broken")
        rcb = recount(paths_b["csv"], fx)
        check("D14 TEETH: a fixture whose US005 stopped failing is caught by the recount (vs the by-construction truth)",
              rcb["fail_units"] != truth["fail_units"])
    finally:
        fx.value_for = orig
    # TEETH: a wrong band edge in the recount's world would move points -- the generator's band_of is the thing under test
    check("D15 the fixture is deterministic (two builds are byte-identical)",
          fx.write_all(work / "fix2")["csv"].read_bytes() == paths["csv"].read_bytes())

    # ================= E. the fixtures through REAL padb code =================
    from padb_bands import load_bands_file
    bands = load_bands_file(paths["bands"], "MHz")
    check("E1 padb_bands loads the fixture band file (4 bands, in order, MHz)",
          [b["name"] for b in bands] == [n for n, _, _ in fx.BANDS] and bands[1]["lo"] == 300.0, bands)
    try:
        from padb_core.engine import Dataset
        ds = Dataset(paths["parquet"])
        check("E2 padb_core.Dataset reads the fixture parquet: %d rows, 12 serials, limits found, Room only" % exp_rows,
              ds.n_rows == exp_rows and ds.n_serials == 12 and ds.has_limits and ds.is_room_only,
              (ds.n_rows, ds.n_serials, ds.has_limits, ds.temps))
        names = {d["name"]: d["values"] for d in ds.dims}
        check("E3 the Mode condition (values 1, 2) and the run datetime (2 runs) are dimensions of the dataset",
              names.get("Mode") == ["1", "2"] and len(names.get("Test Run Datetime", [])) == 2, names)
    except Exception as exc:  # noqa: BLE001
        check("E2 padb_core.Dataset reads the fixture parquet", False, repr(exc))

    # ================= F. the job loader =================
    cfg, pr = J.load_assess_job(paths["job"])
    check("F1 the fixture assessment job loads with no problems", cfg is not None and not pr, pr)
    check("F2 relative paths resolve against the job's folder",
          Path(cfg["parquet_path"]) == (paths["job"].parent / "assess_fixture.parquet").resolve()
          and Path(cfg["results_dir"]).is_absolute(), cfg.get("parquet_path"))
    check("F3 defaults: 6 units, 0.90 / 0.90, scenarios + decisions files beside the results",
          cfg["min_units_per_slice"] == 6 and cfg["confidence"] == 0.9 and cfg["reliability"] == 0.9
          and Path(cfg["scenarios_file"]).parent == Path(cfg["results_dir"]) and cfg["decisions_file"].endswith("decisions.json"))
    jb = dict(json.loads(paths["job"].read_text()), min_units_per_slice=3, confidence=0.95)
    (work / "fix" / "own_assess_job.json").write_text(json.dumps(jb), encoding="utf-8")
    cfg2, _ = J.load_assess_job(work / "fix" / "own_assess_job.json")
    check("F4 the job's own values beat the defaults", cfg2["min_units_per_slice"] == 3 and cfg2["confidence"] == 0.95)
    # from_job
    plot = {"parquet_path": "assess_fixture.parquet", "x_col": fx.X_COL, "x_unit": "MHz", "y_label": "Spur (dBc)",
            "results_dir": "plot_results", "compare_csv": {"SR": "sr.csv"}, "primary_site": "SR"}
    (work / "fix" / "plot_v2_job.json").write_text(json.dumps(plot), encoding="utf-8")
    (work / "fix" / "inh_assess_job.json").write_text(json.dumps(
        {"analysis": "spec_assessment", "from_job": "plot_v2_job.json", "y_label": "OWN LABEL"}), encoding="utf-8")
    cfg3, pr3 = J.load_assess_job(work / "fix" / "inh_assess_job.json")
    check("F5 from_job inherits the data source, axis and results_dir", cfg3["x_col"] == fx.X_COL and Path(cfg3["parquet_path"]).name == "assess_fixture.parquet"
          and Path(cfg3["results_dir"]).name == "plot_results" and cfg3["primary_site"] == "SR" and not J.is_error(pr3), (cfg3, pr3))
    check("F6 the assess job's own key beats the inherited one (y_label)", cfg3["y_label"] == "OWN LABEL")
    check("F7 inherited relative paths resolve against the FROM job's folder (compare_csv)",
          Path(cfg3["compare_csv"]["SR"]) == (work / "fix" / "sr.csv").resolve(), cfg3["compare_csv"])
    cfg4, pr4 = J.load_assess_job(work / "nope_assess_job.json")
    check("F8 a missing job file -> (None, problem), never raises", cfg4 is None and pr4)
    (work / "fix" / "noanalysis_job.json").write_text(json.dumps({"csv_path": "a.csv"}), encoding="utf-8")
    cfg5, pr5 = J.load_assess_job(work / "fix" / "noanalysis_job.json")
    check("F9 an untagged job is refused as an assessment", J.is_error(pr5) and any("not an assessment job" in p for p in pr5), pr5)
    (work / "fix" / "badsrc_assess_job.json").write_text(json.dumps({"analysis": "spec_assessment", "from_job": "missing_job.json"}), encoding="utf-8")
    cfg6, pr6 = J.load_assess_job(work / "fix" / "badsrc_assess_job.json")
    check("F10 an unreadable from_job is an error, not a crash", J.is_error(pr6), pr6)
    check("F11 an unresolved data source is an error", any("no data source resolved" in p for p in pr6), pr6)
    # scenarios file creation
    created = J.ensure_scenarios(cfg)
    sc_doc, _ = F.load_json(cfg["scenarios_file"], "scenarios")
    check("F12 ensure_scenarios creates the default datasheet scenario once", created and F.validate_scenarios(sc_doc) == [] and "datasheet" in sc_doc["scenarios"])
    Path(cfg["scenarios_file"]).write_text(json.dumps({"scenarios": {"mine": {"spec_hi": 1}}}), encoding="utf-8")
    check("F13 ... and never overwrites an existing file", J.ensure_scenarios(cfg) is False
          and "mine" in json.loads(Path(cfg["scenarios_file"]).read_text())["scenarios"])

    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
