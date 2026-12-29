"""padb_loader_adapter.py -- convert a direct-from-Oracle "padbloader" parquet
(long format: one row per measurement, c_* = conditions, r_* = run attributes)
into PADB-style Type=80 scatter tables + matching *_v2_job.json files, so the
normal padb_v2.py pipeline (all interactive views) can plot them unchanged.

By default each algorithm becomes a PADB-style PARQUET (typed, ~100x smaller than
the CSV, and read directly by padb_v2 through the job's "parquet_path"); --format
csv writes the classic CSV instead.

Usage:
  py padb_loader_adapter.py <file.parquet> --out <results_dir> [--jobs-dir <dir>]
        [--no-publish | --publish-to <path>] [--x-col c_frequency_offset]
        [--algorithm "substring"] [--no-run-datetime] [--format parquet|csv]
        [--force] [--split-results] [--views scatter,boxplot,...] [--list]

  --list   print the algorithms in the file (rows, units, limits, swept x) and exit
  --split-results  one job per RESULT stream; by default an algorithm's results (often in
           different units) share one job with a "Result" filter, the main one pre-selected
  --force  overwrite existing job files (default: keep them, so a hand-tuned
           job -- e.g. an edited "views" -- is never clobbered by a re-run)

Writes <out>/padb/<slug>.parquet|csv per algorithm and
<jobs-dir>/<stem>_<slug>_v2_job.json.  Wide sweeps (more than WIDE_X distinct x
values) get "views": ["scatter","summary"] -- boxplot/stat_summary/reference over
thousands of x values are hours long and hundreds of MB.
ASCII-only output (cp1252 console).
"""
import argparse
import json
import os
import re
import sys

import pandas as pd
import pyarrow.parquet as pq

# Condition columns put into the Group string, in order: (column, label)
# Labels come from the parquet's own label.<col> metadata when present.
_SKIP = {
    "server", "schema", "serial", "device", "device_revision", "family", "suite",
    "step", "centers", "station", "run_id", "run_label", "run_datetime",
    "run_status", "point_seq", "algorithm", "result", "units", "tpt_revision",
    "limit_version", "limit_upper", "limit_nominal", "limit_lower",
    "limit_eff_date", "uncert_upper", "uncert_lower", "cuspec_upper",
    "cuspec_lower", "value", "status",
}
# per-run attributes worth a Group key (low cardinality, useful filters)
_RUN_KEEP = ["r_device_mode", "r_site", "r_process_center", "r_datapoint_set",
             "r_sequencing_mode", "r_test_group", "r_datapack"]

# A per-row identifier (e.g. c_etp_id: ~1 distinct value per 27 rows) in Group makes
# every sweep its own "condition" -> tens of thousands of conditions, unusable
# filters and an impossibly large boxplot.  Skip condition columns above this.
MAX_COND_CARD = 100
# "Frequency (Hz)-EVM Settings": the values are '<guid>:<property>' references to a settings object, not the setting
SETTINGS_REF_RE = re.compile(r"-\s*[^-]*Settings\s*$")
# A sweep with more distinct x values than this is "wide": the per-x views
# (boxplot / stat_summary / reference) are inherently huge, so the job defaults to
# scatter + summary.  (Harmonics, 696 x: boxplot 11 min, 70 MB; EFC, 6860 x: far worse.)
WIDE_X = 300
WIDE_VIEWS = ["scatter", "summary"]

_X_CANDIDATES = ("c_frequency_offset", "c_frequency")
# a frequency sweep stored under a unit-suffixed name (c_frequency_ghz): used only when the standard names are absent
_X_ALT_RE = re.compile(r"^c_frequency_(hz|khz|mhz|ghz)$")
# an offset sweep written the other way round (IF flatness: c_offset_frequency_mhz); chosen only after the plain frequency names
_X_OFFS_RE = re.compile(r"^c_(offset_frequency|frequency_offset)_(hz|khz|mhz|ghz)$")


ORDER_MAX_COLS = 16
STEP_OUTER_MAX = 0.15      # a condition that changes at most this often between consecutive measurements is an OUTER loop
STEP_INNER_MIN = 0.5       # ... and the data has nested sweeps only when something else changes at least this often


def x_cols_of(cols, x_col=None):
    """Every column that may be the swept x: the two standard names, any unit-suffixed frequency column, and the one the
    caller named (whatever it is called)."""
    out = [c for c in _X_CANDIDATES if c in cols] + [c for c in cols if _X_ALT_RE.match(c)] + [c for c in cols if _X_OFFS_RE.match(c)]
    if x_col and x_col in cols and x_col not in out:
        out.append(x_col)
    return out


_TIME_UNITS = {"minutes", "minute", "min", "mins", "hours", "hour", "hr"}     # not seconds: lock time etc. can be a real measurement
_TIME_NAME_RE = re.compile(r"(test|procedure|run|cycle|total)[ _]*time", re.I)


def timing_only(F):
    """A step that stored nothing but how long something took: result 'Duration', or a minutes/hours result
    or a 'TEST TIME' / 'PROCEDURE TIME' name -- in every case with no test limit and no swept x.  Instrument setup / preset /
    prompt steps and the per-procedure clocks are bookkeeping, not measurements (a test plan with 40 such steps made 37 empty
    jobs; SG6311A never plots them).  Skipped by default; naming one (algorithms / algo_filter) still builds it.  A time
    measurement WITH limits (switching speed) or a sweep is never skipped."""
    if F.get("has_lim") or F.get("n_x", 0) > 1:
        return False
    names = set(F["dat_units"])
    if names == {"Duration"}:
        return True
    units = {str(u or "").strip().strip("_").lower() for u in F["dat_units"].values()}
    if units and units <= _TIME_UNITS:
        return True
    return bool(_TIME_NAME_RE.search(str(F.get("algo", "")) + " " + str(F.get("base_algo", ""))) and not F.get("has_lim"))


SETTING_MIN_GROUPS = 3        # at least this many condition combinations seen on >= 2 rows
SETTING_FRACTION = 0.99       # ...and the value is identical on at least this share of them


def setting_like_datums(g):
    """Results of one algorithm that are SETTINGS, not measurements: the value is fully determined by the conditions (every
    unit, every run at the same conditions has exactly the same value), e.g. a 'Receiver Range (dBm)' that is just
    source power + an offset.  A measurement varies from unit to unit.  Only looked for beside sibling results of the same
    algorithm.  Returns {datum: (groups checked, share identical)}.  Name-independent: nothing here reads a label."""
    if "_datum" not in g.columns or g["_datum"].nunique() < 2:
        return {}
    conds = [c for c in g.columns if c.startswith("c_")] + (["step"] if "step" in g.columns else [])
    if not conds:
        return {}
    out = {}
    for d, sub in g.groupby("_datum"):
        grp = sub.groupby(conds, dropna=False)["value"].agg(["nunique", "size"])
        rep = grp[grp["size"] >= 2]
        if len(rep) >= SETTING_MIN_GROUPS and float((rep["nunique"] == 1).mean()) >= SETTING_FRACTION:
            out[str(d)] = (int(len(rep)), float((rep["nunique"] == 1).mean()))
    if len(out) >= g["_datum"].nunique():
        return {}                  # every result would go: then this is not "settings beside a measurement"; convert as before
    return out


def _setting_note(d, info):
    return ("  note: result %s is fixed by the conditions (the same value for every unit at the same conditions, %d combinations) "
            "-- a setting, not a measurement; skipped (name it with --algorithm to keep it)" % (d, info[0]))


def classify_stream(datum, base, units, has_lim, n_x, is_setting):
    """What a listed result stream is: 'measurement', 'timing' (bookkeeping: run time only) or 'setting' (fixed by the
    conditions).  The web app lists non-measurements UNTICKED with the note; ticking one still converts it."""
    F = {"has_lim": has_lim, "n_x": n_x, "dat_units": {datum: units}, "algo": datum, "base_algo": base}
    if timing_only(F):
        return "timing", "bookkeeping: it holds only a run time -- not ticked by default"
    if is_setting:
        return "setting", "a setting fixed by the conditions (same value for every unit) -- not ticked by default"
    return "measurement", ""


def _setting_datums_of(df):
    """Datums that are settings in EVERY algorithm that holds them (and have siblings there): the listing's twin of the
    conversion's per-algorithm check."""
    if "value" not in df.columns or "algorithm" not in df.columns:
        return set()
    valid = df.dropna(subset=["value"])
    seen, flagged = {}, {}
    for _alg, ga in valid.groupby("algorithm"):
        for d in ga["_datum"].unique():
            seen[str(d)] = seen.get(str(d), 0) + 1
        for d in setting_like_datums(ga):
            flagged[d] = flagged.get(d, 0) + 1
    return {d for d, n in flagged.items() if n == seen.get(d, -1)}


X_RANK_MIN = 8        # a swept axis has at least this many distinct values
X_RANK_RATIO = 2.0    # ...and clearly more than the next candidate, or the choice is left to the user


def rank_x(cand):
    """Name-independent ranking of the numeric condition columns as the swept x axis: more distinct values = more
    axis-like (a sweep visits many points, a setting few).  cand = {column: distinct values}.  Returns (winner or None,
    [(column, distinct), ...] best first).  A winner needs >= X_RANK_MIN values and >= X_RANK_RATIO times the runner-up;
    anything closer is ambiguous (a power sweep and a frequency sweep in one test) and is not guessed."""
    ranked = sorted(((c, int(d)) for c, d in (cand or {}).items() if int(d) > 1), key=lambda t: (-t[1], t[0]))
    if not ranked or ranked[0][1] < X_RANK_MIN:
        return None, ranked
    if len(ranked) == 1 or ranked[0][1] >= X_RANK_RATIO * ranked[1][1]:
        return ranked[0][0], ranked
    return None, ranked


