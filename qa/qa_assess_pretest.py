r"""qa_assess_pretest.py -- v4.0 worklist item 2: the pre-test point set (padb_assess.pretest, padb_assess_pretest.py).

Independent oracles: the failing points of every unit are re-derived from the fixture generator (value_for > LIMIT, strict) -- not from the
engine -- and the greedy cover and the leave-one-unit-out rate are re-implemented in a different style (candidate scan in sorted order) plus a
brute-force minimum cover for small slices. Layers: greedy_cover / louo on constructed sets (known answers, tie-break, empty sets, the classic
case where greedy beats naive); the set really catches every failing unit; minimum failing units (kept_all); removed units are ignored; seconds;
CSV / HTML; the command line (files, no overwrite, bad arguments, bad job); annotate-only (nothing imports it, inputs unchanged).
Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import subprocess
import sys
import tempfile
from pathlib import Path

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
    r = subprocess.run([sys.executable, str(HERE / "padb_assess_pretest.py")] + [str(a) for a in args], capture_output=True, text=True, cwd=str(HERE))
    return r.returncode, r.stdout + r.stderr


# ---- independent oracles -------------------------------------------------------------------------------------
def oracle_greedy(sets):
    """Pick, repeatedly, the smallest point among those catching the most uncaught sets (candidate scan, not a dict count)."""
    left = [frozenset(s) for s in sets if s]
    chosen = []
    while left:
        cands = sorted({pt for s in left for pt in s})
        best, best_n = None, -1
        for pt in cands:
            n = sum(1 for s in left if pt in s)
            if n > best_n:
                best, best_n = pt, n
        chosen.append(best)
        left = [s for s in left if best not in s]
    return chosen


def oracle_louo(sets):
    return sum(1 for i, mine in enumerate(sets) if set(oracle_greedy(sets[:i] + sets[i + 1:])) & set(mine))


def brute_min(sets):
    pts = sorted({pt for s in sets for pt in s})
    for k in range(1, len(pts) + 1):
        for comb in itertools.combinations(pts, k):
            if all(set(comb) & set(s) for s in sets):
                return k
    return 0


def fixture_failing(A, band, mode, removed=()):
    """{serial: set of failing x} for one band x mode, straight from the generator: a point fails iff value > limit (strict), any run."""
    serials = A.TOP_SERIALS if band == "Top" else A.SERIALS
    out = {}
    for s in serials:
        if s in removed:
            continue
        xs = set()
        for run, _st in enumerate(A.RUNS):
            for f_i, f in enumerate(A.FREQS[band]):
                if A.value_for(s, band, f, f_i, mode, run) > A.LIMIT[band]:
                    xs.add(f)
        if xs:
            out[s] = xs
    return out


def main():
    import assess_fixtures as A
    from padb_assess import pretest as P
    from padb_assess.job import load_assess_job

    # ------------------------------------------------------------------ constructed sets
    check("G1 greedy picks the point catching most, then the rest: {1,2},{1,3},{1,4} -> [1]", [p for p, _ in P.greedy_cover([{1, 2}, {1, 3}, {1, 4}])] == [1])
    check("G2 ties go to the smallest point: {5,2},{5,2} -> 2 first", [p for p, _ in P.greedy_cover([{5, 2}, {5, 2}])] == [2])
    check("G3 an empty set (a unit with no failing point) is skipped, not an error", P.greedy_cover([set(), {3}]) == [(3, 1)])
    check("G4 no sets -> empty cover", P.greedy_cover([]) == [])
    check("G5 the count of newly caught units is reported per step", P.greedy_cover([{1, 2}, {1, 3}, {9}]) == [(1, 2), (9, 1)], P.greedy_cover([{1, 2}, {1, 3}, {9}]))
    check("G6 later steps count only UNcaught units: {1,2},{1,3},{2,4},{2,5} -> 1 then 2 (or 2 then 1), 2 points", len(P.greedy_cover([{1, 2}, {1, 3}, {2, 4}, {2, 5}])) == 2)
    check("G7 greedy is not always optimal and is reported as greedy: sets A={1,2},B={1,3},C={2,3} need 2 points either way",
          len(P.greedy_cover([{1, 2}, {1, 3}, {2, 3}])) == 2 == brute_min([{1, 2}, {1, 3}, {2, 3}]))
    check("L1 louo: three units failing at the same point -> all 3 caught", P.louo([{1}, {1}, {1}]) == 3)
    check("L2 louo: three units failing at three different points -> 0 caught", P.louo([{1}, {2}, {3}]) == 0)
    check("L3 louo: {1,2},{1,3},{2,3} -> 0 (each set built without a unit misses it)", P.louo([{1, 2}, {1, 3}, {2, 3}]) == 0 == oracle_louo([{1, 2}, {1, 3}, {2, 3}]))
    check("L4 louo: {1,2},{1,3},{1,4},{9} -> 3 (the lone unit at 9 is missed)", P.louo([{1, 2}, {1, 3}, {1, 4}, {9}]) == 3 == oracle_louo([{1, 2}, {1, 3}, {1, 4}, {9}]))
    import random
    rnd = random.Random(7)
    ok = True
    for _ in range(60):
        sets = [set(rnd.sample(range(8), rnd.randint(1, 4))) for _ in range(rnd.randint(2, 7))]
        got = [p for p, _ in P.greedy_cover(sets)]
        ok &= got == oracle_greedy(sets) and P.louo(sets) == oracle_louo(sets) and all(set(got) & s for s in sets) and len(got) >= brute_min(sets)
    check("R1 60 random set families: greedy == the independent greedy, louo == independent, every set is caught, size >= the brute-force minimum", ok)

    # ------------------------------------------------------------------ end to end on the fixture
    root = Path(tempfile.mkdtemp(prefix="assess_pretest_"))
    paths = A.write_all(root / "fx")
    cfg, _ = load_assess_job(paths["job"])
    res_dir = Path(cfg["results_dir"])
    res, pr = P.pretest_job(cfg)
    check("E0 pretest_job runs on the fixture with no problems", res is not None and not [p for p in pr if p.startswith("error")], pr)
    rows = {r["slice"]: r for r in res["rows"]}
    check("E1 one row per band x mode (8)", set(rows) == {"Band=%s; Mode=%s" % (b, m) for b in ("Low", "Mid", "High", "Top") for m in ("1", "2")}, sorted(rows))

    def check_slice(band, mode, removed=(), min_fail=3):
        r = next(x for x in res["rows"] if x["slice"] == "Band=%s; Mode=%s" % (band, mode))
        fx = fixture_failing(A, band, mode, removed)
        sets = [fx[s] for s in sorted(fx)]
        n_pts = len(A.FREQS[band])
        pts = [p for p in res["points"] if p["slice"] == r["slice"]]
        if len(sets) < min_fail:
            return r["mode"] == "kept_all" and r["set_points"] == n_pts and r["fail_units"] == len(sets) and pts[0]["x"] is None, (r, len(sets))
        want = oracle_greedy(sets)
        got = [p["x"] for p in sorted(pts, key=lambda q: q["rank"])]
        return (r["mode"] == "reduced" and got == want and r["set_points"] == len(want) and r["total_points"] == n_pts and r["fail_units"] == len(sets)
                and r["louo_caught"] == oracle_louo(sets) and r["louo_total"] == len(sets)
                and all(set(got) & s for s in sets) and len(got) >= brute_min(sets)), (r["slice"], got, want, r)
    bad = []
    for b in ("Low", "Mid", "High", "Top"):
        for m in A.MODES:
            ok_, det = check_slice(b, m)
            if not ok_:
                bad.append(det)
    check("E2 every slice: points, set size, failing units, louo caught == oracles re-derived from the fixture generator", not bad, bad[:2])
    mid = [p for p in res["points"] if p["slice"] == "Band=Mid; Mode=1"]
    check("E3 by construction: Mid has seven failing units (US001-003 and the systemic US007-010 only at 480 MHz); 480 is in the set and is rank 1 or the set is 2 points",
          480.0 in [p["x"] for p in mid] and len(mid) <= 3, mid)
    check("E4 the set catches every failing unit: each failing unit's failing x intersects the slice's chosen x (independent check)",
          all(set(p["x"] for p in res["points"] if p["slice"] == "Band=%s; Mode=%s" % (b, m)) & xs
              for b in ("Low", "Mid", "High", "Top") for m in A.MODES for xs in fixture_failing(A, b, m).values()))
    t = res["totals"]
    check("E5 totals: points = sum of sweep points, set = sum of set points, saved % consistent",
          t["points"] == sum(r["total_points"] for r in res["rows"]) and t["set"] == sum(r["set_points"] for r in res["rows"])
          and abs(t["saved_pct"] - 100.0 * (t["points"] - t["set"]) / t["points"]) < 1e-9 and t["set"] < t["points"], t)
    check("E6 no false fails by construction: every passing unit has no failing x, so the set cannot fail it (US011, US012, US006)",
          all(not fixture_failing(A, b, m).get(s) for b in ("Low", "Mid", "High") for m in A.MODES for s in ("US011", "US012", "US006")))
    check("E7 nothing but the Frame was needed: the set never lists an x outside its band", all(
        A.band_of(p["x"]) == p["slice"].split(";")[0].split("=")[1] for p in res["points"] if p["x"] is not None))

    # min_fail 4: the Top band (3 failing units) is kept whole
    res4, _ = P.pretest_job(cfg, min_fail=4)
    top = [r for r in res4["rows"] if r["slice"].startswith("Band=Top")]
    check("M1 --min-fail 4: Top (3 failing units) keeps its whole sweep (kept_all, 3 of 3 points, no louo)",
          all(r["mode"] == "kept_all" and r["set_points"] == 3 and r["louo_total"] is None and "not enough failures" in r["note"] for r in top), top)
    res1, _ = P.pretest_job(cfg, min_fail=1)
    check("M3 --min-fail 1 reduces every slice (none kept_all) and totals only count louo over reduced slices", all(r["mode"] == "reduced" for r in res1["rows"]) and res1["totals"]["louo_total"] == res1["totals"]["fail_units"])

    # removals: approving US001, US002, US003 out of every slice drops them from the cover
    dec = [{"serial": s, "slice": {}, "action": "remove", "reason": "t", "evidence": {}, "source": "manual", "approved": True, "by": "QA", "when": "2026-12-04"}
           for s in ("US001", "US002", "US003")]
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": dec}), encoding="utf-8")
    resr, _ = P.pretest_job(cfg)
    bad = []
    for b in ("Low", "Mid", "High", "Top"):
        for m in A.MODES:
            r = next(x for x in resr["rows"] if x["slice"] == "Band=%s; Mode=%s" % (b, m))
            fx = fixture_failing(A, b, m, removed=("US001", "US002", "US003"))
            if r["fail_units"] != len(fx):
                bad.append((r["slice"], r["fail_units"], len(fx)))
            if len(fx) >= 3:
                got = [p["x"] for p in sorted((p for p in resr["points"] if p["slice"] == r["slice"]), key=lambda q: q["rank"])]
                if got != oracle_greedy([fx[s] for s in sorted(fx)]):
                    bad.append((r["slice"], got))
            elif b == "Top":
                if r["mode"] != "empty" or r["total_points"] != 0 or r["set_points"] != 0:
                    bad.append((r["slice"], r["mode"]))
            elif r["mode"] != "kept_all":
                bad.append((r["slice"], r["mode"]))
    check("D1 approved removals leave the cover: failing units and points follow the kept units only (Low falls under 3 -> kept_all; Top has no unit left -> empty)", not bad, bad[:2])
    rmid = next(x for x in resr["rows"] if x["slice"] == "Band=Mid; Mode=1")
    check("D2 after removing US001-003, Mid mode 1 has 4 failing units (US007-010) and a one-point set at 480", rmid["fail_units"] == 4 and rmid["set_points"] == 1 and rmid["mode"] == "reduced",
          rmid)
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": []}), encoding="utf-8")

    # seconds
    ress, _ = P.pretest_job(cfg, seconds=2.5)
    check("S1 --seconds-per-point: full = points x s, set = set points x s", ress["totals"]["full_s"] == ress["totals"]["points"] * 2.5 and ress["totals"]["set_s"] == ress["totals"]["set"] * 2.5)
    check("S2 no seconds -> no time keys and none in the page", "full_s" not in res["totals"] and "time per unit" not in P.pretest_html(res))

    # csv / html
    rc = parse(P.rows_csv(res))
    check("C1 summary csv: one line per slice, columns as documented, saved % = (total-set)/total",
          len(rc) == 8 and list(rc[0]) == P.COLS and all(abs(float(r["saved_pct"]) - 100.0 * (int(r["points_in_sweep"]) - int(r["points_in_set"])) / int(r["points_in_sweep"])) < 0.06 for r in rc), rc[:1])
    pc = parse(P.points_csv(res))
    check("C2 points csv: one line per chosen point (+1 line per kept_all slice), ranks 1..n per slice", len(pc) == len(res["points"])
          and all(sorted(int(r["rank"]) for r in pc if r["slice"] == s) == list(range(1, sum(1 for q in pc if q["slice"] == s) + 1)) for s in rows), pc[:2])
    page = P.pretest_html(res, "T")
    check("C3 the page carries the caveats, the leave-one-unit-out explanation and the minimum", "screen to run first" in page and "leave-one-unit-out" in page and "fewer than 3 failing units" in page)
    resx = {"min_fail": 3, "seconds": None, "rows": [dict(res["rows"][0], slice="<b>X</b>")], "points": [], "totals": res["totals"]}
    check("C4 slice text is HTML-escaped", "<b>X</b>" not in P.pretest_html(resx) and "&lt;b&gt;X" in P.pretest_html(resx))

    # command line
    before = {k: sha(v) for k, v in paths.items() if Path(v).is_file()}
    code, out = run_cli([paths["job"]])
    stem = "assess_fixture"
    files = [res_dir / (stem + s) for s in ("_pretest.csv", "_pretest_points.csv", "_pretest.html")]
    check("X1 the command writes the three files and prints the saving, the louo catch and the screen warning",
          code == 0 and all(f.exists() for f in files) and "points kept" in out and "leave-one-unit-out catch" in out and "screen to run first" in out, out)
    code, out = run_cli([paths["job"]])
    check("X2 a second run refuses to overwrite (exit 2); --force overwrites", code == 2 and "--force" in out and run_cli([paths["job"], "--force"])[0] == 0, out)
    check("X3 --seconds-per-point prints the per-unit times", "per unit: full sweep" in run_cli([paths["job"], "--force", "--seconds-per-point", "3"])[1])
    for bad_args in (["--min-fail", "0"], ["--seconds-per-point", "0"], ["--seconds-per-point", "-1"]):
        code, out = run_cli([paths["job"], "--force"] + bad_args)
        check("X4 %s is refused (exit 2)" % " ".join(bad_args), code == 2 and "error" in out, out)
    code, out = run_cli([paths["job"], "--scenario", "no_such", "--out", root / "o1"])
    check("X5 unknown scenario refused, nothing written", code == 2 and not (root / "o1").exists(), out)
    jb = root / "fx" / "bad_assess_job.json"
    jb.write_text(json.dumps({"analysis": "spec_assessment"}), encoding="utf-8")
    code, out = run_cli([jb])
    check("X6 a job with no data source is refused (exit 2)", code == 2, out)
    Path(cfg["decisions_file"]).write_text("{not json", encoding="utf-8")
    code, out = run_cli([paths["job"], "--out", root / "o2"])
    check("X7 an unreadable decisions file is refused (exit 2), nothing written", code == 2 and not (root / "o2").exists(), out)
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": []}), encoding="utf-8")
    code, out = run_cli([paths["job"], "--out", root / "o3"])
    check("X8 --out writes to another folder", code == 0 and (root / "o3" / (stem + "_pretest.csv")).exists(), out)
    after = {k: sha(v) for k, v in paths.items() if Path(v).is_file()}
    check("X9 the data, bands and job files are unchanged by every run", all(before[k] == after[k] for k in before))

    # a hand-made frame: unscored rows, a point catching two units, a miss note, x precision
    import numpy as np
    import pandas as pd
    from padb_assess.engine import Frame, evaluate
    nan = float("nan")
    X1 = 1.123456789
    spec = [("S1", X1, 5.0), ("S1", 2.5, -1.0), ("S1", 3.0, -1.0), ("S2", X1, -1.0), ("S2", 2.5, 5.0), ("S2", 3.0, -1.0), ("S3", X1, -1.0), ("S3", 2.5, -1.0),
            ("S3", 3.0, 5.0), ("S4", X1, -1.0), ("S4", 2.5, 5.0), ("S4", 3.0, -1.0)]
    recs = [{"serial": a, "x": b, "v": c, "lim_hi": 0.0} for a, b, c in spec] + [{"serial": "S1", "x": 99.0, "v": 5.0, "lim_hi": nan}]
    rws = pd.DataFrame(recs)
    for c_ in ("lim_lo", "spec_hi", "spec_lo", "unc_hi", "unc_lo"):
        rws[c_] = nan
    rws["src"] = range(len(rws))
    rws["run"], rws["temp"], rws["band"], rws["station"], rws["date"] = "r", "Room", "A", "", ""
    fr = Frame(rws, ["Band"], {"Band": ["A"]}, "x", "", [], [])
    ev_h = evaluate(fr, {}, removed=[], min_units=1, confidence=0.9, name="t")
    rh = P.build_pretest(fr, ev_h, {}, 3)
    row = rh["rows"][0]
    pts_h = {p_["x"]: p_ for p_ in rh["points"]}
    check("H1 an unscored row (no limit) adds no point to the sweep: 3 points, not 4", row["total_points"] == 3, row)
    check("H2 four failing units; set = 2.5 first (catches S2 and S4), then 1.123456789 and 3.0", row["fail_units"] == 4 and [q["x"] for q in sorted(rh["points"], key=lambda q: q["rank"])] == [2.5, X1, 3.0], rh["points"])
    check("H3 'failing units caught' per point: 2.5 -> 2, the others 1", pts_h[2.5]["covers"] == 2 and pts_h[X1]["covers"] == 1 and pts_h[3.0]["covers"] == 1, rh["points"])
    check("H4 leave-one-unit-out 2 of 4 (S1 and S3 are missed), and the row says 2 of 4 would have been MISSED", row["louo_caught"] == 2 and row["louo_total"] == 4 and "2 of 4" in row["note"] and "MISSED" in row["note"], row)
    pc_h = parse(P.points_csv(rh))
    check("H5 the points csv keeps x at full precision (1.123456789)", any(abs(float(r["x"]) - X1) < 1e-12 for r in pc_h) and {r["failing_units_caught"] for r in pc_h} == {"1", "2"}, pc_h)
    check("H6 csv text has no carriage returns (rows and points)", "\r" not in P.rows_csv(rh) and "\r" not in P.points_csv(rh))

    # command line: each output file is guarded alone, --min-fail and --seconds-per-point reach the result
    for suffix in ("_pretest.csv", "_pretest_points.csv", "_pretest.html"):
        run_cli([paths["job"], "--force", "--out", root / "g"])
        (root / "g" / (stem + suffix)).unlink()
        code, out = run_cli([paths["job"], "--out", root / "g"])
        remaining = [x for x in ("_pretest.csv", "_pretest_points.csv", "_pretest.html") if x != suffix]
        check("X10 with only %s missing a run still refuses (exit 2) and does not write it" % suffix, code == 2 and not (root / "g" / (stem + suffix)).exists() and all((root / "g" / (stem + x)).exists() for x in remaining), out)
        for f_ in (root / "g").glob("*"):
            f_.unlink()
    run_cli([paths["job"], "--force", "--out", root / "m", "--min-fail", "4"])
    mrows = parse((root / "m" / (stem + "_pretest.csv")).read_text(encoding="utf-8"))
    check("X11 --min-fail 4 on the command line keeps Top whole (kept_all)", all(r["mode"] == "kept_all" for r in mrows if r["slice"].startswith("Band=Top")) and any(r["mode"] == "reduced" for r in mrows))
    code, out = run_cli([paths["job"], "--force", "--out", root / "m2", "--seconds-per-point", "3"])
    tt = res["totals"]
    check("X12 --seconds-per-point 3 prints exactly points x 3 and set x 3", "full sweep %.0f s, set %.0f s" % (tt["points"] * 3, tt["set"] * 3) in out, out)

    # annotate-only
    import re
    importers = []
    for p in list(HERE.glob("*.py")) + list((HERE / "padb_assess").glob("*.py")) + list((HERE / "webapp").glob("*.py")):
        if p.name in ("padb_assess_pretest.py", "pretest.py"):
            continue
        if re.search(r"(from\s+padb_assess\.pretest|import\s+padb_assess\.pretest|from\s+\.pretest|from\s+padb_assess\s+import[^\n]*pretest)", p.read_text(encoding="utf-8", errors="ignore")):
            importers.append(p.name)
    check("A1 nothing imports the pre-test module but its command line", not importers, importers)
    src = (HERE / "padb_assess" / "pretest.py").read_text(encoding="utf-8")
    check("A2 it never writes decisions or a scenario (read only: no open(..., 'w') / write_text of a job file)", "write_text" not in src and "open(" not in src)

    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
