"""Per-slice normality check of the unit worst margins (docs/V4_PLAN.md worklist item 1).

    res = check_normality(ev, alpha=0.05)               # ev = engine.evaluate(...)
    res, problems = normality_job(cfg, scenario=None, alpha=0.05)
    csv_text, page = rows_csv(res), normality_html(res, title)

Cpk (capability.py) and the margin form of the sample-size rule assume the unit worst margins are roughly normal and do not test it.
This module tests it, per slice, on the same sample: one number per unit = its worst margin (`engine.evaluate` puts it on every unit row).
Each slice is shown TWICE:
    kept   the units that stay (after the approved removals)
    all    every collected unit, removed ones included
because removing the worst unit pulls the rest toward "normal": a slice that looks normal only after the removal says so (`flips`).
Per sample: n, Shapiro-Wilk W and p (scipy), sample skewness and excess kurtosis (bias-corrected), and a Q-Q plot (inline SVG).
Verdicts: `no_evidence_against` (p >= alpha), `not_normal` (p < alpha), `zero_spread` (all margins equal), `too_few` (< 3 units).
It never says "normal": with fewer than `LOW_POWER_N` (20) units the test cannot see anything but gross departures, and every row
under that says so. It describes only: it changes no verdict, decision or capability number, and nothing imports it but its CLI.
"""
from __future__ import annotations

import csv
import html
import io
import math
from pathlib import Path
from statistics import NormalDist

from .engine import evaluate, load_frame
from .formats import approved_removals, load_json, validate_decisions, validate_scenarios
from .job import ensure_scenarios
from .recommend import pick_scenario

LOW_POWER_N = 20
DEFAULT_ALPHA = 0.05


def describe(margins, alpha=DEFAULT_ALPHA):
    """-> {"n", "W", "p", "skew", "kurt", "verdict"} for one sample of unit worst margins (NaN / inf dropped)."""
    from scipy import stats
    v = sorted(float(m) for m in margins if m is not None and math.isfinite(float(m)))
    n = len(v)
    out = {"n": n, "W": None, "p": None, "skew": None, "kurt": None, "verdict": "too_few"}
    if n < 3:
        return out
    if v[0] == v[-1]:
        out["verdict"] = "zero_spread"
        return out
    w, p = stats.shapiro(v)
    out["W"], out["p"] = float(w), float(p)
    out["skew"] = float(stats.skew(v, bias=False))
    if n >= 4:
        out["kurt"] = float(stats.kurtosis(v, bias=False))
    out["verdict"] = "not_normal" if p < alpha else "no_evidence_against"
    return out


def qq_points(margins):
    """-> [(theoretical normal quantile, margin)] sorted, plotting positions (i - 0.375) / (n + 0.25) (Blom)."""
    v = sorted(float(m) for m in margins if m is not None and math.isfinite(float(m)))
    n = len(v)
    nd = NormalDist()
    return [(nd.inv_cdf((i + 1 - 0.375) / (n + 0.25)), v[i]) for i in range(n)]


def check_normality(ev, alpha=DEFAULT_ALPHA):
    """-> {"alpha", "rows": [{"slice", "kept", "all", "flips", "note", "qq_kept"}]} over the evaluation's slices."""
    by = {}
    for u in ev.get("units", []):
        by.setdefault(u["key"], []).append(u)
    rows = []
    for s in ev["slices"]:
        us = by.get(s["key"], [])
        kept_m = [u["margin"] for u in us if not u["removed"]]
        all_m = [u["margin"] for u in us]
        kept, allr = describe(kept_m, alpha), describe(all_m, alpha)
        decided = ("no_evidence_against", "not_normal")
        flips = kept["verdict"] in decided and allr["verdict"] in decided and kept["verdict"] != allr["verdict"]
        removed = allr["n"] - kept["n"]
        notes = []
        if kept["n"] < LOW_POWER_N:
            notes.append("low power: %d unit(s), under %d; a normal-looking result is weak evidence" % (kept["n"], LOW_POWER_N))
        if flips:
            notes.append("verdict differs with the %d removed unit(s) included" % removed)
        rows.append({"slice": "; ".join("%s=%s" % (k, v) for k, v in s["slice"].items()) or "(all)", "kept": kept, "all": allr,
                     "removed": removed, "flips": flips, "note": "; ".join(notes), "qq_kept": qq_points(kept_m)})
    return {"alpha": alpha, "rows": rows}


