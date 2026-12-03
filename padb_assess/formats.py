"""Scenario and decision file formats (docs/V4_PLAN.md sections 3.2 and 3.3).

Both files are hand-editable JSON, like bands.json / the limits file, so every reader validates and reports
problems instead of raising: `validate_*` -> list of problem strings (empty = valid).

scenarios.json
    {"scenarios": {"<name>": {"spec_hi": num|null, "spec_lo": num|null,
                              "ranges": [{"lo": x, "hi": x, "upper": num, "lower": num, "note": str}],
                              "uncertainty": "stored" | {"mode": "total", "value": num}
                                             | {"mode": "split", "mu": num, "denv": num, "gb": num}}}}
decisions.json
    {"decisions": [{"serial": str, "slice": {"<dim>": "<value>"}, "action": "remove"|"rerun"|"keep",
                    "reason": str, "evidence": {...}, "source": "recommended"|"manual",
                    "approved": bool, "by": str, "when": str}]}
"""
from __future__ import annotations

import json
import math

from . import ACTIONS, SOURCES, UNCERTAINTY_MODES


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def default_scenarios() -> dict:
    """The scenario file a new assessment starts with: the data's own limits and stored uncertainty."""
    return {"scenarios": {"datasheet": {"spec_hi": None, "spec_lo": None, "uncertainty": "stored"}}}


# ---- scenarios ----------------------------------------------------------------------------------------
def validate_scenarios(doc) -> list:
    out = []
    if not isinstance(doc, dict) or not isinstance(doc.get("scenarios"), dict):
        return ["scenarios file must be an object with a `scenarios` object"]
    sc = doc["scenarios"]
    if not sc:
        out.append("no scenarios defined")
    for name, s in sc.items():
        where = "scenario %r" % name
        if not str(name).strip():
            out.append("a scenario has an empty name")
        if not isinstance(s, dict):
            out.append("%s: must be an object" % where)
            continue
        for k in s:
            if k not in ("spec_hi", "spec_lo", "ranges", "uncertainty", "note"):
                out.append("%s: unknown key %r" % (where, k))
        for k in ("spec_hi", "spec_lo"):
            if k in s and s[k] is not None and not _num(s[k]):
                out.append("%s: %s must be a number or null" % (where, k))
        if _num(s.get("spec_hi")) and _num(s.get("spec_lo")) and s["spec_hi"] < s["spec_lo"]:
            out.append("%s: spec_hi %s is below spec_lo %s" % (where, s["spec_hi"], s["spec_lo"]))
        rng = s.get("ranges", [])
        if not isinstance(rng, list):
            out.append("%s: ranges must be a list" % where)
        else:
            for i, r in enumerate(rng):
                if not isinstance(r, dict):
                    out.append("%s: ranges[%d] must be an object" % (where, i))
                    continue
                for k in ("lo", "hi"):
                    if not _num(r.get(k)):
                        out.append("%s: ranges[%d].%s must be a number" % (where, i, k))
                if _num(r.get("lo")) and _num(r.get("hi")) and r["lo"] > r["hi"]:
                    out.append("%s: ranges[%d] has lo > hi" % (where, i))
                for k in ("upper", "lower"):
                    if k in r and r[k] is not None and not _num(r[k]):
                        out.append("%s: ranges[%d].%s must be a number or null" % (where, i, k))
        out += _validate_uncertainty(s.get("uncertainty", "stored"), where)
    return out


def _validate_uncertainty(u, where) -> list:
    if u == "stored":
        return []
    if not isinstance(u, dict):
        return ['%s: uncertainty must be "stored" or an object with a mode' % where]
    mode = u.get("mode")
    if mode not in UNCERTAINTY_MODES or mode == "stored":
        return ['%s: uncertainty.mode must be total or split (or use the string "stored")' % where]
    out = []
    need = ("value",) if mode == "total" else ("mu", "denv", "gb")
    for k in need:
        if not _num(u.get(k)) or u[k] < 0:
            out.append("%s: uncertainty.%s must be a number >= 0" % (where, k))
    for k in u:
        if k != "mode" and k not in need:
            out.append("%s: uncertainty.%s is not used by mode %s" % (where, k, mode))
    return out


def uncertainty_total(u):
    """The total uncertainty a scenario's `uncertainty` stands for: None = use the data's stored value."""
    if u == "stored" or u is None:
        return None
    if u.get("mode") == "total":
        return float(u["value"])
    return float(u["mu"]) + float(u["denv"]) + float(u["gb"])


# ---- decisions ----------------------------------------------------------------------------------------
def slice_key(sl) -> str:
    """Canonical text of a slice ({dimension: value}) so two spellings of one slice compare equal."""
    return json.dumps({str(k): str(v) for k, v in (sl or {}).items()}, sort_keys=True, separators=(",", ":"))


def new_decision(serial, sl, action, reason="", evidence=None, source="recommended") -> dict:
    return {"serial": str(serial), "slice": {str(k): str(v) for k, v in (sl or {}).items()}, "action": action,
            "reason": reason, "evidence": dict(evidence or {}), "source": source, "approved": False, "by": "", "when": ""}


def validate_decisions(doc) -> list:
    out = []
    if not isinstance(doc, dict) or not isinstance(doc.get("decisions"), list):
        return ["decisions file must be an object with a `decisions` list"]
    seen = {}
    for i, d in enumerate(doc["decisions"]):
        where = "decisions[%d]" % i
        if not isinstance(d, dict):
            out.append("%s: must be an object" % where)
            continue
        if not isinstance(d.get("serial"), str) or not d["serial"].strip():
            out.append("%s: serial must be a non-empty string" % where)
        if not isinstance(d.get("slice", {}), dict):
            out.append("%s: slice must be an object {dimension: value}" % where)
        if d.get("action") not in ACTIONS:
            out.append("%s: action must be one of %s" % (where, ", ".join(ACTIONS)))
        if d.get("source", "manual") not in SOURCES:
            out.append("%s: source must be one of %s" % (where, ", ".join(SOURCES)))
        if "approved" in d and not isinstance(d["approved"], bool):
            out.append("%s: approved must be true or false" % where)
        if d.get("approved") is True and not str(d.get("by", "")).strip():
            out.append("%s: an approved decision must name who approved it (`by`)" % where)
        if isinstance(d.get("serial"), str) and isinstance(d.get("slice", {}), dict):
            key = (d["serial"], slice_key(d.get("slice")))
            if key in seen and seen[key] != d.get("action"):
                out.append("%s: serial %s in slice %s has conflicting actions (%s and %s)"
                           % (where, d["serial"], key[1], seen[key], d.get("action")))
            seen.setdefault(key, d.get("action"))
    return out


def approved_removals(doc) -> list:
    """The (serial, slice) rows a cleaned dataset must drop: approved `remove` decisions only."""
    return [(d["serial"], dict(d.get("slice") or {})) for d in doc.get("decisions", [])
            if d.get("action") == "remove" and d.get("approved") is True]


def load_json(path, what):
    """-> (doc or None, problems). Never raises; a BOM is tolerated (PowerShell 5.1 writes one)."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh), []
    except OSError as exc:
        return None, ["cannot read %s file %s: %s" % (what, path, exc)]
    except ValueError as exc:
        return None, ["%s file %s is not valid JSON: %s" % (what, path, exc)]
