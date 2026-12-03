"""Slice index + yield engine (docs/V4_PLAN.md section 4, items 1, 2 and 4).

    frame, problems = load_frame(cfg)                       # rows + the slice dimensions
    res = evaluate(frame, scenario, removed=None, ...)      # yield per slice, as collected and cleaned

Definitions (one place, mirrored by the independent oracle in qa/qa_assess_stage1.py):

* A SLICE is one combination of the chosen slice dimensions (default: named band x temperature x every condition
  dimension that is not a serial / run / verdict key). `slice_by` chooses the dimensions explicitly.
* The effective limit of a row under a SCENARIO:
    data spec  = Spec_Hi/Lo when the data has it, else Upper/Lower Limit + stored uncertainty (the data stores
                 ONE rolled-up uncertainty and spec = limit + uncertainty);
    scenario   = spec_hi / spec_lo replace the spec everywhere, `ranges` replace it where lo <= x <= hi (later wins,
                 a blank side keeps the data's -- padb_limits semantics);
    uncertainty= "stored" keeps the row's own value, "total" / "split" replace it with the typed number (mu+denv+gb);
    limit      = spec - uncertainty (upper) / spec + uncertainty (lower).
  LIMIT-FIRST: a row whose spec is not overridden under stored uncertainty is judged against the data's own
  Upper/Lower Limit exactly as every other view does, so the default `datasheet` scenario never differs from them.
* A point fails when value > upper limit or value < lower limit (strict, side-aware: a side without a limit never
  fails). A row with no limit on either side is not scored (it counts in neither yield).
* UNIT yield: a unit passes a slice if every scored point of it in that slice passes (any run). POINT yield is
  the pass fraction of scored points. Both are always reported; the unit is the independent sample.
* A slice with fewer than `min_units_per_slice` scored units (after removals) is INCONCLUSIVE.
* CLEANED = approved removals applied: a removal is (serial, partial slice) and drops that unit from every slice
  whose dimensions match it; the unit stays in every other slice.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
import pandas as pd

from .formats import slice_key, uncertainty_total, validate_scenarios
from .stats import clopper_pearson

MAX_SLICE_CARD = 12            # a condition dimension with more distinct values than this is not a default slice dimension
OUTSIDE = "(outside bands)"
_RUN_RE = re.compile(r"date|time|\brun\b", re.I)
_SERIAL_RE = re.compile(r"serial|unit id|dut id|s/n", re.I)
_VERDICT_RE = re.compile(r"event status|run status", re.I)


class Frame:
    """The scored rows of one dataset plus what defines its slices."""

    def __init__(self, rows, slice_dims, dim_values, x_label, x_unit, bands, notes):
        self.rows = rows                # DataFrame: src (source row), serial, x, v, lim_hi, lim_lo, spec_hi, spec_lo, unc_hi, unc_lo, run, temp, band, d:<dim>
        self.slice_dims = slice_dims    # ordered dimension names ("Band", "Temperature", or a Group key)
        self.dim_values = dim_values    # {dimension: [values in display order]}
        self.x_label, self.x_unit = x_label, x_unit
        self.bands = bands              # [{name, lo, hi}] in data units ([] = none)
        self.notes = notes              # human-readable decisions the loader made


def _col(d, name):
    return "d:" + name


def _split_groups(groups):
    """{group text: {key: value}} through the ONE Group parser the views use."""
    import padb_plots as _pp
    return {g: _pp._parse_group_kv(g) for g in groups}


def _is_cond_key(k, n_values, x_label):
    if n_values < 2 or n_values > MAX_SLICE_CARD:
        return False
    kl = k.lower()
    if _SERIAL_RE.search(kl) or _RUN_RE.search(kl) or _VERDICT_RE.search(kl):
        return False
    if kl.startswith(("upper", "lower")) or "frequency" in kl or kl == x_label.lower():
        return False
    return True


def frame_from_df(df, x_label, x_unit, bands=None, slice_by=None, notes=None, result=None):
    """Build a Frame from the loader's DataFrame (padb_plots._load_scatter_for_stats).

    A padbloader file can carry several RESULTS of one algorithm in different units (harmonics: the dBc level, the carrier power
    in dBm, the impurity power in dBm), told apart by a `Result` condition. They must never be assessed together: a typed spec
    would be applied to every one of them. So exactly ONE result is assessed: `result` (the job key), else the only result that
    carries a limit; with several candidates and no choice this raises ValueError (load_frame turns it into an error). The other
    results' rows are not in the frame, so `apply` keeps them untouched; the note names them."""
    notes = list(notes or [])
    n0 = len(df)
    src_row = df.index.to_numpy()          # the SOURCE row each frame row came from (the loader keeps the file's row labels)
    df = df.reset_index(drop=True)
    groups = df["Group"].fillna("").astype(str)
    parsed = _split_groups(sorted(set(groups)))
    keys = []
    for g in parsed.values():
        for k in g:
            if k not in keys:
                keys.append(k)
    rows = pd.DataFrame({
        "serial": df["Serial"].fillna("").astype(str).str.strip(),
        "x": pd.to_numeric(df["Frequency_MHz"], errors="coerce").astype(float),
        "v": pd.to_numeric(df["Value"], errors="coerce").astype(float),
        "lim_hi": pd.to_numeric(df["Upper_Limit"], errors="coerce").astype(float),
        "lim_lo": pd.to_numeric(df["Lower_Limit"], errors="coerce").astype(float),
        "spec_hi": pd.to_numeric(df["Spec_Hi"], errors="coerce").astype(float),
        "spec_lo": pd.to_numeric(df["Spec_Lo"], errors="coerce").astype(float),
        "unc_hi": pd.to_numeric(df["Unc_Hi"], errors="coerce").astype(float),
        "unc_lo": pd.to_numeric(df["Unc_Lo"], errors="coerce").astype(float),
        "temp": df["Temperature"].fillna("Room").astype(str),
        "src": src_row,
    })
    if not (rows["serial"] != "").any():
        # a native PADB extract may carry the serial only inside the Group text
        sk = next((k for k in keys if _SERIAL_RE.search(k)), None)
        if sk:
            m = groups.map(lambda g: parsed[g].get(sk, ""))
            rows["serial"] = m.astype(str).str.strip()
            notes.append("serial taken from the Group key %r" % sk)
    rk = next((k for k in keys if _RUN_RE.search(k) and not _SERIAL_RE.search(k)), None)
    rows["run"] = groups.map(lambda g: parsed[g].get(rk, "")).astype(str) if rk else ""
    rows["station"] = (df["Station"].fillna("").astype(str).str.strip() if "Station" in df.columns else pd.Series("", index=df.index))
    rows["date"] = rows["run"].map(_date_of)
    nv = {}
    for k in keys:
        vals = {parsed[g].get(k) for g in parsed if parsed[g].get(k) not in (None, "")}
        nv[k] = len(vals)
    cond_keys = [k for k in keys if _is_cond_key(k, nv[k], x_label)]
    for k in cond_keys:
        rows[_col(None, k)] = groups.map(lambda g, k=k: parsed[g].get(k, "")).astype(str)
    if "Result" in cond_keys:
        rc = _col(None, "Result")
        have = sorted({v for v in rows[rc] if v != ""}, key=_natkey)
        if result is not None and str(result) not in have:
            raise ValueError("result %r is not in this data (results: %s)" % (result, "; ".join(have)))
        if result is None:
            lim = rows["lim_hi"].notna() | rows["lim_lo"].notna() | rows["spec_hi"].notna() | rows["spec_lo"].notna()
            with_lim = sorted({v for v in rows.loc[lim, rc] if v != ""}, key=_natkey)
            if len(with_lim) != 1:
                raise ValueError("this data has several results (%s) and %s; set `result` in the assessment job to the one to assess"
                                 % ("; ".join(have), "none of them has a limit" if not with_lim else "%d of them have limits" % len(with_lim)))
            result = with_lim[0]
            notes.append("result %r chosen because it is the only one with limits" % result)
        keep = (rows[rc] == str(result)).to_numpy()
        others = [v for v in have if v != str(result)]
        rows = rows[keep].reset_index(drop=True)
        n0 = len(rows)
        # a dimension that varies only BETWEEN results (dBm streams have one port, say) is constant now: the same rule as
        # everywhere else (a one-valued key is not a slice dimension), so a combined file slices like its split twin
        cond_keys = [k for k in cond_keys if k != "Result" and rows[_col(None, k)].nunique() >= 2]
        notes.append("assessed result: %s; not assessed (other results in this data): %s" % (result, "; ".join(others) or "none"))
    # ---- band
    bands = list(bands or [])
    if bands:
        from padb_bands import closed_top
        edge = closed_top(bands)
        x = rows["x"].to_numpy()
        band = np.full(len(rows), OUTSIDE, dtype=object)
        for b, closed in zip(bands, edge):
            m = (x >= b["lo"]) & ((x <= b["hi"]) if closed else (x < b["hi"]))
            band[m & (band == OUTSIDE)] = b["name"]
        rows["band"] = band
    else:
        rows["band"] = ""
    # ---- which dimensions are slice dimensions
    avail = (["Band"] if bands else []) + (["Temperature"] if rows["temp"].nunique() > 1 else []) + cond_keys
    if slice_by:
        dims = []
        for d in slice_by:
            if d in avail or (d == "Temperature") or (d == "Band" and bands):
                if d not in dims:
                    dims.append(d)
            else:
                notes.append("slice_by names %r, which this data does not have (available: %s)" % (d, ", ".join(avail) or "none"))
    else:
        dims = avail
    dim_values = {}
    for d in dims:
        if d == "Band":
            vals = [b["name"] for b in bands] + ([OUTSIDE] if (rows["band"] == OUTSIDE).any() else [])
            vals = [v for v in vals if (rows["band"] == v).any()]
        elif d == "Temperature":
            vals = sorted(rows["temp"].unique(), key=_natkey)
        else:
            vals = sorted(rows[_col(None, d)].unique(), key=_natkey)
        dim_values[d] = vals
    rows = rows.dropna(subset=["x", "v"]).reset_index(drop=True)
    if len(rows) != n0:
        notes.append("%d row(s) without a numeric x or value were left out" % (n0 - len(rows)))
    return Frame(rows, dims, dim_values, x_label, x_unit, bands, notes)


