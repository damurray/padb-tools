r"""qa_assess_normality.py -- v4.0 worklist item 1: per-slice normality check of the unit worst margins (padb_assess.normality, padb_assess_normality.py).

Independent oracles: skewness / excess kurtosis re-derived with plain-Python moment formulas (not scipy); Shapiro-Wilk against two published-style
reference values computed for tiny samples plus scipy on an independently derived sample; Q-Q positions from statistics.NormalDist; and the end
to end margins re-derived straight from the fixture generator (min over a unit's points of limit - value, per band x mode) instead of from the
engine. Layers: describe() on constructed samples (normal-shaped, skewed, bimodal, constant, too few, NaN); kept vs all (a sample that is normal only
after its outlier is removed flips); the low-power note; alpha; the CSV / HTML / Q-Q SVG; the command line (files, no overwrite, bad alpha, bad
job); end to end on the assessment fixture with an approved removal; annotate-only imports. Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import ast
import csv
import hashlib
import io
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path
from statistics import NormalDist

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


def tree(folder):
    return {str(p.relative_to(folder)): sha(p) for p in sorted(Path(folder).rglob("*")) if p.is_file()}


def parse(text):
    return list(csv.DictReader(io.StringIO(text)))


def moments(v):
    """Bias-corrected sample skewness and excess kurtosis from the textbook formulas (G1, G2)."""
    n = len(v)
    m = sum(v) / n
    d = [x - m for x in v]
    m2 = sum(x ** 2 for x in d) / n
    m3 = sum(x ** 3 for x in d) / n
    m4 = sum(x ** 4 for x in d) / n
    g1 = m3 / m2 ** 1.5
    g2 = m4 / m2 ** 2 - 3
    G1 = g1 * math.sqrt(n * (n - 1)) / (n - 2)
    G2 = ((n - 1) / ((n - 2) * (n - 3))) * ((n + 1) * g2 + 6) if n >= 4 else None
    return G1, G2


def run_cli(args):
    r = subprocess.run([sys.executable, str(HERE / "padb_assess_normality.py")] + [str(a) for a in args], capture_output=True, text=True, cwd=str(HERE))
    return r.returncode, r.stdout + r.stderr


def ev_of(samples):
    """samples = {slice name: [(margin, removed?)]} -> an engine-shaped evaluation."""
    sl, us = [], []
    for name, lst in samples.items():
        sl.append({"slice": {"Band": name}, "key": "k_" + name})
        for i, (m, rm) in enumerate(lst):
            us.append({"key": "k_" + name, "serial": "S%d" % i, "margin": m, "removed": rm})
    return {"slices": sl, "units": us}


def main():
    import assess_fixtures as A
    from padb_assess import normality as N
    from padb_assess.job import load_assess_job
    from scipy import stats

    nd = NormalDist()
    normalish = [nd.inv_cdf((i + 0.5) / 30) for i in range(30)]                  # exactly normal-shaped, n = 30
    skewed = [math.exp(x) for x in normalish]                                    # log-normal: clearly skewed
    bimodal = [0.0 + 0.01 * i for i in range(15)] + [10.0 + 0.01 * i for i in range(15)]

    # ------------------------------------------------------------------ describe()
    d = N.describe(normalish)
    check("D1 a normal-shaped sample of 30: W close to 1, p large, no evidence against", d["n"] == 30 and d["W"] > 0.98 and d["p"] > 0.5 and d["verdict"] == "no_evidence_against", d)
    d = N.describe(skewed)
    check("D2 a log-normal sample is not_normal with positive skew", d["verdict"] == "not_normal" and d["skew"] > 1 and d["p"] < 0.05, d)
    d = N.describe(bimodal)
    check("D3 a two-cluster sample is not_normal", d["verdict"] == "not_normal", d)
    for name, smp in (("normal-shaped", normalish), ("skewed", skewed), ("bimodal", bimodal), ("small", [1.0, 2.5, 2.7, 5.0, 9.0])):
        g1, g2 = moments(smp)
        dd = N.describe(smp)
        check("D4 skewness / excess kurtosis equal the textbook moment formulas (%s)" % name, abs(dd["skew"] - g1) < 1e-9 and abs(dd["kurt"] - g2) < 1e-9, (dd, g1, g2))
    d = N.describe([1, 2, 3, 4, 5])
    check("D5 Shapiro-Wilk of 1..5 is W = 0.9868, p = 0.9672 (published reference for this sample)", abs(d["W"] - 0.986762) < 5e-4 and abs(d["p"] - 0.967174) < 5e-3, d)
    d = N.describe([1, 2, 3, 4, 100])
    check("D6 one gross outlier among five: not_normal at 5 %", d["verdict"] == "not_normal" and d["W"] < 0.7, d)
    check("D7 a constant sample is zero_spread (no W, no p)", N.describe([2.0] * 8) == {"n": 8, "W": None, "p": None, "skew": None, "kurt": None, "verdict": "zero_spread"})
    check("D8 fewer than 3 units is too_few, nothing computed", N.describe([1.0, 2.0])["verdict"] == "too_few" and N.describe([])["n"] == 0 and N.describe([1.0, 2.0])["W"] is None)
    d = N.describe([1.0, 2.0, 4.0])
    check("D9 exactly 3 units: tested; kurtosis needs 4 so it is blank", d["W"] is not None and d["kurt"] is None and d["skew"] is not None, d)
    d = N.describe([1.0, float("nan"), 2.0, float("inf"), 3.0, None, 4.0, 6.0])
    check("D10 NaN / inf / None are dropped before testing (n counts the finite ones)", d["n"] == 5, d)
    base = [1.0, 2.5, 2.7, 5.0, 9.0, 4.2, 3.3]
    p05 = N.describe(base, 0.05)["p"]
    check("D11 alpha moves the verdict at the boundary: p just under / over", N.describe(base, p05 + 1e-6)["verdict"] == "not_normal" and N.describe(base, p05 - 1e-6)["verdict"] == "no_evidence_against"
          and N.describe(base, p05)["verdict"] == "no_evidence_against", p05)

    # ------------------------------------------------------------------ Q-Q positions
    q = N.qq_points([3.0, 1.0, 2.0, 5.0, 4.0])
    exp = [nd.inv_cdf((i + 1 - 0.375) / (5 + 0.25)) for i in range(5)]
    check("Q1 Q-Q points are the sorted margins against Blom normal quantiles", [p[1] for p in q] == [1.0, 2.0, 3.0, 4.0, 5.0] and all(abs(a[0] - b) < 1e-12 for a, b in zip(q, exp)), q)
    check("Q2 the quantiles are symmetric about 0 and increasing", abs(q[0][0] + q[-1][0]) < 1e-12 and abs(q[2][0]) < 1e-12 and all(q[i][0] < q[i + 1][0] for i in range(4)))
    svg = N.qq_svg(N.qq_points(normalish))
    check("Q3 the SVG has one dot per unit, a reference line, no script, no external reference", svg.count("<circle") == 30 and svg.count("<line") == 1 and "<script" not in svg and "http://www.w3.org/2000/svg" in svg and "href" not in svg, svg[:200])
    check("Q4 no plot for < 3 units or a constant sample", N.qq_svg(N.qq_points([1.0, 2.0])) == "" and N.qq_svg(N.qq_points([2.0] * 5)) == "")

    # ------------------------------------------------------------------ kept vs all; notes
    out_ = [(m, False) for m in normalish[:-1]]
    ev = ev_of({"S": [(m, False) for m in normalish], "F": out_ + [(1000.0, True)]})
    res = N.check_normality(ev)
    byn = {r["slice"]: r for r in res["rows"]}
    f = byn["Band=F"]
    check("K1 a slice normal only after removing its extreme unit: kept = no_evidence_against, all = not_normal, flips, and the note says so",
          f["kept"]["verdict"] == "no_evidence_against" and f["all"]["verdict"] == "not_normal" and f["flips"] and "verdict differs" in f["note"] and f["removed"] == 1, f)
    s = byn["Band=S"]
    check("K2 nothing removed: kept == all, no flip", s["kept"] == s["all"] and not s["flips"] and s["removed"] == 0 and "verdict differs" not in s["note"], s)
    check("K3 kept uses only units that stay (n 29), all uses every unit (n 30)", f["kept"]["n"] == 29 and f["all"]["n"] == 30)
    check("K4 under 20 units every row carries the low-power note; at 30 it does not", "low power" in N.check_normality(ev_of({"X": [(float(i), False) for i in range(12)]}))["rows"][0]["note"]
          and "low power" not in s["note"] and "low power" in N.check_normality(ev_of({"X": [(float(i), False) for i in range(19)]}))["rows"][0]["note"]
          and "low power" not in N.check_normality(ev_of({"X": [(float(i), False) for i in range(20)]}))["rows"][0]["note"])
    r2 = N.check_normality(ev_of({"X": [(1, False), (2, False), (3, True), (50, True)]}))["rows"][0]
    check("K5 a verdict that is too_few on one side never counts as a flip", not r2["flips"] and r2["kept"]["verdict"] == "too_few" and r2["all"]["n"] == 4, r2)
    check("K6 slices keep the evaluation's order; the slice text names its dimension values", [r["slice"] for r in res["rows"]] == ["Band=S", "Band=F"])
    ev7 = ev_of({"B": [(m, False) for m in base]})
    resa = N.check_normality(ev7, 0.9999)
    check("K7 alpha is passed through and recorded (default 0.05 -> no evidence against, 0.9999 -> not_normal for the same sample)",
          resa["alpha"] == 0.9999 and N.check_normality(ev7)["alpha"] == 0.05 and resa["rows"][0]["kept"]["verdict"] == "not_normal"
          and N.check_normality(ev7)["rows"][0]["kept"]["verdict"] == "no_evidence_against")

    # ------------------------------------------------------------------ files
    cs = N.rows_csv(res)
    rows = parse(cs)
    check("F1 CSV columns, one row per slice, LF line ends, values as formatted", list(rows[0].keys()) == N.COLS and len(rows) == 2 and "\r" not in cs and rows[1]["flips"] == "yes" and rows[0]["flips"] == "no"
          and float(rows[0]["W_kept"]) == float("%.6g" % N.describe(normalish)["W"]), rows[1])
    pg = N.normality_html(res, "t<i>")
    check("F2 the page: title escaped, table with a row per slice, 2 SVGs, the not-evidence-of-normality caveat, no external links",
          "t&lt;i&gt;" in pg and pg.count("<svg") == 2 and "NOT evidence of normality" in pg and "http://" not in pg.replace("http://www.w3.org/2000/svg", ""), pg[:300])
    evx = ev_of({"<b>X</b>": [(float(i), False) for i in range(5)]})
    check("F3 slice text is HTML-escaped", "<b>X</b>" not in N.normality_html(N.check_normality(evx)) and "&lt;b&gt;X" in N.normality_html(N.check_normality(evx)))

    # ------------------------------------------------------------------ end to end on the fixture, margins re-derived from the generator
    root = Path(tempfile.mkdtemp(prefix="assess_norm_"))
    paths = A.write_all(root / "fx")
    cfg, _ = load_assess_job(paths["job"])
    res_dir = Path(cfg["results_dir"])
    code, out = run_cli([paths["job"]])
    check("E1 the command succeeds and writes <stem>_normality.csv / .html", code == 0 and (res_dir / "assess_fixture_normality.csv").exists() and (res_dir / "assess_fixture_normality.html").exists() and "verdict flip" in out, out)
    rows = parse((res_dir / "assess_fixture_normality.csv").read_text(encoding="utf-8"))
    check("E2 one row per band x mode (8)", len(rows) == 8 and {r["slice"] for r in rows} == {"Band=%s; Mode=%s" % (b, m) for b in ("Low", "Mid", "High", "Top") for m in ("1", "2")}, [r["slice"] for r in rows])

    def margins_of(band, mode):
        serials = A.TOP_SERIALS if band == "Top" else A.SERIALS
        out_m = []
        for s_ in serials:
            vals = [A.LIMIT[band] - A.value_for(s_, band, f_, f_i, mode, run) for run, _stamp in enumerate(A.RUNS) for f_i, f_ in enumerate(A.FREQS[band])]
            out_m.append(min(vals))
        return out_m
    ok, bad = 0, []
    for r in rows:
        sl = dict(kv.split("=", 1) for kv in r["slice"].split("; "))
        mg = margins_of(sl["Band"], sl["Mode"])
        want = N.describe(mg)
        got = (int(r["n_kept"]), r["verdict_kept"], float(r["W_kept"]) if r["W_kept"] else None)
        if got[0] == want["n"] == int(r["n_all"]) and got[1] == want["verdict"] and ((got[2] is None and want["W"] is None) or abs(got[2] - want["W"]) < 1e-5):
            ok += 1
        else:
            bad.append((r["slice"], got, want))
    check("E3 every slice's n, verdict and W equal a Shapiro-Wilk of margins re-derived straight from the fixture generator (not from the engine)", ok == 8, bad[:2])
    check("E4 nothing is approved yet: kept == all in every row, removed 0", all(r["removed"] == "0" and r["n_kept"] == r["n_all"] for r in rows))
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": [{"serial": "US003", "slice": {}, "action": "remove", "reason": "t", "evidence": {}, "source": "manual",
                                                                    "approved": True, "by": "QA", "when": "2026-12-04"}]}), encoding="utf-8")
    code, out = run_cli([paths["job"], "--force"])
    rows2 = parse((res_dir / "assess_fixture_normality.csv").read_text(encoding="utf-8"))
    ok = True
    for r in rows2:
        sl = dict(kv.split("=", 1) for kv in r["slice"].split("; "))
        serials = A.TOP_SERIALS if sl["Band"] == "Top" else A.SERIALS
        mg = dict(zip(serials, margins_of(sl["Band"], sl["Mode"])))
        kept = [m for s_, m in mg.items() if s_ != "US003"]
        want_k, want_a = N.describe(kept), N.describe(list(mg.values()))
        ok = ok and r["removed"] == "1" and int(r["n_kept"]) == len(kept) and int(r["n_all"]) == len(mg) and r["verdict_kept"] == want_k["verdict"] and r["verdict_all"] == want_a["verdict"] \
            and (r["W_kept"] == "" or abs(float(r["W_kept"]) - want_k["W"]) < 1e-5) and (r["W_all"] == "" or abs(float(r["W_all"]) - want_a["W"]) < 1e-5)
    check("E5 with US003 removed (approved): kept excludes it, all includes it, both match the independently derived samples", ok and code == 0, rows2[0])
    before = tree(root / "fx")
    code, out = run_cli([paths["job"]])
    check("E6 a second run refuses to overwrite (exit 2) and changes nothing", code == 2 and "already exists" in out and tree(root / "fx") == before, out)
    (res_dir / "assess_fixture_normality.csv").unlink()
    code, out = run_cli([paths["job"]])
    check("E7 the HTML alone existing also blocks a run", code == 2 and "_normality.html" in out, out)
    run_cli([paths["job"], "--force", "--out", root / "o1"])
    run_cli([paths["job"], "--force", "--out", root / "o2"])
    check("E8 two runs write byte-identical files (deterministic); --out is honoured", sha(root / "o1" / "assess_fixture_normality.csv") == sha(root / "o2" / "assess_fixture_normality.csv")
          and sha(root / "o1" / "assess_fixture_normality.html") == sha(root / "o2" / "assess_fixture_normality.html"))
    code, out = run_cli([paths["job"], "--force", "--alpha", "0.9999", "--out", root / "o3"])
    r3 = parse((root / "o3" / "assess_fixture_normality.csv").read_text(encoding="utf-8"))
    check("E9 --alpha reaches the verdicts (0.9999 -> every testable slice not_normal)", code == 0 and all(r["verdict_kept"] in ("not_normal", "zero_spread", "too_few") for r in r3) and "alpha 0.9999" in out, out)
    for bad_a in ("0", "1", "-0.1", "2"):
        code, out = run_cli([paths["job"], "--alpha", bad_a, "--out", root / "o4"])
        if code != 2:
            break
    check("E10 an alpha outside (0, 1) is refused (exit 2), nothing written", code == 2 and not (root / "o4").exists(), out)
    code, out = run_cli([paths["job"], "--scenario", "nope", "--out", root / "o5"])
    check("E11 an unknown scenario is an error (exit 2), no files", code == 2 and "scenario" in out and not (root / "o5").exists(), out)
    code, out = run_cli([root / "missing.json"])
    check("E12 a missing job is an error (exit 2), not a traceback", code == 2 and "Traceback" not in out, out)
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": [{"serial": "US003", "slice": {}, "action": "bogus", "approved": True}]}), encoding="utf-8")
    code, out = run_cli([paths["job"], "--force", "--out", root / "o6"])
    check("E13 an invalid decisions file is refused (exit 2), nothing written", code == 2 and not (root / "o6").exists(), out)
    Path(cfg["decisions_file"]).write_text("{not json", encoding="utf-8")
    code, out = run_cli([paths["job"], "--force", "--out", root / "o7"])
    check("E14 an unreadable decisions file is refused (exit 2)", code == 2 and not (root / "o7").exists(), out)
    d0 = json.loads(Path(paths["job"]).read_text(encoding="utf-8"))
    d0["min_units_per_slice"] = "many"
    jb = root / "fx" / "bad_assess_job.json"
    jb.write_text(json.dumps(d0), encoding="utf-8")
    code, out = run_cli([jb, "--out", root / "o8"])
    check("E15 a job with an invalid value stops (exit 2) instead of guessing", code == 2 and not (root / "o8").exists(), out)

    # ------------------------------------------------------------------ gaps closed after the first mutation run
    import re as _re
    pts = N.qq_points(skewed[:24])
    sv = N.qq_svg(pts)
    ln = [float(x) for x in _re.search(r"<line x1='([\d.]+)' y1='([\d.]+)' x2='([\d.]+)' y2='([\d.]+)'", sv).groups()]
    dots = [(float(a), float(b)) for a, b in _re.findall(r"<circle cx='([\d.]+)' cy='([\d.]+)'", sv)]
    n_ = len(pts)

    def off(pt):
        (x1, y1, x2, y2), (px, py) = ln, pt
        return abs((x2 - x1) * (y1 - py) - (x1 - px) * (y2 - y1)) / math.hypot(x2 - x1, y2 - y1)
    check("Q5 the reference line passes through the two quartile dots (not the end points) of a skewed sample",
          off(dots[int(0.25 * (n_ - 1))]) < 0.2 and off(dots[int(round(0.75 * (n_ - 1)))]) < 0.2 and off(dots[0]) > 1.0, (ln, off(dots[0])))
    sys.path.insert(0, str(HERE))
    import io as _io
    import contextlib
    import padb_assess_normality as CLI
    real = CLI.normality_job
    flipped = N.check_normality(ev)
    flipped["scenario"] = "x"
    CLI.normality_job = lambda cfg, scenario, alpha: (flipped, [])
    try:
        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = CLI.main([str(paths["job"]), "--force", "--out", str(root / "o9"), "--alpha", "0.01"])
    finally:
        CLI.normality_job = real
    check("G1 the command's summary line counts the verdict flips (1 here) and reports the alpha", code == 0 and "1 verdict flip(s)" in buf.getvalue() and "alpha 0.01" in buf.getvalue(), buf.getvalue())
    seen = []
    CLI.normality_job = lambda cfg, scenario, alpha: (seen.append(alpha) or None, ["error: stop"])
    try:
        with contextlib.redirect_stdout(_io.StringIO()):
            CLI.main([str(paths["job"]), "--out", str(root / "o10"), "--alpha", "0.01"])
    finally:
        CLI.normality_job = real
    check("G2 --alpha reaches normality_job", seen == [0.01], seen)
    Path(cfg["decisions_file"]).write_text(json.dumps({"decisions": []}), encoding="utf-8")
    code, out = run_cli([paths["job"], "--force", "--alpha", "0.123", "--out", root / "o11"])
    hh = (root / "o11" / "assess_fixture_normality.html").read_text(encoding="utf-8")
    check("G3 the page states the alpha used and names the source in its title", "Significance level 0.123" in hh and "<title>Normality of unit worst margins: assess_fixture</title>" in hh, hh[:300])

    # ------------------------------------------------------------------ source contract
    src = (HERE / "padb_assess" / "normality.py").read_text(encoding="utf-8")
    mods = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add(("." + (node.module or "")) if node.level else node.module.split(".")[0])
    check("O1 normality.py imports only the standard library, scipy (inside describe) and the assessment's read-only modules", mods <= {"csv", "html", "io", "math", "pathlib", "statistics", "scipy", "__future__", ".engine", ".formats", ".job", ".recommend"}, mods)
    bad = [f.name for f in (HERE / "padb_assess").glob("*.py") if f.name != "normality.py" and ("padb_assess.normality" in f.read_text(encoding="utf-8") or "from .normality" in f.read_text(encoding="utf-8"))]
    check("O2 no engine / classifier / recommender / capability / report module imports it (annotate only)", not bad, bad)
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
