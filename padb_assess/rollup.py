"""Rolled-up yield (docs/V4_PLAN.md worklist item 5): the share of units that pass EVERY test they were measured in.

    res, problems = rollup_jobs(cfgs, scenario=None, by="slice", mode="all", collected=False, confidence=0.90)
    csv_text, units_text, page = tests_csv(res), units_csv(res), rollup_html(res, title)

A "test" is one slice of one assessment job (by="slice": band x temperature x condition dims) or one whole job (by="job": a unit passes it
only if it passes all of that job's slices it was measured in). Units are joined on the serial NUMBER STRING (exact match), so jobs from
different datasets only line up when they use the same serial spelling. A unit passes the roll-up iff it passes every test it was measured in.
Population (`mode`): "all" (default) = units measured in EVERY test (the same units judged by all tests); "any" = units measured in at least
one test (a missing test is skipped, not a pass). Units removed in a slice by an approved removal are NOT measured there (cleaned view);
`collected=True` ignores removals. The naive product of the per-test yields (each over its own units, and again over the roll-up
population) is shown beside it: it assumes failures are independent and is usually pessimistic because failures cluster in the same units.
Clopper-Pearson interval from `stats`. The limiting test = the one whose failures most often are the ONLY failure of a unit (fixing it alone
would raise the roll-up most). It describes only: no verdict, decision or yield of the per-job assessment changes, and nothing imports it
but its CLI.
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
from .stats import clopper_pearson

MODES = ("all", "any")
LEVELS = ("slice", "job")


def _slice_text(sl):
    return "; ".join("%s=%s" % (k, v) for k, v in sl.items()) or "(all)"


def tests_from_eval(ev, label, by="slice", collected=False):
    """-> {test name: {serial: passed}} from one evaluation. Removed (serial, slice) pairs are not measured unless `collected`."""
    out = {}
    for u in ev.get("units", []):
        if u["removed"] and not collected:
            continue
        name = label if by == "job" else "%s :: %s" % (label, _slice_text(u["slice"]))
        d = out.setdefault(name, {})
        s = str(u["serial"])
        d[s] = d.get(s, True) and bool(u["passed"])
    return out


def rollup(tests, mode="all", confidence=0.90):
    """tests: {name: {serial: passed}} -> result dict (see module doc). Pure function of its inputs."""
    names = list(tests)
    sets = [set(tests[n]) for n in names]
    if not names:
        pop = set()
    elif mode == "all":
        pop = set.intersection(*sets)
    else:
        pop = set.union(*sets)
    fails = {s: [n for n in names if s in tests[n] and not tests[n][s]] for s in pop}
    n = len(pop)
    k = sum(1 for s in pop if not fails[s])
    lo, hi = clopper_pearson(k, n, confidence) if n else (math.nan, math.nan)
    rows = []
    naive_own, naive_same = 1.0, 1.0
    for nm in names:
        d = tests[nm]
        own_n = len(d)
        own_k = sum(1 for v in d.values() if v)
        own_y = (own_k / own_n) if own_n else math.nan
        inr = [s for s in pop if s in d]
        in_k = sum(1 for s in inr if d[s])
        in_y = (in_k / len(inr)) if inr else math.nan
        only = sum(1 for s in pop if fails[s] == [nm])
        rows.append({"test": nm, "units": own_n, "units_fail": own_n - own_k, "yield": own_y,
                     "in_rollup": len(inr), "in_rollup_fail": len(inr) - in_k, "yield_in_rollup": in_y,
                     "only_failure": only, "gain_pct": (100.0 * only / n) if n else math.nan})
        if own_n:
            naive_own *= own_y
        if inr:
            naive_same *= in_y
    limiting = None
    if n:
        best = max(rows, key=lambda r: (r["only_failure"], r["in_rollup_fail"]))
        if best["in_rollup_fail"]:
            limiting = best["test"]
    fail_units = [{"serial": s, "tests": fails[s]} for s in sorted(pop) if fails[s]]
    return {"mode": mode, "confidence": confidence, "tests": rows, "population": n, "passed": k,
            "yield": (k / n) if n else math.nan, "ci": [lo, hi],
            "naive_own": naive_own if names else math.nan, "naive_same": naive_same if names else math.nan,
            "limiting": limiting, "fail_units": fail_units,
            "units_seen": len(set.union(*sets)) if sets else 0, "excluded": (len(set.union(*sets)) - n) if sets else 0}


def _evaluate_cfg(cfg, scenario):
    """-> (ev or None, problems) for one assess job: the same load / scenario / approved-removal steps the report uses."""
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
    ev = evaluate(frame, scen, removed=removals, min_units=int(cfg.get("min_units_per_slice", 6)),
                  confidence=float(cfg.get("confidence", 0.90)), name=name)
    return ev, pr


def rollup_jobs(cfgs, scenario=None, by="slice", mode="all", collected=False, confidence=0.90):
    """cfgs: list of (label, cfg) -> (res or None, problems). Never raises on data problems."""
    if by not in LEVELS or mode not in MODES:
        return None, ["error: by must be one of %s and mode one of %s" % (LEVELS, MODES)]
    if not cfgs:
        return None, ["error: no assessment jobs given"]
    labels = [lb for lb, _c in cfgs]
    if len(set(labels)) != len(labels):
        return None, ["error: job labels must be distinct (two jobs share a file name)"]
    tests, problems = {}, []
    for label, cfg in cfgs:
        ev, pr = _evaluate_cfg(cfg, scenario)
        problems += ["%s: %s" % (label, p) for p in pr]
        if ev is None:
            return None, problems
        tests.update(tests_from_eval(ev, label, by, collected))
    res = rollup(tests, mode, confidence)
    res.update({"by": by, "collected": collected, "jobs": labels})
    return res, problems


TCOLS = ["test", "units", "units_failing", "yield_pct", "in_rollup_population", "failing_in_population", "yield_in_population_pct",
         "only_failure_units", "roll_up_gain_pct"]


def _pc(v):
    return "" if v is None or (isinstance(v, float) and math.isnan(v)) else "%.1f" % (100.0 * v)


def _g(v):
    return "" if v is None or (isinstance(v, float) and math.isnan(v)) else "%.1f" % v


def _tline(r):
    return [r["test"], r["units"], r["units_fail"], _pc(r["yield"]), r["in_rollup"], r["in_rollup_fail"], _pc(r["yield_in_rollup"]),
            r["only_failure"], _g(r["gain_pct"])]


def tests_csv(res):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(TCOLS)
    for r in res["tests"]:
        w.writerow(_tline(r))
    return buf.getvalue()


def units_csv(res):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["serial", "failing_tests", "tests"])
    for u in res["fail_units"]:
        w.writerow([u["serial"], len(u["tests"]), " | ".join(u["tests"])])
    return buf.getvalue()


def headline(res):
    """The one-paragraph summary used by the page and the command line."""
    if not res["population"]:
        return "No unit is in the roll-up population (%s): nothing to report." % (
            "no unit was measured in every test" if res["mode"] == "all" else "no units")
    lo, hi = res["ci"]
    s = "Roll-up yield %s%% (%d of %d units pass every test they were measured in; %g%% interval %s%% to %s%%)" % (
        _pc(res["yield"]), res["passed"], res["population"], 100 * res["confidence"], _pc(lo), _pc(hi))
    s += "; naive product of the per-test yields %s%% (each test's own units) / %s%% (same units)" % (_pc(res["naive_own"]), _pc(res["naive_same"]))
    if res["limiting"]:
        s += "; limiting test: %s" % res["limiting"]
    return s


def rollup_html(res, title="Rolled-up yield"):
    e = html.escape
    notes = ["Population: %s (%d of %d units seen; %d excluded). A unit passes only if it passes every test it was measured in."
             % ("units measured in every test" if res["mode"] == "all" else "units measured in at least one test",
                res["population"], res["units_seen"], res["excluded"]),
             "View: %s; %s. Units are joined on the exact serial string."
             % ("as collected (removals ignored)" if res["collected"] else "after approved removals (a removed unit is not measured in that slice)",
                "one test per job" if res["by"] == "job" else "one test per slice"),
             "The naive product assumes independent failures; it is usually pessimistic because failures cluster in the same units. "
             "'Only failure' counts roll-up units whose single failing test this is: fixing it alone would lift the roll-up by that share."]
    trs = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % e(str(c)) for c in _tline(r)) for r in res["tests"])
    fu = "".join("<tr><td>%s</td><td>%s</td></tr>" % (e(u["serial"]), e(" | ".join(u["tests"]))) for u in res["fail_units"])
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>%s</title><style>body{font:13px Arial;margin:24px}table{border-collapse:collapse;margin-bottom:16px}"
            "td,th{border:1px solid #bbb;padding:3px 7px;font-size:12px}th{background:#eee}p.h{font-size:15px;background:#eef5ff;padding:8px;border:1px solid #9bb}</style></head>"
            "<body><h1>%s</h1><p class='h'>%s</p>%s<h2>Per test</h2><table><tr>%s</tr>%s</table>"
            "<h2>Failing units in the roll-up population</h2><table><tr><th>serial</th><th>failing tests</th></tr>%s</table></body></html>"
            % (e(title), e(title), e(headline(res)), "".join("<p>%s</p>" % e(x) for x in notes),
               "".join("<th>%s</th>" % e(c) for c in TCOLS), trs, fu))
