#!/usr/bin/env python3
r"""padb_make_assess_job.py -- create a spec-assessment job from an existing plot job.

    py padb_make_assess_job.py <plot_job.json> [--name STEM] [--slice-by a,b] [--min-units N]
                               [--confidence C] [--reliability R] [--target-yield Y] [--description TEXT] [--force]

Writes `<STEM>_assess_job.json` next to the plot job (STEM defaults to the plot job's name minus `_v2_job` / `_job`).
The job inherits the data source and axis settings through `from_job` (so the dataset is described once) and gets its OWN
results folder `<STEM>_assess_results` -- scenarios.json, decisions.json and `<STEM>_assess.html` live there, never in the
plot job's folder. Nothing is published (an assessment is a working document; a share copy is a deliberate step).

An existing assessment job is KEPT unless --force (a hand-edited job -- scenarios, slice_by -- is never clobbered).
Exit: 0 written / kept, 2 problem.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import padb_jobschema as _schema


def default_stem(plot_job: Path) -> str:
    stem = plot_job.name
    for tail in ("_v2_job.json", "_run_job.json", "_job.json", ".json"):
        if stem.endswith(tail):
            stem = stem[: -len(tail)]
            break
    return re.sub(r"[^\w-]+", "_", stem) or "assessment"


def make_assess_job(plot_job, out_dir=None, name=None, slice_by=None, min_units=None, confidence=None, reliability=None,
                    target_yield=None, description=None, force=False, result=None, purpose=None, purpose_file=None):
    """-> {"path", "created", "problems"}. Never raises on bad input: problems are returned ("error: ..." = nothing written)."""
    plot_job = Path(plot_job)
    problems = []
    try:
        with open(plot_job, encoding="utf-8-sig") as fh:
            src = json.load(fh)
    except (OSError, ValueError) as exc:
        return {"path": None, "created": False, "problems": ["error: cannot read %s: %s" % (plot_job, exc)]}
    if not isinstance(src, dict):
        return {"path": None, "created": False, "problems": ["error: %s is not a JSON object" % plot_job]}
    kind = _schema.job_kind(src)
    if kind == "assess":
        return {"path": None, "created": False, "problems": ["error: %s is already an assessment job" % plot_job.name]}
    if kind != "plot":
        return {"path": None, "created": False,
                "problems": ["error: %s is a %s job; an assessment needs a plot job (one with csv_path / parquet_path / compare_csv)"
                             % (plot_job.name, kind)]}
    out_dir = Path(out_dir) if out_dir else plot_job.parent
    stem = re.sub(r"[^\w-]+", "_", name) if name else default_stem(plot_job)
    path = out_dir / (stem + "_assess_job.json")
    if path.exists() and not force:
        return {"path": str(path), "created": False, "problems": ["note: %s already exists -- kept (use --force to rewrite)" % path.name]}
    try:
        from_rel = plot_job.resolve().relative_to(out_dir.resolve()).as_posix()
    except ValueError:
        from_rel = str(plot_job.resolve())
    cfg = {
        "analysis": "spec_assessment",
        "from_job": from_rel,
        "description": description or ("Spec assessment: " + str(src.get("description") or src.get("title_prefix") or stem)),
        "results_dir": stem + "_assess_results",
    }
    if result:
        cfg["result"] = str(result)
    if purpose:
        cfg["purpose"] = str(purpose)
    if purpose_file:
        cfg["purpose_file"] = str(purpose_file)
    if slice_by:
        cfg["slice_by"] = list(slice_by)
    if min_units is not None:
        cfg["min_units_per_slice"] = int(min_units)
    if confidence is not None:
        cfg["confidence"] = float(confidence)
    if reliability is not None:
        cfg["reliability"] = float(reliability)
    if target_yield is not None:
        cfg["target_yield"] = float(target_yield)
    for i in _schema.validate(cfg):
        problems.append("%s: %s%s" % (i["level"], (i["key"] + ": ") if i["key"] else "", i["message"]))
    if any(p.startswith("error:") for p in problems):
        return {"path": None, "created": False, "problems": problems}
    out_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return {"path": str(path), "created": True, "problems": problems}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Create a spec-assessment job from a plot job.")
    ap.add_argument("plot_job")
    ap.add_argument("--out", help="folder for the new job (default: beside the plot job)")
    ap.add_argument("--name")
    ap.add_argument("--slice-by", help="comma-separated dimension names")
    ap.add_argument("--min-units", type=int)
    ap.add_argument("--confidence", type=float)
    ap.add_argument("--reliability", type=float)
    ap.add_argument("--target-yield", type=float)
    ap.add_argument("--description")
    ap.add_argument("--result", help="the Result stream to assess when the data has several (default: the plot job's result_default)")
    ap.add_argument("--purpose", help="what the assessment is for (NPI, Production, Case study, Onboarding, or a name in --purpose-file): adds a guidance checklist to the report")
    ap.add_argument("--purpose-file", help="JSON file of extra / replacement purpose profiles (relative to the job file)")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    r = make_assess_job(a.plot_job, a.out, a.name, [s.strip() for s in a.slice_by.split(",") if s.strip()] if a.slice_by else None,
                        a.min_units, a.confidence, a.reliability, a.target_yield, a.description, a.force, a.result, a.purpose, a.purpose_file)
    for p in r["problems"]:
        print(p)
    if r["path"] is None:
        return 2
    print(("wrote " if r["created"] else "kept ") + r["path"])
    print("next: py padb_assess.py %s" % r["path"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
