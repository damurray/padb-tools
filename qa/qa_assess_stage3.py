r"""qa_assess_stage3.py -- v4.0 stage 3: the cleaned dataset (apply approved removals, write parquet, verify) -- docs/V4_PLAN.md 4.7.

Independent oracle: the expected cleaned table is derived from the SOURCE file's own cells with plain python (pyarrow only to
read cells; band edges and the Mode key read straight from the row; no pandas, no padb loader / engine / mask code) and the
cleaned parquet is compared with it row for row, in order. The verifier's teeth: each kind of tampering is applied to a copy
whose recorded hash is repaired, so ONLY the content checks can catch it.

Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import copy
import json
import subprocess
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
        print("  FAIL  %s -- %s" % (desc, str(detail)[:300]))


EDGES = [("Low", 100.0, 300.0), ("Mid", 300.0, 600.0), ("High", 600.0, 1000.0), ("Top", 1000.0, 1200.0)]


def band_of(x):
    for i, (n, lo, hi) in enumerate(EDGES):
        if lo <= x < hi or (i == len(EDGES) - 1 and x == hi):
            return n


def expected_rows(source_rows, removals):
    """source_rows: list of dicts (cells as stored). removals: [(serial, {"Band":..,"Mode":..})]. -> rows kept, in order."""
    keep = []
    for r in source_rows:
        b = band_of(float(r["Frequency (MHz)"]))
        m = r["Group"].split("Mode:")[1].split()[0]
        gone = any(r["Serial Number"] == s and all({"Band": b, "Mode": m}[k] == v for k, v in sl.items()) for s, sl in removals)
        if not gone:
            keep.append(r)
    return keep


def dec(serial, sl, action="remove", approved=True, source="recommended"):
    return {"serial": serial, "slice": sl, "action": action, "reason": "test", "evidence": {}, "source": source,
            "approved": approved, "by": "dm" if approved else "", "when": "2026-12-02" if approved else ""}


def main():
    import pyarrow as pa
    import pyarrow.parquet as pq
    import assess_fixtures as A
    from padb_assess import apply as AP
    from padb_assess import engine as E
    from padb_assess import recommend as R
    from padb_assess.job import load_assess_job

    root = Path(tempfile.mkdtemp(prefix="assess3_"))
    counter = [0]

    def fresh(decisions, csv_source=False, with_unc=False):
        counter[0] += 1
        d = root / ("case%d" % counter[0])
        paths = A.write_all(d, with_unc=with_unc)
        cfg, pr = load_assess_job(paths["job"])
        if csv_source:
            cfg["csv_path"] = str(paths["csv"])
            cfg.pop("parquet_path")
        Path(cfg["decisions_file"]).parent.mkdir(parents=True, exist_ok=True)
        Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": decisions}, indent=2), encoding="utf-8")
        return cfg, paths

    def cleaned_of(res):
        return pq.read_table(res["written"][0])

    # ---- S1 exact rows against the source-cell oracle
    cfg, paths = fresh([dec("US004", {"Band": "High"})])
    src_rows = pq.read_table(str(paths["parquet"])).to_pylist()
    res = AP.apply_job(cfg)
    check("S1 apply succeeds and writes 3 files", res["problems"] == [] and len(res["written"]) == 3 and all(Path(p).exists() for p in res["written"]), res["problems"])
    out_rows = cleaned_of(res).to_pylist()
    want = expected_rows(src_rows, [("US004", {"Band": "High"})])
    check("S2 the cleaned table == the source minus US004's High rows, cell for cell AND in the source's row order (oracle from the raw cells)", out_rows == want,
          (len(out_rows), len(want)))
    removed_n = sum(1 for r in src_rows if r["Serial Number"] == "US004" and 600.0 <= float(r["Frequency (MHz)"]) < 1000.0)
    check("S3 removed-row count == by construction: 13 freqs x 2 modes x 2 runs = 52, and rows in = out + removed",
          removed_n == 52 and res["record"]["rows_removed"] == 52 and res["record"]["rows_in"] == res["record"]["rows_out"] + 52 == len(src_rows), res["record"]["rows_removed"])
    low = [r for r in out_rows if r["Serial Number"] == "US004" and band_of(float(r["Frequency (MHz)"])) != "High"]
    check("S4 the unit stays in every OTHER band, untouched (7+10 freqs x 2 modes x 2 runs and Top absent)",
          len(low) == (7 + 10) * 4, len(low))
    # ---- S5.. shapes of removal
    for desc, rm in (("a Mode-only removal hits that mode in every band the unit is in", [("US005", {"Mode": "2"})]),
                     ("an empty slice removes the whole unit", [("US003", {})]),
                     ("two removals, one of them a duplicate cover of the same rows, remove the union once", [("US004", {"Band": "High"}), ("US004", {"Band": "High", "Mode": "1"}), ("US006", {"Band": "Low", "Mode": "2"})])):
        cfg2, p2 = fresh([dec(s, sl) for s, sl in rm])
        r2 = AP.apply_job(cfg2)
        rows2 = pq.read_table(str(p2["parquet"])).to_pylist()
        check("S5 " + desc + " (== oracle; record's rows_removed == rows actually gone)", r2["problems"] == [] and cleaned_of(r2).to_pylist() == expected_rows(rows2, rm)
              and r2["record"]["rows_removed"] == len(rows2) - cleaned_of(r2).num_rows, r2["problems"])
    # ---- S6 what is NOT applied
    cfg3, p3 = fresh([dec("US004", {"Band": "High"}, approved=False), dec("US003", {}, action="rerun"), dec("US005", {}, action="keep"),
                      dec("US001", {"Band": "Low"}, action="rerun")])
    r3 = AP.apply_job(cfg3)
    check("S6 unapproved removals, re-run and keep decisions never touch the data: nothing applied, nothing written",
          r3["written"] == [] and "no approved removals" in r3["message"] and not list(Path(cfg3["results_dir"]).glob("*_cleaned*")), r3)
    cfg3b, _ = fresh([dec("US004", {"Band": "High"}), dec("US003", {}, action="rerun", approved=True), dec("US005", {}, action="keep", approved=True)])
    r3b = AP.apply_job(cfg3b)
    check("S7 only `remove`+approved rows are applied (an approved re-run / keep alongside it changes nothing)", r3b["record"]["rows_removed"] == 52 and len(r3b["record"]["applied"]) == 1)
    # ---- S8 schema, metadata, source untouched
    src_tbl = pq.read_table(str(paths["parquet"]))
    out_tbl = cleaned_of(res)
    check("S8 columns, types and order are identical to the source", out_tbl.schema.names == src_tbl.schema.names and out_tbl.schema.types == src_tbl.schema.types)
    import hashlib
    check("S9 the source file is untouched by apply (hash before == after)",
          hashlib.sha256(Path(paths["parquet"]).read_bytes()).hexdigest() == res["record"]["source"]["sha256"])
    check("S10 the output is zstd parquet (same family of writer as the sidecar)",
          pq.ParquetFile(res["written"][0]).metadata.row_group(0).column(0).compression == "ZSTD")
    # ---- S11 provenance record
    rec = json.loads(Path(res["written"][1]).read_text())
    check("S11 record: source sha256 / size / rows, output sha256 / rows, applied decisions with rows removed, all independently correct",
          rec["source"]["sha256"] == hashlib.sha256(Path(paths["parquet"]).read_bytes()).hexdigest()
          and rec["source"]["size"] == Path(paths["parquet"]).stat().st_size and rec["source"]["rows"] == len(src_rows)
          and rec["output"]["sha256"] == hashlib.sha256(Path(res["written"][0]).read_bytes()).hexdigest() and rec["output"]["rows"] == out_tbl.num_rows
          and [(d["serial"], d["slice"], d["rows_removed"]) for d in rec["applied"]] == [("US004", {"Band": "High"}, 52)], rec["applied"])
    check("S12 the record lists the removed source rows (indices) and they are exactly the dropped ones",
          rec["removed_rows"] == [i for i, r in enumerate(src_rows) if r["Serial Number"] == "US004" and 600.0 <= float(r["Frequency (MHz)"]) < 1000.0])
    html = Path(res["written"][2]).read_text(encoding="utf-8")
    check("S13 the static report shows the applied decision, the source hash, and before/after yield for the High slices (8/12 -> 8/11 = 66.7% -> 72.7%)",
          "US004" in html and rec["source"]["sha256"] in html and "66.7%" in html and "72.7%" in html and "removals shrink n" in html.lower(), html[:200])
    # ---- S14 overwrite rules and atomicity
    r_again = AP.apply_job(cfg)
    check("S14 re-running refuses to overwrite existing outputs", r_again["written"] == [] and any("already exist" in p for p in r_again["problems"]), r_again["problems"])
    r_force = AP.apply_job(cfg, force=True)
    check("S15 force overwrites, and no .part file is left behind", r_force["problems"] == [] and not list(Path(cfg["results_dir"]).glob("*.part")))
    # ---- S16 unmatched approved removal
    cfg_u, _ = fresh([dec("US004", {"Band": "High"}), dec("US004", {"Band": "Top"}), dec("US999", {})])
    r_u = AP.apply_job(cfg_u)
    check("S16 an approved removal that matches no row (US004 was never in Top; US999 does not exist) REFUSES the write and names it",
          r_u["written"] == [] and any("match no row" in p and "US999" in p for p in r_u["problems"]) and not list(Path(cfg_u["results_dir"]).glob("*_cleaned*")), r_u["problems"])
    r_u2 = AP.apply_job(cfg_u, allow_unmatched=True)
    check("S17 ... unless allowed: the matching removal is applied, the others are listed as unmatched",
          r_u2["problems"] == [] and r_u2["record"]["rows_removed"] == 52 and len(r_u2["record"]["unmatched"]) == 2, r_u2["problems"])
    cfg_n, _ = fresh([dec("US004", {"Nope": "x"})])
    r_n = AP.apply_job(cfg_n)
    check("S17b a removal naming a dimension the data does not have matches nothing: refused, NOT widened to the whole unit",
          r_n["written"] == [] and any("match no row" in p for p in r_n["problems"]), r_n["problems"])
    import padb_plots
    cfg_m, _ = fresh([dec("US004", {"Band": "High"})])
    real_read = padb_plots._read_table
    padb_plots._read_table = lambda path, dtype=None, **kw: real_read(path, dtype=dtype, **kw).iloc[:-3]
    try:
        r_m = AP.apply_job(cfg_m)
    finally:
        padb_plots._read_table = real_read
    check("S17c the loader and the file disagreeing on the row count (row numbers would not line up) refuses the write",
          r_m["written"] == [] and any("would not line up" in p for p in r_m["problems"]), r_m["problems"])
    # ---- S18 dry run
    cfg_d, _ = fresh([dec("US004", {"Band": "High"})])
    r_d = AP.apply_job(cfg_d, write=False)
    check("S18 dry run reports the count and writes nothing", "52 of" in r_d["message"] and not list(Path(cfg_d["results_dir"]).glob("*_cleaned*")), r_d["message"])
    # ---- S19 CSV source -> parquet
    cfg_c, p_c = fresh([dec("US004", {"Band": "High"})], csv_source=True)
    r_c = AP.apply_job(cfg_c)
    import csv as _csv
    with open(p_c["csv"], encoding="utf-8", newline="") as fh:
        csv_rows = list(_csv.DictReader(fh))
    want_c = expected_rows(csv_rows, [("US004", {"Band": "High"})])
    got_c = cleaned_of(r_c).to_pylist()
    same = len(got_c) == len(want_c) and all(str(g["Serial Number"]) == w["Serial Number"] and float(g["Frequency (MHz)"]) == float(w["Frequency (MHz)"])
                                              and float(g["Spur (dBc)"]) == float(w["Spur (dBc)"]) and g["Group"] == w["Group"] for g, w in zip(got_c, want_c))
    check("S19 a CSV source gives a parquet whose rows equal the CSV rows minus the removal (oracle from the csv module)", r_c["problems"] == [] and same, (r_c["problems"], len(got_c), len(want_c)))
    # ---- S20 rows the loader cannot assign
    cfg_j, p_j = fresh([dec("US004", {"Band": "High"})])
    import pandas as pd
    df = pq.read_table(str(p_j["parquet"])).to_pandas()
    junk = df[(df["Serial Number"] == "US004") & (df["Frequency (MHz)"].astype(float) > 600)].iloc[[0]].copy()
    junk["Spur (dBc)"] = ""
    df2 = pd.concat([df, junk], ignore_index=True)
    df2.to_parquet(p_j["parquet"], index=False)
    r_j = AP.apply_job(cfg_j)
    check("S20 a US004 High row with NO numeric value cannot be assigned to a slice: it is KEPT and counted (rows_unassignable_kept = 1), the 52 others go",
          r_j["problems"] == [] and r_j["record"]["rows_removed"] == 52 and r_j["record"]["rows_unassignable_kept"] == 1
          and sum(1 for r in cleaned_of(r_j).to_pylist() if r["Serial Number"] == "US004" and r["Spur (dBc)"] == "") == 1, (r_j["problems"], r_j.get("record", {}).get("rows_removed")))
    # ---- S21.. verification passes, then has teeth
    rep = AP.verify_cleaned(AP.source_path(cfg), res["written"][0], rec, cfg)
    check("S21 verify_cleaned passes on a good output (all checks listed)", rep["ok"] and len(rep["checks"]) >= 7, [c for c in rep["checks"] if not c[1]])
    check("S22 the verifier finds the removed rows by walking the tables, and they equal the record's", rep["removed_rows"] == rec["removed_rows"])

    def tampered(mod, name):
        """Write a modified copy of the cleaned parquet with its recorded hash REPAIRED, so only content checks can catch it."""
        t = pq.read_table(res["written"][0])
        t2 = mod(t)
        p = root / ("tamper_%s.parquet" % name)
        pq.write_table(t2, str(p), compression="zstd")
        r2 = copy.deepcopy(rec)
        r2["output"]["sha256"] = AP.sha256_file(p)
        return AP.verify_cleaned(AP.source_path(cfg), p, r2, cfg)
    drop_one = lambda t: t.take(pa.array([i for i in range(t.num_rows) if i != 5], type=pa.int64()))
    r = tampered(drop_one, "dropone")
    check("S23 TEETH: one extra row missing is caught (rows, walk and justification checks)", not r["ok"] and any(not c[1] for c in r["checks"] if "removed row" in c[0] or "rows:" in c[0] or "taken out" in c[0]), r["checks"])

    def edit_cell(t):
        col = t.column("Spur (dBc)").to_pylist()
        col[3] = "-1.0" if col[3] != "-1.0" else "-2.0"
        return t.set_column(t.schema.get_field_index("Spur (dBc)"), "Spur (dBc)", pa.array(col))
    r = tampered(edit_cell, "cell")
    check("S24 TEETH: one changed cell is caught (the output is no longer the source with rows taken out)", not r["ok"], r["checks"])

    def swap(t):
        idx = list(range(t.num_rows))
        idx[10], idx[11] = idx[11], idx[10]
        return t.take(pa.array(idx, type=pa.int64()))
    r = tampered(swap, "swap")
    check("S25 TEETH: two rows swapped (order changed) is caught", not r["ok"], r["checks"])
    keep_removed = lambda t: pa.concat_tables([t, src_tbl.take(pa.array([i for i, x in enumerate(src_rows) if x["Serial Number"] == "US004" and 600 <= float(x["Frequency (MHz)"]) < 1000][:1], type=pa.int64()))])
    r = tampered(keep_removed, "append")
    check("S26 TEETH: a removed row put back (appended) is caught", not r["ok"], r["checks"])
    r = tampered(lambda t: t.take(pa.array(list(range(t.num_rows - 1)), type=pa.int64())), "droplast")
    check("S25b TEETH: the LAST output row missing (looks like one more removal to a walk) is caught", not r["ok"], r["checks"])
    r = tampered(lambda t: t.set_column(t.schema.get_field_index("Frequency (MHz)"), "Frequency (MHz)", pa.array([float(v) for v in t.column("Frequency (MHz)").to_pylist()])), "type")
    check("S25c TEETH: the same numbers stored under a different column TYPE (string -> float) is caught", not r["ok"], r["checks"])
    rec_sha = copy.deepcopy(rec)
    rec_sha["source"]["sha256"] = "0" * 64
    r = AP.verify_cleaned(AP.source_path(cfg), res["written"][0], rec_sha, cfg)
    check("S25d TEETH: a record whose source hash is not the file's is caught even though size and rows agree", not r["ok"] and not r["checks"][0][1], r["checks"][0])
    # a removal the record claims but that was not actually made: record says more than the data shows
    rec_lie = copy.deepcopy(rec)
    rec_lie["applied"].append({"serial": "US003", "slice": {"Band": "Low"}, "action": "remove", "approved": True, "by": "x", "rows_removed": 28})
    rl = AP.verify_cleaned(AP.source_path(cfg), res["written"][0], rec_lie, cfg)
    check("S27 TEETH: a decision recorded as applied whose rows are still present is caught (every row a decision names must be gone)", not rl["ok"] and any("is gone" in c[0] and not c[1] for c in rl["checks"]), rl["checks"])
    # unjustified removal: remove an extra unit's rows from the data but not from the record
    cfg_x, p_x = fresh([dec("US004", {"Band": "High"}), dec("US003", {"Band": "Low"})])
    r_x = AP.apply_job(cfg_x)
    rec_x = copy.deepcopy(r_x["record"])
    rec_x["applied"] = [d for d in rec_x["applied"] if d["serial"] == "US004"]
    rx = AP.verify_cleaned(AP.source_path(cfg_x), r_x["written"][0], json.loads(Path(r_x["written"][1]).read_text()) | {"applied": rec_x["applied"]}, cfg_x)
    check("S28 TEETH: rows removed that no recorded decision justifies are caught (every removed row matches an applied decision)", not rx["ok"] and any("matches an applied" in c[0] and not c[1] for c in rx["checks"]), rx["checks"])
    # source changed after the fact
    cfg_s, p_s = fresh([dec("US004", {"Band": "High"})])
    r_s = AP.apply_job(cfg_s)
    df_s = pq.read_table(str(p_s["parquet"])).to_pandas()
    df_s.loc[0, "Spur (dBc)"] = "-99.0"
    df_s.to_parquet(p_s["parquet"], index=False)
    rs = AP.verify_cleaned(AP.source_path(cfg_s), r_s["written"][0], json.loads(Path(r_s["written"][1]).read_text()), cfg_s)
    check("S29 TEETH: the source file changing after the cleaned data was made is caught (fingerprint)", not rs["ok"] and not rs["checks"][0][1], rs["checks"][0])

    # ---- S30 re-analysis of the cleaned file == the engine's cleaned numbers
    frame0, _ = E.load_frame(cfg)
    ev_clean = E.evaluate(frame0, {"uncertainty": "stored"}, removed=[("US004", {"Band": "High"})], min_units=A.MIN_UNITS)
    cfg_re = dict(cfg)
    cfg_re["parquet_path"] = res["written"][0]
    frame1, pr1 = E.load_frame(cfg_re)
    ev_re = E.evaluate(frame1, {"uncertainty": "stored"}, min_units=A.MIN_UNITS)
    same_slices = [(s["key"], s["cleaned"]) for s in ev_clean["slices"]] == [(s["key"], s["collected"]) for s in ev_re["slices"]]
    check("S30 re-analysing the cleaned parquet gives exactly the engine's CLEANED numbers for every slice (units, failing units, points, yield, CI)", same_slices and pr1 == [], (pr1))
    # ---- S31 end to end: recommend -> approve -> apply -> verify
    cfg_e, p_e = fresh([])
    Path(cfg_e["decisions_file"]).unlink()
    R.recommend_job(cfg_e)
    doc = json.loads(Path(cfg_e["decisions_file"]).read_text())
    for d in doc["decisions"]:
        if d["action"] == "remove":
            d["approved"], d["by"], d["when"] = True, "dm", "2026-12-02"
    Path(cfg_e["decisions_file"]).write_text(json.dumps(doc), encoding="utf-8")
    r_e = AP.apply_job(cfg_e)
    rep_e = AP.verify_cleaned(AP.source_path(cfg_e), r_e["written"][0], json.loads(Path(r_e["written"][1]).read_text()), cfg_e)
    src_e = pq.read_table(str(p_e["parquet"])).to_pylist()
    rm_e = [(d["serial"], d["slice"]) for d in doc["decisions"] if d["action"] == "remove"]
    check("S31 end to end on the fixture (recommend -> approve every remove -> apply -> verify): 232 rows go, == oracle, verifier passes",
          r_e["record"]["rows_removed"] == 232 and cleaned_of(r_e).to_pylist() == expected_rows(src_e, rm_e) and rep_e["ok"], (r_e["problems"], r_e["record"]["rows_removed"]))
    # ---- S32 cleaned data analysed through the real v2 pipeline (and the control: the source shows the unit, the cleaned file does not)
    def build(parquet, name):
        d = root / ("v2_" + name)
        d.mkdir()
        job = d / "job.json"
        job.write_text(json.dumps({"parquet_path": str(parquet), "x_col": A.X_COL, "x_label": A.X_COL, "x_unit": "MHz", "views": ["scatter"], "results_dir": str(d / "out"),
                                   "publish_to": "", "auto_bands": False, "tiering": False, "export_parquet": False}), encoding="utf-8")
        p = subprocess.run([sys.executable, str(HERE / "padb_v2.py"), str(job), "--no-publish"], capture_output=True, text=True, cwd=str(HERE), timeout=600)
        pages = list((d / "out").glob("*scatter*.html")) + list((d / "out").glob("**/*scatter*.html"))
        return p.returncode, (pages[0].read_text(encoding="utf-8", errors="replace") if pages else ""), p.stdout[-300:] + p.stderr[-300:]
    cfg_v, p_v = fresh([dec("US003", {})])
    r_v = AP.apply_job(cfg_v)
    rc0, page0, log0 = build(p_v["parquet"], "source")
    rc1, page1, log1 = build(r_v["written"][0], "cleaned")
    check("S32 through the real padb_v2 pipeline: the source's scatter page shows US003 and the cleaned file's does not (US004 still there)",
          rc0 == 0 and rc1 == 0 and "US003" in page0 and "US003" not in page1 and "US004" in page1, (rc0, rc1, "US003" in page0, "US003" in page1, log0, log1))
    # ---- S33 CLI
    cfg_cli, p_cli = fresh([dec("US004", {"Band": "High"})])

    def cli(*a):
        pr = subprocess.run([sys.executable, str(HERE / "padb_assess_apply.py"), str(p_cli["job"])] + list(a), capture_output=True, text=True, cwd=str(HERE))
        return pr.returncode, pr.stdout + pr.stderr
    c1 = cli("--dry-run")
    c2 = cli()
    c3 = cli()
    c4 = cli("--verify")
    pq_path = Path(cfg_cli["results_dir"]) / "assess_fixture_cleaned.parquet"
    t = pq.read_table(str(pq_path))
    pq.write_table(t.take(pa.array(list(range(t.num_rows - 1)), type=pa.int64())), str(pq_path))
    c5 = cli("--verify")
    check("S33 CLI: dry-run 0 (writes nothing), apply 0, repeat 2 (refused), --verify 0 and VERIFIED, --verify on a damaged file 1",
          (c1[0], c2[0], c3[0], c4[0], c5[0]) == (0, 0, 2, 0, 1) and "VERIFIED" in c4[1] and "VERIFICATION FAILED" in c5[1], (c1, c2[0], c3[0], c4, c5[0]))

    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
