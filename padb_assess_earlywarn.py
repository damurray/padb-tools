#!/usr/bin/env python3
r"""padb_assess_earlywarn.py -- how well the margin at a few screening points predicts a unit's final worst margin.

    py padb_assess_earlywarn.py <assess_job.json> [--scenario NAME] [--points x1,x2,...] [--every 4] [--min-fail 3] [--out DIR] [--force]

Writes <results>\<stem>_earlywarn.csv (per slice), <stem>_earlywarn_units.csv (per unit: screening vs final margin) and <stem>_earlywarn.html.
Screening points: --points (data x units, used in every slice) or every N-th point of each slice's sweep (default 4). Describes only.
Exit: 0 ok, 2 problem.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from padb_assess.earlywarn import rows_csv, units_csv, warn_html, earlywarn_job
from padb_assess.job import is_error, load_assess_job


def main(argv=None):
    ap = argparse.ArgumentParser(description="Early-warning margin from screening points.")
    ap.add_argument("job")
    ap.add_argument("--scenario")
    ap.add_argument("--points")
    ap.add_argument("--every", type=int, default=4)
    ap.add_argument("--min-fail", type=int, default=3)
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if a.every < 1 or a.min_fail < 1:
        print("error: --every and --min-fail must be at least 1")
        return 2
    pts = None
    if a.points is not None:
        try:
            pts = [float(x) for x in a.points.split(",") if x.strip() != ""]
        except ValueError:
            print("error: --points must be a comma-separated list of numbers")
            return 2
        if not pts:
            print("error: --points is empty")
            return 2
    cfg, problems = load_assess_job(a.job)
    for p in problems:
        print(p)
    if cfg is None or is_error(problems):
        return 2
    res, pr = earlywarn_job(cfg, a.scenario, pts, a.every, a.min_fail)
    for p in pr:
        print(p)
    if res is None:
        return 2
    src = cfg.get("parquet_path") or cfg.get("csv_path")
    dest = Path(a.out) if a.out else Path(cfg["results_dir"])
    stem = Path(src).stem
    f1, f2, f3 = dest / (stem + "_earlywarn.csv"), dest / (stem + "_earlywarn_units.csv"), dest / (stem + "_earlywarn.html")
    for f in (f1, f2, f3):
        if f.exists() and not a.force:
            print("error: %s already exists (use --force)" % f.name)
            return 2
    dest.mkdir(parents=True, exist_ok=True)
    f1.write_text(rows_csv(res), encoding="utf-8", newline="")
    f2.write_text(units_csv(res), encoding="utf-8", newline="")
    f3.write_text(warn_html(res, "Early-warning margin: " + stem), encoding="utf-8", newline="")
    with_thr = [r for r in res["rows"] if r["threshold"] is not None]
    print("%d slices; %d with a warning threshold (leave-one-unit-out catch %d of %d failing units)" % (
        len(res["rows"]), len(with_thr), sum(r["louo_caught"] for r in with_thr), sum(r["louo_total"] for r in with_thr)))
    print("a screening margin is never worse than the final margin; about 15 units: leads, not estimates to quote")
    print("wrote %s, %s and %s" % (f1, f2, f3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
