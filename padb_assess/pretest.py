"""Pre-test point set (docs/V4_PLAN.md worklist item 2): a short list of test points that would have caught the failing units.

    res, problems = pretest_job(cfg, scenario=None, min_fail=3, seconds=None)
    csv_text, points_text, page = rows_csv(res), points_csv(res), pretest_html(res, title)

Question answered: "if the full sweep is too slow to run on every unit first, which few points would have flagged the units that
failed?"  Per slice (band x temperature x condition dims), over the units that STAY (approved removals applied):
    * a failing pair = one kept unit that fails in the slice; its failing points = the x values where it fails (strict, limit-first,
      the same `fail_vector` the yield uses);
    * a greedy set cover picks the point that catches the most not-yet-caught failing units (ties: the smallest x), until every failing
      unit is caught;
    * leave-one-unit-out: rebuild the set without unit i and ask whether it still catches unit i. That catch rate is the honest
      estimate for a NEW failing unit; the in-sample "caught" is 100% by construction and says nothing.
A slice with fewer than `min_fail` failing units (default 3) is NOT reduced: its whole sweep stays in the set (nothing reliable to learn
from). A unit that never fails in a slice has no failing point, so the set cannot fail it: no false fails by construction.
Caveats printed on every page: it only knows the failure modes this sample showed, ~15 units overfit easily, and it is a screen to run
first, not a release test. It describes only: it changes no verdict, decision or yield, and nothing imports it but its CLI.
"""
from __future__ import annotations

import csv
import html
import io
import math
from pathlib import Path

from .engine import _slice_column, evaluate, fail_vector, load_frame
from .formats import approved_removals, load_json, slice_key, validate_decisions, validate_scenarios
from .job import ensure_scenarios
from .recommend import pick_scenario

DEFAULT_MIN_FAIL = 3
CAVEATS = ("It knows only the failure modes this sample showed; a new failure mode elsewhere in the sweep is not caught. "
           "With about 15 units the set overfits easily: read the leave-one-unit-out rate, not the in-sample 100%. "
           "It is a screen to run first, not a release test: units that pass it still need the full sweep before release.")


def greedy_cover(pairs):
    """pairs: list of sets of point ids (one per failing unit). -> ordered list of chosen points, [(point, newly_caught)].

    Each step takes the point inside the most not-yet-caught sets (ties: the smallest point). A pair with an empty set cannot be caught and is skipped.
    """
    left = [set(p) for p in pairs if p]
    out = []
    while left:
        cnt = {}
        for p in left:
            for pt in p:
                cnt[pt] = cnt.get(pt, 0) + 1
        best = min(cnt, key=lambda pt: (-cnt[pt], pt))
        out.append((best, cnt[best]))
        left = [p for p in left if best not in p]
    return out


def louo(pair_sets):
    """Leave-one-unit-out: -> number of failing units whose own failing points hit the set built from all the OTHER units."""
    caught = 0
    for i, mine in enumerate(pair_sets):
        rest = pair_sets[:i] + pair_sets[i + 1:]
        chosen = {pt for pt, _n in greedy_cover(rest)}
        if mine & chosen:
            caught += 1
    return caught


def _slice_text(sl):
    return "; ".join("%s=%s" % (k, v) for k, v in sl.items()) or "(all)"