def pick_x_name(cols, distinct, x_col=None, cand=None):
    """The swept-x column from the distinct-value counts: explicit, else Frequency Offset if it varies, else Frequency,
    else a unit-suffixed frequency column that varies (c_frequency_ghz), else the clear winner of `rank_x` over every
    numeric condition column (whatever it is called), else the plain name (absent -> no swept x)."""
    if x_col:
        return x_col
    if distinct.get("c_frequency_offset", 0) > 1:
        return "c_frequency_offset"
    if "c_frequency" in cols:
        return "c_frequency"
    for c in cols:
        if _X_ALT_RE.match(c) and distinct.get(c, 0) > 1:
            return c
    for c in cols:
        if _X_OFFS_RE.match(c) and distinct.get(c, 0) > 1:
            return c
    win, _ranked = rank_x(cand)
    return win or "c_frequency"


# The data's own limit (the test limit, TLL), the datasheet spec ("cuspec") and ONE rolled-up uncertainty (M.U. + DEnv + GB as the
# database stores it; spec = limit + uncertainty, checked exactly on real files).  All six are carried into the PADB-style table
# as columns the loader reads (Spec_Hi/Lo, Unc_Hi/Lo), so the views have Spec, Limit and Uncertainty side by side.
LIMIT_SRC = ("limit_upper", "limit_lower")
CARRY_COLS = (("limit_upper", "Upper Limit"), ("limit_lower", "Lower Limit"),
              ("cuspec_upper", "Upper Spec"), ("cuspec_lower", "Lower Spec"),
              ("uncert_upper", "Upper Uncertainty"), ("uncert_lower", "Lower Uncertainty"))

# Views a job can ask for.  The two ENVIRONMENTAL views need data at more than one test
# step (padbloader `step`: Room / Hot / Cold ...); padb_v2 itself never builds them for
# Room-only data, so convert() drops them when the data has a single step.
ALL_VIEWS = ["scatter", "boxplot", "reference", "summary", "stat_summary",
             "distribution", "env_coverage"]
ENV_VIEWS = ["distribution", "env_coverage"]


def _slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")


def _labels(schema):
    md = {k.decode(): v.decode() for k, v in (schema.metadata or {}).items()}
    lab, unit = {}, {}
    for k, v in md.items():
        if k.startswith("label."):
            lab[k[6:]] = v
        elif k.startswith("units."):
            unit[k[6:]] = v.strip()
    return lab, unit


def _fmt(v):
    if isinstance(v, float):
        return ("%.10g" % v)
    return str(v)


def _units_from_label(label):
    """'Carrier Power (dBm)' -> 'dBm' (padbloader leaves `units` null on some results)."""
    m = re.search(r"\(([^()]+)\)\s*$", label or "")
    return m.group(1).strip() if m else ""


def _datum_units(g, datum):
    """Units of one datum: its `units` column, else the '(units)' tail of its label."""
    if "units" in g.columns and g["units"].notna().any():
        return str(g["units"].dropna().iloc[0])
    return _units_from_label(datum)


HZ_AS_MHZ_ABOVE = 1.0e6      # an MHz-labelled x above 1 THz is Hz (no instrument sweeps that high)


def _x_scale_for(xu, xmax_by_datum):
    """{datum: factor} to bring an x column labelled MHz onto MHz. One padbloader algorithm can carry several results
    whose x is stored in different units under one label (harmonics: the dBc result is in MHz, its Carrier / Impurity
    Power dBm results are in Hz). Decided PER RESULT from its largest x, never per row, so a Hz result that dips below
    1e6 (a 9 kHz DAC-band point) still scales with the rest of its sweep. Only an MHz-labelled column is touched."""
    if str(xu or "").strip().lower() != "mhz":
        return {}
    return {d: 1.0e-6 for d, m in (xmax_by_datum or {}).items() if m is not None and m > HZ_AS_MHZ_ABOVE}


def _with_datum(df):
    """One datum = one measurement stream = (algorithm, result).  An algorithm can emit
    several results in DIFFERENT units (e.g. harmonics: the dBc level plus 'Carrier Power
    (dBm)' and 'Impurity Power (dBm)'); plotting them together mixes dBc with dBm.
    The datum name is the result label (falls back to the algorithm name)."""
    df = df.copy()
    res = df["result"] if "result" in df.columns else pd.Series(index=df.index, dtype=object)
    df["_datum"] = res.where(res.notna() & (res.astype(str) != ""), df["algorithm"]).astype(str)
    return df


def _datum_mask(df, names):
    """Rows whose datum is EXACTLY one of `names` (a base-algorithm name must not drag
    in the algorithm's other results -- ticking the dBc datum must not add the dBm ones)."""
    return df["_datum"].isin(set(names))


def _norm_step(v):
    """padbloader `step` -> the PADB-native "Test Step" text the loader understands:
    'Room' / 'NN.N Deg C'.  Returns None for a label that names no temperature (e.g.
    'Hot'): the loader would silently read that as Room, so callers keep the original
    text and report it.  (NB the loader drops a leading minus -- '-40.0 Deg C' loads as
    40C -- a known loader limitation, deliberately not changed here.)"""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "Room"
    t = str(v).strip()
    if not t or re.search(r"\b(room|ambient)\b", t, re.I):
        return "Room"
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:\u00b0|deg)?\s*c\b", t, re.I)
    if m:
        return "%.1f Deg C" % float(m.group(1))
    return None


def _step_summary(steps):
    """(normalised Series, n_effective_temps, unrecognised labels) for a `step` column:
    n counts distinct temperatures AS THE LOADER WILL SEE THEM (unrecognised -> Room)."""
    norm = steps.map(_norm_step)
    bad = sorted({str(x) for x, n in zip(steps, norm) if pd.isna(n)})
    eff = norm.fillna("Room")
    return norm.where(norm.notna(), steps.astype(str)), int(eff.nunique()), bad


def _pick_x(g, x_col=None):
    """The swept-x column: explicit, else Frequency Offset if it varies, else Frequency."""
    if x_col:
        return x_col
    cols = list(g.columns)
    cand = {c: int(g[c].nunique()) for c in cols if c.startswith("c_") and pd.api.types.is_numeric_dtype(g[c])}
    return pick_x_name(cols, {c: int(g[c].nunique()) for c in x_cols_of(cols)}, None, cand)


def _nn_pd(s):
    """Non-null, non-NaN mask of a pandas Series (what pandas' notna / nunique treat as present)."""
    return s.notna()


def _ranges_from_df(g, xcols):
    """{datum: {"x": {col: (min, max)}, "y": ..., "lu": ..., "ll": ...}} -- what padb_plausibility reviews."""
    def mm(sr):
        v = pd.to_numeric(sr, errors="coerce")
        v = v[v.notna() & ~v.isin([float("inf"), float("-inf")])]
        return (float(v.min()), float(v.max())) if len(v) else None
    out = {}
    for d, gd in g.groupby("_datum"):
        out[str(d)] = {"y": mm(gd["value"]),
                       "lu": mm(gd["limit_upper"]) if "limit_upper" in gd.columns else None,
                       "ll": mm(gd["limit_lower"]) if "limit_lower" in gd.columns else None,
                       "x": {c: mm(gd[c]) for c in xcols if c in gd.columns}}
    return out


def _primitives_from_df(g, df_all, x_col):
    """The few whole-group facts conversion needs, read from an in-memory group `g` (rows with a value).  The streaming
    path produces the same dict from DuckDB aggregates (padb_loader_stream), so everything built from it is shared."""
    cols = list(g.columns)
    P = {"base_algo": str(g["algorithm"].iloc[0]), "n_rows": int(len(g)),
         "n_serials": int(g["serial"].nunique()), "device0": str(df_all["device"].iloc[0]), "columns": cols,
         "dat_units": {d: _datum_units(gd, d) for d, gd in g.groupby("_datum")},
         "main": str(g["_datum"].value_counts().index[0])}
    P["units_first"] = (str(g["units"].dropna().iloc[0]) if "units" in g.columns and g["units"].notna().any() else None)
    P["c_stats"] = {c: (int(g[c].notna().sum()), int(g[c].nunique())) for c in cols if c.startswith("c_")}
    P["run_nonnull"] = {c: int(g[c].notna().sum()) for c in _RUN_KEEP if c in cols}
    xs = x_cols_of(cols, x_col)
    P["x_distinct"] = {c: int(g[c].nunique()) for c in xs}
    P["x_cand"] = {c: P["c_stats"][c][1] for c in P["c_stats"]
                   if pd.api.types.is_numeric_dtype(g[c]) and P["c_stats"][c][1] > 1 and not SETTINGS_REF_RE.search(str(c))}
    P["x_max"] = {c: {str(d): float(v) for d, v in pd.to_numeric(g[c], errors="coerce").groupby(g["_datum"]).max().items()
                      if pd.notna(v)} for c in xs}
    P["rng"] = _ranges_from_df(g, set(xs))
    P["steps"] = (list(g["step"].drop_duplicates()) if "step" in cols and g["step"].notna().any() else None)
    P["limit_nonnull"] = {c: int(g[c].notna().sum()) for c, _d in CARRY_COLS if c in cols}
    P["order"] = {c: e["rate"] for c, e in order_evidence(
        g, [c for c in P["c_stats"] if P["c_stats"][c][1] > 1 and not SETTINGS_REF_RE.search(str(c))][:ORDER_MAX_COLS]).items()}
    P["n_devices"] = int(g["device"].nunique()) if "device" in cols else 1
    P["centre_offset"] = _centre_offset_df(g, P["x_cand"])
    return P


