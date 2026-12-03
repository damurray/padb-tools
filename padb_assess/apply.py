"""The cleaned dataset (docs/V4_PLAN.md section 4 item 7): drop the approved removals, write a parquet that padb-tools reads
like any other, and prove the result.

    out = apply_job(cfg, out_dir=None, force=False, allow_unmatched=False)     # writes 3 files
    rep = verify_cleaned(source, cleaned, record)                               # independent check, any time later

Outputs, next to the results (or `out_dir`), named after the SOURCE file's stem:
    <stem>_cleaned.parquet            the source rows minus the approved removals; same columns, types, order, row order
    <stem>_cleaned_decisions.json     what was applied + fingerprints (source size / mtime / rows / sha256, output rows / sha256)
    <stem>_cleaned_report.html        static before / after summary (the interactive report is Stage 4)

Rules (each pinned by qa/qa_assess_stage3.py):
  * only decisions with action `remove` AND approved:true are applied; rerun / keep / unapproved never touch the data;
  * a removal is (serial, partial slice) and drops EVERY source row of that unit in the matching slices (scored or not);
    the unit stays in every other slice. Rows with no numeric x / value cannot be assigned to a slice and are KEPT (counted);
  * cells are never rewritten: the output is the source table with rows taken out (Arrow `take`), schema + metadata kept;
  * an approved removal that matches no row (the data changed since it was approved) REFUSES the write unless allowed;
  * existing outputs are never overwritten without `force`; files are written to `.part` names and renamed;
  * the source file is only ever read.
"""
from __future__ import annotations

import datetime
import hashlib
import html
import json
import os
from pathlib import Path

import numpy as np

from . import VERSION
from .engine import evaluate, load_frame
from .formats import approved_removals, load_json, slice_key, validate_decisions
from .recommend import pick_scenario

MAX_LISTED_ROWS = 200_000      # removed row indices are recorded in the json only up to this many


