"""Early-warning margin (docs/V4_PLAN.md worklist item 4b): how well the margin at a few screening points predicts a unit's final worst margin.

    res, problems = earlywarn_job(cfg, scenario=None, points=None, every=4, min_fail=3)
    rows_csv(res), units_csv(res), warn_html(res, title)

Per slice (band x temperature x condition dims), over the units that STAY (approved removals applied):
    * the FINAL margin W of a unit = its worst (smallest) margin over all its scored points in the slice (negative = fails; the engine's
      `margin_vector`, limit-first); the SCREENING margin S = its worst margin over the screening points only. S >= W always (a subset's
      minimum), so a screen can only be optimistic;
    * screening points: `points` = explicit x values (data units) used in every slice, or else every `every`-th point of the slice's sorted
      sweep starting at the first (to judge the pre-test set, pass its points);
    * how well S tracks W: Pearson r, Spearman rho (average ranks), the least-squares line W = a + b S, the mean and largest gap S - W, and the
      leave-one-unit-out RMS error of that line; needs >= 4 units with a screening margin and non-constant S and W;
    * a warning rule "flag a unit when S <= T" with T the largest S among the FAILING units (the loosest threshold that flags every failing
      unit in this sample): how many units it flags, the passing units flagged (false alarms), and a leave-one-unit-out catch rate (T rebuilt
      without the unit: would it still have been flagged?); needs >= `min_fail` failing units.
Units with no scored point at a screening point cannot be screened and are counted apart. ~15 units: the numbers are leads, not estimates
to quote; failure modes not seen in the sample are not covered. It describes only: no verdict, decision or yield changes, and nothing
imports it but its CLI.
"""
from __future__ import annotations

import csv
import html
import io
import math
from pathlib import Path

import numpy as np

from .engine import _slice_column, evaluate, fail_vector, load_frame, margin_vector
from .formats import approved_removals, load_json, slice_key, validate_decisions, validate_scenarios
from .job import ensure_scenarios
from .recommend import pick_scenario

DEFAULT_EVERY = 4
DEFAULT_MIN_FAIL = 3
MIN_CORR_UNITS = 4
CAVEATS = ("About 15 units: read these as leads, not estimates to quote. A screen only knows the failure modes this sample showed. "
           "S can only be equal to or better than the final margin W (a subset's worst), so a screen is always optimistic about a unit; "
           "the warning threshold is the loosest one that flags every failing unit seen, so its false alarms are the price of catching them all.")


def xkey(x):
    """The point identity used to match screening points: x to 10 significant digits (what the points csv writes)."""
    return float("%.10g" % float(x))


def _slice_text(sl):
    return "; ".join("%s=%s" % (k, v) for k, v in sl.items()) or "(all)"


