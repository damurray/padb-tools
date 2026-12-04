#!/usr/bin/env python3
r"""padb_assess_normality.py -- is the unit worst-margin sample of each slice consistent with a normal distribution?

    py padb_assess_normality.py <assess_job.json> [--scenario NAME] [--alpha 0.05] [--out DIR] [--force]

Writes <results>\<stem>_normality.csv and .html: per slice, Shapiro-Wilk W / p, skewness, excess kurtosis and a Q-Q plot for the kept
units AND for all collected units (removing the worst unit biases the rest toward 'normal'; a changed verdict is flagged). Cpk and the
margin sample size assume normal margins; this tests that, and says so when there are too few units to tell. Describes only.
Exit: 0 ok, 2 problem.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from padb_assess.job import is_error, load_assess_job
from padb_assess.normality import normality_html, normality_job, rows_csv


def main(argv=None):
    ap = argparse.ArgumentParser(description="Normality of unit worst margins per slice.")
    ap.add_argument("job")
    ap.add_argument("--scenario")
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if not 0.0 < a.alpha < 1.0:
        print("error: --alpha must be between 0 and 1")
        return 2
    cfg, problems = load_assess_job(a.job)
    for p in problems:
        print(p)
    if cfg is None or is_error(problems):
        return 2
    res, pr = normality_job(cfg, a.scenario, a.alpha)
    for p in pr:
        print(p)
    if res is None:
        return 2
    src = cfg.get("parquet_path") or cfg.get("csv_path")
    dest = Path(a.out) if a.out else Path(cfg["results_dir"])
    stem = Path(src).stem
    f_csv, f_html = dest / (stem + "_normality.csv"), dest / (stem + "_normality.html")
    if (f_csv.exists() or f_html.exists()) and not a.force:
        print("error: %s already exists (use --force)" % (f_csv if f_csv.exists() else f_html).name)
        return 2
    dest.mkdir(parents=True, exist_ok=True)
    f_csv.write_text(rows_csv(res), encoding="utf-8", newline="")
    f_html.write_text(normality_html(res, "Normality of unit worst margins: " + stem), encoding="utf-8", newline="")
    v = {}
    for r in res["rows"]:
        v[r["kept"]["verdict"]] = v.get(r["kept"]["verdict"], 0) + 1
    flips = sum(1 for r in res["rows"] if r["flips"])
    print("%d slice(s) at alpha %g (kept units): %s; %d verdict flip(s) when removed units are included"
          % (len(res["rows"]), a.alpha, ", ".join("%d %s" % (n, k) for k, n in sorted(v.items())), flips))
    print("wrote %s and %s" % (f_csv, f_html))
    return 0


if __name__ == "__main__":
    sys.exit(main())