def sha256_file(path, block=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(block), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(path, rows=None):
    p = Path(path)
    st = p.stat()
    out = {"path": str(p), "name": p.name, "size": int(st.st_size), "mtime_ns": int(st.st_mtime_ns), "sha256": sha256_file(p)}
    if rows is not None:
        out["rows"] = int(rows)
    return out


def read_source_table(path):
    """The source as an Arrow table with ALL columns, unchanged. CSV is read with the same settings as the parquet sidecar writer."""
    p = Path(path)
    import pyarrow.csv as pacsv
    import pyarrow.parquet as pq
    if p.suffix.lower() == ".parquet":
        return pq.read_table(str(p))
    return pacsv.read_csv(str(p), parse_options=pacsv.ParseOptions(newlines_in_values=True))


def removal_matches(frame, removals):
    """-> (drop: bool array over frame.rows, per_removal: [count of source rows each removal matches]).
    Same semantics as the engine: a removal names a serial and a PARTIAL slice; an unknown dimension matches nothing."""
    from .engine import _slice_column
    rows = frame.rows
    drop = np.zeros(len(rows), dtype=bool)
    per = []
    cols = {d: _slice_column(frame, d).astype(str).to_numpy() for d in frame.slice_dims}
    ser = rows["serial"].astype(str).to_numpy()
    for serial, rsl in removals:
        m = ser == str(serial)
        for k, v in (rsl or {}).items():
            if k not in cols:
                m = np.zeros(len(rows), dtype=bool)
                break
            m &= cols[k] == str(v)
        per.append(int(m.sum()))
        drop |= m
    return drop, per


def source_path(cfg):
    return cfg.get("parquet_path") or cfg.get("csv_path")


def _write_atomic(path, writer):
    p = Path(path)
    part = p.with_name(p.name + ".part")
    try:
        writer(part)
        os.replace(part, p)
    finally:
        if part.exists():
            part.unlink()


def apply_job(cfg, out_dir=None, force=False, allow_unmatched=False, write=True):
    """-> {"problems": [...], "written": [paths], "record": {...}|None, "message": str}. Never raises on data problems."""
    res = {"problems": [], "written": [], "record": None, "message": ""}
    src = source_path(cfg)
    frame, pr = load_frame(cfg)
    res["problems"] += pr
    if frame is None:
        return res
    ddoc, errs = load_json(cfg["decisions_file"], "decisions")
    if errs:
        res["problems"] += ["error: " + e for e in errs]
        return res
    bad = validate_decisions(ddoc)
    if bad:
        res["problems"] += ["error: decisions file is invalid: " + b for b in bad]
        return res
    removals = approved_removals(ddoc)
    if not removals:
        res["message"] = "no approved removals in %s: nothing to apply, nothing written" % cfg["decisions_file"]
        return res
    table = read_source_table(src)
    import padb_plots
    n_loader = len(padb_plots._read_table(src, dtype=str, usecols=[table.schema.names[0]]))
    if n_loader != table.num_rows:
        res["problems"].append("error: the loader sees %d rows but the file holds %d: row numbers would not line up, nothing written" % (n_loader, table.num_rows))
        return res
    drop, per = removal_matches(frame, removals)
    unmatched = [{"serial": s, "slice": sl} for (s, sl), n in zip(removals, per) if n == 0]
    if unmatched and not allow_unmatched:
        res["problems"].append("error: %d approved removal(s) match no row (the data changed since they were approved?): %s -- nothing written (allow_unmatched to override)"
                               % (len(unmatched), "; ".join("%s %s" % (u["serial"], slice_key(u["slice"])) for u in unmatched[:5])))
        return res
    drop_src = np.unique(frame.rows["src"].to_numpy()[drop]).astype(np.int64)
    keep = np.ones(table.num_rows, dtype=bool)
    keep[drop_src] = False
    import pyarrow as pa
    import pyarrow.parquet as pq
    out_tbl = table.take(pa.array(np.flatnonzero(keep), type=pa.int64()))
    unassignable = int(table.num_rows - len(frame.rows))
    dest = Path(out_dir) if out_dir else Path(cfg["results_dir"])
    stem = Path(src).stem
    f_pq, f_js, f_html = dest / (stem + "_cleaned.parquet"), dest / (stem + "_cleaned_decisions.json"), dest / (stem + "_cleaned_report.html")
    exist = [str(f) for f in (f_pq, f_js, f_html) if f.exists()]
    if exist and not force:
        res["problems"].append("error: %s already exist(s): nothing written (force to overwrite)" % ", ".join(Path(e).name for e in exist))
        return res
    applied = [dict(d, rows_removed=n) for d, n in zip([d for d in ddoc["decisions"] if d.get("action") == "remove" and d.get("approved") is True], per)]
    record = {"format": 1, "tool": "padb_assess " + VERSION, "created": datetime.datetime.now().isoformat(timespec="seconds"),
              "scenario": pick_scenario(load_json(cfg["scenarios_file"], "scenarios")[0])[0] if Path(cfg["scenarios_file"]).exists() else None,
              "source": fingerprint(src, table.num_rows), "rows_in": int(table.num_rows), "rows_removed": int(len(drop_src)),
              "rows_out": int(out_tbl.num_rows), "rows_unassignable_kept": unassignable, "applied": applied, "unmatched": unmatched}
    if len(drop_src) <= MAX_LISTED_ROWS:
        record["removed_rows"] = [int(i) for i in drop_src]
    res["record"] = record
    if not write:
        res["message"] = "dry run: %d of %d rows would be removed by %d approved decision(s)" % (len(drop_src), table.num_rows, len(removals))
        return res
    dest.mkdir(parents=True, exist_ok=True)
    _write_atomic(f_pq, lambda p: pq.write_table(out_tbl, str(p), compression="zstd", compression_level=9))
    record["output"] = fingerprint(f_pq, out_tbl.num_rows)
    _write_atomic(f_js, lambda p: Path(p).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8"))
    sdoc = load_json(cfg["scenarios_file"], "scenarios")[0] if Path(cfg["scenarios_file"]).exists() else None
    _write_atomic(f_html, lambda p: Path(p).write_text(_report_html(cfg, frame, sdoc, removals, record), encoding="utf-8"))
    res["written"] = [str(f_pq), str(f_js), str(f_html)]
    res["message"] = "%d of %d rows removed by %d approved decision(s) -> %s" % (len(drop_src), table.num_rows, len(removals), f_pq)
    return res


def _pct(v):
    return "n/a" if v is None or v != v else "%.1f%%" % (100 * v)


def _report_html(cfg, frame, sdoc, removals, record):
    name, scen = pick_scenario(sdoc)
    ev = evaluate(frame, scen or {"uncertainty": "stored"}, removed=removals, min_units=int(cfg.get("min_units_per_slice", 6)),
                  confidence=float(cfg.get("confidence", 0.90)))
    e = html.escape
    rows = []
    for s in ev["slices"]:
        c, k = s["collected"], s["cleaned"]
        d = (k["unit_yield"] - c["unit_yield"]) if s["n_removed"] and k["units"] else None
        rows.append("<tr class='%s'><td>%s</td><td>%d</td><td>%d</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            "inc" if s["inconclusive"] else "", e(", ".join("%s=%s" % kv for kv in s["slice"].items())), c["units"], k["units"],
            _pct(c["unit_yield"]), _pct(k["unit_yield"]), ("%+.1f pts" % (100 * d)) if d is not None else "-",
            e(s["reason"]) if s["inconclusive"] else ("%d removed" % s["n_removed"] if s["n_removed"] else "")))
    dec = "".join("<tr><td>%s</td><td>%s</td><td>%d</td><td>%s</td><td>%s</td></tr>" % (
        e(d["serial"]), e(", ".join("%s=%s" % kv for kv in (d.get("slice") or {}).items()) or "(every slice)"), d["rows_removed"], e(d.get("reason", "")),
        e(("%s %s" % (d.get("by", ""), d.get("when", ""))).strip())) for d in record["applied"])
    src, out = record["source"], record.get("output", {})
    return """<!doctype html><html><head><meta charset="utf-8"><title>Cleaned dataset report</title>
<style>body{font:14px system-ui,sans-serif;margin:24px;max-width:1100px}table{border-collapse:collapse;margin:8px 0}td,th{border:1px solid #bbb;padding:4px 8px;text-align:left}
th{background:#eee}tr.inc td{color:#888;background:#f6f6f6}code{font-size:12px}.note{background:#fff7e0;border:1px solid #e0c060;padding:8px;margin:10px 0}</style></head><body>
<h1>Cleaned dataset</h1>
<p>Source <code>%s</code>: %d rows. Cleaned: %d rows (%d removed by %d approved decision(s); %d row(s) with no numeric x/value could not be assigned to a slice and were kept).</p>
<div class="note">Removals shrink n: every yield below rests on the unit count shown beside it. Scenario: <b>%s</b> (%s).</div>
<h2>Yield per slice, as collected and cleaned</h2>
<table><tr><th>slice</th><th>units collected</th><th>units cleaned</th><th>unit yield collected</th><th>unit yield cleaned</th><th>change</th><th>note</th></tr>%s</table>
<h2>Approved removals applied</h2>
<table><tr><th>serial</th><th>slice</th><th>rows removed</th><th>reason</th><th>approved by</th></tr>%s</table>
<h2>Provenance</h2>
<table><tr><th></th><th>sha256</th><th>size</th><th>rows</th></tr><tr><td>source</td><td><code>%s</code></td><td>%d</td><td>%d</td></tr>
<tr><td>cleaned</td><td><code>%s</code></td><td>%s</td><td>%s</td></tr></table>
<p>Created %s by %s. Re-check at any time: <code>py padb_assess_apply.py &lt;job&gt; --verify</code>.</p></body></html>""" % (
        e(src["name"]), record["rows_in"], record["rows_out"], record["rows_removed"], len(removals), record["rows_unassignable_kept"],
        e(str(name)), e(ev["basis"]), "".join(rows), dec, src["sha256"], src["size"], src["rows"], out.get("sha256", ""), out.get("size", ""),
        out.get("rows", ""), e(record["created"]), e(record["tool"]))


# ---- verification --------------------------------------------------------------------------------------
def _row_hashes(table):
    import pandas as pd
    df = table.to_pandas()
    for c in df.columns:
        if df[c].dtype == object:
            df[c] = df[c].map(lambda v: "\x00NULL" if v is None else str(v))
    return pd.util.hash_pandas_object(df, index=False).to_numpy()


def verify_cleaned(source, cleaned, record, cfg=None):
    """Independent re-check of a cleaned parquet against its source and its record. -> {"ok": bool, "checks": [(name, bool, detail)], "removed_rows": [...]}.
    The removed rows are found by walking the two tables in step (the output must be the source with rows taken out, order kept), NOT by
    re-running the mask; the mask is then recomputed only to confirm every removed row is justified and every justified row is gone."""
    checks = []

    def chk(name, ok, detail=""):
        checks.append((name, bool(ok), str(detail)[:300]))
        return bool(ok)

    import pyarrow.parquet as pq
    rec_src = record.get("source", {})
    chk("source fingerprint unchanged (size + sha256)", Path(source).exists() and Path(source).stat().st_size == rec_src.get("size")
        and sha256_file(source) == rec_src.get("sha256"), "the source file differs from the one the cleaned data was made from")
    out_rec = record.get("output", {})
    chk("cleaned file fingerprint matches the record", Path(cleaned).exists() and sha256_file(cleaned) == out_rec.get("sha256"))
    s_tbl, c_tbl = read_source_table(source), pq.read_table(str(cleaned))
    chk("rows: in == out + removed", s_tbl.num_rows == c_tbl.num_rows + int(record.get("rows_removed", -1)),
        "%d != %d + %s" % (s_tbl.num_rows, c_tbl.num_rows, record.get("rows_removed")))
    chk("schema (names, types, order) identical", s_tbl.schema.names == c_tbl.schema.names and s_tbl.schema.types == c_tbl.schema.types)
    removed = []
    ok_walk = False
    if s_tbl.schema.names == c_tbl.schema.names and s_tbl.num_rows >= c_tbl.num_rows:
        try:
            hs, hc = _row_hashes(s_tbl).tolist(), _row_hashes(c_tbl).tolist()
            j, ok_walk = 0, True
            for i, h in enumerate(hs):
                if j < len(hc) and hc[j] == h:
                    j += 1
                else:
                    removed.append(i)
            ok_walk = j == len(hc)
        except Exception as exc:
            chk("rows walked in step", False, exc)
    chk("output is the source with rows taken out (order kept, no cell changed)", ok_walk and len(removed) == s_tbl.num_rows - c_tbl.num_rows
        and s_tbl.take(__import__("pyarrow").array([i for i in range(s_tbl.num_rows) if i not in set(removed)], type="int64")).equals(c_tbl)
        if ok_walk else False)
    if cfg is not None:
        frame, _ = load_frame(cfg)
        if frame is not None:
            applied = [(d["serial"], dict(d.get("slice") or {})) for d in record.get("applied", [])]
            drop, _per = removal_matches(frame, applied)
            want = set(np.unique(frame.rows["src"].to_numpy()[drop]).astype(int).tolist())
            got = set(removed)
            chk("every removed row matches an applied decision", got <= want, sorted(got - want)[:5])
            chk("every row an applied decision names is gone", want <= got, sorted(want - got)[:5])
    return {"ok": all(c[1] for c in checks), "checks": checks, "removed_rows": removed}
