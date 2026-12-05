r"""qa_assess_sensitivity.py -- v4.0 worklist item 4: yield sensitivity per removal (padb_assess.sensitivity, padb_assess_sensitivity.py).

Independent oracles: a brute-force re-tally from a plain unit list (kept units, add / drop one unit, recount k and n) with scipy's beta quantile for
the one-sided lower bound; on the fixture, which units fail which slice is re-derived from the generator (value_for > LIMIT, strict, any run).
Layers: hand-computed constructed slices (remove, restore, flips to meets / inconclusive, removals to target); 150 random slices against the
brute force; the properties (removing a failing unit never lowers yield, restoring one never raises it); fixture end to end with and without
approved removals and a target override; CSV / HTML; the command line; annotate-only. Prints PASS=n FAIL=n.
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
    r = subprocess.run([sys.executable, str(HERE / "padb_assess_sensitivity.py")] + [str(a) for a in args], capture_output=True, text=True, cwd=str(HERE))
    return r.returncode, r.stdout + r.stderr


def close(a, b, tol=1e-9):
    return (math.isnan(a) and math.isnan(b)) or abs(a - b) <= tol


def lower_scipy(k, n, conf):
    from scipy.stats import beta
    if n <= 0:
        return math.nan
    return 0.0 if k == 0 else float(beta.ppf(1.0 - conf, k, n - k + 1))


def mk_ev(units, min_units=6, conf=0.90, key="B=x"):
    """Engine-shaped result for ONE slice from [(serial, passed, removed)]."""
    us = [{"serial": s, "key": key, "removed": rm, "passed": ps, "slice": {"B": "x"}} for s, ps, rm in units]
    kept = [u for u in us if not u["removed"]]

    def tally(l):
        return {"units": len(l), "units_fail": sum(1 for u in l if not u["passed"])}
    return {"slices": [{"slice": {"B": "x"}, "key": key, "collected": tally(us), "cleaned": tally(kept)}], "units": us, "min_units": min_units, "confidence": conf}


def state_of(n, k, mu, target):
    if n < mu:
        return "inconclusive"
    return "meets" if k / n >= target else "below"


def brute(units, mu, target, conf):
    """Independent re-tally: -> ({(serial, action): (n, k, state)}, now (n, k), to_target (r, left) or None, to_demo)."""
    kept = [(s, ps) for s, ps, rm in units if not rm]
    gone = [(s, ps) for s, ps, rm in units if rm]
    n, k = len(kept), sum(1 for _s, ps in kept if ps)
    out = {}
    for s, ps in kept:
        if not ps:
            rest = [x for x in kept if x[0] != s]
            out[(s, "remove_also")] = (len(rest), sum(1 for _a, p in rest if p))
    for s, ps in gone:
        more = kept + [(s, ps)]
        out[(s, "restore")] = (len(more), sum(1 for _a, p in more if p))
    f = n - k
    to_t = to_d = None
    for r in range(f + 1):
        m = n - r
        if m <= 0:
            break
        if to_t is None and k / m >= target:
            to_t = (r, m)
        if to_d is None and k > 0 and lower_scipy(k, m, conf) >= target:
            to_d = (r, m)
    return out, (n, k), to_t, to_d


def main():
    import assess_fixtures as A
    from padb_assess import sensitivity as S
    from padb_assess.job import load_assess_job

    # ------------------------------------------------------------------ constructed slices
    ten = [("a%d" % i, i >= 2, False) for i in range(10)]          # 10 units, 2 failing (a0, a1): k = 8
    r = S.sensitivity(mk_ev(ten), 0.9)
    rows = {(x["serial"], x["action"]): x for x in r["rows"]}
    check("H1 10 units, 2 failing: two remove_also rows, no restore rows", sorted(rows) == [("a0", "remove_also"), ("a1", "remove_also")], sorted(rows))
    x = rows[("a0", "remove_also")]
    check("H2 removing a0: 9 units, 8 passing -> 88.9% (from 80%), +8.9 points, still below 90%, no flip", x["units_now"] == 10 and x["units_after"] == 9 and close(x["yield_now"], 0.8)
          and close(x["yield_after"], 8 / 9) and close(x["delta"], 8 / 9 - 0.8) and x["state_now"] == x["state_after"] == "below" and x["flips"] == 0, x)
    check("H3 lower bounds are scipy's one-sided exact bound (k=8 of 10 and of 9)", close(x["lower_now"], lower_scipy(8, 10, 0.9), 1e-6) and close(x["lower_after"], lower_scipy(8, 9, 0.9), 1e-6), x)
    sl = r["slices"][0]
    check("H4 removals to target 90%: need 8/m >= .9 -> m = 8, so 2 removals, 8 units left; the lower bound never reaches 90% -> None",
          sl["removals_to_target"] == 2 and sl["units_left_target"] == 8 and sl["removals_to_demonstrate"] is None and sl["units_left_demonstrate"] is None and sl["failing_kept"] == 2, sl)
    seven = [("u%d" % i, i >= 2, False) for i in range(7)]         # 7 units, 2 failing: 5/7 = 71.4% below .8; remove one -> 5/6 = 83.3% meets
    r2 = S.sensitivity(mk_ev(seven), 0.8)
    y = r2["rows"][0]
    check("H5 a single removal that lifts the verdict below -> meets is flagged: 5/7 -> 5/6 at target 80%", y["state_now"] == "below" and y["state_after"] == "meets" and y["flips"] == 1 and r2["slices"][0]["single_flips"] == 2, (y, r2["slices"][0]))
    six = [("u%d" % i, i >= 1, False) for i in range(6)]           # 6 units, 1 failing, min 6: 5/6 = 83.3% >= .8 meets; removing it leaves 5 units -> inconclusive
    r3 = S.sensitivity(mk_ev(six), 0.8)
    check("H6 removal that leaves fewer than the minimum units: meets -> inconclusive is a flip", r3["rows"][0]["state_now"] == "meets" and r3["rows"][0]["state_after"] == "inconclusive" and r3["rows"][0]["flips"] == 1, r3["rows"][0])
    rst = [("p", True, True), ("q", False, True)] + [("u%d" % i, True, False) for i in range(7)] + [("f", False, False)]   # 8 kept: 7 pass; removed p (passed) and q (failed)
    r4 = S.sensitivity(mk_ev(rst), 0.8)
    rr = {(x["serial"], x["action"]): x for x in r4["rows"]}
    check("H7 restore of a removed PASSING unit: 9 units, 8 passing (87.5% -> 88.9%, up); restore of a removed FAILING unit: 9 units, 7 passing (down)",
          rr[("p", "restore")]["units_after"] == 9 and close(rr[("p", "restore")]["yield_after"], 8 / 9) and rr[("p", "restore")]["delta"] > 0
          and rr[("q", "restore")]["units_after"] == 9 and close(rr[("q", "restore")]["yield_after"], 7 / 9) and rr[("q", "restore")]["delta"] < 0, rr)
    check("H8 the slice line counts what was removed (2) and the failing units that stay (1)", r4["slices"][0]["removed"] == 2 and r4["slices"][0]["failing_kept"] == 1, r4["slices"][0])
    r5 = S.sensitivity(mk_ev([("a", True, False), ("b", True, False), ("c", True, False), ("d", True, False), ("e", True, False), ("f", True, False)]), 0.9)
    check("H9 nothing fails: no what-if rows, removals to target 0, units left = all", r5["rows"] == [] and r5["slices"][0]["removals_to_target"] == 0 and r5["slices"][0]["units_left_target"] == 6)
    r6 = S.sensitivity(mk_ev([("a", False, False), ("b", False, False)]), 0.9)
    check("H10 nobody passes: target unreachable by removals (None), yield 0, lower 0", r6["slices"][0]["removals_to_target"] is None and r6["slices"][0]["yield"] == 0.0 and r6["slices"][0]["lower"] == 0.0, r6["slices"][0])
    r7 = S.sensitivity(mk_ev([("a", True, True), ("b", False, True)]), 0.9)
    check("H11 every unit removed (n = 0): yield and lower are nan, state inconclusive, restore rows exist, no crash", math.isnan(r7["slices"][0]["yield"]) and r7["slices"][0]["state"] == "inconclusive"
          and len(r7["rows"]) == 2 and all(x["action"] == "restore" for x in r7["rows"]), r7)
    big = [("u%d" % i, i >= 1, False) for i in range(40)]           # 39/40 passing: lower bound at .9 conf is ~0.89; one-sided
    r8 = S.sensitivity(mk_ev(big, min_units=6, conf=0.80), 0.90)
    y8 = r8["slices"][0]
    want = next((r_ for r_ in range(2) if 39 > 0 and lower_scipy(39, 40 - r_, 0.80) >= 0.90), None)
    check("H12 demonstrate: the fewest removals for the one-sided lower bound to reach the target equals the scipy-based search", y8["removals_to_demonstrate"] == want, (y8, want))
    r9 = S.sensitivity(mk_ev(ten), 0.9, confidence=0.5)
    check("H13 an explicit confidence overrides the evaluation's", close(r9["rows"][0]["lower_now"], lower_scipy(8, 10, 0.5), 1e-6) and r9["confidence"] == 0.5)

    five = [("u%d" % i, True, False) for i in range(5)] + [("g", True, True)]    # 5 kept (inconclusive, min 6), 1 removed passing: restoring it -> 6 units, meets
    r10 = S.sensitivity(mk_ev(five), 0.9)
    check("H14 a RESTORE that changes the verdict (inconclusive -> meets) is flagged and counted in the slice's single_flips",
          r10["rows"][0]["action"] == "restore" and r10["rows"][0]["flips"] == 1 and r10["rows"][0]["state_now"] == "inconclusive" and r10["rows"][0]["state_after"] == "meets"
          and r10["slices"][0]["single_flips"] == 1, (r10["rows"], r10["slices"]))
    ten_pass = [("u%d" % i, True, False) for i in range(10)]
    edge = lower_scipy(10, 10, 0.9)
    check("H15 the lower bound reaching the target EXACTLY counts as demonstrated (>=): 10 of 10 at target = its own bound -> 0 removals",
          S.sensitivity(mk_ev(ten_pass), edge)["slices"][0]["removals_to_demonstrate"] == 0 and S.sensitivity(mk_ev(ten_pass), edge + 1e-6)["slices"][0]["removals_to_demonstrate"] is None)
    rcm = parse(S.rows_csv(S.sensitivity(mk_ev(rst), 0.8)))
    check("H16 change_pts carries its sign in the csv: a restore of a passing unit '+', of a failing unit '-'",
          {c["serial"]: c["change_pts"][0] for c in rcm if c["action"] == "restore"} == {"p": "+", "q": "-"}, rcm)

    # ------------------------------------------------------------------ random slices against the brute force
    rnd = random.Random(11)
    ok = True
    msg = None
    for t in range(150):
        n_u = rnd.randint(1, 16)
        units = [("s%02d" % i, rnd.random() < 0.7, rnd.random() < 0.25) for i in range(n_u)]
        mu, target, conf = rnd.choice([(1, 0.9, 0.9), (6, 0.8, 0.9), (3, 0.95, 0.8), (6, 0.7, 0.95)])
        res = S.sensitivity(mk_ev(units, mu, conf), target)
        out, (n, k), to_t, to_d = brute(units, mu, target, conf)
        got = {(x["serial"], x["action"]): x for x in res["rows"]}
        good = set(got) == set(out)
        for key_, (n2, k2) in out.items():
            g = got.get(key_)
            if not g:
                continue
            good &= (g["units_after"] == n2 and close(g["yield_after"], (k2 / n2) if n2 else math.nan) and close(g["lower_after"], lower_scipy(k2, n2, conf), 1e-6)
                     and g["state_after"] == state_of(n2, k2, mu, target) and g["units_now"] == n and g["state_now"] == state_of(n, k, mu, target)
                     and g["flips"] == (1 if state_of(n2, k2, mu, target) != state_of(n, k, mu, target) else 0))
        sl = res["slices"][0]
        good &= (sl["removals_to_target"] == (to_t[0] if to_t else None) and sl["units_left_target"] == (to_t[1] if to_t else None)
                 and sl["removals_to_demonstrate"] == (to_d[0] if to_d else None) and sl["units_left_demonstrate"] == (to_d[1] if to_d else None))
        # properties
        for x in res["rows"]:
            if x["action"] == "remove_also" and n > 1:
                good &= x["yield_after"] >= x["yield_now"] - 1e-12 and (math.isnan(x["lower_now"]) or x["lower_after"] >= x["lower_now"] - 1e-9)
        if not good:
            ok = False
            msg = (t, units, mu, target, conf)
            break
    check("R1 150 random slices: every what-if (units, yield, lower, verdicts, flips) and the removals-to-target numbers equal the brute-force re-tally", ok, msg)
    prop = True
    for t in range(60):
        units = [("s%02d" % i, rnd.random() < 0.7, rnd.random() < 0.3) for i in range(rnd.randint(2, 14))]
        res = S.sensitivity(mk_ev(units, 1), 0.9)
        for x in res["rows"]:
            if math.isnan(x["delta"]):
                continue
            ps = next(p for s, p, _r in units if s == x["serial"])
            prop &= (x["delta"] >= -1e-12) if x["action"] == "remove_also" else ((x["delta"] >= -1e-12) if ps else (x["delta"] <= 1e-12))
    check("R2 properties: removing a failing unit never lowers the yield; restoring a failing one never raises it; restoring a passing one never lowers it", prop)

    # ------------------------------------------------------------------ fixture
    root = Path(tempfile.mkdtemp(prefix="assess_sens_"))
    paths = A.write_all(root / "fx")
    cfg, _ = load_assess_job(paths["job"])
    res_dir = Path(cfg["results_dir"])
    slices = [(b, m) for b in ("Low", "Mid", "High", "Top") for m in A.MODES]

    def serials_of(b):
        return A.TOP_SERIALS if b == "Top" else A.SERIALS

    def fails(s, b, m):
        for run, _st in enumerate(A.RUNS):
            for f_i, f in enumerate(A.FREQS[b]):
                if A.value_for(s, b, f, f_i, m, run) > A.LIMIT[b]:
                    return True
        return False

    def fixture_check(res, removed=()):
        bad = []
        for b, m in slices:
            name = "Band=%s; Mode=%s" % (b, m)
            units = [(s, not fails(s, b, m), s in removed) for s in serials_of(b)]
            out, (n, k), to_t, to_d = brute(units, int(cfg.get("min_units_per_slice", 6)), res["target"], res["confidence"])
            got = {(x["serial"], x["action"]): x for x in res["rows"] if x["slice"] == name}
            sl = next(s for s in res["slices"] if s["slice"] == name)
            if set(got) != set(out) or sl["units"] != n or sl["failing_kept"] != n - k or sl["removals_to_target"] != (to_t[0] if to_t else None):
                bad.append((name, sorted(got), sorted(out)))
                continue
            for key_, (n2, k2) in out.items():
                if got[key_]["units_after"] != n2 or not close(got[key_]["yield_after"], (k2 / n2) if n2 else math.nan):
                    bad.append((name, key_))
        return bad
    res, pr = S.sensitivity_job(cfg)
    check("F0 sensitivity_job runs on the fixture with no problems; the default target is the job's", res is not None and not [p for p in pr if p.startswith("error")]
          and res["target"] == float(cfg.get("target_yield", cfg.get("reliability", 0.90))), pr)
    check("F1 no removals: every slice's what-ifs, units and removals-to-target match the generator-derived brute force", not fixture_check(res), fixture_check(res)[:2])
    check("F2 with no removals there are only remove_also rows", all(x["action"] == "remove_also" for x in res["rows"]) and res["rows"])
    res7, _ = S.sensitivity_job(cfg, target=0.7)
    check("F3 --target-yield 0.7 overrides the job's target and reaches the numbers", res7["target"] == 0.7 and not fixture_check(res7) and
          [s["removals_to_target"] for s in res7["slices"]] != [s["removals_to_target"] for s in res["slices"]])
    bad_t = [S.sensitivity_job(cfg, target=t)[0] for t in (0.0, 1.0, 1.5)]
    check("F4 a target outside (0, 1) is refused", bad_t == [None, None, None])
    unk, pr_u = S.sensitivity_job(cfg, scenario="nope")
    check("F5 an unknown scenario is a problem, not a crash", unk is None and any("not in the scenarios file" in p for p in pr_u), pr_u)
    sc_path = Path(cfg["scenarios_file"])
    keep_sc = sc_path.read_text(encoding="utf-8")
    sc_path.write_text("this is not json", encoding="utf-8")
    badr, prb = S.sensitivity_job(cfg)
    sc_path.write_text(keep_sc, encoding="utf-8")
    check("F6 a corrupt scenarios file gives no result and an error line (never silently ignored)", badr is None and any(p.startswith("error") for p in prb), prb)
    dc_path = Path(cfg["decisions_file"])
    keep_dc = dc_path.read_text(encoding="utf-8") if dc_path.exists() else None
    dc_path.write_text("this is not json", encoding="utf-8")
    badd, prd = S.sensitivity_job(cfg)
    if keep_dc is None:
        dc_path.unlink()
    else:
        dc_path.write_text(keep_dc, encoding="utf-8")
    check("F7 a corrupt decisions file gives no result and an error line (removals are never silently dropped)", badd is None and any(p.startswith("error") for p in prd), prd)
    dec = [{"serial": s, "slice": {}, "action": "remove", "reason": "t", "evidence": {}, "source": "manual", "approved": True, "by": "QA", "when": "2026-12-05"}
           for s in ("US001", "US002", "US003")]
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": dec}), encoding="utf-8")
    resr, _ = S.sensitivity_job(cfg)
    check("D1 with US001-003 removed everywhere: restore rows appear (3 per slice) and every what-if matches the brute force (Top has no unit left)",
          not fixture_check(resr, ("US001", "US002", "US003")) and sum(1 for x in resr["rows"] if x["action"] == "restore") == 3 * 8, fixture_check(resr, ("US001", "US002", "US003"))[:2])
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": []}), encoding="utf-8")

    # csv / html
    rc = parse(S.rows_csv(res))
    check("C1 per-removal csv: documented columns, one line per what-if, change in points = after - now", list(rc[0]) == S.RCOLS and len(rc) == len(res["rows"])
          and all(abs(float(c["change_pts"]) - (float(c["yield_after_pct"]) - float(c["yield_now_pct"]))) < 0.11 for c in rc), rc[:1])
    sc = parse(S.slices_csv(res))
    check("C2 per-slice csv: one line per slice with the documented columns", list(sc[0]) == S.SCOLS and len(sc) == 8, sc[:1])
    check("C3 no carriage returns", "\r" not in S.rows_csv(res) and "\r" not in S.slices_csv(res))
    page = S.sens_html(res, "T")
    check("C4 the page carries the notes (never lowers, a unit not counted) and the target line", "never lowers" in page and "not counted" in page and "Target yield" in page)
    fake = dict(res, rows=[dict(res["rows"][0], serial="<b>Z</b>", flips=1)], slices=[dict(res["slices"][0], slice="<i>S</i>")])
    pf = S.sens_html(fake)
    check("C5 serials and slice text are HTML-escaped; a flipping row is highlighted", "<b>Z</b>" not in pf and "&lt;b&gt;Z" in pf and "<i>S</i>" not in pf and "class='f'" in pf)
    check("C6 a non-flipping row is not highlighted", "class='f'" not in S.sens_html(dict(res, rows=[dict(res["rows"][0], flips=0)])))

    # command line
    before = {k: sha(v) for k, v in paths.items() if Path(v).is_file()}
    code, out = run_cli([paths["job"]])
    stem = "assess_fixture"
    suffixes = ("_sensitivity.csv", "_sensitivity_slices.csv", "_sensitivity.html")
    files = [res_dir / (stem + s) for s in suffixes]
    check("X1 the command writes the three files and prints the what-if count and the warning", code == 0 and all(f.exists() for f in files) and "removal what-ifs" in out and "never lowers" in out, out)
    check("X2 the csv the command wrote equals the library's", files[0].read_text(encoding="utf-8") == S.rows_csv(res))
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
    code, out = run_cli([paths["job"], "--target-yield", "0.7", "--out", root / "o"])
    got = parse((root / "o" / (stem + "_sensitivity_slices.csv")).read_text(encoding="utf-8")) if code == 0 else []
    check("X5 --target-yield and --out reach the result", code == 0 and [g["removals_to_target"] for g in got] == [str(s["removals_to_target"]) if s["removals_to_target"] is not None else "" for s in res7["slices"]], (out, got[:1]))
    for bad_v in ("0", "1", "1.2"):
        code, out = run_cli([paths["job"], "--target-yield", bad_v, "--out", root / "o2"])
        check("X6 --target-yield %s is refused (exit 2), nothing written" % bad_v, code == 2 and not (root / "o2").exists(), out)
    code, out = run_cli([root / "missing_job.json", "--out", root / "o3"])
    check("X7 a missing job is a problem (exit 2), nothing written", code == 2 and not (root / "o3").exists(), out)
    code, out = run_cli([paths["job"], "--scenario", "nope", "--out", root / "o4"])
    check("X8 an unknown scenario is a problem (exit 2), nothing written", code == 2 and not (root / "o4").exists(), out)

    # annotate only
    importers = []
    for p in list((HERE / "padb_assess").glob("*.py")) + list(HERE.glob("padb_*.py")) + list(HERE.glob("webapp/*.py")):
        if p.name in ("sensitivity.py", "padb_assess_sensitivity.py"):
            continue
        if re.search(r"\bfrom\s+(\.|padb_assess\.)sensitivity\b|\bimport\s+sensitivity\b|padb_assess\.sensitivity", p.read_text(encoding="utf-8", errors="replace")):
            importers.append(p.name)
    check("A1 nothing imports sensitivity except its command", importers == [], importers)
    src = (HERE / "padb_assess" / "sensitivity.py").read_text(encoding="utf-8")
    check("A2 sensitivity.py writes no file (no write_text / open( / mkdir)", not re.search(r"write_text|\bopen\(|mkdir|\.write\(", src))
    after = {k: sha(v) for k, v in paths.items() if Path(v).is_file()}
    check("A3 the job, scenarios and data files are byte-identical after every run", before == after)
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