_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _date_of(run):
    """The calendar date of a run stamp (YYYY-MM-DD) when it has one, else the stamp itself ('' stays '')."""
    m = _DATE_RE.search(str(run))
    return m.group(0) if m else str(run)


def _natkey(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(s))]


def _slice_column(frame, d):
    r = frame.rows
    return r["band"] if d == "Band" else r["temp"] if d == "Temperature" else r[_col(None, d)]


def load_frame(cfg):
    """-> (Frame or None, problems). Reads the job's data source through the loader every other view uses, so Group parsing,
    serial detection, limit parsing and the spec/uncertainty columns are the same code, not a copy."""
    problems = []
    src = cfg.get("parquet_path") or cfg.get("csv_path")
    if not src:
        if cfg.get("compare_csv"):
            return None, ["error: compare_csv is not supported by the assessment yet (point it at one merged csv / parquet)"]
        return None, ["error: no data source"]
    if not Path(src).exists():
        return None, ["error: data source not found: %s" % src]
    import padb_plots as _pp
    df = _pp._load_scatter_for_stats(Path(src), x_col=cfg.get("x_col"))
    if not len(df):
        return None, ["error: no usable rows in %s" % src]
    x_label = cfg.get("x_label") or str(df["_freq_col_name"].iloc[0])
    x_unit = cfg.get("x_unit") or ""
    bands, notes = [], []
    try:
        import padb_bands
        dirs = [Path(src).parent, cfg.get("results_dir"), Path(cfg["_job_path"]).parent if cfg.get("_job_path") else None]
        bands, bpath, _created = padb_bands.find_or_create_bands(df["Frequency_MHz"].dropna().unique().tolist(), x_unit, dirs,
                                                                 allow_create=False, x_label=x_label)
        notes.append("bands from %s" % bpath if bands else "no band file found: slices are not split by band")
    except Exception as exc:                      # a band problem must never stop an assessment
        notes.append("bands unavailable (%s)" % exc)
    try:
        frame = frame_from_df(df, x_label, x_unit, bands, cfg.get("slice_by"), notes, result=cfg.get("result") or cfg.get("result_default"))
    except ValueError as exc:
        return None, ["error: %s" % exc]
    return frame, problems


