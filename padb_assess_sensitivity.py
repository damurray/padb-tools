#!/usr/bin/env python3
r"""padb_assess_sensitivity.py -- how much each single removal moves the unit yield of a slice.

    py padb_assess_sensitivity.py <assess_job.json> [--scenario NAME] [--target-yield 0.90] [--out DIR] [--force]

Writes <results>\<stem>_sensitivity.csv (per removal what-if), <stem>_sensitivity_slices.csv (per slice, incl. removals needed to reach the target)
and <stem>_sensitivity.html. Describes only. Exit: 0 ok, 2 problem.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from padb_assess.job import is_error, load_assess_job
from padb_assess.sensitivity import rows_csv, sens_html, sensitivity_job, slices_csv


def main(argv=None):
    ap = argparse.ArgumentParser(description="Yield sensitivity per removal.")
    ap.add_argument("job")
    ap.add_argument("--scenario")
    ap.add_argument("--target-yield", type=float)
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if a.target_yield is not None and not 0.0 < a.target_yield < 1.0:
        print("error: --target-yield must be strictly between 0 and 1")
        return 2
    cfg, problems = load_assess_job(a.job)
    for p in problems:
        print(p)
    if cfg is None or is_error(problems):
        return 2
    res, pr = sensitivity_job(cfg, a.scenario, a.target_yield)
    for p in pr:
        print(p)
    if res is None:
        return 2
    src = cfg.get("parquet_path") or cfg.get("csv_path")
    dest = Path(a.out) if a.out else Path(cfg["results_dir"])
    stem = Path(src).stem
    f1, f2, f3 = dest / (stem + "_sensitivity.csv"), dest / (stem + "_sensitivity_slices.csv"), dest / (stem + "_sensitivity.html")
    for f in (f1, f2, f3):
        if f.exists() and not a.force:
            print("error: %s already exists (use --force)" % f.name)
            return 2
    dest.mkdir(parents=True, exist_ok=True)
    f1.write_text(rows_csv(res), encoding="utf-8", newline="")
    f2.write_text(slices_csv(res), encoding="utf-8", newline="")
    f3.write_text(sens_html(res, "Yield sensitivity per removal: " + stem), encoding="utf-8", newline="")
    flips = sum(r["flips"] for r in res["rows"])
    print("target %g%%: %d removal what-ifs over %d slices; %d single change(s) flip a verdict" % (100 * res["target"], len(res["rows"]), len(res["slices"]), flips))
    print("removing a failing unit never lowers a yield; each removal is a unit not counted")
    print("wrote %s, %s and %s" % (f1, f2, f3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
