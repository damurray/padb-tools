r"""qa_core.py -- the v3.0 core (padb_core) proven equivalent to the v2 code it replaces.

The RELEASED v2.5 code IS the oracle (loaded from the `v2.5` git tag, so it cannot drift as the live
viewer moves onto the core): nothing may depend on padb_core unless it answers exactly like the
code it replaced. Groups:

  CORE-PARSE   parse_group == padb_plots._parse_group_kv on a corpus of real-world Group strings
               (PADB value padding, multi-word keys/values, no-double-space fallback, colons in
               values, empty values); the v2 viewer's own parser differs ONLY on empty values --
               pinned here so stage 2 unifies it on purpose
  CORE-INDEX   GroupIndex (site / serial / typed condition dims) == the viewer's gmap table
  CORE-SPEC    FilterSpec: validation, JSON round trip, canonical key, and to_sql() == the viewer's
               _where() (string AND args) on 300 random specs
  CORE-QUERY   Dataset.query() == the viewer's scatter() (traces, hover groups, totals) across
               random specs, group-by modes and decimation caps
  CORE-LIMITS  limits as a VIEW: verdicts == a numpy oracle, == the viewer's UPDATE-based engine,
               spec stairs equal, clearing is exact, the recorded reason ('data' / 'override') is
               right per row
  CORE-BANDS   band counts (edges inclusive) == numpy

Honest-exits 3 when duckdb is unavailable.   py qa/qa_core.py
"""
import json
import os
import random
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent.parent   # the repository root (this file lives in qa/)
sys.path.insert(0, str(HERE))
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
PASS = FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS ", desc)
    else:
        FAIL += 1
        print("  FAIL ", desc, ("-- " + str(detail)) if detail else "")


def _norm(r):
    """Compare what a user sees: group ids are internal (DuckDB's DISTINCT order differs per
    engine instance), so resolve each point's gid to its hover text before comparing."""
    out = dict(r)
    g = r.get("groups") or {}
    out["traces"] = [dict(tr, gi=[g.get(i) if i is not None else None for i in tr["gi"]]) for tr in r["traces"]]
    out["groups"] = sorted(g.values())
    return out


def _same_or_richer(a, b):
    """a (the live engine) equals the v2.5 oracle b, OR differs only by the one INTENDED change since v2.5 (2026-12-09): a sweep with few
    distinct x spends its spare point budget in stripes, so a returns MORE points per trace -- never fewer, never different ones: every VALUE
    the oracle kept (each bucket's min and max, so the extremes; compared by value because equal values at different x are a tie the two
    engines may break differently) must still be in a, with the same totals and trace sizes."""
    na, nb = _norm(a), _norm(b)
    if na == nb:
        return True
    if na["n_total"] != nb["n_total"]:
        return False
    if [(t["site"], t["n"]) for t in na["traces"]] != [(t["site"], t["n"]) for t in nb["traces"]]:
        return False
    for ta, tb in zip(na["traces"], nb["traces"]):
        pa = set(ta["y"])
        pb = set(tb["y"])
        if not pb <= pa or len(ta["x"]) < len(tb["x"]):
            return False
    return True


CORPUS = [
    "AlcState: TRUE  OA State: 0  SpurType: Close-in 10KHz high",
    "Frequency (MHz):  10  Port: RF1",                       # PADB value padding
    "Frequency (MHz):   100  Serial Number: US65080001",
    "Test Step: Room  Site: AMC2  Serial Number: MY5001",
    "Note: time 12:30:45  Port: RF2",                         # colon inside a value
    "A: 1 B: 2",                                              # no double space -> one fragment
    "plain text without keys",
    "Key:  Other: x",                                         # empty value for Key
    "Upper Spec: -76  Lower Spec: -90  Upper Uncertainty: 1.5",
    "  Leading: space   Trailing: value  ",
    "Mode: A  B  C  Port: RF1",                               # colon-less fragments merged
    "",
]