# ---- effective limits ----------------------------------------------------------------------------------
def effective_limits(rows, scenario):
    """-> (hi, lo, basis) numpy arrays/text for `rows` under `scenario` (see the module docstring)."""
    import padb_limits
    sc = scenario or {}
    n = len(rows)
    lim_hi, lim_lo = rows["lim_hi"].to_numpy(), rows["lim_lo"].to_numpy()
    unc_hi = rows["unc_hi"].to_numpy()
    unc_lo = rows["unc_lo"].to_numpy()
    u_hi0 = np.where(np.isnan(unc_hi), 0.0, unc_hi)
    u_lo0 = np.where(np.isnan(unc_lo), 0.0, unc_lo)
    spec_hi = np.where(np.isnan(rows["spec_hi"].to_numpy()), lim_hi + u_hi0, rows["spec_hi"].to_numpy())
    spec_lo = np.where(np.isnan(rows["spec_lo"].to_numpy()), lim_lo - u_lo0, rows["spec_lo"].to_numpy())
    over_hi = np.zeros(n, dtype=bool)
    over_lo = np.zeros(n, dtype=bool)
    if sc.get("spec_hi") is not None:
        spec_hi = np.full(n, float(sc["spec_hi"]))
        over_hi[:] = True
    if sc.get("spec_lo") is not None:
        spec_lo = np.full(n, float(sc["spec_lo"]))
        over_lo[:] = True
    rng = sc.get("ranges") or []
    if rng:
        clean, err = padb_limits.validate(rng)
        if err:
            raise ValueError("scenario ranges: " + err)
        hv, hm, lv, lm = padb_limits.override_arrays(rows["x"].to_numpy(), clean)
        spec_hi = np.where(hm, hv, spec_hi)
        spec_lo = np.where(lm, lv, spec_lo)
        over_hi |= hm
        over_lo |= lm
    tot = uncertainty_total(sc.get("uncertainty", "stored"))
    if tot is None:
        u_hi, u_lo = u_hi0, u_lo0
        # limit-first: where nothing replaced the spec the data's own limit stands, exactly
        hi = np.where(over_hi | np.isnan(lim_hi), spec_hi - u_hi, lim_hi)
        lo = np.where(over_lo | np.isnan(lim_lo), spec_lo + u_lo, lim_lo)
        basis = "uncertainty as stored in the data (M.U.+DEnv+GB rolled into one number)"
    else:
        hi = spec_hi - tot
        lo = spec_lo + tot
        basis = "uncertainty %.6g typed (%s) -- an assumption, not stored data" % (
            tot, (sc["uncertainty"].get("mode") if isinstance(sc.get("uncertainty"), dict) else "total"))
    hi = np.where(np.isnan(spec_hi) & np.isnan(lim_hi), np.nan, hi)
    lo = np.where(np.isnan(spec_lo) & np.isnan(lim_lo), np.nan, lo)
    return hi, lo, basis


