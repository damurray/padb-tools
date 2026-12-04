"""Test-point reduction on CLEANED data (docs/V4_PLAN.md section 7, item 5): hand the cleaned parquet of an assessment to
`padb_testpoint_reduce.py` so the test plan is trimmed on clean data, not on data contaminated by the units the assessment removed.

    res = reduce_cleaned(cfg, extra_args=(), out_dir=None, allow_stale=False)
    -> {"problems": [...], "argv": [...], "cleaned": path|None, "written": [paths], "provenance": path|None}

Zero new maths: this only checks that the cleaned parquet is the one the CURRENT approvals produced and unmodified, then runs the existing
report-only tool on it in its own process. Refused (error, nothing run) when: no cleaned parquet / record beside the results (apply has not
run, or nothing was approved), the file differs from the record's sha256, or the approved removals in decisions.json differ from the ones the
record applied (stale) -- `allow_stale` downgrades only that last one to a warning. The tool's own report is written under
`<results>/testpoint_reduce/` (or `out_dir`) next to `<stem>_cleaned_testpoint_reduction.source.json`, which records the cleaned file's
sha256, the source's, what was removed and the exact command, so the trimmed plan can be traced to the data it was computed on.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from .apply import sha256_file
from .formats import approved_removals, load_json, slice_key, validate_decisions

HERE = Path(__file__).resolve().parent.parent
TOOL = HERE / "padb_testpoint_reduce.py"


def _keys(items):
    return sorted((str(d.get("serial")), slice_key(d.get("slice"))) for d in items)


def reduce_cleaned(cfg, extra_args=(), out_dir=None, allow_stale=False, timeout=3600):
    res = {"problems": [], "argv": [], "cleaned": None, "written": [], "provenance": None}
    src = cfg.get("parquet_path") or cfg.get("csv_path")
    if not src:
        res["problems"].append("error: the job has no single data source")
        return res
    results = Path(cfg["results_dir"])
    stem = Path(src).stem
    pq_, js = results / (stem + "_cleaned.parquet"), results / (stem + "_cleaned_decisions.json")
    if not pq_.exists() or not js.exists():
        res["problems"].append("error: no cleaned parquet beside the results (%s): approve removals and run padb_assess_apply.py first -- "
                               "with nothing removed, run padb_testpoint_reduce.py on the source directly" % pq_.name)
        return res
    rec, errs = load_json(str(js), "cleaned record")
    if errs:
        res["problems"] += ["error: " + e for e in errs]
        return res
    if sha256_file(pq_) != (rec.get("output") or {}).get("sha256"):
        res["problems"].append("error: %s does not match its record (changed since apply wrote it): apply again" % pq_.name)
        return res
    ddoc = {"decisions": []}
    if Path(cfg["decisions_file"]).exists():
        ddoc, errs = load_json(cfg["decisions_file"], "decisions")
        bad = list(errs) + (validate_decisions(ddoc) if not errs else [])
        if bad:
            res["problems"] += ["error: " + b for b in bad]
            return res
    if _keys(rec.get("applied", [])) != _keys([{"serial": s, "slice": sl} for s, sl in approved_removals(ddoc)]):
        msg = "the cleaned parquet was made from different approvals than decisions.json holds"
        if not allow_stale:
            res["problems"].append("error: %s (apply again, or allow_stale)" % msg)
            return res
        res["problems"].append("warning: " + msg)
    out = Path(out_dir) if out_dir else results / "testpoint_reduce"
    argv = [sys.executable, str(TOOL), str(pq_), "--out", str(out)]
    extra = [str(a) for a in extra_args]
    if cfg.get("x_col") and "--x-col" not in extra:
        argv += ["--x-col", str(cfg["x_col"])]
    argv += extra
    res["argv"], res["cleaned"] = argv, str(pq_)
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        res["problems"].append("error: the test-point reduction did not run: %s" % exc)
        return res
    if proc.returncode != 0:
        tail = [l for l in (proc.stdout + proc.stderr).splitlines() if l.strip()][-1:] or ["no output"]
        res["problems"].append("error: padb_testpoint_reduce exited %d: %s" % (proc.returncode, tail[0][:300]))
        return res
    res["written"] = sorted(str(p) for p in out.glob(pq_.stem + "_testpoint_reduction.*"))
    prov = out / (pq_.stem + "_testpoint_reduction.source.json")
    prov.write_text(json.dumps({"format": 1, "cleaned": {"name": pq_.name, "sha256": sha256_file(pq_), "rows": (rec.get("output") or {}).get("rows")},
                                "source": {"name": Path(src).name, "sha256": (rec.get("source") or {}).get("sha256")},
                                "rows_removed": rec.get("rows_removed"), "approved_removals": len(rec.get("applied", [])),
                                "command": argv}, indent=2) + "\n", encoding="utf-8")
    res["provenance"] = str(prov)
    return res
