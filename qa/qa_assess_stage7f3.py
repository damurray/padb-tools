r"""qa_assess_stage7f3.py -- v4.0 stage 7f part 3: cross-site unit yield side by side (padb_assess.sites, padb_assess_sites.py).

Independent oracles: a two-site fixture built from the stage fixture (site A = all rows; site B = the same rows with renamed serials and
US011 / US012 left out), so each site's unit yield per band x mode is known BY CONSTRUCTION from assess_fixtures.make_truth(); the
Clopper-Pearson intervals come from scipy's beta quantiles (not the module under test); the verdicts are recomputed from those intervals.
Layers: the pivot (one row per band x mode; units / yield / interval / difference in percentage points per site, exact); the verdict rule
(similar / different / inconclusive / missing, including touching intervals and too few units); the primary site (job key, option, unknown
primary -> note + fallback, default = first in natural order); approved removals change only the site they name; the files (CSV + HTML,
escaping, no overwrite without force, nothing else touched); data with no Site dimension (honest refusal, no files); annotate-only /
offline imports.  Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import ast
import copy
import csv
import hashlib
import io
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


def tree(folder):
    return {str(p.relative_to(folder)): sha(p) for p in sorted(Path(folder).rglob("*")) if p.is_file()}


def cp(k, n, conf=0.90):
    """Clopper-Pearson interval from scipy's beta quantiles (independent of padb_assess.stats)."""
    from scipy.stats import beta
    a = (1 - conf) / 2
    lo = 0.0 if k == 0 else float(beta.ppf(a, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - a, k + 1, n - k))
    return lo, hi


def verdict(ka, na, kb, nb, min_units=6):
    if na < min_units or nb < min_units:
        return "inconclusive"
    (al, ah), (bl, bh) = cp(ka, na), cp(kb, nb)
    return "different" if (bh < al or bl > ah) else "similar"


def parse(text):
    return list(csv.DictReader(io.StringIO(text)))


def run_cli(args):
    r = subprocess.run([sys.executable, str(HERE / "padb_assess_sites.py")] + [str(a) for a in args], capture_output=True, text=True, cwd=str(HERE))
    return r.returncode, r.stdout + r.stderr


def two_site(folder, drop_b=("US011", "US012"), band_b_drop=None, primary=None, site_names=("A", "B")):
    """Write the merged two-site fixture; -> job path."""
    import pandas as pd
    import assess_fixtures as A
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rows = A.make_rows()
    sa, sb = site_names
    a = [dict(r, Group=r["Group"] + "  Site: " + sa) for r in rows]
    b = []
    for r in rows:
        if r["Serial Number"] in drop_b:
            continue
        if band_b_drop and A.band_of(r[A.X_COL]) == band_b_drop:
            continue
        b.append(dict(r, Group=r["Group"] + "  Site: " + sb, **{"Serial Number": "B" + r["Serial Number"]}))
    df = pd.DataFrame(a + b)
    (folder / "bands.json").write_text(json.dumps(A.bands_doc()), encoding="utf-8")
    df.astype(str).to_parquet(folder / "merged.parquet", index=False)
    job = {"analysis": "spec_assessment", "parquet_path": "merged.parquet", "x_col": A.X_COL, "x_label": A.X_COL, "x_unit": "MHz",
           "results_dir": "res"}
    if primary:
        job["primary_site"] = primary
    (folder / "merged_assess_job.json").write_text(json.dumps(job), encoding="utf-8")
    return folder / "merged_assess_job.json"