def margin_vector(rows, scenario):
    """Per-row margin to the effective limit (dB or the data's unit): upper limit - value, value - lower limit, the smaller of the
    sides that exist; negative = fails, 0 = exactly on the limit (passes, strict); +inf where nothing is scored."""
    hi, lo, _b = effective_limits(rows, scenario)
    v = rows["v"].to_numpy()
    with np.errstate(invalid="ignore"):
        mh = np.where(np.isnan(hi), np.inf, hi - v)
        ml = np.where(np.isnan(lo), np.inf, v - lo)
    return np.minimum(mh, ml)


def fail_vector(rows, scenario):
    """-> (fail bool array, scored bool array, exceed float array [dB past the limit, 0 = within], basis text)."""
    hi, lo, basis = effective_limits(rows, scenario)
    v = rows["v"].to_numpy()
    with np.errstate(invalid="ignore"):
        up = np.where(np.isnan(hi), False, v > hi)
        dn = np.where(np.isnan(lo), False, v < lo)
        ex = np.maximum(np.where(np.isnan(hi), 0.0, v - hi), np.where(np.isnan(lo), 0.0, lo - v))
    scored = ~(np.isnan(hi) & np.isnan(lo))
    return (up | dn) & scored, scored, np.where(scored, np.maximum(ex, 0.0), 0.0), basis