def _centre_offset_df(g, cand):
    """The centre-plus-offset structure of the group (padb_first_contact.detect_centre_offset) on an in-memory frame."""
    import numpy as np
    import padb_first_contact as fc
    num = {}

    def col(c):
        if c not in num:
            num[c] = pd.to_numeric(g[c], errors="coerce").to_numpy(dtype=float)
        return num[c]

    def match(t, a, b):
        T, A, B = col(t), col(a), col(b)
        ok = ~(np.isnan(T) | np.isnan(A) | np.isnan(B))
        n = int(ok.sum())
        if not n:
            return 0, 0, 0.0, 0.0, 0.0, 0.0
        T, A, B = T[ok], A[ok], B[ok]
        nm = int((np.abs(T - (A + B)) <= 1e-6 * np.maximum(1.0, np.abs(T))).sum())
        return n, nm, float(A.min()), float(A.max()), float(B.min()), float(B.max())

    def same(a, b):
        A, B = col(a), col(b)
        ok = ~(np.isnan(A) | np.isnan(B))
        return bool(ok.any()) and bool((np.isnan(A) == np.isnan(B)).all()) and bool((A[ok] == B[ok]).all())
    return fc.detect_centre_offset(cand, match, same)


SETUP_FILE = "padbloader_setup.json"


