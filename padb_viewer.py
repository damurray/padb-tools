"""padb_viewer.py -- local-server viewer for very large PADB/compare datasets.

The self-contained interactive HTML pages this tool normally emits embed every
data point as JSON, so a giant analytic (phase-noise, VSWR, wide sweeps) can
produce a 300 MB - 2 GB page no browser can open. This viewer solves that a
different way: it reads a compact **parquet** of the same data and serves only a
server-side-decimated / filtered slice to the browser over http://localhost --
so the browser never has to load the whole dataset, and there is no ceiling.

Why a local server rather than a static WASM page: a page opened straight off a
\\share is a file:// (null) origin, where Chromium blocks ES-module scripts,
Workers and fetch() -- exactly what an in-browser DuckDB-WASM viewer needs. A
localhost server sidesteps all of that, needs no JS bundler or CDN, and can be
frozen to a single .exe (PyInstaller) so users without Python just double-click.

Prototype scope: the scatter view (value vs swept-x), with per-Site overlay,
a frequency-range filter and server-side min/max-envelope decimation. Other
views (boxplot/summary/...) can be added the same way.

Usage:
    py padb_viewer.py <folder-or-parquet>   # serves that folder's parquet
    py padb_viewer.py <...> --port 8799 --no-open
    py padb_viewer.py <...> --value "Col name" --x "Frequency (MHz)"   # overrides
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import socket
import sys
import shutil
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pandas as pd
from flask import Flask, Response, jsonify, request

import padb_bands
import padb_brand
import padb_palette
import padb_limits
import padb_nodata as _nodata
import padb_viewsel as _viewsel
from padb_core import Dataset as _CoreDataset, FilterSpec, FilterConfig, lockio
from padb_core import filterconfig as _filterconfig
from padb_core.columns import detect_columns as _detect_columns, qi as _qi
from padb_core.conditions import MAX_DIM_VALUES, parse_group as _parse_group_dims

try:
    import plotly.offline as _plo
    _PLOTLY = _plo.get_plotlyjs()
except Exception:  # pragma: no cover
    _PLOTLY = "console.error('plotly.js not available');"

def _free_port(start: int, tries: int = 50) -> int:
    """First bindable localhost port at/after `start`. Lets several folders'
    viewers run at once (shared exe + a View.bat per folder) without colliding
    on one fixed port."""
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return start


_UNIT_HZ = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}


def _load_bands(path: Path, data_unit: str) -> list[dict]:
    """Read a named-band JSON and convert each band's lo/hi into the data's x-axis
    unit. Delegates to padb_bands.load_bands_file (single source of truth shared
    with the HTML views); a bad/missing file yields no bands."""
    out = padb_bands.load_bands_file(path, data_unit)
    if out:
        print(f"  [bands] loaded {len(out)} band(s) from {Path(path).name} "
              f"(data unit {data_unit or '?'})", flush=True)
    return out


def _default_target() -> Path:
    """Where to look for a parquet when no target is given. For a frozen .exe
    that's the folder the .exe sits in (so a user drops PADB_Viewer.exe into a
    results folder and double-clicks); otherwise the current directory."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def _find_parquet(target: Path) -> Path:
    """Resolve a folder-or-file arg to a single parquet path."""
    if target.is_file() and target.suffix.lower() == ".parquet":
        return target
    if target.is_dir():
        cands = sorted(target.glob("*.parquet"))
        if not cands:
            sys.exit(f"No .parquet found in {target}")
        # prefer a data/merged parquet over anything else
        for c in cands:
            if "merged" in c.name.lower() or "data" in c.name.lower():
                return c
        return cands[0]
    sys.exit(f"Not a parquet file or folder: {target}")


def _spec_segments_from(rows, x_max):
    """Contiguous x-bands of constant (yhi, ylo). `rows` yields objects/tuples with
    .x/.yhi/.ylo (None or NaN = no limit), ordered by x. Shared by both engines."""
    def _k(v):
        return round(float(v), 4) if pd.notna(v) else None
    def _v(v):
        return float(v) if pd.notna(v) else None
    segs, cur_lo, cur_key, cur_val, prev_x = [], None, None, None, None
    for row in rows:
        k = (_k(row.yhi), _k(row.ylo))
        if cur_key is None:
            cur_lo, cur_key, cur_val = row.x, k, (_v(row.yhi), _v(row.ylo))
        elif k != cur_key:
            segs.append({"lo": float(cur_lo), "hi": float(prev_x),
                         "hi_val": cur_val[0], "lo_val": cur_val[1]})
            cur_lo, cur_key, cur_val = row.x, k, (_v(row.yhi), _v(row.ylo))
        prev_x = row.x
    if cur_lo is not None:
        segs.append({"lo": float(cur_lo), "hi": float(prev_x),
                     "hi_val": cur_val[0], "lo_val": cur_val[1]})
    # Make contiguous (each segment's hi = next segment's lo; last -> x_max) so a
    # step covers the whole staircase with no gaps.
    for i in range(len(segs) - 1):
        segs[i]["hi"] = segs[i + 1]["lo"]
    if segs:
        segs[-1]["hi"] = x_max
    return segs


def _limits_list(ds):
    """The dataset's limit overrides as a plain list (the pandas engine keeps a list, the core
    engine a LimitTable)."""
    lim = getattr(ds, "limits", None)
    if lim is None:
        return []
    return lim.to_list() if hasattr(lim, "to_list") else list(lim)


class PandasDataSet:
    """Loads the needed columns once, keeps them in memory (parquet is tiny;
    the in-memory frame is a few numeric/category columns) and answers
    filtered+decimated scatter queries."""

    def __init__(self, parquet_path: Path, x_override=None, value_override=None):
        self.path = parquet_path
        names = pq.ParquetFile(parquet_path).schema.names
        self.x_col, self.value_col, self.serial_col, self.group_col, self.temp_col = \
            _detect_columns(names, x_override, value_override)
        if not self.x_col or not self.value_col:
            sys.exit(f"Could not detect x/value columns in {parquet_path.name} "
                     f"(cols: {names}). Use --x / --value to set them.")
        # Per-point pass/fail limit columns (for the overview's All/Passing/Failing
        # filter and the spec-segment stepper). Optional -- absent -> those controls
        # gray out. Same keyword rule as the html loaders (Upper/Lower Limit, else Spec).
        _low = {n.lower(): n for n in names}
        def _find(*subs):
            for k, orig in _low.items():
                if all(s in k for s in subs):
                    return orig
            return None
        self.hi_col = _find("upper", "limit") or _find("upper", "spec")
        self.lo_col = _find("lower", "limit") or _find("lower", "spec")
        cols = [c for c in (self.x_col, self.value_col, self.serial_col,
                            self.group_col, self.temp_col, self.hi_col, self.lo_col) if c]
        df = pq.read_table(parquet_path, columns=cols).to_pandas()
        df = df.rename(columns={self.x_col: "x", self.value_col: "y"})
        df["x"] = pd.to_numeric(df["x"], errors="coerce")
        df["y"] = pd.to_numeric(df["y"], errors="coerce")
        df["yhi"] = pd.to_numeric(df[self.hi_col], errors="coerce") if self.hi_col else np.nan
        df["ylo"] = pd.to_numeric(df[self.lo_col], errors="coerce") if self.lo_col else np.nan
        # the instrument's 9.91E+37 "not a number" is no measurement, as in the DuckDB engine and the page loaders (padb_nodata.py)
        for _c in ("y", "yhi", "ylo"):
            _m = _nodata.np_mask(df[_c].to_numpy(dtype=float))
            if _m.any():
                df.loc[_m, _c] = np.nan
        df = df.dropna(subset=["x", "y"])
        # Site is embedded in the Group text as "Site: <name>" (see
        # _build_compare_csv). Parse it out; absent -> single "(all)" site.
        if self.group_col and self.group_col in df.columns:
            site = df[self.group_col].astype(str).str.extract(r"Site:\s*([^\s]+)", expand=False)
            df["site"] = site.fillna("(all)").astype("category")
        else:
            df["site"] = pd.Categorical(["(all)"] * len(df))
        # Serial: a dedicated column if present, else parse it out of the Group text
        # ("Serial Number: <s>", else a bare serial-like token) -- the merged compare
        # parquet has no Serial column (serial lives in Group), so without this the header
        # showed "1 serials" (David 2026-09-24). Same source the html/reference views use.
        if self.serial_col and self.serial_col in df.columns:
            df["serial"] = df[self.serial_col].astype("category")
        elif self.group_col and self.group_col in df.columns:
            g = df[self.group_col].astype(str)
            ser = g.str.extract(r"Serial\s*(?:Number|No|Num)?\s*:\s*([^\s|]+)", expand=False)
            if ser.isna().all():
                ser = g.str.extract(r"\b([A-Za-z]{2,3}\d{5,})\b", expand=False)
            df["serial"] = ser.fillna("?").astype("category")
        else:
            df["serial"] = pd.Categorical(["?"] * len(df))
        # Temperature is read from its real column (Test Step / temp-named), NOT parsed
        # out of Group -- the reliable source (David 2026-09-17). env_coverage &
        # distribution need >=2 temperatures (a Room baseline + non-Room); room-only if
        # there are fewer than 2 distinct temperatures -- matches the html build's own
        # auto view-selection, which omits env/distribution for Room-only.
        if self.temp_col and self.temp_col in df.columns:
            df["temp"] = df[self.temp_col].astype(str).str.strip().replace("", "Room").astype("category")
        else:
            df["temp"] = pd.Categorical(["Room"] * len(df))
        # Per-point pass/fail (fail = crosses a PRESENT limit; unscored = no limit).
        _hi = df["yhi"] if "yhi" in df else pd.Series(np.nan, index=df.index)
        _lo = df["ylo"] if "ylo" in df else pd.Series(np.nan, index=df.index)
        df["scored"] = _hi.notna() | _lo.notna()
        df["fail"] = ((_hi.notna() & (df["y"] > _hi)) | (_lo.notna() & (df["y"] < _lo)))
        self.has_limits = bool(df["scored"].any())
        df["yhi0"] = df["yhi"]
        df["ylo0"] = df["ylo"]
        self.limits: list = []
        self.df = df[["x", "y", "site", "serial", "temp", "yhi", "ylo", "yhi0", "ylo0", "scored", "fail"]] \
            .sort_values("x", kind="stable").reset_index(drop=True)
        self.x_min = float(self.df["x"].min())
        self.x_max = float(self.df["x"].max())
        self.sites = list(map(str, self.df["site"].cat.categories))
        self.temps = list(map(str, self.df["temp"].cat.categories))
        self.is_room_only = len(self.temps) < 2
        self.n_rows = int(len(self.df))
        self.n_serials = int(self.df["serial"].cat.categories.size)
        self.engine = "pandas"
        self.value_label = self.value_col
        self.x_label = self.x_col
        m = re.search(r"\(([^)]+)\)", self.x_label)
        self.x_unit = m.group(1) if m else ""
        self.bands: list[dict] = []  # filled by _load_bands() in main()
        self.band_counts: list[int] = []  # rows per band, filled by compute_band_counts()
        self.max_band_rows: int = 0       # largest single band's row count

    def distinct_x(self):
        return self.df["x"].unique().tolist()

    def set_limits(self, limits):
        """Apply (or, with [], remove) limit overrides over the data's own limits. One
        semantic definition: padb_limits.effective. Recomputes scored / fail / has_limits."""
        hi, lo = padb_limits.effective(self.df["x"].to_numpy(), self.df["yhi0"].to_numpy(dtype=float),
                                       self.df["ylo0"].to_numpy(dtype=float), limits)
        d = self.df
        d["yhi"], d["ylo"] = hi, lo
        hi_ok, lo_ok = ~np.isnan(hi), ~np.isnan(lo)
        y = d["y"].to_numpy()
        d["scored"] = hi_ok | lo_ok
        d["fail"] = (hi_ok & (y > hi)) | (lo_ok & (y < lo))
        self.has_limits = bool(d["scored"].any())
        self.limits = list(limits)

    def compute_band_counts(self):
        """Row count inside each named band, and the largest (drives the band-view load
        cap: a single band must always be openable, so the cap floors at the biggest band).
        Called from main() after bands are loaded."""
        self.band_counts, self.max_band_rows = [], 0
        x = self.df["x"]
        for b, closed in zip(self.bands, padb_bands.closed_top(self.bands)):
            m = (x >= b["lo"]) & ((x <= b["hi"]) if closed else (x < b["hi"]))   # lo <= x < hi; the top band keeps its upper edge
            n = int(m.sum())
            self.band_counts.append(n)
            b["count"] = n
            b["wlo"], b["whi"] = (float(x[m].min()), float(x[m].max())) if n else (None, None)
        self.max_band_rows = max(self.band_counts) if self.band_counts else 0

    def meta(self):
        return {
            "parquet": self.path.name,
            "rows": int(self.n_rows),
            "engine": self.engine,
            "x_label": self.x_label,
            "value_label": self.value_label,
            "x_min": self.x_min,
            "x_max": self.x_max,
            "sites": self.sites,
            "temps": self.temps,
            "n_serials": int(self.n_serials),
            "serials": (self.serial_list() if hasattr(self, "serial_list") else []),   # the Serial Number filter is a DuckDB-engine feature (as are the conditions)
            "x_unit": self.x_unit,
            "bands": self.bands,
            "band_axis": getattr(self, "band_axis", None),
            "band_counts": self.band_counts,
            "max_band_rows": self.max_band_rows,
            "band_cap": _effective_band_cap(self),
            "slow_band_rows": SLOW_BAND_ROWS,
            "slow_band_warn": self.max_band_rows > SLOW_BAND_ROWS,
            "is_room_only": bool(self.is_room_only),
            "has_limits": bool(self.has_limits),
            "limits": _limits_list(self),
            "all_dims": self.all_dims() if hasattr(self, "all_dims") else [],
            "unavailable": (self.index.unavailable if getattr(self, "index", None) else []),
            "filters": (self.index.config.to_dict() if getattr(self, "index", None) else {}),
            "dims": getattr(self, "dims", []),
        }

    def spec_segments(self):
        """Contiguous frequency bands over which the per-point spec/limit is constant --
        for the overview's spec-segment stepper (jump to each spec 'stair'). Uses the
        first limit at each x (a staircase spec is a function of x); returns [] when the
        data carries no limit. Mirrors the html views' getSpecSegments intent."""
        if not self.has_limits:
            return []
        per = (self.df.groupby("x", observed=True)
               .agg(yhi=("yhi", "first"), ylo=("ylo", "first")).reset_index().sort_values("x"))
        return _spec_segments_from(per.itertuples(index=False), self.x_max)

    def scatter(self, flo, fhi, sites, maxpts, temps=None, pf="all", conds=None, by=None):
        d = self.df
        m = (d["x"] >= flo) & (d["x"] <= fhi)
        if sites:
            m &= d["site"].isin(sites)
        if temps:
            m &= d["temp"].isin(temps)
        # Pass/fail: failing = true fails; passing = everything that isn't a true fail
        # (pass + no-limit), matching the html scatter's _scatRowFail convention.
        if pf == "fail":
            m &= d["fail"]
        elif pf == "pass":
            m &= ~d["fail"]
        sub = d[m]
        n_total = int(len(sub))
        traces = []
        for site, g in sub.groupby("site", observed=True):
            if g.empty:
                continue
            gx = g["x"].to_numpy()
            gy = g["y"].to_numpy()
            xs, ys = _decimate(gx, gy, flo, fhi, maxpts)
            traces.append({"site": str(site), "x": xs, "y": ys, "n": int(len(gx))})
        n_ret = sum(len(t["x"]) for t in traces)
        return {"traces": traces, "n_total": n_total, "n_returned": n_ret}


class DuckDataSet(_CoreDataset):
    """The viewer's DuckDB engine = padb_core.Dataset (v3 core: one condition parser, FilterSpec,
    limits as a query-time view) plus the few viewer-only parts: named-band bookkeeping, band slices
    of the RAW parquet for the padb_v2 band views, and the PandasDataSet-shaped scatter()/_where()
    wrappers. Everything else (build, filters, envelope decimation, spec stairs, limit overrides) is
    the core -- there is no second copy in this file."""

    def __init__(self, parquet_path: Path, x_override=None, value_override=None):
        try:
            super().__init__(parquet_path, x_override, value_override)
        except ValueError as exc:
            sys.exit(str(exc))
        self._src = "read_parquet('" + str(parquet_path).replace("\\", "/").replace("'", "''") + "')"
        self.engine = "duckdb"
        self.bands: list[dict] = []
        self.band_counts: list[int] = []
        self.max_band_rows: int = 0

    meta = PandasDataSet.meta

    def compute_band_counts(self):
        stats = self.band_stats(self.bands)
        self.band_counts = [s[0] for s in stats]
        for b, s in zip(self.bands, stats):
            b["count"] = s[0]
            b["wlo"], b["whi"] = s[1], s[2]
        self.max_band_rows = max(self.band_counts) if self.band_counts else 0

    # -- PandasDataSet-shaped wrappers over the core's FilterSpec ---------------------------------
    @staticmethod
    def _as_spec(flo, fhi, sites, temps, pf, conds):
        return FilterSpec(lo=flo, hi=fhi, sites=list(sites or []), temps=list(temps or []), pf=pf or "all",
                          conds={int(k): [str(x) for x in v] for k, v in (conds or {}).items()})

    def _where(self, flo, fhi, sites, temps, pf, conds):
        return self._as_spec(flo, fhi, sites, temps, pf, conds).to_sql(self.dim_ids())

    def scatter(self, flo, fhi, sites, maxpts, temps=None, pf="all", conds=None, by=None):
        return self.query(self._as_spec(flo, fhi, sites, temps, pf, conds), maxpts, by)

    # -- band slices of the RAW parquet (for the padb_v2 band views) ------------------------------
    MAX_GROUPS = 60

    def _band_pred(self):
        return f"TRY_CAST({_qi(self.x_col)} AS DOUBLE) BETWEEN ? AND ?"

    def _filt_where(self, flo, fhi, filt):
        """filt = a FilterSpec (window ignored) or a legacy dict {sites,temps,pf,conds}."""
        if isinstance(filt, FilterSpec):
            import dataclasses
            return dataclasses.replace(filt, lo=flo, hi=fhi).to_sql(self.dim_ids())
        return self._where(flo, fhi, filt.get("sites"), filt.get("temps"),
                           filt.get("pf", "all"), filt.get("conds"))

    def band_row_count(self, flo, fhi, filt=None):
        if filt:
            w, args = self._filt_where(flo, fhi, filt)
            return int(self._all(f"SELECT count(*) FROM pts WHERE {w}", args)[0][0])
        return int(self._all(f"SELECT count(*) FROM {self._src} WHERE {self._band_pred()}",
                             [flo, fhi])[0][0])

    def band_cost(self, flo, fhi, filt=None):
        """(rows, distinct x, distinct conditions) of the band under the filter -- the three numbers padb_tiers prices a
        build from. Conditions = distinct combinations of the exposed condition columns (serial is its own column, so it
        never counts); a dataset with none is one condition."""
        w, args = self._filt_where(flo, fhi, filt if filt else FilterSpec.from_dict({}))
        src = "pts"
        ids = list(self.dim_ids())
        cond = ("SELECT count(*) FROM (SELECT DISTINCT %s FROM %s WHERE %s)" % (", ".join("d%s" % i for i in ids), src, w)) if ids else None
        r = self._all(f"SELECT count(*), count(DISTINCT x) FROM {src} WHERE {w}", args)[0]
        nc = int(self._all(cond, args)[0][0]) if cond else 1
        return int(r[0]), int(r[1]), max(1, nc)

    def band_xs(self, flo, fhi, filt=None):
        """Distinct x values of the band under the filter (what a custom plot actually holds), ascending."""
        w, args = self._filt_where(flo, fhi, filt if filt else FilterSpec.from_dict({}))
        return [float(r[0]) for r in self._all(f"SELECT DISTINCT x FROM pts WHERE {w} ORDER BY x", args)]

    def band_table(self, flo, fhi, filt=None):
        """Raw rows (all original columns) with x in [flo,fhi], as a pyarrow Table.
        With a filter, rows are chosen by source row id from the SAME predicate the
        overview plot uses, so a band view shows exactly what the plot shows."""
        if filt:
            w, qargs = self._filt_where(flo, fhi, filt)
            pth = str(self.path).replace(chr(92), "/").replace("'", "''")
            q = (f"SELECT r.* EXCLUDE (file_row_number) FROM read_parquet('{pth}', "
                 f"file_row_number=true) r WHERE r.file_row_number IN "
                 f"(SELECT rid FROM pts WHERE {w})")
        else:
            q = f"SELECT * FROM {self._src} WHERE {self._band_pred()}"
            qargs = [flo, fhi]
        cur = self.con.cursor()
        try:
            rel = cur.sql(q, params=qargs)           # relation API: no extra row copy
            t = rel.to_arrow_table()
        except Exception:
            cur = cur.execute(q, qargs)
            for name in ("to_arrow_table", "fetch_arrow_table", "arrow"):  # API differs by version
                fn = getattr(cur, name, None)
                if fn:
                    t = fn()
                    break
            else:
                raise RuntimeError("this duckdb version has no arrow export")
        return t.read_all() if hasattr(t, "read_all") else t