def load_oracle():
    """The v2.5 viewer, straight from the `v2.5` git tag: the released code is the oracle. (After stage 2
    the live padb_viewer IS built on padb_core, so using it here would be circular.) Skips the suite
    honestly (exit 3) when git or the tag is unavailable."""
    import importlib.util
    import subprocess
    try:
        src = subprocess.run(["git", "show", "v2.5:padb_viewer.py"], cwd=str(HERE), capture_output=True, check=True).stdout
    except Exception as exc:  # noqa: BLE001
        print("qa_core: cannot read the v2.5 oracle via git (%s) -- ENV-UNAVAILABLE, skipped" % exc)
        sys.exit(3)
    d = Path(tempfile.mkdtemp(prefix="qa_core_oracle_"))
    (d / "padb_viewer_v25.py").write_bytes(src)
    spec = importlib.util.spec_from_file_location("padb_viewer_v25", str(d / "padb_viewer_v25.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["padb_viewer_v25"] = mod
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    try:
        import duckdb  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print("qa_core: duckdb missing (%s) -- ENV-UNAVAILABLE, skipped" % exc)
        return 3
    import pandas as pd
    import padb_limits as PL
    import padb_plots
    ov = load_oracle()
    from padb_core import Dataset, FilterSpec, GroupIndex, LimitTable, parse_group, site_of, serial_of
    import padb_core.conditions as C
    import qa_viewer_ui as fx

    # ---------------- CORE-PARSE ----------------
    diffs = [g for g in CORPUS if parse_group(g) != padb_plots._parse_group_kv(g)]
    check("CORE-PARSE: parse_group == padb_plots._parse_group_kv on the corpus (%d strings)" % len(CORPUS),
          not diffs, diffs)
    check("CORE-PARSE: PADB value padding re-merged ('Frequency (MHz):  10' keeps its 10)",
          parse_group("Frequency (MHz):  10  Port: RF1") == {"Frequency (MHz)": "10", "Port": "RF1"})
    check("CORE-PARSE: a colon inside a value is kept ('12:30:45')", parse_group("Note: time 12:30:45")["Note"] == "time 12:30:45")
    vdiff = [g for g in CORPUS if ov._parse_group_dims(g) != parse_group(g)]
    check("CORE-PARSE: the v2 viewer parser differs ONLY where a fragment has an empty value (pinned)",
          all(any(f.strip().endswith(":") for f in __import__("re").split(r"\s{2,}", g)) or not parse_group(g) for g in vdiff),
          vdiff)
    rnd = random.Random(5)
    keys = ["AlcState", "Port", "OA State", "Frequency (MHz)", "Serial Number", "Site", "Test Step", "SpurType"]
    vals = ["TRUE", "FALSE", "RF1", "RF2", "10", "100", "US65080001", "Close-in 10KHz high", "AMC2", "-3.5"]
    ok = True
    for _ in range(400):
        frags = ["%s:%s%s" % (rnd.choice(keys), " " * rnd.choice([1, 1, 2, 3]), rnd.choice(vals)) for _ in range(rnd.randint(1, 6))]
        g = ("  " * rnd.randint(1, 2)).join(frags)
        ok &= parse_group(g) == padb_plots._parse_group_kv(g)
    check("CORE-PARSE: 400 random Group strings, parse_group == padb_plots._parse_group_kv", ok)
    check("CORE-PARSE: site_of / serial_of",
          site_of("Site: AMC2  X: 1") == "AMC2" and site_of("X: 1") == "(all)"
          and serial_of("Serial Number: US1  X: 1") == "US1" and serial_of("US65080001 foo") is None
          and serial_of("US65080001 foo", bare_fallback=True) == "US65080001")

    # ---------------- fixtures ----------------
    tmp = Path(tempfile.mkdtemp(prefix="qa_core_"))
    fdir = tmp / "fx"
    fdir.mkdir()
    fx.make_fixture(fdir)
    fxq = fdir / "fixture.parquet"
    r2 = np.random.default_rng(21)
    n = 4000
    xs = r2.choice(np.round(np.linspace(1, 400, 90), 2), n)
    y = r2.normal(-80, 6, n).round(2)
    hi_data = np.where(xs <= 100, -76.0, np.where(xs <= 250, -72.0, np.nan))
    lo_data = np.where(xs > 300, -98.0, np.nan)
    ser = r2.integers(0, 6, n)
    alc = r2.integers(0, 2, n)
    port = r2.integers(0, 3, n)
    site = r2.integers(0, 2, n)
    big = pd.DataFrame({
        # Mode is CONSTANT (must not become a filter), Run has 60 values (> the 40 limit, must not either)
        "Group": ["AlcState: %s  Port: RF%d  Serial Number: US6508%04d  Site: %s  Mode: CW  Run: %d  Frequency (MHz): %g"
                  % ("TRUE" if a else "FALSE", 1 + p, s, "SR" if t else "AMC2", rn, xv)
                  for a, p, s, t, xv, rn in zip(alc, port, ser, site, xs, r2.integers(0, 60, n))],
        "Frequency (MHz)": xs, "SpurPower (dBc)": y, "Upper Limit": hi_data, "Lower Limit": lo_data,
        "Test Step": np.where(r2.random(n) < 0.3, "45.0 Deg C", "Room")})
    bigq = tmp / "big.parquet"
    big.to_parquet(bigq)

    for label, pq_path, x, yv, hi0, lo0 in (
            ("fixture", fxq, None, None, None, None),
            ("synthetic", bigq, xs, y, hi_data, lo_data)):
        core = Dataset(pq_path)
        old = ov.DataSet(pq_path, engine="duckdb")

        # ---------------- CORE-INDEX ----------------
        og = pd.DataFrame(old._all("SELECT g, gid, g_site, g_serial" + "".join(", d%d" % d["id"] for d in old.dims) + " FROM gmap ORDER BY g"),
                          columns=["g", "gid", "g_site", "g_serial"] + ["d%d" % d["id"] for d in old.dims])
        cg = core.index.frame().sort_values("g").reset_index(drop=True)
        check("CORE-INDEX[%s]: condition dimensions == the viewer's (%s)" % (label, [d["name"] for d in core.dims]),
              core.dims == old.dims, (core.dims, old.dims))
        shared = [x for x in og.columns if x != "gid"]
        check("CORE-INDEX[%s]: per-group site / serial / dimension columns == the viewer's gmap table (every v2.5 column)" % label,
              all(x in cg.columns for x in og.columns)
              and cg[shared].fillna("<NA>").equals(og[shared].fillna("<NA>")),
              (cg.head(3).to_dict("list"), og.head(3).to_dict("list")))
        extra = [x for x in cg.columns if x not in og.columns]
        check("CORE-INDEX[%s]: ... plus a column for every OTHER filterable key (the stage-3b registry: %s)" % (label, extra),
              len(extra) == len(core.registry) - len(old.dims), (extra, len(core.registry), len(old.dims)))
        if label == "synthetic":
            names = [d["name"] for d in core.dims]
            check("CORE-INDEX[synthetic]: dims are exactly AlcState + Port (Mode constant, Run >40 values, Serial/Site/Frequency excluded)",
                  names == ["AlcState", "Port"], names)
        check("CORE-META[%s]: rows / serials / sites / temps / x-range == the viewer's" % label,
              (core.n_rows, core.n_serials, core.sites, core.temps, core.x_min, core.x_max, core.has_limits)
              == (old.n_rows, old.n_serials, old.sites, old.temps, old.x_min, old.x_max, old.has_limits))

        # ---------------- CORE-SPEC ----------------
        dim_ids = core.dim_ids()
        rng = random.Random(9)
        sites_pool, temps_pool = core.sites, core.temps
        ok_sql = True
        bad = None
        for _ in range(300):
            lo = round(rng.uniform(0, 200), 2)
            hi = round(lo + rng.uniform(0, 250), 2)
            sp = FilterSpec(lo=lo, hi=hi,
                            sites=rng.sample(sites_pool, rng.randint(0, len(sites_pool))),
                            temps=rng.sample(temps_pool, rng.randint(0, len(temps_pool))),
                            pf=rng.choice(["all", "pass", "fail"]), conds={})
            for d in core.dims:
                if rng.random() < 0.5:
                    sp.conds[d["id"]] = rng.sample(d["values"], rng.randint(0, len(d["values"])))
            want = old._where(lo, hi, sp.sites, sp.temps, sp.pf, {str(k): v for k, v in sp.conds.items()})
            got = sp.to_sql(dim_ids)
            if want != got:
                ok_sql, bad = False, (want, got)
                break
        check("CORE-SPEC[%s]: FilterSpec.to_sql == the viewer's _where (string and args), 300 random specs" % label,
              ok_sql, bad)

        # ---------------- CORE-QUERY ----------------
        ok_q, bad = True, None
        for _ in range(60):
            lo = round(rng.uniform(0, 150), 2)
            hi = round(lo + rng.uniform(20, 300), 2)
            sp = FilterSpec(lo=lo, hi=hi, sites=rng.sample(sites_pool, rng.randint(0, len(sites_pool))),
                            pf=rng.choice(["all", "pass", "fail"]))
            for d in core.dims:
                if rng.random() < 0.4:
                    sp.conds[d["id"]] = rng.sample(d["values"], max(1, rng.randint(1, len(d["values"]))))
            by = rng.choice([None, ["site"], ["serial"], ["d0"] if core.dims else ["site"], ["site", "temp"]])
            cap = rng.choice([20, 60, 4000])
            a = core.query(sp, cap, by)
            b = old.scatter(lo, hi, sp.sites, cap, sp.temps or None, sp.pf,
                            {str(k): v for k, v in sp.conds.items()} or None, by)
            if not _same_or_richer(a, b):
                ok_q, bad = False, (sp.to_dict(), by, cap, a["n_total"], b["n_total"], a["n_returned"], b["n_returned"])
                break
        check("CORE-QUERY[%s]: Dataset.query == the viewer's scatter() (traces, hover groups, totals), 60 random cases" % label,
              ok_q, bad)
        full_spec = FilterSpec(lo=core.x_min, hi=core.x_max)
        check("CORE-QUERY[%s]: counts() and band_counts() == the viewer / numpy" % label,
              core.counts(full_spec) == core.n_rows
              and core.count_in_bands([{"lo": 0, "hi": 150}, {"lo": 150, "hi": 320}, {"lo": 320, "hi": 400}])
              == [int(old._all("SELECT count(*) FROM pts WHERE x >= ? AND x < ?", [a, b])[0][0]) for a, b in ((0, 150), (150, 320))]
              + [int(old._all("SELECT count(*) FROM pts WHERE x >= ? AND x <= ?", [320, 400])[0][0])], label)   # lo <= x < hi; the top band keeps its upper edge

    # ---------------- CORE-EDGE: the band edge rule (padb_bands.closed_top / in_band), pure ----------------
    import padb_bands as _pb
    _bs = [{"lo": 1, "hi": 5}, {"lo": 5, "hi": 10}, {"lo": 12, "hi": 10}]
    check("CORE-EDGE: only the band reaching the highest edge keeps its upper edge", _pb.closed_top(_bs[:2]) == [False, True] and _pb.closed_top([]) == [], _pb.closed_top(_bs[:2]))
    _own = [[x for x in (4.999, 5.0, 5.001, 10.0, 10.001) if _pb.in_band(x, b["lo"], b["hi"], c)] for b, c in zip(_bs[:2], _pb.closed_top(_bs[:2]))]
    check("CORE-EDGE: a point exactly on the shared edge belongs to the band ABOVE only; the top band keeps its upper edge", _own == [[4.999], [5.0, 5.001, 10.0]], _own)
    check("CORE-EDGE teeth: with both edges inclusive the shared point would be in BOTH bands (the reported bug)",
          [x for x in (4.999, 5.0) if 1 <= x <= 5] == [4.999, 5.0] and [x for x in (4.999, 5.0) if 5 <= x <= 10] == [5.0])

    # ---------------- CORE-LIMITS (synthetic) ----------------
    core, old = Dataset(bigq), ov.DataSet(bigq, engine="duckdb")
    sets = {
        "stair": [{"lo": 0, "hi": 150, "upper": -85}, {"lo": 150, "hi": 400, "upper": -78}],
        "lower only": [{"lo": 200, "hi": 400, "lower": -88}],
        "overlap, later wins": [{"lo": 0, "hi": 400, "upper": -90}, {"lo": 120, "hi": 180, "upper": -70}],
    }
    base_f = int((((~np.isnan(hi_data)) & (y > hi_data)) | ((~np.isnan(lo_data)) & (y < lo_data))).sum())
    allspec = FilterSpec(lo=0, hi=1e9)
    check("CORE-LIMITS: before any override the data's own verdicts hold (fails == numpy oracle)",
          core.verdicts(allspec)["data"]["fail"] == base_f and core.verdicts(allspec)["override"] == {"pass": 0, "fail": 0},
          (core.verdicts(allspec), base_f))
    for label, raw in sets.items():
        lims = PL.validate(raw)[0]
        core.set_limits(lims)
        old.set_limits(lims)
        eh, el = PL.effective(xs, hi_data, lo_data, lims)
        fail = ((~np.isnan(eh)) & (y > eh)) | ((~np.isnan(el)) & (y < el))
        hv, hm, lv, lm = PL.override_arrays(xs, lims)
        cov = hm | lm
        v = core.verdicts(allspec)
        want = {"data": {"pass": int((~fail & ~cov).sum()), "fail": int((fail & ~cov).sum())},
                "override": {"pass": int((~fail & cov).sum()), "fail": int((fail & cov).sum())}}
        check("CORE-LIMITS[%s]: verdict tally AND the recorded reason (data/override) == numpy oracle" % label, v == want, (v, want))
        got = [(core.counts(FilterSpec(lo=a, hi=b, pf="fail")), core.counts(FilterSpec(lo=a, hi=b, pf="pass"))) for a, b in ((0, 400), (50, 130), (320, 400))]
        oldn = [(old.scatter(a, b, None, 4000, None, "fail")["n_total"], old.scatter(a, b, None, 4000, None, "pass")["n_total"]) for a, b in ((0, 400), (50, 130), (320, 400))]
        check("CORE-LIMITS[%s]: Passing/Failing totals == the viewer's UPDATE-based engine" % label, got == oldn, (got, oldn))
        check("CORE-LIMITS[%s]: spec stairs == the viewer's" % label, core.spec_segments() == old.spec_segments())
    ov_f = core.verdicts(allspec)["override"]["fail"] + core.verdicts(allspec)["data"]["fail"]
    check("CORE-LIMITS teeth: an override really changes the number of fails (%d -> %d)" % (base_f, ov_f), ov_f != base_f)
    core.set_limits([])
    check("CORE-LIMITS: clearing restores the data's own verdicts EXACTLY and costs no row rewrite (a view)",
          core.verdicts(allspec) == {"data": {"pass": core.n_rows - base_f, "fail": base_f}, "override": {"pass": 0, "fail": 0}}
          and core.limits.to_list() == [] and core.has_limits is True)
    core.set_limits([])
    check("CORE-LIMITS: clearing twice is idempotent", core.verdicts(allspec)["data"]["fail"] == base_f)
    try:
        core.set_limits([{"lo": 5, "hi": 1, "upper": 0}])
        rejected = False
    except ValueError:
        rejected = True
    check("CORE-LIMITS: an invalid override is rejected and leaves the engine unchanged",
          rejected and core.verdicts(allspec)["data"]["fail"] == base_f)
    nolim = tmp / "nolim.parquet"
    big.drop(columns=["Upper Limit", "Lower Limit"]).to_parquet(nolim)
    nl = Dataset(nolim)
    was = nl.has_limits
    nl.set_limits([{"lo": 0, "hi": 400, "upper": -80}])
    got = nl.counts(FilterSpec(lo=0, hi=1e9, pf="fail"))
    nl.set_limits([])
    check("CORE-LIMITS: limit-less data gains a pass/fail basis from an override and loses it on clear",
          was is False and got == int((y > -80).sum()) and nl.has_limits is False, (was, got, int((y > -80).sum())))

    # ---------------- CORE-SPEC (value semantics) ----------------
    s = FilterSpec(lo=1, hi=9, sites=["b", "a"], conds={1: ["y", "x"]}, pf="fail")
    s2 = FilterSpec.from_json(s.to_json())
    check("CORE-SPEC: JSON round trip preserves the spec", s2.to_dict() == s.to_dict(), (s.to_dict(), s2.to_dict()))
    check("CORE-SPEC: the canonical key ignores list order",
          s.key() == FilterSpec(lo=1, hi=9, sites=["a", "b"], conds={1: ["x", "y"]}, pf="fail").key())
    check("CORE-SPEC: different specs give different keys", s.key() != FilterSpec(lo=1, hi=9, pf="fail").key())
    for label, bad in {"lo above hi": {"lo": 9, "hi": 1}, "bad pf": {"pf": "maybe"}}.items():
        try:
            FilterSpec.from_dict(bad)
            raised = False
        except ValueError:
            raised = True
        check("CORE-SPEC: rejects %s" % label, raised)
    check("CORE-SPEC: an empty cond list means NOTHING (every value unticked)",
          core.counts(FilterSpec(lo=0, hi=1e9, conds={core.dims[0]["id"]: []})) == 0)
    check("CORE-SPEC: an unknown dimension id is ignored (not an error)",
          core.counts(FilterSpec(lo=0, hi=1e9, conds={999: ["x"]})) == core.n_rows)
    # ---- serials (the viewer's Serial Number filter): same value semantics as sites / temps
    sl = core.serial_list()
    sr = FilterSpec(lo=1, hi=9, serials=["b", "a"], pf="fail")
    check("CORE-SPEC: serials survive the JSON round trip and the canonical key ignores their order",
          FilterSpec.from_json(sr.to_json()).to_dict() == sr.to_dict() and sr.key() == FilterSpec(lo=1, hi=9, serials=["a", "b"], pf="fail").key()
          and sr.key() != FilterSpec(lo=1, hi=9, pf="fail").key())
    check("CORE-SPEC: serial_list() covers every row exactly once (counts add up to the row count) and lists each serial once",
          sl and sum(n for _s, n in sl) == core.n_rows and len({s for s, _n in sl}) == len(sl), sl[:3])
    check("CORE-SPEC: a serials filter keeps exactly that serial's rows, for every serial (count == serial_list)",
          all(core.counts(FilterSpec(lo=0, hi=1e9, serials=[s])) == n for s, n in sl))
    two = sl[:2]
    check("CORE-SPEC: two serials -> the sum of their rows",
          len(two) < 2 or core.counts(FilterSpec(lo=0, hi=1e9, serials=[two[0][0], two[1][0]])) == two[0][1] + two[1][1])
    check("CORE-SPEC: an empty serials list restricts nothing; a serial that does not exist gives no rows; the SQL names the column",
          core.counts(FilterSpec(lo=0, hi=1e9, serials=[])) == core.n_rows and core.counts(FilterSpec(lo=0, hi=1e9, serials=["no-such-serial"])) == 0
          and "serial IN (?" in FilterSpec(lo=0, hi=1, serials=["a"]).to_sql([])[0])

    # ---------------- CORE-ADOPT: the viewer really runs on the core (no second copy) ----------------
    vsrc = (HERE / "padb_viewer.py").read_text(encoding="utf-8")
    import padb_viewer as live
    check("CORE-ADOPT: the viewer's DuckDB engine IS a padb_core.Dataset subclass",
          issubclass(live.DuckDataSet, Dataset), live.DuckDataSet.__mro__)
    check("CORE-ADOPT: the viewer no longer builds WHERE SQL itself (one builder: FilterSpec.to_sql)",
          '"site IN ("' not in vsrc and "IS NULL OR d" not in vsrc, "viewer still builds filter SQL")
    check("CORE-ADOPT: the viewer has no private Group parser / dimension rules (one parser: padb_core)",
          "def _parse_group_dims" not in vsrc and "ser_pat" not in vsrc and "len(vs) < 2" not in vsrc)
    check("CORE-ADOPT: the viewer does not rewrite limit rows (limits are a view: no UPDATE pts)",
          "UPDATE pts" not in vsrc)
    check("CORE-ADOPT: viewer parser == core parser (the empty-value difference from v2.5 is now unified)",
          live._parse_group_dims("Key:  Other: x") == parse_group("Key:  Other: x") == {"Other": "x"})

    # ---------------- CORE-LOCK: one filter file across tools (FilterSpec <-> the HTML lock JSON) ----------------
    from padb_core import lockio
    mctx = {"dims": core.dims, "sites": ["SR", "AMC2"], "temps": ["Room", "45.0 Deg C"],
            "x_min": core.x_min, "x_max": core.x_max}
    aid = core.dims[0]["id"]
    sp = FilterSpec(lo=60, hi=330, sites=["SR"], temps=["Room"], pf="fail", conds={aid: [core.dims[0]["values"][0]]})
    lk = lockio.to_lock(sp, mctx, "t")
    check("CORE-LOCK: to_lock maps conditions by LABEL, sites -> 'Site', temps -> 'Temperature', window -> freq, pf -> passfail",
          lk["dims"] == {core.dims[0]["name"]: [core.dims[0]["values"][0]], "Site": ["SR"], "Temperature": ["Room"]}
          and lk["freq"] == {"lo": 60, "hi": 330} and lk["passfail"] == "failing" and lk["v"] == 1, lk)
    full = FilterSpec(lo=core.x_min, hi=core.x_max, sites=["SR", "AMC2"], temps=["Room", "45.0 Deg C"],
                      conds={aid: list(core.dims[0]["values"])})
    lkf = lockio.to_lock(full, mctx)
    check("CORE-LOCK: a fully-open dimension / full window / pf=all export NOTHING (it must not constrain another view)",
          lkf["dims"] == {} and "freq" not in lkf and lkf["passfail"] == "all", lkf)
    back, applied, skipped = lockio.from_lock(lk, mctx)
    check("CORE-LOCK: round trip to_lock -> from_lock restores the spec",
          back.to_dict() == sp.to_dict() and not skipped, (back.to_dict(), sp.to_dict(), skipped))
    rr = random.Random(77)
    ok = True
    for _ in range(300):
        d0 = core.dims[0]
        s2 = FilterSpec(lo=round(rr.uniform(core.x_min, core.x_max), 2), hi=core.x_max,
                        sites=rr.sample(["SR", "AMC2"], rr.randint(1, 2)), temps=rr.sample(["Room", "45.0 Deg C"], rr.randint(1, 2)),
                        pf=rr.choice(["all", "pass", "fail"]),
                        conds={d0["id"]: rr.sample(d0["values"], rr.randint(1, len(d0["values"])))})
        b2, _a, sk = lockio.from_lock(lockio.to_lock(s2, mctx), mctx)
        # narrowing-equivalence: a fully-open dim is (correctly) not exported, so compare effective selections
        eq = (b2.pf == s2.pf and sorted(b2.sites or mctx["sites"]) == sorted(s2.sites)
              and sorted(b2.temps or mctx["temps"]) == sorted(s2.temps)
              and sorted(b2.conds.get(d0["id"], d0["values"])) == sorted(s2.conds[d0["id"]])
              and abs(b2.lo - max(s2.lo, core.x_min)) < 1e-9 and not sk)
        ok &= eq
    check("CORE-LOCK: 300 random specs survive to_lock -> from_lock (effective selection identical)", ok)
    sp2, ap2, sk2 = lockio.from_lock({"dims": {"Nope": ["x"], "Serial Number": ["a"], core.dims[0]["name"]: ["ZZ"],
                                               "temperature step": ["45.0 Deg C"], "Site": ["SR", "GONE"]},
                                      "freq": {"lo": -5, "hi": 1e9}, "passfail": "passing"}, mctx)
    check("CORE-LOCK: import is BEST-EFFORT -- unknown label / value / serial skipped AND reported, never empties the view",
          {x[0] for x in sk2} == {"Nope", "Serial Number", core.dims[0]["name"]}
          and sp2.temps == ["45.0 Deg C"] and sp2.sites == ["SR"] and sp2.pf == "pass"
          and sp2.lo == core.x_min and sp2.hi == core.x_max and core.dims[0]["id"] not in sp2.conds, (sp2, sk2))
    for label, bad in {"not an object": [1], "dims not an object": {"dims": [1]}}.items():
        try:
            lockio.from_lock(bad, mctx)
            raised = False
        except ValueError:
            raised = True
        check("CORE-LOCK: rejects %s" % label, raised)
    sp3, _a3, sk3 = lockio.from_lock({"passfail": "maybe"}, mctx)
    check("CORE-LOCK: an unknown passfail value is skipped and reported (filter stays 'all')",
          sp3.pf == "all" and [x[0] for x in sk3] == ["passfail"])

    # ---------------- CORE-FILTERS: which conditions are exposed as filters (stage 3b) ----------------
    from padb_core import FilterConfig
    import padb_core.filterconfig as fcmod
    import re as _re
    fds = Dataset(bigq)                                     # synthetic: AlcState, Port + Mode(const), Run(60), Serial, Site, Freq
    reg = {r["name"]: r for r in fds.registry}
    check("CORE-FILTERS: the registry lists EVERY filterable key; the automatic rules mark AlcState + Port",
          {n for n, r in reg.items() if r["auto"]} == {"AlcState", "Port"}
          and set(reg) == {"AlcState", "Port", "Mode", "Run", "Serial Number"}, {n: r["auto"] for n, r in reg.items()})
    check("CORE-FILTERS: each non-automatic key says WHY (single value / serial-like / more than 40 values)",
          reg["Mode"]["reason"] == "single value" and reg["Serial Number"]["reason"] == "serial-like"
          and "60 values" in reg["Run"]["reason"], {n: r["reason"] for n, r in reg.items()})
    check("CORE-FILTERS: Site and the x-axis can NEVER be exposed here (they have dedicated filters)",
          {u["name"] for u in fds.index.unavailable} == {"Site", "Frequency (MHz)"}, fds.index.unavailable)
    from padb_core.conditions import classify_key as _ck
    _few = {"1000", "2000", "3000"}
    check("CORE-FILTERS: a 'Center Frequency' / 'Carrier Frequency' condition is a selectable filter (it is not the x-axis); the x column's own key is not",
          _ck("Center Frequency (MHz)", _few, "frequency") == (True, True, "") and _ck("Carrier Frequency", _few, "frequency offset") == (True, True, "")
          and _ck("Frequency (MHz)", _few, "frequency")[0] is False and _ck("Frequency Offset (Hz)", _few, "frequency offset")[0] is False
          and _ck("Frequency (MHz)", _few, "")[0] is False and _ck("Center Frequency (MHz)", _few, "")[0] is True,
          [_ck("Center Frequency (MHz)", _few, "frequency"), _ck("Frequency (MHz)", _few, "frequency"), _ck("Center Frequency (MHz)", _few, "")])
    from padb_core.conditions import GroupIndex as _GI
    _gs = ["Serial Number: US1  Center Frequency (MHz): %d  Frequency Offset (Hz): %d  Port: RF%d" % (cf, off, pt)
           for cf in (1000, 2000, 3000) for off in (10, 100, 1000, 10000) for pt in (1, 2)]
    _ix = _GI.build(_gs, x_col="Frequency Offset (Hz)")
    _rg = {r["name"]: r for r in _ix.registry}
    check("CORE-FILTERS: on an offset sweep the carrier ('Center Frequency') is in the registry and offered by default; the offset (x) is not",
          "Center Frequency (MHz)" in _rg and _rg["Center Frequency (MHz)"]["auto"] and "Frequency Offset (Hz)" not in _rg
          and any(u["name"] == "Frequency Offset (Hz)" for u in _ix.unavailable), (list(_rg), _ix.unavailable))
    ids0 = {n: r["id"] for n, r in reg.items()}
    check("CORE-FILTERS: ids = the v2.5 ids for the automatic keys (AlcState 0, Port 1), the others follow by name",
          ids0 == {"AlcState": 0, "Port": 1, "Mode": 2, "Run": 3, "Serial Number": 4}, ids0)
    dims_default = [dict(d) for d in fds.dims]

    # config model
    cfg_bad = {"not an object": [1], "unknown field": {"colour": 1}, "show not a list": {"show": "Port"},
               "show twice": {"show": ["Port", "Port"]}, "hide not a list": {"hide": 3},
               "labels not an object": {"labels": []}, "label too long": {"labels": {"Port": "x" * 61}}}
    for label, bad in cfg_bad.items():
        try:
            FilterConfig.from_dict(bad)
            raised = False
        except ValueError:
            raised = True
        check("CORE-FILTERS: the config rejects %s" % label, raised)
    c1 = FilterConfig.from_dict({"show": ["Run", "Port"], "labels": {"Run": "Run #", "Port": "Port"}})
    check("CORE-FILTERS: a label equal to the key is dropped (cosmetic only); JSON round trip",
          c1.to_dict() == {"show": ["Run", "Port"], "labels": {"Run": "Run #"}}
          and FilterConfig.from_dict(c1.to_dict()).to_dict() == c1.to_dict() and FilterConfig().is_default())
    fpath = tmp / "filters.json"
    fcmod.save_file(fpath, c1)
    back, err = fcmod.load_file(fpath)
    (tmp / "badf.json").write_text("{nope")
    check("CORE-FILTERS: file round trip (atomic); a corrupt file -> (default, message); missing -> (default, None)",
          back.to_dict() == c1.to_dict() and err is None and not (tmp / "filters.json.part").exists()
          and fcmod.load_file(tmp / "badf.json")[0].is_default() and bool(fcmod.load_file(tmp / "badf.json")[1])
          and fcmod.load_file(tmp / "nope.json") == (FilterConfig(), None))

    # exposure
    t0 = __import__("time").time()
    unk = fds.set_filters({"show": ["Run", "Port", "Nope"], "labels": {"Run": "Run #"}})
    dt = __import__("time").time() - t0
    names = [d["name"] for d in fds.dims]
    check("CORE-FILTERS: show = exactly these keys in this order (incl. 'expose anyway' Run); unknown names reported",
          names == ["Run", "Port"] and unk == ["Nope"], (names, unk))
    check("CORE-FILTERS: changing the exposure is METADATA ONLY -- instant, rows unchanged (%.3f s)" % dt,
          dt < 0.5 and fds.counts(FilterSpec(lo=0, hi=1e9)) == fds.n_rows)
    check("CORE-FILTERS: a label shows up as 'label' (name and id unchanged); unlabeled dims carry no 'label'",
          fds.dims[0]["label"] == "Run #" and fds.dims[0]["name"] == "Run" and fds.dims[0]["id"] == 3
          and "label" not in fds.dims[1])
    ids_now = {d["name"]: d["id"] for d in fds.dims}
    check("CORE-FILTERS: ids are STABLE across configs (saved selections stay valid)",
          all(ids_now[n] == ids0[n] for n in ids_now))
    runv = big["Group"].str.extract(r"Run: (\d+)")[0]
    rid = fds.dims[0]["id"]
    got = fds.counts(FilterSpec(lo=0, hi=1e9, conds={rid: ["5", "17"]}))
    check("CORE-FILTERS: an 'expose anyway' high-count key filters correctly (== pandas oracle)",
          got == int(runv.isin(["5", "17"]).sum()) > 0, (got, int(runv.isin(["5", "17"]).sum())))
    alc_id = ids0["AlcState"]
    narrowed = FilterSpec(lo=0, hi=1e9, conds={alc_id: ["TRUE"]})
    want_true = int(big["Group"].str.contains("AlcState: TRUE").sum())
    check("CORE-FILTERS: a condition that is NOT exposed is 'all' -- a spec narrowing it constrains NOTHING",
          fds.counts(narrowed) == fds.n_rows, (fds.counts(narrowed), fds.n_rows))
    fds.set_filters({"show": ["AlcState", "Port"]})
    check("CORE-FILTERS: ... and exposing it again makes the SAME spec constrain it (== oracle, nothing lost)",
          fds.counts(narrowed) == want_true < fds.n_rows, (fds.counts(narrowed), want_true))
    fds.set_filters({"hide": ["Port"]})
    check("CORE-FILTERS: hide (automatic mode) removes just that key", [d["name"] for d in fds.dims] == ["AlcState"])
    fds.set_filters({"show": ["Run"]})
    by_run = fds.query(FilterSpec(lo=0, hi=1e9), 4000, ["d3"])
    by_hidden = fds.query(FilterSpec(lo=0, hi=1e9), 4000, ["d%d" % ids0["Mode"]])
    check("CORE-FILTERS: group-by an exposed key splits by it; a hidden key falls back to Site",
          (by_run.get("too_many") or len(by_run["traces"])) == 60 and len(by_hidden["traces"]) == 2,
          (by_run.get("too_many"), len(by_run["traces"]), len(by_hidden["traces"])))
    fds.set_filters({})
    check("CORE-FILTERS: an empty config restores the automatic set exactly (== the v2.5 dimensions)",
          fds.dims == dims_default and fds.index.config.is_default(), (fds.dims, dims_default))
    ad = {r["name"]: r for r in fds.all_dims()}
    check("CORE-FILTERS: all_dims() reports every key with exposed / auto / reason for an editor",
          ad["AlcState"]["exposed"] and ad["AlcState"]["auto"] and not ad["Run"]["exposed"] and not ad["Run"]["auto"]
          and ad["Run"]["n_values"] == 60 and ad["Mode"]["reason"] == "single value", ad)
    fds.set_filters({"show": ["Run"]})
    ctx_h = {"dims": fds.dims, "sites": fds.sites, "temps": fds.temps, "x_min": fds.x_min, "x_max": fds.x_max,
             "hidden": [r["name"] for r in fds.registry if r["name"] not in {d["name"] for d in fds.dims}]}
    _sp, _ap, skp = lockio.from_lock({"dims": {"AlcState": ["TRUE"]}}, ctx_h)
    check("CORE-FILTERS: importing a filter file that names a HIDDEN condition skips it and says so",
          skp and "hidden by this dataset's filter configuration" in skp[0][1], skp)

    # ---------------- CORE-BRAND: the embedded Keysight logo is valid and light ----------------
    import base64
    import io
    import padb_brand
    from PIL import Image
    raw = base64.b64decode(padb_brand.LOGO_PNG_B64)
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
    except Exception:  # noqa: BLE001 -- corrupt artwork must be a clean FAIL, not a crash
        im = Image.new("RGBA", (1, 1))
    check("CORE-BRAND: the embedded logo is a valid RGBA PNG with the declared size and the logo's aspect ratio",
          raw[:8] == b"\x89PNG\r\n\x1a\n" and im.mode == "RGBA" and im.size == (padb_brand.LOGO_WIDTH, padb_brand.LOGO_HEIGHT)
          and 5.0 < padb_brand.LOGO_ASPECT < 5.7, (im.mode, im.size))
    check("CORE-BRAND: it stays light (< 40 KB) so every generated page remains small", len(raw) < 40000, len(raw))
    tag = padb_brand.logo_img(30)
    check("CORE-BRAND: logo_img() gives a self-contained <img> (data URI, alt text, requested height)",
          tag.startswith("<img") and 'alt="Keysight"' in tag and "data:image/png;base64," in tag and "height:30px" in tag
          and "http" not in tag.split("base64,")[0])
    check("CORE-BRAND: the logo has transparency + both brand colours (red mark, dark wordmark), i.e. not a flat placeholder",
          im.getchannel("A").getextrema()[0] == 0 and any(r > 200 and g < 60 for r, g, b, a in im.getdata() if a > 250)
          and any(r < 40 and g < 40 and b < 40 for r, g, b, a in im.getdata() if a > 250))

    # ---------------- CORE-BOUNDARY: analysis must not depend on extraction / scheduling ----------------
    import ast

    EXTRACTION = {"padb_run", "padb_batch", "padb_scheduler", "padb_make_job", "padb_make_v2_job",
                  "padb_convert_site", "padb_config", "padb_sites", "webapp"}
    ANALYSIS = (sorted(str(p.relative_to(HERE)).replace("\\", "/") for p in (HERE / "padb_core").glob("*.py"))
                + ["padb_v2.py", "padb_plots.py", "padb_refstats.py", "padb_pdf_report.py", "padb_compress.py",
                   "padb_bands.py", "padb_limits.py", "padb_loader_adapter.py", "padb_viewer.py",
                   "padb_csv_to_parquet.py", "padb_make_bands.py", "padb_csv_check.py",
                   "padb_names.py", "padb_stats.py", "padb_analyze.py", "make_analysis_bundle.py", "padb_brand.py"])

    def imports_of(src):
        found = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                found.add(node.module.split(".")[0])
        return found

    check("CORE-BOUNDARY teeth: the scanner finds an extraction import (positive control)",
          imports_of("def f():\n    import padb_run\nfrom padb_batch import x") & EXTRACTION == {"padb_run", "padb_batch"})
    coupled = {}
    for rel in ANALYSIS:
        hit = imports_of((HERE / rel).read_text(encoding="utf-8")) & EXTRACTION
        if hit:
            coupled[rel] = sorted(hit)
    # Stage 2b removed the last coupling (padb_v2 -> padb_run): NO exceptions remain.
    check("CORE-BOUNDARY: NO analysis module imports an extraction/scheduling module (stage 2b: zero exceptions)",
          not coupled, coupled)
    check("CORE-BOUNDARY: padb_core is strictly independent of extraction/scheduling (and of the webapp)",
          not any(r.startswith("padb_core/") for r in coupled), coupled)

    print("\nqa_core: PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
