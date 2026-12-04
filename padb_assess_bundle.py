#!/usr/bin/env python3
r"""padb_assess_bundle.py -- the sign-off bundle of a spec assessment: one folder that makes the decision reviewable later.

    py padb_assess_bundle.py <assess_job.json> [--out DIR] [--force] [--pdf] [--strict]     build <results>\<stem>_signoff_<stamp>
    py padb_assess_bundle.py --verify <bundle folder> [--job <assess_job.json>]             re-check hashes (and yields, with --job)

The bundle holds the job, scenarios, decisions, the interactive report, the yield tables, the cleaned parquet (when apply has been run),
a text + HTML (+ PDF with --pdf) summary and a manifest with the source's sha256 and every file's hash. Unapproved removals, a missing report
or an unverified cleaned parquet are warnings and clear `ready`; --strict refuses to write instead. It only reads and copies.
Exit: 0 ok (check READY), 2 problem / strict refusal / failed verification.
"""
from __future__ import annotations

import argparse
import sys

from padb_assess.bundle import build_bundle, verify_bundle
from padb_assess.job import is_error, load_assess_job


def main(argv=None):
    ap = argparse.ArgumentParser(description="Spec assessment sign-off bundle.")
    ap.add_argument("job", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--pdf", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--verify")
    ap.add_argument("--job", dest="job2")
    a = ap.parse_args(argv)
    jp = a.job2 or a.job
    cfg = None
    if jp:
        cfg, problems = load_assess_job(jp)
        for p in problems:
            print(p)
        if cfg is None or is_error(problems):
            return 2
    if a.verify:
        rep = verify_bundle(a.verify, cfg)
        for n, ok, d in rep["checks"]:
            print("%s  %s%s" % ("ok  " if ok else "FAIL", n, ("  -- " + d) if d and not ok else ""))
        print("verified" if rep["ok"] else "NOT verified")
        return 0 if rep["ok"] else 2
    if cfg is None:
        ap.error("give an assessment job (or --verify <folder>)")
    res = build_bundle(cfg, out_dir=a.out, force=a.force, pdf=a.pdf, strict=a.strict)
    for p in res["problems"]:
        print(p)
    for w in res["warnings"]:
        print("warning: " + w)
    if not res["dir"]:
        return 2
    print("bundle: %s (%d file(s)) -- %s" % (res["dir"], len(res["manifest"]["files"]), "READY" if res["ready"] else "NOT READY"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
