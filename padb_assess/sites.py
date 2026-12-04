"""Cross-site yield side by side (docs/V4_PLAN.md section 7, item 3): is an onboarding site's unit yield in line with the reference site's?

    res = compare_sites(ev, primary=None, min_units=6)            # from one engine evaluation (padb_assess.engine.evaluate)
    res, problems = compare_job(cfg, scenario=None, primary=None) # loads the job, applies the approved removals, compares
    csv_text, page = rows_csv(res), site_html(res, title)

A merged compare file (padb_v2's `_compare_merged.csv`, or any data whose Group text carries `Site: <name>`) already makes `Site` a slice
dimension, so the engine yields per site. This module only PIVOTS that result: one row per slice with the Site dimension taken out and,
for each site, the units, unit yield and Clopper-Pearson interval after the approved removals, then for every site other than the primary
the difference in yield (percentage points, cleaned) and a plain verdict:
    similar       the two intervals overlap
    different     the intervals do NOT overlap (a pointer, not a test: many slices are compared)
    inconclusive  either side has fewer scored units than `min_units` (no verdict is given)
    missing       the site, or the primary, has no units in this slice
The primary is the job's `primary_site` when present in the data, else the first site in natural order (stated in the result). It describes;
it never changes a verdict, a decision or an approval, and the engine, classifier and recommender do not import it.
"""
from __future__ import annotations

import csv
import html
import io
import math
from pathlib import Path

from .engine import _natkey, evaluate, load_frame
from .formats import approved_removals, load_json, validate_decisions, validate_scenarios
from .job import ensure_scenarios
from .recommend import pick_scenario


def site_dim(dims):
    """The slice dimension that carries the site (named `Site`, any case), or None."""
    for d in dims or []:
        if str(d).strip().lower() == "site":
            return d
    return None


def _slice_text(sl):
    return "; ".join("%s=%s" % (k, v) for k, v in sl.items()) or "(all)"


def compare_sites(ev, primary=None, min_units=6):
    """-> {"site_dim", "sites", "primary", "notes", "rows"} ; site_dim is None when the evaluation has no Site dimension."""
    dims = ev.get("slice_dims") or []
    sd = site_dim(dims)
    res = {"site_dim": sd, "sites": [], "primary": None, "notes": [], "rows": []}
    if sd is None:
        res["notes"].append("this data has no Site dimension (merge sites with compare_csv / a `Site: <name>` Group key): nothing to compare")
        return res
    sites = sorted({s["slice"][sd] for s in ev["slices"]}, key=_natkey)
    res["sites"] = sites
    if primary is not None and primary not in sites:
        res["notes"].append("primary site %r is not in this data (sites: %s); using %r" % (primary, ", ".join(sites), sites[0]))
        primary = None
    res["primary"] = primary if primary is not None else (sites[0] if sites else None)
    order, by = [], {}
    for s in ev["slices"]:
        other = {k: v for k, v in s["slice"].items() if k != sd}
        key = _slice_text(other)
        if key not in by:
            by[key] = {"slice": key, "dims": other, "sites": {}}
            order.append(key)
        by[key]["sites"][s["slice"][sd]] = {"collected": s["collected"], "cleaned": s["cleaned"], "removed": s["n_removed"]}
    pri = res["primary"]
    for key in order:
        row = by[key]
        row["vs"] = {}
        p = row["sites"].get(pri)
        for site in sites:
            if site == pri:
                continue
            q = row["sites"].get(site)
            if not p or not q or not p["cleaned"]["units"] or not q["cleaned"]["units"]:
                row["vs"][site] = {"diff_pp": None, "verdict": "missing"}
                continue
            diff = 100.0 * (q["cleaned"]["unit_yield"] - p["cleaned"]["unit_yield"])
            if p["cleaned"]["units"] < min_units or q["cleaned"]["units"] < min_units:
                verdict = "inconclusive"
            else:
                (pl, ph), (ql, qh) = p["cleaned"]["ci"], q["cleaned"]["ci"]
                verdict = "different" if (qh < pl or ql > ph) else "similar"
            row["vs"][site] = {"diff_pp": diff, "verdict": verdict}
        res["rows"].append(row)
    return res


def _cols(res):
    c = ["slice"]
    for s in res["sites"]:
        c += ["%s units" % s, "%s yield" % s, "%s ci_lo" % s, "%s ci_hi" % s, "%s removed" % s]
    for s in res["sites"]:
        if s != res["primary"]:
            c += ["%s vs %s (pp)" % (s, res["primary"]), "%s verdict" % s]
    return c


def _g(v):
    return "" if v is None or (isinstance(v, float) and not math.isfinite(v)) else "%.6g" % v


def _table(res):
    out = []
    for r in res["rows"]:
        line = [r["slice"]]
        for s in res["sites"]:
            e = r["sites"].get(s)
            c = e["cleaned"] if e else None
            line += [c["units"] if c else "", _g(c["unit_yield"]) if c else "", _g(c["ci"][0]) if c else "", _g(c["ci"][1]) if c else "",
                     e["removed"] if e else ""]
        for s in res["sites"]:
            if s != res["primary"]:
                v = r["vs"][s]
                line += [_g(v["diff_pp"]), v["verdict"]]
        out.append(line)
    return out


def rows_csv(res):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(_cols(res))
    w.writerows(_table(res))
    return buf.getvalue()


def site_html(res, title="Cross-site yield"):
    e = html.escape
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % e(str(c)) for c in line) for line in _table(res))
    notes = "".join("<li>%s</li>" % e(n) for n in res["notes"])
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>%s</title><style>body{font:13px Arial;margin:24px}"
            "table{border-collapse:collapse}td,th{border:1px solid #bbb;padding:3px 7px;font-size:12px}th{background:#eee}</style></head><body>"
            "<h1>%s</h1><p>Primary (reference) site: <b>%s</b>. Sites: %s. Unit yield after the approved removals, with its Clopper-Pearson "
            "interval. Verdict: 'similar' when the two intervals overlap, 'different' when they do not (a pointer, not a test: many slices are "
            "compared), 'inconclusive' with too few units, 'missing' when a site has no units in the slice.</p>%s<table><tr>%s</tr>%s</table>"
            "</body></html>" % (e(title), e(title), e(str(res["primary"])), e(", ".join(res["sites"])),
                                ("<ul>%s</ul>" % notes) if notes else "", "".join("<th>%s</th>" % e(c) for c in _cols(res)), body))


def compare_frame(frame, sdoc, removals, min_units, confidence, scenario=None, primary=None):
    """-> (res or None, problems)."""
    name, scen = pick_scenario(sdoc, scenario)
    if scen is None:
        return None, ["error: scenario %r is not in the scenarios file" % scenario]
    ev = evaluate(frame, scen, removed=removals, min_units=min_units, confidence=confidence, name=name)
    res = compare_sites(ev, primary, min_units)
    res["scenario"] = name
    return res, []


def compare_job(cfg, scenario=None, primary=None):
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
    res, errs = compare_frame(frame, sdoc, removals, int(cfg.get("min_units_per_slice", 6)), float(cfg.get("confidence", 0.90)), scenario,
                              primary or cfg.get("primary_site"))
    return res, pr + errs
