#!/usr/bin/env python3
r"""padb_assess_apply.py -- write the cleaned dataset for a spec assessment, or verify one.

    py padb_assess_apply.py <assess_job.json>                 drop the approved removals -> <stem>_cleaned.parquet (+ record + report)
    py padb_assess_apply.py <assess_job.json> --dry-run       say what would be removed, write nothing
    py padb_assess_apply.py <assess_job.json> --verify        re-check an existing cleaned file against its source and record
    options: --out DIR   --force (overwrite)   --allow-unmatched (write even if an approved removal matches no row)

Exit: 0 ok, 1 verification failed, 2 refused / problem.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from padb_assess.apply import apply_job, source_path, verify_cleaned
from padb_assess.job import is_error, load_assess_job


def main(argv=None):
    ap = argparse.ArgumentParser(description="Apply approved removals from an assessment's decisions file.")
    ap.add_argument("job")
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--allow-unmatched", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args(argv)
    cfg, problems = load_assess_job(a.job)
    for p in problems:
        print(p)
    if cfg is None or is_error(problems):
        return 2
    if a.verify:
        dest = Path(a.out) if a.out else Path(cfg["results_dir"])
        stem = Path(source_path(cfg)).stem
        cleaned, rec_path = dest / (stem + "_cleaned.parquet"), dest / (stem + "_cleaned_decisions.json")
        if not cleaned.exists() or not rec_path.exists():
            print("error: no cleaned output found in %s" % dest)
            return 2
        rep = verify_cleaned(source_path(cfg), cleaned, json.loads(rec_path.read_text(encoding="utf-8")), cfg)
        for name, ok, detail in rep["checks"]:
            print("  %s  %s%s" % ("PASS" if ok else "FAIL", name, ("  -- " + detail) if (detail and not ok) else ""))
        print("VERIFIED" if rep["ok"] else "VERIFICATION FAILED")
        return 0 if rep["ok"] else 1
    res = apply_job(cfg, out_dir=a.out, force=a.force, allow_unmatched=a.allow_unmatched, write=not a.dry_run)
    for p in res["problems"]:
        print(p)
    if res["message"]:
        print(res["message"])
    return 2 if is_error(res["problems"]) else 0


if __name__ == "__main__":
    sys.exit(main())