def _corr(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < MIN_CORR_UNITS or np.ptp(a) == 0 or np.ptp(b) == 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def _ranks(v):
    from scipy.stats import rankdata
    return rankdata(v, method="average")


def _fit(s, w):
    s, w = np.asarray(s, float), np.asarray(w, float)
    vs = float(np.var(s))
    if vs == 0:
        return None
    b = float(np.mean((s - s.mean()) * (w - w.mean())) / vs)
    return (float(w.mean() - b * s.mean()), b)


def _loo_rmse(s, w):
    s, w = np.asarray(s, float), np.asarray(w, float)
    err = []
    for i in range(len(s)):
        keep = np.arange(len(s)) != i
        f = _fit(s[keep], w[keep])
        if f is None:
            return None
        err.append(w[i] - (f[0] + f[1] * s[i]))
    return float(math.sqrt(sum(e * e for e in err) / len(err)))


def analyse_slice(units, min_fail=DEFAULT_MIN_FAIL):
    """units: [(serial, W, S or None, failed)] -> metrics dict (pure function; see the module doc)."""
    use = [u for u in units if u[2] is not None]
    out = {"units": len(units), "screened": len(use), "unscreened": len(units) - len(use), "pearson": None, "spearman": None, "slope": None, "intercept": None,
           "mean_gap": None, "max_gap": None, "loo_rmse": None, "failing": sum(1 for u in use if u[3]), "threshold": None, "flagged": None,
           "false_alarms": None, "passing": sum(1 for u in use if not u[3]), "louo_caught": None, "louo_total": None, "note": ""}
    if not use:
        out["note"] = "no unit has a scored point at a screening point"
        return out
    W = [u[1] for u in use]
    S = [u[2] for u in use]
    gaps = [s - w for s, w in zip(S, W)]
    out["mean_gap"], out["max_gap"] = float(sum(gaps) / len(gaps)), float(max(gaps))
    out["pearson"] = _corr(S, W)
    out["spearman"] = _corr(_ranks(S), _ranks(W)) if len(use) >= MIN_CORR_UNITS else None
    f = _fit(S, W) if len(use) >= MIN_CORR_UNITS else None
    if f is not None and out["pearson"] is not None:
        out["intercept"], out["slope"] = f
        out["loo_rmse"] = _loo_rmse(S, W)
    notes = []
    if len(use) < MIN_CORR_UNITS:
        notes.append("fewer than %d screened units: no correlation" % MIN_CORR_UNITS)
    elif out["pearson"] is None:
        notes.append("screening or final margins are all equal: no correlation")
    fails = [u for u in use if u[3]]
    if not fails:
        notes.append("no failing unit: no warning threshold to learn")
    elif len(fails) < min_fail:
        notes.append("%d failing unit(s), under %d: no warning threshold" % (len(fails), min_fail))
    else:
        thr = max(u[2] for u in fails)
        flagged = [u for u in use if u[2] <= thr]
        out["threshold"] = thr
        out["flagged"] = len(flagged)
        out["false_alarms"] = sum(1 for u in flagged if not u[3])
        caught = 0
        for i, u in enumerate(fails):
            other = [x[2] for j, x in enumerate(fails) if j != i]
            if other and u[2] <= max(other):         # no other failing unit: nothing to build a threshold from, so it is not caught
                caught += 1
        out["louo_caught"], out["louo_total"] = caught, len(fails)
        if caught < len(fails):
            notes.append("%d of %d failing unit(s) would NOT have been flagged by a threshold built without them" % (len(fails) - caught, len(fails)))
    if out["unscreened"]:
        notes.append("%d unit(s) have no scored point at a screening point" % out["unscreened"])
    out["note"] = "; ".join(notes)
    return out


def build_earlywarn(frame, ev, scenario, points=None, every=DEFAULT_EVERY, min_fail=DEFAULT_MIN_FAIL):
    """-> {"points", "every", "min_fail", "rows", "units"} from an evaluation `ev` of `frame` under `scenario`."""
    rows = frame.rows
    fail, scored, _ex, _basis = fail_vector(rows, scenario)
    mg = margin_vector(rows, scenario)
    dims = frame.slice_dims
    cols = [_slice_column(frame, d) for d in dims]
    keys = [slice_key({d: str(cols[j].iat[i]) for j, d in enumerate(dims)}) for i in range(len(rows))]
    removed = {(u["serial"], u["key"]) for u in ev.get("units", []) if u["removed"]}
    xs = rows["x"].to_numpy()
    ser = rows["serial"].to_numpy()
    sweep = {}
    for i in range(len(rows)):
        if scored[i] and (str(ser[i]), keys[i]) not in removed:
            sweep.setdefault(keys[i], set()).add(xkey(xs[i]))
    explicit = None if points is None else {xkey(p) for p in points}
    screen = {}
    for k, xs_ in sweep.items():
        srt = sorted(xs_)
        screen[k] = (set(srt) & explicit) if explicit is not None else set(srt[::every])
    acc = {}
    for i in range(len(rows)):
        k = keys[i]
        if not scored[i] or (str(ser[i]), k) in removed:
            continue
        u = acc.setdefault(k, {}).setdefault(str(ser[i]), [math.inf, math.inf, False])
        m = float(mg[i])
        u[0] = min(u[0], m)
        if xkey(xs[i]) in screen[k]:
            u[1] = min(u[1], m)
        u[2] = u[2] or bool(fail[i])
    out_rows, out_units = [], []
    for s in ev["slices"]:
        k = s["key"]
        per = acc.get(k, {})
        units = [(sr, v[0], (None if math.isinf(v[1]) else v[1]), v[2]) for sr, v in sorted(per.items())]
        met = analyse_slice(units, min_fail)
        met.update({"slice": _slice_text(s["slice"]), "key": k, "sweep_points": len(sweep.get(k, ())), "screen_points": len(screen.get(k, ()))})
        if not sweep.get(k):
            met["note"] = "no scored points for the units that stay"
        out_rows.append(met)
        thr = met["threshold"]
        for sr, w, sc, fl in units:
            out_units.append({"slice": met["slice"], "serial": sr, "screen_margin": sc, "final_margin": w, "fails": fl,
                              "flagged": (None if (sc is None or thr is None) else sc <= thr)})
    return {"points": None if points is None else sorted(explicit), "every": every, "min_fail": min_fail, "rows": out_rows, "units": out_units}


def _g(v, f="%.3f"):
    return "" if v is None or (isinstance(v, float) and math.isnan(v)) else f % v


RCOLS = ["slice", "units", "screened_units", "sweep_points", "screening_points", "pearson_r", "spearman_rho", "slope", "intercept", "mean_gap", "max_gap",
         "loo_rmse", "failing_units", "threshold", "flagged", "false_alarms", "louo_caught", "louo_of", "note"]
UCOLS = ["slice", "serial", "screening_margin", "final_margin", "fails", "flagged"]


def _rline(r):
    return [r["slice"], r["units"], r["screened"], r["sweep_points"], r["screen_points"], _g(r["pearson"]), _g(r["spearman"]), _g(r["slope"]), _g(r["intercept"]),
            _g(r["mean_gap"]), _g(r["max_gap"]), _g(r["loo_rmse"]), r["failing"], _g(r["threshold"]), "" if r["flagged"] is None else r["flagged"],
            "" if r["false_alarms"] is None else r["false_alarms"], "" if r["louo_total"] is None else r["louo_caught"], "" if r["louo_total"] is None else r["louo_total"], r["note"]]


def _uline(u):
    return [u["slice"], u["serial"], _g(u["screen_margin"], "%.6g"), _g(u["final_margin"], "%.6g"), "yes" if u["fails"] else "no",
            "" if u["flagged"] is None else ("yes" if u["flagged"] else "no")]


def _csv(cols, lines):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    for ln in lines:
        w.writerow(ln)
    return buf.getvalue()


def rows_csv(res):
    return _csv(RCOLS, [_rline(r) for r in res["rows"]])


def units_csv(res):
    return _csv(UCOLS, [_uline(u) for u in res["units"]])


def warn_html(res, title="Early-warning margin"):
    e = html.escape
    how = ("explicit screening points: %s" % ", ".join("%g" % p for p in res["points"])) if res["points"] is not None else \
        "every %d-th point of each slice's sweep, starting at the first" % res["every"]
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % e(str(c)) for c in _rline(r)) for r in res["rows"])
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>%s</title><style>body{font:13px Arial;margin:24px}table{border-collapse:collapse}"
            "td,th{border:1px solid #bbb;padding:3px 7px;font-size:12px}th{background:#eee}p.w{background:#fff3cd;padding:8px;border:1px solid #e0c060}</style></head>"
            "<body><h1>%s</h1><p>Screening: %s. Slices with fewer than %d failing units get no warning threshold.</p><p class='w'><b>Read this first.</b> %s</p>"
            "<p>S = a unit's worst margin at the screening points, W = its worst margin over the whole sweep (negative = fails). Flag a unit when S &lt;= the threshold "
            "(the largest S among failing units). 'louo' = leave-one-unit-out.</p><table><tr>%s</tr>%s</table></body></html>"
            % (e(title), e(title), e(how), res["min_fail"], e(CAVEATS), "".join("<th>%s</th>" % e(c) for c in RCOLS), body))


def earlywarn_job(cfg, scenario=None, points=None, every=DEFAULT_EVERY, min_fail=DEFAULT_MIN_FAIL):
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
    res = build_earlywarn(frame, ev, scen, points, every, min_fail)
    res["scenario"] = name
    return res, pr
