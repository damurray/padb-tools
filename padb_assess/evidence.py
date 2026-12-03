"""Gondor evidence (docs/V4_PLAN.md section 7, item 4): facts about the units an assessment flags, shown next to them.

    ev, problems = load_evidence(path)                 # the evidence file, never raises, bad entries dropped with a warning
    fl = flagged_units(result)                         # result = engine.evaluate(...): every unit failing in some slice
    rows = annotate(fl, ev)                            # one row per flagged unit with its facts
    reqs = search_requests(fl, ev, model=None)         # what to look up in Gondor for the units that have no facts yet

ANNOTATE ONLY. Nothing here is read by `engine`, `classify`, `recommend` or `apply`, so no fact can change a verdict, a
recommendation or an approval (qa_assess_stage7d scans the sources for it and compares two builds). OFFLINE: this module
never opens a network connection and never runs the Gondor tool. It reads a `gondor_evidence.json` somebody (or the Gondor
Results Tool, run by the user) wrote, and lists the searches that would fill it in.

File format (version 1):
    {"version": 1, "source": "Gondor-Results-Tool", "generated": "2026-12-03",
     "units": {"US65080427": {"facts": [{"kind": "station", "text": "failed on one station only (gdrss3-84)", "date": "2026-11-30", "source": "..."}]}}}
kinds: station, code, firmware, rerun_reason, note.
"""
from __future__ import annotations

import json
import os
import re

KINDS = ("station", "code", "firmware", "rerun_reason", "note")
MAX_TEXT = 500
MAX_FACTS = 50
VERSION = 1


def norm_serial(s) -> str:
    return str(s).strip().upper()


def label(sl) -> str:
    return ", ".join("%s=%s" % (k, v) for k, v in sl.items()) or "(all)"


def load_evidence(path):
    """-> ({norm serial: [fact, ...]}, [problems]). A missing / unreadable / malformed file is a warning, never an error:
    the assessment is complete without evidence."""
    out, problems = {}, []
    if not path:
        return out, problems
    if not os.path.exists(path):
        return out, ["warning: gondor evidence file not found: %s (the search requests are still listed)" % path]
    try:
        with open(path, encoding="utf-8-sig") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        return out, ["warning: gondor evidence file unreadable (%s): %s" % (path, exc)]
    if not isinstance(doc, dict) or doc.get("version") != VERSION or not isinstance(doc.get("units"), dict):
        return out, ["warning: gondor evidence file ignored: expected an object with version %d and a units object" % VERSION]
    dropped = 0
    for ser, ent in doc["units"].items():
        facts = ent.get("facts") if isinstance(ent, dict) else None
        if not isinstance(facts, list):
            dropped += 1
            continue
        keep = []
        for f in facts[:MAX_FACTS]:
            if not (isinstance(f, dict) and f.get("kind") in KINDS and isinstance(f.get("text"), str) and f["text"].strip()):
                dropped += 1
                continue
            rec = {"kind": f["kind"], "text": f["text"].strip()[:MAX_TEXT]}
            for k in ("date", "source"):
                if isinstance(f.get(k), str) and f[k].strip():
                    rec[k] = f[k].strip()[:MAX_TEXT]
            keep.append(rec)
        dropped += max(0, len(facts) - MAX_FACTS)
        if keep:
            out.setdefault(norm_serial(ser), []).extend(keep)
    if dropped:
        problems.append("warning: gondor evidence: %d fact(s)/unit(s) dropped (unknown kind, empty text or wrong shape)" % dropped)
    return out, problems


def flagged_units(result):
    """Every unit that FAILS at least one slice of `result`, sorted by serial:
    [{serial, slices: [label, ...], worst_margin}] (labels in slice order; margin = the smallest margin over the failing slices)."""
    order = {s["key"]: i for i, s in enumerate(result["slices"])}
    lab = {s["key"]: label(s["slice"]) for s in result["slices"]}
    by = {}
    for u in result["units"]:
        if u["passed"]:
            continue
        d = by.setdefault(u["serial"], {"serial": u["serial"], "_k": [], "worst_margin": None})
        d["_k"].append(u["key"])
        m = u.get("margin")
        if m is not None and (d["worst_margin"] is None or m < d["worst_margin"]):
            d["worst_margin"] = m
    out = []
    for ser in sorted(by):
        d = by[ser]
        ks = sorted(set(d["_k"]), key=lambda k: order.get(k, 1 << 30))
        out.append({"serial": ser, "slices": [lab[k] for k in ks if k in lab], "worst_margin": d["worst_margin"]})
    return out


def annotate(flagged, evidence):
    """flagged_units output + the facts for each unit (matched on the stripped, upper-cased serial)."""
    return [{"serial": f["serial"], "slices": list(f["slices"]), "worst_margin": f["worst_margin"], "facts": list(evidence.get(norm_serial(f["serial"]), []))} for f in flagged]


_SAFE = re.compile(r"^[A-Za-z0-9_.\-]+$")


def search_requests(flagged, evidence, model=None):
    """What to look up in Gondor: one request per flagged unit that has NO facts yet. The command is TEXT for the user to run
    (the Gondor Results Tool is theirs); this module never runs it. A serial that is not a plain token is listed without a command."""
    out = []
    for f in flagged:
        if evidence.get(norm_serial(f["serial"])):
            continue
        ser = f["serial"]
        cmd = None
        if _SAFE.match(str(ser)) and (model is None or _SAFE.match(str(model))):
            cmd = "python -I gondor_named.py %s --list --refresh%s" % (ser, (" --model %s" % model) if model else "")
        out.append({"serial": ser, "why": "fails %d slice(s)" % len(f["slices"]), "slices": list(f["slices"]), "command": cmd})
    return out
