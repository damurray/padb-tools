"""Yield sensitivity per removal (docs/V4_PLAN.md worklist item 4): how much each single removal moves the unit yield of a slice.

    res, problems = sensitivity_job(cfg, scenario=None, target=None)
    rows_csv(res), slices_csv(res), sens_html(res, title)

Per slice, from the engine's own tallies (units kept after the approved removals, units collected):
    * `remove_also`: for every FAILING unit that is still kept, the yield if that one unit were removed too (n-1 units, the passing count
      unchanged);
    * `restore`: for every approved-removed unit, the yield if that removal were reversed (n+1 units, +1 passing when it passed);
    each with the point yield, the one-sided exact (Clopper-Pearson) lower bound at the job's confidence, the verdict before and after
    (meets / below / inconclusive, the same rule as `sanity.flips`: meets = point yield >= target; inconclusive = fewer than `min_units`)
    and whether that single change flips the verdict;
    * a slice line: yield now and its lower bound, the number of failing kept units, and `removals_to_target` / `removals_to_demonstrate` = the
      fewest failing units one would have to remove for the point yield / the lower bound to reach the target (None when it cannot be reached
      by removing failing units), with the units left, so the reader sees how many removals a claim rests on.
Removing a failing unit can never lower the yield; restoring one can never raise it: the table says how much, unit by unit. It describes
only: no verdict, decision or yield changes and nothing imports it but its CLI.
"""
from __future__ import annotations

import csv
import html
import io
import math
from pathlib import Path

from .engine import evaluate, load_frame
from .formats import approved_removals, load_json, validate_decisions, validate_scenarios
from .job import ensure_scenarios
from .recommend import pick_scenario
from .stats import clopper_pearson, cp_lower


def _state(n, k, min_units, target):
    if n < min_units:
        return "inconclusive"
    return "meets" if (n and k / n >= target) else "below"


def _slice_text(sl):
    return "; ".join("%s=%s" % (kk, v) for kk, v in sl.items()) or "(all)"


def _yield(k, n):
    return (k / n) if n else math.nan


def _lower(k, n, confidence):
    return cp_lower(k, n, confidence) if n else math.nan


def _side(n, k, min_units, target, confidence):
    return {"units": n, "passed": k, "yield": _yield(k, n), "lower": _lower(k, n, confidence), "state": _state(n, k, min_units, target)}


def sensitivity(ev, target=0.90, confidence=None):
    """-> {"target", "confidence", "rows", "slices"} from an evaluation `ev` (pure function of its inputs)."""
    conf = float(ev.get("confidence", 0.90)) if confidence is None else confidence
    mu = int(ev.get("min_units", 6))
    by_key = {}
    for u in ev.get("units", []):
        by_key.setdefault(u["key"], []).append(u)
    rows, slices = [], []
    for s in ev["slices"]:
        cl, co = s["cleaned"], s["collected"]
        n, f = cl["units"], cl["units_fail"]
        k = n - f
        now = _side(n, k, mu, target, conf)
        flips = 0
        failing_kept = sorted(u["serial"] for u in by_key.get(s["key"], []) if not u["removed"] and not u["passed"])
        for ser in failing_kept:
            aft = _side(n - 1, k, mu, target, conf)
            rows.append(_row(s, ser, "remove_also", now, aft))
            flips += rows[-1]["flips"]
        for u in sorted(by_key.get(s["key"], []), key=lambda x: str(x["serial"])):
            if not u["removed"]:
                continue
            aft = _side(n + 1, k + (1 if u["passed"] else 0), mu, target, conf)
            rows.append(_row(s, u["serial"], "restore", now, aft))
            flips += rows[-1]["flips"]
        to_t = to_d = None
        left_t = left_d = None
        for r in range(0, len(failing_kept) + 1):
            m = n - r
            if m <= 0:
                break
            if to_t is None and k / m >= target:
                to_t, left_t = r, m
            if to_d is None and k > 0 and cp_lower(k, m, conf) >= target:
                to_d, left_d = r, m
        slices.append({"slice": _slice_text(s["slice"]), "key": s["key"], "units": n, "failing_kept": len(failing_kept), "yield": now["yield"],
                       "lower": now["lower"], "state": now["state"], "removed": co["units"] - n, "single_flips": flips,
                       "removals_to_target": to_t, "units_left_target": left_t, "removals_to_demonstrate": to_d, "units_left_demonstrate": left_d})
    return {"target": target, "confidence": conf, "rows": rows, "slices": slices}


def _row(s, serial, action, now, aft):
    d = aft["yield"] - now["yield"] if not (math.isnan(aft["yield"]) or math.isnan(now["yield"])) else math.nan
    return {"slice": _slice_text(s["slice"]), "key": s["key"], "serial": str(serial), "action": action,
            "units_now": now["units"], "yield_now": now["yield"], "lower_now": now["lower"], "state_now": now["state"],
            "units_after": aft["units"], "yield_after": aft["yield"], "lower_after": aft["lower"], "state_after": aft["state"],
            "delta": d, "flips": 1 if now["state"] != aft["state"] else 0}


def _pc(v):
    return "" if v is None or (isinstance(v, float) and math.isnan(v)) else "%.1f" % (100.0 * v)