COLS = ["slice", "n_kept", "W_kept", "p_kept", "skew_kept", "kurt_kept", "verdict_kept", "n_all", "W_all", "p_all", "skew_all", "kurt_all",
        "verdict_all", "removed", "flips", "note"]


def _g(v):
    return "" if v is None or (isinstance(v, float) and not math.isfinite(v)) else "%.6g" % v


def _line(r):
    k, a = r["kept"], r["all"]
    return [r["slice"], k["n"], _g(k["W"]), _g(k["p"]), _g(k["skew"]), _g(k["kurt"]), k["verdict"],
            a["n"], _g(a["W"]), _g(a["p"]), _g(a["skew"]), _g(a["kurt"]), a["verdict"], r["removed"], "yes" if r["flips"] else "no", r["note"]]


def rows_csv(res):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLS)
    for r in res["rows"]:
        w.writerow(_line(r))
    return buf.getvalue()


def qq_svg(pts, size=150):
    """A small Q-Q plot: points + the line through the quartiles. Static, no script."""
    if len(pts) < 3:
        return ""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    if y1 == y0:
        return ""
    pad = 10

    def sx(x):
        return pad + (x - x0) / (x1 - x0) * (size - 2 * pad) if x1 > x0 else size / 2

    def sy(y):
        return size - pad - (y - y0) / (y1 - y0) * (size - 2 * pad)
    n = len(pts)
    q1, q3 = pts[int(0.25 * (n - 1))], pts[int(round(0.75 * (n - 1)))]
    line = ""
    if q3[0] > q1[0]:
        m = (q3[1] - q1[1]) / (q3[0] - q1[0])
        a, b = x0, x1
        line = "<line x1='%.1f' y1='%.1f' x2='%.1f' y2='%.1f' stroke='#c00' stroke-width='1'/>" % (sx(a), sy(q1[1] + m * (a - q1[0])), sx(b), sy(q1[1] + m * (b - q1[0])))
    dots = "".join("<circle cx='%.1f' cy='%.1f' r='2.5' fill='#036'/>" % (sx(x), sy(y)) for x, y in pts)
    return "<svg width='%d' height='%d' viewBox='0 0 %d %d' xmlns='http://www.w3.org/2000/svg'><rect width='%d' height='%d' fill='none' stroke='#999'/>%s%s</svg>" % (
        size, size, size, size, size, size, line, dots)


def normality_html(res, title="Normality of unit worst margins"):
    e = html.escape
    body = []
    for r in res["rows"]:
        cells = "".join("<td>%s</td>" % e(str(c)) for c in _line(r))
        body.append("<tr>%s<td>%s</td></tr>" % (cells, qq_svg(r["qq_kept"])))
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>%s</title><style>body{font:13px Arial;margin:24px}table{border-collapse:collapse}"
            "td,th{border:1px solid #bbb;padding:3px 7px;font-size:12px}th{background:#eee}</style></head><body><h1>%s</h1>"
            "<p>Shapiro-Wilk on each unit's worst margin, per slice, for the units that stay (kept) and for every collected unit (all). Significance level "
            "%s. Cpk and the margin-form sample size assume roughly normal margins; this tests that. With fewer than %d units the test sees only gross "
            "departures, so 'no_evidence_against' is NOT evidence of normality. 'flips = yes' means removing units changed the verdict. Q-Q plot: kept units, "
            "the line passes through the quartiles.</p><table><tr>%s<th>Q-Q (kept)</th></tr>%s</table></body></html>"
            % (e(title), e(title), e(str(res["alpha"])), LOW_POWER_N, "".join("<th>%s</th>" % e(c) for c in COLS), "".join(body)))


def normality_job(cfg, scenario=None, alpha=DEFAULT_ALPHA):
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
    ev = evaluate(frame, scen, removed=removals, min_units=int(cfg.get("min_units_per_slice", 6)),
                  confidence=float(cfg.get("confidence", 0.90)), name=name)
    res = check_normality(ev, alpha)
    res["scenario"] = name
    return res, pr
