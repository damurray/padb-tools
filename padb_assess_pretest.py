#!/usr/bin/env python3
r"""padb_assess_pretest.py -- a short pre-test point set that would have caught the failing units.

    py padb_assess_pretest.py <assess_job.json> [--scenario NAME] [--min-fail 3] [--seconds-per-point S] [--out DIR] [--force]

Writes <results>\<stem>_pretest.csv (per slice), <stem>_pretest_points.csv (the points) and <stem>_pretest.html: per slice, a greedy set cover of
the failing units' failing points over the units that stay, with a leave-one-unit-out catch rate. Slices with fewer than --min-fail failing units
keep their whole sweep. A screen to run first, not a release test. Describes only. Exit: 0 ok, 2 problem.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from padb_assess.job import is_error, load_assess_job
from padb_assess.pretest import points_csv, pretest_html, pretest_job, rows_csv


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pre-test point set from the failing units.")
    ap.add_argument("job")
    ap.add_argument("--scenario")
    ap.add_argument("--min-fail", type=int, default=3)
    ap.add_argument("--seconds-per-point", type=float)
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if a.min_fail < 1:
        print("error: --min-fail must be at least 1")
        return 2
    if a.seconds_per_point is not None and not a.seconds_per_point > 0:
        print("error: --seconds-per-point must be positive")
        return 2
    cfg, problems = load_assess_job(a.job)
    for p in problems:
        print(p)
    if cfg is None or is_error(problems):
        return 2
    res, pr = pretest_job(cfg, a.scenario, a.min_fail, a.seconds_per_point)
    for p in pr:
        print(p)
    if res is None:
        return 2
    src = cfg.get("parquet_path") or cfg.get("csv_path")
    dest = Path(a.out) if a.out else Path(cfg["results_dir"])
    stem = Path(src).stem
    f1, f2, f3 = dest / (stem + "_pretest.csv"), dest / (stem + "_pretest_points.csv"), dest / (stem + "_pretest.html")
    for f in (f1, f2, f3):
        if f.exists() and not a.force:
            print("error: %s already exists (use --force)" % f.name)
            return 2
    dest.mkdir(parents=True, exist_ok=True)
    f1.write_text(rows_csv(res), encoding="utf-8", newline="")
    f2.write_text(points_csv(res), encoding="utf-8", newline="")
    f3.write_text(pretest_html(res, "Pre-test point set: " + stem), encoding="utf-8", newline="")
    t = res["totals"]
    print("%d of %d points kept%s; leave-one-unit-out catch %s" % (
        t["set"], t["points"], "" if t["saved_pct"] is None else " (%.1f%% saved)" % t["saved_pct"],
        ("%d of %d failing units" % (t["louo_caught"], t["louo_total"])) if t["louo_total"] else "not measurable (too few failing units per slice)"))
    if a.seconds_per_point:
        print("per unit: full sweep %.0f s, set %.0f s" % (t["full_s"], t["set_s"]))
    print("a screen to run first, not a release test; it knows only the failure modes in this sample")
    print("wrote %s, %s and %s" % (f1, f2, f3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
