"""Load and normalise an assessment job (`analysis: "spec_assessment"`).

    cfg, problems = load_assess_job(path)

Never raises: problems are returned as strings (schema findings included) and `cfg` is None only when the file
cannot be read at all. Relative paths resolve against the job file's folder, like every other padb-tools job.
`from_job` lets an assessment inherit the data source and axis settings of an existing plot job (the assess job's own
keys always win), so the same dataset is described once.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import padb_jobschema as _schema

from . import DEFAULT_CONFIDENCE, DEFAULT_MIN_UNITS, DEFAULT_RELIABILITY
from .formats import default_scenarios, load_json

# what an assessment takes from its `from_job` when it does not set the key itself
INHERITED = ("csv_path", "parquet_path", "compare_csv", "primary_site", "x_col", "x_label", "x_unit", "freq_scale",
             "y_label", "results_dir", "title_prefix", "description", "spec_direction", "limits_file", "limit_overrides",
             "uncertainty_includes", "result_default")
PATH_KEYS = ("csv_path", "parquet_path", "results_dir", "scenarios_file", "decisions_file", "from_job", "limits_file", "gondor_evidence", "purpose_file")


def _resolve(base: Path, v):
    if not isinstance(v, str) or not v.strip():
        return v
    return v if os.path.isabs(v) else str((base / v).resolve())


def load_assess_job(path):
    path = Path(path)
    problems = []
    try:
        with open(path, encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError) as exc:
        return None, ["cannot read assessment job %s: %s" % (path, exc)]
    if not isinstance(cfg, dict):
        return None, ["an assessment job must be a JSON object"]
    base = path.parent
    for i in _schema.validate(cfg):
        problems.append("%s: %s%s" % (i["level"], (i["key"] + ": ") if i["key"] else "", i["message"]))
    if cfg.get("analysis") != "spec_assessment":
        problems.append('error: this is not an assessment job (set "analysis": "spec_assessment")')
        return cfg, problems
    cfg = dict(cfg)
    for k in PATH_KEYS:
        if k in cfg:
            cfg[k] = _resolve(base, cfg[k])
    if cfg.get("compare_csv") and isinstance(cfg["compare_csv"], dict):
        cfg["compare_csv"] = {s: _resolve(base, p) for s, p in cfg["compare_csv"].items()}
    # ---- inherit from an existing plot job
    src = cfg.get("from_job")
    if src:
        sj, errs = load_json(src, "from_job")
        problems += ["error: " + e for e in errs]
        if isinstance(sj, dict):
            sbase = Path(src).parent
            for k in INHERITED:
                if k in sj and k not in cfg:
                    v = sj[k]
                    if k in PATH_KEYS:
                        v = _resolve(sbase, v)
                    if k == "compare_csv" and isinstance(v, dict):
                        v = {s: _resolve(sbase, p) for s, p in v.items()}
                    cfg[k] = v
    # ---- defaults
    cfg.setdefault("min_units_per_slice", DEFAULT_MIN_UNITS)
    cfg.setdefault("confidence", DEFAULT_CONFIDENCE)
    cfg.setdefault("reliability", DEFAULT_RELIABILITY)
    rdir = cfg.get("results_dir") or str(base / (path.stem + "_results"))
    cfg["results_dir"] = _resolve(base, rdir)
    cfg.setdefault("scenarios_file", str(Path(cfg["results_dir"]) / "scenarios.json"))
    cfg.setdefault("decisions_file", str(Path(cfg["results_dir"]) / "decisions.json"))
    if not any(cfg.get(k) for k in ("csv_path", "parquet_path", "compare_csv")):
        problems.append("error: no data source resolved (set parquet_path / csv_path / compare_csv, or a from_job that has one)")
    cfg["_job_path"] = str(path)
    return cfg, problems


def ensure_scenarios(cfg) -> bool:
    """Create the scenarios file with the default `datasheet` scenario when absent. Never overwrites. -> True if created."""
    p = Path(cfg["scenarios_file"])
    if p.exists():
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(default_scenarios(), indent=2) + "\n", encoding="utf-8")
    return True


def is_error(problems) -> bool:
    return any(p.startswith("error:") for p in problems)
