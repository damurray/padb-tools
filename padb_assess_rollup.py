#!/usr/bin/env python3
r"""padb_assess_rollup.py -- rolled-up yield: the share of units that pass EVERY test they were measured in.

    py padb_assess_rollup.py <assess_job.json> [<assess_job2.json> ...] [--scenario NAME] [--by slice|job] [--mode all|any]
                             [--collected] [--confidence 0.90] [--name STEM] [--out DIR] [--force]

Joins the per-(serial, slice) pass/fail of one or more assessment jobs on the serial string. Writes <stem>_rollup.csv (per test),
<stem>_rollup_units.csv (failing units) and <stem>_rollup.html, and prints the headline. Describes only. Exit: 0 ok, 2 problem.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from padb_assess.job import is_error, load_assess_job
from padb_assess.rollup import headline, rollup_html, rollup_jobs, tests_csv, units_csv


def main(argv=None):
    ap = argparse.ArgumentParser(description="Rolled-up yield across assessment jobs.")
    ap.add_argument("jobs", nargs="+")
    ap.add_argument("--scenario")
    ap.add_argument("--by", choices=("slice", "job"), default="slice")
    ap.add_argument("--mode", choices=("all", "any"), default="all")
    ap.add_argument("--collected", action="store_true")
    ap.add_argument("--confidence", type=float, default=0.90)
    ap.add_argument("--name")
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if not 0.5 <= a.confidence < 1.0:
        print("error: --confidence must be from 0.5 up to (not including) 1")
        return 2
    cfgs = []
    for j in a.jobs:
        cfg, problems = load_assess_job(j)
        for p in problems:
            print(p)
        if cfg is None or is_error(problems):
            return 2
        cfgs.append((Path(j).stem, cfg))
    res, pr = rollup_jobs(cfgs, a.scenario, a.by, a.mode, a.collected, a.confidence)
    for p in pr:
        print(p)
    if res is None:
        return 2
    first = cfgs[0][1]
    src = first.get("parquet_path") or first.get("csv_path")
    stem = a.name or Path(src).stem
    dest = Path(a.out) if a.out else Path(first["results_dir"])
    f1, f2, f3 = dest / (stem + "_rollup.csv"), dest / (stem + "_rollup_units.csv"), dest / (stem + "_rollup.html")
    for f in (f1, f2, f3):
        if f.exists() and not a.force:
            print("error: %s already exists (use --force)" % f.name)
            return 2
    dest.mkdir(parents=True, exist_ok=True)
    f1.write_text(tests_csv(res), encoding="utf-8", newline="")
    f2.write_text(units_csv(res), encoding="utf-8", newline="")
    f3.write_text(rollup_html(res, "Rolled-up yield: " + stem), encoding="utf-8", newline="")
    print(headline(res))
    print("wrote %s, %s and %s" % (f1, f2, f3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