def _dp(v):
    return "" if v is None or (isinstance(v, float) and math.isnan(v)) else "%+.1f" % (100.0 * v)


RCOLS = ["slice", "serial", "action", "units_now", "yield_now_pct", "lower_now_pct", "verdict_now", "units_after", "yield_after_pct", "lower_after_pct",
         "verdict_after", "change_pts", "flips_verdict"]
SCOLS = ["slice", "units", "yield_pct", "lower_pct", "verdict", "failing_kept", "removed", "single_removal_flips", "removals_to_target", "units_left_at_target",
         "removals_to_demonstrate", "units_left_at_demonstrate"]


def _rline(r):
    return [r["slice"], r["serial"], r["action"], r["units_now"], _pc(r["yield_now"]), _pc(r["lower_now"]), r["state_now"], r["units_after"],
            _pc(r["yield_after"]), _pc(r["lower_after"]), r["state_after"], _dp(r["delta"]), "yes" if r["flips"] else "no"]


def _blank(v):
    return "" if v is None else v


def _sline(s):
    return [s["slice"], s["units"], _pc(s["yield"]), _pc(s["lower"]), s["state"], s["failing_kept"], s["removed"], s["single_flips"],
            _blank(s["removals_to_target"]), _blank(s["units_left_target"]), _blank(s["removals_to_demonstrate"]), _blank(s["units_left_demonstrate"])]


def _csv(cols, lines):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    for ln in lines:
        w.writerow(ln)
    return buf.getvalue()


def rows_csv(res):
    return _csv(RCOLS, [_rline(r) for r in res["rows"]])


def slices_csv(res):
    return _csv(SCOLS, [_sline(s) for s in res["slices"]])


NOTES = ("Removing a failing unit never lowers a slice's yield and restoring one never raises it; this table shows how much, one unit at a time. "
         "Verdict = meets when the point yield reaches the target, inconclusive under the minimum unit count. 'Lower' is the one-sided exact lower bound "
         "on the unit yield at the job's confidence. 'Removals to target' is how many failing units would have to go for the point yield to reach the target "
         "(to demonstrate: for the lower bound to); every one of them is a unit not counted, so judge it against the evidence for removing each.")


def sens_html(res, title="Yield sensitivity per removal"):
    e = html.escape
    head = "Target yield %g%% at %g%% confidence; %d removal what-ifs over %d slices; %d change a verdict." % (
        100 * res["target"], 100 * res["confidence"], len(res["rows"]), len(res["slices"]), sum(r["flips"] for r in res["rows"]))
    sl = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % e(str(c)) for c in _sline(s)) for s in res["slices"])
    rw = "".join("<tr%s>%s</tr>" % (" class='f'" if r["flips"] else "", "".join("<td>%s</td>" % e(str(c)) for c in _rline(r))) for r in res["rows"])
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>%s</title><style>body{font:13px Arial;margin:24px}table{border-collapse:collapse;margin-bottom:16px}"
            "td,th{border:1px solid #bbb;padding:3px 7px;font-size:12px}th{background:#eee}tr.f td{background:#ffe9b0}p.w{background:#fff3cd;padding:8px;border:1px solid #e0c060}</style></head>"
            "<body><h1>%s</h1><p>%s</p><p class='w'>%s</p><h2>Per slice</h2><table><tr>%s</tr>%s</table><h2>Per removal (highlighted = flips the verdict)</h2>"
            "<table><tr>%s</tr>%s</table></body></html>"
            % (e(title), e(title), e(head), e(NOTES), "".join("<th>%s</th>" % e(c) for c in SCOLS), sl, "".join("<th>%s</th>" % e(c) for c in RCOLS), rw))


def sensitivity_job(cfg, scenario=None, target=None):
    """-> (res or None, problems). Never raises on data problems."""
    frame, pr = load_frame(cfg)
    if frame is None:
        return None, pr
    ensure_scenarios(cfg)
    sdoc, e1 = load_json(cfg["scenarios_file"], "scenarios")
    bad = list(e1) + (validate_scenarios(sdoc) if not e1 else [])
    removals = []
    if Path(cfg["decisions_file"]).exists():
        ddoc, e2 = load_json(cfg["decisions_file"], "decisions")
        bad += list(e2)
        if not e2:
            v = validate_decisions(ddoc)
            bad += v
            if not v:
                removals = approved_removals(ddoc)
    if bad:
        return None, pr + ["error: " + b for b in bad]
    name, scen = pick_scenario(sdoc, scenario)
    if scen is None:
        return None, pr + ["error: scenario %r is not in the scenarios file" % scenario]
    conf = float(cfg.get("confidence", 0.90))
    ev = evaluate(frame, scen, removed=removals, min_units=int(cfg.get("min_units_per_slice", 6)), confidence=conf, name=name)
    tgt = float(target) if target is not None else float(cfg.get("target_yield", cfg.get("reliability", 0.90)))
    if not 0.0 < tgt < 1.0:
        return None, pr + ["error: target yield must be strictly between 0 and 1"]
    res = sensitivity(ev, tgt, conf)
    res["scenario"] = name
    return res, pr
