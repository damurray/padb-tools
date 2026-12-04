#!/usr/bin/env python3
r"""padb_assess_reduce.py -- trim the test plan on the CLEANED data of an assessment (report only).

    py padb_assess_reduce.py <assess_job.json> [--out DIR] [--allow-stale] [-- <padb_testpoint_reduce options>]

Runs padb_testpoint_reduce.py on the cleaned parquet that padb_assess_apply.py wrote, after checking that it is unmodified and made from the
CURRENT approved removals. Everything after `--` is passed to the reducer unchanged (e.g. -- --mode target --target-pct 30). The report and a
`.source.json` (hashes of the cleaned file and the source, the command) go to <results>\testpoint_reduce. Exit: 0 ok, 2 refused / failed.
"""
from __future__ import annotations

import argparse
import sys

from padb_assess.job import is_error, load_assess_job
from padb_assess.reduce_link import reduce_cleaned


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    extra = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description="Test-point reduction on cleaned assessment data.")
    ap.add_argument("job")
    ap.add_argument("--out")
    ap.add_argument("--allow-stale", action="store_true")
    a = ap.parse_args(argv)
    cfg, problems = load_assess_job(a.job)
    for p in problems:
        print(p)
    if cfg is None or is_error(problems):
        return 2
    res = reduce_cleaned(cfg, extra, a.out, a.allow_stale)
    for p in res["problems"]:
        print(p)
    if any(p.startswith("error:") for p in res["problems"]):
        return 2
    for w in res["written"]:
        print("wrote " + w)
    print("source record: " + str(res["provenance"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
