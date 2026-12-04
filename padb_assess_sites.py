#!/usr/bin/env python3
r"""padb_assess_sites.py -- unit yield of each site side by side, for an assessment of merged multi-site data.

    py padb_assess_sites.py <assess_job.json> [--scenario NAME] [--primary SITE] [--out DIR] [--force]

Needs a `Site` dimension (data merged with compare_csv, or a `Site: <name>` Group key). Writes <results>\<stem>_sites.csv and .html: per slice,
each site's units, unit yield and interval after the approved removals, and for every other site the difference to the primary in percentage
points with a verdict (similar / different / inconclusive / missing). Describes only; changes no decision. Exit: 0 ok, 2 problem / no Site.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from padb_assess.job import is_error, load_assess_job
from padb_assess.sites import compare_job, rows_csv, site_html


def main(argv=None):
    ap = argparse.ArgumentParser(description="Cross-site unit yield side by side.")
    ap.add_argument("job")
    ap.add_argument("--scenario")
    ap.add_argument("--primary")
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    cfg, problems = load_assess_job(a.job)
    for p in problems:
        print(p)
    if cfg is None or is_error(problems):
        return 2
    res, pr = compare_job(cfg, a.scenario, a.primary)
    for p in pr:
        print(p)
    if res is None or any(p.startswith("error:") for p in pr):
        return 2
    for n in res["notes"]:
        print("note: " + n)
    if res["site_dim"] is None:
        return 2
    src = cfg.get("parquet_path") or cfg.get("csv_path")
    dest = Path(a.out) if a.out else Path(cfg["results_dir"])
    stem = Path(src).stem
    f_csv, f_html = dest / (stem + "_sites.csv"), dest / (stem + "_sites.html")
    if (f_csv.exists() or f_html.exists()) and not a.force:
        print("error: %s already exists (use --force)" % (f_csv if f_csv.exists() else f_html).name)
        return 2
    dest.mkdir(parents=True, exist_ok=True)
    f_csv.write_text(rows_csv(res), encoding="utf-8", newline="")
    f_html.write_text(site_html(res, "Cross-site unit yield: " + stem), encoding="utf-8", newline="")
    c = {"similar": 0, "different": 0, "inconclusive": 0, "missing": 0}
    for r in res["rows"]:
        for v in r["vs"].values():
            c[v["verdict"]] += 1
    print("primary %s; sites %s; %d slice(s): %d similar, %d different, %d inconclusive, %d missing"
          % (res["primary"], ", ".join(res["sites"]), len(res["rows"]), c["similar"], c["different"], c["inconclusive"], c["missing"]))
    print("wrote %s and %s" % (f_csv, f_html))
    return 0


if __name__ == "__main__":
    sys.exit(main())
