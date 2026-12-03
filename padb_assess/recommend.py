"""From an assessment job to `decisions.json`: classify, then MERGE into the existing file without ever losing a human's work.

    out = recommend_job(cfg, scenario_name=None, write=True, params=None)

Merge rules (`merge_decisions`) -- the file is the audit trail, so:
  * an APPROVED row, or any `manual` row, is kept exactly as it is, whatever the new recommendation says (a changed
    recommendation is reported in `changed`, an approved recommendation that is no longer made in `stale`);
  * an unapproved `recommended` row is replaced by the fresh recommendation, or dropped when it is no longer made;
  * a fresh recommendation for a (serial, slice) that has no row is added, unapproved.
The write is atomic (temp + os.replace) and refused (nothing changes on disk) when the existing file is not valid.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .classify import classify
from .engine import load_frame
from .formats import load_json, slice_key, validate_decisions


def _k(d):
    return (str(d.get("serial")), slice_key(d.get("slice")))


def merge_decisions(existing_doc, recs):
    """-> (doc, report). `existing_doc` may be None."""
    old = list((existing_doc or {}).get("decisions", []))
    fresh = {_k(r): r for r in recs}
    out, rep = [], {"added": 0, "refreshed": 0, "dropped": 0, "preserved": 0, "changed": [], "stale": []}
    seen = set()
    for d in old:
        k = _k(d)
        seen.add(k)
        r = fresh.get(k)
        if d.get("approved") is True or d.get("source") == "manual":
            out.append(d)
            rep["preserved"] += 1
            if r is not None and r["action"] != d.get("action"):
                rep["changed"].append({"serial": k[0], "slice": d.get("slice"), "kept": d.get("action"), "now_recommended": r["action"]})
            elif r is None and d.get("approved") is True and d.get("source") == "recommended":
                rep["stale"].append({"serial": k[0], "slice": d.get("slice"), "action": d.get("action")})
        elif r is not None:
            out.append(r)
            rep["refreshed"] += 1
        else:
            rep["dropped"] += 1
    for k, r in fresh.items():
        if k not in seen:
            out.append(r)
            rep["added"] += 1
    return {"decisions": out}, rep


def write_decisions(path, doc):
    """Atomic, validated write. -> problems (empty = written)."""
    problems = validate_decisions(doc)
    if problems:
        return problems
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return []


def pick_scenario(doc, name=None):
    sc = (doc or {}).get("scenarios") or {}
    if name:
        return (name, sc[name]) if name in sc else (None, None)
    if "datasheet" in sc:
        return "datasheet", sc["datasheet"]
    for k, v in sc.items():
        return k, v
    return None, None


def recommend_job(cfg, scenario_name=None, write=True, params=None):
    """-> {"problems": [...], "classification": ..., "merge": report, "decisions": doc, "written": path|None}. Never raises on data problems."""
    from .job import ensure_scenarios
    res = {"problems": [], "classification": None, "merge": None, "decisions": None, "written": None, "scenario": None}
    frame, pr = load_frame(cfg)
    res["problems"] += pr
    if frame is None:
        return res
    ensure_scenarios(cfg)
    sdoc, errs = load_json(cfg["scenarios_file"], "scenarios")
    if errs:
        res["problems"] += ["error: " + e for e in errs]
        return res
    name, scen = pick_scenario(sdoc, scenario_name)
    if scen is None:
        res["problems"].append("error: scenario %r not found in %s" % (scenario_name, cfg["scenarios_file"]))
        return res
    res["scenario"] = name
    cls = classify(frame, scen, min_units=int(cfg.get("min_units_per_slice", 6)), params=params)
    res["classification"] = cls
    dpath = Path(cfg["decisions_file"])
    existing = None
    if dpath.exists():
        existing, errs = load_json(dpath, "decisions")
        if errs or validate_decisions(existing):
            res["problems"] += ["error: " + e for e in (errs or validate_decisions(existing))] + ["error: existing decisions file is invalid: nothing was changed"]
            return res
    doc, rep = merge_decisions(existing, cls["decisions"])
    res["merge"], res["decisions"] = rep, doc
    if write:
        bad = write_decisions(dpath, doc)
        if bad:
            res["problems"] += ["error: " + b for b in bad]
        else:
            res["written"] = str(dpath)
    return res