def build_pretest(frame, ev, scenario, min_fail=DEFAULT_MIN_FAIL, seconds=None):
    """-> {"min_fail", "seconds", "rows", "points", "totals"} from an evaluation `ev` of `frame` under `scenario`."""
    rows = frame.rows
    fail, scored, _ex, _basis = fail_vector(rows, scenario)
    dims = frame.slice_dims
    cols = [_slice_column(frame, d) for d in dims]
    keys = []
    for i in range(len(rows)):
        keys.append(slice_key({d: str(cols[j].iat[i]) for j, d in enumerate(dims)}))
    removed = {(u["serial"], u["key"]) for u in ev.get("units", []) if u["removed"]}
    xs = rows["x"].to_numpy()
    ser = rows["serial"].to_numpy()
    all_x, fail_x = {}, {}                  # slice key -> set of x ; slice key -> {serial: set of failing x}
    for i in range(len(rows)):
        if not scored[i]:
            continue
        k = keys[i]
        if (str(ser[i]), k) in removed:
            continue
        x = float(xs[i])
        all_x.setdefault(k, set()).add(x)
        if fail[i]:
            fail_x.setdefault(k, {}).setdefault(str(ser[i]), set()).add(x)
    out_rows, out_pts = [], []
    tot = {"points": 0, "set": 0, "fail_units": 0, "louo_caught": 0, "louo_total": 0}
    for s in ev["slices"]:
        k = s["key"]
        pts = sorted(all_x.get(k, ()))
        per_unit = fail_x.get(k, {})
        sets = [per_unit[u] for u in sorted(per_unit)]
        n_f = len(sets)
        row = {"slice": _slice_text(s["slice"]), "key": k, "units": s["cleaned"]["units"],
               "fail_units": n_f, "total_points": len(pts), "set_points": 0, "mode": "", "louo_caught": None, "louo_total": None, "note": ""}
        if not pts:
            row["mode"], row["note"] = "empty", "no scored points for the units that stay"
        elif n_f < min_fail:
            row["mode"], row["set_points"] = "kept_all", len(pts)
            row["note"] = ("%d failing unit(s), under %d: not enough failures to learn from; the whole sweep stays in the set" % (n_f, min_fail)) if n_f else \
                "no failing unit: nothing to learn from; the whole sweep stays in the set"
            out_pts.append({"slice": row["slice"], "x": None, "rank": None, "covers": None, "mode": "kept_all", "n": len(pts)})
        else:
            cover = greedy_cover(sets)
            row["mode"], row["set_points"] = "reduced", len(cover)
            row["louo_total"], row["louo_caught"] = n_f, louo(sets)
            for r, (pt, _new) in enumerate(cover, 1):
                out_pts.append({"slice": row["slice"], "x": pt, "rank": r, "covers": sum(1 for q in sets if pt in q), "mode": "reduced", "n": 1})
            if row["louo_caught"] < n_f:
                row["note"] = "%d of %d failing unit(s) would have been MISSED by a set built without them" % (n_f - row["louo_caught"], n_f)
        out_rows.append(row)
        tot["points"] += row["total_points"]
        tot["set"] += row["set_points"]
        tot["fail_units"] += n_f
        if row["louo_total"]:
            tot["louo_caught"] += row["louo_caught"]
            tot["louo_total"] += row["louo_total"]
    tot["saved_pct"] = (100.0 * (tot["points"] - tot["set"]) / tot["points"]) if tot["points"] else None
    if seconds is not None:
        tot["full_s"], tot["set_s"] = tot["points"] * seconds, tot["set"] * seconds
    return {"min_fail": min_fail, "seconds": seconds, "rows": out_rows, "points": out_pts, "totals": tot}


COLS = ["slice", "failing_units", "points_in_sweep", "points_in_set", "saved_pct", "mode", "louo_caught", "louo_of", "louo_rate_pct", "note"]


def _pct(a, b):
    return "" if not b else "%.1f" % (100.0 * a / b)


def _line(r):
    saved = _pct(r["total_points"] - r["set_points"], r["total_points"])
    return [r["slice"], r["fail_units"], r["total_points"], r["set_points"], saved, r["mode"],
            "" if r["louo_total"] is None else r["louo_caught"], "" if r["louo_total"] is None else r["louo_total"],
            "" if r["louo_total"] is None else _pct(r["louo_caught"], r["louo_total"]), r["note"]]


def rows_csv(res):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLS)
    for r in res["rows"]:
        w.writerow(_line(r))
    return buf.getvalue()


def points_csv(res):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["slice", "x", "rank", "failing_units_caught", "mode", "points"])
    for p in res["points"]:
        w.writerow([p["slice"], "" if p["x"] is None else "%.10g" % p["x"], "" if p["rank"] is None else p["rank"],
                    "" if p["covers"] is None else p["covers"], p["mode"], p["n"]])
    return buf.getvalue()


def _fmt_s(s):
    return "%.0f s (%.1f min)" % (s, s / 60.0)


def pretest_html(res, title="Pre-test point set"):
    e = html.escape
    t = res["totals"]
    head = ["%d of %d points kept (%s saved); leave-one-unit-out catch rate %s"
            % (t["set"], t["points"], "n/a" if t["saved_pct"] is None else "%.1f%%" % t["saved_pct"],
               _pct(t["louo_caught"], t["louo_total"]) + "%" if t["louo_total"] else "not measurable (no slice had enough failing units)")]
    if res["seconds"] is not None:
        head.append("time per unit: full sweep %s, set %s (at %g s per point)" % (_fmt_s(t["full_s"]), _fmt_s(t["set_s"]), res["seconds"]))
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % e(str(c)) for c in _line(r)) for r in res["rows"])
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>%s</title><style>body{font:13px Arial;margin:24px}table{border-collapse:collapse}"
            "td,th{border:1px solid #bbb;padding:3px 7px;font-size:12px}th{background:#eee}p.w{background:#fff3cd;padding:8px;border:1px solid #e0c060}</style></head>"
            "<body><h1>%s</h1><p>%s</p><p class='w'><b>Read this first.</b> %s</p><p>Slices with fewer than %d failing units keep their whole sweep. "
            "'louo' = leave-one-unit-out: the set rebuilt without a failing unit, asked whether it still catches that unit.</p>"
            "<table><tr>%s</tr>%s</table></body></html>"
            % (e(title), e(title), e("; ".join(head)), e(CAVEATS), res["min_fail"], "".join("<th>%s</th>" % e(c) for c in COLS), body))


def pretest_job(cfg, scenario=None, min_fail=DEFAULT_MIN_FAIL, seconds=None):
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
    res = build_pretest(frame, ev, scen, min_fail, seconds)
    res["scenario"] = name
    return res, pr
