r"""qa_assess_multiresult.py -- v4.0: an assessment of a padbloader file that carries SEVERAL RESULTS of one algorithm
(harmonics: the dBc level plus Carrier Power / Impurity Power in dBm).

The bug this pins (found 2026-12-03 with a synthetic file, before real harmonics data): the combined padbloader parquet puts the
results side by side under a `Result` condition; the assessment treated `Result` as an ordinary slice dimension, so a typed spec
(e.g. -55 dBc) was applied to the dBm stream too and its unit yield read 0%, which would feed false removal recommendations.
Now exactly ONE result is assessed (job key `result`, else the plot job's `result_default`, else the only result that has limits),
the others are named in a note and never touched by `apply`.

Oracles are INDEPENDENT of the combined path: the same data converted with --split-results (one job per result, so one stream per
file) is assessed by the same engine, and the combined assessment must equal it slice for slice, unit for unit, under several
scenarios; the cleaned parquet is compared with the source cell by cell. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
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
        print("  FAIL  %s -- %s" % (desc, str(detail)[:500]))


def main():
    import pyarrow.parquet as pq
    import padb_loader_adapter as ad
    import padb_make_assess_job as MK
    import qa_loader_adapter as Q
    from padb_assess import apply as AP
    from padb_assess import engine as E
    from padb_assess import samplesize  # noqa: F401
    from padb_assess.job import load_assess_job
    from padb_assess.report import build_report

    td = Path(tempfile.mkdtemp(prefix="assess_multi_"))
    src = Q.make_padbloader_parquet(td / "padbloader_20260101_000000.parquet")

    def convert(tag, combine):
        with contextlib.redirect_stdout(io.StringIO()):
            made = ad.convert(str(src), str(td / ("res_" + tag)), str(td / ("jobs_" + tag)), publish_to="", log=lambda *a: None,
                              combine_results=combine)
        return {m["algorithm"]: m["job_path"] for m in made}
    comb = convert("c", True)
    split = convert("s", False)
    DBC, DBM = "Narrow Test (dBc)", "Narrow Test:Carrier Power (dBm)"
    check("M0 the adapter's combined mode gives ONE job for the algorithm (its parquet holds both results) and split mode one job per result",
          set(comb) == {"Narrow Test", "Wide Test"} and set(split) == {"Narrow Test", "Narrow Test:Carrier Power (dBm)", "Wide Test"}, (list(comb), list(split)))
    pj = json.loads(Path(comb["Narrow Test"]).read_text(encoding="utf-8"))
    check("M0b the combined plot job carries result_default (%r), so the assessment inherits the choice" % pj.get("result_default"), pj.get("result_default") == DBC)

    def assess_cfg(job, name, **kw):
        r = MK.make_assess_job(job, name=name, force=True, **kw)
        cfg, probs = load_assess_job(r["path"])
        return cfg, probs

    def frame_of(cfg):
        fr, pr = E.load_frame(cfg)
        return fr, pr

    SCEN = [("stored", {"uncertainty": "stored"}),
            ("spec -55", {"spec_hi": -55.0, "uncertainty": {"mode": "total", "value": 0.0}}),
            ("spec -75 (some fail)", {"spec_hi": -75.0, "uncertainty": {"mode": "total", "value": 0.0}}),
            ("spec -90 (all fail)", {"spec_hi": -90.0, "uncertainty": {"mode": "total", "value": 0.0}})]

    def digest(res):
        return sorted((json.dumps(s["slice"], sort_keys=True), s["collected"]["units"], s["collected"]["unit_yield"], s["collected"]["point_yield"],
                       s["cleaned"]["units"]) for s in res["slices"]), \
            sorted((u["serial"], json.dumps(u["slice"], sort_keys=True), u["passed"], round(u["margin"], 12)) for u in res["units"])

    # ---- the combined dBc assessment == the split dBc assessment, under every scenario (this is the bug)
    cfg_c, p_c = assess_cfg(comb["Narrow Test"], "comb")
    cfg_s, p_s = assess_cfg(split["Narrow Test"], "splitdbc")
    fr_c, pr_c = frame_of(cfg_c)
    fr_s, pr_s = frame_of(cfg_s)
    check("M1 both load with no problem; the combined frame holds ONLY dBc rows (72) and 'Result' is not a slice dimension",
          not [x for x in p_c + pr_c + p_s + pr_s if x.startswith("error")] and len(fr_c.rows) == 72 == len(fr_s.rows) and "Result" not in fr_c.slice_dims
          and fr_c.slice_dims == fr_s.slice_dims, (len(fr_c.rows), fr_c.slice_dims, pr_c))
    check("M1b the notes name the assessed result and the one that is not (%s)" % fr_c.notes[-1:],
          any(("assessed result: %s" % DBC) in n and DBM in n for n in fr_c.notes), fr_c.notes)
    bad = []
    for name, sc in SCEN:
        a = digest(E.evaluate(fr_c, sc, min_units=2))
        b = digest(E.evaluate(fr_s, sc, min_units=2))
        if a != b:
            bad.append(name)
    check("M2 combined == split for 4 scenarios (slices, units, unit and point yield, every unit's margin): the dBm stream no longer leaks in", not bad, bad)
    res_all_fail = E.evaluate(fr_c, SCEN[3][1], min_units=2)
    res_stored = E.evaluate(fr_c, SCEN[0][1], min_units=2)
    check("M2b the scenarios really differ (stored: all pass; -90: all fail; -75: mixed) so M2 is not comparing trivial numbers",
          all(s["collected"]["unit_yield"] == 1.0 for s in res_stored["slices"]) and all(s["collected"]["unit_yield"] == 0.0 for s in res_all_fail["slices"])
          and 0 < sum(1 for u in E.evaluate(fr_c, SCEN[2][1], min_units=2)["units"] if not u["passed"]) < 6)

    # ---- choosing the dBm stream explicitly
    cfg_m, p_m = assess_cfg(comb["Narrow Test"], "combdbm", result=DBM)
    cfg_ms, _ = assess_cfg(split["Narrow Test:Carrier Power (dBm)"], "splitdbm")
    fr_m, pr_m = frame_of(cfg_m)
    fr_ms, pr_ms = frame_of(cfg_ms)
    sc5 = {"spec_hi": 9.0, "uncertainty": {"mode": "total", "value": 0.0}}      # dBm values are ~ 10 +- 0.3
    check("M3 result = the dBm stream: only its 36 rows, equal to the split dBm assessment under a dBm spec, none of the dBc rows",
          len(fr_m.rows) == 36 and digest(E.evaluate(fr_m, sc5, min_units=2)) == digest(E.evaluate(fr_ms, sc5, min_units=2))
          and any(("assessed result: %s" % DBM) in n for n in fr_m.notes) and not pr_m, (len(fr_m.rows), pr_m))
    check("M3b 'result' wins over the plot job's result_default", cfg_m.get("result") == DBM and cfg_m.get("result_default") == DBC)

    # ---- no choice made
    pj2 = dict(pj)
    pj2.pop("result_default", None)
    pjp = td / "nodefault_v2_job.json"
    pjp.write_text(json.dumps(pj2), encoding="utf-8")
    pjp_abs = json.loads(pjp.read_text(encoding="utf-8"))
    pjp_abs["parquet_path"] = str(Path(pj["parquet_path"]).resolve())
    pjp.write_text(json.dumps(pjp_abs), encoding="utf-8")
    cfg_n, _ = assess_cfg(pjp, "nodefault")
    fr_n, pr_n = frame_of(cfg_n)
    check("M4 no result and no result_default, but only ONE result has limits: that one is assessed, and the note says why",
          fr_n is not None and len(fr_n.rows) == 72 and any("only one with limits" in n for n in fr_n.notes), (pr_n, fr_n.notes if fr_n else None))
    # make the dBm stream carry a limit too -> ambiguous
    import pandas as pd
    import pyarrow as pa
    t = pq.read_table(pj["parquet_path"])
    df = t.to_pandas()
    ucol = [c for c in df.columns if "Upper" in c and "Limit" in c]
    gcol = "Group"
    amb = df.copy()
    if ucol:
        mask = amb[gcol].astype(str).str.contains("Carrier Power")
        amb[ucol[0]] = pd.to_numeric(amb[ucol[0]], errors="coerce").astype(float)
        amb.loc[mask, ucol[0]] = 12.0
    amb_path = td / "ambiguous.parquet"
    pq.write_table(pa.Table.from_pandas(amb, preserve_index=False), str(amb_path))
    cfg_a = dict(cfg_n)
    cfg_a.pop("result", None)
    cfg_a.pop("result_default", None)
    cfg_a["parquet_path"] = str(amb_path)
    fr_a, pr_a = E.load_frame(cfg_a)
    check("M5 two results with limits and no choice: an ERROR that names the results and the `result` key; no frame, nothing assessed",
          fr_a is None and any(x.startswith("error") and "result" in x and DBC in x and DBM in x for x in pr_a), pr_a)
    cfg_a["result"] = DBM
    fr_a2, pr_a2 = E.load_frame(cfg_a)
    check("M5b ...and choosing one of them resolves it (the dBm rows, 36)", fr_a2 is not None and len(fr_a2.rows) == 36 and not pr_a2, pr_a2)
    cfg_bad = dict(cfg_c)
    cfg_bad["result"] = "No Such Result"
    fr_b, pr_b = E.load_frame(cfg_bad)
    check("M6 a `result` that is not in the data is an error that lists the results (not a silent empty assessment)",
          fr_b is None and any("not in this data" in x and DBC in x for x in pr_b), pr_b)
    fr_one, pr_one = E.load_frame({**cfg_s, "result_default": "Something Else"})
    check("M6b a file with a single result has no Result condition, so a stale result_default is simply not applicable (still assessed, no error)",
          fr_one is not None and len(fr_one.rows) == 72 and not pr_one, pr_one)

    # ---- the report and apply leave the other results alone
    out = build_report(cfg_c)
    page = Path(out["written"]).read_text(encoding="utf-8")
    check("M7 the report builds; its notes name the assessed and the skipped result; no slice mentions the dBm stream",
          out["written"] and ("assessed result: %s" % DBC) in page and DBM in page and "Result=" not in page.split("ASSESS_META=")[1].split(";\nvar ASSESS_ROWS")[0].split('"slices":')[1].split('"slice_dims"')[0], out["problems"])
    dec_doc = {"decisions": [{"serial": "US100001", "slice": {"Port": "RF1"}, "action": "remove", "reason": "qa", "evidence": {}, "source": "manual",
                              "approved": True, "by": "qa", "when": "2026-12-03"}]}
    Path(cfg_c["decisions_file"]).parent.mkdir(parents=True, exist_ok=True)
    Path(cfg_c["decisions_file"]).write_text(json.dumps(dec_doc), encoding="utf-8")
    res = AP.apply_job(cfg_c)
    src_rows = pq.read_table(AP.source_path(cfg_c)).to_pylist()
    ok_apply = res["problems"] == [] and res["written"]
    cleaned = pq.read_table(res["written"][0]).to_pylist() if ok_apply else []
    dbm_in = [r for r in src_rows if "Carrier Power" in str(r.get("Group", ""))]
    dbm_out = [r for r in cleaned if "Carrier Power" in str(r.get("Group", ""))]
    gone = [r for r in src_rows if r not in cleaned]
    check("M8 apply: every dBm row survives untouched (%d of %d), the removed rows are exactly US100001's dBc RF1 rows (%d)" % (len(dbm_out), len(dbm_in), len(gone)),
          ok_apply and dbm_out == dbm_in and len(dbm_in) == 36 and gone and all(r["Serial Number"] == "US100001" and "Carrier Power" not in str(r["Group"]) and "RF1" in str(r["Group"]) for r in gone),
          (res["problems"], len(gone)))
    check("M8b rows in == rows out + removed; the independent verifier passes",
          ok_apply and res["record"]["rows_in"] == res["record"]["rows_out"] + res["record"]["rows_removed"] == len(src_rows)
          and AP.verify_cleaned(AP.source_path(cfg_c), res["written"][0], json.loads(Path(res["written"][1]).read_text(encoding="utf-8")), cfg_c)["ok"], res["record"] if ok_apply else res)

    # ---- the generator and schema carry the key
    r = MK.make_assess_job(comb["Narrow Test"], name="withres", force=True, result=DBM)
    jc = json.loads(Path(r["path"]).read_text(encoding="utf-8"))
    import padb_jobschema as SCH
    check("M9 the generator writes `result` and the schema accepts it (kind assess, no error)",
          jc.get("result") == DBM and not [i for i in SCH.validate(jc) if i["level"] == "error"] and SCH.SCHEMA["result"]["kind"] == "assess", jc)
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
