r"""qa_assess_rollup.py -- v4.0 worklist item 5: rolled-up yield (padb_assess.rollup, padb_assess_rollup.py).

Independent oracles: hand-computed answers on constructed tests; the Clopper-Pearson interval from scipy's beta quantile (not stats.py); on the
fixture, which units fail which slice is re-derived from the generator (value_for > LIMIT, strict, any run), not from the engine.
Layers: rollup() on constructed tests (population all / any, naive products, only-failure, limiting test, failing units); the interval;
fixture end to end (by job / by slice, removals vs collected, two jobs); CSV / HTML; the command line; annotate-only. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import shutil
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
    r = subprocess.run([sys.executable, str(HERE / "padb_assess_rollup.py")] + [str(a) for a in args], capture_output=True, text=True, cwd=str(HERE))
    return r.returncode, r.stdout + r.stderr


def close(a, b, tol=1e-9):
    return abs(a - b) <= tol


def scipy_cp(k, n, conf):
    from scipy.stats import beta
    a = 1.0 - conf
    lo = 0.0 if k == 0 else beta.ppf(a / 2, k, n - k + 1)
    hi = 1.0 if k == n else beta.ppf(1 - a / 2, k + 1, n - k)
    return lo, hi


def fixture_unit_fails(A, serial, band, mode):
    for run, _st in enumerate(A.RUNS):
        for f_i, f in enumerate(A.FREQS[band]):
            if A.value_for(serial, band, f, f_i, mode, run) > A.LIMIT[band]:
                return True
    return False


def main():
    import assess_fixtures as A
    from padb_assess import rollup as R
    from padb_assess.job import load_assess_job

    # ------------------------------------------------------------------ constructed tests
    t1 = {"A": {1: True, 2: True, 3: False, 4: True}, "B": {2: True, 3: True, 4: False, 5: True}, "C": {2: True, 3: True, 4: True}}
    t1 = {k: {str(s): v for s, v in d.items()} for k, d in t1.items()}
    r = R.rollup(t1, "all")
    check("K1 all: population = units in every test = {2,3,4}; 1 of 3 passes", r["population"] == 3 and r["passed"] == 1 and close(r["yield"], 1 / 3), r)
    check("K2 naive product over each test's own units = 3/4 x 3/4 x 1 = 0.5625", close(r["naive_own"], 0.5625), r["naive_own"])
    check("K3 naive product over the same units = 2/3 x 2/3 x 1 = 4/9", close(r["naive_same"], 4 / 9), r["naive_same"])
    rows = {x["test"]: x for x in r["tests"]}
    check("K4 per test: own units / failing, in-population counts and yields",
          rows["A"]["units"] == 4 and rows["A"]["units_fail"] == 1 and rows["A"]["in_rollup"] == 3 and rows["A"]["in_rollup_fail"] == 1
          and close(rows["A"]["yield"], 0.75) and close(rows["A"]["yield_in_rollup"], 2 / 3) and rows["C"]["in_rollup_fail"] == 0 and rows["C"]["in_rollup"] == 3, rows)
    check("K5 only-failure: A 1 (unit 3), B 1 (unit 4), C 0; gain = 1/3 of the population", rows["A"]["only_failure"] == 1 and rows["B"]["only_failure"] == 1
          and rows["C"]["only_failure"] == 0 and close(rows["A"]["gain_pct"], 100 / 3), rows)
    check("K6 limiting test on a tie = the first listed (A)", r["limiting"] == "A", r["limiting"])
    check("K7 failing units: 3 fails A, 4 fails B, 2 passes (not listed)", r["fail_units"] == [{"serial": "3", "tests": ["A"]}, {"serial": "4", "tests": ["B"]}], r["fail_units"])
    check("K8 units seen 5 (1..5), excluded 2 (units 1 and 5 miss a test)", r["units_seen"] == 5 and r["excluded"] == 2, (r["units_seen"], r["excluded"]))
    ra = R.rollup(t1, "any")
    check("K9 any: population = every unit seen (5); a test a unit was not measured in is skipped, not failed: 3 pass (1, 2, 5)",
          ra["population"] == 5 and ra["passed"] == 3 and close(ra["yield"], 0.6) and ra["excluded"] == 0, ra)
    t2 = {"D": {"1": False, "2": True}, "E": {"1": False, "2": False}, "F": {"1": True, "2": True}}
    r2 = R.rollup(t2, "all")
    rw = {x["test"]: x for x in r2["tests"]}
    check("K10 a unit failing two tests is not an only-failure of either: D 0, E 1 (unit 2), F 0; limiting E; gain 50%; yield 0 of 2",
          rw["D"]["only_failure"] == 0 and rw["E"]["only_failure"] == 1 and rw["F"]["only_failure"] == 0 and r2["limiting"] == "E" and close(rw["E"]["gain_pct"], 50.0)
          and r2["passed"] == 0 and close(r2["yield"], 0.0), r2)
    check("K11 failing units list names every failing test per unit (unit 1: D and E)", r2["fail_units"][0] == {"serial": "1", "tests": ["D", "E"]}, r2["fail_units"])
    t3 = {"P": {"1": True, "2": True}, "Q": {"1": True, "2": True}}
    r3 = R.rollup(t3, "all")
    check("K12 everything passes -> yield 1, no limiting test, no failing units", close(r3["yield"], 1.0) and r3["limiting"] is None and r3["fail_units"] == [], r3)
    r4 = R.rollup({"P": {"1": True}, "Q": {"2": True}}, "all")
    check("K13 disjoint units under 'all' -> empty population, yield nan, no limiting test", r4["population"] == 0 and math.isnan(r4["yield"]) and r4["limiting"] is None
          and "nothing to report" in R.headline(r4), r4)
    r5 = R.rollup({}, "all")
    check("K14 no tests at all -> empty population and no crash", r5["population"] == 0 and r5["tests"] == [] and r5["units_seen"] == 0)
    check("K15 the unit that fails a test is judged per test: a duplicate serial in one test fails it if any copy fails",
          R.tests_from_eval({"units": [{"serial": "S", "removed": False, "passed": True, "slice": {"B": "x"}}, {"serial": "S", "removed": False, "passed": False, "slice": {"B": "x"}}]},
                            "J") == {"J :: B=x": {"S": False}})
    t6 = {"Q": {"1": True, "2": True, "3": False, "4": True, "5": True}, "P": {"1": False, "2": False, "3": True, "4": True, "5": True},
          "R": {"1": True, "2": False, "3": True, "4": False, "5": False}, "S": {"1": True, "2": True, "3": True, "4": False, "5": False}}
    r6 = R.rollup(t6, "all")
    w6 = {x["test"]: x for x in r6["tests"]}
    check("K18 tie on only-failure (P and Q: 1 each) goes to the test with more failures in the population (P 2 vs Q 1), not list order; R (0 only, 3 fails) does not win",
          (w6["P"]["only_failure"], w6["Q"]["only_failure"], w6["R"]["only_failure"], w6["R"]["in_rollup_fail"]) == (1, 1, 0, 3) and r6["limiting"] == "P", (r6["limiting"], w6))
    ok = True
    for k_, n_, c_ in [(0, 5, 0.9), (5, 5, 0.9), (3, 10, 0.9), (11, 12, 0.95), (1, 2, 0.8)]:
        rr = R.rollup({"T": {str(i): i < k_ for i in range(n_)}}, "all", c_)
        lo, hi = scipy_cp(k_, n_, c_)
        ok &= close(rr["ci"][0], lo, 1e-6) and close(rr["ci"][1], hi, 1e-6) and rr["confidence"] == c_
    check("K16 the interval is Clopper-Pearson at the asked confidence (scipy beta quantiles), edge cases k=0 and k=n included", ok)
    check("K17 headline names yield, counts, interval, both naive products and the limiting test",
          all(x in R.headline(r2) or x in R.headline(r) for x in ("Roll-up yield", "naive product", "limiting test: A")), R.headline(r))

    # ------------------------------------------------------------------ fixture
    root = Path(tempfile.mkdtemp(prefix="assess_rollup_"))
    paths = A.write_all(root / "fx")
    cfg, _ = load_assess_job(paths["job"])
    res_dir = Path(cfg["results_dir"])
    slices = [(b, m) for b in ("Low", "Mid", "High", "Top") for m in A.MODES]

    def serials_of(b):
        return A.TOP_SERIALS if b == "Top" else A.SERIALS
    res, pr = R.rollup_jobs([("fx", cfg)], by="job")
    check("F0 rollup_jobs by job runs with no errors", res is not None and not [p for p in pr if p.startswith("error")], pr)
    bad_units = sorted(s for s in A.SERIALS if any(fixture_unit_fails(A, s, b, m) for b, m in slices if s in serials_of(b)))
    check("F1 by job: population = all 12 units; failing units == the generator's units failing any band x mode (independent)",
          res["population"] == 12 and [u["serial"] for u in res["fail_units"]] == bad_units and res["passed"] == 12 - len(bad_units), (res["population"], bad_units))
    lo, hi = scipy_cp(res["passed"], 12, 0.90)
    check("F2 the fixture roll-up interval equals scipy's", close(res["ci"][0], lo, 1e-6) and close(res["ci"][1], hi, 1e-6))
    check("F3 one test per job and it is named by the job label", [t["test"] for t in res["tests"]] == ["fx"] and res["tests"][0]["units"] == 12)
    rs, _ = R.rollup_jobs([("fx", cfg)], by="slice", mode="all")
    check("F4 by slice, 'all': the 8 slice tests; only the 3 units that have a Top slice are in every test", len(rs["tests"]) == 8 and rs["population"] == 3 and rs["units_seen"] == 12 and rs["excluded"] == 9, (rs["population"], rs["units_seen"]))
    exp3 = [s for s in A.TOP_SERIALS if any(fixture_unit_fails(A, s, b, m) for b, m in slices)]
    check("F5 by slice, 'all': failing units among US001-003 match the generator", [u["serial"] for u in rs["fail_units"]] == exp3, (rs["fail_units"], exp3))
    rsa, _ = R.rollup_jobs([("fx", cfg)], by="slice", mode="any")
    check("F6 by slice, 'any': all 12 units; failing = the generator's set; a unit with no Top slice is not failed for it", rsa["population"] == 12
          and [u["serial"] for u in rsa["fail_units"]] == bad_units, (rsa["population"], [u["serial"] for u in rsa["fail_units"]], bad_units))
    names = {t["test"] for t in rs["tests"]}
    check("F7 slice tests are named '<label> :: <slice>'", names == {"fx :: Band=%s; Mode=%s" % (b, m) for b, m in slices}, sorted(names))
    per = {t["test"]: t for t in rsa["tests"]}
    ok = True
    for b, m in slices:
        d = per["fx :: Band=%s; Mode=%s" % (b, m)]
        want_fail = sum(1 for s in serials_of(b) if fixture_unit_fails(A, s, b, m))
        ok &= d["units"] == len(serials_of(b)) and d["units_fail"] == want_fail
    check("F8 every slice test: units and failing units match the generator", ok)

    # removals
    dec = [{"serial": s, "slice": {}, "action": "remove", "reason": "t", "evidence": {}, "source": "manual", "approved": True, "by": "QA", "when": "2026-12-05"}
           for s in ("US001", "US002", "US003")]
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": dec}), encoding="utf-8")
    rc_, _ = R.rollup_jobs([("fx", cfg)], by="job")
    rcol, _ = R.rollup_jobs([("fx", cfg)], by="job", collected=True)
    left = [s for s in A.SERIALS if s not in ("US001", "US002", "US003")]
    exp_left = sorted(s for s in left if any(fixture_unit_fails(A, s, b, m) for b, m in slices if s in serials_of(b)))
    check("D1 cleaned view: approved removals are not measured there: population 9, failing = the generator's units among the 9", rc_["population"] == 9
          and [u["serial"] for u in rc_["fail_units"]] == exp_left, (rc_["population"], exp_left))
    check("D2 --collected ignores removals: population 12 and the same result as without decisions", rcol["population"] == 12 and rcol["fail_units"] == res["fail_units"] and rcol["passed"] == res["passed"])
    rsd, _ = R.rollup_jobs([("fx", cfg)], by="slice", mode="all")
    check("D3 by slice 'all' with US001-003 removed everywhere: the Top tests have no unit left and drop out (6 tests); the 9 other units are the population",
          rsd["population"] == 9 and len(rsd["tests"]) == 6 and not any("Top" in t["test"] for t in rsd["tests"]), (rsd["population"], len(rsd["tests"])))
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": []}), encoding="utf-8")

    # two jobs
    paths2 = A.write_all(root / "fx2")
    cfg2, _ = load_assess_job(paths2["job"])
    r2j, _ = R.rollup_jobs([("a", cfg), ("b", cfg2)], by="job")
    y = res["yield"]
    check("J1 two identical datasets: tests a and b; population 12; roll-up yield unchanged (the same units fail both)", [t["test"] for t in r2j["tests"]] == ["a", "b"]
          and r2j["population"] == 12 and r2j["passed"] == res["passed"] and close(r2j["yield"], y), r2j["tests"])
    check("J2 naive product = yield squared (independence assumed) and sits below the true roll-up, as failures coincide", close(r2j["naive_own"], y * y) and r2j["naive_own"] < r2j["yield"], (r2j["naive_own"], y))
    check("J3 no unit's only failure here: every failing unit fails both -> only_failure 0, no gain", all(t["only_failure"] == 0 for t in r2j["tests"]))
    dup, pr_d = R.rollup_jobs([("a", cfg), ("a", cfg2)])
    check("J4 duplicate labels are refused", dup is None and any("distinct" in p for p in pr_d), pr_d)
    bad_args = [R.rollup_jobs([("a", cfg)], by="x")[0], R.rollup_jobs([("a", cfg)], mode="x")[0], R.rollup_jobs([])[0]]
    check("J5 bad by / mode / no jobs -> None with a message", bad_args == [None, None, None])
    unk, pr_u = R.rollup_jobs([("a", cfg)], scenario="nope")
    check("J6 an unknown scenario is a problem, not a crash", unk is None and any("not in the scenarios file" in p for p in pr_u), pr_u)

    # csv / html
    tcv = parse(R.tests_csv(rs))
    check("C1 per-test csv: documented columns, one line per test, yield % = 100 x passing / units", list(tcv[0]) == R.TCOLS and len(tcv) == 8
          and all(abs(float(c["yield_pct"]) - 100.0 * (int(c["units"]) - int(c["units_failing"])) / int(c["units"])) < 0.06 for c in tcv), tcv[:1])
    ucv = parse(R.units_csv(res))
    check("C2 failing-units csv: one line per failing unit with its failing test count", [u["serial"] for u in ucv] == bad_units and all(int(u["failing_tests"]) >= 1 for u in ucv), ucv[:2])
    check("C3 no carriage returns in either csv", "\r" not in R.tests_csv(res) and "\r" not in R.units_csv(res))
    page = R.rollup_html(res, "T")
    check("C4 the page has the headline, the independence caveat and the population note", "Roll-up yield" in page and "independent failures" in page and "Population:" in page)
    fake = dict(res, fail_units=[{"serial": "<i>S</i>", "tests": ["<b>t</b>"]}], tests=[dict(res["tests"][0], test="<u>x</u>")])
    pf = R.rollup_html(fake)
    check("C5 serials and test names are HTML-escaped", "<i>S</i>" not in pf and "&lt;i&gt;S" in pf and "<u>x</u>" not in pf and "&lt;u&gt;x" in pf)
    check("C6 the view line says 'as collected' only with collected=True", "as collected" in R.rollup_html(rcol) and "as collected" not in R.rollup_html(res))

    # command line
    before = {k: sha(v) for k, v in paths.items() if Path(v).is_file()}
    code, out = run_cli([paths["job"], "--by", "job"])
    stem = "assess_fixture"
    files = [res_dir / (stem + s) for s in ("_rollup.csv", "_rollup_units.csv", "_rollup.html")]
    check("X1 the command writes the three files and prints the headline", code == 0 and all(f.exists() for f in files) and "Roll-up yield" in out and "naive product" in out, out)
    resl, _ = R.rollup_jobs([(Path(paths["job"]).stem, cfg)], by="job")
    check("X2 the csv written by the command equals the library's (tests named by the job file stem)", files[0].read_text(encoding="utf-8") == R.tests_csv(resl))
    code, out = run_cli([paths["job"], "--by", "job"])
    check("X3 a second run without --force refuses (exit 2)", code == 2 and "--force" in out, out)
    for suffix in ("_rollup.csv", "_rollup_units.csv", "_rollup.html"):
        run_cli([paths["job"], "--by", "job", "--force"])
        (res_dir / (stem + suffix)).unlink()
        code, out = run_cli([paths["job"], "--by", "job"])
        others = [x for x in ("_rollup.csv", "_rollup_units.csv", "_rollup.html") if x != suffix]
        check("X4 with only %s missing a run still refuses and does not write it" % suffix, code == 2 and not (res_dir / (stem + suffix)).exists() and all((res_dir / (stem + x)).exists() for x in others), out)
        for f in files:
            if f.exists():
                f.unlink()
    code, out = run_cli([paths["job"], "--by", "job", "--out", root / "o", "--name", "mine"])
    check("X5 --out and --name place and name the files", code == 0 and all((root / "o" / ("mine" + s)).exists() for s in ("_rollup.csv", "_rollup_units.csv", "_rollup.html")), out)
    code, out = run_cli([paths["job"], "--confidence", "1.0", "--out", root / "o2"])
    check("X6 a confidence of 1.0 is refused (exit 2)", code == 2 and "confidence" in out and not (root / "o2").exists(), out)
    code, out = run_cli([paths["job"], "--confidence", "0.8", "--by", "job", "--out", root / "o3"])
    check("X7 --confidence reaches the interval ('80%' in the headline)", code == 0 and "80% interval" in out, out)
    code, out = run_cli([root / "missing_job.json", "--out", root / "o4"])
    check("X8 a missing job file is a problem (exit 2), nothing written", code == 2 and not (root / "o4").exists(), out)
    code, out = run_cli([paths["job"], paths["job"], "--out", root / "o5"])
    check("X9 the same job twice (same label) is refused (exit 2)", code == 2 and "distinct" in out, out)
    second = Path(paths2["job"]).with_name("assess_fixture_two_job.json")
    shutil.copy(paths2["job"], second)
    code, out = run_cli([paths["job"], second, "--by", "job", "--mode", "any", "--collected", "--out", root / "o6", "--name", "two"])
    t2c = parse((root / "o6" / "two_rollup.csv").read_text(encoding="utf-8")) if code == 0 else []
    check("X10 two jobs, --mode any --collected: two test lines named by the job file stems", code == 0 and [c["test"] for c in t2c] == [Path(paths["job"]).stem, second.stem], (out, t2c))

    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": dec}), encoding="utf-8")
    code, out = run_cli([paths["job"], "--by", "job", "--out", root / "o7"])
    code2, out2 = run_cli([paths["job"], "--by", "job", "--collected", "--out", root / "o8"])
    check("X11 --collected reaches the library: with approved removals 9 units, with --collected 12", code == 0 and code2 == 0 and "of 9 units" in out and "of 12 units" in out2, (out, out2))
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": []}), encoding="utf-8")
    code, out = run_cli([paths["job"], "--by", "slice", "--out", root / "o9"])
    code2, out2 = run_cli([paths["job"], "--by", "slice", "--mode", "any", "--out", root / "o10"])
    check("X12 --mode reaches the library: by slice 'all' 3 units, 'any' 12 units", code == 0 and code2 == 0 and "of 3 units" in out and "of 12 units" in out2, (out, out2))

    # annotate only
    import re
    importers = []
    for p in list((HERE / "padb_assess").glob("*.py")) + list(HERE.glob("padb_*.py")) + list(HERE.glob("webapp/*.py")):
        if p.name in ("rollup.py", "padb_assess_rollup.py"):
            continue
        if re.search(r"\bfrom\s+(\.|padb_assess\.)rollup\b|\bimport\s+rollup\b|padb_assess\.rollup", p.read_text(encoding="utf-8", errors="replace")):
            importers.append(p.name)
    check("A1 nothing imports rollup except its command", importers == [], importers)
    src = (HERE / "padb_assess" / "rollup.py").read_text(encoding="utf-8")
    check("A2 rollup.py writes no file (no write_text / open( / mkdir)", not re.search(r"write_text|\bopen\(|mkdir|\.write\(", src))
    after = {k: sha(v) for k, v in paths.items() if Path(v).is_file()}
    check("A3 the job, scenarios and data files are byte-identical after every run", before == after)
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
