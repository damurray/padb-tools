#!/usr/bin/env python3
r"""padb_assess.py -- the spec assessment of a tagged job: recommendations + the interactive report.

    py padb_assess.py <assess_job.json>               classify (merging into decisions.json), then build <stem>_assess.html
    py padb_assess.py <assess_job.json> --no-recommend    build the report only (decisions.json untouched, no recommendations embedded)
    options: --scenario NAME (classify this scenario into decisions.json)   --out FILE   --no-write (do not touch decisions.json)

Exit: 0 ok, 2 problem. Open the page, edit scenarios, approve, download decisions.json, then `py padb_assess_apply.py <job>`.
"""
from __future__ import annotations

import argparse
import sys

from padb_assess.job import is_error, load_assess_job
from padb_assess.recommend import recommend_job
from padb_assess.report import build_report


def main(argv=None):
    ap = argparse.ArgumentParser(description="Spec assessment: recommendations and the interactive report.")
    ap.add_argument("job")
    ap.add_argument("--scenario")
    ap.add_argument("--out")
    ap.add_argument("--no-recommend", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args(argv)
    cfg, problems = load_assess_job(a.job)
    for p in problems:
        print(p)
    if cfg is None or is_error(problems):
        return 2
    if not a.no_recommend:
        rec = recommend_job(cfg, scenario_name=a.scenario, write=not a.no_write)
        for p in rec["problems"]:
            print(p)
        if is_error(rec["problems"]):
            return 2
        c = rec["classification"]["counts"]
        print("scenario %s: %d remove, %d rerun, %d keep recommended%s" % (rec["scenario"], c["remove"], c["rerun"], c["keep"],
                                                                           (" -> " + rec["written"]) if rec["written"] else " (decisions.json not written)"))
    out = build_report(cfg, out_path=a.out, recommend=not a.no_recommend)
    for p in out["problems"]:
        print(p)
    if out["written"]:
        print("report: %s (%.1f MB)" % (out["written"], out["bytes"] / 1e6))
    return 2 if (is_error(out["problems"]) or not out["written"]) else 0


if __name__ == "__main__":
    sys.exit(main())