# ---- removals --------------------------------------------------------------------------------------------
def _matches(sl, removal_slice):
    """True when every (dimension, value) the removal names equals the slice's. An empty removal slice = every slice."""
    return all(str(sl.get(k)) == str(v) for k, v in (removal_slice or {}).items())


# ---- evaluation ------------------------------------------------------------------------------------------
def evaluate(frame, scenario, removed=None, min_units=6, confidence=0.90, name=None):
    """Yield per slice under `scenario`, as collected and with `removed` [(serial, partial slice dict)] applied.

    -> {"scenario", "basis", "slices": [...], "units": [...], "unknown_removals": [...], "totals": {...}}
    """
    rows = frame.rows
    fail, scored, exceed, basis = fail_vector(rows, scenario)
    dims = frame.slice_dims
    sl_cols = [_slice_column(frame, d) for d in dims]
    key_df = pd.DataFrame({("s%d" % i): c.to_numpy() for i, c in enumerate(sl_cols)})
    key_df["serial"] = rows["serial"].to_numpy()
    key_df["run"] = rows["run"].to_numpy()
    key_df["fail"] = fail
    key_df["scored"] = scored
    key_df["ex"] = exceed
    key_df["mg"] = margin_vector(rows, scenario)
    key_df["st"] = rows["station"].to_numpy()
    key_df["dt"] = rows["date"].to_numpy()
    work = key_df[key_df["scored"]]
    scols = ["s%d" % i for i in range(len(dims))]
    by_unit = work.groupby(scols + ["serial"], sort=False, dropna=False) if scols else work.groupby(["serial"], sort=False)
    ut = by_unit.agg(pts=("fail", "size"), fails=("fail", "sum"), max_exceed=("ex", "max"), margin=("mg", "min")).reset_index()

    def _mode_attr(col):
        """{(slice cols..., serial): the value of `col` holding most of that unit's scored points in the slice (ties: smallest)}."""
        keys = scols + ["serial"]
        g = work.groupby(keys + [col], sort=False, dropna=False).size().reset_index(name="c")
        g = g.sort_values(keys + ["c", col], ascending=[True] * len(keys) + [False, True], kind="stable")
        g = g.drop_duplicates(subset=keys, keep="first")
        return {tuple(r[k] for k in keys): r[col] for r in g.to_dict("records")}
    st_mode, dt_mode = _mode_attr("st"), _mode_attr("dt")
    runs = work.groupby(scols + ["serial", "run"], sort=False).agg(rf=("fail", "sum"), rn=("fail", "size")).reset_index() \
        if scols else work.groupby(["serial", "run"], sort=False).agg(rf=("fail", "sum"), rn=("fail", "size")).reset_index()
    run_map = {}
    for rec in runs.to_dict("records"):
        k = tuple(rec[c] for c in scols) + (rec["serial"],)
        run_map.setdefault(k, {})[str(rec["run"])] = {"pts": int(rec["rn"]), "fails": int(rec["rf"])}
    removed = list(removed or [])
    slice_units = {}
    unit_rows = []
    used_removals = set()
    for rec in ut.to_dict("records"):
        sl = {d: str(rec["s%d" % i]) for i, d in enumerate(dims)}
        skey = slice_key(sl)
        rm = False
        for ri, (ser, rsl) in enumerate(removed):
            if str(ser) == str(rec["serial"]) and _matches(sl, rsl):
                rm = True
                used_removals.add(ri)
        urow = {"serial": rec["serial"], "slice": sl, "key": skey, "pts": int(rec["pts"]), "fails": int(rec["fails"]),
                "passed": int(rec["fails"]) == 0, "max_exceed": float(rec["max_exceed"]), "removed": rm,
                "margin": float(rec["margin"]),
                "station": st_mode.get(tuple(rec["s%d" % i] for i in range(len(dims))) + (rec["serial"],), ""),
                "date": dt_mode.get(tuple(rec["s%d" % i] for i in range(len(dims))) + (rec["serial"],), ""),
                "runs": run_map.get(tuple(rec["s%d" % i] for i in range(len(dims))) + (rec["serial"],), {})}
        unit_rows.append(urow)
        slice_units.setdefault(skey, (sl, []))[1].append(urow)
    unknown = [list(removed[i]) for i in range(len(removed)) if i not in used_removals]

    def tally(urs):
        n = len(urs)
        k = sum(1 for u in urs if u["passed"])
        pts = sum(u["pts"] for u in urs)
        pf = sum(u["fails"] for u in urs)
        lo, hi = clopper_pearson(k, n, confidence) if n else (math.nan, math.nan)
        return {"units": n, "units_fail": n - k, "unit_yield": (k / n) if n else math.nan, "ci": [lo, hi],
                "points": pts, "points_fail": pf, "point_yield": (1.0 - pf / pts) if pts else math.nan,
                "fail_units": sorted(u["serial"] for u in urs if not u["passed"])}

    order = _slice_order(frame, [v[0] for v in slice_units.values()])
    slices = []
    for sl in order:
        skey = slice_key(sl)
        urs = slice_units[skey][1]
        coll = tally(urs)
        clean = tally([u for u in urs if not u["removed"]])
        inc = clean["units"] < min_units
        slices.append({"slice": sl, "key": skey, "collected": coll, "cleaned": clean, "n_removed": coll["units"] - clean["units"],
                       "inconclusive": inc,
                       "reason": ("%d scored unit(s), fewer than the %d needed for a conclusion" % (clean["units"], min_units)) if inc else ""})
    allu = unit_rows
    totals = {"slices": len(slices), "inconclusive": sum(1 for s in slices if s["inconclusive"]),
              "removed": sum(1 for u in allu if u["removed"]), "unit_slice_pairs": len(allu)}
    return {"scenario": name, "basis": basis, "slice_dims": list(dims), "slices": slices, "units": unit_rows,
            "unknown_removals": unknown, "totals": totals, "min_units": min_units, "confidence": confidence}


def _slice_order(frame, slices):
    dims = frame.slice_dims

    def k(sl):
        out = []
        for d in dims:
            vals = frame.dim_values.get(d, [])
            v = sl.get(d)
            out.append(vals.index(v) if v in vals else len(vals))
        return out
    return sorted(slices, key=k)


def check_scenarios(doc):
    """-> problems for a scenarios document (format findings only)."""
    return validate_scenarios(doc)


def effective_specs(rows, scenario):
    """-> (spec_hi, spec_lo) numpy arrays: the datasheet spec the effective limit corresponds to, i.e. limit + the uncertainty that
    was taken off it (stored: the row's own; typed: the typed total). Moving the spec by d moves the limit by d. NaN where a side has none."""
    hi, lo, _b = effective_limits(rows, scenario)
    tot = uncertainty_total((scenario or {}).get("uncertainty", "stored"))
    if tot is None:
        uh = np.where(np.isnan(rows["unc_hi"].to_numpy()), 0.0, rows["unc_hi"].to_numpy())
        ul = np.where(np.isnan(rows["unc_lo"].to_numpy()), 0.0, rows["unc_lo"].to_numpy())
    else:
        uh = ul = float(tot)
    return hi + uh, lo - ul