def load_setup(jobs_dir):
    """{algorithm: {x_col, result_default, drop_keys}} -- the user's saved data setup (empty = every default as detected)."""
    try:
        with open(os.path.join(jobs_dir, SETUP_FILE), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_setup(jobs_dir, algo, st):
    """Remember `st` for `algo` (None / {} forgets it, back to the detected defaults). Atomic write."""
    d = load_setup(jobs_dir)
    if st:
        d[str(algo)] = st
    else:
        d.pop(str(algo), None)
    os.makedirs(jobs_dir, exist_ok=True)
    tmp = os.path.join(jobs_dir, SETUP_FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh, indent=2)
    os.replace(tmp, os.path.join(jobs_dir, SETUP_FILE))


def _outer_loop_key(order, keys, xc):
    """The Group label of the OUTER loop condition when the data has nested sweeps (one condition that changes rarely between
    consecutive measurements while another changes at nearly every step), else None. Used only to preselect the condition in the
    page's 'Step by condition' bar; it never changes the data."""
    if not order:
        return None
    lab = {c: l for c, l in keys if c.startswith("c_")}
    outer = sorted((r, c) for c, r in order.items() if c in lab and c != xc and r <= STEP_OUTER_MAX)
    if not outer or not any(r >= STEP_INNER_MIN for r in order.values()):
        return None
    return lab[outer[0][1]]


def _facts_from_primitives(P, algo, combine_results, x_col, lab, unit, log, setup=None):
    """Everything the output builder and the job writer need, from the primitives (shared by both paths)."""
    dat_units = P["dat_units"]
    multi = combine_results and len(dat_units) > 1
    F = {"algo": algo, "base_algo": P["base_algo"], "multi": multi, "dat_units": dat_units,
         "n_rows": P["n_rows"], "n_serials": P["n_serials"], "device0": P["device0"]}
    if multi:
        def _rlabel(d, u=None):
            u = dat_units[d] if u is None else u
            return d if (not u or _units_from_label(d) == u) else "%s (%s)" % (d, u)
        F["rlabel"] = {d: _rlabel(d) for d in dat_units}
        F["runits"] = dict(dat_units)
        main = algo if algo in dat_units else P["main"]
        if algo not in dat_units:
            # a tie in row counts must not pick the main result by accident: the result named in the algorithm
            # ("EVM (dB)" in "... EVM_8CC ...") is the test's own measurement; the others are side readings
            _an = re.sub(r"[^a-z0-9]+", " ", (str(algo) + " " + str(P["base_algo"])).lower()).split()
            _hit = [d for d in dat_units if (re.sub(r"[^a-z0-9]+", " ", d.lower()).split() or [""])[0] in _an]
            if len(_hit) == 1:
                main = _hit[0]
        _sd = (setup or {}).get("result_default")
        if _sd in dat_units:
            main = _sd                             # the user's choice, saved from the Data setup panel
        F["result_default"] = _rlabel(main)
        # The file attaches ONE limit to every result of an algorithm. It is the main result's limit, so it is carried only
        # to results in the same units (an EVM limit in dB must not judge a Channel Power value in dBm).
        def _eff(d):
            return dat_units[d] or _units_from_label(d) or ""
        F["limit_datums"] = [d for d in dat_units if not _eff(main) or not _eff(d) or _eff(d) == _eff(main)]
    units = P["units_first"] if P["units_first"] is not None else _units_from_label(algo)
    F["units"] = "" if multi else units
    xc = pick_x_name(P["columns"], P["x_distinct"], x_col, P.get("x_cand"))
    xc_named = xc                                       # what the name / ranking rules chose, for the first-contact report
    co = None if x_col else P.get("centre_offset")      # an explicit x_col / saved setup always wins over the rule
    F["centre_offset"] = co
    if co and xc != co["offset"]:
        xc = co["offset"]                               # inner loop = x; the centre (outer loop) becomes the step condition
    if xc not in P["columns"]:
        # a test with NO swept x (a sensor reading, a time, a slope): the file has no x column at all. There is nothing to
        # plot against, so the output carries no x column and the job goes to the histogram view (n_x == 0).
        xc = None
    F["xc"] = xc
    if xc is None:
        F["x_header"], F["xu"], F["x_scale"] = None, "", {}
        xlab = xu = None
    else:
        xlab = lab.get(xc, xc)
    if xc is not None:
        xu = unit.get(xc, "")
        if not xu:
            # some files put the unit in the label ("Frequency (GHz)") and leave the units field blank
            m_ = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", xlab)
            if m_:
                xlab, xu = m_.group(1), m_.group(2).strip()
        F["x_header"] = "%s (%s)" % (xlab, xu) if xu else xlab
        F["xu"] = xu
        F["x_scale"] = _x_scale_for(xu, (P.get("x_max") or {}).get(xc))
    if F["x_scale"]:
        log("  note: x column %s is labelled %s but result(s) %s hold Hz values; those are divided by 1e6"
            % (xc, xu, ", ".join(sorted(F["x_scale"]))))
    import padb_plausibility
    F["warnings"] = padb_plausibility.review(P.get("rng") or {}, dat_units, xc, xu, F["x_scale"])
    for w in F["warnings"]:
        log("  WARNING: " + w)
    F["val_header"] = ("%s (%s)" % (algo, F["units"])
                       if F["units"] and _units_from_label(algo) != F["units"] else algo)
    ccols = []
    for c in P["columns"]:
        if not c.startswith("c_") or c == xc or P["c_stats"].get(c, (0, 0))[0] == 0:
            continue
        if co and (c == co["total"] or c in co["redundant"]):
            log("  note: %s left out of Group (%s)" % (c, "centre + offset, derived from the two axes" if c == co["total"]
                                                        else "equal to the centre frequency on every row"))
            continue
        if SETTINGS_REF_RE.search(lab.get(c, c)):
            log("  note: %s dropped from Group (a reference to a settings object, not a setting value)" % c)
            continue
        if c in ((setup or {}).get("drop_keys") or ()):
            log("  note: %s left out of Group (your data setup)" % c)
            continue
        if P["c_stats"][c][1] > MAX_COND_CARD:
            log("  note: %s dropped from Group (%d distinct values > %d)" % (c, P["c_stats"][c][1], MAX_COND_CARD))
            continue
        ccols.append(c)
    rcols = [c for c in _RUN_KEEP if P["run_nonnull"].get(c, 0) > 0]
    F["keys"] = [(c, "%s (%s)" % (lab.get(c, c), unit.get(c, "")) if unit.get(c, "") else lab.get(c, c))
                 for c in ccols + rcols]
    if P["steps"] is not None:
        _norm, F["n_steps"], F["bad_steps"] = _step_summary(pd.Series(P["steps"], dtype=object))
        F["has_step"] = True
    else:
        F["n_steps"], F["bad_steps"], F["has_step"] = 1, [], False
    F["step_default"] = _outer_loop_key(P.get("order"), F["keys"], xc)
    if co:
        _cl = dict(F["keys"]).get(co["centre"])
        if _cl:
            F["step_default"] = _cl                     # the structure says the centre is the outer loop, whatever the order evidence
    F["limit_cols"] = [(src, dst) for src, dst in CARRY_COLS if P["limit_nonnull"].get(src, 0) > 0]
    F["has_lim"] = any(s in LIMIT_SRC for s, _d in F["limit_cols"])           # "has limits" means the TEST limit, not spec / uncertainty
    F["has_unc"] = any(s.startswith("uncert") for s, _d in F["limit_cols"])
    F["n_x"] = int(P["x_distinct"].get(xc, (P.get("x_cand") or {}).get(xc, 0)))
    if xc is not None and not x_col:
        win, ranked = rank_x(P.get("x_cand"))
        std = xc in ("c_frequency_offset", "c_frequency") or _X_ALT_RE.match(xc) or _X_OFFS_RE.match(xc)
        others = [(c, d) for c, d in ranked if c != xc]
        if co:
            log("  note: swept x = %s (%d values) by the centre + offset rule: %s = %s + %s on every row; %s is the outer loop"
                % (xc, F["n_x"], co["total"], co["centre"], co["offset"], co["centre"]))
        elif std and others:
            log("  note: swept x = %s (%d values); other varying columns: %s" % (
                xc, F["n_x"], ", ".join("%s (%d)" % t for t in others[:5])))
        elif not std:
            log("  note: swept x chosen by ranking = %s (%d values; next: %s). Override with x_col if wrong" % (
                xc, F["n_x"], ", ".join("%s (%d)" % t for t in others[:3]) or "none"))
    elif xc is None and not x_col:
        win, ranked = rank_x(P.get("x_cand"))
        if len(ranked) > 1 and ranked[0][1] >= X_RANK_MIN:
            w_ = ("X-AMBIGUOUS: no clear swept x axis; candidates %s -- set x_col to choose one (shown as histogram)"
                  % ", ".join("%s (%d)" % t for t in ranked[:4]))
            F["warnings"].append(w_)
            log("  WARNING: " + w_)
    F["wide"] = F["n_x"] > WIDE_X
    _first_contact_decisions(F, P, xc, xc_named, x_col, setup, lab)
    return F


def _first_contact_decisions(F, P, xc, xc_named, x_col, setup, lab):
    """Record what was decided and how (padb_first_contact); changes nothing."""
    import padb_first_contact as fc
    L = lambda c: lab.get(c, c)
    co = F.get("centre_offset")
    cand = sorted(((c, d) for c, d in (P.get("x_cand") or {}).items() if c != xc), key=lambda t: (-t[1], t[0]))
    alts = ["%s (%d values)" % (L(c), d) for c, d in cand[:5]]
    if xc is None:
        fc.record(F, "Swept x axis", "none (histogram of the values)", fc.HOW_DEFAULT,
                  "no numeric column varies enough to be an axis", alts, flag=bool(alts))
    elif x_col:
        fc.record(F, "Swept x axis", L(xc), fc.HOW_USER, "x_col given%s" % (" (saved data setup)" if (setup or {}).get("x_col") else ""), alts)
    elif co:
        fc.record(F, "Swept x axis", "%s (%d values)" % (L(xc), F["n_x"]), fc.HOW_RULE,
                  "%s = %s + %s on every one of %d rows; the offset runs %g..%g, so it is the inner loop and the centre (%d values) the outer"
                  % (L(co["total"]), L(co["centre"]), L(co["offset"]), co["n"], co["offset_range"][0], co["offset_range"][1], co["n_centre"]),
                  ["%s (%d values; would have been chosen by name)" % (L(xc_named), P["x_distinct"].get(xc_named, 0))]
                  if xc_named != xc else [], flag=xc_named != xc)
    else:
        fc.record(F, "Swept x axis", "%s (%d values)" % (L(xc), F["n_x"]),
                  fc.HOW_DEFAULT if xc in ("c_frequency_offset", "c_frequency") or _X_ALT_RE.match(xc) or _X_OFFS_RE.match(xc) else fc.HOW_GUESS,
                  "chosen by column name, else by how many distinct values it takes", alts,
                  flag=bool(alts) and rank_x(P.get("x_cand"))[0] is None)
    if xc is not None and not x_col:                 # advisory only (padb_pooled_sweep): says so, changes nothing
        import padb_pooled_sweep as _ps
        _pool = _ps.find(P.get("x_cand"), xc, F["n_x"], MAX_COND_CARD)
        if _pool:
            fc.record(F, "Possible pooled sweep", ", ".join("%s (%d values)" % (L(c), d) for c, d in _pool[:3]), fc.HOW_GUESS,
                      _ps.message(_pool, L(xc), F["n_x"], L), ["Pick it as the x axis in Data setup, or set x_col"], flag=True)
    if co:
        fc.record(F, "Outer loop (Step by condition)", L(co["centre"]), fc.HOW_RULE,
                  "the centre of the centre + offset structure", [])
        if co["redundant"]:
            fc.record(F, "Columns equal to an axis", ", ".join(L(c) for c in co["redundant"]), fc.HOW_RULE,
                      "identical to the centre (or offset) on every row; left out of Group", [])
        fc.record(F, "Derived column", L(co["total"]), fc.HOW_RULE, "centre + offset; left out of Group (it would repeat the two axes)", [])
    elif F.get("step_default"):
        fc.record(F, "Outer loop (Step by condition)", F["step_default"], fc.HOW_GUESS,
                  "changes rarely between consecutive measurements while another condition changes at almost every step", [])
    if F.get("multi"):
        fc.record(F, "Main result", F["result_default"], fc.HOW_GUESS,
                  "%d results in the file; the one named in the algorithm, else the most rows" % len(F["dat_units"]),
                  [F["rlabel"][d] for d in F["dat_units"] if F["rlabel"][d] != F["result_default"]],
                  flag=True)
    if F.get("has_lim"):
        fc.record(F, "Limits", "carried from the file (limit columns)", fc.HOW_DEFAULT, "", [])
    else:
        fc.record(F, "Limits", "none in the file", fc.HOW_DEFAULT, "the spec direction is chosen on the page", [])
    nn = (P.get("c_stats") or {}).get(xc, (P["n_rows"], 0))[0] if xc else P["n_rows"]
    if xc and P["n_rows"] > nn:
        fc.record(F, "Rows with no x value", "%d of %d" % (P["n_rows"] - nn, P["n_rows"]), fc.HOW_GUESS,
                  "they stay in the data with no x, so they are not on the plots", [], flag=True)
    if P.get("n_devices", 1) > 1:
        fc.record(F, "Several devices in one test", "%d devices; the job is titled after the first (%s)" % (P["n_devices"], F["device0"]),
                  fc.HOW_GUESS, "one job per algorithm, not per device", [], flag=True)


def _build_output(g, F, use_runtime):
    """The PADB-style table for rows `g` (any subset of one group's valid rows -- every step is per row, the
    whole-group decisions are in the facts F), so a chunk gives exactly the rows the whole group would."""
    g = g.copy()
    multi = F["multi"]
    if multi:
        g["_rlabel"] = g["_datum"].map(F["rlabel"])
        g["_runits"] = g["_datum"].map(F["runits"])
    grp = pd.Series("", index=g.index)
    if multi:
        # the Result dimension first: the views' condition filter selects the result.
        # (Group is split on 2+ spaces; labels have single spaces only)
        grp = "Result: " + g["_rlabel"].str.replace(r"\s{2,}", " ", regex=True) + "  "
    for c, l in F["keys"]:
        col = g[c]
        txt = col.map(lambda v: "" if pd.isna(v) else _fmt(v))
        # Group is split on 2+ spaces; values with 2+ spaces would corrupt it
        txt = txt.str.replace(r"\s{2,}", " ", regex=True)
        part = (l + ": " + txt)
        part[txt == ""] = ""
        grp = grp + part + "  "
    # run_status is the run's verdict; some files carry it empty and give the per-point verdict in `status` instead. A missing
    # value must NOT propagate (a pandas string column keeps NA through the concatenation and blanked the whole Group, which
    # dropped the Result dimension and pooled results in different units on one axis).
    rs = g["run_status"]
    if "status" in g.columns:
        rs = rs.where(rs.notna(), g["status"])
    grp = grp + "Test Event Status: " + rs.fillna("").astype(str)
    if use_runtime:
        grp = grp + "  Test Run Datetime: " + g["run_datetime"].dt.strftime("%Y-%m-%d %H:%M:%S")
    grp = grp.str.replace(r"\s{3,}", "  ", regex=True)
    units, algo, base_algo = F["units"], F["algo"], F["base_algo"]
    cols_ = {
        "Analysis Type": "ScatterPlot",
        "Model(s)": g["device"],
        "Algorithm -> Result": (base_algo + "-->" + g["_rlabel"]) if multi else
                               (base_algo + "-->" + g["result"].fillna(algo) + (" (%s)" % units if units else "")),
        "Units": g["_runits"] if multi else units,
        "Group": grp,
    }
    if F["xc"] is not None:                      # no swept x -> no x column (histogram test)
        cols_[F["x_header"]] = (g[F["xc"]] * g["_datum"].map(lambda d: F["x_scale"].get(d, 1.0))
                                if F.get("x_scale") else g[F["xc"]])
    cols_[F["val_header"]] = g["value"]
    cols_["Serial Number"] = g["serial"]
    o = pd.DataFrame(cols_)
    if F["has_step"]:
        # the PADB "Test Step" column: the loader turns it into Temperature, which is
        # what makes a multi-step (hot/cold) file offer the environmental views
        o["Test Step"] = _step_summary(g["step"])[0]
    keep = None
    if multi and F.get("limit_datums") is not None and len(F["limit_datums"]) < len(F["dat_units"]):
        keep = g["_datum"].isin(F["limit_datums"]).to_numpy()
    for src, dst in F["limit_cols"]:
        o[dst] = g[src] if keep is None else g[src].where(keep)
    return o


def _range_tag(xr):
    """File / job name suffix for an x-range slice: _x<lo>_<hi>."""
    return "_x%s_%s" % (_slug(_fmt(float(xr[0]))), _slug(_fmt(float(xr[1]))))


def _facts_apply_range(F, g, xr):
    """Counts of a band (rows of one group inside the x-range); the column decisions stay those of the WHOLE group,
    so every band of one dataset has the same columns and filters."""
    F = dict(F)
    F["n_rows"] = int(len(g))
    F["n_serials"] = int(g["serial"].nunique())
    F["n_x"] = int(g[F["xc"]].nunique()) if F["xc"] is not None else 0
    F["wide"] = F["n_x"] > WIDE_X
    F["has_lim"] = any(bool(g[s].notna().any()) for s, _d in F["limit_cols"] if s in LIMIT_SRC)
    F["x_range"] = [float(xr[0]), float(xr[1])]
    return F


def _run_dates(run_from, run_to):
    """Validate a run-date window -> ('YYYY-MM-DD' or None, 'YYYY-MM-DD' or None).  Both ends are whole days, inclusive (a run at 23:59
    on `run_to` is in).  Empty / None / 'all' = no bound, so no window at all means every run (the unchanged behaviour)."""
    out = []
    for v in (run_from, run_to):
        if v is None or str(v).strip() == "" or str(v).strip().lower() == "all":
            out.append(None)
            continue
        try:
            out.append(pd.Timestamp(str(v).strip()).strftime("%Y-%m-%d"))
        except (ValueError, TypeError):
            raise ValueError("run date %r is not a date (use YYYY-MM-DD)" % (v,)) from None
    if out[0] and out[1] and out[0] > out[1]:
        raise ValueError("run dates: From (%s) is after To (%s)" % (out[0], out[1]))
    return out[0], out[1]


def _run_bounds(sl):
    """-> (lo, hi_exclusive) as 'YYYY-MM-DD HH:MM:SS' strings or None, for a normalised slice."""
    sl = sl or {}
    lo = (sl["run_from"] + " 00:00:00") if sl.get("run_from") else None
    hi = ((pd.Timestamp(sl["run_to"]) + pd.Timedelta(days=1)).strftime("%Y-%m-%d") + " 00:00:00") if sl.get("run_to") else None
    return lo, hi


def run_window_text(sl):
    """'2026-07-01..2026-12-17' style text for a normalised slice (open ends shown as '...'), or None."""
    sl = sl or {}
    if not (sl.get("run_from") or sl.get("run_to")):
        return None
    return "%s..%s" % (sl.get("run_from") or "", sl.get("run_to") or "")


def run_date_range(parquet):
    """{'min': 'YYYY-MM-DD', 'max': 'YYYY-MM-DD'} of the file's run dates, or None (no run date column, or none filled in).
    Reads that one column only; shown beside the run-dates window so the person sees what the file holds."""
    try:
        pf = pq.ParquetFile(parquet)
        if "run_datetime" not in pf.schema_arrow.names:
            return None
        s = pd.to_datetime(pf.read(columns=["run_datetime"]).to_pandas()["run_datetime"], errors="coerce").dropna()
        if s.empty:
            return None
        return {"min": s.min().strftime("%Y-%m-%d"), "max": s.max().strftime("%Y-%m-%d")}
    except Exception:  # noqa: BLE001 -- advisory only
        return None


def _slice_names(sl):
    """Normalise a slice request. -> {'servers': [...]|None, 'serials': [...]|int|None, 'steps': [...]|None,
    'x_range': [lo, hi]|None} or None.  `x_range` is on each algorithm's OWN swept x column (frequency offset, amplitude,
    Vgg ... -- never assumed to be frequency), in the units stored in the file, ends inclusive."""
    if not sl:
        return None
    out = {}
    xr = sl.get("x_range")
    if xr not in (None, [], ()):
        if len(xr) != 2 or float(xr[0]) > float(xr[1]):
            raise ValueError("x_range must be [lo, hi] with lo <= hi")
        out["x_range"] = [float(xr[0]), float(xr[1])]
    rf, rt = _run_dates(sl.get("run_from"), sl.get("run_to"))
    if rf:
        out["run_from"] = rf
    if rt:
        out["run_to"] = rt
    for k in ("algorithms", "servers", "serials", "steps"):
        v = sl.get(k)
        if v in (None, [], ""):
            continue
        if k == "serials" and isinstance(v, int):
            out[k] = int(v)
        else:
            out[k] = [str(x) for x in (v if isinstance(v, (list, tuple)) else [v])]
    return out or None


def _slice_df(df, sl, serial_list=None):
    """Apply a slice to an in-memory frame (the streaming path applies the same rules in SQL)."""
    sl = _slice_names(sl)
    if not sl:
        return df
    m = pd.Series(True, index=df.index)
    if sl.get("algorithms"):                    # EXACT algorithm names (algo_filter is a substring and would over-match)
        m &= df["algorithm"].astype(str).isin(set(sl["algorithms"]))
    if sl.get("servers"):
        low = [s.lower() for s in sl["servers"]]
        m &= df["server"].astype(str).str.lower().map(lambda v: any(s in v for s in low))
    if sl.get("serials") is not None:
        wanted = serial_list if serial_list is not None else (
            sorted(df["serial"].dropna().astype(str).unique())[:sl["serials"]] if isinstance(sl["serials"], int) else sl["serials"])
        m &= df["serial"].astype(str).isin(set(wanted))
    if sl.get("steps"):
        want = set(sl["steps"])
        norm = df["step"].map(lambda v: _norm_step(v) or str(v))
        m &= norm.isin(want)
    lo, hi = _run_bounds(sl)
    if (lo or hi) and "run_datetime" in df.columns:    # a file with no run date column cannot be date-filtered (convert() says so)
        rd = pd.to_datetime(df["run_datetime"], errors="coerce")
        if lo:
            m &= rd >= pd.Timestamp(lo)
        if hi:
            m &= rd < pd.Timestamp(hi)                 # a row with no run date is outside any window
    return df[m]


def list_algorithms(parquet, x_col=None, engine="auto"):
    """Summarise the algorithms in a padbloader parquet.  Returns a list of dicts
    {algorithm, rows, units, has_limits, x_col, n_x, wide}.  engine 'pandas' reads a handful of columns
    into memory; 'duckdb' aggregates out of core (any size); 'auto' picks by the memory the pandas read needs."""
    pf = pq.ParquetFile(parquet)
    names = set(pf.schema_arrow.names)
    if "algorithm" not in names:
        raise ValueError("not a padbloader parquet (no 'algorithm' column)")
    if engine == "auto":
        import padb_sizeguard
        fp = padb_sizeguard.footprint(parquet)
        engine = "duckdb" if (fp["rows"] > 2_000_000 or not padb_sizeguard.assess(parquet, "convert")["ok"]) else "pandas"
    if engine == "duckdb":
        import padb_loader_stream
        return padb_loader_stream.list_algorithms_duckdb(parquet, x_col)
    want = [c for c in ("algorithm", "result", "value", "units", "limit_upper", "limit_lower",
                        "c_frequency", "c_frequency_offset", "step") if c in names] + [c for c in names if _X_ALT_RE.match(c) or _X_OFFS_RE.match(c)]
    lab_, _u = _labels(pf.schema_arrow)
    want += [c for c in pf.schema_arrow.names if c.startswith("c_") and not SETTINGS_REF_RE.search(lab_.get(c, c))]
    want = list(dict.fromkeys(want))
    df = _with_datum(pf.read(columns=want).to_pandas())
    setting = _setting_datums_of(df)
    out = []
    for algo, g in df.groupby("_datum", sort=True):
        g = g.dropna(subset=["value"]) if "value" in g.columns else g
        if g.empty:
            continue
        xc = _pick_x(g, x_col)
        n_x = int(g[xc].nunique()) if xc in g.columns else 0
        units = _datum_units(g, algo)
        has_lim = any(c in g.columns and g[c].notna().any() for c in ("limit_upper", "limit_lower"))
        n_steps = _step_summary(g["step"])[1] if "step" in g.columns else 1
        kind, note = classify_stream(str(algo), str(g["algorithm"].iloc[0]), units, bool(has_lim), n_x, str(algo) in setting)
        out.append({"algorithm": str(algo), "base": str(g["algorithm"].iloc[0]),
                    "n_steps": max(n_steps, 1),
                    "rows": int(len(g)), "units": units,
                    "has_limits": bool(has_lim), "x_col": xc, "n_x": n_x,
                    "wide": n_x > WIDE_X, "kind": kind, "note": note})
    return out


def _write_job(F, algo, slug, jp, stem, lab, publish_to, views, fmt, data_path, n_out_rows, log):
    """Write the v2 job file for one converted group and return its result dict (shared by both paths)."""
    device = F["device0"]
    wide, n_steps, bad_steps = F["wide"], F["n_steps"], F["bad_steps"]
    job = {
        "description": "%s %s (padbloader parquet)" % (device, algo),
        "title_prefix": "%s %s" % (device, algo),
        "y_label": F["val_header"],
        ("parquet_path" if fmt == "parquet" else "csv_path"): os.path.abspath(data_path),
        "results_dir": "%s_%s_v2_results" % (stem, slug),
        "index_title": "%s %s" % (device, stem),
        "spec_direction": "auto",
    }
    if F["xc"] is not None:
        job.update({"x_col": F["x_header"], "x_label": F["x_header"], "x_unit": F["xu"]})
    if F.get("warnings"):
        job["_adapter_warnings"] = list(F["warnings"])          # comment key (a leading _ is ignored by the schema)
        note_warn = "  [%d plausibility warning(s): see _adapter_warnings in the job]" % len(F["warnings"])
    else:
        note_warn = ""
    if F.get("has_unc"):
        # the stored limit already has the (rolled-up, M.U.+DEnv+GB) uncertainty taken off: the Statistical Summary must not
        # subtract M.U. / DEnv again.  "unknown" = apply none of its own; the live "Limit already includes" control can change it.
        job["uncertainty_includes"] = "unknown"
    note_extra = note_warn
    if bad_steps:
        note_extra += ("  [WARNING: test step(s) %s name no temperature; the loader reads them "
                       "as Room]" % ", ".join(bad_steps))
    if F["n_x"] <= 1:
        # a test with no swept x (one value per unit: a voltage, a resistance, a pass/fail, a time): every x-based view
        # would fail ("no plottable data"), the value distribution is what there is to look at
        job["views"] = ["histogram"]
        note_extra += "  [no swept x -> histogram view]"
    elif views is not None:
        vv = [v for v in views if n_steps > 1 or v not in ENV_VIEWS]
        if len(vv) != len(views):
            note_extra += "  [environmental views dropped: data has a single test temperature]"
        job["views"] = vv
    elif wide:
        job["views"] = list(WIDE_VIEWS)
    if F.get("x_range"):
        job["description"] += " [x %s..%s]" % (_fmt(F["x_range"][0]), _fmt(F["x_range"][1]))
        job["index_title"] += " [x %s..%s]" % (_fmt(F["x_range"][0]), _fmt(F["x_range"][1]))
    rw = F.get("run_window")
    if rw:
        _t = " [runs %s]" % run_window_text(rw)
        job["description"] += _t
        job["index_title"] += _t
    if F.get("_src"):
        job["padbloader_source"] = {"path": F["_src"], "algorithm": algo}   # the Data setup panel regenerates from here
        if rw:
            job["padbloader_source"].update({k: rw[k] for k in ("run_from", "run_to") if rw.get(k)})   # so a Data setup regenerate keeps the window
    if F["multi"]:
        job["result_default"] = F["result_default"]
        job["description"] += " -- %d results (pick with the Result filter)" % len(F["dat_units"])
    if job.get("views") != ["histogram"] and F["xc"] is not None:
        job["step_by_condition"] = True                   # a bar to step through the values of one condition (Center Frequency ...)
        if F.get("step_default"):
            job["step_default"] = F["step_default"]        # the outer loop of a nested sweep: the condition the bar starts on
        # every sweep gets the parquet copy beside its report, so the index offers "Open in viewer" (band editor, custom plots)
        job["export_parquet"] = True
    if publish_to is not None:
        # "{algo}" in publish_to expands to this algorithm's slug, so several
        # algorithms from one parquet never publish into the same folder
        job["publish_to"] = publish_to.replace("{algo}", slug)
    with open(jp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(job, fh, indent=2)
    import padb_first_contact
    padb_first_contact.write(F, algo, jp, job.get("views"))      # a sidecar beside the job; never touches the job or the pages
    return {"algorithm": algo, "status": "ok", "rows": n_out_rows,
            "serials": F["n_serials"], "limits": F["has_lim"],
            "data_path": data_path, "job_path": jp, "wide": wide,
            "note": (("wide sweep (%d x values) -> views %s" % (F["n_x"], WIDE_VIEWS))
                     if wide and views is None else "") + note_extra}


def order_evidence(g, cols):
    """{column: (rate, tag)} -- how often each condition column changes from one measurement to the next, in the order the
    points were taken (run_id, point_seq). The innermost loop changes at almost every step, an outer loop rarely. A HINT for the
    person choosing the swept x (it cannot decide: a repeat index such as a carrier number is also the innermost loop); {} when
    the file carries no acquisition order."""
    if "run_id" not in g.columns or "point_seq" not in g.columns or g.empty:
        return {}
    d = g["_datum"].value_counts().index[0]            # one result stream, so interleaved results do not blur the order
    h = g[g["_datum"] == d].sort_values(["run_id", "point_seq"], kind="stable")
    same_run = (h["run_id"].to_numpy()[1:] == h["run_id"].to_numpy()[:-1])
    n = int(same_run.sum())
    out = {}
    if n < 3:
        return out
    for c in cols:
        v = h[c]
        diff = (v.to_numpy()[1:] != v.to_numpy()[:-1]) & ~(v.isna().to_numpy()[1:] & v.isna().to_numpy()[:-1])
        r = float((diff & same_run).sum()) / n
        tag = ("changes at almost every step (innermost loop)" if r >= 0.9 else
               "changes rarely (outer loop)" if r <= 0.15 else "changes every few steps (middle loop)")
        out[c] = {"rate": round(r, 3), "tag": tag}
    return out


def setup_options(parquet, algorithm, jobs_dir):
    """What the Data setup panel offers for one algorithm of a padbloader parquet: its results (units, rows, which one is the
    main/default), the candidate swept x columns (distinct values, which one is used) and the conditions (distinct values,
    whether each is in the Group) -- each with the detected default and the user's saved choice. Reads only that algorithm."""
    import padb_sizeguard
    if not padb_sizeguard.assess(parquet, "convert")["ok"]:
        raise ValueError("this file is too large for the interactive setup; use the command line (--x-col, --algorithm)")
    pf = pq.ParquetFile(parquet)
    lab, unit = _labels(pf.schema_arrow)
    df = pq.read_table(parquet, filters=[("algorithm", "=", algorithm)]).to_pandas()
    if df.empty:
        raise ValueError("no rows for %s" % algorithm)
    df = _with_datum(df)
    g = df.dropna(subset=["value"]).copy()
    saved = load_setup(jobs_dir).get(algorithm) or {}
    P = _primitives_from_df(g, df, None)
    log = lambda *_a, **_k: None
    F0 = _facts_from_primitives(P, algorithm, True, None, lab, unit, log, None)       # the detected defaults
    Fs = _facts_from_primitives(P, algorithm, True, saved.get("x_col"), lab, unit, log, saved)
    counts = g["_datum"].value_counts().to_dict()
    results = []
    for d, u in P["dat_units"].items():
        lbl = (F0.get("rlabel") or {}).get(d, d)
        results.append({"name": d, "label": lbl, "units": u, "rows": int(counts.get(d, 0)),
                        "detected_default": F0.get("result_default") == lbl, "default": Fs.get("result_default") == lbl})
    xs = []
    xcols = sorted((P.get("x_cand") or {}).items(), key=lambda t: -t[1])
    ev = order_evidence(g, [c for c, _n in xcols if c in g.columns] + [c for c in P["columns"] if c.startswith("c_")])
    for c, n in xcols:
        xs.append({"col": c, "label": lab.get(c, c), "distinct": int(n),
                   "detected": F0["xc"] == c, "used": Fs["xc"] == c, "order": ev.get(c)})
    conds = []
    for c in P["columns"]:
        if not c.startswith("c_") or P["c_stats"].get(c, (0, 0))[0] == 0 or c == F0["xc"]:
            continue
        if SETTINGS_REF_RE.search(lab.get(c, c)):
            continue
        n = P["c_stats"][c][1]
        conds.append({"col": c, "label": lab.get(c, c), "distinct": int(n), "too_many": n > MAX_COND_CARD,
                      "in_group": any(k[0] == c for k in Fs["keys"]), "detected_in_group": any(k[0] == c for k in F0["keys"]),
                      "order": ev.get(c)})
    import padb_pooled_sweep as _ps
    _pool = _ps.find(P.get("x_cand"), F0["xc"], F0.get("n_x"), MAX_COND_CARD) if F0["xc"] is not None else []
    for _c in conds:
        _c["possible_sweep"] = any(_c["col"] == k for k, _d in _pool)
    _out = {"algorithm": algorithm, "results": results, "x": xs, "no_x_detected": F0["xc"] is None,
            "conditions": conds, "saved": saved, "device": F0["device0"]}
    if _pool:                                          # additive: absent for every test with no such column
        _out["pooled_sweep"] = _ps.message(_pool, lab.get(F0["xc"], F0["xc"]), F0.get("n_x"), lambda c: lab.get(c, c))
    return _out


def apply_setup(jobs_dir, parquet, algorithm, st, out_dir, publish_to=None, views=None, log=print, run_from=None, run_to=None):
    """Save `st` ({x_col, result_default, drop_keys}; empty = forget) for the algorithm and regenerate ITS job with it. Only
    that algorithm is converted (exact name), so no sibling job or result folder is touched."""
    clean = {}
    if st:
        if st.get("x_col"):
            clean["x_col"] = str(st["x_col"])
        if st.get("result_default"):
            clean["result_default"] = str(st["result_default"])
        if st.get("drop_keys"):
            clean["drop_keys"] = sorted(str(k) for k in st["drop_keys"])
    save_setup(jobs_dir, algorithm, clean)
    return convert(parquet, out_dir, jobs_dir, publish_to=publish_to, views=views, force=True, log=log,
                   slice_={"algorithms": [algorithm], "run_from": run_from, "run_to": run_to})


def detect_sites(parquet):
    """The distinct sites a padbloader file carries (its `r_site` run attribute, the value the pages show as `Site:`), sorted.
    [] when the column is absent or the file cannot be read -- never raises (it only offers a choice)."""
    try:
        import duckdb
        con = duckdb.connect()
        try:
            cols = [r[0] for r in con.execute("describe select * from read_parquet(?)", [str(parquet)]).fetchall()]
            if "r_site" not in cols:
                return []
            # the pages' Site check keys on a Group key named exactly "Site"; the key is the file's own label for r_site
            # (padbloader labels it "Site"). Any other label would make primary_site match nothing, so do not offer it.
            import pyarrow.parquet as _pq
            md = _pq.read_schema(str(parquet)).metadata or {}
            if (md.get(b"label.r_site") or b"").decode("utf-8", "replace").strip() != "Site":
                return []
            rows = con.execute("select distinct r_site from read_parquet(?) where r_site is not null", [str(parquet)]).fetchall()
        finally:
            con.close()
        return sorted({str(r[0]).strip() for r in rows if str(r[0]).strip()})
    except Exception:  # noqa: BLE001 -- advice only
        return []


def set_primary_site(parquet, made, site):
    """Opt-in cross-site compare for a file that already carries several sites in one dataset: write `primary_site` (the reference
    population of the Site Population Check) into the job files just made. Needs >= 2 sites in the file and `site` among them
    (ValueError otherwise, nothing written). A job file that was kept (status 'exists') is NOT edited. Returns the job paths changed.
    No data is merged or rebuilt: the Site dimension is already in every row's Group."""
    sites = detect_sites(parquet)
    if len(sites) < 2:
        raise ValueError("this file carries %d site(s); a cross-site compare needs at least 2" % len(sites))
    if site not in sites:
        raise ValueError("primary site %r is not in this file (sites: %s)" % (site, ", ".join(sites)))
    changed = []
    for r in made:
        if r.get("status") == "exists" or not os.path.exists(r["job_path"]):
            continue
        with open(r["job_path"], encoding="utf-8") as fh:
            job = json.load(fh)
        job["primary_site"] = site
        tmp = r["job_path"] + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(job, fh, indent=2)
        os.replace(tmp, r["job_path"])
        changed.append(r["job_path"])
    return changed


def convert(parquet, out_dir, jobs_dir, x_col=None, algo_filter=None,
            publish_to=None, use_runtime=True, algorithms=None, fmt="parquet",
            force=False, log=print, combine_results=True, views=None, stream="auto", slice_=None):
    """Convert a padbloader parquet.  `algorithms` = exact datum (result) names to
    convert (None = all, narrowed by the `algo_filter` substring if given).

    combine_results=True (default): ONE job per algorithm; its results (possibly in
    different units, e.g. the dBc level plus 'Carrier Power (dBm)') share one dataset
    with a leading "Result: <label (units)>" Group key, so the views' normal condition
    filter selects the result, and the job's "result_default" pre-selects the main one
    (so units are never mixed on one axis until the user ticks another).
    combine_results=False: one job per result stream (the datum).

    views: explicit list of views to build (any of ALL_VIEWS) written to each job's
    "views"; the environmental views are dropped for a job whose data has a single test
    step.  None = the default (a wide sweep gets scatter+summary, others let padb_v2
    auto-select).

    stream: 'auto' (default) converts in memory when the file fits and STREAMS it (a slice of rows at a time, with
    the whole-group decisions computed first by DuckDB) when it would not; 'always' / 'off' force one or the other.
    Both paths share the same per-row builder, so the output is the same either way (qa/qa_bigdata proves it).
    slice_: {'algorithms': [...exact...], 'servers': [...], 'serials': [...] | N, 'steps': [...], 'x_range': [lo, hi]} -- convert only that part
    of the data (x_range is on each algorithm's own swept x, in the stored units).

    Returns a list of dicts, one per job: {algorithm, status, rows, serials, limits,
    data_path, job_path, wide, note}; status is 'ok' or 'exists' (job file already
    present and force is False -- left untouched)."""
    if fmt not in ("parquet", "csv"):
        raise ValueError("fmt must be 'parquet' or 'csv'")
    if stream not in ("auto", "always", "off"):
        raise ValueError("stream must be 'auto', 'always' or 'off'")
    if views is not None:
        bad = [v for v in views if v not in ALL_VIEWS]
        if bad or not views:
            raise ValueError("views must be a non-empty list of %s (got %s)" % (ALL_VIEWS, views))
    use_stream = stream == "always"
    if stream == "auto":
        import padb_sizeguard
        a = padb_sizeguard.assess(parquet, "convert")
        use_stream = not a["ok"] or a["level"] == "warn"
        if use_stream:
            log("  note: %s -- converting by streaming, a slice of rows at a time" % a["message"].split(" -- ")[0])
    if use_stream:
        import padb_loader_stream
        return padb_loader_stream.convert_stream(parquet, out_dir, jobs_dir, x_col, algo_filter, publish_to,
                                                 use_runtime, algorithms, fmt, force, log, combine_results, views, slice_)
    if stream == "off":
        import padb_sizeguard
        padb_sizeguard.require(parquet, "convert")        # the user forced the in-memory path: still refuse if it cannot fit
    pf = pq.ParquetFile(parquet)
    lab, unit = _labels(pf.schema_arrow)
    log("  reading %s (%s rows) into memory ..." % (os.path.basename(parquet), format(pf.metadata.num_rows, ",")))
    df = _with_datum(pf.read().to_pandas())
    if algorithms:
        df = df[_datum_mask(df, algorithms)]
    if algo_filter:
        df = df[df["_datum"].str.contains(algo_filter, case=False, regex=False)
                | df["algorithm"].str.contains(algo_filter, case=False, regex=False)]
    if slice_:
        _sn = _slice_names(slice_) or {}
        if (_sn.get("run_from") or _sn.get("run_to")) and "run_datetime" not in df.columns:
            log("  note: this file has no run date column, so the run-date window was not applied")
        _n0 = len(df)
        df = _slice_df(df, slice_)
        if _sn.get("run_from") or _sn.get("run_to"):
            log("  run dates %s: %s of %s rows kept" % (run_window_text(_sn), format(len(df), ","), format(_n0, ",")))
    if df.empty:
        raise ValueError("no rows after filtering" + (" (no run falls in %s)" % run_window_text(_slice_names(slice_)) if slice_ and run_window_text(_slice_names(slice_)) else ""))
    xr = (_slice_names(slice_) or {}).get("x_range")
    stem = _slug(os.path.splitext(os.path.basename(parquet))[0])
    data_dir = os.path.join(out_dir, "padb")
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(jobs_dir, exist_ok=True)
    made = []
    _setup_all = load_setup(jobs_dir)
    _groups = list(df.groupby("algorithm" if combine_results else "_datum", sort=True))
    for _gi, (algo, g) in enumerate(_groups, 1):
        g = g.dropna(subset=["value"]).copy()
        if g.empty:
            continue
        if combine_results and not algorithms:
            _sl = setting_like_datums(g)
            for _d, _i in _sl.items():
                log(_setting_note(_d, _i))
            if _sl:
                g = g[~g["_datum"].isin(set(_sl))].copy()
                if g.empty:
                    continue
        log("  [%d/%d] building %s (%s rows) ..." % (_gi, len(_groups), algo, format(len(g), ",")))
        slug = _slug(algo) + (_range_tag(xr) if xr else "")
        jp = os.path.join(jobs_dir, "%s_%s_v2_job.json" % (stem, slug))
        if os.path.exists(jp) and not force:
            made.append({"algorithm": algo, "status": "exists", "rows": len(g),
                         "serials": int(g["serial"].nunique()), "limits": None,
                         "data_path": None, "job_path": jp, "wide": None,
                         "note": "job file exists (use force/--force to overwrite)"})
            continue
        _st = _setup_all.get(str(algo)) or None
        _xe = x_col or (_st or {}).get("x_col")
        P = _primitives_from_df(g, df, _xe)
        F = _facts_from_primitives(P, str(algo), combine_results, _xe, lab, unit, log, _st)
        F["_src"] = os.path.abspath(parquet)
        F["run_window"] = _slice_names(slice_ and {k: slice_.get(k) for k in ("run_from", "run_to")})
        if timing_only(F) and not algorithms and not algo_filter:
            log("  skipped %s: it holds only its own run time (Duration), not a measurement" % algo)
            continue
        if xr and F["xc"] is not None:
            g = g[(g[F["xc"]] >= xr[0]) & (g[F["xc"]] <= xr[1])]
            if g.empty:
                continue                       # this algorithm has nothing in the band
            F = _facts_apply_range(F, g, xr)
        o = _build_output(g, F, use_runtime)
        ext = "parquet" if fmt == "parquet" else "csv"
        data_path = os.path.join(data_dir, "%s_%s.%s" % (stem, slug, ext))
        if fmt == "parquet":
            o.to_parquet(data_path, compression="zstd", compression_level=9, index=False)
        else:
            o.to_csv(data_path, index=False, quoting=1)
        made.append(_write_job(F, str(algo), slug, jp, stem, lab, publish_to, views, fmt, data_path, len(o), log))
    return made


# ---------------------------------------------------------------------------
# padb-tools' OWN parquet (the sidecar written for large datasets, or by
# padb_csv_to_parquet.py): the same columns as a PADB Type=80 scatter CSV.  It needs no
# conversion -- a job just points at it ("parquet_path", used in place).
# ---------------------------------------------------------------------------
def sniff_parquet(path):
    """'padbloader' (long format: algorithm + value columns), 'padb' (PADB scatter-CSV
    columns: a Group column and a Frequency / X value column), or None."""
    names = pq.ParquetFile(path).schema_arrow.names
    low = [n.lower() for n in names]
    if "algorithm" in names and "value" in names:
        return "padbloader"
    if "group" in low and any(("frequency" in n or "x value" in n) for n in low):
        return "padb"
    return None


def _padb_cols(names, x_col=None):
    """Column roles in a PADB scatter table, by the same keyword rules the loader uses."""
    low = {n.lower(): n for n in names}
    freq = x_col if x_col in names else next(
        (low[k] for k in low if "frequency" in k or "x value" in k), None)
    serial = next((low[k] for k in low if any(w in k for w in ("serial num", "serial no", "sn", "unit id", "dut id"))
                   and "station" not in k), None)
    if serial is None:
        serial = next((low[k] for k in low if k == "serial" or (k.startswith("serial") and "station" not in k)), None)
    station = next((low[k] for k in low if "station" in k), None)
    lo = next((low[k] for k in low if "lower limit" in k), None)
    hi = next((low[k] for k in low if "upper limit" in k), None)
    group = next((low[k] for k in low if k == "group"), None)
    skip = {c.lower() for c in (freq, serial, station, lo, hi, group) if c}
    skip |= {"analysis type", "model(s)", "algorithm -> result", "units"}
    val = None
    if freq:
        cols = list(names)
        for c in cols[cols.index(freq) + 1:]:
            if c.lower() not in skip:
                val = c
                break
    step = next((low[k] for k in low if k == "test step"), None)
    units = low.get("units")
    return {"x": freq, "value": val, "hi": hi, "lo": lo, "step": step, "units": units}


def describe_padb_parquet(path, x_col=None):
    """One-entry analytics list for a PADB-style parquet (same dict shape as
    list_algorithms): rows USABLE by the loader (numeric x and value), units, whether
    it has numeric limits, the swept x, distinct x values, distinct test temperatures."""
    pf = pq.ParquetFile(path)
    roles = _padb_cols(pf.schema_arrow.names, x_col)
    if not roles["x"] or not roles["value"]:
        raise ValueError("could not find a swept x column and a value column")
    want = [c for c in (roles["x"], roles["value"], roles["hi"], roles["lo"], roles["step"], roles["units"]) if c]
    df = pf.read(columns=want).to_pandas()
    x = pd.to_numeric(df[roles["x"]], errors="coerce")
    v = pd.to_numeric(df[roles["value"]], errors="coerce")
    ok = x.notna() & v.notna()
    if not ok.any():
        raise ValueError("no rows with a numeric %r and %r" % (roles["x"], roles["value"]))

    def _lim(c):
        if not c:
            return False
        t = df[c].astype(str).str.strip().str.lstrip("<=>").str.strip()
        return bool(pd.to_numeric(t, errors="coerce").notna().any())
    if roles["units"] and df[roles["units"]].notna().any():
        units = str(df[roles["units"]].dropna().iloc[0])
    else:
        units = _units_from_label(roles["value"])
    n_steps = _step_summary(df[roles["step"]][ok].astype(object))[1] if roles["step"] else 1
    n_x = int(x[ok].nunique())
    return [{"algorithm": roles["value"], "base": roles["value"], "n_steps": max(n_steps, 1),
             "rows": int(ok.sum()), "units": units, "has_limits": _lim(roles["hi"]) or _lim(roles["lo"]),
             "x_col": roles["x"], "n_x": n_x, "wide": n_x > WIDE_X}]


def convert_padb_parquet(parquet, jobs_dir, x_col=None, publish_to=None, views=None, force=False):
    """Make a v2 job for a padb-tools parquet (used IN PLACE via parquet_path).  Same return
    shape as convert().  `{algo}` in publish_to expands to the file's slug."""
    info = describe_padb_parquet(parquet, x_col)[0]
    stem = _slug(os.path.splitext(os.path.basename(parquet))[0])
    os.makedirs(jobs_dir, exist_ok=True)
    jp = os.path.join(jobs_dir, "%s_v2_job.json" % stem)
    if os.path.exists(jp) and not force:
        return [{"algorithm": info["algorithm"], "status": "exists", "rows": info["rows"], "serials": None,
                 "limits": None, "data_path": None, "job_path": jp, "wide": None,
                 "note": "job file exists (use force/--force to overwrite)"}]
    if views is not None:
        bad = [w for w in views if w not in ALL_VIEWS]
        if bad or not views:
            raise ValueError("views must be a non-empty list of %s (got %s)" % (ALL_VIEWS, views))
    xh = info["x_col"]
    job = {
        "description": "%s (parquet)" % stem,
        "title_prefix": stem.replace("_", " "),
        "y_label": info["algorithm"],
        "parquet_path": os.path.abspath(parquet),
        "results_dir": "%s_v2_results" % stem,
        "index_title": stem.replace("_", " "),
        "spec_direction": "auto",
        "x_col": xh,
        "x_label": xh,
        "x_unit": _units_from_label(xh),
    }
    note = ""
    if info["n_x"] <= 1:
        job["views"] = ["histogram"]
        note = "  [no swept x -> histogram view]"
    elif views is not None:
        vv = [w for w in views if info["n_steps"] > 1 or w not in ENV_VIEWS]
        if len(vv) != len(views):
            note = "  [environmental views dropped: data has a single test temperature]"
        job["views"] = vv
    elif info["wide"]:
        job["views"] = list(WIDE_VIEWS)
        note = "wide sweep (%d x values) -> views %s" % (info["n_x"], WIDE_VIEWS)
    if publish_to is not None:
        job["publish_to"] = publish_to.replace("{algo}", stem)
    with open(jp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(job, fh, indent=2)
    return [{"algorithm": info["algorithm"], "status": "ok", "rows": info["rows"], "serials": None,
             "limits": info["has_limits"], "data_path": os.path.abspath(parquet), "job_path": jp,
             "wide": info["wide"], "note": note}]


def _cli_padb(a):
    if a.list:
        for r in describe_padb_parquet(a.parquet, a.x_col):
            print("%s: %d usable rows, units=%s, limits=%s, x=%s (%d values%s)" % (
                r["algorithm"], r["rows"], r["units"] or "-", r["has_limits"], r["x_col"],
                r["n_x"], ", WIDE" if r["wide"] else ""))
        return 0
    jobs_dir = a.jobs_dir or (os.path.dirname(os.path.abspath(a.out)) if a.out
                              else os.path.dirname(os.path.abspath(a.parquet)))
    pub = "" if a.no_publish else a.publish_to
    views = [v.strip() for v in a.views.split(",") if v.strip()] if a.views else None
    for r in convert_padb_parquet(a.parquet, jobs_dir, a.x_col, pub, views, a.force):
        print("%s: %s rows%s" % (r["algorithm"], format(r["rows"], ","),
                                 ("  [" + r["note"].strip() + "]") if r["note"] else ""))
        print("  job: %s" % r["job_path"])
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("parquet")
    ap.add_argument("--out", help="results folder (data files go in <out>/padb)")
    ap.add_argument("--jobs-dir", default=None, help="where to write v2 jobs (default: --out parent)")
    ap.add_argument("--x-col", default=None, help="parquet column for the swept x (default auto)")
    ap.add_argument("--algorithm", default=None, help="only algorithms containing this text")
    ap.add_argument("--no-run-datetime", action="store_true")
    ap.add_argument("--format", choices=("parquet", "csv"), default="parquet")
    ap.add_argument("--force", action="store_true", help="overwrite existing job files")
    ap.add_argument("--views", default=None,
                    help="comma-separated views to build (%s); default: auto" % ",".join(ALL_VIEWS))
    ap.add_argument("--split-results", action="store_true",
                    help="one job per result stream instead of one job per algorithm with a Result filter")
    ap.add_argument("--list", action="store_true", help="list the algorithms and exit")
    ap.add_argument("--stream", choices=("auto", "always", "off"), default="auto",
                    help="auto (default): convert in memory when the file fits, else stream it a slice of rows at a time")
    ap.add_argument("--primary-site", default=None, metavar="SITE",
                    help="opt-in cross-site compare: the file's sites are already in one dataset; this names the reference site "
                         "(writes primary_site into each new job, which switches on the Site Population Check). See --sites.")
    ap.add_argument("--sites", action="store_true", help="list the sites in the file and exit")
    ap.add_argument("--server", default=None, help="convert only rows whose server contains one of these (comma list), e.g. SR")
    ap.add_argument("--serials", default=None, help="convert only these serials: a count N (the first N, sorted) or a comma list")
    ap.add_argument("--steps", default=None, help="convert only these test steps (comma list), e.g. Room,55.0 Deg C")
    ap.add_argument("--run-from", default=None, metavar="YYYY-MM-DD",
                    help="convert only runs on or after this date (default: all runs)")
    ap.add_argument("--run-to", default=None, metavar="YYYY-MM-DD",
                    help="convert only runs on or before this date, the whole day (default: all runs)")
    ap.add_argument("--x-range", nargs=2, type=float, metavar=("LO", "HI"), default=None,
                    help="convert only this band of each algorithm's OWN swept x column (inclusive, stored units)")
    ap.add_argument("--plan-bands", type=int, metavar="MAX_ROWS", default=None,
                    help="print how each algorithm's swept x splits into bands of at most MAX_ROWS rows, and exit")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--no-publish", action="store_true")
    g.add_argument("--publish-to", default=None)
    a = ap.parse_args()
    kind = sniff_parquet(a.parquet)
    if kind is None:
        ap.error("not a recognised parquet (neither padbloader long format nor PADB scatter columns)")
    if kind == "padb":
        return _cli_padb(a)       # padb-tools' own parquet: no conversion, job points at it in place
    if a.sites:
        s = detect_sites(a.parquet)
        print("sites: %s" % (", ".join(s) if s else "(none found)"))
        return 0
    if a.primary_site and kind == "padbloader" and len(detect_sites(a.parquet)) < 2:
        ap.error("--primary-site needs a file with at least 2 sites (this one has %d)" % len(detect_sites(a.parquet)))
    if a.list:
        for r in list_algorithms(a.parquet, a.x_col):
            print("%s: %d rows, units=%s, limits=%s, x=%s (%d values%s)" % (
                r["algorithm"], r["rows"], r["units"] or "-", r["has_limits"], r["x_col"],
                r["n_x"], ", WIDE" if r["wide"] else ""))
        return 0
    sl = {}
    if a.server:
        sl["servers"] = [s.strip() for s in a.server.split(",") if s.strip()]
    if a.serials:
        sl["serials"] = int(a.serials) if a.serials.strip().isdigit() else [s.strip() for s in a.serials.split(",") if s.strip()]
    if a.steps:
        sl["steps"] = [s.strip() for s in a.steps.split(",") if s.strip()]
    if a.run_from:
        sl["run_from"] = a.run_from
    if a.run_to:
        sl["run_to"] = a.run_to
    if a.x_range:
        sl["x_range"] = list(a.x_range)
    if a.plan_bands:
        import padb_loader_stream
        for p in padb_loader_stream.plan_x_bands(a.parquet, a.plan_bands, None, a.algorithm, sl or None, a.x_col,
                                                 not a.split_results):
            print("%s: %s rows, x = %s (%d values) -> %d band(s)" % (p["algorithm"], format(p["rows"], ","), p["x_col"],
                                                                      p["n_x"], len(p["bands"])))
            for b in p["bands"]:
                print("    --x-range %s %s    (%s rows, %d x values)" % (_fmt(b["lo"]), _fmt(b["hi"]), format(b["rows"], ","), b["n_x"]))
        return 0
    if not a.out:
        ap.error("--out is required (unless --list)")
    pub = "" if a.no_publish else a.publish_to
    jobs_dir = a.jobs_dir or os.path.dirname(os.path.abspath(a.out))
    made = convert(a.parquet, a.out, jobs_dir, a.x_col, a.algorithm, pub,
                   not a.no_run_datetime, None, a.format, a.force, combine_results=not a.split_results,
                   views=[v.strip() for v in a.views.split(",") if v.strip()] if a.views else None,
                   stream=a.stream, slice_=sl or None)
    if a.primary_site:
        try:
            set_primary_site(a.parquet, made, a.primary_site)
        except ValueError as exc:
            ap.error(str(exc))
    for r in made:
        if r["status"] == "exists":
            print("%s: skipped -- %s" % (r["algorithm"], r["note"]))
            print("  job: %s" % r["job_path"])
            continue
        print("%s: %d rows, %d serials, limits=%s%s" % (
            r["algorithm"], r["rows"], r["serials"], r["limits"],
            ("  [" + r["note"] + "]") if r["note"] else ""))
        print("  data: %s" % r["data_path"])
        print("  job: %s" % r["job_path"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