def DataSet(parquet_path, x_override=None, value_override=None, engine=None):
    """Factory: DuckDB engine when available (default), else/or the pandas engine.
    Override with engine='pandas'|'duckdb' or env PADB_VIEWER_ENGINE."""
    engine = (engine or os.environ.get("PADB_VIEWER_ENGINE") or "duckdb").lower()
    if engine == "duckdb":
        try:
            import duckdb  # noqa: F401
        except Exception:
            print("  [engine] duckdb not installed -- falling back to pandas "
                  "(py -m pip install duckdb)", flush=True)
            engine = "pandas"
    if engine == "pandas":
        return PandasDataSet(parquet_path, x_override, value_override)
    return DuckDataSet(parquet_path, x_override, value_override)


def _decimate(x, y, flo, fhi, maxpts):
    """Min/max-envelope decimation: bucket x across [flo,fhi], keep the min and
    max y point in each bucket. Preserves the visible envelope (outliers, spec
    excursions) that plain sampling would drop. Mirrors padb_plots'
    _decimate_dense_series idea, done server-side."""
    n = len(x)
    if n <= maxpts:
        return x.tolist(), y.tolist()
    nb = max(1, maxpts // 2)
    span = (fhi - flo) or 1.0
    idx = np.clip(((x - flo) / span * nb).astype(int), 0, nb - 1)
    keep = np.zeros(n, dtype=bool)
    # FEW DISTINCT x (an IF-flatness sweep: 11 x, ~560 points each) would keep only 2 points per x -- 22 of 6,204 drawn, the cloud hidden.
    # Spend the spare budget: split each bucket into S stripes (row % S) and keep each stripe's min and max. The global min / max of a bucket are
    # still kept (each is the extreme of its own stripe); with >= nb occupied buckets S = 1 and nothing changes.
    occ = len(np.unique(idx))
    stripes = max(1, nb // max(1, occ))
    key = idx * stripes + (np.arange(n) % stripes)
    order = np.argsort(key, kind="stable")
    key_s = key[order]
    cuts = np.flatnonzero(np.diff(key_s)) + 1
    for block in np.split(order, cuts):
        yb = y[block]
        keep[block[yb.argmin()]] = True
        keep[block[yb.argmax()]] = True
    xs = x[keep]
    ys = y[keep]
    o = np.argsort(xs, kind="stable")
    return xs[o].tolist(), ys[o].tolist()


app = Flask(__name__)
DS: DataSet | None = None

_PAGE = r"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>PADB Viewer</title>
<script src="/plotly.js"></script>
<style>
 body{font:13px system-ui,Segoe UI,sans-serif;margin:0;background:#f7f7f8;color:#222}
 header{background:#fff;color:#222;padding:6px 14px;font-weight:600;display:flex;align-items:center;gap:14px;border-bottom:3px solid #e8002d}
 header .kslogo{height:28px;width:auto}
 header .apptitle{font-size:15px;letter-spacing:.02em;color:#333}
 #bar{padding:8px 14px;background:#fff;border-bottom:1px solid #ddd;display:flex;
      gap:16px;align-items:center;flex-wrap:wrap}
 #bar label{font-size:12px}
 input[type=number]{width:90px}
 #status{margin-left:auto;color:#666;font-size:12px}
 #plot{height:calc(100vh - 96px)}   /* superseded by the flex layout below */
 .sitebox{display:inline-flex;gap:8px;align-items:center}
 #condrow{display:none;padding:5px 14px;background:#fffdf7;border-bottom:1px solid #ddd;font-size:12px;align-items:center;flex-wrap:wrap;gap:6px}
 .dd-wrap{position:relative;display:inline-block}
 .dd-btn{font-size:13px;padding:3px 10px;border:1px solid #bbb;border-radius:3px;cursor:pointer;background:#fff;white-space:nowrap}
 .dd-btn:hover{background:#e8e8e8}
 .dd-btn.narrowed{border-color:#0066cc;background:#eaf3ff}
 .dd-panel{display:none;position:absolute;top:calc(100% + 3px);left:0;z-index:200;background:#fff;border:1px solid #ccc;border-radius:4px;box-shadow:0 4px 12px rgba(0,0,0,.15);min-width:160px;max-height:280px;overflow-y:auto;padding:6px 8px}
 .dd-panel.open{display:block}
 .dd-item{display:block;padding:2px 0;cursor:pointer;white-space:nowrap;font-size:13px}
 .dd-div{margin:4px 0;border:none;border-top:1px solid #eee}
 .dd-badge{font-size:11px;background:#0066cc;color:#fff;border-radius:10px;padding:1px 6px;margin-right:2px;display:none}
 .dd-badge.active{display:inline}
 /* Same look as the custom (padb_v2) pages: Arial, grey rounded control bars, bordered buttons and inputs. */
 html{overflow-y:scroll}
 body{font-family:Arial,sans-serif;background:#fff;color:#000;padding:8px 8px 0}
 header{border-radius:6px 6px 0 0}
 #bar,#condrow,#condpanel,#limedit,#fltedit,#segbar,#bandedit,#viewbar,#bandbar{background:#f0f2f5 !important;border:0 !important;border-radius:6px;margin-bottom:4px;padding:8px 14px !important;font-size:13px !important}
 #limedit,#fltedit,#bandedit,#condpanel{background:#fff !important;border:1px solid #ddd !important}
 #bar{gap:10px}
 #bar label,#segbar,#viewbar,#bandbar{font-size:13px}
 #viewwrap{border-top:0 !important;margin-top:4px}
 button{font-family:inherit;font-size:13px;padding:3px 10px;border:1px solid #bbb;border-radius:3px;cursor:pointer;background:#fff}
 button:hover{background:#e8e8e8}
 select,input[type=number],input[type=text]{font-family:inherit;font-size:13px;padding:2px 4px;border:1px solid #bbb;border-radius:3px;background:#fff}
 input[type=number]{width:72px}
 /* One screen: the page is a full-height column. The control rows keep their natural height (they wrap), the plot takes
    all that is left, never less than 360 px (a very small window then scrolls, instead of squashing the plot). */
 body{display:flex;flex-direction:column;min-height:100vh;box-sizing:border-box}
 body>*{flex:none}
 #plot{flex:1 1 0;height:auto;min-height:360px;overflow:hidden}
</style></head><body>
<header><img class="kslogo" alt="Keysight" src="__LOGO__"><span class="apptitle">PADB Viewer</span> <span id="ttl" style="font-weight:400;color:#555;font-size:13px"></span>
  <a href="#" id="memlink" onclick="memEdit();return false" style="float:right;font-size:12px;font-weight:400;color:#06c;margin-right:14px" title="How much memory this viewer and the conversions may use. Auto = what is free. Click to set a fixed budget in GB (saved in padb_config.json, shared with the web app)."></a></header>
<div id="bar">
  <span><b id="xlbl">x</b> min <input type="number" id="flo" step="any"></span>
  <span>max <input type="number" id="fhi" step="any"></span>
  <span>max points <input type="number" id="maxpts" value="4000" step="500"></span>
  <span class="dd-wrap" id="sitewrap" style="display:none"><button class="dd-btn" id="sitebtn" onclick="ddSimple('site',event)" title="Show only some sites -- in the plot AND in every band view. A dropdown: click outside it to close.">Site &#9662;</button>
    <div class="dd-panel" id="ddp_site" onclick="event.stopPropagation()" style="min-width:200px;max-height:60vh"></div></span>
  <span class="dd-wrap" id="tempwrap" style="display:none"><button class="dd-btn" id="tempbtn" onclick="ddSimple('temp',event)" title="Show only some test temperatures (from the Test Step column) -- in the plot AND in every band view. A dropdown: click outside it to close.">Temperature &#9662;</button>
    <div class="dd-panel" id="ddp_temp" onclick="event.stopPropagation()" style="min-width:200px;max-height:60vh"></div></span>
  <span class="dd-wrap" id="serwrap" style="display:none"><button class="dd-btn" id="serbtn" onclick="toggleSer(event)"
    title="Show only some serial numbers (units) -- in the plot AND in every band view you open. A dropdown: click outside it to close.">Serial Number &#9662;</button>
  <div class="dd-panel" id="serpanel" onclick="event.stopPropagation()" style="min-width:300px;max-width:520px;max-height:60vh"></div></span>
  <label id="limbox" style="display:none" title="Draw the spec/limit line(s) from the data's Upper/Lower Limit columns (a step where the limit changes along x). Display only -- the limit shown is the first one in file order at each x."><input type="checkbox" id="showlim" onchange="update()"> Show limits</label>
  <button id="limbtn" onclick="toggleLimEdit()" title="Override the data's Upper/Lower Limit over x-ranges. Changes the limit line, Passing/Failing and every band view; never the parquet. Saved to a limits file beside the data.">Edit limits</button>
  <span id="limflag" style="display:none;color:#b26a00;font-weight:600" title="The limits shown and used for pass/fail come from your override file, not (only) from the data."></span>
  <span class="dd-wrap" id="grpwrap"><button id="grpbtn" class="dd-btn" onclick="toggleGrp(event)"
    title="Colour/split the overview points by Site, Serial Number, Temperature or any condition. Display only -- does not filter. A dropdown: click outside it to close.">Group by &#9662;</button>
  <div class="dd-panel" id="grppanel" onclick="event.stopPropagation()" style="min-width:430px;max-width:640px;max-height:70vh;font-size:12px"></div></span>
  <label title="The legend lists one entry per group. Auto hides it when there are more than 12 groups (it would cover the plot); hover a point to see its group. 'on' always shows it -- a scrollable list at the right of the plot."><select id="legsel" onchange="update()"><option value="auto">Legend: auto</option><option value="on">Legend: on</option><option value="off">Legend: off</option></select></label>
  <label title="Where the legend goes when it is shown. Right = a scrollable list at the right of the plot. Below = a horizontal block under the plot, which gives the data the full width (useful when there are many groups)."><select id="legpos" onchange="update()"><option value="right">Legend position: right</option><option value="below">Legend position: below</option></select></label>
  <button id="fltbtn" onclick="toggleFltEdit()" style="display:none" title="Choose which conditions are offered as filters, in what order and under what names -- including ones the automatic rules hide (single-valued, serial-like, many values). A condition that is not offered puts no restriction on the data.">Edit filters</button>
  <button id="condbtn" onclick="toggleConds()" style="display:none"
    title="Filter by condition (every Key: value in the Group text). Unticking a value hides those points in the plot AND in the band views.">Conditions &#9662;</button>
  <span class="sitebox" id="pfbox" title="Filter the overview points by pass/fail against each point's own limit. Failing = crosses a present limit; Passing = everything else (pass + no-limit). Needs a limit column in the data.">
    Show:
    <label><input type="radio" name="pf" value="all" checked onchange="update()">All</label>
    <label><input type="radio" name="pf" value="pass" onchange="update()">Passing</label>
    <label><input type="radio" name="pf" value="fail" onchange="update()">Failing</label></span>
  <button onclick="update()">Update</button>
  <button onclick="resetFilters()" title="Clear every filter: conditions, serials, sites, temperatures and Show (pass/fail) go back to everything. The x window and Group by are kept -- use Full range (Segment step bar) for the x window.">Reset</button>
  <button onclick="exportFilter()" title="Save the current filter (conditions, sites, temperatures, window, pass/fail) as a file the HTML pages can import (their lock bar -> Import), or another viewer.">Export filter</button>
  <button id="expdata" onclick="exportData()" title="Save EVERY row of the filtered population in the current x window (all original columns) as a CSV file -- what the plot, counts and band views are filtered to, not the decimated points drawn.">Export data (CSV)</button>
  <button onclick="document.getElementById('filein').click()" title="Apply a filter file exported from an HTML page's lock bar or from another viewer. Conditions or values that do not exist in this dataset are skipped (and listed).">Import filter</button>
  <input type="file" id="filein" accept=".json,application/json" style="display:none" onchange="importFilter(this.files[0]);this.value=''">
  <button onclick="resetAll()" title="Clear every saved filter/window/group-by choice for this dataset and reload the defaults">Reset all</button>
  <span id="status"></span>
</div>
<div id="limedit" style="display:none;padding:6px 14px;background:#fff6f0;border-bottom:1px solid #ddd;font-size:12px"></div>
<div id="nogl_note" style="display:none;padding:6px 14px;background:#fff8e1;border-bottom:1px solid #e0b000;font-size:12px"></div>
<div id="fltedit" style="display:none;padding:6px 14px;background:#f4f8ff;border-bottom:1px solid #ddd;font-size:12px"></div>
<div id="condrow"></div>
<div id="condpanel" style="display:none;padding:6px 14px;background:#fffaf0;border-bottom:1px solid #ddd;font-size:12px"></div>
<div id="segbar" style="padding:6px 14px;background:#f6f6ff;border-bottom:1px solid #ddd;font-size:12px">
  <b title="Step the frequency window through segments to minimize the data shown -- by named band, or by each spec/limit 'stair' (contiguous frequencies with a constant limit).">Segment step:</b>
  <select id="segbasis" onchange="_segChanged()">
    <option value="spec">Spec/limit stairs</option>
    <option value="band">Named bands</option>
    <option value="limit">Limit curves</option>
    <option value="spec_c">Spec curves</option>
    <option value="unc">Uncertainty curves</option>
  </select>
  <label id="segautobox" style="display:none" title="Curve steps only. ON: stepping to a limit / spec / uncertainty curve also sets the Site, Temperature and condition filters to the conditions that carry that line (the x window follows the line). If the filters cannot select exactly those conditions the step says how many others are included. OFF: only the x window moves and your filters stay as they are."><input type="checkbox" id="segauto" onchange="_segAutoChanged()"> Auto: set filters to this line's conditions</label>
  <span id="exactchip" style="display:none;background:#e6f2e6;border:1px solid #6a6;border-radius:10px;padding:1px 8px;font-size:12px" title="The plot, counts, tables and band views are filtered to EXACTLY the conditions that carry this curve (an exact condition list, finer than the Site / Temperature / condition boxes can express). Click x to drop it."></span>
  <button onclick="_segStep(-1)">&#9664;&nbsp;Prev</button>
  <button onclick="_segStep(1)">Next&nbsp;&#9654;</button>
  <button onclick="resetView()" title="Open the x window to the full range (filters kept)">Full range</button>
  <button onclick="toggleBandEdit()" title="Add / rename / re-range the named bands live. Saved to the band file shared with the HTML builds.">Edit bands</button>
  <span id="seginfo" style="color:#888"></span>
</div>
<div id="bandedit" style="display:none;padding:6px 14px;background:#f6fff6;border-bottom:1px solid #ddd;font-size:12px"></div>
<div id="viewbar" style="padding:6px 14px;background:#eef4ff;border-bottom:1px solid #ddd;font-size:12px">
  <b>Band view</b> <span style="color:#888">(the full interactive plot, with all filters, for the current x-range):</span>
  <span id="viewbtns"></span>
  <label style="margin-left:10px" title="Full render embeds every point -- enables Show-points, live serial/Y re-filtering, and the Site Population Check, but is slower and larger. Off (default) = fast lite render: exact boxes/stats/outliers, no per-point overlay.">
    <input type="checkbox" id="fullrender"> Full render (all points / Site check &mdash; slower)</label>
  <label id="forcelabel" onmouseenter="forceEstimate()" style="margin-left:10px" title="A band over the row cap normally gets a 'band too large' page instead of a plot. Tick this to render it anyway -- it can take a long time and a lot of memory. Not remembered: it is off again next time you open the viewer."><input type="checkbox" id="forcerender"> Render even if too large</label>
</div>
<div id="bandbar" style="padding:6px 14px;background:#f0f6ff;border-bottom:1px solid #ddd;display:none;font-size:12px">
  <b>Bands:</b> <span id="bands"></span>
</div>
<div id="plot"></div>
<div id="viewwrap" style="display:none;border-top:2px solid #0066cc;margin-top:6px">
  <div style="padding:6px 14px;background:#eef4ff;font-size:12px">
    <b id="vtitle">Band view</b> <span id="vstatus" style="color:#666"></span>
    <button onclick="document.getElementById('viewwrap').style.display='none'" style="float:right">Close</button>
    <button id="savebtn" onclick="saveView()" style="float:right;margin-right:8px"
      title="Save this band view as ONE html file (plotting library included) beside the parquet, so it opens from a share with no server. It is a snapshot of what you see now: the main page's window and filters, plus the settings you changed inside the plot (its filters, zoomed x range, table view), so a colleague opens it where you stopped.">Save view</button>
    <button id="drillbtn" onclick="drillInto()" style="float:right;margin-right:8px"
      title="Drill into this plot's current x window: the main page's window becomes what you have zoomed to in this plot, and this plot is rebuilt from the main data for just that window (so its filters, bands and statistics describe only it). Use Back to return to the previous window.">Re-split from what is shown</button>
    <button id="drillback" onclick="drillBack()" style="float:right;margin-right:8px;display:none"
      title="Return to the window before the last drill.">Back (previous window)</button>
    <span id="savemsg" style="float:right;margin-right:10px;color:#060"></span>
  </div>
  <div style="position:relative">
    <div id="vbusy" style="display:none;position:absolute;inset:0;z-index:5;background:rgba(247,247,248,.92);
      display:none;flex-direction:column;align-items:center;justify-content:center;
      font:14px system-ui,Segoe UI,sans-serif;color:#333">
      <div style="width:40px;height:40px;border:4px solid #cfe0f5;border-top-color:#0066cc;border-radius:50%;
        animation:vspin .8s linear infinite;margin-bottom:12px"></div>
      <div id="vbusytxt">Loading plot data&hellip;</div></div>
    <iframe id="vframe" style="width:100%;height:78vh;border:0"></iframe>
  </div>
</div>
<style>@keyframes vspin{to{transform:rotate(360deg)}}</style>
<script>
let META=null;
// Is WebGL usable here? (Managed Edge often blocklists it; Plotly scattergl then shows "WebGL is not supported".)
// "?nogl=1" in the page URL forces "no", to test the fallback on a machine that has WebGL.
function webglOk(){
  if(webglOk._v!==undefined) return webglOk._v;
  let ok=false;
  try{ if(!/[?&]nogl=1/.test(location.search||'')){ const c=document.createElement('canvas'); ok=!!(c.getContext('webgl2')||c.getContext('webgl')||c.getContext('experimental-webgl')); } }catch(e){ ok=false; }
  webglOk._v=ok; return ok;
}
async function boot(){
  META = await (await fetch('/api/meta')).json();
  document.getElementById('ttl').textContent = ' -- '+META.parquet+'  ('+META.rows.toLocaleString()+' rows, '+META.n_serials+' serials)';
  document.getElementById('xlbl').textContent = META.x_label;
  document.getElementById('flo').value = META.x_min;
  document.getElementById('fhi').value = META.x_max;
  // Pass/fail filter needs a limit column; gray it out (and default the segment stepper to
  // named bands) when the data carries none.
  if(!META.has_limits){
    document.querySelectorAll('input[name="pf"]').forEach(function(r){ if(r.value!=='all'){ r.disabled=true; }});
    var pfb=document.getElementById('pfbox'); if(pfb){ pfb.style.opacity='0.5'; pfb.title='No per-point limit in this data -- pass/fail filtering is unavailable.'; }
    var sbsel=document.getElementById('segbasis'); if(sbsel){ sbsel.querySelector('option[value="spec"]').disabled=true; sbsel.value='band'; }
  }
  if(META.band_axis){   // the bands select a CONDITION's values, not x-windows: the window stepper has no named bands to walk
    var sbx=document.getElementById('segbasis');
    if(sbx){ var ob=sbx.querySelector('option[value="band"]'); if(ob){ ob.disabled=true; ob.title='The band file names a condition axis ('+META.band_axis.axis+'): use the Bands buttons.'; }
      if(sbx.value==='band'&&META.has_limits) sbx.value='spec'; }
  }
  (function(){   // curve steps exist only for the kinds this data can draw (limit needs a limit column; spec / uncertainty need those columns)
    var ck=META.curve_kinds||[], sb=document.getElementById('segbasis');
    [['limit','limit'],['spec_c','spec'],['unc','unc']].forEach(function(p){
      var o=sb&&sb.querySelector('option[value="'+p[0]+'"]'); if(o&&ck.indexOf(p[1])<0){ o.disabled=true; o.style.display='none'; } });
    var ab=document.getElementById('segautobox'); if(ab&&ck.length) ab.style.display='';
  })();
  buildSimpleDD('site',META.sites||[],'Site');
  // Temperature filter (only meaningful with >1 temp) -- read from the real Test Step
  // column in the parquet, so it's reliable.
  if(META.temps && META.temps.length>1) buildSimpleDD('temp',META.temps,'Temperature');
  buildSliders();
  buildConds(); buildGrp(); buildSerials();
  if((META.all_dims||[]).length){ document.getElementById('fltbtn').style.display=''; }
  if(META.has_limits||(META.curve_kinds||[]).length){ document.getElementById('limbox').style.display=''; }
  await loadState();   // restore the last filters/window/group-by for THIS dataset (Reset all clears it)
  // Band-view buttons render the full interactive view for the current x-range.
  // the view list comes from the server (padb_viewsel); env_coverage/distribution only for
  // multi-temp data (they need a Room baseline + non-Room) -- matches the html build's
  // auto view-selection, which omits them for Room-only.
  var vbtns=META.views||[];   // from padb_viewsel via /api/meta: the same views the standard build offers for this data
  var vb=document.getElementById('viewbtns');
  vbtns.forEach(function(v){ var b=document.createElement('button'); b.textContent=v[1];
    b.style.marginRight='6px'; b.onclick=function(){_liteOverride=null;openView(v[0]);}; vb.appendChild(b); });
  buildBands();
  refreshLimitUI();
  update();
}
// --- State persistence (browser localStorage, per dataset). Saves what the user narrowed
//     (window, sites/temps/conditions as the UNTICKED values so new values default on, group-by,
//     pass/fail, limits, segment basis+index) so a reload / revisit shows the same slice.
//     "Reset all" clears it. Every access is try/catch: private windows / blocked storage must
//     never break the page. ----------------------------------------------------------------
function _stKey(){ return 'padb_viewer_state:'+(META.parquet||'')+':'+META.rows; }
function saveState(){
  try{
    var unc=function(sel){ return [...document.querySelectorAll(sel)].filter(function(c){return !c.checked;}).map(function(c){return c.value;}); };
    var conds={};
    document.querySelectorAll('.condchk').forEach(function(c){
      if(!c.checked){ var k=c.getAttribute('data-dim'); (conds[k]=conds[k]||[]).push(c.value); } });
    var o={flo:document.getElementById('flo').value, fhi:document.getElementById('fhi').value,
      maxpts:document.getElementById('maxpts').value,
      sites_off:unc('.sitechk'), temps_off:unc('.tempchk'), serials_off:unc('.serchk'), conds_off:conds,
      by:selectedBy(), leg:document.getElementById('legsel').value, legpos:document.getElementById('legpos').value, lim:document.getElementById('showlim').checked,
      pf:(document.querySelector('input[name="pf"]:checked')||{}).value||'all',
      segbasis:document.getElementById('segbasis').value, segIdx:_segIdx, segauto:document.getElementById('segauto').checked,
      full:document.getElementById('fullrender').checked};
    localStorage.setItem(_stKey(), JSON.stringify(o));
  }catch(e){}
}
async function loadState(){
  try{
    var o=JSON.parse(localStorage.getItem(_stKey())||'null'); if(!o) return;
    var has=function(a,v){ return (a||[]).indexOf(v)>=0; };
    if(o.flo!==''&&o.flo!=null) document.getElementById('flo').value=o.flo;
    if(o.fhi!==''&&o.fhi!=null) document.getElementById('fhi').value=o.fhi;
    if(o.maxpts) document.getElementById('maxpts').value=o.maxpts;
    document.querySelectorAll('.sitechk').forEach(function(c){ c.checked=!has(o.sites_off,c.value); });
    document.querySelectorAll('.tempchk').forEach(function(c){ c.checked=!has(o.temps_off,c.value); });
    if(o.serials_off){ document.querySelectorAll('.serchk').forEach(function(c){ c.checked=!has(o.serials_off,c.value); }); syncSer(); }
    document.querySelectorAll('.condchk').forEach(function(c){
      c.checked=!has((o.conds_off||{})[c.getAttribute('data-dim')], c.value); });
    syncCondRow();
    if(o.by){ document.querySelectorAll('.grpchk').forEach(function(c){ c.checked=has(o.by,c.value); }); }
    if(o.leg){ var _ls=document.getElementById('legsel'); if(_ls.querySelector('option[value="'+o.leg+'"]')) _ls.value=o.leg; }
    if(o.legpos){ var _lp=document.getElementById('legpos'); if(_lp.querySelector('option[value="'+o.legpos+'"]')) _lp.value=o.legpos; }
    if(META.has_limits){ document.getElementById('showlim').checked=!!o.lim;
      var r=document.querySelector('input[name="pf"][value="'+o.pf+'"]'); if(r&&!r.disabled) r.checked=true; }
    document.getElementById('fullrender').checked=!!o.full;
    document.getElementById('segauto').checked=!!o.segauto;
    var sb=document.getElementById('segbasis'), opt=sb.querySelector('option[value="'+o.segbasis+'"]');
    if(opt&&!opt.disabled){ sb.value=o.segbasis; }
    await _segLoad(true);
    if(o.segIdx>=0 && o.segIdx<_segs.length){
      _segIdx=o.segIdx; var s=_segs[_segIdx];
      document.getElementById('seginfo').textContent='segment '+(_segIdx+1)+'/'+_segs.length+
        (s.name?(' ('+s.name+')'):'')+': '+fmtRange(s.lo,s.hi)+_segSpecStr(s);
    }
  }catch(e){}
}
function resetAll(){ try{ localStorage.removeItem(_stKey()); }catch(e){} location.reload(); }
// ---- readable x values: a frequency axis is shown in the unit that keeps the number between 1 and 1000 (9 kHz, 8 MHz, 26 GHz);
// any other axis keeps its own unit. Display only -- the boxes, the band file and every query stay in the data's unit.
var _HZ={Hz:1,kHz:1e3,MHz:1e6,GHz:1e9,THz:1e12};
function fmtX(v,unit){
  v=+v; var u=(typeof unit==='string')?unit:(META.x_unit||'');   // a unit is only ever a string (so .map(fmtX) cannot pass the index in)
  if(!isFinite(v)) return String(v);
  if(!(u in _HZ)) return String(parseFloat(v.toPrecision(10)))+(u?' '+u:'');
  var hz=v*_HZ[u], a=Math.abs(hz);
  if(a===0) return '0 '+u;
  var best='Hz'; ['Hz','kHz','MHz','GHz','THz'].forEach(function(k){ if(a>=_HZ[k]*0.9999995) best=k; });
  return String(parseFloat((hz/_HZ[best]).toPrecision(6)))+' '+best;
}
function fmtRange(lo,hi,unit){ return fmtX(lo,unit)+' – '+fmtX(hi,unit); }
function buildBands(){
  const bb=document.getElementById('bands'); bb.innerHTML='';
  const bar=document.getElementById('bandbar');
  if(!(META.bands && META.bands.length)){ bar.style.display='none'; return; }
  const slow=META.slow_band_rows||25000;
  const ax=META.band_axis||null;     // a band file that names a CONDITION (the RF carrier): its bands select that condition's values
  const bu=ax?ax.unit:undefined;
  if(ax){ bb.insertAdjacentHTML('beforeend','<span style="color:#555;margin-right:6px" title="These bands select values of the condition '+
    String(ax.axis).replace(/"/g,'&quot;')+' (not a window of the x-axis).">'+String(ax.axis).replace(/</g,'&lt;')+':</span>'); }
  META.bands.forEach((b,i)=>{
    const btn=document.createElement('button');
    const n=(META.band_counts&&META.band_counts[i])||b.count||0;
    const heavy=!ax&&n>slow;
    btn.textContent=b.name+' '+fmtRange(b.lo,b.hi,bu)+(n?(' ('+n.toLocaleString()+(heavy?' ⚠':'')+')'):' (0)');
    btn.title=ax?(n?('Select '+ax.axis+' = '+b.values.join(', ')+'  ('+n.toLocaleString()+' points)')
                   :('No value of '+ax.axis+' lies in '+fmtRange(b.lo,b.hi,bu)+' -- nothing to show, so this band is greyed out'))
      :(n?('Set range to '+fmtRange(b.lo,b.hi)+
      '  ('+n.toLocaleString()+' points'+(heavy?' -- band views may load slowly':'')+')')
      :('No points of this data lie in '+fmtRange(b.lo,b.hi)+' -- nothing to show, so this band is greyed out'));
    if(heavy) btn.style.color='#b26a00';
    btn.style.marginRight='6px';
    if(!n){ btn.disabled=true; btn.classList.add('band-empty'); btn.style.opacity='0.45'; btn.style.cursor='not-allowed'; }
    else btn.onclick=ax?(()=>setCarrierBand(i)):(()=>setBand(b.wlo!=null?b.wlo:b.lo,b.whi!=null?b.whi:b.hi));   // the band's real window: first..last point with lo <= x < hi
    bb.appendChild(btn);
  });
  if(META.slow_band_warn){
    bb.insertAdjacentHTML('beforeend',
      '<span style="color:#b26a00;font-size:12px;margin-left:8px">⚠ largest band ~'+
      (META.max_band_rows||0).toLocaleString()+' points; band views may load slowly</span>');
  }
  bar.style.display='block';
}
// --- Live band editor: edit name / lo / hi, Apply saves the shared band file and everything
//     (buttons, counts, the Named-bands stepper) follows without a restart. -----------------
function toggleBandEdit(){
  var p=document.getElementById('bandedit');
  if(p.style.display==='none'||!p.style.display){ renderBandEdit(META.bands||[]); p.style.display='block'; }
  else p.style.display='none';
}
function _beRow(b){
  var nm=String(b.name==null?'':b.name).replace(/"/g,'&quot;');
  return '<tr class="berow"><td><input class="be_name" type="text" value="'+nm+'" style="width:190px"></td>'+
    '<td><input class="be_lo" type="number" step="any" value="'+(b.lo==null?'':b.lo)+'"></td>'+
    '<td><input class="be_hi" type="number" step="any" value="'+(b.hi==null?'':b.hi)+'"></td>'+
    '<td><a href="#" onclick="this.closest(\'tr\').remove();return false" title="Remove this band">delete</a></td></tr>';
}
function renderBandEdit(bands){
  var p=document.getElementById('bandedit');
  var _ax=META.band_axis||null;
  p.innerHTML='<b>Named bands</b> <span style="color:#666">('+(_ax?(String(_ax.axis)+' in '+(_ax.unit||'its own unit')+' -- these bands select values of that condition'):('x in '+(META.x_unit||'data units')))+'; edges are inclusive. '+
    'Apply saves <code>'+'the band file'+'</code> used by the HTML builds too)</span>'+
    '<table id="betbl" style="margin:4px 0"><tr><th align="left">Name</th><th align="left">'+(_ax?_ax.axis:(META.x_label||'x'))+' min</th><th align="left">max</th><th></th></tr>'+
    bands.map(_beRow).join('')+'</table>'+
    '<button onclick="beAdd()">Add band</button> <button onclick="beApply()" style="font-weight:600">Apply</button> '+
    '<button onclick="renderBandEdit(META.bands||[])">Revert</button> <button onclick="toggleBandEdit()">Close</button> '+
    '<span id="bemsg" style="margin-left:8px"></span>';
}
function beAdd(){
  var t=document.getElementById('betbl'); t.insertAdjacentHTML('beforeend',_beRow(META.band_axis?{name:'New band',lo:META.band_axis.vmin,hi:META.band_axis.vmax}:{name:'New band',lo:META.x_min,hi:META.x_max}));
}
function beRead(){
  return [...document.querySelectorAll('#betbl .berow')].map(function(r){
    return {name:r.querySelector('.be_name').value, lo:r.querySelector('.be_lo').value, hi:r.querySelector('.be_hi').value}; });
}
async function beApply(){
  var msg=document.getElementById('bemsg'); msg.style.color='#666'; msg.textContent='saving...';
  var r, j;
  try{
    r=await fetch('/api/bands',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({bands:beRead()})});
    j=await r.json();
  }catch(e){ msg.style.color='#c00'; msg.textContent='could not reach the server'; return; }
  if(!j.ok){ msg.style.color='#c00'; msg.textContent=j.error||'rejected'; return; }
  ['bands','band_axis','band_counts','max_band_rows','band_cap','slow_band_warn'].forEach(function(k){ META[k]=j[k]; });
  buildBands();
  _segIdx=-1; await _segLoad(true);
  renderBandEdit(META.bands);
  var m2=document.getElementById('bemsg'); m2.style.color='#060'; m2.textContent='saved '+META.bands.length+' band(s) -> '+j.path;
}
// --- Live limit-override editor. Rows = x-range + upper and/or lower limit. A blank side keeps
//     the DATA's own value for that side; rows outside every range keep the data's limits; where
//     ranges overlap or share an edge the LATER row wins (per side). Display + pass/fail + band
//     views follow on Apply; the parquet is never modified. -------------------------------------
function refreshLimitUI(){
  var has=!!META.has_limits, n=(META.limits||[]).length;
  document.getElementById('limbox').style.display=has?'':'none';
  document.querySelectorAll('input[name="pf"]').forEach(function(r){ r.disabled=!has&&r.value!=='all'; });
  var pfb=document.getElementById('pfbox'); if(pfb){ pfb.style.opacity=has?'1':'0.5'; }
  var so=document.getElementById('segbasis').querySelector('option[value="spec"]'); if(so) so.disabled=!has;
  var f=document.getElementById('limflag');
  f.style.display=n?'':'none'; f.textContent=n?('limit overrides ACTIVE ('+n+' range'+(n>1?'s':'')+')'):'';
}
function toggleLimEdit(){
  var p=document.getElementById('limedit');
  if(p.style.display==='none'||!p.style.display){ renderLimEdit(META.limits||[]); p.style.display='block'; }
  else p.style.display='none';
}
function _leRow(e){
  var v=function(x){ return x==null?'':x; };
  return '<tr class="lerow"><td><input class="le_lo" type="number" step="any" value="'+v(e.lo)+'"></td>'+
    '<td><input class="le_hi" type="number" step="any" value="'+v(e.hi)+'"></td>'+
    '<td><input class="le_up" type="number" step="any" value="'+v(e.upper)+'" placeholder="(data)"></td>'+
    '<td><input class="le_lw" type="number" step="any" value="'+v(e.lower)+'" placeholder="(data)"></td>'+
    '<td><input class="le_note" type="text" value="'+String(e.note||'').replace(/"/g,'&quot;')+'" style="width:150px"></td>'+
    '<td><a href="#" onclick="this.closest(\'tr\').remove();return false" title="Remove this range">delete</a></td></tr>';
}
function renderLimEdit(list){
  var p=document.getElementById('limedit');
  p.innerHTML='<b>Limit overrides</b> <span style="color:#666">(x in '+(META.x_unit||'data units')+'; edges inclusive; '+
    'a blank limit keeps the data\'s own value on that side; later row wins where ranges overlap; '+
    'overrides the limit line, Passing/Failing and the band views &mdash; never the parquet)</span>'+
    '<table id="letbl" style="margin:4px 0"><tr><th align="left">'+(META.x_label||'x')+' min</th><th align="left">max</th>'+
    '<th align="left">Upper limit</th><th align="left">Lower limit</th><th align="left">Note</th><th></th></tr>'+
    list.map(_leRow).join('')+'</table>'+
    '<button onclick="leAdd()">Add range</button> <button onclick="leApply()" style="font-weight:600">Apply</button> '+
    '<button onclick="renderLimEdit(META.limits||[])">Revert</button> '+
    '<button onclick="leClear()" title="Remove every override: back to the data\'s own limits">Clear all</button> '+
    '<button onclick="toggleLimEdit()">Close</button> <span id="lemsg" style="margin-left:8px"></span>';
}
function leAdd(){ document.getElementById('letbl').insertAdjacentHTML('beforeend',_leRow({lo:META.x_min,hi:META.x_max,upper:'',lower:''})); }
function leRead(){
  return [...document.querySelectorAll('#letbl .lerow')].map(function(r){
    return {lo:r.querySelector('.le_lo').value, hi:r.querySelector('.le_hi').value,
            upper:r.querySelector('.le_up').value, lower:r.querySelector('.le_lw').value,
            note:r.querySelector('.le_note').value}; });
}
async function _lePost(list){
  var msg=document.getElementById('lemsg'); msg.style.color='#666'; msg.textContent='saving...';
  var j;
  try{
    var r=await fetch('/api/limits',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({limits:list})});
    j=await r.json();
  }catch(e){ msg.style.color='#c00'; msg.textContent='could not reach the server'; return; }
  if(!j.ok){ msg.style.color='#c00'; msg.textContent=j.error||'rejected'; return; }
  META.limits=j.limits; META.has_limits=j.has_limits;
  _specCache=null; refreshLimitUI();
  if(document.getElementById('segbasis').value==='spec'){ _segIdx=-1; await _segLoad(true); }
  update();
  if(_curView && document.getElementById('viewwrap').style.display!=='none') openView(_curView);
  renderLimEdit(META.limits);
  var m2=document.getElementById('lemsg'); m2.style.color='#060';
  m2.textContent=(META.limits.length?('saved '+META.limits.length+' range(s)'):'overrides cleared')+' -> '+j.path;
}
function leApply(){ return _lePost(leRead()); }
function leClear(){ return _lePost([]); }
// A band on a CONDITION axis: tick exactly that band's values of the condition (all other values off), through the same
// checkboxes the Conditions dropdown uses, so the plot, the counts and every band view you open follow.
function setCarrierBand(i){
  var ax=META.band_axis, b=(META.bands||[])[i]; if(!ax||!b) return;
  var on={}; (b.values||[]).forEach(function(v){ on[String(v)]=true; });
  document.querySelectorAll('.condchk[data-dim="'+ax.dim_id+'"]').forEach(function(c){ c.checked=!!on[c.value]; });
  syncCondRow(); update();
}
function setBand(lo,hi){
  document.getElementById('flo').value=lo;
  document.getElementById('fhi').value=hi;
  update();
}
async function memLoad(){
  try{ const d=await (await fetch('/api/memory-budget')).json(); const l=document.getElementById('memlink'); if(!l) return;
       l.textContent='Memory: '+(d.gb?(d.gb+' GB'+(d.source==='env'?' (env)':'')):'Auto')+(d.avail_gb!=null?(' ('+d.avail_gb+' GB free)'):''); return d; }catch(e){}
}
async function memEdit(){
  const d=await memLoad(); if(!d) return;
  const v=prompt('Memory budget in GB (between '+d.min_gb+' and '+d.max_gb+'). Leave blank for Auto (use what is free).'+(d.source==='env'?'\nNote: the PADB_MAX_LOAD_GB environment variable is set and takes precedence.':''), d.config_gb||'');
  if(v===null) return;
  const r=await fetch('/api/memory-budget',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({gb:v.trim()===''?null:Number(v)})});
  const j=await r.json(); if(!r.ok||j.ok===false){ alert(j.error||'could not save'); return; }
  memLoad();
}
memLoad();
// --- Segment stepper: jump the x-window to each segment (named band or spec/limit stair),
//     minimizing the data shown per step. Spec segments come from /api/segments. ----------
let _segs=[], _segIdx=-1, _segBase=null, _segHidden=0;
function _curveKind(basis){ return basis==='limit'?'limit':basis==='spec_c'?'spec':basis==='unc'?'unc':null; }
function _kindWord(k){ return k==='unc'?'uncertainty':k; }
var _basisWasCurve=false, _exactKeys=null, _exactLabel='';
function _setExact(keys,label,ncond){
  _exactKeys=(keys&&keys.length)?keys:null; _exactLabel=label||'';
  var ch=document.getElementById('exactchip'); if(!ch) return;
  if(_exactKeys){ var n=(ncond!=null?ncond:_exactKeys.length); ch.innerHTML='Exact: '+n+' condition'+(n===1?'':'s')+' of '+_exactLabel+' <a href="#" onclick="_clearExact(true);return false" title="Drop the exact condition filter">&#10005;</a>'; ch.style.display=''; }
  else { ch.innerHTML=''; ch.style.display='none'; }
}
function _clearExact(redraw){ var had=!!_exactKeys; _setExact(null); if(had&&redraw) update(); }
// Changing the Segment-step basis while the filters and x window are still exactly what the last step left puts them back to what
// they were before stepping (David 2026-12-31: after a band / zoom step the x window stayed on that band when Spec / Limit steps were
// chosen again, without saying so, and Auto's narrowed conditions made the next curve list too short until Reset). Anything the user
// changed after the step is never touched.
var _segPre=null, _segPost=null;
function _segSpecNow(){ return JSON.stringify(currentSpec(+document.getElementById('flo').value,+document.getElementById('fhi').value)); }
function _segSnapPre(){ var now=_segSpecNow(); if(_segPre&&_segPost===now) return; _segPre=JSON.parse(now); }
function _segStamp(){ _segPost=_segSpecNow(); }
function _segRestorePre(){
  var pre=_segPre, ok=!!(pre&&_segPost&&_segSpecNow()===_segPost);
  _segPre=null; _segPost=null;
  if(!ok) return false;
  var keys=pre.keys; delete pre.keys;      // an exact-conditions list belongs to one curve step: never restored
  applySpecToUI(pre); return true;
}
async function _segChanged(){
  var _restored=_segRestorePre();
  _clearExact(false);   // an exact list belongs to one curve of one run: leaving / re-choosing the basis drops it
  // choosing a curve basis (or leaving one) changes which lines the plot draws, so redraw; the other bases only change what Prev/Next do
  await _segLoad(true);
  var isCurve=!!_curveKind(document.getElementById('segbasis').value);
  if(isCurve||_basisWasCurve){ if(isCurve) document.getElementById('showlim').checked=true; update(); }
  _basisWasCurve=isCurve;
}
async function _segLoad(reset){
  const basis=document.getElementById('segbasis').value, ck=_curveKind(basis);
  if(ck){
    // curve steps: one per distinct limit / spec / uncertainty curve of the CURRENT filters (the baseline is captured once per
    // stepping run, so Auto's own filter changes never shrink the list being stepped through)
    _segBase=currentSpec(META.x_min,META.x_max); _segHidden=0;
    try{ const r=await (await fetch('/api/curve_steps?kind='+ck+'&spec='+encodeURIComponent(JSON.stringify(_segBase)))).json();
         _segs=(r.curves||[]).map(function(c){ return {lo:c.lo_x,hi:c.hi_x,name:'',curve:c}; }); _segHidden=r.hidden||0; }catch(e){ _segs=[]; }
  } else if(basis==='band'){ _segs=(META.bands||[]).map(b=>({lo:(b.wlo!=null?b.wlo:b.lo),hi:(b.whi!=null?b.whi:b.hi),name:b.name})); }
  else { try{ const r=await (await fetch('/api/segments')).json(); _segs=(r.spec||[]); }catch(e){ _segs=[]; } }
  if(reset) _segIdx=-1;
  const info=document.getElementById('seginfo');
  info.textContent=_segs.length? (_segs.length+' '+(ck?(_kindWord(ck)+' curve'):basis==='band'?'band':'spec')+' step(s)'+(_segHidden?(' (+'+_segHidden+' more not listed: narrow the filters)'):'')+' -- Prev/Next to step')
    : ('no '+(ck?(_kindWord(ck)+' curves'):basis==='band'?'named bands (bands.json)':'per-point limit')+' to segment by');
  return _segs.length;
}
function _segValUnit(){
  // Pull a short unit out of the value label, e.g. "Power (dBc)" -> "dBc".
  var m=/\(([^)]+)\)\s*$/.exec(META.value_label||''); return m?m[1]:'';
}
function _segSpecStr(s){
  // Current spec/TLL limit(s) for this stair, so the user sees the value they're stepping to.
  if(s.hi_val==null && s.lo_val==null) return '';
  var u=_segValUnit(), parts=[];
  if(s.hi_val!=null) parts.push('Upper '+(+s.hi_val).toPrecision(5));
  if(s.lo_val!=null) parts.push('Lower '+(+s.lo_val).toPrecision(5));
  return '  |  spec/TLL: '+parts.join(', ')+(u?(' '+u):'');
}
async function _segStep(d){
  if(!_segs.length){ if(!(await _segLoad(true))) return; }
  _segSnapPre();
  _segIdx=(_segIdx + d + _segs.length) % _segs.length;
  const s=_segs[_segIdx];
  if(s.curve){ _curveStep(s); _segStamp(); return; }
  document.getElementById('flo').value=s.lo;
  document.getElementById('fhi').value=s.hi;
  document.getElementById('seginfo').textContent='segment '+(_segIdx+1)+'/'+_segs.length+
    (s.name?(' ('+s.name+')'):'')+': '+fmtRange(s.lo,s.hi)+
    _segSpecStr(s);
  _segStamp();
  update();
}
function _segAutoChanged(){ _clearExact(true); }
function _curveStep(s){
  // One curve: show it, move the x window to where it lives, and (Auto) set the filters to the conditions that carry it.
  var c=s.curve, ck=_curveKind(document.getElementById('segbasis').value), u=_segValUnit(), auto=document.getElementById('segauto').checked;
  var fmt=function(a){ var v=a.filter(function(z){return z!=null;}); if(!v.length) return ''; var lo=Math.min.apply(null,v), hi=Math.max.apply(null,v);
    return lo===hi?(+lo).toPrecision(5):((+lo).toPrecision(5)+' .. '+(+hi).toPrecision(5)); };
  var parts=[]; if(fmt(c.hi)) parts.push('Upper '+fmt(c.hi)); if(fmt(c.lo)) parts.push('Lower '+fmt(c.lo));
  var msg='';
  document.getElementById('showlim').checked=true;
  if(c.lo_x<c.hi_x){ document.getElementById('flo').value=c.lo_x; document.getElementById('fhi').value=c.hi_x; }
  if(auto){
    var b=_segBase||{}, sp={lo:+document.getElementById('flo').value, hi:+document.getElementById('fhi').value, pf:b.pf};
    sp.sites=(c.filter.sites||b.sites); sp.temps=(c.filter.temps||b.temps);
    var cd={}; Object.keys(b.conds||{}).forEach(function(k){ cd[k]=b.conds[k]; }); Object.keys(c.filter.conds||{}).forEach(function(k){ cd[k]=c.filter.conds[k]; });
    sp.conds=cd;
    // exact list (DuckDB engine, list complete): set BEFORE applySpecToUI, whose update() reads currentSpec()
    var exact=(META.engine==='duckdb'&&c.keys&&c.keys.length&&c.keys_total===c.keys.length);
    _setExact(exact?c.keys:null, _kindWord(ck)+' curve '+(_segIdx+1), c.n_conditions);
    applySpecToUI(sp);   // sets the controls and calls update()
    msg=exact?'  |  filtered to exactly these conditions':c.extra>0?('  |  filters include '+c.extra+' other condition'+(c.extra===1?'':'s')+' (they cannot select these exactly)'):'  |  filters select exactly these conditions';
  } else { msg='  |  filters unchanged (Auto is off)'; update(); }
  document.getElementById('seginfo').textContent=_kindWord(ck)+' curve '+(_segIdx+1)+'/'+_segs.length+': '+(parts.join(', ')||'')+(u?(' '+u):'')+
    '  |  '+c.n_conditions+' condition'+(c.n_conditions===1?'':'s')+', x '+fmtRange(c.lo_x,c.hi_x)+msg;
}
// --- Condition filters (every Key: value dimension in Group). Only NARROWED dims are sent. ---
function buildConds(){
  var dims=(META&&META.dims)||[];
  if(!dims.length){ var _p=document.getElementById('condpanel'), _r=document.getElementById('condrow');
    if(_p){ _p.innerHTML=''; _p.style.display='none'; } if(_r){ _r.innerHTML=''; _r.style.display='none'; }
    document.getElementById('condbtn').style.display='none'; return; }
  var p=document.getElementById('condpanel'), h='';
  dims.forEach(function(d){
    h+='<div style="margin:3px 0"><b>'+(d.label||d.name)+':</b> ';
    d.values.forEach(function(v){
      h+='<label style="margin-right:8px"><input type="checkbox" checked class="condchk" data-dim="'+d.id+
         '" value="'+String(v).replace(/"/g,'&quot;')+'" onchange="syncCondRow();update()"> '+v+'</label>';
    });
    h+=' <a href="#" onclick="condAll('+d.id+',true);return false">all</a> / <a href="#" onclick="condAll('+d.id+',false);return false">none</a></div>';
  });
  h+='<div style="margin-top:4px"><a href="#" onclick="condReset();return false">Reset condition filters</a></div>';
  p.innerHTML=h;
  // results in different units must not share one axis: open on the build's main result (a saved state or the tick boxes override)
  if(META.result_default){ dims.forEach(function(d){
    if(String(d.label||d.name).toLowerCase()!=='result' || (d.values||[]).map(String).indexOf(META.result_default)<0) return;
    document.querySelectorAll('.condchk[data-dim="'+d.id+'"]').forEach(function(c){ c.checked=(c.value===META.result_default); }); }); }
  document.getElementById('condbtn').style.display='';
  buildCondRow();
}
var LOOK=@@LOOK@@;var PAL=@@PAL_CLASSIC@@, GRP_MAX=60, GRP_WARN=25, LEG_AUTO_MAX=12, LEG_TOP_PX=44, _grpCount=null;
function _grpCard(key){
  // how many distinct values a key has (so the size of a grouping is visible BEFORE it is chosen)
  if(key==='site') return ((META&&META.sites)||[]).length;
  if(key==='serial') return (META&&META.n_serials)||0;
  if(key==='temp') return ((META&&META.temps)||[]).length;
  var d=((META&&META.dims)||[]).filter(function(x){ return 'd'+x.id===key; })[0];
  return d?d.values.length:0;
}
function buildGrp(){
  var h='<b>Group by:</b> ', opts=[['site','Site'],['serial','Serial Number'],['temp','Temperature']];
  ((META&&META.dims)||[]).forEach(function(d){ opts.push(['d'+d.id,d.label||d.name]); });
  opts.forEach(function(o){
    var n=_grpCard(o[0]), warn=n>GRP_WARN;
    h+='<label style="margin-right:12px;white-space:nowrap" title="'+n+' value'+(n===1?'':'s')+(warn?' -- many: grouping by this alone gives that many legend entries/colours':'')+'">'+
       '<input type="checkbox" class="grpchk" value="'+o[0]+'"'+(o[0]==='site'?' checked':'')+' onchange="_liteOverride=null;update()"> '+o[1]+
       ' <span style="color:'+(warn?'#b02a37':'#888')+'">('+n+(warn?' &#9888;':'')+')</span></label>'; });
  if(META&&META.engine==='pandas'&&!((META.dims||[]).length))
    h+='<div style="margin-top:4px;color:#b26a00">Only Site, Serial Number and Temperature are offered: grouping and filtering by condition need the DuckDB engine, '+
       'and this viewer is running the pandas fallback (DuckDB is missing or not bundled in this build). Install <code>duckdb</code> or rebuild PADB_Viewer.exe.</div>';
  h+='<div style="margin-top:4px"><a href="#" onclick="grpNone();return false">none (one colour)</a> &middot; '+
     '<a href="#" onclick="grpDefault();return false">default (Site)</a> &middot; '+
     '<span id="grpcount" style="color:#555"></span> '+
     '<span style="color:#888">The number in brackets is how many values a key has; the groups multiply when keys are combined '+
     '(more than '+GRP_MAX+' groups is refused). Display only -- grouping never filters.</span></div>';
  document.getElementById('grppanel').innerHTML=h;
  grpSummary();
}
function grpNone(){ document.querySelectorAll('.grpchk').forEach(function(c){c.checked=false;}); update(); }
function grpDefault(){ document.querySelectorAll('.grpchk').forEach(function(c){c.checked=(c.value==='site');}); update(); }
function _grpNames(){
  var m={site:'Site',serial:'Serial Number',temp:'Temperature'};
  ((META&&META.dims)||[]).forEach(function(d){ m['d'+d.id]=d.label||d.name; });
  return selectedBy().map(function(k){ return m[k]||k; });
}
function grpSummary(){
  // the button says what is grouped and how many groups that gives (once known)
  var b=document.getElementById('grpbtn'); if(!b) return;
  var nm=_grpNames();
  b.innerHTML='Group by: '+(nm.length?nm.join(' + ').replace(/</g,'&lt;'):'none')+
     (_grpCount!=null?' <span style="color:#555">('+_grpCount+' group'+(_grpCount===1?'':'s')+')</span>':'')+' &#9662;';
  var c=document.getElementById('grpcount'); if(c) c.textContent=(_grpCount!=null?_grpCount+' group'+(_grpCount===1?'':'s')+' now. ':'');
  b.classList.toggle('narrowed', nm.length!==1||nm[0]!=='Site');
}
// --- Condition filters as a ROW of dropdowns (same look/behaviour as the HTML views' filter
//     buttons: a button per dimension, a tick panel with "Select all", a n/total badge when
//     narrowed). The full checkbox list (Conditions button) stays; BOTH are views of the same
//     .condchk state, so selectedConds()/saveState()/the server query never see two truths. ----
function buildCondRow(){
  var dims=(META&&META.dims)||[], row=document.getElementById('condrow'); if(!dims.length||!row) return;
  var h='<b style="margin-right:4px" title="Filter by condition. Same state as the full list under the Conditions button.">Conditions:</b>';
  dims.forEach(function(d){
    h+='<span class="dd-wrap"><button class="dd-btn" id="ddbtn_'+d.id+'" onclick="ddToggle('+d.id+',event)">'+
       String(d.label||d.name).replace(/</g,'&lt;')+' <span class="dd-badge" id="ddb_'+d.id+'"></span>&#9662;</button>'+
       '<div class="dd-panel" id="ddp_'+d.id+'" onclick="event.stopPropagation()">'+
       (d.values.length>12?'<input type="search" class="dd-search" placeholder="search '+d.values.length+' values..." '+
         'oninput="ddSearch('+d.id+',this.value)" style="width:100%;box-sizing:border-box;margin-bottom:4px">':'')+
       '<label class="dd-item"><input type="checkbox" class="ddall" data-dim="'+d.id+'" checked onchange="ddAll('+d.id+',this.checked)"><b>Select&nbsp;all</b></label><hr class="dd-div">';
    d.values.forEach(function(v){
      h+='<label class="dd-item"><input type="checkbox" class="ddchk" data-dim="'+d.id+'" value="'+String(v).replace(/"/g,'&quot;')+
         '" checked onchange="ddChanged('+d.id+')">'+String(v).replace(/</g,'&lt;')+'</label>'; });
    h+='</div></span>';
  });
  h+=' <a href="#" onclick="condReset();return false" title="Tick every value of every condition">reset</a>';
  row.innerHTML=h; row.style.display='flex';
  ddBindClose();
  syncCondRow();
}
function ddSearch(id,q){
  q=String(q||'').toLowerCase();
  document.querySelectorAll('#ddp_'+id+' .dd-item').forEach(function(l){
    if(l.querySelector('.ddall')) return;
    l.style.display=(!q||l.textContent.toLowerCase().indexOf(q)>=0)?'':'none'; });
}
function ddToggle(id,ev){
  if(ev) ev.stopPropagation();
  var p=document.getElementById('ddp_'+id); if(!p) return;
  document.querySelectorAll('.dd-panel.open').forEach(function(el){ if(el!==p) el.classList.remove('open'); });
  p.classList.toggle('open');
}
function _condBox(id,val){
  var a=document.querySelectorAll('.condchk[data-dim="'+id+'"]');
  for(var i=0;i<a.length;i++) if(a[i].value===val) return a[i];
  return null;
}
function ddChanged(id){
  document.querySelectorAll('.ddchk[data-dim="'+id+'"]').forEach(function(c){ var t=_condBox(id,c.value); if(t) t.checked=c.checked; });
  syncCondRow(); update();
}
function ddAll(id,on){
  document.querySelectorAll('.condchk[data-dim="'+id+'"]').forEach(function(c){c.checked=on;});
  syncCondRow(); update();
}
// .condchk (the state) -> the dropdown row: tick boxes, n/total badge, highlight when narrowed.
function syncCondRow(){
  var dims=(META&&META.dims)||[];
  dims.forEach(function(d){
    var tot=0, on=0;
    document.querySelectorAll('.ddchk[data-dim="'+d.id+'"]').forEach(function(c){
      var t=_condBox(d.id,c.value); var v=t?t.checked:true; c.checked=v; tot++; if(v) on++; });
    var all=document.querySelector('.ddall[data-dim="'+d.id+'"]'); if(all) all.checked=(on===tot);
    var b=document.getElementById('ddb_'+d.id), btn=document.getElementById('ddbtn_'+d.id);
    if(b){ if(on<tot){ b.textContent=on+'/'+tot; b.classList.add('active'); } else { b.textContent=''; b.classList.remove('active'); } }
    if(btn) btn.classList.toggle('narrowed', on<tot);
  });
}
// --- Export / import the filter as the shared lock file (mapping done server-side, once) -------
async function exportData(){
  var flo=parseFloat(document.getElementById('flo').value), fhi=parseFloat(document.getElementById('fhi').value);
  var st=document.getElementById('status'); st.textContent='exporting the filtered population...';
  try{
    var resp=await fetch('/api/export?'+specQS(isFinite(flo)?flo:META.x_min,isFinite(fhi)?fhi:META.x_max).slice(1));
    if(!resp.ok){ var e={}; try{e=await resp.json();}catch(_){} st.textContent='export failed: '+(e.error||resp.status); return; }
    var n=resp.headers.get('X-Rows'), blob=await resp.blob();
    var a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download='padb_filtered_population.csv';
    document.body.appendChild(a); a.click(); setTimeout(function(){ URL.revokeObjectURL(a.href); a.remove(); },500);
    st.textContent='exported '+Number(n).toLocaleString()+' rows (the filtered population in the window)';
    window.__lastExportRows=+n;
  }catch(err){ st.textContent='export failed: '+err; }
}
async function exportFilter(){
  var flo=parseFloat(document.getElementById('flo').value), fhi=parseFloat(document.getElementById('fhi').value);
  var r=await (await fetch('/api/filter/export',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({spec:currentSpec(isFinite(flo)?flo:META.x_min,isFinite(fhi)?fhi:META.x_max)})})).json();
  if(!r.ok){ document.getElementById('status').textContent='export failed: '+(r.error||''); return; }
  var blob=new Blob([JSON.stringify(r.lock,null,2)],{type:'application/json'});
  var a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download='padb_filter.json';
  document.body.appendChild(a); a.click(); setTimeout(function(){ URL.revokeObjectURL(a.href); a.remove(); },500);
  window.__lastExportedLock=r.lock;
}
function applySpecToUI(sp){
  var has=function(a,v){ return !a||!a.length||a.indexOf(v)>=0; };
  document.getElementById('flo').value=(sp.lo!=null)?sp.lo:META.x_min;
  document.getElementById('fhi').value=(sp.hi!=null)?sp.hi:META.x_max;
  document.querySelectorAll('.sitechk').forEach(function(c){ c.checked=has(sp.sites,c.value); });
  document.querySelectorAll('.tempchk').forEach(function(c){ c.checked=has(sp.temps,c.value); });
  var pf=document.querySelector('input[name="pf"][value="'+(sp.pf||'all')+'"]'); if(pf&&!pf.disabled) pf.checked=true;
  document.querySelectorAll('.condchk').forEach(function(c){
    var k=c.getAttribute('data-dim'); var allowed=(sp.conds||{})[k]; c.checked=!allowed||allowed.indexOf(c.value)>=0; });
  syncCondRow(); update();
}
async function importFilter(file){
  if(!file) return;
  var st=document.getElementById('status'), txt=await file.text(), lock;
  try{ lock=JSON.parse(txt); }catch(e){ st.textContent='import failed: not a JSON file'; return; }
  var r=await (await fetch('/api/filter/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({lock:lock})})).json();
  if(!r.ok){ st.textContent='import failed: '+(r.error||''); return; }
  applySpecToUI(r.spec);
  window.__lastImport={applied:r.applied,skipped:r.skipped};
  setTimeout(function(){
    var m='filter imported ('+r.applied.join(', ')+')';
    if(r.skipped.length) m+=' -- skipped: '+r.skipped.map(function(s){return s.label+' ('+s.reason+')';}).join('; ');
    st.textContent=m+'  |  '+st.textContent; },300);
}
// --- Edit filters: which conditions are exposed (padb_core.filterconfig). Rows = every filterable condition
//     (exposed ones first, in display order). Tick = exposed; the name you give is cosmetic (the KEY is the
//     identity saved filters use). A condition that is not exposed puts NO restriction on the data: hiding a
//     narrowed filter clears it. Apply is instant -- no reload; selections on conditions that stay exposed
//     are kept. ------------------------------------------------------------------------------------------
function toggleFltEdit(){
  var p=document.getElementById('fltedit');
  if(p.style.display==='none'||!p.style.display){ renderFltEdit(); p.style.display='block'; } else p.style.display='none';
}
function _fltRows(){
  var all=(META.all_dims||[]).slice(), pos={};
  (META.dims||[]).forEach(function(d,i){ pos[d.id]=i; });
  var exposed=all.filter(function(a){ return pos[a.id]!==undefined; }).sort(function(a,b){ return pos[a.id]-pos[b.id]; });
  var others=all.filter(function(a){ return pos[a.id]===undefined; });
  return exposed.concat(others);
}
function _fltRow(a){
  var tag=a.auto?'<span style="color:#060">automatic</span>':'<span style="color:#b26a00" title="The automatic rules do not offer this one">extra: '+String(a.reason).replace(/</g,'&lt;')+'</span>';
  return '<tr class="fltrow" data-name="'+String(a.name).replace(/"/g,'&quot;')+'"><td><input type="checkbox" class="flt_on"'+(a.exposed?' checked':'')+'></td>'+
    '<td>'+String(a.name).replace(/</g,'&lt;')+'</td><td>'+a.n_values+' value'+(a.n_values===1?'':'s')+'</td><td>'+tag+'</td>'+
    '<td><input type="text" class="flt_label" placeholder="(same)" value="'+String(a.label||'').replace(/"/g,'&quot;')+'" style="width:140px"></td>'+
    '<td><a href="#" onclick="fltMove(this,-1);return false" title="Move up">&#9650;</a> <a href="#" onclick="fltMove(this,1);return false" title="Move down">&#9660;</a></td></tr>';
}
function renderFltEdit(){
  var p=document.getElementById('fltedit'), un=(META.unavailable||[]);
  p.innerHTML='<b>Filters</b> <span style="color:#666">(tick = offered as a filter; a condition that is not offered restricts nothing. '+
    'Site, temperature and the x-axis have their own controls'+(un.length?' -- not listed: '+un.map(function(u){return String(u.name).replace(/</g,'&lt;');}).join(', '):'')+')</span>'+
    '<table id="flttbl" style="margin:4px 0"><tr><th></th><th align="left">Condition</th><th align="left">Values</th><th align="left">Offered by default?</th><th align="left">Name shown</th><th></th></tr>'+
    _fltRows().map(_fltRow).join('')+'</table>'+
    '<button onclick="fltApply()" style="font-weight:600">Apply</button> <button onclick="renderFltEdit()">Revert</button> '+
    '<button onclick="fltReset()" title="Back to the automatic set, no renames">Reset to automatic</button> '+
    '<button onclick="toggleFltEdit()">Close</button> <span id="fltmsg" style="margin-left:8px"></span>';
}
function fltMove(a,d){
  var tr=a.closest('tr'), sib=(d<0)?tr.previousElementSibling:tr.nextElementSibling;
  if(!sib||!sib.classList.contains('fltrow')) return;
  if(d<0) tr.parentNode.insertBefore(tr,sib); else tr.parentNode.insertBefore(sib,tr);
}
function fltRead(){
  var show=[], labels={};
  document.querySelectorAll('#flttbl .fltrow').forEach(function(r){
    var name=r.getAttribute('data-name');
    if(r.querySelector('.flt_on').checked) show.push(name);
    var lab=r.querySelector('.flt_label').value.trim(); if(lab) labels[name]=lab; });
  return {show:show, labels:labels};
}
async function _fltPost(cfg){
  var msg=document.getElementById('fltmsg'); msg.style.color='#666'; msg.textContent='applying...';
  var prev=selectedConds(), prevBy=selectedBy(), j;
  try{
    var r=await fetch('/api/filters',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({config:cfg})});
    j=await r.json();
  }catch(e){ msg.style.color='#c00'; msg.textContent='could not reach the server'; return; }
  if(!j.ok){ msg.style.color='#c00'; msg.textContent=j.error||'rejected'; return; }
  META.dims=j.dims; META.all_dims=j.all_dims; META.filters=j.config; META.unavailable=j.unavailable;
  buildConds(); buildGrp();
  var kept=0, cleared=[];
  Object.keys(prev).forEach(function(k){
    if(!(META.dims||[]).some(function(d){ return String(d.id)===String(k); })){ cleared.push(k); return; }
    document.querySelectorAll('.condchk[data-dim="'+k+'"]').forEach(function(c){ c.checked=prev[k].indexOf(c.value)>=0; }); kept++; });
  var okBy=prevBy.filter(function(v){ return v==='site'||v==='serial'||v==='temp'||(META.dims||[]).some(function(d){return 'd'+d.id===v;}); });
  document.querySelectorAll('.grpchk').forEach(function(c){ c.checked=okBy.indexOf(c.value)>=0; });
  syncCondRow(); update();
  renderFltEdit();
  var m2=document.getElementById('fltmsg'); m2.style.color='#060';
  var nm={}; (j.all_dims||[]).forEach(function(a){ nm[a.id]=a.name; });
  m2.textContent=(META.dims||[]).length+' filter(s) offered'+(cleared.length?' -- cleared the selection on hidden: '+cleared.map(function(k){return nm[k]||k;}).join(', '):'')+
    (j.unknown&&j.unknown.length?' -- not in this data: '+j.unknown.join(', '):'')+'  ->  '+j.path;
}
function fltApply(){ return _fltPost(fltRead()); }
function fltReset(){ return _fltPost({}); }
function ddBindClose(){
  // a click anywhere outside an open dropdown closes it (bound once; shared by the Group by and the Conditions dropdowns)
  if(window.__ddClickBound) return; window.__ddClickBound=true;
  document.addEventListener('click',function(){ document.querySelectorAll('.dd-panel.open').forEach(function(p){p.classList.remove('open');}); });
}
function toggleGrp(ev){
  if(ev) ev.stopPropagation();
  ddBindClose();
  var p=document.getElementById('grppanel'), was=p.classList.contains('open');
  document.querySelectorAll('.dd-panel.open').forEach(function(q){q.classList.remove('open');});
  if(!was) p.classList.add('open');
}
function selectedBy(){ return [...document.querySelectorAll('.grpchk:checked')].map(function(c){return c.value;}); }
function toggleConds(){ var p=document.getElementById('condpanel'); p.style.display=(p.style.display==='none')?'block':'none'; }
function condAll(id,on){ document.querySelectorAll('.condchk[data-dim="'+id+'"]').forEach(function(c){c.checked=on;}); syncCondRow(); update(); }
function resetFilters(){
  ['cond','ser','site','temp'].forEach(function(k){ document.querySelectorAll('.'+k+'chk').forEach(function(c){ c.checked=true; }); });
  var r=document.querySelector('input[name="pf"][value="all"]'); if(r) r.checked=true;
  try{ syncCondRow(); syncSer(); ddSimpleSync('site'); ddSimpleSync('temp'); }catch(e){}
  update();
}
function condReset(){ document.querySelectorAll('.condchk').forEach(function(c){c.checked=true;}); document.querySelectorAll('.serchk').forEach(function(c){c.checked=true;}); syncCondRow(); syncSer(); update(); }
// ---- Serial Number filter: a dropdown like the Conditions ones; ticked = included; all ticked = no restriction ----
var SER_NONE='__PADB_NO_SERIAL__';      // sent when every serial is unticked: no serial has this value, so no rows (as for conditions)
function buildSimpleDD(kind,vals,label){
  var w=document.getElementById(kind+'wrap'), p=document.getElementById('ddp_'+kind); if(!w||!p) return;
  if(!vals.length){ w.style.display='none'; return; }
  var h='<label class="dd-item"><input type="checkbox" class="ddall_'+kind+'" data-k="'+kind+'" checked onchange="ddSimpleAll(this.dataset.k,this.checked)"><b>Select&nbsp;all</b></label><hr class="dd-div">';
  vals.forEach(function(v){ h+='<label class="dd-item"><input type="checkbox" checked value="'+_escA(v)+'" class="'+kind+'chk" data-k="'+kind+'" onchange="ddSimpleChanged(this.dataset.k)"> '+_escA(v)+'</label>'; });
  p.innerHTML=h; w.style.display=''; w.setAttribute('data-label',label); ddBindClose(); ddSimpleSync(kind);
}
function ddSimpleSync(kind){
  var all=[...document.querySelectorAll('.'+kind+'chk')], on=all.filter(function(c){return c.checked;}).length;
  var b=document.getElementById(kind+'btn'), w=document.getElementById(kind+'wrap'); if(!b||!w) return;
  b.innerHTML=w.getAttribute('data-label')+' ('+(on<all.length?on+' of ':'')+all.length+') &#9662;';
  b.classList.toggle('narrowed', on<all.length);
  var a=document.querySelector('.ddall_'+kind); if(a){ a.checked=(on===all.length); a.indeterminate=(on>0&&on<all.length); }
}
function ddSimpleChanged(kind){ ddSimpleSync(kind); update(); }
function ddSimpleAll(kind,on){ document.querySelectorAll('.'+kind+'chk').forEach(function(c){ c.checked=on; }); ddSimpleSync(kind); update(); }
function ddSimple(kind,ev){
  if(ev) ev.stopPropagation(); ddBindClose();
  var p=document.getElementById('ddp_'+kind), was=p.classList.contains('open');
  document.querySelectorAll('.dd-panel.open').forEach(function(q){q.classList.remove('open');});
  if(!was) p.classList.add('open');
}
/* x-window sliders: the number boxes stay the truth (many code paths set them); the sliders mirror them and write back on release */
function buildSliders(){
  var lo=Number(META.x_min), hi=Number(META.x_max); if(!(isFinite(lo)&&isFinite(hi)&&hi>lo)) return;
  [['flo','flo_s'],['fhi','fhi_s']].forEach(function(pr){
    var box=document.getElementById(pr[0]); if(!box||document.getElementById(pr[1])) return;
    var r=document.createElement('input'); r.type='range'; r.id=pr[1]; r.min=lo; r.max=hi; r.step=(hi-lo)/2000; r.style.cssText='width:110px;vertical-align:middle';
    r.title='Drag to move this end of the x window; releasing updates the plot.';
    r.oninput=function(){ box.value=r.value; };
    r.onchange=function(){ box.value=r.value; update(); };
    box.parentNode.appendChild(r);
  });
  syncSliders();
}
function syncSliders(){
  [['flo','flo_s'],['fhi','fhi_s']].forEach(function(pr){
    var box=document.getElementById(pr[0]), r=document.getElementById(pr[1]); if(!box||!r) return;
    var v=parseFloat(box.value); if(isFinite(v)) r.value=v;
  });
}
function _escA(s){ return String(s).replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;'); }
function buildSerials(){
  var w=document.getElementById('serwrap'), p=document.getElementById('serpanel'); if(!w||!p) return;
  var S=(META&&META.serials)||[];
  if(S.length<2){ w.style.display='none'; p.innerHTML=''; return; }
  var h=(S.length>12?'<input type="search" class="dd-search" placeholder="search '+S.length+' serials..." oninput="serSearch(this.value)" style="width:100%;box-sizing:border-box;margin-bottom:4px">':'')+
    '<label class="dd-item"><input type="checkbox" class="serall" checked onchange="serAll(this.checked)"><b>Select&nbsp;all</b></label><hr class="dd-div">';
  S.forEach(function(s){
    h+='<label class="dd-item"><input type="checkbox" class="serchk" value="'+_escA(s[0])+'" checked onchange="serChanged()">'+_escA(s[0])+
       ' <span style="color:#888">('+s[1].toLocaleString()+')</span></label>'; });
  p.innerHTML=h; w.style.display='';
  ddBindClose(); syncSer();
}
function syncSer(){
  var all=[...document.querySelectorAll('.serchk')], on=all.filter(function(c){return c.checked;}).length;
  var b=document.getElementById('serbtn'); if(!b) return;
  b.innerHTML='Serial Number ('+(on<all.length?on+' of ':'')+all.length+') &#9662;';
  b.classList.toggle('narrowed', on<all.length);
  var a=document.querySelector('.serall'); if(a){ a.checked=(on===all.length); a.indeterminate=(on>0&&on<all.length); }
}
function serChanged(){ syncSer(); update(); }
function serAll(on){ document.querySelectorAll('.serchk').forEach(function(c){ if(c.closest('label').style.display!=='none') c.checked=on; }); syncSer(); update(); }
function serSearch(q){
  q=String(q||'').toLowerCase();
  document.querySelectorAll('#serpanel .dd-item').forEach(function(l){
    if(l.querySelector('.serall')) return;
    l.style.display=(!q||l.textContent.toLowerCase().indexOf(q)>=0)?'':'none'; });
}
function toggleSer(ev){
  if(ev) ev.stopPropagation();
  ddBindClose();
  var p=document.getElementById('serpanel'), was=p.classList.contains('open');
  document.querySelectorAll('.dd-panel.open').forEach(function(q){q.classList.remove('open');});
  if(!was) p.classList.add('open');
}
function selectedSerials(){
  var all=[...document.querySelectorAll('.serchk')]; if(!all.length) return [];
  var on=all.filter(function(c){return c.checked;}).map(function(c){return c.value;});
  if(on.length===all.length) return [];
  if(!on.length) return [SER_NONE];
  return on;
}
function selectedConds(){
  var by={}, tot={};
  document.querySelectorAll('.condchk').forEach(function(c){
    var k=c.getAttribute('data-dim'); tot[k]=(tot[k]||0)+1; if(!by[k]) by[k]=[]; if(c.checked) by[k].push(c.value); });
  var out={}; Object.keys(by).forEach(function(k){ if(by[k].length<tot[k]) out[k]=by[k]; });
  return out;
}
// ONE filter state: the same FilterSpec JSON the server turns into SQL (padb_core.filterspec).
function currentSpec(flo,fhi){
  var o={lo:flo,hi:fhi}, s=selectedSites(), tp=selectedTemps();
  if(s.length) o.sites=s;
  if(tp.length) o.temps=tp;
  var pf=(document.querySelector('input[name="pf"]:checked')||{}).value||'all'; if(pf!=='all') o.pf=pf;
  var c=selectedConds(); if(Object.keys(c).length) o.conds=c;
  var sr=selectedSerials(); if(sr.length) o.serials=sr;
  if(_exactKeys) o.keys=_exactKeys;
  return o;
}
function specQS(flo,fhi){ return '&spec='+encodeURIComponent(JSON.stringify(currentSpec(+flo,+fhi))); }
function selectedSites(){return [...document.querySelectorAll('.sitechk:checked')].map(c=>c.value);}
function selectedTemps(){return [...document.querySelectorAll('.tempchk:checked')].map(c=>c.value);}
function resetView(){document.getElementById('flo').value=META.x_min;document.getElementById('fhi').value=META.x_max;update();}
// The main plot is server-side decimated for the current [flo,fhi] band, so a
// drag-zoom / Autoscale / Reset-axes must drive the frequency filter (and re-query)
// rather than just re-viewport the already-drawn points. Mirrors the html views'
// _onPlotRelayout. _syncing swallows the react-induced relayout so it can't loop.
let _specCache=null, _updSeq=0, _relayoutHooked=false, _syncing=false, _curView=null, _vRefreshTimer=null;
function _onRelayout(ed){
  if(_syncing||!ed) return;
  // Modebar Autoscale / Reset axes -> return the frequency filter to the full range.
  if(ed['xaxis.autorange']){
    document.getElementById('flo').value=META.x_min;
    document.getElementById('fhi').value=META.x_max;
    update();
    return;
  }
  // Drag-zoom on x -> narrow the frequency filter to the zoomed band and re-query,
  // so server-side decimation refines detail instead of just magnifying the envelope.
  let lo,hi;
  if(ed['xaxis.range']){ lo=ed['xaxis.range'][0]; hi=ed['xaxis.range'][1]; }
  else if(ed['xaxis.range[0]']!==undefined){ lo=ed['xaxis.range[0]']; hi=ed['xaxis.range[1]']; }
  if(lo!==undefined&&hi!==undefined&&isFinite(+lo)&&isFinite(+hi)){
    if(+hi<+lo){ const t=lo; lo=hi; hi=t; }
    document.getElementById('flo').value=+lo;
    document.getElementById('fhi').value=+hi;
    update();
  }
}
var _lastViewQS='', _estBase=null, _estSeq=0;
async function forceEstimate(){
  // Hovering "Render even if too large": price the CURRENT band + filters (rows, x values, conditions -> time and memory).
  var lb=document.getElementById('forcelabel'); if(!lb) return;
  if(_estBase===null) _estBase=lb.title;
  var flo=document.getElementById('flo').value, fhi=document.getElementById('fhi').value, seq=++_estSeq;
  lb.title=_estBase+'\n\nEstimating the cost of this band...';
  try{
    var r=await (await fetch('/api/estimate?view='+encodeURIComponent(_curView||'boxplot')+specQS(flo,fhi))).json();
    if(seq!==_estSeq) return;
    lb.title=_estBase+'\n\n'+(r.ok?r.text:('No estimate: '+(r.error||'unavailable')));
  }catch(e){ if(seq===_estSeq) lb.title=_estBase; }
}
var _drillStack=[];
async function drillInto(){
  // Burrow down: the plot's current x window becomes the main page's window, and the custom plot is rebuilt for it.
  var m=document.getElementById('savemsg'), w=null, lo=null, hi=null;
  try{ w=document.getElementById('vframe').contentWindow; }catch(e){}
  var cap=captureInPlot();
  if(cap.xrange){ lo=cap.xrange[0]; hi=cap.xrange[1]; if(cap.xtype==='log'){ lo=Math.pow(10,lo); hi=Math.pow(10,hi); } }
  else if(w){ var a=w.document.getElementById('box_freq_lo'), b=w.document.getElementById('box_freq_hi');
    if(a&&b&&a.value!==''&&b.value!==''){ lo=+a.value; hi=+b.value; } }
  var flo=parseFloat(document.getElementById('flo').value), fhi=parseFloat(document.getElementById('fhi').value);
  if(isFinite(flo)&&isFinite(fhi)&&lo!==null){ lo=Math.max(lo,flo); hi=Math.min(hi,fhi); }
  if(lo===null||hi===null||!(hi>lo)){ m.style.color='#c00'; m.textContent='nothing to drill into: this plot has no x window yet'; return false; }
  if(isFinite(flo)&&isFinite(fhi)&&Math.abs(lo-flo)<1e-12*Math.max(1,Math.abs(flo))&&Math.abs(hi-fhi)<1e-12*Math.max(1,Math.abs(fhi))){
    m.style.color='#666'; m.textContent='already showing the whole window: zoom the plot first, then drill'; return false; }
  _drillStack.push([document.getElementById('flo').value,document.getElementById('fhi').value]);
  document.getElementById('drillback').style.display='';
  document.getElementById('flo').value=lo; document.getElementById('fhi').value=hi;
  m.style.color='#060'; m.textContent='drilled into '+fmtRange(lo,hi);
  await update(); if(_curView) openView(_curView);
  return true;
}
// Full range from inside the custom plot: the main window back to every x, the plot rebuilt for it (filters kept)
async function drillReset(){
  _drillStack.length=0; document.getElementById('drillback').style.display='none';
  document.getElementById('flo').value=META.x_min; document.getElementById('fhi').value=META.x_max;
  var m=document.getElementById('savemsg'); m.style.color='#060'; m.textContent='full range';
  await update(); if(_curView) openView(_curView);
}
async function drillBack(){
  var s=_drillStack.pop(); if(!s) return;
  document.getElementById('flo').value=s[0]; document.getElementById('fhi').value=s[1];
  if(!_drillStack.length) document.getElementById('drillback').style.display='none';
  var m=document.getElementById('savemsg'); m.style.color='#060'; m.textContent='back to '+fmtRange(s[0],s[1]);
  await update(); if(_curView) openView(_curView);
}
function captureInPlot(){
  // What the custom plot looks like right now: its remembered controls (filters, table mode, ...) and the x range on screen.
  var out={state:{},xrange:null,xtype:null};
  try{
    var w=document.getElementById('vframe').contentWindow, k0=w.STATE_KEY;
    for(var i=0;i<localStorage.length;i++){ var k=localStorage.key(i);
      if(k&&((k0&&k.indexOf(k0)===0)||(w.GF_KEY&&k===w.GF_KEY))) out.state[k]=localStorage.getItem(k); }
    var gd=w.document.getElementById('plot'), xa=gd&&gd._fullLayout&&gd._fullLayout.xaxis;
    if(xa&&(xa.type==='linear'||xa.type==='log')&&xa.range){ out.xrange=[+xa.range[0],+xa.range[1]]; out.xtype=xa.type; }
  }catch(e){}
  return out;
}
async function saveView(){
  var m=document.getElementById('savemsg'); if(!_lastViewQS){ m.textContent=''; return; }
  m.style.color='#666'; m.textContent='saving...';
  try{
    var cap=captureInPlot();
    var r=await (await fetch('/api/save-view?'+_lastViewQS,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(cap)})).json();
    m.style.color=r.ok?'#060':'#c00';
    m.textContent=r.ok?('saved: '+r.path):('not saved: '+(r.error||'error'));
    m.title=r.ok?('Sidecar (filters, window, bands): '+r.sidecar):'';
  }catch(e){ m.style.color='#c00'; m.textContent='not saved: '+e; }
}
var _liteOverride=null;   // grouping chosen inside the lite boxplot (null = follow the main view's Group by)
function liteGroupInfo(){
  // every grouping the lite boxplot may offer: label + how many values it has (for the page's hover help); cur = what it is built on
  var m=[['Site',_grpCard('site')],['Serial Number',_grpCard('serial')],['Temperature',_grpCard('temp')]];
  ((META&&META.dims)||[]).forEach(function(d){ m.push([d.label||d.name,d.values.length]); });
  return {all:m, cur:(_liteOverride!==null?_liteOverride:_grpNames())};
}
function regroupLite(names){ _liteOverride=names; openView('boxplot'); }
function openBandRange(lo,hi){
  // from the "Band too large" card: move the window to one named band; update() re-opens the open band view on it
  document.getElementById('flo').value=lo; document.getElementById('fhi').value=hi;
  update();
}
function renderAnyway(){
  // from the "Band too large" card: tick "Render even if too large" and open the view again (the tick is not remembered)
  document.getElementById('forcerender').checked=true;
  if(_curView) openView(_curView);
}
function openView(v){
  var _db=document.getElementById('drillbtn'); if(_db) _db.style.display='';   // the plot hides it again when it carries its own Re-split
  _curView=v;   // remember which band view is open so a band change (zoom/Update) can refresh it
  const flo=document.getElementById('flo').value, fhi=document.getElementById('fhi').value;
  const full=document.getElementById('fullrender').checked?1:0;
  const force=document.getElementById('forcerender').checked?1:0;
  const wrap=document.getElementById('viewwrap');
  wrap.style.display='block';
  document.getElementById('vtitle').textContent=v+'  ['+fmtRange(flo,fhi)+']'+(full?'  (full)':'  (lite)');
  document.getElementById('vstatus').textContent=(full?'full':'lite')+' render for this band'+(full?' (embeds all points -- may take a while)...':'...');
  var vb=document.getElementById('vbusy');
  if(vb){ vb.style.display='flex'; var bt=document.getElementById('vbusytxt');
    if(bt) bt.textContent='Loading '+v+' plot data for ['+flo+'..'+fhi+' '+META.x_label+']'+(full?' (full - all points)':'')+'…'; }
  const f=document.getElementById('vframe');
  f.onload=()=>{document.getElementById('vstatus').textContent='rendered ('+(full?'full: all points, Site check':'lite: exact boxes/stats, no overlay')+').';
    var _vb=document.getElementById('vbusy'); if(_vb) _vb.style.display='none';};
  var _byn=(_liteOverride!==null&&_curView==='boxplot'&&!full)?_liteOverride:_grpNames();
  _lastViewQS='view='+encodeURIComponent(v)+'&full='+full+(force?'&force=1':'')+(_byn.length?'&by='+encodeURIComponent(JSON.stringify(_byn)):'')+specQS(flo,fhi);
  f.src='/view?'+_lastViewQS;
  wrap.scrollIntoView({behavior:'smooth'});
}
async function update(){
  try{ syncSliders(); ddSimpleSync('site'); ddSimpleSync('temp'); }catch(e){}
  const floN=parseFloat(document.getElementById('flo').value),
        fhiN=parseFloat(document.getElementById('fhi').value);
  const flo=isFinite(floN)?floN:META.x_min, fhi=isFinite(fhiN)?fhiN:META.x_max;
  const maxpts=document.getElementById('maxpts').value;
  const sites=selectedSites().join(',');
  const temps=selectedTemps().join('|');
  document.getElementById('status').textContent='querying...';
  saveState();
  const t0=performance.now();
  const seq=++_updSeq;
  const r=await (await fetch(`/api/scatter?maxpts=${maxpts}&by=${encodeURIComponent(selectedBy().join(','))}`+specQS(flo,fhi))).json();
  if(seq!==_updSeq) return;   // a newer update() (e.g. a fast Next click) owns the plot now
  if(r.too_many){
    document.getElementById('status').textContent='Group by gives '+r.too_many+' groups (max 60) -- untick Serial Number or another high-cardinality key.';
    return;
  }
  const G=r.groups||{};
  _grpCount=r.traces.length; grpSummary();
  const _short=function(s){ s=String(s==null?'':s); return s.length>34?s.slice(0,33)+'\u2026':s; };
  const traces=r.traces.map((t,ti)=>({x:t.x,y:t.y,mode:'markers',type:(webglOk()?'scattergl':'scatter'),
      name:_short(t.site)+' (n='+t.n.toLocaleString()+')',marker:{size:4,opacity:0.55,color:PAL[ti%PAL.length]},
      text:t.x.map(function(_,i){
        var gtxt=(t.gi&&t.gi[i]!=null&&G[t.gi[i]])?G[t.gi[i]]:'';
        return (t.sn&&t.sn[i]&&t.sn[i]!=='?'?('Serial: '+t.sn[i]+'<br>'):'')+
               (t.tp&&t.tp[i]?('Temp: '+t.tp[i]+'<br>'):'')+gtxt.split(' | ').join('<br>');}),
      hovertemplate:'%{text}<br><b>'+META.x_label+'</b>: %{x}<br><b>Value</b>: %{y}<extra>'+t.site+'</extra>'}));
  // Spec/limit lines: one per DISTINCT limit curve of the filtered population, drawn beside the data it belongs to (a curve used
  // by one plotted series takes that series' colour; one shared by several is a neutral dashed line). Recomputed for every
  // filter / grouping change. When the cap hides curves the user is told, on the plot and in the status line.
  var _limNote='', _limAnn=[];
  if(META.has_limits && document.getElementById('showlim').checked){
    var lc=null;
    var _ck=_curveKind(document.getElementById('segbasis').value)||'limit', _kw=_kindWord(_ck);
    try{ lc=await (await fetch('/api/limit_curves?kind='+_ck+'&by='+encodeURIComponent(selectedBy().join(','))+specQS(flo,fhi))).json(); }catch(e){ lc=null; }
    if(seq!==_updSeq) return;
    if(lc && !lc.unsupported){
      var colOf={}; r.traces.forEach(function(t,i){ colOf[t.site]=PAL[i%PAL.length]; });
      var many=lc.curves.length>6;
      lc.curves.forEach(function(cv,ci){
        var own=(cv.n_groups===1 && colOf[cv.groups[0]])?colOf[cv.groups[0]]:null;
        var whole=(lc.n_curves===1&&cv.n_groups===r.traces.length);   // ONE curve covering everything plotted: the plain red line it always was
        var col=whole?'#d00':(own||'#555'), lab=whole?'':own?(_kw+': '+_short(cv.groups[0])):(_kw+' shared by '+cv.n_groups+' group'+(cv.n_groups===1?'':'s'));
        var gl=cv.groups.map(function(g){return _short(g);}).join('<br>')+(cv.n_groups>cv.groups.length?'<br>... +'+(cv.n_groups-cv.groups.length)+' more':'');
        ['hi','lo'].forEach(function(k){
          var xs=[],ys=[]; cv.x.forEach(function(x,i){ var v=cv[k][i]; if(v==null) return; xs.push(x); ys.push(v); });
          if(!xs.length) return;
          if(xs[xs.length-1]<fhi){ xs.push(fhi); ys.push(ys[ys.length-1]); }   // the last limit holds to the window's end
          traces.push({x:xs,y:ys,mode:'lines',type:'scatter',line:{color:col,width:1.8,dash:'dash',shape:'hv'},
            name:(k==='hi'?'Upper ':'Lower ')+(lab||_kw),legendgroup:'lim'+ci,showlegend:!many&&k==='hi',
            hovertemplate:(k==='hi'?'Upper ':'Lower ')+_kw+' %{y}<br>applies to:<br>'+gl+'<extra></extra>'});
        });
      });
      if(lc.mixed>0){
        _limNote+='  -- '+lc.mixed+' plotted group'+(lc.mixed===1?'':'s')+' pool conditions with different '+_kw+' values (the first is drawn: Group by a finer condition)';
        _limAnn.push({xref:'paper',yref:'paper',x:1,y:1.0,xanchor:'right',yanchor:'bottom',showarrow:false,font:{size:11,color:'#b26a00'},
                  text:lc.mixed+' group'+(lc.mixed===1?'':'s')+' pool different '+_kw+' values -- Group by a finer condition'});
      }
      if(lc.hidden>0){
        _limNote+='  -- showing '+lc.shown+' of '+lc.n_curves+' '+_kw+' curves ('+lc.hidden+' hidden: narrow the filters or Group by to see them)';
        _limAnn.push({xref:'paper',yref:'paper',x:0,y:1.0,xanchor:'left',yanchor:'bottom',showarrow:false,font:{size:11,color:'#b02a37'},
                  text:_kw+' lines: '+lc.shown+' of '+lc.n_curves+' curves shown ('+lc.hidden+' hidden -- narrow the filters or Group by)'});
      }
    } else {
      // engine without per-group limits (pandas fallback): the single merged line, as before
      if(!_specCache){ try{ _specCache=(await (await fetch('/api/segments')).json()).spec||[]; }catch(e){ _specCache=[]; } }
      ['hi','lo'].forEach(function(k){
        var xs=[],ys=[];
        _specCache.forEach(function(sg){ var v=sg[k+'_val']; if(v==null) return; xs.push(sg.lo,sg.hi); ys.push(v,v); });
        if(xs.length) traces.push({x:xs,y:ys,mode:'lines',type:'scatter',
          name:(k==='hi'?'Upper limit':'Lower limit'),line:{color:'#d00',width:1.6,dash:'dash'},
          hovertemplate:(k==='hi'?'Upper':'Lower')+' limit: %{y}<extra></extra>'});
      });
    }
  }
  _syncing=true;
  // Pin x to the queried band so react() doesn't autorange-fire a spurious relayout
  // that _onRelayout would read as a Reset. Modebar Autoscale/Reset still emit
  // xaxis.autorange and are handled above.
  // Legend: one entry per group. A horizontal legend wraps over many rows and ate most of the plot; this one is a vertical list
  // at the right (Plotly scrolls it when it is taller than the plot), with short names, and is hidden by default when there
  // are more than LEG_AUTO_MAX groups -- the group is in every point's hover text.
  const _lm=document.getElementById('legsel').value, _ng=r.traces.length;
  const _showLeg=_lm==='on'||(_lm==='auto'&&_ng<=LEG_AUTO_MAX);
  // Legend position (same two choices as the HTML pages): below = a horizontal block along the bottom of the figure, the bottom margin grown
  // to fit as many rows as the entries need, so the data keeps the full width.
  const _below=_showLeg&&document.getElementById('legpos').value==='below';
  const _pw=Math.max(300,document.getElementById('plot').clientWidth||900), _ph=document.getElementById('plot').clientHeight||500;
  const _legRows=Math.max(1,Math.ceil(_ng*175/_pw)), _legH=Math.min(Math.round(0.45*_ph),_legRows*20+16);
  const _legLayout=_below
    ?{orientation:'h',xref:'container',yref:'container',x:0,y:0,xanchor:'left',yanchor:'bottom',font:{size:11},tracegroupgap:2,itemsizing:'constant',bgcolor:LOOK.legend.bgcolor,bordercolor:LOOK.legend.bordercolor,borderwidth:LOOK.legend.borderwidth}
    :{orientation:'v',x:1.01,xanchor:'left',y:Math.max(0.5,1-LEG_TOP_PX/Math.max(200,_ph)),yanchor:'top',font:{size:11},tracegroupgap:2,itemsizing:'constant',bgcolor:LOOK.legend.bgcolor,bordercolor:LOOK.legend.bordercolor,borderwidth:LOOK.legend.borderwidth};
  { const _gn=document.getElementById('nogl_note');
    if(webglOk()){ _gn.style.display='none'; }
    else { _gn.textContent='WebGL is turned off in this browser, so the plot is drawn with a slower method ('+r.n_returned.toLocaleString()+' points drawn; the counts and tables still use every filtered row). To get the fast plot in Edge: open edge://flags, set "Override software rendering list" to Enabled, then restart Edge.'; _gn.style.display=''; } }
  await Plotly.react('plot',traces,{margin:{l:LOOK.margin.l,b:_below?Math.max(LOOK.margin.b,_legH+50):LOOK.margin.b,t:_limAnn.length?28:LOOK.margin.t,r:(_showLeg&&!_below)?250:LOOK.margin.r},showlegend:_showLeg,annotations:_limAnn,
      xaxis:{title:{text:META.x_label},range:[flo,fhi]},
      yaxis:{title:{text:META.value_label}},
      // y is lowered by the height of Plotly's tool strip (top right, ~34 px) so the first legend entry is not covered by it
      legend:_legLayout},{responsive:true});
  if(!_relayoutHooked){ document.getElementById('plot').on('plotly_relayout',_onRelayout); _relayoutHooked=true; }
  if(!window._plotRO && window.ResizeObserver){ window._plotRO=new ResizeObserver(()=>{ try{ Plotly.Plots.resize('plot'); }catch(e){} }); window._plotRO.observe(document.getElementById('plot')); }
  // Keep the guard up until Plotly has settled: a late react-induced relayout (slow WebGL on
  // big pages) must not be read as a user Reset/zoom and overwrite the stepped window.
  setTimeout(()=>{ if(seq===_updSeq) _syncing=false; },150);
  document.getElementById('status').textContent =
     r.n_total.toLocaleString()+' pts in view -> '+r.n_returned.toLocaleString()+
     ' drawn ('+Math.round(performance.now()-t0)+' ms)'+(r.n_total===0?'  -- NO POINTS in this window with the current filters':'')+
     (_ng>LEG_AUTO_MAX&&_lm==='auto'?'  -- '+_ng+' groups: legend hidden (hover a point for its group; Legend: on to list them)':'')+_limNote;
  // If a band view is open, refresh it for the NEW band (debounced, so a drag-zoom that
  // fires many updates only re-renders once it settles) -- otherwise the open view would
  // stay stale/showing the old band's guard message after you zoom (David 2026-09-24).
  var vw=document.getElementById('viewwrap');
  if(_curView && vw && vw.style.display!=='none'){
    document.getElementById('vstatus').textContent='band changed -> refreshing '+_curView+' for ['+flo+'..'+fhi+']...';
    clearTimeout(_vRefreshTimer);
    _vRefreshTimer=setTimeout(function(){ openView(_curView); }, 700);
  }
}
// "Updating plot..." chip for a SLOW query, the same chip and wording the HTML pages show (_BUSYUPD_JS). The viewer's wait is the server round trip,
// so the chip appears when an update is still running after 400 ms (the HTML pages key on the previous update's duration instead) and goes when
// the last overlapping update has finished. A fast update never shows it.
var _updPending=0;
function updChip(on){
  var c=document.getElementById('padb_upd_busy');
  if(!c){
    if(!on||!document.body) return;
    c=document.createElement('div'); c.id='padb_upd_busy';
    c.style.cssText='position:fixed;top:10px;left:50%;transform:translateX(-50%);z-index:99999;background:#fff;border:1px solid #0066cc;border-radius:16px;padding:5px 14px 5px 10px;font:13px system-ui,Segoe UI,sans-serif;color:#234;box-shadow:0 2px 8px rgba(0,0,0,.25);pointer-events:none;display:none';
    c.innerHTML='<span style="display:inline-block;width:14px;height:14px;border:3px solid #cfe0f5;border-top-color:#0066cc;border-radius:50%;animation:vspin .8s linear infinite;vertical-align:-3px;margin-right:8px"></span>Updating plot&hellip;';
    document.body.appendChild(c);
  }
  c.style.display=on?'block':'none';
}
(function(){
  var orig=update;
  window.update=async function(){
    _updPending++;
    var t=setTimeout(function(){ if(_updPending>0) updChip(true); },400);
    try{ return await orig.apply(this,arguments); }
    finally{ clearTimeout(t); if(--_updPending<=0){ _updPending=0; updChip(false); } }
  };
})();
boot();
</script></body></html>"""


@app.route("/")
def index():
    return Response(_PAGE.replace("__LOGO__", padb_brand.LOGO_DATA_URI).replace("@@PAL_CLASSIC@@", padb_palette.js_array(padb_palette.CLASSIC)).replace("@@LOOK@@", json.dumps({"legend": padb_palette.LEGEND_BOX, "margin": padb_palette.MARGIN})), mimetype="text/html")


@app.route("/plotly.js")
def plotlyjs():
    return Response(_PLOTLY, mimetype="text/javascript")


@app.route("/api/memory-budget")
def api_memory_budget_get():
    import padb_sizeguard
    return jsonify(padb_sizeguard.budget_info())


@app.route("/api/memory-budget", methods=["POST"])
def api_memory_budget_set():
    """Save the memory budget (same setting as the web app's panel) and apply it to this session's engine at once."""
    import padb_sizeguard
    body = request.get_json(force=True) or {}
    try:
        info = padb_sizeguard.set_budget(body.get("gb"))
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    except OSError as exc:
        return jsonify(ok=False, error="could not write the config: %s" % exc), 500
    lim = DS.set_memory_budget() if hasattr(DS, "set_memory_budget") else None
    return jsonify(ok=True, engine_limit_gb=lim, **info)


@app.route("/api/meta")
def api_meta():
    m = DS.meta()
    # The views offered, and whether the data is Room-only, come from the SAME rule the standard build uses (padb_viewsel), with the
    # job's room_values from the build's recorded settings; a custom plot then exists exactly when the standard page would.
    ro = _room_only()
    m["is_room_only"] = ro
    m["views"] = [[v, _viewsel.LABELS[v]] for v in _viewsel.views_for(ro)]
    # several results in one file (EVM dB + Channel Power dBm): the build names the main one; the page opens on it
    m["result_default"] = str(_viewer_job_settings(DS).get("result_default") or "")
    m["curve_kinds"] = DS.curve_kinds() if hasattr(DS, "curve_kinds") else []
    return jsonify(m)


def _conds_arg():
    """Legacy `conds` query param: JSON {dimId: [values]} of only the NARROWED dimensions."""
    raw = request.args.get("conds", "")
    if not raw:
        return None
    try:
        d = json.loads(raw)
        return {int(k): [str(x) for x in v] for k, v in d.items()} if isinstance(d, dict) else None
    except Exception:
        return None


class _BadSpec(ValueError):
    pass


def _spec_from_request() -> FilterSpec:
    """THE filter state of a request: a single `spec` JSON (a FilterSpec) -- or, for older callers, the
    legacy flo/fhi/sites/temps/pf/conds params. Raises _BadSpec (-> 400) on junk. The window defaults to
    the dataset's x-range."""
    raw = request.args.get("spec")
    try:
        if raw:
            spec = FilterSpec.from_dict(json.loads(raw))
        else:
            spec = FilterSpec.from_dict({
                "lo": float(request.args.get("flo") or DS.x_min),
                "hi": float(request.args.get("fhi") or DS.x_max),
                "sites": [s for s in (request.args.get("sites", "") or "").split(",") if s],
                "temps": [x for x in (request.args.get("temps", "") or "").split("|") if x],
                "pf": request.args.get("pf", "all") if request.args.get("pf", "all") in ("all", "pass", "fail") else "all",
                "conds": _conds_arg() or {}})
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise _BadSpec(str(exc))
    import dataclasses
    return dataclasses.replace(spec, lo=DS.x_min if spec.lo == -float("inf") else spec.lo,
                               hi=DS.x_max if spec.hi == float("inf") else spec.hi)


def _filt_of(spec: FilterSpec):
    """The part of a spec the band views must honour (everything except the window), or None when it
    constrains nothing."""
    import dataclasses
    f = dataclasses.replace(spec, lo=-float("inf"), hi=float("inf"))
    return f if (f.sites or f.temps or f.serials or f.conds or f.pf != "all") else None


@app.errorhandler(_BadSpec)
def _bad_spec(exc):
    return jsonify({"ok": False, "error": "bad filter spec: %s" % exc}), 400


@app.route("/api/scatter")
def api_scatter():
    spec = _spec_from_request()
    maxpts = max(100, min(50000, int(float(request.args.get("maxpts", 4000)))))
    by = [b for b in (request.args.get("by", "") or "").split(",") if b]
    if hasattr(DS, "query"):
        return jsonify(DS.query(spec, maxpts, by))
    return jsonify(DS.scatter(spec.lo, spec.hi, spec.sites, maxpts, spec.temps, spec.pf,
                              {k: v for k, v in spec.conds.items()} or None, by))


LIMIT_CURVE_CAP = 20
CURVE_STEP_CAP = 100


def _curve_kind():
    k = (request.args.get("kind", "limit") or "limit").lower()
    return k if k in ("limit", "spec", "unc") else "limit"


@app.route("/api/export")
def api_export():
    """The filtered population behind the overview plot, every original column, as a CSV download.

    Same predicate as the plot and the band views (one FilterSpec), but ALL rows -- not the decimated drawing."""
    if not hasattr(DS, "band_table"):
        return jsonify({"ok": False, "error": "export needs the DuckDB engine (this viewer is on the pandas fallback)"}), 501
    import pyarrow.csv as pacsv
    spec = _spec_from_request()
    t = DS.band_table(spec.lo, spec.hi, _filt_of(spec))
    tmp = Path(tempfile.mkdtemp(prefix="padbexp_"))
    out = tmp / "padb_filtered_population.csv"
    pacsv.write_csv(t, str(out))

    def _stream():
        try:
            with open(out, "rb") as fh:
                while True:
                    b = fh.read(1 << 20)
                    if not b:
                        break
                    yield b
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    resp = Response(_stream(), mimetype="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="padb_filtered_population.csv"',
                             "Content-Length": str(out.stat().st_size)})
    resp.headers["X-Rows"] = str(t.num_rows)
    return resp


@app.route("/api/limit_curves")
def api_limit_curves():
    """Each distinct limit / spec / uncertainty curve of the filtered population with the plotted groups it applies to (display only)."""
    spec = _spec_from_request()
    by = [b for b in (request.args.get("by", "") or "").split(",") if b]
    if not hasattr(DS, "limit_curves"):
        return jsonify({"unsupported": True, "curves": [], "n_curves": 0, "shown": 0, "hidden": 0, "cap": LIMIT_CURVE_CAP, "mixed": 0})
    return jsonify(DS.limit_curves(spec, by, LIMIT_CURVE_CAP, _curve_kind()))


@app.route("/api/curve_steps")
def api_curve_steps():
    """The steps of 'Segment step: <kind> curves': one per distinct curve, each with the filter that selects its conditions."""
    spec = _spec_from_request()
    if not hasattr(DS, "curve_steps"):
        return jsonify({"unsupported": True, "curves": [], "n_curves": 0, "shown": 0, "hidden": 0, "cap": CURVE_STEP_CAP})
    return jsonify(DS.curve_steps(spec, _curve_kind(), CURVE_STEP_CAP))


# --- Which conditions are exposed as filters (padb_core.filterconfig) ----------------------------
# A per-dataset config beside the data (show / order / labels, incl. "expose anyway" for keys the
# automatic rules drop). Saved atomically; applying is metadata only (instant, no reload, ids stable so
# saved selections stay valid). A condition that is not exposed puts no restriction on the data.
FILTERS_PATH: Path | None = None


def _filters_payload():
    m = DS.meta()
    return {"config": m["filters"], "dims": m["dims"], "all_dims": m["all_dims"],
            "unavailable": m["unavailable"], "supported": hasattr(DS, "set_filters"),
            "path": str(FILTERS_PATH or (DS.path.parent / _filterconfig.DEFAULT_NAME))}


@app.route("/api/filters", methods=["GET", "POST"])
def api_filters():
    if request.method == "GET":
        return jsonify(_filters_payload())
    if not hasattr(DS, "set_filters"):
        return jsonify({"ok": False, "error": "customising filters needs the DuckDB engine"}), 400
    body = request.get_json(silent=True)
    try:
        cfg = FilterConfig.from_dict((body or {}).get("config"))
    except (ValueError, TypeError, AttributeError) as exc:
        return jsonify({"ok": False, "error": "bad filter configuration: %s" % exc}), 400
    path = FILTERS_PATH or (DS.path.parent / _filterconfig.DEFAULT_NAME)
    with _bands_lock:
        try:
            _filterconfig.save_file(path, cfg)
        except OSError as exc:
            return jsonify({"ok": False, "error": "could not save %s: %s" % (path, exc)}), 500
        unknown = DS.set_filters(cfg)
        if AXIS_DOC:
            _apply_axis_bands(DS, AXIS_DOC)
    return jsonify({"ok": True, "unknown": unknown, **_filters_payload()})


# --- One filter file across tools (padb_core.lockio) ---------------------------------------------
# Export the current filter as the HTML pages' "lock" JSON, or import one (from a page or another
# viewer). The mapping lives ONCE in padb_core.lockio; the page just posts and applies the result.
def _lock_ctx():
    m = DS.meta()
    exposed = {d["name"] for d in m.get("dims", [])}
    return {"dims": m.get("dims", []), "sites": m["sites"], "temps": m["temps"],
            "x_min": m["x_min"], "x_max": m["x_max"],
            "hidden": [a["name"] for a in m.get("all_dims", []) if a["name"] not in exposed]}


@app.route("/api/filter/export", methods=["POST"])
def api_filter_export():
    body = request.get_json(silent=True) or {}
    try:
        spec = FilterSpec.from_dict(body.get("spec") or {})
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        return jsonify({"ok": False, "error": "bad filter spec: %s" % exc}), 400
    return jsonify({"ok": True, "lock": lockio.to_lock(spec, _lock_ctx(), title=DS.path.stem)})


@app.route("/api/filter/import", methods=["POST"])
def api_filter_import():
    body = request.get_json(silent=True) or {}
    try:
        spec, applied, skipped = lockio.from_lock(body.get("lock"), _lock_ctx())
    except (ValueError, TypeError, AttributeError) as exc:
        return jsonify({"ok": False, "error": "not a usable filter file: %s" % exc}), 400
    import dataclasses
    spec = dataclasses.replace(spec, lo=DS.x_min if spec.lo == -float("inf") else spec.lo,
                               hi=DS.x_max if spec.hi == float("inf") else spec.hi)
    return jsonify({"ok": True, "spec": spec.to_dict(), "applied": applied,
                    "skipped": [{"label": a, "reason": b} for a, b in skipped]})


@app.route("/api/segments")
def api_segments():
    return jsonify({"spec": DS.spec_segments(), "bands": DS.bands})


# --- Live-editable named bands --------------------------------------------------------
# The band file (padb_viewer_bands.json / bands.json) is the single source of truth shared
# with the HTML views. The overview's editor POSTs the full list; we validate, write the
# file atomically (so the next load, the HTML builds and this server all agree), then
# update the live DataSet so buttons / counts / the stepper / the band-view cap follow
# without a restart. A failed write changes NOTHING in memory.
BANDS_PATH: Path | None = None
_bands_lock = threading.Lock()
MAX_BANDS = 64


AXIS_DOC = None      # the band file's carrier-axis document (padb_bands.read_axis_file), when it names a condition axis


def _axis_bands(ds, axis, file_unit, raw):
    """Bands on a CONDITION axis (the RF carrier, e.g. 'Frequency (MHz)'): for each band the condition values that fall inside
    [lo, hi] and the rows carrying them. lo/hi are converted from the file's unit to the condition's own unit (from its name).
    Returns (bands, info), or (None, reason) when the condition is not an exposed filter of this dataset."""
    dim = next((d for d in (getattr(ds, "dims", None) or []) if d.get("name") == axis), None)
    if dim is None or not hasattr(ds, "_all"):
        return None, "the band axis '%s' is not an exposed condition filter of this dataset" % axis
    unit = padb_bands.axis_unit(axis, file_unit)
    scale = padb_bands.unit_scale(file_unit or unit, unit)
    nums = {}
    for v in dim["values"]:
        try:
            nums[str(v)] = float(v)
        except (TypeError, ValueError):
            pass
    counts = {str(k): int(n) for k, n in ds._all("SELECT CAST(d%d AS VARCHAR), count(*) FROM pts GROUP BY 1" % dim["id"])}
    out = []
    for b in raw:
        lo, hi = float(b["lo"]) * scale, float(b["hi"]) * scale
        vals = sorted((v for v, x in nums.items() if lo <= x <= hi), key=lambda s: nums[s])
        out.append({"name": b["name"], "lo": lo, "hi": hi, "values": vals, "count": sum(counts.get(v, 0) for v in vals)})
    return out, {"axis": axis, "dim_id": dim["id"], "unit": unit,
                 "vmin": min(nums.values()) if nums else 0.0, "vmax": max(nums.values()) if nums else 0.0}


def _apply_axis_bands(ds, doc):
    """Install the carrier-axis bands of a band file (padb_bands.read_axis_file shape) on the live dataset. Returns a note or ''."""
    bands, info = _axis_bands(ds, doc["axis"], doc["unit"], doc["bands"])
    if bands is None:
        ds.band_axis = None
        ds.bands, ds.band_counts, ds.max_band_rows = [], [], 0
        return info
    ds.band_axis = info
    ds.bands = bands
    ds.band_counts = [b["count"] for b in bands]
    ds.max_band_rows = 0           # carrier bands do not window the x-axis, so they must not raise the band-view row cap
    return ""


def _validate_bands(raw):
    """-> (clean sorted band list, None) or (None, human-readable error)."""
    if not isinstance(raw, list):
        return None, "bands must be a list"
    if len(raw) > MAX_BANDS:
        return None, "at most %d bands" % MAX_BANDS
    out, names = [], set()
    for i, b in enumerate(raw, 1):
        if not isinstance(b, dict):
            return None, "band %d: not an object" % i
        name = str(b.get("name", "")).strip()
        if not name:
            return None, "band %d: the name is empty" % i
        if len(name) > 60:
            return None, "band %d: name longer than 60 characters" % i
        try:
            lo, hi = float(b["lo"]), float(b["hi"])
        except (KeyError, TypeError, ValueError):
            return None, "band %d (%s): lo and hi must be numbers" % (i, name)
        if not (math.isfinite(lo) and math.isfinite(hi)):
            return None, "band %d (%s): lo and hi must be finite" % (i, name)
        if not lo < hi:
            return None, "band %d (%s): lo must be below hi" % (i, name)
        if name in names:
            return None, "band %d: duplicate name '%s'" % (i, name)
        names.add(name)
        out.append({"name": name, "lo": lo, "hi": hi})
    out.sort(key=lambda d: d["lo"])
    return out, None


def _bands_payload():
    m = DS.meta()
    return {"bands": m["bands"], "band_axis": m.get("band_axis"), "band_counts": m["band_counts"], "max_band_rows": m["max_band_rows"],
            "band_cap": m["band_cap"], "slow_band_rows": m["slow_band_rows"],
            "slow_band_warn": m["slow_band_warn"], "x_unit": m["x_unit"],
            "path": str(BANDS_PATH or (DS.path.parent / "padb_viewer_bands.json"))}


@app.route("/api/bands", methods=["GET", "POST"])
def api_bands():
    if request.method == "GET":
        return jsonify(_bands_payload())
    body = request.get_json(silent=True) or {}
    clean, err = _validate_bands(body.get("bands"))
    if err:
        return jsonify({"ok": False, "error": err}), 400
    path = BANDS_PATH or (DS.path.parent / "padb_viewer_bands.json")
    with _bands_lock:
        try:
            tmp = Path(str(path) + ".part")
            ax = getattr(DS, "band_axis", None)
            doc = ({"unit": ax["unit"], "axis": ax["axis"], "bands": clean} if ax
                   else {"unit": DS.x_unit or "", "bands": clean})
            tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            return jsonify({"ok": False, "error": "could not save %s: %s" % (path, exc)}), 500
        if getattr(DS, "band_axis", None):
            global AXIS_DOC
            AXIS_DOC = {"axis": DS.band_axis["axis"], "unit": DS.band_axis["unit"], "bands": clean}
            _apply_axis_bands(DS, AXIS_DOC)
        else:
            DS.bands = clean
            DS.compute_band_counts()
    return jsonify({"ok": True, **_bands_payload()})


# --- Live-editable LIMIT overrides ---------------------------------------------------------
# Same pattern as the bands: validate, write the shared file atomically, then update the live
# DataSet so the overview (limit line, Passing/Failing, spec-stair stepper) and every band view
# built from here on follow without a restart. Overrides never touch the parquet.
LIMITS_PATH: Path | None = None


def _limits_payload():
    m = DS.meta()
    return {"limits": m["limits"], "has_limits": m["has_limits"], "x_unit": m["x_unit"],
            "path": str(LIMITS_PATH or (DS.path.parent / padb_limits.DEFAULT_NAME))}


@app.route("/api/limits", methods=["GET", "POST"])
def api_limits():
    if request.method == "GET":
        return jsonify(_limits_payload())
    body = request.get_json(silent=True) or {}
    clean, err = padb_limits.validate(body.get("limits"))
    if err:
        return jsonify({"ok": False, "error": err}), 400
    path = LIMITS_PATH or (DS.path.parent / padb_limits.DEFAULT_NAME)
    with _bands_lock:
        try:
            padb_limits.save_file(path, clean, DS.x_unit)
        except OSError as exc:
            return jsonify({"ok": False, "error": "could not save %s: %s" % (path, exc)}), 500
        DS.set_limits(clean)
    return jsonify({"ok": True, **_limits_payload()})


# --- Band-windowed rendering of the EXISTING interactive views (option B) -----
# The heavy giant HTML is unopenable only because it embeds the whole dataset.
# Here we slice the parquet to one frequency band, write it back out as a CSV
# with the original headers, and run the REAL padb_v2 pipeline for that view on
# just that slice -- so the page the user gets is the identical interactive view
# (all controls, Site compare, stats), just band-sized so it actually loads.
_band_cache: dict = {}

# A band view is a FULL padb_v2 render that embeds every point in the band (per-condition
# stats/KDE for boxplot/distribution; all points for scatter). A full-range band is the
# whole dataset -- exactly the giant the viewer exists to avoid: it renders slowly and the
# resulting iframe can be tens of MB (looks blank/broken while it grinds). Guard: above this
# row count, serve a short "narrow the band" page for ANY band view (David 2026-09-24). The
# main overview plot stays available (server-side decimated) for picking a band.
VIEW_BAND_MAX_ROWS = int(os.environ.get("PADB_VIEW_BAND_MAX_ROWS") or 60000)   # env override: tests / unusually big machines
# Above this many points in the largest single named band, band views are flagged as
# "may load slowly" in the UI (David 2026-09-24) -- the band itself still opens.
SLOW_BAND_ROWS = 25000


def _effective_band_cap(ds=None) -> int:
    """The band-view row cap. A single named band must ALWAYS be openable, so when bands
    are defined the cap floors at the largest band's row count (David 2026-09-24: "limit
    max load size to the max number of points in the largest band"); otherwise the fixed
    default applies. Arbitrary zooms wider than the biggest band still hit the guard."""
    ds = ds if ds is not None else DS
    mx = getattr(ds, "max_band_rows", 0) if ds is not None else 0
    return max(VIEW_BAND_MAX_ROWS, int(mx or 0))


GUARD_BAND_BUTTONS = 40     # most named bands offered as buttons on the guard card


def _guard_band_buttons(filt=None) -> str:
    """The card's band buttons: one per NAMED band (a single named band always opens, whatever the cap), with the number of points
    it holds under the CURRENT filters. Each button moves the main page's window to that band and re-opens this view there.
    Empty string when the dataset has no named bands."""
    import html as _h
    try:
        bands = list(getattr(DS, "bands", None) or [])
    except Exception:  # noqa: BLE001
        bands = []
    if not bands:
        return ""
    out = []
    for b in bands[:GUARD_BAND_BUTTONS]:
        lo = b.get("wlo") if b.get("wlo") is not None else b.get("lo")
        hi = b.get("whi") if b.get("whi") is not None else b.get("hi")
        if lo is None or hi is None:
            continue
        try:
            cnt = int(DS.band_row_count(lo, hi, filt)) if hasattr(DS, "band_row_count") else int(b.get("count") or 0)
        except Exception:  # noqa: BLE001
            cnt = int(b.get("count") or 0)
        name = _h.escape(str(b.get("name") or "band"))
        dis = " disabled title='no points in this band under the current filters'" if cnt == 0 else ""
        out.append("<button type='button' class='bb' data-lo='%r' data-hi='%r'%s onclick=\"parent.openBandRange(%r,%r)\">%s <small>(%s points)</small></button>"
                   % (float(lo), float(hi), dis, float(lo), float(hi), name, format(cnt, ",")))
    more = len(bands) - GUARD_BAND_BUTTONS
    if more > 0:
        out.append("<span style='color:#777;font-size:12px'>and %d more band(s) -- use Segment step on the main page</span>" % more)
    return ("<p><b>Open one named band instead:</b></p><div class='bbs'>" + " ".join(out) + "</div>") if out else ""


def _band_guard_html(view: str, n: int, flo: float, fhi: float, filt=None) -> str:
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<style>body{font-family:Arial,sans-serif;margin:0;padding:28px;color:#333;"
        "background:#fff}.card{max-width:640px;margin:6vh auto;border:1px solid #e0905a;"
        "background:#fff7ef;border-radius:8px;padding:20px 24px}h2{margin:0 0 8px;color:#c04000}"
        "code{background:#eee;padding:1px 5px;border-radius:3px}.bbs{display:flex;flex-wrap:wrap;gap:6px}"
        ".bb,.ra{font:13px Arial;padding:4px 10px;border:1px solid #c07030;background:#fff;border-radius:4px;cursor:pointer}"
        ".bb:hover,.ra:hover{background:#ffe9d6}.bb:disabled{opacity:.45;cursor:default}</style></head><body>"
        f"<div class='card'><h2>Band too large for the {view} view</h2>"
        f"<p>This frequency band (<b>{flo:g} - {fhi:g}</b>) has <b>{n:,} points</b>. "
        f"A band view embeds every point in the band, so a band this large renders slowly "
        f"and produces a very heavy page &mdash; the case this viewer exists to avoid.</p>"
        "<p><b>What to do:</b> narrow the frequency band first &mdash; drag-select or use the "
        "modebar Zoom on the main overview plot above (it re-queries as you zoom), or type a "
        "smaller min/max and click <b>Update</b> &mdash; then open this view again. The main "
        "overview plot itself stays fast at any size (it is server-side decimated).</p>"
        + _guard_band_buttons(filt) +
        "<p><b>Or</b> tick <b>Render even if too large</b> beside <i>Full render</i> and open it again &mdash; it can be slow and "
        "needs a lot of memory, but it will render. "
        "<button type='button' class='ra' onclick=\"parent.renderAnyway()\">Render this band anyway</button></p>"
        f"<p style='color:#777;font-size:12px'>Threshold: {_effective_band_cap():,} points "
        "(a single named band always opens; wider ranges are capped here).</p></div></body></html>"
    )


def _inherited_html(spec, forced: bool = False) -> str:
    """The strip shown at the top of every custom plot: what it inherited from the main page. The data in the page IS already
    limited to these (window, sites, temperatures, serials, conditions, pass/fail); filters inside the plot narrow it further."""
    import html as _h
    try:
        m = DS.meta()
    except Exception:
        m = {}
    parts = ["window %g to %g %s" % (spec.lo, spec.hi, _h.escape(str(m.get("x_unit") or m.get("x_label") or "")))]
    if spec.sites:
        parts.append("Site: " + _h.escape(", ".join(spec.sites)))
    if spec.temps:
        parts.append("Temperature: " + _h.escape(", ".join(spec.temps)))
    if spec.serials:
        tot = len(m.get("serials") or [])
        real = [s for s in spec.serials if s != "__PADB_NO_SERIAL__"]
        parts.append("Serial Number: %d%s" % (len(real), (" of %d" % tot) if tot else ""))
    names = {d["id"]: d.get("name", "dim%s" % d["id"]) for d in (m.get("all_dims") or m.get("dims") or [])}
    for k, vals in sorted(spec.conds.items()):
        vv = [v for v in vals if v != "\u0000"]
        parts.append("%s: %s" % (_h.escape(str(names.get(k, "dim%s" % k))), _h.escape(", ".join(vv)) if vv else "none"))
    if spec.pf != "all":
        parts.append("Pass/fail: " + _h.escape("passing only" if spec.pf == "pass" else "failing only"))
    narrowed = len(parts) > 1
    return ('<div id="padb_inherited" style="font:12px system-ui,Segoe UI,sans-serif;background:#eef4ff;border-bottom:1px solid #c5d8f5;'
            'color:#234;padding:4px 12px"><b>Inherited from the main page:</b> ' + " &middot; ".join(parts) +
            ('' if narrowed else ' &middot; no other filters') +
            ' <span style="color:#667">-- this plot holds only that data; filters inside it narrow it further.</span>' +
            (' <b style="color:#b26a00">Rendered with the size guard overridden (may be slow / heavy).</b>' if forced else '') + '</div>')


def _with_inherited(text: str, spec, forced: bool = False, captured: str = "") -> str:
    """Put the inherited-filters strip right after <body ...> (a page without one is returned unchanged). `captured` (a saved
    snapshot) adds one line saying the in-plot settings at the moment of saving came with it."""
    m = re.search(r"<body[^>]*>", text, re.I)
    if not m:
        return text
    strip = _inherited_html(spec, forced)
    if captured:
        import html as _h
        strip = strip[:-len("</div>")] + ' <b style="color:#0a5">Saved snapshot: ' + _h.escape(captured) + '</b></div>'
    return text[:m.end()] + strip + text[m.end():]


def _clean_capture(cap) -> dict | None:
    """What the browser sent about the plot as the user left it: {state: {localStorage key -> value}, xrange: [lo, hi]|None,
    xtype: 'linear'|'log'|...}. Only plain strings under a padb_ key, size-capped; anything else is dropped (the file is
    written to disk and later opened by other people, so nothing here is trusted)."""
    if not isinstance(cap, dict):
        return None
    st = {}
    total = 0
    for k, v in (cap.get("state") or {}).items() if isinstance(cap.get("state"), dict) else []:
        if isinstance(k, str) and isinstance(v, str) and k.startswith("padb_") and len(k) < 400 and len(v) < 200000:
            total += len(k) + len(v)
            if total > 3_000_000:
                break
            st[k] = v
    xr = cap.get("xrange")
    if not (isinstance(xr, list) and len(xr) == 2 and all(isinstance(a, (int, float)) and not isinstance(a, bool) and abs(a) < 1e300 for a in xr)):
        xr = None
    xt = cap.get("xtype") if cap.get("xtype") in ("linear", "log") else None
    return {"state": st, "xrange": xr, "xtype": xt}


def _apply_capture(text: str, cap: dict, snap_id: str) -> str:
    """Make the saved page open where the user stopped: seed the page's remembered controls (once per snapshot, so a viewer's own later
    changes in their browser stick) and open on the captured x range."""
    if cap.get("xrange") and cap.get("xtype") in ("linear", "log"):
        lo, hi = cap["xrange"]
        if cap["xtype"] == "log":
            lo, hi = 10.0 ** lo, 10.0 ** hi
        text = re.sub(r"var X_WINDOW=[^;\n]*;", lambda _m: "var X_WINDOW=%s;" % json.dumps([lo, hi]), text, count=1)
    if cap.get("state"):
        seed = ("<script>(function(){try{var mk='padb_snap_'+%s;if(localStorage.getItem(mk))return;var S=%s;"
                "for(var k in S){localStorage.setItem(k,S[k]);}localStorage.setItem(mk,'1');}catch(e){}})();</script>"
                % (json.dumps(snap_id), json.dumps(cap["state"]).replace("</", "<\\/")))
        m = re.search(r"<head[^>]*>", text, re.I)
        text = (text[:m.end()] + seed + text[m.end():]) if m else (seed + text)
    return text


def _room_only() -> bool:
    """Room-only by the standard build's rule (padb_viewsel.is_room_only over the data's test steps and the job's room_values)."""
    rv = _viewer_job_settings(DS).get("room_values") or ["Room"]
    return _viewsel.is_room_only(getattr(DS, "temps", []) or [], rv)


def _viewer_job_recorded(ds) -> bool:
    """True when the build left a readable `padb_viewer_job.json` beside the parquet."""
    try:
        return isinstance(json.loads((Path(ds.path).parent / _viewsel.VIEWER_JOB_FILE).read_text(encoding="utf-8")).get("settings"), dict)
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def _viewer_job_settings(ds) -> dict:
    """The page-affecting job settings the build recorded in `padb_viewer_job.json` beside the parquet ({} if absent/bad)."""
    try:
        doc = json.loads((Path(ds.path).parent / _viewsel.VIEWER_JOB_FILE).read_text(encoding="utf-8"))
        s = doc.get("settings")
        if not isinstance(s, dict):
            return {}
        return {k: s[k] for k in _viewsel.viewer_job_keys() if k in s and s[k] not in (None, "")}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def _regroup_table(t2, names):
    """A lite boxplot cannot regroup in the page (it carries box statistics, not points). So the viewer builds the page on rows
    whose Group text keeps ONLY the dimensions the main view is grouped by: each "condition" on the page is then one group (a
    Site, say) and the page computes exact box statistics per group from the raw rows, as it always does. `names` are the
    main view's group labels ('Site', 'Serial Number', 'Temperature', a dimension name). Temperature is a separate trace
    dimension on the page already, so it adds nothing here. Unknown names are ignored; nothing in the data changes."""
    import pyarrow as pa
    import padb_plots
    want = {str(n).strip().lower() for n in (names or []) if str(n).strip()}
    want_serial = bool(want & {"serial number", "serial", "serial no", "serial num"})
    keep = want - {"serial number", "serial", "serial no", "serial num", "temperature", "temp"}
    if not keep and not want_serial:
        return t2
    df = t2.to_pandas()
    if "Group" not in df.columns:
        return t2
    known = set()
    for g in df["Group"].dropna().unique()[:5000]:
        known.update(k.strip().lower() for k in padb_plots._parse_group_kv(g))
    keep = keep & known                     # a name that is not a key of this data is ignored, never wipes the Group text
    if not keep and not want_serial:
        return t2
    cache = {}
    def _reduce(g):
        r = cache.get(g)
        if r is None:
            kv = padb_plots._parse_group_kv(g)
            r = "  ".join("%s: %s" % (k, v) for k, v in kv.items() if k.strip().lower() in keep) if keep else ""
            cache[g] = r
        return r
    df["Group"] = df["Group"].map(_reduce)
    ser = next((c for c in ("Serial Number", "Serial", "Serial No") if c in df.columns), None)
    if want_serial and ser:
        df["Group"] = (df["Group"] + "  Serial Number: " + df[ser].astype(str)).str.strip()
    if not keep and not want_serial:
        return t2
    return pa.Table.from_pandas(df, preserve_index=False)


def _render_view_band(view: str, flo: float, fhi: float, full: bool = False,
                      filt=None, force: bool = False, by=None) -> tuple[str, int]:
    """Render `view` (e.g. 'boxplot') for the frequency band [flo,fhi] via the
    real padb_v2 pipeline on a parquet slice. Returns (html_path, n_rows).
    Cached per (view, band, full, force).

    force=True renders even when the band is over the row cap (the user ticked "Render even if too large"): it can be slow
    and needs a lot of memory -- that is the user's call. (padb_v2's memory guard never applies here: it only looks at parquet,
    and a band view is built from a CSV slice.)

    full=False (default) is the fast "lite" render: for the boxplot it drops the
    per-point overlay (box_drop_points) so the page is small. full=True embeds
    every point -- slower/larger, but enables Show-points, live serial/Y
    re-filtering, and the Site Population Check."""
    import pyarrow as pa
    import pyarrow.parquet as pqm
    import pyarrow.compute as pc
    import pyarrow.csv as pacsv

    if not hasattr(DS, "band_row_count"):
        filt = None            # pandas engine: band views are unfiltered
    key = (view, round(flo, 6), round(fhi, 6), bool(full), bool(force),
           (filt.key() if isinstance(filt, FilterSpec) else json.dumps(filt, sort_keys=True, default=str)) if filt else "",
           json.dumps(_limits_list(DS), sort_keys=True),
           json.dumps(_viewer_job_settings(DS), sort_keys=True, default=str), _viewer_job_recorded(DS),
           json.dumps(list(by or []), sort_keys=True) if (view == "boxplot" and not full and by) else "")
    cached = _band_cache.get(key)
    if cached and os.path.exists(cached[0]):
        return cached

    if hasattr(DS, "band_row_count"):
        # DuckDB engine: count in-engine; only materialise the slice if it will be rendered.
        n = DS.band_row_count(flo, fhi, filt)
        t2 = None
    else:
        # Read the raw parquet once and reuse it across band requests (was re-read every call).
        t = getattr(DS, "_raw_table", None)
        if t is None:
            t = pqm.read_table(str(DS.path))
            try: DS._raw_table = t
            except Exception: pass
        col = pc.cast(t.column(DS.x_col), pa.float64())
        mask = pc.and_(pc.greater_equal(col, pa.scalar(flo)),
                       pc.less_equal(col, pa.scalar(fhi)))
        t2 = t.filter(mask)
        n = t2.num_rows

    # Large-band guard: any band view over the row cap gets a "narrow the band" page.
    # The cap floors at the largest named band so single-band views always render.
    if n > _effective_band_cap() and not force:
        tmp = Path(tempfile.mkdtemp(prefix="padbview_"))
        out = str(tmp / f"guard_{view}.html")
        with open(out, "w", encoding="utf-8") as f:
            f.write(_band_guard_html(view, n, flo, fhi, filt))
        _band_cache[key] = (out, n)
        return out, n
    if t2 is None:
        t2 = DS.band_table(flo, fhi, filt)

    if view == "boxplot" and not full and by:
        try:
            t2 = _regroup_table(t2, by)       # lite boxplot: one "condition" per main-view group (see _regroup_table)
        except Exception:
            pass                               # never fail a render over the grouping
    tmp = Path(tempfile.mkdtemp(prefix="padbview_"))
    band_csv = tmp / "band.csv"
    pacsv.write_csv(t2, str(band_csv))

    import padb_v2  # lazy: pulls in padb_plots/scipy only when a view is rendered
    cfg = {
        "views": [view],
        "title_prefix": f"Band_{flo:g}_{fhi:g}",
        "publish_to": "",          # never publish a scratch render
        "export_parquet": False,   # don't re-emit a parquet for the slice
    }
    # the page must name the REAL swept axis and unit (a Hz offset sweep must not fall back to "Frequency (MHz)")
    _m = DS.meta()
    if getattr(DS, "x_col", None):
        cfg["x_col"] = DS.x_col
    if _m.get("x_label"):
        cfg["x_label"] = _m["x_label"]
    if _m.get("x_unit"):
        cfg["x_unit"] = _m["x_unit"]
    cfg["_x_window"] = [float(flo), float(fhi)]   # the plots open on the main plot's x range
    # The job's page-affecting settings (uncertainty_includes, spec_direction, spec_interp, result_default, ...), recorded by the
    # build beside the parquet, so this plot shows and computes what the standard page does. No file -> nothing added.
    cfg.update(_viewer_job_settings(DS))
    # TWO band categories in a custom plot. Named bands = the MAIN page's bands, with the main page's own ranges (a band with no data
    # in this plot is greyed out); never the preset/auto starter padb_v2 would otherwise invent for a scratch folder. Auto Zoom Bands =
    # sub-ranges of the data THIS plot holds (to step into it); an offset axis gets them too (log-spaced) since 2026-12-15.
    try:
        xb = [] if getattr(DS, "band_axis", None) else [dict(b) for b in (DS.bands or []) if "lo" in b and "hi" in b]
    except Exception:
        xb = []
    cfg["_named_bands"] = xb
    cfg["_named_bands_path"] = str(BANDS_PATH) if (BANDS_PATH and xb) else ""
    cfg["_zoom_bands"] = []
    try:
        xs = DS.band_xs(flo, fhi, filt) if hasattr(DS, "band_xs") else [x for x in DS.distinct_x() if flo <= x <= fhi]
        cfg["_zoom_bands"] = padb_bands.auto_bands(xs, _m.get("x_unit") or "", target=4)
    except Exception:
        cfg["_zoom_bands"] = []
    # Some views key their remembered controls (browser localStorage) on results_dir alone, and the viewer serves every band from one
    # origin: with a shared name a box plot reopened on a NEW band restored the previous band's frequency range (a range outside this
    # band's data -> one empty category, "no data"). Scope the name to exactly what the page was built from, so a page only ever
    # remembers its own tweaks and always opens on the main page's current settings.
    import hashlib
    cfg["results_dir"] = "viewer_band_" + hashlib.sha1(repr(key).encode("utf-8")).hexdigest()[:12]
    if view == "boxplot" and not full:
        cfg["box_drop_points"] = True   # lite: exact stats, no per-point overlay
        cfg["_lite_by"] = list(by or [])  # the grouping the page was built on (shown beside its Group by control)
    # The Site Population Check needs a reference site. A build that recorded its settings (padb_viewer_job.json) is the authority:
    # it names one (a compare job) or none (the standard page then has no Site check, so neither does this plot). Only results with
    # no record keep the old default of the first site.
    if len(DS.sites) >= 2 and cfg.get("primary_site") not in DS.sites and not _viewer_job_recorded(DS):
        cfg["primary_site"] = DS.sites[0]
    if _limits_list(DS):
        cfg["limit_overrides"] = _limits_list(DS)   # data x-units; padb_v2 applies them before any view
    padb_v2.generate_report(band_csv, cfg, tmp)
    cands = sorted(tmp.glob(f"*_{view}.html"))
    out = str(cands[0]) if cands else ""
    # Efficiency: the band HTML is regenerated on every request (unlike the build-once
    # share HTML), and ~4.5 MB of it is inline Plotly.js re-embedded each time. Point it at
    # the viewer's own /plotly.js route instead, so the browser downloads/parses Plotly ONCE
    # and caches it across every band view -- each band HTML drops ~4.5 MB and the iframe
    # loads far faster (David 2026-09-24: "band render longer than the html"). Self-contained
    # inlining only matters for the shared .html files, not these in-server renders.
    if out:
        try:
            import padb_plots as _pp
            marker = "<script>" + _pp._get_plotlyjs() + "</script>"
            _t = Path(out).read_text(encoding="utf-8")
            if marker in _t:
                Path(out).write_text(
                    _t.replace(marker, '<script src="/plotly.js"></script>', 1), encoding="utf-8")
        except Exception:
            pass
    _band_cache[key] = (out, n)
    return out, n


def _fmt_secs(s: float) -> str:
    if s < 90:
        return "%d s" % max(1, round(s))
    if s < 5400:
        return "%d min" % round(s / 60)
    return "%.1f h" % (s / 3600)


@app.route("/api/estimate")
def api_estimate():
    """Rough cost of rendering `view` for the current band + filters, for the 'Render even if too large' tooltip. The model is
    padb_tiers' (fitted on full builds on this class of machine: an order-of-magnitude guide, not a stopwatch) and the memory
    figure is padb_sizeguard's measured bytes per row. A lite render is faster than the number; a view with no fitted model
    gets rows and memory only."""
    view = request.args.get("view", "boxplot")
    try:
        spec = _spec_from_request()
    except _BadSpec as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if not hasattr(DS, "band_cost"):
        return jsonify({"ok": False, "error": "no estimate on the pandas engine"})
    try:
        import padb_tiers
        import padb_sizeguard as sg
        rows, nx, nc = DS.band_cost(spec.lo, spec.hi, _filt_of(spec))
        secs = padb_tiers.predict_seconds(view, rows, nx, nc)
        mem = sg.BASE_BYTES + rows * sg.ANALYZE_BYTES_PER_ROW_FULL
        per = {v: padb_tiers.predict_seconds(v, rows, nx, nc) for v in ("scatter", "reference", "summary", "stat_summary", "boxplot")}
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)})
    cap = _effective_band_cap()
    txt = "This band: %s rows, %s x values, %s conditions.\nEstimated render time (full render): " % (
        format(rows, ","), format(nx, ","), format(nc, ","))
    txt += ", ".join("%s %s" % (v.replace("_", " "), _fmt_secs(s)) for v, s in per.items() if s is not None)
    txt += ".\nMemory: about %.1f GB.\nA rough guide fitted on this class of machine -- not a stopwatch; a lite render is faster." % (mem / 1e9)
    if rows <= cap:
        txt += "\nThis band is under the size cap, so no override is needed."
    return jsonify({"ok": True, "rows": rows, "n_x": nx, "n_cond": nc, "seconds": secs, "views": per,
                    "memory_bytes": int(mem), "over_cap": rows > cap, "text": txt})


@app.route("/view")
def api_view():
    view = request.args.get("view", "boxplot")
    try:
        spec = _spec_from_request()
    except _BadSpec as exc:
        return Response("<pre>bad filter spec: %s</pre>" % exc, mimetype="text/html", status=400)
    flo, fhi = spec.lo, spec.hi
    full = request.args.get("full", "0") in ("1", "true", "True")
    if view in _viewsel.NEEDS_ENV and _room_only():
        return Response(
            f"<pre>{view} needs multi-temperature data (a Room baseline + non-Room "
            f"readings) -- this dataset is Room-only, so it isn't available (same as the "
            f"html build, which omits it for Room-only data).</pre>", mimetype="text/html")
    force = request.args.get("force", "0") in ("1", "true", "True")
    try:
        try:
            by = [str(b) for b in (json.loads(request.args.get("by", "") or "[]") or [])]
        except Exception:
            by = []
        path, n = _render_view_band(view, flo, fhi, full=full, filt=_filt_of(spec), force=force, by=by)
    except Exception as exc:  # surface the real error in the iframe
        return Response(f"<pre>render error: {exc}</pre>", mimetype="text/html", status=500)
    if not path or not os.path.exists(path):
        return Response("<pre>render produced no output</pre>", mimetype="text/html", status=500)
    return Response(_with_inherited(Path(path).read_text(encoding="utf-8"), spec, force and n > _effective_band_cap()), mimetype="text/html")


def _save_view_files(view: str, spec: FilterSpec, full: bool, html_path: str, n: int, forced: bool = False,
                     capture: dict | None = None) -> tuple[Path, Path]:
    """Write the band view as ONE self-contained html (the viewer's /plotly.js reference replaced by the library itself)
    plus a sidecar json saying exactly what it was built from. Returns (html, sidecar)."""
    outdir = Path(DS.path).parent / "saved_views"
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", "%s_%g_%g_%s" % (view, spec.lo, spec.hi, stamp))
    note = ""
    if capture and (capture.get("state") or capture.get("xrange")):
        note = "opens with the in-plot settings (window, filters, table view) you had when you saved it"
    text = _with_inherited(Path(html_path).read_text(encoding="utf-8"), spec, forced, note)
    if note:
        text = _apply_capture(text, capture, stem)
    ref = '<script src="/plotly.js"></script>'
    if ref in text:
        i = text.index(ref)
        text = text[:i] + "<script>" + _PLOTLY + "</script>" + text[i + len(ref):]
    html = outdir / (stem + ".html")
    html.write_text(text, encoding="utf-8")
    side = outdir / (stem + ".json")
    side.write_text(json.dumps({
        "view": view, "render": "full" if full else "lite", "saved": time.strftime("%Y-%m-%d %H:%M:%S"),
        "parquet": Path(DS.path).name, "engine": type(DS).__name__, "rows_in_band": int(n),
        "filters": spec.to_dict(), "bands_file": str(BANDS_PATH) if BANDS_PATH else None,
        "limit_overrides": _limits_list(DS), "self_contained": ref not in text,
        "captured_in_plot": bool(note),
        "in_plot_x_range": (capture or {}).get("xrange"),
        "in_plot_settings": sorted(k for k in ((capture or {}).get("state") or {})) if note else [],
        "note": ("Snapshot of the page as built for these filters, plus the in-plot settings (window, filters, table view) at the moment of saving."
                 if note else "Snapshot of the page as built for these filters; adjustments made inside the page are not part of it."),
    }, indent=2, default=str), encoding="utf-8")
    return html, side


@app.route("/api/save-view", methods=["GET", "POST"])
def api_save_view():
    view = request.args.get("view", "boxplot")
    try:
        spec = _spec_from_request()
    except _BadSpec as exc:
        return jsonify({"ok": False, "error": "bad filter spec: %s" % exc}), 400
    full = request.args.get("full", "0") in ("1", "true", "True")
    try:
        force = request.args.get("force", "0") in ("1", "true", "True")
        try:
            by = [str(b) for b in (json.loads(request.args.get("by", "") or "[]") or [])]
        except Exception:
            by = []
        path, n = _render_view_band(view, spec.lo, spec.hi, full=full, filt=_filt_of(spec), force=force, by=by)
        if not path or not os.path.exists(path):
            return jsonify({"ok": False, "error": "render produced no output"}), 500
        cap = _clean_capture(request.get_json(silent=True)) if request.method == "POST" else None
        html, side = _save_view_files(view, spec, full, path, n, force and n > _effective_band_cap(), cap)
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True, "path": str(html), "sidecar": str(side), "bytes": html.stat().st_size})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?", default=None,
                    help="Results folder or a .parquet file "
                         "(default: the folder the viewer is run from / sits in)")
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--x", help="Exact x-axis column name (override auto-detect)")
    ap.add_argument("--value", help="Exact value column name (override auto-detect)")
    ap.add_argument("--no-open", action="store_true", help="Do not open a browser")
    ap.add_argument("--engine", choices=["duckdb", "pandas"], default=None,
                    help="Query engine (default duckdb if installed, else pandas; "
                         "env PADB_VIEWER_ENGINE also works)")
    ap.add_argument("--bands", help="JSON file of named frequency bands "
                    "(default: bands.json / padb_viewer_bands.json next to the parquet)")
    ap.add_argument("--filters", help="JSON file saying which conditions are exposed as filters "
                    "(default: padb_viewer_filters.json / filters.json next to the parquet)")
    ap.add_argument("--limits", help="JSON file of limit overrides "
                    "(default: padb_viewer_limits.json / limits.json next to the parquet)")
    ap.add_argument("--auto-bands", dest="auto_bands", action="store_true", default=True,
                    help="If no band file is found, auto-generate an editable starter "
                         "from the swept data (ON by default; an existing file always loads)")
    ap.add_argument("--no-auto-bands", dest="auto_bands", action="store_false",
                    help="Do NOT auto-generate a band file (an existing one still loads)")
    args = ap.parse_args(argv)

    global DS, BANDS_PATH, LIMITS_PATH, FILTERS_PATH
    target = Path(args.target).resolve() if args.target else _default_target()
    pqpath = _find_parquet(target)
    print(f"Loading {pqpath} ...", flush=True)
    t0 = time.time()
    DS = DataSet(pqpath, x_override=args.x, value_override=args.value, engine=args.engine)
    print(f"  [engine] {DS.engine}: ready in {time.time() - t0:.1f}s", flush=True)

    if args.bands:
        BANDS_PATH = Path(args.bands).resolve()
        DS.bands = _load_bands(BANDS_PATH, DS.x_unit)
    else:
        # Shared discovery: existing sidecar wins; otherwise auto-generate an editable
        # starter from the actual swept data (David 2026-09-24) and invite edits.
        DS.bands, bpath, created = padb_bands.find_or_create_bands(
            DS.distinct_x(), DS.x_unit, [pqpath.parent], allow_create=args.auto_bands,
            x_label=DS.x_label)
        BANDS_PATH = Path(bpath) if bpath else None
        if created and bpath:
            print(f"  [bands] no band file found -- auto-generated {len(DS.bands)} starter "
                  f"band(s) -> {Path(bpath).name}. Edit it to rename/re-range, then reload.",
                  flush=True)
        elif DS.bands and bpath:
            print(f"  [bands] loaded {len(DS.bands)} band(s) from {Path(bpath).name} "
                  f"(data unit {DS.x_unit or '?'})", flush=True)
    DS.compute_band_counts()
    fpath = Path(args.filters).resolve() if args.filters else _filterconfig.find_file([pqpath.parent])
    FILTERS_PATH = fpath if fpath else None
    if fpath and hasattr(DS, "set_filters"):
        fcfg, ferr = _filterconfig.load_file(fpath)
        if ferr:
            print(f"  [filters] {ferr} -- ignored", flush=True)
        elif not fcfg.is_default():
            unknown = DS.set_filters(fcfg)
            print(f"  [filters] {fpath.name} applied ({len(DS.dims)} condition filter(s) exposed"
                  + (f"; not in this data: {', '.join(unknown)}" if unknown else "") + ")", flush=True)
    lpath = Path(args.limits).resolve() if args.limits else padb_limits.find_file([pqpath.parent])
    LIMITS_PATH = lpath if lpath else None
    if lpath:
        lims, lerr = padb_limits.load_file(lpath, DS.x_unit)
        if lerr:
            print(f"  [limits] {lerr} -- ignored", flush=True)
        elif lims:
            DS.set_limits(lims)
            print(f"  [limits] {len(lims)} limit override range(s) from {lpath.name} applied", flush=True)
    global AXIS_DOC
    AXIS_DOC = padb_bands.read_axis_file(BANDS_PATH) if (BANDS_PATH and Path(BANDS_PATH).exists()) else None
    if AXIS_DOC:
        note = _apply_axis_bands(DS, AXIS_DOC)
        print("  [bands] " + (note + " -- the bands are ignored" if note else
              "%d band(s) on the condition '%s' (%s) from %s" % (len(DS.bands), AXIS_DOC["axis"], DS.band_axis["unit"], Path(BANDS_PATH).name)), flush=True)
    m = DS.meta()
    print(f"  {m['rows']:,} rows | x={m['x_label']} [{m['x_min']:.4g}..{m['x_max']:.4g}] "
          f"| value={m['value_label']} | sites={m['sites']}", flush=True)
    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Serving {url}  (Ctrl+C to stop)", flush=True)
    if not args.no_open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=port, threaded=True)


if __name__ == "__main__":
    main()
