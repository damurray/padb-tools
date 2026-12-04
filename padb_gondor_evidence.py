#!/usr/bin/env python3
r"""padb_gondor_evidence.py -- turn the Gondor Results Tool's run-history CSV into the evidence file an assessment shows.

    py padb_gondor_evidence.py <history-or-record.csv> [...] --out <gondor_evidence.json> [--serial US65080427 ...] [--merge] [--failures F.csv ...]

Offline: reads the CSV file(s), writes one JSON file. It never contacts Gondor, Presidio or the network, and never runs the Gondor tool.
A record-mode CSV (`--record`) is read the same way; its `<stem>_failures.csv` beside it is picked up automatically (or name files with --failures,
or list one among the CSVs: a file with a sub_test column is taken as a failures file). --no-failures ignores them.
--merge keeps the facts already in --out that this converter did not write (hand-entered ones) and replaces its own.
Exit: 0 ok, 2 problem (nothing written).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

from padb_assess.evidence import MAX_FACTS, load_evidence
from padb_assess.gondor_convert import build_evidence, merge, read_history
from padb_assess.gondor_record import read_failures


def _is_failures(path):
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            return "sub_test" in (next(csv.reader(fh), None) or [])
    except (OSError, csv.Error, UnicodeDecodeError):
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(description="Gondor run-history CSV -> gondor_evidence.json")
    ap.add_argument("csv", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--serial", action="append")
    ap.add_argument("--test", action="append", help="only tests whose name contains this word (repeatable); a unit keeps at most 50 facts, so name the test you assess")
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--failures", action="append", default=[], help="a record-mode <stem>_failures.csv (repeatable); one beside each record CSV is found automatically")
    ap.add_argument("--no-failures", action="store_true", help="do not read failures files")
    a = ap.parse_args(argv)
    hist, fpaths = [], list(a.failures)
    for p in a.csv:
        (fpaths if _is_failures(p) else hist).append(p)
    if not a.no_failures:
        for p in hist:
            q = os.path.splitext(p)[0] + "_failures.csv"
            if os.path.exists(q) and q not in fpaths:
                fpaths.append(q)
    else:
        fpaths = []
    rows, problems = read_history(hist)
    fails, fprob = read_failures(fpaths)
    problems += fprob
    for p in problems:
        print(p)
    if any(p.startswith("error:") for p in problems) or not (rows or fails):
        print("nothing written: %s" % ("no usable rows" if not problems else "see the errors above"))
        return 2
    doc = build_evidence(rows, a.serial, a.test, fails)
    for ser, n in sorted(doc.get("truncated", {}).items()):
        print("warning: %s: %d less useful fact(s) were cut to stay within %d; use --test to name the test(s) you assess" % (ser, n, MAX_FACTS))
    if a.merge and os.path.exists(a.out):
        try:
            with open(a.out, encoding="utf-8-sig") as fh:
                old = json.load(fh)
        except (OSError, ValueError) as exc:
            print("error: cannot merge into %s: %s" % (a.out, exc))
            return 2
        doc = merge(old, doc)
    tmp = a.out + ".part"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, a.out)
    ev, lp = load_evidence(a.out)
    nf = sum(len(v) for v in ev.values())
    print("wrote %s: %d unit(s), %d fact(s)%s" % (a.out, len(ev), nf, ("; " + "; ".join(lp)) if lp else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