def main():
    import assess_fixtures as A
    from padb_assess import sites as S
    from padb_assess.job import load_assess_job
    truth = A.make_truth()
    root = Path(tempfile.mkdtemp(prefix="assess7f3_"))
    nb = 0

    def fresh(**kw):
        nonlocal nb
        nb += 1
        return two_site(root / ("c%d" % nb), **kw)

    # ------------------------------------------------------------------ the pivot against construction truth
    job = fresh()
    code, out = run_cli([job])
    res_dir = job.parent / "res"
    check("P1 the command succeeds, writes merged_sites.csv and .html, names the primary and the sites", code == 0 and (res_dir / "merged_sites.csv").exists()
          and (res_dir / "merged_sites.html").exists() and "primary A; sites A, B" in out, out)
    rows = parse((res_dir / "merged_sites.csv").read_text(encoding="utf-8"))
    check("P2 one row per band x mode (8) with the Site dimension taken out of the slice text", len(rows) == 8 and all("Site" not in r["slice"] for r in rows)
          and {r["slice"] for r in rows} == {"Band=%s; Mode=%s" % (b, m) for b in ("Low", "Mid", "High", "Top") for m in ("1", "2")}, [r["slice"] for r in rows])
    hdr = list(rows[0].keys())
    check("P3 columns: slice, then units / yield / ci_lo / ci_hi / removed per site, then difference + verdict for B against A",
          hdr == ["slice"] + ["%s %s" % (s, c) for s in "AB" for c in ("units", "yield", "ci_lo", "ci_hi", "removed")] + ["B vs A (pp)", "B verdict"], hdr)
    good, errs = 0, []
    for r in rows:
        sl = dict(kv.split("=", 1) for kv in r["slice"].split("; "))
        key = (sl["Band"], sl["Mode"])
        n_a = truth["n_units"][key]
        f = set(truth["fail_units"][key])
        n_b = n_a - (0 if key[0] == "Top" else 2)                 # US011 / US012 are clean units, absent from B (and not in Top at all)
        k_a, k_b = n_a - len(f), n_b - len(f)
        exp = {"A units": n_a, "B units": n_b, "A yield": k_a / n_a, "B yield": k_b / n_b, "A removed": 0, "B removed": 0}
        ok = all(abs(float(r[c]) - v) < 1e-5 for c, v in exp.items())
        for s, k, n in (("A", k_a, n_a), ("B", k_b, n_b)):
            lo, hi = cp(k, n)
            ok = ok and abs(float(r[s + " ci_lo"]) - lo) < 1e-5 and abs(float(r[s + " ci_hi"]) - hi) < 1e-5
        ok = ok and abs(float(r["B vs A (pp)"]) - 100 * (k_b / n_b - k_a / n_a)) < 1e-4 and r["B verdict"] == verdict(k_a, n_a, k_b, n_b)
        if ok:
            good += 1
        else:
            errs.append((key, r))
    check("P4 every row equals the construction truth: units, yields, scipy intervals, difference in pp, verdict", good == 8, errs[:1])
    check("P5 the by-construction mix is real: Top is inconclusive (3 units), the others similar", {r["slice"]: r["B verdict"] for r in rows}.get("Band=Top; Mode=1") == "inconclusive"
          and {r["B verdict"] for r in rows if "Top" not in r["slice"]} <= {"similar", "different"}, [r["B verdict"] for r in rows])

    # a mix with a missing slice: site B lacks the three always-failing units US001-US003 (so B is better than A where they fail)
    jd = fresh(drop_b=("US001", "US002", "US003"))
    run_cli([jd])
    rd = parse((jd.parent / "res" / "merged_sites.csv").read_text(encoding="utf-8"))
    exp_v, got_v, okd = [], [], True
    for r in rd:
        sl = dict(kv.split("=", 1) for kv in r["slice"].split("; "))
        key = (sl["Band"], sl["Mode"])
        serials = A.TOP_SERIALS if key[0] == "Top" else A.SERIALS
        f = set(truth["fail_units"][key])
        gone = {"US001", "US002", "US003"}
        n_a, n_b = len(serials), len([x for x in serials if x not in gone])
        k_a, k_b = n_a - len(f), n_b - len(f - gone)
        exp_v.append(verdict(k_a, n_a, k_b, n_b) if n_b else "missing")
        got_v.append(r["B verdict"])
        okd = okd and int(r["B units"]) == n_b and abs(float(r["B yield"]) - k_b / n_b) < 1e-5 if n_b else okd
    check("P6 with B missing the failing units the verdicts follow the scipy oracle row by row, (Top, which B has no unit in, is 'missing')", okd and exp_v == got_v and "missing" in got_v and "inconclusive" not in got_v[:6], (exp_v, got_v))

    # ------------------------------------------------------------------ verdict rule on synthetic evaluations
    def ev_of(spec):
        """spec = {slice name: {site: (k, n)}} -> a minimal engine-shaped evaluation (Band + Site dims)."""
        sl = []
        for band, d in spec.items():
            for site, (k, n) in d.items():
                lo, hi = cp(k, n)
                cl = {"units": n, "unit_yield": (k / n) if n else float("nan"), "ci": [lo, hi]}
                sl.append({"slice": {"Band": band, "Site": site}, "collected": cl, "cleaned": cl, "n_removed": 0})
        return {"slice_dims": ["Band", "Site"], "slices": sl}

    r_ = S.compare_sites(ev_of({"X": {"A": (20, 20), "B": (6, 20)}}), None, 6)
    check("V1 disjoint intervals -> different, difference in pp exact", r_["rows"][0]["vs"]["B"]["verdict"] == "different" and abs(r_["rows"][0]["vs"]["B"]["diff_pp"] - (-70.0)) < 1e-9, r_["rows"])
    r_ = S.compare_sites(ev_of({"X": {"A": (20, 20), "B": (19, 20)}}), None, 6)
    check("V2 overlapping intervals -> similar", r_["rows"][0]["vs"]["B"]["verdict"] == "similar", r_["rows"])
    r_ = S.compare_sites(ev_of({"X": {"A": (5, 5), "B": (0, 5)}}), None, 6)
    check("V3 clearly different but under min_units -> inconclusive, still no verdict", r_["rows"][0]["vs"]["B"]["verdict"] == "inconclusive", r_["rows"])
    r_ = S.compare_sites(ev_of({"X": {"A": (20, 20), "B": (0, 5)}}), None, 6)
    check("V4 only ONE side short of min_units is enough for inconclusive", r_["rows"][0]["vs"]["B"]["verdict"] == "inconclusive", r_["rows"])
    r_ = S.compare_sites(ev_of({"X": {"A": (20, 20), "B": (2, 6)}}), None, 6)
    check("V5 exactly min_units units counts as enough (>= min_units)", r_["rows"][0]["vs"]["B"]["verdict"] == "different", r_["rows"])
    r_ = S.compare_sites(ev_of({"X": {"A": (20, 20)}, "Y": {"B": (10, 10)}}), None, 6)
    check("V6 a site absent from a slice, or the primary absent -> missing", [x["vs"]["B"]["verdict"] for x in r_["rows"]] == ["missing", "missing"]
          and all(x["vs"]["B"]["diff_pp"] is None for x in r_["rows"]), r_["rows"])
    # touching intervals: build an evaluation whose B upper bound equals A's lower bound exactly
    ev = ev_of({"X": {"A": (20, 20), "B": (6, 20)}})
    a_lo = [s for s in ev["slices"] if s["slice"]["Site"] == "A"][0]["cleaned"]["ci"][0]
    [s for s in ev["slices"] if s["slice"]["Site"] == "B"][0]["cleaned"]["ci"][1] = a_lo
    check("V7 touching intervals (B upper == A lower) are NOT disjoint -> similar", S.compare_sites(ev, None, 6)["rows"][0]["vs"]["B"]["verdict"] == "similar")
    ev = ev_of({"X": {"A": (20, 20), "B": (6, 20)}})
    a_hi = [s for s in ev["slices"] if s["slice"]["Site"] == "B"][0]["cleaned"]["ci"]
    ev["slices"][0]["cleaned"]["ci"][0] = a_hi[1] + 1e-9                     # A's lower just above B's upper
    check("V8 a gap of 1e-9 is disjoint -> different", S.compare_sites(ev, None, 6)["rows"][0]["vs"]["B"]["verdict"] == "different")
    ev = ev_of({"X": {"A": (3, 20), "B": (20, 20)}})
    check("V9 the other direction (B better than A): different, positive difference", S.compare_sites(ev, None, 6)["rows"][0]["vs"]["B"]["verdict"] == "different"
          and S.compare_sites(ev, None, 6)["rows"][0]["vs"]["B"]["diff_pp"] > 0)
    check("V10 no Site dimension -> site_dim None, a note, no rows", (lambda x: x["site_dim"] is None and x["rows"] == [] and x["notes"])(
        S.compare_sites({"slice_dims": ["Band"], "slices": []}, None, 6)))
    check("V11 the Site dimension is found by name in any case (`site`, ` SITE `)", S.site_dim(["Band", "site"]) == "site" and S.site_dim([" SITE "]) == " SITE " and S.site_dim(["Band", "Mode"]) is None)
    three = ev_of({"X": {"A": (20, 20), "B": (19, 20), "C": (2, 20)}})
    r3 = S.compare_sites(three, None, 6)
    check("V12 three sites: every other site is compared with the primary only, sites in natural order",
          r3["sites"] == ["A", "B", "C"] and list(r3["rows"][0]["vs"]) == ["B", "C"] and r3["rows"][0]["vs"]["C"]["verdict"] == "different", r3)
    nat = S.compare_sites(ev_of({"X": {"S10": (10, 10), "S2": (10, 10)}}), None, 6)
    check("V13 natural sort: S2 comes before S10 (so S2 is the default primary)", nat["sites"] == ["S2", "S10"] and nat["primary"] == "S2", nat["sites"])

    # ------------------------------------------------------------------ primary site
    code, out = run_cli([job, "--primary", "B", "--out", root / "pB"])
    rb = parse((root / "pB" / "merged_sites.csv").read_text(encoding="utf-8"))
    check("S1 --primary B reverses the comparison: columns 'A vs B (pp)' and the opposite sign", code == 0 and "A vs B (pp)" in rb[0] and "B vs A (pp)" not in rb[0]
          and abs(float(rb[0]["A vs B (pp)"]) + float(rows[0]["B vs A (pp)"])) < 1e-4, rb[0])
    jp = fresh(primary="B")
    code, out = run_cli([jp])
    r2 = parse((jp.parent / "res" / "merged_sites.csv").read_text(encoding="utf-8"))
    check("S2 the job key primary_site is honoured", code == 0 and "A vs B (pp)" in r2[0] and "primary B" in out, out)
    code, out = run_cli([job, "--primary", "Z", "--out", root / "pZ"])
    check("S3 an unknown primary falls back to the first site and says so (note), still exit 0", code == 0 and "primary site 'Z' is not in this data" in out and "primary A" in out, out)
    code, out = run_cli([jp, "--primary", "A", "--out", root / "pOpt"])
    check("S4 the option wins over the job key", "primary A" in out, out)

    # ------------------------------------------------------------------ approved removals change only the named site
    jr = fresh()
    cfg, _ = load_assess_job(jr)
    Path(cfg["results_dir"]).mkdir(parents=True, exist_ok=True)
    # US003 fails in every slice of site A (and BUS003 in B). Approve its removal in site A only.
    dec = {"decisions": [{"serial": "US003", "slice": {"Site": "A"}, "action": "remove", "reason": "test", "evidence": {}, "source": "manual",
                          "approved": True, "by": "QA", "when": "2026-12-04"}]}
    Path(cfg["decisions_file"]).write_text(json.dumps(dec), encoding="utf-8")
    code, out = run_cli([jr])
    rr = parse((jr.parent / "res" / "merged_sites.csv").read_text(encoding="utf-8"))
    ok = True
    for r in rr:
        sl = dict(kv.split("=", 1) for kv in r["slice"].split("; "))
        key = (sl["Band"], sl["Mode"])
        n_a = truth["n_units"][key]
        f = set(truth["fail_units"][key])
        n_b = n_a - (0 if key[0] == "Top" else 2)
        ok = ok and r["A removed"] == "1" and r["B removed"] == "0" and int(r["A units"]) == n_a - 1 and int(r["B units"]) == n_b
        k_a = (n_a - 1) - len(f - {"US003"})
        ok = ok and abs(float(r["A yield"]) - k_a / (n_a - 1)) < 1e-5
    check("R1 an approved removal for site A lowers A's units by one and its fails by one in every slice; B is untouched", ok and code == 0, rr[0])
    dec["decisions"][0]["approved"] = False
    Path(cfg["decisions_file"]).write_text(json.dumps(dec), encoding="utf-8")
    run_cli([jr, "--force"])
    ru = parse((jr.parent / "res" / "merged_sites.csv").read_text(encoding="utf-8"))
    check("R2 the same decision UNAPPROVED removes nothing", all(r["A removed"] == "0" for r in ru) and ru[0]["A units"] == str(truth["n_units"][("Low", "1")]), ru[0])
    Path(cfg["decisions_file"]).write_text("{not json", encoding="utf-8")
    code, out = run_cli([jr, "--force"])
    check("R3 an unreadable decisions file is reported (exit 2), not ignored", code == 2 and "error" in out.lower(), out)

    # ------------------------------------------------------------------ missing band at one site; scenario choice
    jm = fresh(band_b_drop="Top")
    code, out = run_cli([jm])
    rm = parse((jm.parent / "res" / "merged_sites.csv").read_text(encoding="utf-8"))
    tops = [r for r in rm if "Top" in r["slice"]]
    check("M1 a band that site B never measured: the row stays, B cells are empty, verdict 'missing'", len(rm) == 8 and all(r["B verdict"] == "missing" and r["B units"] == "" and r["B vs A (pp)"] == "" for r in tops), tops)
    code, out = run_cli([job, "--scenario", "nope", "--out", root / "pS"])
    check("M2 an unknown scenario name is an error (exit 2), no files", code == 2 and "scenario" in out and not (root / "pS").exists(), out)
    jn = fresh()
    cfg, _ = load_assess_job(jn)
    Path(cfg["results_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["scenarios_file"]).write_text(json.dumps({"scenarios": {"datasheet": {"spec_hi": None, "spec_lo": None, "uncertainty": "stored"},
                                                                    "all pass": {"ranges": [{"upper": 1e6, "lower": -1e6, "lo": 0, "hi": 5000}], "uncertainty": "stored"}}}), encoding="utf-8")
    code, out = run_cli([jn, "--scenario", "all pass"])
    rs = parse((jn.parent / "res" / "merged_sites.csv").read_text(encoding="utf-8"))
    check("M3 --scenario picks that scenario: with every limit lifted both sites yield 1.0 and are similar", code == 0 and all(r["A yield"] == "1" and r["B yield"] == "1" and r["B vs A (pp)"] in ("0", "-0") for r in rs), rs[0])

    # ------------------------------------------------------------------ files
    h = (res_dir / "merged_sites.html").read_text(encoding="utf-8")
    check("F1 the page is self-contained text: a title, the primary, the table, the verdict legend, one data row per slice",
          h.startswith("<!DOCTYPE html>") and "Primary (reference) site: <b>A</b>" in h and h.count("<tr>") == 9 and "inconclusive" in h and "http" not in h, h[:300])
    check("F2 the CSV uses LF line ends and no byte-order mark", b"\r" not in (res_dir / "merged_sites.csv").read_bytes() and not (res_dir / "merged_sites.csv").read_bytes().startswith(b"\xef\xbb\xbf"))
    page = S.site_html({"site_dim": "Site", "sites": ["A<b>", "B"], "primary": "A<b>", "notes": ["x<script>"], "rows": []}, "t<i>")
    check("F3 site names, notes and title are HTML-escaped", "<script>" not in page and "A&lt;b&gt;" in page and "t&lt;i&gt;" in page, page[:400])
    before = tree(job.parent)
    code, out = run_cli([job])
    check("F4 a second run refuses to overwrite (exit 2) and changes nothing", code == 2 and "already exists" in out and tree(job.parent) == before, out)
    code, out = run_cli([job, "--force"])
    after = tree(job.parent)
    check("F5 --force rewrites the two files with identical content (deterministic); the source, bands and job are untouched",
          code == 0 and after == before, {k for k in after if after.get(k) != before.get(k)})
    check("F6 the source parquet, job and bands are byte-identical to what was written", sha(job.parent / "merged.parquet") == before["merged.parquet"] and sha(job) == before["merged_assess_job.json"])

    # ------------------------------------------------------------------ no Site dimension
    plain = root / "plain"
    paths = A.write_all(plain)
    code, out = run_cli([paths["job"]])
    check("N1 data with no Site dimension: exit 2, a plain note, no _sites files", code == 2 and "no Site dimension" in out and not list(plain.rglob("*_sites.*")), out)
    code, out = run_cli([root / "missing_job.json"])
    check("N2 a missing job file is an error (exit 2), not a traceback", code == 2 and "Traceback" not in out, out)

    # ------------------------------------------------------------------ the sign-off bundle carries it
    from padb_assess import bundle as BU
    jb = fresh()
    cfgb, _ = load_assess_job(jb)
    Path(cfgb["results_dir"]).mkdir(parents=True, exist_ok=True)
    rb_ = BU.build_bundle(cfgb)
    bd = Path(rb_["dir"])
    man = json.loads((bd / "manifest.json").read_text(encoding="utf-8"))
    listed = {f["name"]: f for f in man["files"]}
    check("B1 a bundle of two-site data holds site_comparison.csv and .html, hashed in the manifest",
          "site_comparison.csv" in listed and "site_comparison.html" in listed and listed["site_comparison.csv"]["sha256"] == sha(bd / "site_comparison.csv")
          and listed["site_comparison.csv"]["size"] == (bd / "site_comparison.csv").stat().st_size, sorted(listed))
    run_cli([jb, "--out", root / "bcmp"])
    check("B3 identical to the stand-alone command's CSV", (bd / "site_comparison.csv").read_bytes() == (root / "bcmp" / "merged_sites.csv").read_bytes())
    rep = BU.verify_bundle(bd, cfgb)
    check("B4 the bundle verifies, including a fresh recomputation of the site comparison", rep["ok"] and any("site_comparison.csv equals" in c[0] and c[1] for c in rep["checks"]), rep["checks"])
    # tamper with the CSV AND repair its hash in the manifest: only the recomputation can see it
    (bd / "site_comparison.csv").write_text((bd / "site_comparison.csv").read_text(encoding="utf-8").replace("similar", "different", 1), encoding="utf-8", newline="")
    man2 = copy.deepcopy(man)
    for f in man2["files"]:
        if f["name"] == "site_comparison.csv":
            f["sha256"], f["size"] = sha(bd / f["name"]), (bd / f["name"]).stat().st_size
    (bd / "manifest.json").write_text(json.dumps(man2, indent=2), encoding="utf-8")
    rep = BU.verify_bundle(bd, cfgb)
    check("B5 an edited site table with its hash repaired is caught by the recomputation", not rep["ok"] and any("site_comparison.csv equals" in c[0] and not c[1] for c in rep["checks"]), rep["checks"])
    pb = root / "plainb"
    pp = A.write_all(pb)
    cfgp, _ = load_assess_job(pp["job"])
    Path(cfgp["results_dir"]).mkdir(parents=True, exist_ok=True)
    rp_ = BU.build_bundle(cfgp)
    check("B6 a bundle of single-site data has NO site files", rp_["dir"] and not list(Path(rp_["dir"]).glob("site_comparison*")), rp_.get("problems"))

    # ------------------------------------------------------------------ gaps closed after the first mutation run
    ev = ev_of({"X": {"A": (0, 0), "B": (10, 10)}})
    check("G1 a site with zero units in a slice -> missing (never a NaN verdict)", S.compare_sites(ev, None, 6)["rows"][0]["vs"]["B"]["verdict"] == "missing")
    ev = ev_of({"X": {"A": (3, 4), "B": (10, 10)}})
    check("G2 the PRIMARY being short of min_units makes it inconclusive too", S.compare_sites(ev, None, 6)["rows"][0]["vs"]["B"]["verdict"] == "inconclusive")
    ev = ev_of({"X": {"A": (20, 20), "B": (19, 20)}})
    ev["slices"][1]["collected"] = {"units": 20, "unit_yield": 0.0, "ci": [0.0, 0.05]}      # collected would be disjoint, cleaned overlaps
    check("G3 the verdict reads the CLEANED interval, never the collected one", S.compare_sites(ev, None, 6)["rows"][0]["vs"]["B"]["verdict"] == "similar")
    rowsx = [{"slice": "S<i>", "dims": {}, "sites": {"A<b>": {"cleaned": {"units": 1, "unit_yield": 1.0, "ci": [0.1, 1.0]}, "removed": 0}}, "vs": {}}]
    pg = S.site_html({"site_dim": "Site", "sites": ["A<b>"], "primary": "A<b>", "notes": [], "rows": rowsx}, "t")
    check("G4 slice text, site names in the header and the primary line are escaped", "<i>" not in pg and "<b>" not in pg.replace("<b>A", "").replace("</b>", "") and "S&lt;i&gt;" in pg and "A&lt;b&gt;" in pg, pg[-600:])
    jv = fresh()
    cv, _ = load_assess_job(jv)
    Path(cv["results_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cv["decisions_file"]).write_text(json.dumps({"decisions": [{"serial": "US003", "slice": {}, "action": "bogus", "approved": True}]}), encoding="utf-8")
    code, out = run_cli([jv])
    check("G5 a decisions file that parses but is invalid is refused (exit 2), nothing written", code == 2 and not (jv.parent / "res" / "merged_sites.csv").exists(), out)
    jc = fresh()
    d0 = json.loads(jc.read_text(encoding="utf-8"))
    d0["min_units_per_slice"] = 100
    jc.write_text(json.dumps(d0), encoding="utf-8")
    run_cli([jc])
    rc = parse((jc.parent / "res" / "merged_sites.csv").read_text(encoding="utf-8"))
    check("G6 the job's min_units_per_slice is used: with 100 required every row is inconclusive", all(r["B verdict"] == "inconclusive" for r in rc), [r["B verdict"] for r in rc])
    jf = fresh()
    d0 = json.loads(jf.read_text(encoding="utf-8"))
    d0["confidence"] = 0.5
    jf.write_text(json.dumps(d0), encoding="utf-8")
    run_cli([jf])
    rf = parse((jf.parent / "res" / "merged_sites.csv").read_text(encoding="utf-8"))
    lo, hi = cp(9, 12, 0.5)
    check("G7 the job's confidence is used for the intervals (50 % interval of 9/12)", any(abs(float(r["A ci_lo"]) - lo) < 1e-5 and abs(float(r["A ci_hi"]) - hi) < 1e-5 for r in rf), rf[0])
    (res_dir / "merged_sites.csv").unlink()
    code, out = run_cli([job])
    check("G8 the HTML alone existing also blocks a run without --force", code == 2 and "merged_sites.html" in out, out)
    run_cli([job, "--force"])
    check("G9 the page title names the source", "Cross-site unit yield: merged" in (res_dir / "merged_sites.html").read_text(encoding="utf-8"))
    jbad = fresh()
    d0 = json.loads(jbad.read_text(encoding="utf-8"))
    d0["min_units_per_slice"] = "many"
    jbad.write_text(json.dumps(d0), encoding="utf-8")
    code, out = run_cli([jbad])
    check("G10 a job with an invalid value stops (exit 2) instead of guessing", code == 2 and not (jbad.parent / "res" / "merged_sites.csv").exists(), out)
    jq = fresh(primary="B")
    cq, _ = load_assess_job(jq)
    Path(cq["results_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cq["decisions_file"]).write_text(json.dumps({"decisions": [{"serial": "US003", "slice": {"Site": "A"}, "action": "remove", "reason": "t", "evidence": {},
                                                                    "source": "manual", "approved": True, "by": "QA", "when": "2026-12-04"}]}), encoding="utf-8")
    rq = BU.build_bundle(cq)
    bq = parse((Path(rq["dir"]) / "site_comparison.csv").read_text(encoding="utf-8"))
    check("G11 the bundle's site table applies the approved removals and the job's primary_site", "A vs B (pp)" in bq[0] and all(r["A removed"] == "1" for r in bq), bq[0])
    check("G12 single-site bundle: no site files and the manifest lists none", not any("site_comparison" in f["name"] for f in json.loads((Path(rp_["dir"]) / "manifest.json").read_text(encoding="utf-8"))["files"]))

    # ------------------------------------------------------------------ source contract: annotate-only, offline
    src = (HERE / "padb_assess" / "sites.py").read_text(encoding="utf-8")
    mods = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add(("." + (node.module or "")) if node.level else node.module.split(".")[0])
    check("O1 sites.py imports only the standard library and the assessment's own read-only modules (no network, no pandas, no writers)",
          mods <= {"csv", "html", "io", "math", "pathlib", "__future__", ".engine", ".formats", ".job", ".recommend"}, mods)
    bad = []
    for f in (HERE / "padb_assess").glob("*.py"):
        if f.name in ("sites.py", "bundle.py"):
            continue
        if "sites" in [n.module.split(".")[-1] if isinstance(n, ast.ImportFrom) and n.module else "" for n in ast.walk(ast.parse(f.read_text(encoding="utf-8")))] \
                or "from .sites" in f.read_text(encoding="utf-8") or "padb_assess.sites" in f.read_text(encoding="utf-8"):
            bad.append(f.name)
    check("O2 no engine / classifier / recommender / report module imports sites (annotate only)", not bad, bad)

    # ------------------------------------------------------------------ determinism of the evaluation it reads
    a1 = S.compare_job(load_assess_job(job)[0])[0]
    a2 = S.compare_job(load_assess_job(job)[0])[0]
    check("D1 two evaluations give the identical table", S.rows_csv(a1) == S.rows_csv(a2) and S.rows_csv(a1) == (res_dir / "merged_sites.csv").read_text(encoding="utf-8"))
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
