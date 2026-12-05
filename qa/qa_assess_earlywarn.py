r"""qa_assess_earlywarn.py -- v4.0 worklist item 4b: early-warning margin (padb_assess.earlywarn, padb_assess_earlywarn.py).

Independent oracles: scipy for Pearson / Spearman / the least-squares line; a brute-force leave-one-unit-out refit with numpy.polyfit; the threshold,
flag counts and leave-one-unit-out catch re-coded in the test; on the fixture, each unit's per-point margins are re-derived from the generator
(LIMIT - value_for, upper limit only) and the screening points chosen independently. Layers: hand-computed constructed slices (gap, threshold,
boundary, leave-one-out, minimum failing units, unscreened units, constant data); 120 random slices against the oracles; a hand-made frame
(unscored row, screening points missing a unit); the fixture end to end (every / explicit points / removals); CSV / HTML; the command line;
annotate-only. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

PASS = FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s -- %s" % (desc, str(detail)[:500]))


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def parse(text):
    return list(csv.DictReader(io.StringIO(text)))


def run_cli(args):
    r = subprocess.run([sys.executable, str(HERE / "padb_assess_earlywarn.py")] + [str(a) for a in args], capture_output=True, text=True, cwd=str(HERE))
    return r.returncode, r.stdout + r.stderr


def close(a, b, tol=1e-9):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol


def oracle(units, min_fail=3):
    """units: [(serial, W, S or None, failed)] -> dict of the numbers the module must give, from scipy / numpy / plain loops."""
    from scipy.stats import pearsonr, spearmanr
    use = [u for u in units if u[2] is not None]
    o = {"screened": len(use), "unscreened": len(units) - len(use)}
    S = np.array([u[2] for u in use], float)
    W = np.array([u[1] for u in use], float)
    o["mean_gap"] = float(np.mean(S - W)) if use else None
    o["max_gap"] = float(np.max(S - W)) if use else None
    ok = len(use) >= 4 and np.ptp(S) > 0 and np.ptp(W) > 0
    o["pearson"] = float(pearsonr(S, W)[0]) if ok else None
    o["spearman"] = float(spearmanr(S, W)[0]) if ok and np.ptp(S) > 0 else None
    if ok:
        b, a = np.polyfit(S, W, 1)
        o["slope"], o["intercept"] = float(b), float(a)
        err = []
        for i in range(len(S)):
            m = np.arange(len(S)) != i
            bb, aa = np.polyfit(S[m], W[m], 1)
            err.append(W[i] - (aa + bb * S[i]))
        o["loo_rmse"] = float(np.sqrt(np.mean(np.square(err))))
    else:
        o["slope"] = o["intercept"] = o["loo_rmse"] = None
    fails = [u for u in use if u[3]]
    o["failing"] = len(fails)
    if len(fails) >= min_fail:
        t = max(u[2] for u in fails)
        fl = [u for u in use if u[2] <= t]
        o["threshold"], o["flagged"], o["false_alarms"] = t, len(fl), sum(1 for u in fl if not u[3])
        o["louo_caught"] = sum(1 for i, u in enumerate(fails) if len(fails) > 1 and u[2] <= max(x[2] for j, x in enumerate(fails) if j != i))
        o["louo_total"] = len(fails)
    else:
        o["threshold"] = o["flagged"] = o["false_alarms"] = o["louo_caught"] = o["louo_total"] = None
    return o


KEYS = ["screened", "unscreened", "mean_gap", "max_gap", "pearson", "spearman", "slope", "intercept", "loo_rmse", "failing", "threshold", "flagged", "false_alarms",
        "louo_caught", "louo_total"]


def agree(got, want, tol=1e-9):
    return all(close(got[k], want[k], tol) if isinstance(want[k], float) or want[k] is None else got[k] == want[k] for k in KEYS)


def main():
    import assess_fixtures as A
    from padb_assess import earlywarn as E
    from padb_assess.job import load_assess_job

    # ------------------------------------------------------------------ constructed slices
    hu = [("A", -2.0, -1.0, True), ("B", -1.0, 0.5, True), ("C", -0.5, -0.2, True), ("D", 3.0, 3.0, False), ("E", 1.0, 1.0, False)]
    m = E.analyse_slice(hu)
    check("H1 threshold = largest screening margin among failing units (0.5); flagged = units with S <= 0.5: A, B, C, E? (E has S=1.0 -> no) -> 3, no false alarms",
          m["threshold"] == 0.5 and m["flagged"] == 3 and m["false_alarms"] == 0 and m["failing"] == 3 and m["passing"] == 2, m)
    check("H2 leave-one-unit-out: B (S=0.5) is not flagged by a threshold built from A and C (max -0.2) -> 2 of 3, and the note says 1 of 3", m["louo_caught"] == 2 and m["louo_total"] == 3 and "1 of 3" in m["note"], m)
    check("H3 gap S - W: mean (1+1.5+0.3+0+0)/5 = 0.56, max 1.5", close(m["mean_gap"], 0.56) and close(m["max_gap"], 1.5), m)
    check("H4 every number equals the scipy / numpy oracle", agree(m, oracle(hu)), (m, oracle(hu)))
    perf = [("u%d" % i, float(i), float(i), i < 2) for i in range(1, 9)]
    perf = [(s, w - 3.0, w - 3.0, w - 3.0 < 0) for s, w, _x, _f in perf]
    mp = E.analyse_slice(perf)
    check("H5 S == W for every unit: Pearson 1, Spearman 1, slope 1, intercept 0, no gap, leave-one-out error ~0",
          close(mp["pearson"], 1.0, 1e-9) and close(mp["spearman"], 1.0, 1e-9) and close(mp["slope"], 1.0, 1e-9) and close(mp["intercept"], 0.0, 1e-9)
          and close(mp["mean_gap"], 0.0) and mp["loo_rmse"] < 1e-9, mp)
    bt = [("A", -1.0, -0.5, True), ("B", -1.0, 2.0, True), ("C", 2.0, 2.0, False), ("D", 3.0, 2.0, False), ("E", 5.0, 5.0, False)]
    mb = E.analyse_slice(bt, min_fail=2)
    check("H6 a PASSING unit whose S equals the threshold is flagged (<=) and is a false alarm: threshold 2.0 flags B, C, D (S=2.0) = 4 with A; false alarms 2",
          mb["threshold"] == 2.0 and mb["flagged"] == 4 and mb["false_alarms"] == 2, mb)
    mu = E.analyse_slice(hu + [("F", -3.0, None, True)])
    check("H7 a unit with no screening point is counted apart (unscreened 1) and left out of every statistic and of the failing count",
          mu["unscreened"] == 1 and mu["screened"] == 5 and mu["failing"] == 3 and agree(mu, oracle(hu + [("F", -3.0, None, True)]))
          and "1 unit(s) have no scored point" in mu["note"], mu)
    m1f = E.analyse_slice([("A", -1.0, -0.5, True), ("B", 2.0, 2.0, False), ("C", 3.0, 3.0, False), ("D", 4.0, 4.0, False)], min_fail=1)
    check("H7b one failing unit with --min-fail 1: the threshold exists (its own S) but the leave-one-out catch is 0 of 1 (no other failing unit to learn from); no crash",
          m1f["threshold"] == -0.5 and m1f["flagged"] == 1 and (m1f["louo_caught"], m1f["louo_total"]) == (0, 1), m1f)
    mf = E.analyse_slice(hu, min_fail=4)
    check("H8 fewer failing units than --min-fail: no threshold, flagged, false alarms or leave-one-out; the note says why; correlation still given",
          mf["threshold"] is None and mf["flagged"] is None and mf["louo_total"] is None and "under 4" in mf["note"] and mf["pearson"] is not None, mf)
    mn = E.analyse_slice([("A", 1.0, 1.0, False), ("B", 2.0, 2.5, False), ("C", 3.0, 3.0, False), ("D", 4.0, 4.0, False)])
    check("H9 nobody fails: no threshold, the note says there is none to learn, the correlation is still computed", mn["threshold"] is None and "no failing unit" in mn["note"] and mn["pearson"] is not None, mn)
    mc = E.analyse_slice([("A", 1.0, 5.0, False), ("B", 2.0, 5.0, False), ("C", 3.0, 5.0, False), ("D", 4.0, 5.0, False)])
    check("H10 constant screening margins: no correlation, slope or fit, with a note", mc["pearson"] is None and mc["slope"] is None and mc["spearman"] is None and "all equal" in mc["note"], mc)
    m3 = E.analyse_slice([("A", 1.0, 1.0, False), ("B", 2.0, 2.0, False), ("C", 3.0, 3.0, False)])
    check("H11 three screened units: no correlation (needs 4), with a note, but the gap is still given", m3["pearson"] is None and "fewer than 4" in m3["note"] and m3["mean_gap"] == 0.0, m3)
    check("H11b three screened units: Spearman, slope and intercept are withheld too (needs 4)", m3["spearman"] is None and m3["slope"] is None and m3["intercept"] is None and m3["loo_rmse"] is None, m3)
    mw = E.analyse_slice([("A", 2.0, 1.0, False), ("B", 2.0, 2.0, False), ("C", 2.0, 3.0, False), ("D", 2.0, 4.0, False)])
    check("H11c constant FINAL margins with varying screening margins: no correlation, no slope, no fit (a line through constant W says nothing), note 'all equal'",
          mw["pearson"] is None and mw["spearman"] is None and mw["slope"] is None and mw["intercept"] is None and mw["loo_rmse"] is None and "all equal" in mw["note"], mw)
    m0 = E.analyse_slice([("A", 1.0, None, False)])
    check("H12 no unit has a screening point: nothing computed and the note says so", m0["screened"] == 0 and m0["pearson"] is None and m0["mean_gap"] is None and "no unit has a scored point" in m0["note"], m0)
    check("H13 the point identity is x to 10 significant digits: 1.123456789012 and 1.123456789 are the same point; 1.12345679 is not", E.xkey(1.123456789012) == E.xkey(1.123456789) != E.xkey(1.12345679))

    # ------------------------------------------------------------------ random slices against the oracle
    rnd = random.Random(5)
    ok = True
    msg = None
    for t in range(120):
        n_u = rnd.randint(1, 14)
        units = []
        for i in range(n_u):
            w = round(rnd.uniform(-4, 8), 1)
            s = None if rnd.random() < 0.1 else round(w + rnd.choice([0.0, 0.0, rnd.uniform(0, 5)]), 1)
            units.append(("s%02d" % i, w, s, w < 0))
        mf_ = rnd.choice([1, 2, 3, 4])
        if not agree(E.analyse_slice(units, mf_), oracle(units, mf_), 1e-8):
            ok = False
            msg = (t, units, mf_, E.analyse_slice(units, mf_), oracle(units, mf_))
            break
    check("R1 120 random slices (ties, missing screening margins, any minimum): every statistic equals the scipy / numpy / plain-loop oracle", ok, msg)

    # ------------------------------------------------------------------ a hand-made frame
    import pandas as pd
    from padb_assess.engine import Frame, evaluate
    nan = float("nan")
    spec = {"S1": [-5, -1, -6, -2], "S2": [1, -3, -3, -3], "S3": [-4, 2, -4, -4], "S4": [-3, -3, -3, -3]}
    recs = [{"serial": s, "x": float(i + 1), "v": float(v), "lim_hi": 0.0} for s, vs in spec.items() for i, v in enumerate(vs)]
    recs.append({"serial": "S1", "x": 99.0, "v": 50.0, "lim_hi": nan})                    # unscored row: no limit
    rws = pd.DataFrame(recs)
    for c_ in ("lim_lo", "spec_hi", "spec_lo", "unc_hi", "unc_lo"):
        rws[c_] = nan
    rws["src"] = range(len(rws))
    rws["run"], rws["temp"], rws["band"], rws["station"], rws["date"] = "r", "Room", "A", "", ""
    fr = Frame(rws, ["Band"], {"Band": ["A"]}, "x", "", [], [])
    ev_h = evaluate(fr, {}, removed=[], min_units=1, confidence=0.9, name="t")
    rh = E.build_earlywarn(fr, ev_h, {}, None, 2, 2)
    row = rh["rows"][0]
    check("F1 hand frame, every 2nd point (x = 1, 3): 4 sweep points (the unscored row adds none), 2 screening points", row["sweep_points"] == 4 and row["screen_points"] == 2, row)
    uu = {u["serial"]: u for u in rh["units"]}
    check("F2 per-unit margins by hand: S1 W=1 S=5; S2 W=-1 S=-1; S3 W=-2 S=4 (the screen misses its failing point); S4 W=3 S=3",
          (uu["S1"]["final_margin"], uu["S1"]["screen_margin"]) == (1.0, 5.0) and (uu["S2"]["final_margin"], uu["S2"]["screen_margin"]) == (-1.0, -1.0)
          and (uu["S3"]["final_margin"], uu["S3"]["screen_margin"]) == (-2.0, 4.0) and (uu["S4"]["final_margin"], uu["S4"]["screen_margin"]) == (3.0, 3.0), uu)
    check("F3 hand frame statistics: threshold 4 (S3's screening margin), flagged 3 (S2, S3, S4), 1 false alarm (S4), leave-one-out 1 of 2, mean gap 2.5, max gap 6",
          row["threshold"] == 4.0 and row["flagged"] == 3 and row["false_alarms"] == 1 and (row["louo_caught"], row["louo_total"]) == (1, 2) and close(row["mean_gap"], 2.5) and close(row["max_gap"], 6.0), row)
    check("F4 the units table flags by the same rule (S <= threshold): S2, S3, S4 yes; S1 no", {k: v["flagged"] for k, v in uu.items()} == {"S1": False, "S2": True, "S3": True, "S4": True})
    rp = E.build_earlywarn(fr, ev_h, {}, [1.0, 3.0 + 1e-12], 2, 2)
    check("F5 explicit points: 3.000000000001 matches the sweep point 3 (10 significant digits) and gives the same numbers as every-2nd", rp["rows"][0]["screen_points"] == 2 and rp["rows"][0]["threshold"] == 4.0, rp["rows"][0])
    rn = E.build_earlywarn(fr, ev_h, {}, [50.0], 2, 2)
    check("F6 a screening point outside the sweep screens nobody: 0 screening points, all 4 units unscreened, nothing computed, no crash", rn["rows"][0]["screen_points"] == 0 and rn["rows"][0]["screened"] == 0 and rn["rows"][0]["unscreened"] == 4, rn["rows"][0])
    r1 = E.build_earlywarn(fr, ev_h, {}, None, 1, 2)
    check("F7 every 1 = the whole sweep: S == W for every unit, gap 0, Pearson 1", all(u["screen_margin"] == u["final_margin"] for u in r1["units"]) and r1["rows"][0]["mean_gap"] == 0.0 and close(r1["rows"][0]["pearson"], 1.0), r1["rows"][0])

    # a second hand frame: a removed unit with its own x, a unit with only unscored rows, a unit with no point at a screening point
    extra = [{"serial": "S5", "x": 7.0, "v": -9.0, "lim_hi": 0.0},          # S5 is removed: its x = 7 is not part of the sweep
             {"serial": "S6", "x": 1.0, "v": 1.0, "lim_hi": nan},           # S6 has only an unscored row: it is not a unit of the slice
             {"serial": "S7", "x": 2.0, "v": -1.0, "lim_hi": 0.0}]          # S7 is measured only at x = 2: unscreened for x = 1, 3
    rws2 = pd.DataFrame(recs + extra)
    for c_ in ("lim_lo", "spec_hi", "spec_lo", "unc_hi", "unc_lo"):
        rws2[c_] = nan
    rws2["src"] = range(len(rws2))
    rws2["run"], rws2["temp"], rws2["band"], rws2["station"], rws2["date"] = "r", "Room", "A", "", ""
    fr2 = Frame(rws2, ["Band"], {"Band": ["A"]}, "x", "", [], [])
    ev2 = evaluate(fr2, {}, removed=[("S5", {})], min_units=1, confidence=0.9, name="t")
    r2h = E.build_earlywarn(fr2, ev2, {}, None, 2, 2)
    row2 = r2h["rows"][0]
    u2 = {u["serial"]: u for u in r2h["units"]}
    check("G1 a removed unit's own x is not part of the sweep (4 points, not 5) and the removed unit is not a unit", row2["sweep_points"] == 4 and "S5" not in u2, (row2, sorted(u2)))
    check("G2 a unit with only unscored rows is not a unit of the slice (no S6, no infinite margin)", "S6" not in u2 and all(math.isfinite(u["final_margin"]) for u in r2h["units"]), sorted(u2))
    check("G3 a unit with no scored point at a screening point is unscreened (1), has no screening margin and no flag (None) even though a threshold exists",
          row2["unscreened"] == 1 and u2["S7"]["screen_margin"] is None and u2["S7"]["flagged"] is None and row2["threshold"] == 4.0 and u2["S7"]["final_margin"] == 1.0, (row2, u2["S7"]))
    check("G4 the screened units keep the same statistics as without the extras (threshold 4, flagged 3, leave-one-out 1 of 2)", row2["flagged"] == 3 and (row2["louo_caught"], row2["louo_total"]) == (1, 2), row2)

    # ------------------------------------------------------------------ fixture
    root = Path(tempfile.mkdtemp(prefix="assess_ew_"))
    paths = A.write_all(root / "fx")
    cfg, _ = load_assess_job(paths["job"])
    res_dir = Path(cfg["results_dir"])
    slices = [(b, m_) for b in ("Low", "Mid", "High", "Top") for m_ in A.MODES]

    def serials_of(b):
        return A.TOP_SERIALS if b == "Top" else A.SERIALS

    def unit_list(b, m_, screen_x, removed=()):
        out = []
        for s in serials_of(b):
            if s in removed:
                continue
            allm, scm = [], []
            for run, _st in enumerate(A.RUNS):
                for f_i, f in enumerate(A.FREQS[b]):
                    mg = A.LIMIT[b] - A.value_for(s, b, f, f_i, m_, run)
                    allm.append(mg)
                    if f in screen_x:
                        scm.append(mg)
            w = min(allm)
            out.append((s, w, min(scm) if scm else None, w < 0))
        return out

    def fixture_bad(res, pick, removed=()):
        bad = []
        for b, m_ in slices:
            name = "Band=%s; Mode=%s" % (b, m_)
            want_units = unit_list(b, m_, pick(b), removed)
            if not want_units:
                continue
            row = next(r for r in res["rows"] if r["slice"] == name)
            want = oracle(want_units)
            if not agree(row, want, 1e-8) or row["screen_points"] != len(pick(b)):
                bad.append((name, {k: row[k] for k in KEYS}, want))
        return bad
    res, pr = E.earlywarn_job(cfg)
    check("E0 earlywarn_job runs on the fixture with no problems", res is not None and not [p for p in pr if p.startswith("error")] and len(res["rows"]) == 8, pr)
    check("E1 default (every 4th point): every slice's statistics equal the oracle re-derived from the generator", not fixture_bad(res, lambda b: set(A.FREQS[b][::4])), fixture_bad(res, lambda b: set(A.FREQS[b][::4]))[:1])
    res2, _ = E.earlywarn_job(cfg, every=2)
    check("E2 every 2: the same, with the other screening set", not fixture_bad(res2, lambda b: set(A.FREQS[b][::2])), fixture_bad(res2, lambda b: set(A.FREQS[b][::2]))[:1])
    resp, _ = E.earlywarn_job(cfg, points=[100.0, 480.0, 700.0])
    check("E3 explicit points [100, 480, 700]: every slice screens only with the points that lie in its sweep (some slices fewer, none for a band without any)",
          not fixture_bad(resp, lambda b: {100.0, 480.0, 700.0} & set(A.FREQS[b])), fixture_bad(resp, lambda b: {100.0, 480.0, 700.0} & set(A.FREQS[b]))[:1])
    resm, _ = E.earlywarn_job(cfg, min_fail=8)
    check("E4 --min-fail 8: only slices with 8 or more failing units keep a threshold (Mid mode 2 has 8)",
          [r["slice"] for r in resm["rows"] if r["threshold"] is not None] == [r["slice"] for r in res["rows"] if r["failing"] >= 8], [r["slice"] for r in resm["rows"] if r["threshold"] is not None])
    check("E5 a screening margin is never below the final margin (S >= W) for every unit of every slice", all(u["screen_margin"] is None or u["screen_margin"] >= u["final_margin"] - 1e-12 for u in res["units"]))
    check("E6 every fixture unit's failing flag equals the generator's (W < 0)", all(u["fails"] == (u["final_margin"] < 0) for u in res["units"]))
    dec = [{"serial": s, "slice": {}, "action": "remove", "reason": "t", "evidence": {}, "source": "manual", "approved": True, "by": "QA", "when": "2026-12-05"}
           for s in ("US001", "US002", "US003")]
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": dec}), encoding="utf-8")
    resr, _ = E.earlywarn_job(cfg)
    badr = []
    for b, m_ in slices:
        wu = unit_list(b, m_, set(A.FREQS[b][::4]), ("US001", "US002", "US003"))
        row = next(r for r in resr["rows"] if r["slice"] == "Band=%s; Mode=%s" % (b, m_))
        if not wu:
            if row["units"] != 0 or row["sweep_points"] != 0 or "no scored points" not in row["note"]:
                badr.append((b, m_, row["units"], row["note"]))
            continue
        if not agree(row, oracle(wu), 1e-8):
            badr.append((b, m_))
    check("D1 approved removals (US001-003) leave the statistics: kept units only, equal to the oracle (Top has no unit left: 0 units, no crash)", not badr, badr[:2])
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": []}), encoding="utf-8")
    unk, pr_u = E.earlywarn_job(cfg, scenario="nope")
    check("D2 an unknown scenario is a problem, not a crash", unk is None and any("not in the scenarios file" in p for p in pr_u), pr_u)
    dpath = Path(cfg["decisions_file"])
    dpath.write_text("this is not json", encoding="utf-8")
    badj, prj = E.earlywarn_job(cfg)
    dpath.write_text(json.dumps({"decisions": []}), encoding="utf-8")
    check("D3 a corrupt decisions file gives no result and an error line", badj is None and any(p.startswith("error") for p in prj), prj)

    # csv / html
    rc = parse(E.rows_csv(res))
    check("C1 per-slice csv: documented columns, one line per slice, the numbers formatted from the result", list(rc[0]) == E.RCOLS and len(rc) == 8
          and all(abs(float(c["mean_gap"]) - r["mean_gap"]) < 6e-4 for c, r in zip(rc, res["rows"])), rc[:1])
    uc = parse(E.units_csv(res))
    check("C2 per-unit csv: one line per unit-slice with screening and final margins", list(uc[0]) == E.UCOLS and len(uc) == len(res["units"]) and len(uc) == 12 * 6 + 3 * 2, len(uc))
    check("C3 no carriage returns", "\r" not in E.rows_csv(res) and "\r" not in E.units_csv(res))
    page = E.warn_html(res, "T")
    check("C4 the page carries the caveats (leads, optimistic screen) and states the screening rule", "leads, not estimates" in page and "always optimistic" in page and "every 4-th point" in page)
    check("C5 explicit points are named on the page", "explicit screening points: 100, 480" in E.warn_html(resp))
    fake = dict(res, rows=[dict(res["rows"][0], slice="<b>X</b>", note="<i>n</i>")])
    pf = E.warn_html(fake)
    check("C6 slice text and notes are HTML-escaped", "<b>X</b>" not in pf and "&lt;b&gt;X" in pf and "<i>n</i>" not in pf)

    # command line
    before = {k: sha(v) for k, v in paths.items() if Path(v).is_file()}
    code, out = run_cli([paths["job"]])
    stem = "assess_fixture"
    suffixes = ("_earlywarn.csv", "_earlywarn_units.csv", "_earlywarn.html")
    files = [res_dir / (stem + s) for s in suffixes]
    check("X1 the command writes the three files and prints the threshold count and the caveat", code == 0 and all(f.exists() for f in files) and "warning threshold" in out and "leads, not estimates" in out, out)
    check("X2 the csv the command wrote equals the library's", files[0].read_text(encoding="utf-8") == E.rows_csv(res))
    code, out = run_cli([paths["job"]])
    check("X3 a second run without --force refuses (exit 2)", code == 2 and "--force" in out, out)
    for suffix in suffixes:
        run_cli([paths["job"], "--force"])
        (res_dir / (stem + suffix)).unlink()
        code, out = run_cli([paths["job"]])
        others = [x for x in suffixes if x != suffix]
        check("X4 with only %s missing a run still refuses and does not write it" % suffix, code == 2 and not (res_dir / (stem + suffix)).exists() and all((res_dir / (stem + x)).exists() for x in others), out)
        for f in files:
            if f.exists():
                f.unlink()
    code, out = run_cli([paths["job"], "--every", "2", "--out", root / "o"])
    got = parse((root / "o" / (stem + "_earlywarn.csv")).read_text(encoding="utf-8")) if code == 0 else []
    check("X5 --every and --out reach the result (screening point counts equal every-2 counts)", code == 0 and [g["screening_points"] for g in got] == [str(r["screen_points"]) for r in res2["rows"]], (out, got[:1]))
    code, out = run_cli([paths["job"], "--points", "100,480,700", "--out", root / "o2"])
    got = parse((root / "o2" / (stem + "_earlywarn.csv")).read_text(encoding="utf-8")) if code == 0 else []
    check("X6 --points reaches the result", code == 0 and [g["screening_points"] for g in got] == [str(r["screen_points"]) for r in resp["rows"]], (out, got[:1]))
    code, out = run_cli([paths["job"], "--min-fail", "8", "--out", root / "o3"])
    got = parse((root / "o3" / (stem + "_earlywarn.csv")).read_text(encoding="utf-8")) if code == 0 else []
    check("X7 --min-fail reaches the result", code == 0 and [g["threshold"] != "" for g in got] == [r["threshold"] is not None for r in resm["rows"]], (out, got[:1]))
    for bad_args in (["--every", "0"], ["--min-fail", "0"], ["--points", "a,b"], ["--points", ","]):
        code, out = run_cli([paths["job"]] + bad_args + ["--out", root / "o4"])
        check("X8 %s is refused (exit 2), nothing written" % " ".join(bad_args), code == 2 and not (root / "o4").exists(), out)
    code, out = run_cli([root / "missing_job.json", "--out", root / "o5"])
    check("X9 a missing job is a problem (exit 2), nothing written", code == 2 and not (root / "o5").exists(), out)

    # annotate only
    importers = []
    for p in list((HERE / "padb_assess").glob("*.py")) + list(HERE.glob("padb_*.py")) + list(HERE.glob("webapp/*.py")):
        if p.name in ("earlywarn.py", "padb_assess_earlywarn.py"):
            continue
        if re.search(r"\bfrom\s+(\.|padb_assess\.)earlywarn\b|\bimport\s+earlywarn\b|padb_assess\.earlywarn", p.read_text(encoding="utf-8", errors="replace")):
            importers.append(p.name)
    check("A1 nothing imports earlywarn except its command", importers == [], importers)
    src = (HERE / "padb_assess" / "earlywarn.py").read_text(encoding="utf-8")
    check("A2 earlywarn.py writes no file (no write_text / open( / mkdir)", not re.search(r"write_text|\bopen\(|mkdir|\.write\(", src))
    after = {k: sha(v) for k, v in paths.items() if Path(v).is_file()}
    check("A3 the job, scenarios and data files are byte-identical after every run", before == after)
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
