"""
padb_v2.py — PADB Analytics V2.1

Single-scatter approach: one PADB Scatter (Type=80) CSV with Test Step encoding
temperature supplies all data needed for every plot view.

Views generated from one CSV:
  scatter       — accuracy-vs-frequency (room, per DUT)
  stat_summary  — parametric TI + TLL + Spec_supportable (room)
  boxplot       — box plots per condition / frequency / temperature
  distribution  — histogram / violin per condition / frequency
  env_coverage  — scatter all temperatures (environmental coverage)
  summary       — group-by-frequency summary with TLL band (all temps)

Usage (CLI):
    python padb_v2.py job_v2.json
    python padb_v2.py job_v2.json --csv path/to/Scatter.csv  # skip PADB run

Job JSON schema:
{
    "description": "...",
    "pod": "relative/or/absolute.pod",       # optional if --csv supplied
    "analytic": "Harmonics_Env_Dataset",     # scatter analytic name in pod
    "padb_exe": "C:\\...\\PADB-R.exe",       # optional if --csv supplied
    "results_dir": "v2_results",
    "padb_timeout": 1800,
    "title_prefix": "SG6311A Harmonics",
    "y_label": "Power (dBc)",
    "y_lim": [-120, 0],
    "room_values": ["Room"],                 # Test Step values treated as room temp
    "proportion": 0.90,
    "confidence": 0.90,
    "freq_scale": 1.0,                       # optional: multiply Frequency_MHz by this (e.g. 1e-6 if CSV stores Hz)
    "views": ["scatter", "stat_summary", "boxplot", "distribution",
              "env_coverage", "summary"],   # omit to auto-select based on data:
                                             #   Room-only  -> scatter, boxplot, reference,
                                             #                 summary, stat_summary
                                             #   multi-temp -> all six
    "room_only_full_views": False,          # DEPRECATED / no-op: summary + stat_summary are
                                             # Room-only DEFAULTS now (2026-09-15). Kept accepted
                                             # for back-compat. distribution/env_coverage still
                                             # never auto-added Room-only (need non-Room deltas)
    "env_coverage_csv": "",                  # optional: alternate CSV for env_coverage view (e.g. carrier power dBm)
    "env_coverage_y_label": "",             # y-axis label override for env_coverage when env_coverage_csv is set
    "env_coverage_y_lim": null,             # y-axis limits override [lo, hi] for env_coverage when env_coverage_csv is set
    "env_coverage_freq_scale": 1.0,         # freq_scale override for env_coverage when env_coverage_csv is set
    "compare_csv": {"SR": "path/to/sr.csv", "AMC2": "path/to/amc2.csv"},
                                             # optional: merge 2+ sites' own scatter CSVs into
                                             # one, tagging each row "Site: <name>" so Site
                                             # becomes a normal condition dimension everywhere.
                                             # Overrides csv_path when present.
    "primary_site": "SR",                   # which compare_csv site's population defines the
                                             # boxplot "Site Population Check" fence. Defaults
                                             # to the first key in compare_csv when omitted.
    "publish_to": ""                         # network path; omit key entirely to use the
                                              # default share (padb-tools-results, or
                                              # PADB-Compare when "compare_csv" is set), or
                                              # set to "" / false / null to opt out of publishing
}
"""
from __future__ import annotations

import padb_viewsel as _viewsel
import argparse
import datetime
import json
import html as _html
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

# Default publish destination for jobs that don't set their own "publish_to".
# Each job gets its own subfolder (named after its results_dir) so unrelated
# jobs don't collide. Set "publish_to": "" / false / null explicitly to opt out.
DEFAULT_PUBLISH_ROOT = r"\\srsnas01.srs.is.keysight.com\prod\MIDRF3\SG6311A\padb-tools-results"

# Same idea, but for cross-site compare_csv jobs -- a third top-level share
# tree alongside PADB-Simple (padb_make_job.py) and PADB-Interactive
# (padb_make_v2_job.py), added 2026-08-28 at the user's request so compare
# output doesn't keep landing in the generic padb-tools-results catch-all.
# Only takes effect when a job has no explicit "publish_to" of its own --
# every hand-authored compare job in this codebase's history so far sets
# "publish_to": "" to opt out entirely (see the accidental-publish incident
# in CLAUDE.md), so this only matters for a *new* compare job that omits it.
COMPARE_PUBLISH_ROOT = r"\\srsnas01.srs.is.keysight.com\prod\MIDRF3\SG6311A\PADB-Compare"

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import padb_bands
import padb_brand
from padb_names import filename_stem_variants

# ---------------------------------------------------------------------------
# Reuse V1.0 internals — same directory
# ---------------------------------------------------------------------------
try:
    import padb_plots as _pp
    _HAS_V1 = True
except ImportError:
    _HAS_V1 = False
    print("[WARN] padb_plots not found -- HTML rendering unavailable", file=sys.stderr)

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
__all__ = [
    "load_scatter",
    "generate_report",
]


# ===========================================================================
# 1.  Load & normalise
# ===========================================================================

class NoPlottableData(Exception):
    """A CSV has no usable measurement data to plot -- e.g. the analytic
    returned no matching test results for this database/site, so PADB wrote a
    default placeholder export (Model Number / PROCEDURE TIME columns, no
    numeric x-axis) instead of the real scatter. Carries a human-readable
    reason so the caller can log 'no matching test data' rather than a raw
    traceback. Real case: an SR-cloned Pulse pod whose Overshoot analytic had
    no result rows in the SR DB (2026-09-03)."""


def _diagnose_no_data(csv_path: Path, cfg: dict | None, detail: str = "") -> str:
    """Best-effort human reason for why a CSV yielded nothing to plot, from
    its own column names -- the 'good reference' being what a real scatter
    CSV looks like (a Frequency / X-value column plus a numeric measurement)."""
    try:
        cols = list(_pp._read_table(csv_path, nrows=0).columns)
    except Exception:
        cols = []
    has_x = any(("frequency" in c.lower() or "x value" in c.lower()) for c in cols)
    is_placeholder = any("procedure time" in c.lower() for c in cols) or bool(cols and not has_x)
    x_col = cfg.get("x_col") if cfg else None
    parts = []
    if x_col and cols and x_col not in cols:
        parts.append(f"the configured x_col {x_col!r} is not one of the CSV's columns")
    if not has_x:
        parts.append("there is no Frequency / X-value column to plot against")
    if is_placeholder:
        parts.append("the columns look like PADB's default placeholder export "
                     "(e.g. Model Number / PROCEDURE TIME) -- what PADB writes when the "
                     "analytic returns NO MATCHING TEST results for this database/site")
    reason = "no plottable measurement data"
    if parts:
        reason += " -- " + "; ".join(parts)
    reason += f". CSV columns: {cols}."
    if detail:
        reason += f" (loader detail: {detail})"
    return reason


def _log_build_failure(output_dir: Path, cfg: dict, csv_path: Path, reason: str) -> None:
    """Print a clear failure reason AND append it to build_failures.log in the
    results dir, so a plot build that can't proceed says *why* (e.g. 'no
    matching test data') instead of just a stack trace. Printed too, so the web
    app's per-job console log (webapp_console.log / 'View log') captures it."""
    prefix = (cfg.get("title_prefix") or cfg.get("description") or csv_path.stem) if cfg else csv_path.stem
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    block = (f"[{stamp}] BUILD FAILED: {prefix}\n"
             f"  CSV   : {csv_path}\n"
             f"  Reason: {reason}\n")
    print("\n" + block, flush=True)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        with open(output_dir / "build_failures.log", "a", encoding="utf-8") as fh:
            fh.write(block + "\n")
    except OSError:
        pass


# A self-contained view HTML embeds all its data plus Plotly inline. Past
# roughly this size a browser gets sluggish, and well past it (a few hundred
# MB) the page may not open at all -- it looks like "the plot produced no
# data" even though the data is all there. Warn with margin so it's diagnosed,
# not silently unrenderable. Real case (2026-09-03): an 8.5M-row / 7,662-
# offset phase-noise DCFM boxplot produced a 517MB HTML that wouldn't render.
VIEW_SIZE_WARN_MB = 80

# Auto-enable binary_encode above either threshold. binary_encode is plot-transparent
# -- it float32-packs the numeric arrays (Frequency/Value, boxplot vals_detail), changing
# only the file encoding/size, never a displayed value/statistic/plot -- so turning it on
# for large data is a pure size/latency optimization with no accuracy risk. Whichever
# trigger fires first wins. An explicit "binary_encode" in job.json (true OR false) always
# overrides this. Thresholds overridable per-job via binary_encode_auto_mb /
# binary_encode_auto_rows (set either to a huge value to effectively disable that trigger).
AUTO_BINARY_ENCODE_MB = 25
AUTO_BINARY_ENCODE_ROWS = 250_000


def _maybe_auto_binary_encode(cfg: dict, csv_path: Path, df) -> None:
    """Set cfg['binary_encode']=True when the CSV is large by size OR usable row count,
    unless job.json set it explicitly. Logs a NOTE with the reason."""
    if "binary_encode" in cfg:
        return  # explicit job.json setting always wins (either direction)
    try:
        mb = csv_path.stat().st_size / (1024 * 1024)
    except OSError:
        mb = 0.0
    rows = len(df)
    mb_thr = float(cfg.get("binary_encode_auto_mb", AUTO_BINARY_ENCODE_MB))
    rows_thr = int(cfg.get("binary_encode_auto_rows", AUTO_BINARY_ENCODE_ROWS))
    hit_mb = mb >= mb_thr
    hit_rows = rows >= rows_thr
    if hit_mb or hit_rows:
        cfg["binary_encode"] = True
        why = []
        if hit_mb:
            why.append(f"CSV {mb:.0f} MB >= {mb_thr:.0f} MB")
        if hit_rows:
            why.append(f"{rows:,} usable rows >= {rows_thr:,}")
        print(f"  NOTE: auto-enabled binary_encode ({' and '.join(why)}) -- float32-packs "
              f"numeric arrays to cut page size/latency (plot data unchanged); set "
              f'"binary_encode": false in job.json to override.', flush=True)


def _csv_to_parquet(csv_path: Path, out_path: Path) -> tuple[int, float, float]:
    """Stream a CSV to a zstd-compressed parquet (bounded memory). Returns
    (rows, csv_MB, parquet_MB). Raises on failure (caller decides what to do)."""
    import pyarrow.csv as pacsv
    import pyarrow.parquet as pq
    # newlines_in_values: some PADB Group/label cells contain embedded newlines
    # (e.g. Phase_Nose merged CSVs) -- without this the chunker desyncs and the
    # whole export fails ("CSV parser got out of sync with chunker").
    reader = pacsv.open_csv(
        str(csv_path),
        read_options=pacsv.ReadOptions(block_size=64 << 20),
        parse_options=pacsv.ParseOptions(newlines_in_values=True))
    writer = None
    rows = 0
    try:
        for batch in reader:
            if writer is None:
                writer = pq.ParquetWriter(str(out_path), batch.schema,
                                          compression="zstd", compression_level=9)
            writer.write_batch(batch)
            rows += batch.num_rows
    finally:
        if writer is not None:
            writer.close()
    smb = csv_path.stat().st_size / 1e6
    dmb = out_path.stat().st_size / 1e6 if out_path.exists() else 0.0
    return rows, smb, dmb


def _place_parquet(src: Path, dest: Path) -> str:
    """Put `src` at `dest` (hard link, else copy) and return how: "already there" only when `dest` IS the source or an identical
    copy (same size and modification time); a DIFFERENT file already at `dest` is a stale copy and is replaced. Before this a
    leftover copy from an earlier run was kept forever, so the viewer opened old data (Group strings and all) after the source
    had been regenerated."""
    import shutil
    try:
        if dest.exists():
            try:
                if dest.samefile(src):
                    return "already there"
            except OSError:
                pass
            a, b = dest.stat(), src.stat()
            if a.st_size == b.st_size and int(a.st_mtime) == int(b.st_mtime):
                return "already there"
            dest.unlink()
            how = "refreshed (the copy there was stale) and "
        else:
            how = ""
        try:
            os.link(src, dest)
            return how + "linked"
        except OSError:
            shutil.copy2(src, dest)
            return how + "copied"
    except OSError as exc:
        return "NOT placed (%s)" % exc


def _maybe_export_parquet(cfg: dict, csv_path: Path, output_dir: Path, df=None) -> None:
    """Write a compact parquet sidecar of the SOURCE csv next to the report, so
    padb_viewer.py can serve datasets too big to open as self-contained HTML.
    The raw CSV (not the loaded/filtered df) is exported, so the viewer sees the
    same columns the loader detects (x/value/Serial/Group incl. 'Site: ...').

    Gate: explicit cfg['export_parquet'] wins (true/false). Otherwise auto-export
    only when the CSV is LARGE by the same size/row thresholds as binary_encode --
    for compares AND non-compares alike. (Until 2026-09-21 this fired for *every*
    compare regardless of size, so a tiny switching-speed compare got a needless
    sidecar + a misleading "Large-dataset viewer" section on its index; the parquet
    viewer only helps when the self-contained HTML is too big to open. Set
    export_parquet:true to force one on a small job.) Never fails the build."""
    if csv_path.suffix.lower() == ".parquet":
        # The source IS a parquet: nothing to convert, and out_path may be the very
        # file being read (a sidecar already in the results dir) -- never touch it.
        # For a big dataset, COPY the source next to the report so the index offers
        # the same "Large-dataset viewer" link a CSV-derived sidecar gets (size is
        # judged by rows: a parquet is ~50-100x smaller than the CSV it replaces).
        explicit = cfg.get("export_parquet")
        big = df is not None and len(df) >= int(cfg.get("export_parquet_auto_rows",
                                                        AUTO_BINARY_ENCODE_ROWS))
        try:
            dest = output_dir / csv_path.name
            if csv_path.resolve() != dest.resolve():
                if explicit is False:
                    dest.unlink(missing_ok=True)      # opted out: no stale copy may keep the viewer link alive
                elif explicit is True or big or dest.exists():
                    # copy it (or REFRESH a copy an earlier run left: a viewer opened from this folder must show THIS data)
                    how = _place_parquet(csv_path, dest)
                    if how != "already there":
                        print(f"  NOTE: parquet source {csv_path.name} {how} next to the report "
                              f"for padb_viewer.py.", flush=True)
        except OSError as exc:  # pragma: no cover - never break a build
            _log_note(output_dir, f"parquet copy skipped for {csv_path.name}: {exc}")
        return
    out_path = output_dir / (csv_path.stem + ".parquet")

    def _drop_stale():
        # A rebuild that no longer exports must REMOVE any prior sidecar, else _write_index
        # keeps showing the "Large-dataset viewer" section from a stale .parquet (a small
        # compare built under the old compare-blanket rule). Makes a plot-job rerun self-clean.
        try:
            out_path.unlink(missing_ok=True)
        except OSError:
            pass

    explicit = cfg.get("export_parquet")
    if explicit is False:
        _drop_stale()
        return
    if explicit is not True:
        try:
            mb = csv_path.stat().st_size / (1024 * 1024)
        except OSError:
            mb = 0.0
        large = (mb >= float(cfg.get("export_parquet_auto_mb", AUTO_BINARY_ENCODE_MB))
                 or (df is not None
                     and len(df) >= int(cfg.get("export_parquet_auto_rows",
                                                AUTO_BINARY_ENCODE_ROWS))))
        if not large:
            _drop_stale()
            return
    try:
        rows, smb, dmb = _csv_to_parquet(csv_path, out_path)
    except Exception as exc:  # pragma: no cover - defensive; never break a build
        _log_note(output_dir, f"parquet export skipped for {csv_path.name}: {exc}")
        return
    ratio = (smb / dmb) if dmb else 0.0
    print(f"  NOTE: wrote parquet sidecar {out_path.name} ({rows:,} rows, "
          f"{smb:.0f} MB CSV -> {dmb:.1f} MB parquet, {ratio:.0f}x) -- open with "
          f"padb_viewer.py for large datasets a browser can't load as HTML.", flush=True)


def _inject_result_default(out_html: Path, cfg: dict) -> None:
    """A dataset holding several RESULTS (padbloader combined jobs: the dBc level plus
    dBm power results) carries a 'Result' condition dimension; the job's
    "result_default" names the one to show initially, so results in different units are
    never mixed on one axis until the user ticks another.  The views read the injected
    RESULT_DEFAULT in PADB_lockInit (applies only while the Result dim is un-narrowed,
    so a saved filter / lock still wins).  No-op without the key."""
    rd = cfg.get("result_default")
    if not rd:
        return
    try:
        txt = out_html.read_text(encoding="utf-8")
        i = txt.find("</head>")
        if i < 0:
            return
        tag = "<script>var RESULT_DEFAULT=%s;</script>\n" % json.dumps(str(rd)).replace("</", "<\\/")
        out_html.write_text(txt[:i] + tag + txt[i:], encoding="utf-8")
    except OSError as exc:  # pragma: no cover - never break a build
        print(f"    note: could not inject result_default into {out_html.name}: {exc}", flush=True)

# ---- Step by condition (job key `step_by_condition`) ---------------------------------------------------------------------
# A small bar on every view of the page: tick "Step by condition", pick a condition (Center Frequency, Carrier Number, ...) and
# step through its values with a button per value, Prev / Next, and All. Each step is applied through the view's OWN lock adapter
# (the same label-matched, best-effort path as "Lock these filters"), so the plot, tables and filters stay coupled and nothing
# is computed twice. Added to a page ONLY when the job asks for it (no key = the page is byte-identical to before).
STEP_MAX_VALUES = 60
_STEP_SKIP = re.compile(r"serial|unit id|dut id|s/n|datetime|test run|timestamp", re.I)


def _step_dims(df: pd.DataFrame) -> dict:
    """{condition label: [values in order]} of the Group conditions worth stepping through (2..STEP_MAX_VALUES values)."""
    if "Group" not in df.columns:
        return {}
    vals: dict[str, set] = {}
    for g in df["Group"].dropna().unique():
        for k, v in _pp._parse_group_kv(str(g)).items():
            if v not in (None, "") and not _STEP_SKIP.search(k):
                vals.setdefault(k, set()).add(str(v))
    out = {}
    for k, vs in vals.items():
        if 2 <= len(vs) <= STEP_MAX_VALUES:
            def _key(x):
                try:
                    return (0, float(x), x)
                except ValueError:
                    return (1, 0.0, x)
            out[k] = sorted(vs, key=_key)
    return out


_STEP_JS = r"""
(function(){
  var DIMS=%DIMS%, DEF_DIM=%DEFAULT%;
  var KEY='padb_step:'+(typeof PADB_LOCK_KEY!=='undefined'?PADB_LOCK_KEY:location.pathname);
  function st(){ try{return JSON.parse(localStorage.getItem(KEY)||'{}');}catch(e){return {};} }
  function sv(o){ try{localStorage.setItem(KEY,JSON.stringify(o));}catch(e){} }
  var names=Object.keys(DIMS); if(!names.length) return;
  var bar=null, idx=-1;
  function cur(){ var s=st(); return (s.on&&s.dim&&DIMS[s.dim])?s:null; }
  /* The values to step through are the ones in the CURRENT slice: the dimension's values that are ticked in the view's own filter
     when stepping starts (narrow the data first, then step through what is left). Captured once, so stepping never compounds. */
  function baseOf(dim){
    var reg=(typeof _padbLockReg!=='undefined')?_padbLockReg:null, d=null;
    try{ d=((reg&&reg.read&&reg.read())||{}).dims; d=d&&d[dim]; }catch(e){}
    var all=DIMS[dim], b=(d&&d.length)?all.filter(function(x){return d.indexOf(x)>=0;}):all.slice();
    return b.length?b:all.slice();
  }
  function vals(s){ return (s.base&&s.base.length)?s.base:DIMS[s.dim]; }
  function applyVal(dim,vals){
    var reg=(typeof _padbLockReg!=='undefined')?_padbLockReg:null; if(!reg||!reg.apply) return false;
    var o=(reg.read&&reg.read())||{}; o.v=1; o.dims=o.dims||{}; o.dims[dim]=vals;
    var ok; _padbLockApplying=true; try{ reg.apply(o); }finally{ _padbLockApplying=false; }
    var now=(reg.read&&reg.read())||{}, d=(now.dims||{})[dim];
    if(vals.length===DIMS[dim].length) return true;                     /* every value of the dimension: nothing narrowed is the success */
    return !!d&&d.length===vals.length&&d.every(function(x){return vals.indexOf(x)>=0;});
  }
  function go(i){
    var s=cur(); if(!s) return; var vs=vals(s); if(i<0) i=0; if(i>=vs.length) i=vs.length-1; idx=i;
    var ok=applyVal(s.dim,[vs[i]]); s.val=vs[i]; sv(s); draw(ok?'':'This view does not offer "'+s.dim+'" as a filter, so the step had no effect here.');
  }
  function all(){ var s=cur(); if(!s) return; applyVal(s.dim,vals(s).slice()); s.val=null; idx=-1; sv(s); draw(''); }
  function esc(t){ return String(t).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;'); }
  function draw(msg){
    if(!bar){
      bar=document.createElement('div'); bar.id='padb_step_bar';
      bar.style.cssText='margin:4px 8px;padding:4px 8px;border:1px solid #bbb;border-radius:4px;background:#f7f9fc;font:12px sans-serif;display:flex;flex-wrap:wrap;gap:6px;align-items:center';
      var anchor=document.getElementById('padb_lock_bar')||document.body.firstChild;
      if(anchor&&anchor.parentNode) anchor.parentNode.insertBefore(bar,anchor.nextSibling); else document.body.appendChild(bar);
    }
    var s=st(), on=!!(s.on&&s.dim&&DIMS[s.dim]);
    var h='<label title="Step through the values of one condition, one at a time, within the data you have selected now (the filter, plot and tables follow). Remembered in this browser for this page."><input type="checkbox" id="padb_step_on"'+(on?' checked':'')+'> <b>Step by condition</b></label>';
    if(s.on){
      h+=' <select id="padb_step_dim" title="Which condition to step through">'+names.map(function(n){ return '<option value="'+esc(n)+'"'+(n===s.dim?' selected':'')+'>'+esc(n)+' ('+DIMS[n].length+')</option>'; }).join('')+'</select>';
      if(on){
        var vs=vals(s);
        h+=' <button type="button" id="padb_step_prev" title="Previous value">&lsaquo; Prev</button>';
        vs.forEach(function(v,i){ var a=(s.val===v);
          h+='<button type="button" class="padb_step_val" data-i="'+i+'" style="padding:1px 7px;border:1px solid '+(a?'#0066cc':'#aaa')+';border-radius:3px;background:'+(a?'#0066cc':'#fff')+';color:'+(a?'#fff':'#222')+';cursor:pointer">'+esc(v)+'</button>'; });
        h+='<button type="button" id="padb_step_next" title="Next value">Next &rsaquo;</button> <button type="button" id="padb_step_all" title="Show all the values of the slice you started from (the filter you had when stepping began)">All</button>';
      }
    }
    if(msg) h+=' <span style="color:#b26a00">'+esc(msg)+'</span>';
    bar.innerHTML=h;
    var c=document.getElementById('padb_step_on'); if(c) c.onchange=function(){ var o=st();
      if(c.checked){ o.on=true; if(!o.dim) o.dim=(DEF_DIM&&DIMS[DEF_DIM])?DEF_DIM:names[0]; o.base=baseOf(o.dim); o.val=null; sv(o); idx=-1; draw(''); }
      else { if(o.dim&&DIMS[o.dim]) applyVal(o.dim,vals(o).slice()); o.on=false; o.val=null; sv(o); idx=-1; draw(''); } };
    var d=document.getElementById('padb_step_dim'); if(d) d.onchange=function(){ var o=st(); o.dim=d.value; o.val=null; o.base=baseOf(o.dim); sv(o); idx=-1; draw(''); };
    var p=document.getElementById('padb_step_prev'); if(p) p.onclick=function(){ go(idx<0?0:idx-1); };
    var n=document.getElementById('padb_step_next'); if(n) n.onclick=function(){ go(idx+1); };
    var a=document.getElementById('padb_step_all'); if(a) a.onclick=all;
    bar.querySelectorAll('.padb_step_val').forEach(function(b){ b.onclick=function(){ go(parseInt(b.getAttribute('data-i'),10)); }; });
  }
  function boot(tries){
    if(typeof _padbLockReg==='undefined'||!_padbLockReg||!_padbLockReg.apply){ if(tries<200) setTimeout(function(){ boot(tries+1); },300); return; }
    var s=st(); if(s.on&&s.dim&&DIMS[s.dim]&&s.val){ idx=DIMS[s.dim].indexOf(s.val); }
    draw('');
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',function(){ boot(0); }); else boot(0);
})();
"""


def _inject_step_by_condition(out_html: Path, cfg: dict, df: pd.DataFrame) -> None:
    """Add the "Step by condition" bar to a built page when the job asks for it (`step_by_condition`). No-op otherwise, so a job
    that does not set the key gets exactly the page it always got. Never fails a build."""
    if not cfg.get("step_by_condition"):
        return
    try:
        dims = _step_dims(df)
        if not dims:
            return
        txt = out_html.read_text(encoding="utf-8")
        i = txt.find("</head>")
        if i < 0:
            return
        js = _STEP_JS.replace("%DIMS%", json.dumps(dims).replace("</", "<\\/")).replace(
            "%DEFAULT%", json.dumps(str(cfg.get("step_default") or "")).replace("</", "<\\/"))
        out_html.write_text(txt[:i] + "<script>" + js + "</script>\n" + txt[i:], encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 -- pragma: no cover, never break a build
        print(f"    note: could not add the step-by-condition bar to {out_html.name}: {exc}", flush=True)


def _warn_if_view_too_large(out_html: Path, view: str, cfg: dict, output_dir: Path) -> None:
    """Flag a generated view whose file is large enough that a browser may
    struggle to (or can't) render it -- logged to build_failures.log and the
    console, with concrete size-reduction options, so an unrenderable page is
    diagnosed rather than mistaken for 'no plot data'."""
    try:
        mb = out_html.stat().st_size / (1024 * 1024)
    except OSError:
        return
    if mb < VIEW_SIZE_WARN_MB:
        return
    # Tips must be VIEW-AWARE -- suggesting an option that does nothing for this
    # view is worse than saying nothing. binary_encode is only wired into the two
    # views that embed the big raw numeric arrays (scatter: Frequency/Value;
    # boxplot: per-point vals_detail); scatter_decimate only thins the scatter
    # view's dense series. Both are no-ops on stat_summary/summary/env_coverage/
    # distribution, so don't recommend them there.
    binenc_view = view in ("scatter", "boxplot")
    decimate_view = view == "scatter"
    tips = []
    if binenc_view and not cfg.get("binary_encode"):
        tips.append('"binary_encode": true (float32-packs the embedded numeric arrays)')
    if decimate_view and cfg.get("scatter_decimate") in (None, False):
        tips.append('"scatter_decimate": "auto" (thins dense scatter series, keeps min/max/spikes)')
    tips.append("narrow the extraction (fewer frequency points / conditions / DUTs)")
    if view in ("boxplot", "stat_summary", "summary"):
        tips.append(f"the {view} x-axis is per-frequency -- over thousands of distinct "
                    f"frequencies (e.g. a wide phase-noise offset sweep) it isn't a meaningful "
                    f"view; use the scatter instead")
    # "no size optimizations" only makes sense for a view that HAS an encoding
    # lever (scatter/boxplot) and isn't already using it. On a boxplot that is
    # already binary-encoded and still too big, the size is inherent -> say so.
    opt_on = (bool(cfg.get("binary_encode")) if binenc_view else False) or \
             (cfg.get("scatter_decimate") not in (None, False) if decimate_view else False)
    if not binenc_view and not decimate_view:
        note = ""  # no encoding lever exists for this view
    elif opt_on:
        note = (f" (This view already uses {'binary_encode' if cfg.get('binary_encode') else 'scatter_decimate'}; "
                f"the remaining size is inherent to the data.)")
    else:
        note = " This job used no size optimizations."
    _log_note(output_dir,
              f"{out_html.name} is {mb:.0f} MB -- a self-contained page this large can be very "
              f"slow to open, and past ~a few hundred MB a browser may not render it at all "
              f"(it can look like 'no plot data' even though the data is present)."
              + note
              + " Options: " + "; ".join(tips) + ".")


def _log_note(output_dir: Path, text: str) -> None:
    """Append a non-fatal NOTE to build_failures.log (and print it). Used for
    'a build still succeeded, but here's something worth flagging' -- e.g. one
    site in a compare contributed no plottable rows."""
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] NOTE: {text}\n"
    print(line, flush=True)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        with open(output_dir / "build_failures.log", "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass


def load_scatter(csv_path: Path, cfg: dict | None = None) -> pd.DataFrame:
    """
    Load a PADB Scatter (Type=80) CSV that encodes all conditions and
    temperatures in a single file.

    Returns a normalised DataFrame with columns:
        Frequency_MHz, Value, Serial, Station, Group, Temperature,
        Upper_Limit, Lower_Limit, _val_col_name
    Plus _grp_<Key> columns for each key-value pair in the Group string.

    Delegates to V1.0's _load_scatter_for_stats → _parse_group_fields.
    Those functions already handle:
      - Column detection (frequency, value, serial, station, group, limits)
      - Test Step → Temperature extraction ("20.0 Deg C" → "20°C", "Room" → "Room")
      - _grp_<Key> expansion
    """
    if not _HAS_V1:
        raise RuntimeError("padb_plots is required for load_scatter")

    try:
        df = _pp._load_scatter_for_stats(csv_path, x_col=(cfg.get("x_col") if cfg else None))
    except ValueError as exc:
        # e.g. "x_col=... not found in CSV columns" -- turn the raw error into a
        # diagnosed 'no matching test data'-style reason for the failure log.
        raise NoPlottableData(_diagnose_no_data(csv_path, cfg, str(exc))) from exc
    if df is None or len(df) == 0:
        # Loaded, but every row dropped (no numeric x-axis, all-NA values, a
        # placeholder export, etc.) -- nothing to plot.
        raise NoPlottableData(_diagnose_no_data(csv_path, cfg, "0 usable rows after load"))
    df = _pp._parse_group_fields(df)

    # If Serial column came back empty (serial lives in Group string, not a standalone CSV column),
    # populate it from the first _grp_* column whose name contains "serial".
    if df["Serial"].replace("", pd.NA).isna().all():
        _ser_grp = next(
            (c for c in df.columns if c.startswith("_grp_") and "serial" in c.lower()),
            None,
        )
        if _ser_grp:
            df["Serial"] = df[_ser_grp].fillna("").str.strip()

    # Apply frequency scaling (e.g. PADB exports Hz but column header says MHz: set freq_scale=1e-6)
    freq_scale = cfg.get("freq_scale", 1.0) if cfg else 1.0
    if freq_scale != 1.0:
        df["Frequency_MHz"] = df["Frequency_MHz"] * freq_scale

    # Override Temperature 'Room' normalisation with cfg.room_values if provided
    if cfg:
        room_values = cfg.get("room_values", ["Room"])
        if room_values and room_values != ["Room"]:
            step_col = next(
                (c for c in df.columns if c.lower() == "test_step"), None
            )
            if step_col:
                is_room = df[step_col].str.strip().isin(room_values)
                df["Temperature"] = df["Temperature"].where(~is_room, "Room")

    return df


# ===========================================================================
# 2.  Renderer helpers
# ===========================================================================

def _cfg_for_view(base_cfg: dict, overrides: dict | None = None) -> dict:
    """Merge base cfg with per-view overrides."""
    merged = dict(base_cfg)
    if overrides:
        merged.update(overrides)
    return merged


def _write_placeholder(output_html: Path, title: str, message: str) -> None:
    """Write a minimal placeholder HTML for unimplemented/skipped views."""
    output_html.parent.mkdir(parents=True, exist_ok=True)
    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{title}</title></head><body>"
        f"<h2>{title}</h2><p>{message}</p></body></html>"
    )
    output_html.write_text(html, encoding="utf-8")


# ===========================================================================
# 3.  Renderers
# ===========================================================================

def render_scatter(
    df: pd.DataFrame,
    cfg: dict,
    output_html: Path,
) -> None:
    """
    Accuracy-vs-frequency scatter (all temperatures, with env_bar filter).
    Wraps V1.0 accuracy_vs_freq by writing a temporary CSV.
    """
    if df.empty:
        _write_placeholder(output_html, cfg.get("title", output_html.stem),
                           "No data rows found.")
        return

    _tmp = output_html.parent / "_v2_tmp_scatter.csv"
    try:
        _df_to_scatter_csv(df, _tmp)
        _pp.accuracy_vs_freq(_tmp, cfg, output_html)
    finally:
        _tmp.unlink(missing_ok=True)


def render_stat_summary(
    df: pd.DataFrame,
    cfg: dict,
    output_html: Path,
) -> None:
    """
    Parametric TI + TLL + Spec_supportable interactive chart (room temperature).
    Calls V1.0 _aggregate_stat_data + _build_stat_summary_html directly —
    no temp-CSV round-trip needed.
    """
    k_table = _pp._build_k_table()
    stat_data = _pp._aggregate_stat_data(df, cfg)
    all_serials = sorted({
        d["s"]
        for cd in stat_data
        for fs in cd.get("freq_stats", [])
        for d in fs.get("dut_vals", [])
    })
    title = cfg.get("title", output_html.stem)
    html = _pp._build_stat_summary_html(stat_data, k_table, df, cfg, title, all_serials)
    output_html.parent.mkdir(parents=True, exist_ok=True)
    output_html.write_text(html, encoding="utf-8")


def render_boxplot(
    df: pd.DataFrame,
    cfg: dict,
    output_html: Path,
) -> None:
    """
    Interactive box plots per frequency × condition × temperature.
    Wraps V1.0 stat_boxplot (interactive mode) via temp-CSV.

    TODO V2.0: Replace temp-CSV round-trip with a direct DataFrame renderer.
    """
    _tmp = output_html.parent / "_v2_tmp_boxplot.csv"
    try:
        _df_to_scatter_csv(df, _tmp)
        _pp.stat_boxplot(_tmp, cfg, output_html, interactive=True)
    finally:
        _tmp.unlink(missing_ok=True)


def render_distribution(
    df: pd.DataFrame,
    cfg: dict,
    output_html: Path,
) -> None:
    """
    Multi-temperature overlaid KDE distribution with ΔEnv analysis.
    Detects suspected uncompensated DUTs; supports derived correction and exclusion.
    """
    if df.empty:
        _write_placeholder(output_html, cfg.get("title", output_html.stem),
                           "No data rows found.")
        return
    title = cfg.get("title", output_html.stem)
    html = _pp._build_env_distribution_html(df, cfg, title)
    output_html.parent.mkdir(parents=True, exist_ok=True)
    output_html.write_text(html, encoding="utf-8")


def render_env_coverage(
    df: pd.DataFrame,
    cfg: dict,
    output_html: Path,
) -> None:
    """
    Interactive environmental delta TI plot with P/C sliders for Room and ΔEnv.

    Aggregates Room stats (mean, std, n per frequency) and paired delta stats
    for each non-Room temperature from the raw scatter DataFrame.  The k-factor
    table is embedded so JS can recompute UDE/LDE/TTU interactively.
    """
    if df.empty:
        _write_placeholder(output_html, cfg.get("title", output_html.stem), "No data rows found.")
        return

    k_table = _pp._build_k_table()
    env_data, cond_dims, non_room_temps, all_serials, all_ports = _pp._aggregate_env_coverage_data(df, cfg)
    help_panel_html = _pp._build_help_panel_html(
        df, [(f"_grp_{d['col']}", d["label"]) for d in cond_dims],
        pod_filter_expression=cfg.get("pod_filter_expression", ""),
    )
    has_segments = _pp._has_segmentable_spec(df) or bool(cfg.get("_named_bands")) or bool(cfg.get("_zoom_bands")) or _pp._inpage_zoom_ok(df, cfg)

    all_freqs = sorted(set(f for cd in env_data for f in cd["freqs"] if f is not None))
    freq_min = float(min(all_freqs)) if all_freqs else 0.0
    freq_max = float(max(all_freqs)) if all_freqs else 1.0

    log_x_cfg = cfg.get("log_x")
    log_x = bool(log_x_cfg) if log_x_cfg is not None else (freq_min > 0 and freq_max / max(freq_min, 1e-9) >= 100)

    title = cfg.get("title", output_html.stem)

    # Cross-site compare: detect a "Site" tag in the Group text; when >=2 sites and
    # a primary_site, enable the Site Population Check (SR-fence membership over
    # Room baseline OR ΔEnv drift, selectable in the panel).
    _ec_site_vals = set()
    if "Group" in df.columns:
        for _g in df["Group"].dropna().astype(str):
            _m = re.search(r"Site:\s*([^|]+?)(?:\s{2,}|$)", _g)
            if _m:
                _ec_site_vals.add(_m.group(1).strip())
    _ec_site_vals = sorted(_ec_site_vals)
    ec_primary_site = cfg.get("primary_site") or (_ec_site_vals[0] if len(_ec_site_vals) > 1 else None)
    ec_site_enabled = len(_ec_site_vals) > 1 and ec_primary_site in _ec_site_vals
    ec_site_btn_html = ""
    if ec_site_enabled:
        _ps = str(ec_primary_site).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        ec_site_btn_html = (
            '<div style="margin:6px 2px">\n'
            '  <button class="reset-btn" id="ec_site_btn" onclick="toggleEcSitePanel()">&#9654; Site Population Check</button>\n'
            '  <label style="font-size:11px;color:#555">&nbsp;Fence basis:'
            ' <label><input type="radio" name="ec_site_basis" value="room" checked onchange="updateEcSitePanel()">&nbsp;Room baseline</label>'
            ' <label><input type="radio" name="ec_site_basis" value="delta" onchange="updateEcSitePanel()">&nbsp;&Delta;Env drift</label></label>\n'
            '  <label style="font-size:11px;color:#555" title="Tukey fence multiplier: fence = Q1 - k*IQR .. Q3 + k*IQR. Lower k = stricter.">'
            '&nbsp;k&times;IQR: <input type="number" id="ec_site_k" value="1.5" min="0" step="0.1" style="width:52px" onchange="updateEcSitePanel()"></label>\n'
            f'  <span style="color:#888;font-size:11px">(each non-{_ps} DUT vs the {_ps} k&times;IQR fence)</span>\n'
            '</div>\n'
        )

    palette = [
        "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
        "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
        "#aec7e8", "#ffbb78", "#98df8a", "#ff9896", "#c5b0d5",
    ]

    html = _pp._build_env_coverage_html(
        env_data=env_data,
        cond_dims=cond_dims,
        title=title,
        # ΔEnv is always the right label for this view's actual data, so the
        # default is unchanged for every existing pod; the env_coverage_y_label
        # job.json key exists only for a pod whose delta axis needs a different
        # unit/wording (documented but previously unwired -- CLAUDE.md).
        y_label=cfg.get("env_coverage_y_label", "ΔEnv (dB)"),
        y_lim=None,          # auto-scale; delta values are much smaller than absolute power range
        log_x=log_x,
        freq_min=freq_min,
        freq_max=freq_max,
        palette=palette,
        freq_vals=all_freqs,
        k_table=k_table,
        non_room_temps=non_room_temps,
        all_serials=all_serials,
        all_ports=all_ports,
        default_P=cfg.get("proportion", 0.90),
        default_C=cfg.get("confidence", 0.90),
        results_dir=cfg.get("results_dir", ""),
        x_label=cfg.get("x_label", "Frequency (MHz)"),
        x_unit=cfg.get("x_unit", "MHz"),
        help_panel_html=help_panel_html,
        has_segments=has_segments,
        primary_site=ec_primary_site if ec_site_enabled else None,
        site_btn_html=ec_site_btn_html,
        cfg=cfg,
    )
    output_html.parent.mkdir(parents=True, exist_ok=True)
    output_html.write_text(html, encoding="utf-8")


def _dut_minmax_rows(fi, si, vals, n_f, n_s, use_min):
    """[freq_idx][dut_idx] matrix of the per-(freq, DUT) min (or max) of `vals`, as nested
    python lists of round(v, 6)/None.  Same result as
    `frame.dropna(subset=[col]).groupby([freq, serial])[col].agg(min|max).unstack().reindex(...)`
    but from precomputed integer codes (fi/si, -1 = no such freq/serial), so the Arrow-string
    Serial column is NOT re-taken/re-factorised for every column.  min/max are exact."""
    ok = (fi >= 0) & (si >= 0) & ~np.isnan(vals)
    fi, si, vals = fi[ok], si[ok], vals[ok]
    flat = fi * n_s + si
    cnt = np.bincount(flat, minlength=n_f * n_s)
    arr = np.full(n_f * n_s, np.inf if use_min else -np.inf)
    (np.minimum if use_min else np.maximum).at(arr, flat, vals)
    arr[cnt == 0] = np.nan
    arr = arr.reshape(n_f, n_s)
    return [[round(float(v), 6) if v == v else None for v in row] for row in arr]


def _split_sorted(keys, vals):
    """{key: values of that key, in original row order} -- same as
    `dict((k, g.to_numpy()) for k, g in groupby(keys)[vals])` but one stable argsort + split
    instead of iterating pandas groups.  Stable => each key's values keep their row order,
    so every downstream numpy reduction sums in the same order."""
    if len(keys) == 0:
        return {}
    uniq, inv = np.unique(keys, return_inverse=True)
    order = np.argsort(inv, kind="stable")
    parts = np.split(vals[order], np.cumsum(np.bincount(inv, minlength=len(uniq)))[:-1])
    return dict(zip(uniq, parts))


def _dut_mean_rows(fi, si, vals, n_f, n_s):
    """[freq_idx][dut_idx] matrix of the per-(freq, DUT) mean of `vals` as nested lists of
    round(v, 4)/None.  Same pandas groupby-mean kernel as before (so the float result is
    bit-identical), but keyed on precomputed integer codes instead of the Arrow string
    Serial column."""
    ok = (fi >= 0) & (si >= 0) & ~np.isnan(vals)
    if not ok.any():
        return [[None] * n_s for _ in range(n_f)]
    g = pd.DataFrame({"f": fi[ok], "s": si[ok], "v": vals[ok]}).groupby(
        ["f", "s"], sort=False)["v"].mean()
    arr = np.full((n_f, n_s), np.nan)
    arr[g.index.get_level_values(0).to_numpy(), g.index.get_level_values(1).to_numpy()] = g.to_numpy()
    return [[round(float(v), 4) if v == v else None for v in row] for row in arr]


def _modal_by_freq(frame, col: str) -> dict:
    """{frequency: modal value of `col`} over non-null rows.  Same result as
    `frame[freq-mask][col].dropna().mode().iloc[0]` per frequency (ties -> smallest value),
    in one groupby.  Frequencies with no value are absent."""
    s = frame[["Frequency_MHz", col]].dropna()
    if s.empty:
        return {}
    if s[col].dtype.kind == "f" and s["Frequency_MHz"].dtype.kind == "f":
        # numpy path: sort by (freq, value); count each distinct (freq, value) run; per freq
        # take the FIRST run (= smallest value) with the largest count.  Identical result to
        # the groupby/sort below (ties -> smallest value).
        f = s["Frequency_MHz"].to_numpy()
        v = s[col].to_numpy()
        o = np.lexsort((v, f))
        f, v = f[o], v[o]
        new = np.empty(len(f), dtype=bool)
        new[0] = True
        new[1:] = (f[1:] != f[:-1]) | (v[1:] != v[:-1])
        st = np.flatnonzero(new)
        cnt = np.diff(np.append(st, len(f)))
        pf, pv = f[st], v[st]
        fnew = np.empty(len(pf), dtype=bool)
        fnew[0] = True
        fnew[1:] = pf[1:] != pf[:-1]
        fst = np.flatnonzero(fnew)
        gmax = np.maximum.reduceat(cnt, fst)
        grp = np.cumsum(fnew) - 1
        is_max = cnt == gmax[grp]
        idxs = np.flatnonzero(is_max)
        _, first_pos = np.unique(grp[idxs], return_index=True)   # first max-count run per freq
        sel = idxs[first_pos]
        return dict(zip(pf[sel], pv[sel]))
    c = s.groupby(["Frequency_MHz", col]).size().rename("_n").reset_index()
    c = c.sort_values(["Frequency_MHz", "_n", col], ascending=[True, False, True], kind="stable")
    c = c.drop_duplicates("Frequency_MHz")
    return dict(zip(c["Frequency_MHz"], c[col]))


def render_summary(
    df: pd.DataFrame,
    cfg: dict,
    output_html: Path,
) -> None:
    """
    Group-by-frequency summary with TLL band — all temperatures combined.
    Computes mean/min/max/NP-TI per (condition × frequency) from raw scatter data.
    """
    import padb_stats as pst
    import padb_plots as _pp

    proportion = cfg.get("proportion", 0.90)
    confidence = cfg.get("confidence", 0.90)
    # Categorical box-identity label per frequency (same _freq_label_map the
    # boxplot uses, from the WHOLE df) so a GF key the boxplot stores matches
    # point-precisely in this view's per-freq GF recompute.
    _sum_flmap = _pp._freq_label_map(sorted(df["Frequency_MHz"].dropna().unique()), cfg.get("x_unit", "MHz"))

    _path_pat   = re.compile(r'^(rf|path|port|ch|channel)\s*\d*$', re.IGNORECASE)
    _serial_pat = re.compile(r'^[A-Z]{2,4}\d{4,}$')
    _serial_kws = ("serial", "unit id", "dut id", "s/n")
    _temp_kws   = ("temp", "temperature", "deg c", "deg f")

    all_grp = [c for c in df.columns if c.startswith("_grp_") and df[c].nunique(dropna=True) >= 2]

    def _is_exclude(col: str) -> bool:
        name = col.removeprefix("_grp_").lower()
        if any(kw in name for kw in _serial_kws + _temp_kws):
            return True
        vals = df[col].dropna().unique()
        if not len(vals):
            return False
        if all(_path_pat.match(str(v)) for v in vals):
            return True
        if all(_serial_pat.match(str(v)) for v in vals):
            return True
        return False

    cond_cols = [c for c in all_grp if not _is_exclude(c)]

    # Include port/path-labelled columns as conditions (RF1 vs RF2 etc. are meaningful)
    for col in all_grp:
        if col in cond_cols:
            continue
        vals = df[col].dropna().unique()
        if 1 < len(vals) <= 20 and all(_path_pat.match(str(v)) for v in vals):
            cond_cols.append(col)

    def _cond_label(row: pd.Series) -> str:
        parts = [f"{c.removeprefix('_grp_')}: {row[c]}" for c in cond_cols if pd.notna(row[c])]
        return "  ".join(parts) if parts else "All"

    df = df.copy()
    if cond_cols:
        # Label each DISTINCT combination of condition values once, then map it back
        # (was a row-wise apply over every row).
        _gid = df.groupby(cond_cols, sort=False, dropna=False).ngroup()
        _first = ~_gid.duplicated()
        _lab = {int(g): _cond_label(r) for g, (_, r) in zip(_gid[_first], df.loc[_first].iterrows())}
        df["_cond"] = _gid.map(_lab)
    else:
        df["_cond"] = df.apply(_cond_label, axis=1)

    # Build cond_dims for filter panels
    cond_dims = []
    for col in cond_cols:
        label  = col.removeprefix("_grp_")
        col_id = re.sub(r"\W+", "_", label)
        vals   = sorted(str(v) for v in df[col].dropna().unique() if str(v).strip())
        if len(vals) > 1:
            cond_dims.append({"col": label, "col_id": col_id, "label": label, "vals": vals})

    help_panel_html = _pp._build_help_panel_html(
        df, [(f"_grp_{d['col']}", d["label"]) for d in cond_dims],
        pod_filter_expression=cfg.get("pod_filter_expression", ""),
    )

    # Identify serial column so per-DUT means can be embedded for GF support
    _ser_col = next(
        (c for c in all_grp
         if any(kw in c.removeprefix("_grp_").lower() for kw in _serial_kws)),
        None
    )
    # Fall back to the already-standardized plain "Serial" column when the serial
    # isn't embedded in Group text at all (e.g. a real UHP amplifier pod where
    # Serial Number is a separate CSV column, not a Group dimension).
    if _ser_col is None and "Serial" in df.columns and df["Serial"].nunique(dropna=True) >= 1:
        _ser_col = "Serial"

    hi_spec_global = float("nan")
    lo_spec_global = float("nan")
    records: list[dict] = []

    for cond, cdf in df.groupby("_cond", sort=True):
        all_freqs = sorted(cdf["Frequency_MHz"].dropna().unique())

        # One groupby per condition instead of a boolean row filter per frequency (the
        # filters dominated wide-sweep builds: 7,662 x values -> 7,662 full-frame scans).
        # Row order within each frequency is preserved, so every numpy reduction below
        # sums in the same order as before.
        _cf = cdf[["Frequency_MHz", "Value"]].dropna()
        _vals_by_f = _split_sorted(_cf["Frequency_MHz"].to_numpy(), _cf["Value"].to_numpy())
        _empty = np.empty(0)

        # Spec per freq (modal Upper/Lower_Limit)
        _mode_hi = _modal_by_freq(cdf, "Upper_Limit")
        _mode_lo = _modal_by_freq(cdf, "Lower_Limit")
        spec_hi_list = [float(_mode_hi[f]) if f in _mode_hi else None for f in all_freqs]
        spec_lo_list = [float(_mode_lo[f]) if f in _mode_lo else None for f in all_freqs]

        g_hi = next((v for v in spec_hi_list if v is not None), None)
        g_lo = next((v for v in spec_lo_list if v is not None), None)

        means, mins, maxs, uttl_list, lttl_list = [], [], [], [], []
        for freq in all_freqs:
            vals = _vals_by_f.get(freq, _empty)
            if len(vals) == 0:
                for lst in (means, mins, maxs, uttl_list, lttl_list):
                    lst.append(None)
                continue
            means.append(round(float(np.mean(vals)), 6))
            mins.append(round(float(np.min(vals)), 6))
            maxs.append(round(float(np.max(vals)), 6))
            if len(vals) >= 3:
                tl, th, _ = pst.nonparam_tolerance_interval(vals, proportion, confidence)
                uttl_list.append(round(float(th), 6) if th is not None else maxs[-1])
                lttl_list.append(round(float(tl), 6) if tl is not None else mins[-1])
            else:
                uttl_list.append(maxs[-1])
                lttl_list.append(mins[-1])

        # Per-temperature breakdown for JS temperature filter and stat controls
        temps_in_cond = sorted(str(t) for t in cdf["Temperature"].dropna().unique())
        by_temp: dict = {}
        _tv_by: dict = {}
        _tv = cdf[["Temperature", "Frequency_MHz", "Value"]].dropna()
        if len(_tv):
            _tcodes, _tuniq = pd.factorize(_tv["Temperature"])
            _fu, _finv = np.unique(_tv["Frequency_MHz"].to_numpy(), return_inverse=True)
            _comb = _tcodes.astype(np.int64) * len(_fu) + _finv
            for _ck, _arr in _split_sorted(_comb, _tv["Value"].to_numpy()).items():
                _tv_by.setdefault(str(_tuniq[int(_ck) // len(_fu)]), {})[_fu[int(_ck) % len(_fu)]] = _arr
        for temp in temps_in_cond:
            _tvt = _tv_by.get(temp, {})
            t_ns, t_means_t, t_stds, t_mins_t, t_maxs_t = [], [], [], [], []
            for freq in all_freqs:
                vals_t = _tvt.get(freq, _empty)
                if len(vals_t) == 0:
                    t_ns.append(0); t_means_t.append(None); t_stds.append(None)
                    t_mins_t.append(None); t_maxs_t.append(None)
                    continue
                t_ns.append(int(len(vals_t)))
                t_means_t.append(round(float(np.mean(vals_t)), 6))
                t_stds.append(round(float(np.std(vals_t, ddof=1)) if len(vals_t) > 1 else 0.0, 6))
                t_mins_t.append(round(float(np.min(vals_t)), 6))
                t_maxs_t.append(round(float(np.max(vals_t)), 6))
            by_temp[temp] = {
                "n": t_ns, "mean": t_means_t, "std": t_stds,
                "min_data": t_mins_t, "max_data": t_maxs_t,
            }

        # Per-DUT means per frequency — embedded so JS can recompute aggregates
        # when the global filter is active (GF excludes specific DUTs).
        dut_info: list[dict] = []
        dut_vals: list[list] = []  # [freq_idx][dut_idx] = mean across all temps
        if _ser_col:
            dut_serials = sorted(str(s) for s in cdf[_ser_col].dropna().unique())
            dut_info = [{"s": s} for s in dut_serials]
            # Integer codes once per condition; one groupby-mean on them (same kernel => same bits).
            _mean_codes = (pd.Index(all_freqs).get_indexer(cdf["Frequency_MHz"]),
                           pd.Index(dut_serials).get_indexer(cdf[_ser_col]))
            _val_arr = pd.to_numeric(cdf["Value"], errors="coerce").to_numpy(dtype=float, na_value=np.nan)
            dut_vals = _dut_mean_rows(_mean_codes[0], _mean_codes[1], _val_arr,
                                      len(all_freqs), len(dut_serials))

        # Per-DUT mean per (temperature, freq) -- lets the per-point table honor the
        # temperature filter. dut_vals above is the cross-temperature POOLED mean; the
        # per-point table used it unconditionally, so it ignored the temp selection (a
        # Room-only lock still showed cross-temp DUT-mean fails -> count mismatch vs the
        # per-temperature views, David 2026-09-27). Same [temp][freq_idx][dut_idx] shape.
        # Only emitted when the condition spans >1 temperature, so single-temperature
        # datasets (many compares) pay nothing.
        dut_vals_by_temp: dict[str, list] = {}
        if _ser_col and len(temps_in_cond) > 1:
            for temp in temps_in_cond:
                _tm2 = (cdf["Temperature"] == temp).to_numpy(dtype=bool)
                dut_vals_by_temp[temp] = _dut_mean_rows(
                    _mean_codes[0][_tm2], _mean_codes[1][_tm2], _val_arr[_tm2],
                    len(all_freqs), len(dut_serials))

        # Per-DUT Limit/Spec/Uncertainty per frequency, same [freq_idx][dut_idx]
        # shape as dut_vals, so client-side segment detection can respect GF's
        # per-DUT exclusion -- excluding a DUT must also drop its own
        # spec/limit/uncertainty contribution at that frequency, not just its
        # measured value. Aggregated with min/max (tightest-wins), not mean --
        # unlike the measured Value, these should be constant per (freq, DUT);
        # mean would silently average together a genuine data conflict (e.g. a
        # datapak error recording two different spec values for the same
        # DUT/frequency) into a meaningless number.
        dut_spec_vals: dict[str, list] = {}
        _spec_codes = None
        if _ser_col:
            # Integer codes once per condition (not once per spec column).
            _spec_codes = (pd.Index(all_freqs).get_indexer(cdf["Frequency_MHz"]),
                           pd.Index(dut_serials).get_indexer(cdf[_ser_col]))
            for _col in ("Upper_Limit", "Lower_Limit", "Spec_Hi", "Spec_Lo", "Unc_Hi", "Unc_Lo"):
                if _col not in cdf.columns:
                    continue
                _agg = "min" if _col in ("Upper_Limit", "Spec_Hi", "Unc_Hi") else "max"
                dut_spec_vals[_col.lower()] = _dut_minmax_rows(
                    _spec_codes[0], _spec_codes[1],
                    pd.to_numeric(cdf[_col], errors="coerce").to_numpy(dtype=float, na_value=np.nan),
                    len(all_freqs), len(dut_serials), _agg == "min")

        # Per-temperature per-DUT limits, so the per-point table scores each DUT's
        # temp-scoped VALUE against the SAME temp's LIMIT. Some pods carry a
        # temperature-DEPENDENT spec (e.g. MaxPower: a looser lower limit at Room than
        # at 20/30 C); scoring the Room value against the cross-temp tightest limit then
        # invented false fails (David 2026-09-27: summary showed 80 fails vs 65 -- the 15
        # extra were Room points that pass Room's own looser limit but fail the tightest).
        # Same [temp][col][freq_idx][dut_idx] shape; only when >1 temperature.
        dut_spec_vals_by_temp: dict[str, dict] = {}
        if _ser_col and len(temps_in_cond) > 1:
            for temp in temps_in_cond:
                _tm = (cdf["Temperature"] == temp).to_numpy(dtype=bool)
                _tsv: dict[str, list] = {}
                for _col in ("Upper_Limit", "Lower_Limit", "Spec_Hi", "Spec_Lo", "Unc_Hi", "Unc_Lo"):
                    if _col not in cdf.columns:
                        continue
                    _agg = "min" if _col in ("Upper_Limit", "Spec_Hi", "Unc_Hi") else "max"
                    _tsv[_col.lower()] = _dut_minmax_rows(
                        _spec_codes[0][_tm], _spec_codes[1][_tm],
                        pd.to_numeric(cdf[_col], errors="coerce").to_numpy(dtype=float, na_value=np.nan)[_tm],
                        len(all_freqs), len(dut_serials), _agg == "min")
                dut_spec_vals_by_temp[temp] = _tsv

        # cond_keys: label -> value for each condition dimension
        cond_keys_dict = {}
        for col in cond_cols:
            label = col.removeprefix("_grp_")
            unique_in_cond = cdf[col].dropna().unique()
            cond_keys_dict[label] = str(unique_in_cond[0]) if len(unique_in_cond) == 1 else ""

        records.append({
            "condition":        cond,
            "cond_keys":        cond_keys_dict,
            "freqs":            [round(float(f), 6) for f in all_freqs],
            "freq_labels":      [_sum_flmap.get(float(f), str(f)) for f in all_freqs],
            "mean":             means,
            "min_data":         mins,
            "max_data":         maxs,
            "uttl":             uttl_list,
            "lttl":             lttl_list,
            "uttl_is_estimate": False,
            "spec_hi":          g_hi,
            "spec_lo":          g_lo,
            "spec_hi_list":     spec_hi_list,
            "spec_lo_list":     spec_lo_list,
            "by_temp":          by_temp,
            "temps":            temps_in_cond,
            "dut_info":         dut_info,
            "dut_vals":         dut_vals,
            "dut_vals_by_temp": dut_vals_by_temp,
            "dut_spec_vals":    dut_spec_vals,
            "dut_spec_vals_by_temp": dut_spec_vals_by_temp,
        })

        if np.isnan(hi_spec_global) and g_hi is not None:
            hi_spec_global = g_hi
        if np.isnan(lo_spec_global) and g_lo is not None:
            lo_spec_global = g_lo

    temps_all = sorted(set(t for r in records for t in r.get("temps", [])))
    freq_vals = sorted(float(f) for f in df["Frequency_MHz"].dropna().unique())
    freq_min  = freq_vals[0] if freq_vals else 0.0
    freq_max  = freq_vals[-1] if freq_vals else 1.0
    has_segments = _pp._has_segmentable_spec(df) or bool(cfg.get("_named_bands")) or bool(cfg.get("_zoom_bands")) or _pp._inpage_zoom_ok(df, cfg)

    # Cross-site comparison (compare_csv tags each row's Group text "Site: <name>"
    # before this function ever sees it -- see _build_compare_csv). "Site" already
    # flows through as a normal cond_cols/cond_keys dimension (same free-ride as
    # every other view), so this only needs to compute the coverage-gap banner --
    # the Site Population Check panel itself is built entirely client-side from
    # DATA/cond_keys, same as boxplot/stat_summary.
    all_sites = sorted({r["cond_keys"].get("Site") for r in records if r["cond_keys"].get("Site")})
    primary_site = cfg.get("primary_site")
    site_compare_enabled = bool(primary_site) and primary_site in all_sites and len(all_sites) > 1
    coverage_gap_html = ""
    if site_compare_enabled:
        def _norm_val(v):
            # Same rationale as boxplot's/stat_summary's identical helper:
            # different sites' own PADB extractions can format the same
            # numeric value with different trailing precision -- compare
            # numerically when possible so that never shows up as a false gap.
            try:
                return round(float(v), 6)
            except (TypeError, ValueError):
                return v

        def _site_coverage_gaps(dim_label: str, series) -> list:
            tmp = pd.DataFrame({"_site": df["_grp_Site"], "_v": series})
            tmp["_norm"] = tmp["_v"].map(lambda v: _norm_val(v) if pd.notna(v) else None)
            by_site = tmp.groupby("_site")["_norm"].apply(lambda s: set(s.dropna().unique()))
            all_vals = set().union(*by_site.tolist()) if len(by_site) else set()
            display = {}
            for norm, raw in zip(tmp["_norm"], tmp["_v"]):
                if norm is not None and norm not in display:
                    display[norm] = raw
            def _sort_key(v):
                return (0, v) if isinstance(v, (int, float)) else (1, str(v))
            lines = []
            for site in all_sites:
                missing = sorted((all_vals - by_site.get(site, set())), key=_sort_key)
                if missing:
                    shown = ", ".join(str(display.get(v, v)) for v in missing)
                    lines.append(f"<b>{site}</b> has no {dim_label} data for: {shown}")
            return lines

        _gap_lines = []
        _gap_lines += _site_coverage_gaps("Temperature", df["Temperature"])
        for _col in cond_cols:
            _label = _col.removeprefix("_grp_")
            if _label == "Site":
                continue
            if _pp._is_coverage_identifier_dim(_label):
                continue   # unique per-instance tag (datetime/run) -> never a real cross-site gap
            _gap_lines += _site_coverage_gaps(_label, df[_col])
        if _gap_lines:
            coverage_gap_html = (
                '<div style="background:#fff8e1;border:1px solid #e0c05a;border-radius:4px;'
                'padding:6px 12px;margin:4px 0;font-size:12px;color:#6b5a00">'
                '<b>Coverage gap across sites:</b> ' + ' &nbsp;|&nbsp; '.join(_gap_lines) + '</div>'
            )

    _pp._build_summary_html(
        records, cond_dims, cfg, output_html,
        hi_spec=hi_spec_global, lo_spec=lo_spec_global,
        freq_min=freq_min, freq_max=freq_max, freq_vals=freq_vals,
        temps_all=temps_all,
        help_panel_html=help_panel_html,
        primary_site=primary_site if site_compare_enabled else None,
        coverage_gap_html=coverage_gap_html,
        has_segments=has_segments,
    )


# ===========================================================================
# 4.  Temp-CSV helpers (bridge V1.0 functions that take a csv_path)
# ===========================================================================

def _df_to_scatter_csv(df: pd.DataFrame, out_path: Path) -> None:
    """
    Write a normalised DataFrame back to a PADB-compatible scatter CSV so
    V1.0 functions that still take a csv_path can consume it.

    Column mapping matches what _load_scatter_for_stats expects.
    """
    out = pd.DataFrame()
    out["Frequency (MHz)"] = df["Frequency_MHz"]
    out["Value"]           = df["Value"]
    out["Serial"]          = df.get("Serial", "")
    out["Station"]         = df.get("Station", "")
    out["Group"]           = df.get("Group", "")
    out["Test Step"]       = df.get("Temperature", "Room")
    if "Upper_Limit" in df.columns:
        out["Upper Limit (<=)"] = df["Upper_Limit"]
    if "Lower_Limit" in df.columns:
        out["Lower Limit (>=)"] = df["Lower_Limit"]
    # Spec / Uncertainty as columns too: the round trip would otherwise drop them (they were never in the Group text)
    for src, dst in (("Spec_Hi", "Upper Spec"), ("Spec_Lo", "Lower Spec"), ("Unc_Hi", "Upper Uncertainty"), ("Unc_Lo", "Lower Uncertainty")):
        if src in df.columns and df[src].notna().any():
            out[dst] = df[src]
    if "_val_col_name" in df.columns:
        name = df["_val_col_name"].iloc[0]
        out.rename(columns={"Value": name}, inplace=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(out_path, index=False)


# ===========================================================================
# 5.  Report orchestrator
# ===========================================================================

def render_reference_stats(
    df: pd.DataFrame,
    cfg: dict,
    output_html: Path,
) -> None:
    """Filter-coupled descriptive-statistics "1000 ft view": overall + pass/fail,
    Pareto by group, per-group descriptive stats. Aggregates over the FULL data
    (never decimated), so counts are accurate on large datasets."""
    if df.empty:
        _write_placeholder(output_html, cfg.get("title", output_html.stem), "No data rows found.")
        return
    import padb_refstats
    html = padb_refstats._build_reference_stats_html(df, cfg, cfg.get("title", output_html.stem))
    output_html.parent.mkdir(parents=True, exist_ok=True)
    output_html.write_text(html, encoding="utf-8")


_VIEW_FN = {
    "scatter":      render_scatter,
    "stat_summary": render_stat_summary,
    "boxplot":      render_boxplot,
    "distribution": render_distribution,
    "env_coverage": render_env_coverage,
    "summary":      render_summary,
    "reference":    render_reference_stats,
}

_VIEW_LABELS = {
    "scatter":      "Scatter (All Temps)",
    "stat_summary": "Statistical Summary (Room)",
    "boxplot":      "Box Plots",
    "distribution": "Distribution (Delta-Env)",
    "env_coverage": "Environmental Coverage",
    "summary":      "Summary (All Temps)",
    "reference":    "Reference Statistics",
    "histogram":    "Histogram",
}


def _interp_mask_fill(df: pd.DataFrame, col: str, use_log: bool,
                      method: str = "linear") -> int:
    """Fill remaining NaN `col` by interpolating the frequency-varying spec MASK
    between its defined breakpoints -- a "complex limit line" (phase-noise /
    broadband-noise masks are specified at a handful of offset breakpoints and
    interpolated between them, in log-frequency).

    method="linear" (default): piecewise-LINEAR between breakpoints (np.interp).
    method="pchip": monotone piecewise-cubic Hermite (shape-preserving) -- a
    SMOOTH mask that, unlike a plain cubic spline, provably never overshoots
    between breakpoints (no false limit dips that would misclassify passing
    points). Falls back to linear if SciPy is unavailable or there are <2
    breakpoints. Chosen over cubic spline deliberately: on the real 2.4G
    broadband-noise mask, a plain cubic spline overshot below ~893 passing points
    while PCHIP did not; PCHIP fit the recorded pass/fail status as well as linear
    with no overshoot risk.

    Opt-in only (spec_interp="linear"/"pchip"): most pods have either a constant
    spec or a STEP/staircase mask (spurs), where interpolation would be WRONG --
    those keep the default modal fill. Interpolates from the union of known
    breakpoints (one median value per breakpoint frequency); clamps at the mask
    ends (a held-constant limit past the first/last breakpoint, for both methods)."""
    import numpy as _np
    f = "Frequency_MHz"
    if col not in df.columns or f not in df.columns:
        return 0
    known = df.dropna(subset=[col])
    if known.empty:
        return 0
    bp = known.groupby(f)[col].median().sort_index()   # one value per breakpoint freq
    xf = bp.index.to_numpy(dtype=float)
    yv = bp.to_numpy(dtype=float)
    nullmask = df[col].isna()
    if not nullmask.any() or len(xf) < 1:
        return 0
    tf = df.loc[nullmask, f].to_numpy(dtype=float)
    if len(xf) < 2:
        vals = _np.full(len(tf), float(yv[0]))          # single breakpoint -> constant
    else:
        _log = use_log and bool((xf > 0).all()) and bool((tf > 0).all())
        xi = _np.log10(xf) if _log else xf
        ti = _np.log10(tf) if _log else tf
        if method == "pchip":
            try:
                from scipy.interpolate import PchipInterpolator as _Pchip
                pc = _Pchip(xi, yv)
                # Clamp targets to the breakpoint range so the ends hold constant
                # (match np.interp's clamping); PCHIP itself would extrapolate.
                vals = pc(_np.clip(ti, xi[0], xi[-1]))
            except Exception:
                vals = _np.interp(ti, xi, yv)            # SciPy missing -> linear
        else:
            vals = _np.interp(ti, xi, yv)                # linear; np.interp clamps at ends
    df.loc[df.index[nullmask.to_numpy()], col] = vals
    return int(nullmask.sum())


def _fill_spec_nulls(df: pd.DataFrame, spec_interp: str = "none") -> pd.DataFrame:
    """
    Fill NaN Upper_Limit / Lower_Limit using modal spec for matching condition × frequency.

    spec_interp="linear" (or "pchip" for a smooth, non-overshooting monotone mask)
    adds a final pass that interpolates a frequency-varying mask between its
    breakpoints in log-frequency -- see _interp_mask_fill. Default "none" preserves
    the modal-only behavior (safe for step/constant specs).

    Uses two passes to handle cases where some sub-groups (e.g. Port RF2) are entirely
    null and cannot self-fill:
      Pass 1 — fine grouping: all _grp_* columns + Frequency_MHz
      Pass 2 — coarser grouping: _grp_* columns minus path-selector columns + Frequency_MHz

    Path-selector columns are those whose values all match patterns like RF1, RF2, Port1, etc.
    """
    if "Upper_Limit" not in df.columns and "Lower_Limit" not in df.columns:
        return df

    _path_pat   = re.compile(r'^(rf|path|port|ch|channel)\s*\d*$', re.IGNORECASE)
    _serial_pat = re.compile(r'^[A-Z]{2,4}\d{4,}$')
    _serial_kws = ("serial", "unit id", "dut id", "s/n")

    all_grp = [c for c in df.columns if c.startswith("_grp_") and df[c].nunique(dropna=True) >= 1]

    def _is_exclude_col(col: str) -> bool:
        name_lower = col.removeprefix("_grp_").lower()
        if any(kw in name_lower for kw in _serial_kws):
            return True
        vals = df[col].dropna().unique()
        if not len(vals):
            return False
        if all(_path_pat.match(str(v)) for v in vals):
            return True
        if all(_serial_pat.match(str(v)) for v in vals):
            return True
        return False

    exclude_cols = {c for c in all_grp if _is_exclude_col(c)}
    coarse_grp = [c for c in all_grp if c not in exclude_cols] + ["Frequency_MHz"]
    fine_grp   = all_grp + ["Frequency_MHz"]

    def _group_mode_fill(frame: "pd.DataFrame", col: str, keys: list) -> "pd.Series":
        """Fill nulls in frame[col] with the modal non-null value of the row's
        `keys` group (ties -> smallest value, same as Series.mode().iloc[0]);
        groups with no non-null value stay null.  Vectorised: only the (few) rows
        that HAVE a limit are grouped, then merged back.  The old
        groupby(...).transform(python fn) called Python once per group, which is
        ~one group per row on wide sweeps (680k rows -> hours)."""
        known = frame.loc[frame[col].notna(), keys + [col]]
        if known.empty:
            return frame[col]
        cnt = (known.groupby(keys + [col], dropna=False, sort=False)
                    .size().rename("_n").reset_index())
        modes = (cnt.sort_values(["_n", col], ascending=[False, True], kind="stable")
                    .drop_duplicates(keys)[keys + [col]]
                    .rename(columns={col: "_mode"}))
        # an all-NaN object key column comes back float64 from groupby/reset_index;
        # restore the frame's dtypes so the merge keys line up
        modes = modes.astype({k: frame[k].dtype for k in keys})
        fill = frame[keys].merge(modes, on=keys, how="left")["_mode"]
        fill.index = frame.index
        return frame[col].fillna(fill)

    df = df.copy()
    for col in ("Upper_Limit", "Lower_Limit"):
        if col not in df.columns or not df[col].isna().any():
            continue
        total_null = int(df[col].isna().sum())

        # If no non-null values exist at all, there is nothing to fill from — skip silently.
        if df[col].notna().sum() == 0:
            continue

        # Pass 1: fine grouping
        df[col] = _group_mode_fill(df, col, fine_grp)
        after_p1 = int(df[col].isna().sum())

        # Pass 2: coarser grouping (drop path-selector dims) for still-null rows
        if df[col].isna().any() and coarse_grp != fine_grp:
            df[col] = _group_mode_fill(df, col, coarse_grp)
        after_p2 = int(df[col].isna().sum())

        n_filled = total_null - after_p2
        if n_filled > 0:
            print(f"    Filled {n_filled:,} null {col} values from per-condition modal spec"
                  + (f" ({exclude_cols} excluded from pass-2 grouping)" if exclude_cols else ""),
                  flush=True)

        # Pass 3 (opt-in): interpolate a frequency-varying mask between breakpoints.
        # Modal fill can only fill a frequency that HAS a limit somewhere; a mask
        # defined at sparse breakpoints leaves every gap-frequency null, which then
        # renders as a flat fallback line. Linear (log-freq) interpolation draws the
        # true complex limit line and drives pass/fail correctly.
        if spec_interp in ("linear", "pchip") and df[col].isna().any() and df[col].notna().sum() >= 1:
            n_interp = _interp_mask_fill(df, col, use_log=True, method=spec_interp)
            if n_interp > 0:
                _how = "monotone PCHIP" if spec_interp == "pchip" else "linear"
                print(f"    Interpolated {n_interp:,} null {col} values across the mask "
                      f"breakpoints ({_how} in log-frequency)", flush=True)
            after_p2 = int(df[col].isna().sum())

        if after_p2 > 0:
            print(f"    WARNING: {after_p2:,} null {col} values remain unfilled "
                  f"(these rows will be hidden in pass-only mode)", flush=True)
    return df


def _finish_report(output_dir, prefix, generated, cfg, is_room_only=False):
    """Write the gallery index and publish (or opt out per cfg), then return the
    generated-file list. Shared by the normal multi-view path and the histogram
    branch so both handle index + publish identically."""
    _write_index(output_dir, prefix, generated, cfg, is_room_only=is_room_only)
    if "publish_to" in cfg:
        if cfg["publish_to"]:
            _publish(output_dir, Path(cfg["publish_to"]))
    else:
        publish_root = COMPARE_PUBLISH_ROOT if cfg.get("compare_csv") else DEFAULT_PUBLISH_ROOT
        _publish(output_dir, Path(publish_root) / output_dir.name)
    return generated


COMPRESS_AUTO_MB = 20             # pages at least this big get their data constants deflated


def _maybe_compress_page(out_html: Path, cfg: dict) -> None:
    """Deflate the very large embedded JSON constants of a built page (padb_compress).

    Job key `compress_data`: "auto" (default: only pages >= `compress_data_auto_mb`, 20 MB)
    | true (always) | false.  Plot-transparent -- the decoded text is byte-identical -- and
    never fatal: any failure leaves the page exactly as rendered."""
    mode = cfg.get("compress_data", "auto")
    if mode in (False, 0, "off", "false", "no"):
        return
    try:
        size = out_html.stat().st_size
        if mode == "auto" and size < float(cfg.get("compress_data_auto_mb", COMPRESS_AUTO_MB)) * 1e6:
            return
        import padb_compress
        r = padb_compress.compress_html(out_html)
        if r["changed"]:
            print(f"    Compressed embedded data: {r['before'] / 1e6:.0f} MB -> {r['after'] / 1e6:.0f} MB "
                  f"({r['n']} constants; set \"compress_data\": false to disable)", flush=True)
    except Exception as exc:                      # never fail a build over a size optimisation
        print(f"    NOTE: data compression skipped ({exc})", flush=True)


# Heaviest first, so the slowest view starts immediately and the cheap ones fill the
# remaining worker slots (total time ~ the slowest single view, not the sum).
_PARALLEL_VIEW_ORDER = ["boxplot", "stat_summary", "summary", "reference",
                        "env_coverage", "distribution", "scatter"]
PARALLEL_AUTO_ROWS = 200_000      # below this a worker's re-load costs more than it saves


def _parallel_worker_count(cfg: dict, views: list, rows: int) -> int:
    """How many worker processes to render the views with (1 = the serial loop).

    Job key `parallel_views`: "auto" (default) | true | false.  Auto turns it on only for
    big data (>= `parallel_views_auto_rows`, default 200k usable rows) with 2+ views, so
    small jobs and the QA suite keep the exact old single-process path.  `parallel_workers`
    caps the processes (default min(3, cpus // 4) -- each worker holds its own copy of the
    dataset, so memory, not CPU count, is the real limit)."""
    mode = cfg.get("parallel_views", "auto")
    if mode in (False, 0, "off", "false", "no"):
        return 1
    known = [v for v in views if v in _VIEW_FN]
    if len(known) < 2:
        return 1
    if mode == "auto" and rows < int(cfg.get("parallel_views_auto_rows", PARALLEL_AUTO_ROWS)):
        return 1
    cap = int(cfg.get("parallel_workers", min(3, max(1, (os.cpu_count() or 1) // 4))))
    return max(1, min(cap, len(known)))


def _render_views_parallel(views, cfg, csv_path, output_dir, prefix, n_workers, view_label_fn):
    """Render each view in its own worker process (`padb_v2.py --worker-view V`), at most
    `n_workers` at a time.  Every worker re-loads the same data and runs the SAME view
    function as the serial loop, so the pages are byte-identical to a serial build; only
    wall-clock changes.  Returns (generated, gen_pairs) in the requested view order.  A
    worker that fails gets the same placeholder page the serial path writes."""
    import subprocess, threading
    from concurrent.futures import ThreadPoolExecutor

    wcfg = {k: v for k, v in cfg.items() if not k.startswith("_")}
    wcfg.update({"csv_path": str(csv_path), "publish_to": "", "build_pdf_report": False,
                 "parallel_views": False})
    wcfg.pop("parquet_path", None)
    job_file = output_dir / ".padb_worker_job.json"
    job_file.write_text(json.dumps(wcfg, default=str), encoding="utf-8")

    known = [v for v in views if v in _VIEW_FN]
    for v in views:
        if v not in _VIEW_FN:
            print(f"  [SKIP] Unknown view '{v}'", flush=True)
    start_order = sorted(known, key=lambda v: (_PARALLEL_VIEW_ORDER.index(v)
                                               if v in _PARALLEL_VIEW_ORDER else 99))
    print(f"  Rendering {len(known)} views in parallel ({n_workers} worker processes): "
          f"{', '.join(start_order)}", flush=True)

    lock = threading.Lock()
    me = Path(__file__).resolve()
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")

    def run_one(view):
        status = output_dir / f".worker_{re.sub(r'[^\w]+', '_', view)}.json"
        try:
            status.unlink()
        except OSError:
            pass
        t0 = time.time()
        cmd = [sys.executable, str(me), str(job_file), "--csv", str(csv_path),
               "--out", str(output_dir), "--no-publish", "--worker-view", view]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", env=env)
        for line in proc.stdout:
            line = line.rstrip()
            if line.strip() and not line.lstrip().startswith(("=", "PADB Analytics")):
                with lock:
                    print(f"    [{view}] {line.strip()}", flush=True)
        rc = proc.wait()
        ok = False
        try:
            ok = bool(json.loads(status.read_text(encoding="utf-8")).get("ok"))
        except (OSError, ValueError):
            pass
        with lock:
            print(f"  {view_label_fn(view)} finished in {time.time() - t0:.0f}s "
                  f"({'ok' if ok and rc == 0 else 'FAILED rc=%s' % rc})", flush=True)
        return view, ok and rc == 0

    with ThreadPoolExecutor(max_workers=n_workers) as ex:
        results = dict(ex.map(run_one, start_order))

    generated, gen_pairs = [], []
    for v in known:
        html = output_dir / (re.sub(r"[^\w]+", "_", prefix) + "_" + re.sub(r"[^\w]+", "_", v) + ".html")
        if results.get(v) and html.exists():
            generated.append(html)
            gen_pairs.append((v, html))
        else:
            title = f"{prefix} — {view_label_fn(v)}"
            print(f"    [ERROR] {v} view failed in its worker process", flush=True)
            _write_placeholder(html, title, "Error: this view failed to build (see the run log)")
    for v in known:
        try:
            (output_dir / f".worker_{re.sub(r'[^\w]+', '_', v)}.json").unlink()
        except OSError:
            pass
    try:
        job_file.unlink()
    except OSError:
        pass
    return generated, gen_pairs


def _apply_limit_overrides(df, cfg: dict) -> int:
    """Job keys `limit_overrides` (inline list, already in the data's x unit -- what the viewer passes) or
    `limits_file` (path, relative to the job file; its x-range is converted to the data unit). Replaces the
    data's Upper/Lower Limit for rows in each x-range BEFORE any view is built, so every view's pass/fail,
    spec line and tables agree. See padb_limits.py for the exact semantics. Never fails the build; records a
    note for the index page. (The scatter and boxplot views reload their data from a temporary CSV that
    carries only Upper/Lower Limit, so they re-apply the same override after the reload --
    padb_limits.apply_from_cfg -- otherwise a spec carried in the Group text would silently win.)"""
    try:
        import padb_limits
        lims, src, err = padb_limits.resolve_from_cfg(cfg)
        if err:
            print(f"  [WARN] limit overrides ignored: {err}", flush=True)
            return 0
        if not lims:
            return 0
        n = padb_limits.apply_df(df, lims, "Frequency_MHz")
        cfg["_limits_note"] = (f"Limit overrides applied from {src}: {len(lims)} range(s), "
                               f"{n:,} of {len(df):,} rows. Pass/fail and the limit line follow "
                               f"the override, not the data's own limits.")
        print("  " + cfg["_limits_note"], flush=True)
        return n
    except Exception as exc:  # noqa: BLE001 -- never fail a build over an override
        print(f"  [WARN] limit overrides skipped: {exc}", flush=True)
        return 0


def _resolve_filter_config(cfg: dict) -> bool:
    """Job keys `filters_file` (path, relative to the job file) or `filter_config` (inline object) -- which
    condition dimensions the HTML views expose as filters (padb_core.filterconfig schema: show / hide / labels).
    Resolved to a plain dict in cfg["_filter_cfg"] (JSON-safe, so parallel workers get it) and a note for the
    index page. APPLIED by the scatter and reference views only so far; the other views still list every
    condition and the index says so (a feature must not silently apply in some views and not others). Never
    fails a build."""
    try:
        if cfg.get("filter_config") is None and not cfg.get("filters_file"):
            return False
        from padb_core import filterconfig as _fcm
        if cfg.get("filter_config") is not None:
            fc, src = _fcm.FilterConfig.from_dict(cfg["filter_config"]), "inline filter_config"
        else:
            lf = Path(cfg["filters_file"])
            if not lf.is_absolute():
                lf = Path(cfg.get("_job_dir") or ".") / lf
            if not lf.is_file():
                print(f"  [WARN] filters_file not found: {lf}", flush=True)
                return False
            fc, err = _fcm.load_file(lf)
            if err:
                print(f"  [WARN] filters_file ignored: {err}", flush=True)
                return False
            src = lf.name
        if fc.is_default():
            return False
        cfg["_filter_cfg"] = fc.to_dict()
        bits = []
        if fc.show is not None:
            bits.append("showing only " + ", ".join(fc.show))
        if fc.hide:
            bits.append("hiding " + ", ".join(fc.hide))
        if fc.labels:
            bits.append("custom labels (viewer only)")
        cfg["_filters_note"] = (f"Filter configuration from {src}: " + "; ".join(bits) + ". Applied in the Scatter and "
                                "Reference views; the other views still list every condition.")
        print("  " + cfg["_filters_note"], flush=True)
        return True
    except Exception as exc:  # noqa: BLE001 -- never fail a build over a filter configuration
        print(f"  [WARN] filter configuration skipped: {exc}", flush=True)
        return False


def _apply_size_tier(cfg: dict, df, views: list, explicit: bool, output_dir: Path) -> list:
    """Stage 5: predict the build cost of `views` from the dataset's size (padb_tiers) BEFORE building. Automatically
    chosen views that are predicted over budget are not built (reason + prediction recorded, parquet viewer
    recommended); explicitly requested views are never dropped, only reported. The outcome goes to cfg["_tier"],
    `tier.json` in the results folder and the index page. Job keys: `tiering` (false = off), `tier_budget_s`.
    Never fails a build."""
    try:
        t_opt = cfg.get("tiering", True)
        if t_opt is False or str(t_opt).lower() in ("false", "off", "0"):
            return views
        import padb_tiers
        from padb_core.conditions import parse_group
        groups = df["Group"].dropna().unique() if "Group" in df.columns else []
        n_cond = padb_tiers.count_conditions(
            groups, parse_group, lambda k: any(w in k.lower() for w in ("serial", "unit id", "dut id", "s/n")))
        n_x = int(df["Frequency_MHz"].nunique()) if "Frequency_MHz" in df.columns else 0
        p = padb_tiers.plan(len(df), n_x, n_cond, views, explicit,
                            float(cfg.get("tier_budget_s", padb_tiers.DEFAULT_BUDGET_S)))
        cfg["_tier"] = p
        try:
            Path(output_dir).mkdir(parents=True, exist_ok=True)
            (Path(output_dir) / "tier.json").write_text(json.dumps(p, indent=2), encoding="utf-8")
        except OSError:
            pass
        print(f"  Size tier: {p['tier']} ({p['stats']['rows']:,} rows, {p['stats']['n_x']:,} x, "
              f"{p['stats']['n_cond']:,} conditions) -- predicted build s: "
              + ", ".join(f"{v} {s}" for v, s in p["predictions"].items() if s is not None), flush=True)
        for note in p["notes"]:
            print("  [TIER] " + note, flush=True)
        return p["build"]
    except Exception as exc:  # noqa: BLE001 -- never fail a build over the planner
        print(f"  [WARN] size-tier planner skipped: {exc}", flush=True)
        return views


VIEWER_JOB_FILE = "padb_viewer_job.json"
VIEWER_JOB_FILE = _viewsel.VIEWER_JOB_FILE      # the page-affecting settings, recorded beside the results (see padb_viewsel)
VIEWER_JOB_KEYS = _viewsel.viewer_job_keys()


def _write_viewer_job(cfg: dict, output_dir: Path) -> None:
    """Record, beside the results, the page-affecting settings this build used (`padb_viewer_job.json`).
    Never fails a build; skipped for worker processes and for the viewer's own band renders."""
    if cfg.get("_worker_view") or cfg.get("_x_window"):
        return
    try:
        rec = {k: cfg[k] for k in VIEWER_JOB_KEYS if cfg.get(k) not in (None, "")}
        (output_dir / VIEWER_JOB_FILE).write_text(json.dumps(
            {"version": 1, "settings": rec}, indent=2, default=str), encoding="utf-8")
    except (OSError, TypeError, ValueError):
        pass


def _viewer_only(csv_path: Path, cfg: dict, output_dir: Path, message: str, prefix: str) -> list:
    """A dataset too big to build self-contained HTML pages from: build NO pages, only what the parquet viewer needs --
    the parquet itself beside an index.html that says so and opens the viewer (hard-linked, else copied), and a
    viewer_only.json record.  The Running Jobs panel reads the "[VIEWER ONLY]" line.  Job key `too_big_viewer`: false
    restores the old behaviour (refuse, exit 3)."""
    import shutil
    dest = output_dir / csv_path.name
    how = _place_parquet(csv_path, dest)
    cfg["_viewer_only_note"] = message
    print(f"  [VIEWER ONLY] too big for HTML pages -- no pages built; the parquet viewer is ready ({dest.name}: {how}). "
          f"Open {output_dir / 'index.html'} or run: py padb_viewer.py \"{output_dir}\"", flush=True)
    try:
        (output_dir / "viewer_only.json").write_text(json.dumps(
            {"message": message, "data": str(csv_path), "folder": str(output_dir),
             "viewer": 'py padb_viewer.py "%s"' % output_dir}, indent=2), encoding="utf-8")
    except OSError:
        pass
    _write_index(output_dir, prefix, [], cfg)
    return []


def generate_report(
    csv_path: Path,
    cfg: dict,
    output_dir: Path,
) -> list[Path]:
    """
    Load the scatter CSV once, then render each requested view.

    Parameters
    ----------
    csv_path:   Path to the PADB Scatter (Type=80) CSV.
    cfg:        Job configuration dict (see module docstring for keys).
    output_dir: Directory where HTML files are written.

    Returns
    -------
    List of paths to generated HTML files.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = cfg.get("title_prefix", csv_path.stem)
    _write_viewer_job(cfg, output_dir)

    # Big-data guard: building the pages needs ~10-20 KB of memory per row (measured), so a very large parquet is
    # refused HERE, with what to do instead, rather than thrashing the machine. Parallel workers are exempt (the
    # parent has already been through this). PADB_SIZE_GUARD=off overrides.
    if str(csv_path).lower().endswith(".parquet") and not cfg.get("_worker_view"):
        try:
            import padb_sizeguard
            _g = padb_sizeguard.require(csv_path, "analyze", views=cfg.get("views"))
            if _g["level"] == "warn":
                print(f"  [SIZE] {_g['message']}", flush=True)
        except padb_sizeguard.TooBig as _exc:
            print(f"\n  [TOO BIG] {_exc}\n", flush=True)
            if cfg.get("too_big_viewer", True):
                return _viewer_only(csv_path, cfg, output_dir, str(_exc), prefix)
            raise SystemExit(3)
        except Exception as _exc:  # noqa: BLE001 -- the guard is advice: never let it be the reason a build fails
            print(f"  [WARN] size check skipped: {_exc}", flush=True)

    # No-swept-x value-distribution view (e.g. switching speed: one number per
    # event, spec'd against a limit -- the pod's original analytics are Type=70
    # histograms). Routed here BEFORE load_scatter, which requires a numeric
    # Frequency/X axis this data doesn't have; padb_plots.histogram() reads the
    # CSV's measurement column directly.
    if cfg.get("views") == ["histogram"]:
        out_html = output_dir / (re.sub(r"[^\w]+", "_", prefix) + "_histogram.html")
        title = prefix + " - Histogram"
        print(f"  Rendering Histogram -> {out_html.name}", flush=True)
        try:
            _pp.histogram(csv_path, {**cfg, "title": title}, out_html)
            generated = [out_html]
        except Exception as exc:
            print(f"    [ERROR] {exc}", flush=True)
            _write_placeholder(out_html, title, f"Error: {exc}")
            generated = []
        _maybe_export_parquet(cfg, csv_path, output_dir)
        if cfg.get("build_pdf_report", False) and generated:
            _maybe_build_pdf_report(None, cfg, prefix, csv_path, output_dir,
                                    [("histogram", out_html)], lambda v: "Histogram")
        return _finish_report(output_dir, prefix, generated, cfg)

    print(f"  Loading scatter CSV: {csv_path.name}", flush=True)
    df = load_scatter(csv_path, cfg)
    try:   # report-only: an analytic whose name disagrees with its data (e.g. "Harmonics" holding line spurs)
        import padb_family_check
        _fm = padb_family_check.mismatch(csv_path)
        if _fm:
            _log_note(output_dir, "NAME vs DATA: " + _fm)
    except Exception:
        pass
    _apply_limit_overrides(df, cfg)
    _resolve_filter_config(cfg)
    if df.empty:
        msg = (
            f"No usable rows loaded from {csv_path.name} -- the x-axis/value column "
            f"auto-detection likely picked the wrong columns (see the [WARN] above). "
            f'Set "x_col" in job.json to the exact x-axis column name and re-run.'
        )
        print(f"  [ERROR] {msg}", flush=True)
        _write_placeholder(output_dir / "index.html", cfg.get("title_prefix", csv_path.stem), msg)
        return []
    df = _fill_spec_nulls(df, cfg.get("spec_interp", "none"))
    print(f"    Rows: {len(df):,}  |  Temps: {sorted(df['Temperature'].unique())}",
          flush=True)
    _maybe_auto_binary_encode(cfg, csv_path, df)
    # A parallel-view WORKER (cfg["_worker_view"]) re-does the cheap load/prep above so its
    # view renders from byte-identical data, but must not repeat the parent's one-time
    # side effects (parquet sidecar write, starter band-file creation) or race on them.
    _is_worker = bool(cfg.get("_worker_view"))
    if not _is_worker:
        _maybe_export_parquet(cfg, csv_path, output_dir, df)

    # Load alternate env_coverage CSV if specified
    ec_csv_raw = cfg.get("env_coverage_csv", "")
    df_ec: pd.DataFrame | None = None
    cfg_ec: dict | None = None
    if ec_csv_raw:
        ec_csv_path = Path(ec_csv_raw)
        if not ec_csv_path.is_absolute():
            ec_csv_path = csv_path.parent / ec_csv_raw
        ec_cfg_overrides: dict[str, Any] = {}
        if cfg.get("env_coverage_y_label"):
            ec_cfg_overrides["y_label"] = cfg["env_coverage_y_label"]
        if cfg.get("env_coverage_y_lim"):
            ec_cfg_overrides["y_lim"] = cfg["env_coverage_y_lim"]
        if cfg.get("env_coverage_freq_scale"):
            ec_cfg_overrides["freq_scale"] = cfg["env_coverage_freq_scale"]
        cfg_ec = _cfg_for_view(cfg, ec_cfg_overrides)
        print(f"  Loading env_coverage CSV: {ec_csv_path.name}", flush=True)
        df_ec = load_scatter(ec_csv_path, cfg_ec)
        df_ec = _fill_spec_nulls(df_ec, cfg.get("spec_interp", "none"))
        print(f"    Rows: {len(df_ec):,}  |  Temps: {sorted(df_ec['Temperature'].unique())}",
              flush=True)

    # Named bands for the "Segment by: Named bands" control (shared with the parquet
    # viewer). An existing sidecar next to the results ALWAYS loads; auto-generation of an
    # editable starter defaults ON (David 2026-09-24 -- "flip autobands on"; every build gets
    # an editable starter band file so the Named-bands step is always available). A job can
    # opt out with "auto_bands": false. Stored on cfg so every view builder inherits it
    # (see _cfg_for_view). Never fatal.
    if "_named_bands" not in cfg:
        try:
            _allow_auto = bool(cfg.get("auto_bands", True))
            if _is_worker:                    # the parent already created/loaded the band file
                _allow_auto = False
            _bands, _bpath, _bcreated = padb_bands.find_or_create_bands(
                df["Frequency_MHz"].dropna().tolist(), cfg.get("x_unit", "MHz"),
                [output_dir, csv_path.parent], allow_create=_allow_auto,
                x_label=cfg.get("x_label", "Frequency (MHz)"))
            cfg["_named_bands"] = _bands
            cfg["_named_bands_path"] = str(_bpath) if _bpath else ""
            if _bcreated and _bpath:
                print(f"  Auto-generated {len(_bands)} starter band(s) -> {Path(_bpath).name} "
                      f"(edit to rename/re-range; drives the 'Named bands' segment step)",
                      flush=True)
            elif _bands and _bpath:
                print(f"  Loaded {len(_bands)} named band(s) from {Path(_bpath).name} "
                      f"(drives the 'Named bands' segment step)", flush=True)
        except Exception as _exc:
            cfg["_named_bands"] = []
            print(f"  [bands] skipped ({_exc})", flush=True)

    # Pass/fail basis: does this dataset carry ANY numeric spec/limit to classify
    # points against? When it doesn't (no Upper/Lower Limit and no Spec_Hi/Lo
    # anywhere -- e.g. a VSWR compare whose limits are all NA and whose Test Event
    # Status is uniformly "P"), the All/Passing/Failing data filter is inert:
    # "Passing only" == "All" and "Failing only" empties the plot, which reads as a
    # broken filter. Each view disables the Passing/Failing choices + shows an
    # inline note in that case (David 2026-09-28: disable+note, chosen over a
    # hover-only tip and over hiding the control). Computed once here over the full
    # df so every view agrees, threaded via cfg -> injected as var HAS_SPEC_BASIS.
    # A live manual Spec/TLL override re-enables the control client-side (views with
    # an override field OR HAS_SPEC_BASIS in the value). Fail OPEN (True) on any
    # uncertainty -- never disable a working control by mistake.
    if "_has_spec_basis" not in cfg:
        try:
            _sb = any(
                _c in df.columns and df[_c].notna().any()
                for _c in ("Upper_Limit", "Lower_Limit", "Spec_Hi", "Spec_Lo")
            )
            cfg["_has_spec_basis"] = bool(_sb)
        except Exception:
            cfg["_has_spec_basis"] = True

    room_values = set(cfg.get("room_values", ["Room"]))
    is_room_only = set(df["Temperature"].dropna().unique()) <= room_values

    _explicit_views = "views" in cfg
    if "views" in cfg:
        views = cfg["views"]
    else:
        if is_room_only:
            # summary + stat_summary are useful for Room-only data too (per-condition
            # stats/TI vs spec -- no temperature deltas needed), so they're DEFAULTS now
            # (2026-09-15, David: "when there is no env data it is still useful to have a
            # summary plot for the room data"). env_coverage/distribution stay OFF -- they
            # compute deltas against Room and need non-Room data. room_only_full_views is
            # retained as an accepted no-op (these views are default now, not opt-in).
            views = _viewsel.views_for(True)
            print(f"    Room-only data detected -> default views: {views}", flush=True)
        else:
            views = _viewsel.views_for(False)
    if not _is_worker:
        views = _apply_size_tier(cfg, df, views, _explicit_views, output_dir)
    generated: list[Path] = []
    gen_pairs: list[tuple[str, Path]] = []

    def _view_label(view: str) -> str:
        # "Scatter"/"Summary" default to "(All Temps)" -- correct for the common
        # multi-temp case, but actively wrong when the data is genuinely Room-only
        # (e.g. via room_only_full_views). stat_summary is always "(Room)" by
        # design regardless of what other temps exist, so it's not affected.
        if is_room_only and view in ("scatter", "summary"):
            return _VIEW_LABELS[view].replace("(All Temps)", "(Room)")
        return _VIEW_LABELS[view]

    if _is_worker:
        views = [cfg["_worker_view"]]          # a worker renders exactly one view

    n_par = 1 if _is_worker else _parallel_worker_count(cfg, views, len(df))
    if n_par > 1:
        generated, gen_pairs = _render_views_parallel(
            views, cfg, csv_path, output_dir, prefix, n_par, _view_label)
        views = []                             # all rendered; skip the serial loop

    for view in views:
        fn = _VIEW_FN.get(view)
        if fn is None:
            print(f"  [SKIP] Unknown view '{view}'", flush=True)
            continue

        slug = re.sub(r"[^\w]+", "_", view)
        html_name = re.sub(r"[^\w]+", "_", prefix) + "_" + slug + ".html"
        out_html = output_dir / html_name

        if view == "env_coverage" and df_ec is not None:
            view_cfg = _cfg_for_view(cfg_ec, {"title": f"{prefix} — {_view_label(view)}"})
            use_df = df_ec
        else:
            view_cfg = _cfg_for_view(cfg, {"title": f"{prefix} — {_view_label(view)}"})
            use_df = df

        print(f"  Rendering {_view_label(view)} -> {html_name}", flush=True)
        try:
            fn(use_df, view_cfg, out_html)
            _inject_result_default(out_html, cfg)
            _inject_step_by_condition(out_html, cfg, use_df)
            generated.append(out_html)
            gen_pairs.append((view, out_html))
            _warn_if_view_too_large(out_html, view, cfg, output_dir)
            _maybe_compress_page(out_html, cfg)
        except Exception as exc:
            print(f"    [ERROR] {exc}", flush=True)
            _write_placeholder(out_html, view_cfg["title"], f"Error: {exc}")

    if _is_worker:
        # Tell the parent whether this view actually rendered (the except above swallows
        # errors into a placeholder page, which the exit code alone cannot reveal).
        try:
            (output_dir / f".worker_{re.sub(r'[^\w]+', '_', cfg['_worker_view'])}.json").write_text(
                json.dumps({"ok": bool(generated)}), encoding="utf-8")
        except OSError:
            pass
        return generated                       # parent writes the index / PDF / publish

    if cfg.get("build_pdf_report", False) and gen_pairs:
        _maybe_build_pdf_report(df, cfg, prefix, csv_path, output_dir, gen_pairs, _view_label)

    return _finish_report(output_dir, prefix, generated, cfg, is_room_only=is_room_only)


def _maybe_build_pdf_report(df, cfg, prefix, csv_path, output_dir, gen_pairs, view_label_fn):
    """Build the opt-in comprehensive multi-view PDF (headless-Chromium print).

    Fully guarded: any failure (module missing, browser not installed, a bad view)
    logs a NOTE and returns without disturbing the surrounding build.
    """
    try:
        import padb_pdf_report
    except Exception as exc:
        _log_note(output_dir, f"build-time PDF report skipped -- padb_pdf_report unavailable ({exc}).")
        return
    try:
        # Dataset summary for the cover page (all best-effort). df is None for a
        # histogram-only job (that branch never loads the scatter df).
        rows = n_duts = n_conds = temps = None
        spec = None
        if df is not None:
            rows = int(len(df))
            try:
                n_duts = int(df["Serial"].replace("", pd.NA).nunique(dropna=True)) if "Serial" in df.columns else None
            except Exception:
                n_duts = None
            try:
                grp_cols = [c for c in df.columns if c.startswith("_grp_") and df[c].nunique(dropna=True) >= 2]
                n_conds = int(df.groupby(grp_cols).ngroups) if grp_cols else 1
            except Exception:
                n_conds = None
            try:
                temps = ", ".join(sorted(str(t) for t in df["Temperature"].dropna().unique()))
            except Exception:
                temps = None
            hi = df["Upper_Limit"].notna().any() if "Upper_Limit" in df.columns else False
            lo = df["Lower_Limit"].notna().any() if "Lower_Limit" in df.columns else False
            spec = {(True, True): "Upper + Lower", (True, False): "Upper only",
                    (False, True): "Lower only", (False, False): "none in CSV"}[(bool(hi), bool(lo))]

        meta = {
            "title": cfg.get("title", prefix),
            "csv_name": Path(csv_path).name,
            "rows": rows,
            "n_duts": n_duts,
            "n_conds": n_conds,
            "temps": temps,
            "spec": spec,
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "view_labels": {v: view_label_fn(v) for (v, _p) in gen_pairs},
        }
        out_pdf = output_dir / (re.sub(r"[^\w]+", "_", prefix) + "_report.pdf")
        apply_filter = bool(cfg.get("pdf_report_apply_filter", False))
        filter_site = cfg.get("pdf_report_filter_site", "primary")
        print(f"  Building comprehensive PDF report -> {out_pdf.name}"
              f"{' (filter-aware)' if apply_filter else ''}"
              f"{' [site: ' + filter_site + ']' if (apply_filter and filter_site != 'primary') else ''}",
              flush=True)
        padb_pdf_report.generate_multiview_pdf(gen_pairs, out_pdf, meta,
                                               apply_filter=apply_filter, filter_site=filter_site)
    except Exception as exc:
        _log_note(output_dir, f"build-time PDF report failed ({exc}).")


# ===========================================================================
# 6.  Index page
# ===========================================================================

_VIEW_ORDER = list(_VIEW_FN.keys())
# View suffixes recognized when grouping the index. "histogram" isn't in
# _VIEW_FN (it's routed via a separate branch, not the 6-view dispatch table),
# but its files are still named "<prefix>_histogram.html" -- so it must be
# stripped here too, or a histogram analytic's group key keeps the "_histogram"
# suffix and the report link (named "<prefix>_report.pdf") never matches it.
_INDEX_VIEW_SUFFIXES = _VIEW_ORDER + ["histogram"]


def _index_group_key(stem: str) -> tuple[str, str | None]:
    """Split a generated HTML filename's stem into (analytic_prefix, view) by
    stripping a trailing "_<view>" suffix -- the exact naming convention
    generate_report() uses (f"{prefix}_{slug}.html"). Returns (stem, None)
    for a file that doesn't end in any known view suffix (not written by
    generate_report(), e.g. a stray file someone dropped in the output dir),
    so it falls back to being its own single-item group in _write_index()."""
    for view in _INDEX_VIEW_SUFFIXES:
        suffix = "_" + view
        if stem.endswith(suffix) and len(stem) > len(suffix):
            return stem[: -len(suffix)], view
    return stem, None


def _write_index(output_dir: Path, prefix: str, html_files: list[Path], cfg: dict,
                  is_room_only: bool = False) -> None:
    # Merge newly generated files with any pre-existing HTML files in the directory
    # so multiple job runs into the same output dir all appear in the index.
    existing = sorted(
        p for p in output_dir.glob("*.html")
        if p.name != "index.html" and p not in html_files
    )
    all_files = sorted(set(existing) | set(html_files), key=lambda p: p.stem.lower())

    # Group by analytic (the prefix each view's own filename shares) rather
    # than one flat alphabetical list -- a multi-analytic pod's views for
    # different analytics otherwise interleave with nothing showing which
    # analytic a link belongs to. Only worth the extra structure once there's
    # more than one analytic in this output_dir; a single-analytic dir keeps
    # the plain flat list it always had.
    groups: dict[str, list[tuple[Path, str | None]]] = {}
    for p in all_files:
        group_key, view = _index_group_key(p.stem)
        groups.setdefault(group_key, []).append((p, view))

    # Comprehensive build-time PDF report(s), if any -- named
    # "<sanitized-analytic-prefix>_report.pdf" (see _maybe_build_pdf_report),
    # so a report's stem-without-"_report" equals that analytic's group_key.
    pdf_reports = {
        p.name[: -len("_report.pdf")]: p
        for p in sorted(output_dir.glob("*_report.pdf"))
    }

    def _pdf_link_for(group_key: str) -> str:
        p = pdf_reports.get(group_key)
        if not p:
            return ""
        return (f'<li><a class="pdf" href="{p.name}">&#128196; '
                f'Comprehensive PDF report</a></li>')

    if len(groups) > 1:
        def _view_rank(view: str | None) -> int:
            return _VIEW_ORDER.index(view) if view in _VIEW_ORDER else len(_VIEW_ORDER)

        def _index_label(p: Path, view: str | None) -> str:
            # Only correct the label for files from *this* run (html_files) --
            # for pre-existing entries from an earlier run against a different
            # analytic, we don't know that analytic's temp coverage without
            # reloading its CSV, so they keep whatever label they were written
            # with (same as before this fix).
            if view is None:
                return p.stem.replace("_", " ")
            if is_room_only and view in ("scatter", "summary") and p in html_files:
                return _VIEW_LABELS[view].replace("(All Temps)", "(Room)")
            return _VIEW_LABELS.get(view, p.stem.replace("_", " "))

        sections = []
        for group_key in sorted(groups, key=str.lower):
            entries = sorted(groups[group_key], key=lambda pv: _view_rank(pv[1]))
            items = "".join(
                f'<li><a href="{p.name}">{_index_label(p, view)}</a></li>'
                for p, view in entries
            )
            items += _pdf_link_for(group_key)
            sections.append(f'<h3>{group_key.replace("_", " ")}</h3>\n<ul>{items}</ul>')
        items_html = "\n".join(sections)
    else:
        items = "".join(
            f'<li><a href="{p.name}">{p.stem.replace("_", " ")}</a></li>'
            for p in all_files
        )
        # A single-analytic dir: append its report link(s) (usually one).
        items += "".join(_pdf_link_for(k) for k in sorted(pdf_reports))
        items_html = f"<ul>{items}</ul>"

    # Large-dataset parquet sidecar(s), if any -- not browser-openable HTML, so
    # link them with viewer guidance rather than as a plain page. Also drop a
    # one-click Open_in_viewer.bat in the folder so a user doesn't have to type the
    # padb_viewer.py command (David's request 2026-09-17): it prefers a co-located
    # PADB_Viewer.exe, else runs padb_viewer.py from the tool dir or the share.
    parquets = sorted(output_dir.glob("*.parquet"))
    parquet_html = ""
    if parquets:
        _tools_dir = str(Path(__file__).resolve().parent)
        _share_viewer = (r"\\srsnas01.srs.is.keysight.com\prod\MIDRF3\SG6311A"
                         r"\padb-tools\tools\padb_viewer.py")
        _bat = (
            "@echo off\r\n"
            "REM Open the PADB large-dataset viewer on the parquet(s) in this folder.\r\n"
            "REM Generated by padb_v2.py -- double-click to launch the viewer in your browser.\r\n"
            'cd /d "%~dp0"\r\n'
            'if exist "PADB_Viewer.exe" ( start "" "PADB_Viewer.exe" & goto :eof )\r\n'
            f'set "V1={_tools_dir}\\padb_viewer.py"\r\n'
            f'set "V2={_share_viewer}"\r\n'
            'if exist "%V1%" ( py "%V1%" "%CD%" & goto :eof )\r\n'
            'if exist "%V2%" ( py "%V2%" "%CD%" & goto :eof )\r\n'
            'echo Could not find PADB_Viewer.exe or padb_viewer.py -- see index.html '
            'for manual steps.\r\n'
            "pause\r\n"
        )
        try:
            (output_dir / "Open_in_viewer.bat").write_text(_bat, encoding="utf-8")
        except OSError:
            pass
        plis = "".join(
            f'<li><a href="{p.name}">&#128202; {p.name}</a> '
            f'({p.stat().st_size / 1e6:.1f} MB)</li>' for p in parquets)
        # Primary path: an "Open in viewer" button that asks the (local) web app to
        # launch the viewer server-side -- a browser can't run a .bat from a link (it
        # just shows/downloads the text), and a downloaded .bat would run against the
        # wrong folder anyway. Falls back to the folder's Open_in_viewer.bat when this
        # page is opened off the share (file://) rather than through the web app.
        _viewer_script = (
            "<script>\n"
            "function _pnqOpenViewer(){\n"
            "  var m=document.getElementById('pnq_viewer_msg');\n"
            "  var parts=location.pathname.split('/').filter(Boolean);\n"
            "  var token=(parts[0]==='results')?parts[1]:null;\n"
            "  if(location.protocol==='file:'||!token){ m.textContent="
            "'Open this folder and double-click Open_in_viewer.bat to launch the viewer.'; return; }\n"
            "  m.textContent='Launching viewer...';\n"
            "  fetch('/api/open-viewer',{method:'POST',headers:{'Content-Type':'application/json'},"
            "body:JSON.stringify({token:token})})\n"
            "    .then(function(r){return r.json().then(function(d){return {ok:r.ok,d:d};});})\n"
            "    .then(function(x){ m.textContent = x.ok ? (x.d.msg||'Viewer launching in a new window.')"
            " : ('Could not launch: '+((x.d&&x.d.error)||'error')); })\n"
            "    .catch(function(){ m.textContent="
            "'Open this folder and double-click Open_in_viewer.bat to launch the viewer.'; });\n"
            "}\n"
            "function _pnqOpenFolder(){\n"
            "  var m=document.getElementById('pnq_viewer_msg');\n"
            "  var parts=location.pathname.split('/').filter(Boolean);\n"
            "  var token=(parts[0]==='results')?parts[1]:null;\n"
            "  if(location.protocol==='file:'||!token){ m.textContent="
            "'This folder is on disk beside the parquet file.'; return; }\n"
            "  fetch('/api/open-folder',{method:'POST',headers:{'Content-Type':'application/json'},"
            "body:JSON.stringify({token:token})})\n"
            "    .then(function(r){return r.json().then(function(d){return {ok:r.ok,d:d};});})\n"
            "    .then(function(x){ m.textContent = x.ok ? (x.d.msg||'Opened the folder.')"
            " : ('Could not open folder: '+((x.d&&x.d.error)||'error')); })\n"
            "    .catch(function(){ m.textContent='Open the results folder on disk to find the files.'; });\n"
            "}\n</script>\n")
        # Collapsed by default (the viewer is optional). Auto-expand ONLY when a
        # published view page is genuinely huge (>= VIEW_SIZE_WARN_MB) -- i.e. the
        # self-contained HTML is actually hard to open, so the viewer is worth
        # surfacing up front. Otherwise it stays a one-line collapsible entry.
        _view_htmls = [p for p in output_dir.glob("*.html") if p.name != "index.html"]
        _max_html_mb = max((p.stat().st_size / 1e6 for p in _view_htmls), default=0.0)
        _auto_open = _max_html_mb >= VIEW_SIZE_WARN_MB or bool(cfg.get("_viewer_only_note"))
        _open_attr = " open" if _auto_open else ""
        _big_note = (' &mdash; <span style="color:#b02a37;font-weight:600">too big for HTML pages; '
                     'use the viewer</span>'
                     if cfg.get("_viewer_only_note") else
                     f' &mdash; <span style="color:#b02a37;font-weight:600">large pages '
                     f'detected (~{_max_html_mb:.0f} MB); use the viewer</span>'
                     if _auto_open else
                     ' <span style="font-weight:400;color:#888">&mdash; only needed if a '
                     'page is too big to open</span>')
        parquet_html = (
            f'<details{_open_attr} style="margin:18px 0 4px">'
            f'<summary style="font-size:1.05em;color:#444;font-weight:bold;cursor:pointer">'
            f'Large-dataset viewer (optional){_big_note}</summary>'
            '<p style="font-size:.9em;color:#555"><b>You only need this if the interactive '
            'HTML plots above are too slow or too large to open comfortably.</b> The HTML '
            'plots have all the same analysis &mdash; the viewer just serves the data from a '
            'compact <b>parquet</b> sidecar and draws only the slice you’re looking at, so '
            'it stays fast on very large datasets. If the HTML plots open fine for you, you '
            'can ignore this.</p>'
            '<p><button type="button" onclick="_pnqOpenViewer()" style="font-size:14px;'
            'padding:4px 12px;cursor:pointer">&#9654; Open in viewer</button> '
            '<button type="button" onclick="_pnqOpenFolder()" style="font-size:14px;'
            'padding:4px 12px;cursor:pointer;margin-left:6px">&#128193; Open folder</button> '
            '<span id="pnq_viewer_msg" style="font-size:.85em;color:#555"></span></p>'
            '<p style="font-size:.85em;color:#555">The button works when this page is open '
            'through the web app (127.0.0.1:5000). Otherwise open <b>this folder</b> and '
            '<b>double-click Open_in_viewer.bat</b> (a browser can&rsquo;t run a .bat from a '
            'link), or run <code>py padb_viewer.py "&lt;this folder&gt;"</code>, or drop '
            '<code>PADB_Viewer.exe</code> here and double-click it.</p>'
            f'<ul>{plis}</ul>'
            + _viewer_script + '</details>')

    title = cfg.get("index_title", prefix)
    # Suppress per-job description when multiple jobs share the same output dir
    desc = cfg.get("description", "") if not existing else ""
    _vo = cfg.get("_viewer_only_note")
    viewer_only_html = ("<p style='background:#fde8e8;border:2px solid #c0392b;padding:8px 12px;border-radius:4px;overflow-wrap:anywhere;word-break:break-word;'>"
                        "<b>Too big for HTML pages on this machine &mdash; no pages were built.</b> The data is ready in the "
                        "parquet viewer below. " + _html.escape(str(_vo)) + "</p>") if _vo else ""
    _ln = cfg.get("_limits_note")
    lim_note_html = ("<p style='background:#fff3cd;border:1px solid #e0b84a;padding:6px 10px;border-radius:4px;overflow-wrap:anywhere;word-break:break-word;'>"
                     "<b>Limit overrides active.</b> " + _html.escape(_ln) + "</p>") if _ln else ""
    _tn = (cfg.get("_tier") or {})
    if _tn.get("notes"):
        lim_note_html += ("<p style='background:#fff3cd;border:1px solid #e0b84a;padding:6px 10px;border-radius:4px;overflow-wrap:anywhere;word-break:break-word;'>"
                          "<b>Size tier: " + _html.escape(str(_tn.get("tier"))) + ".</b> "
                          + _html.escape(" ".join(_tn["notes"])) + "</p>")
    _fn = cfg.get("_filters_note")
    if _fn:
        lim_note_html += ("<p style='background:#fff3cd;border:1px solid #e0b84a;padding:6px 10px;border-radius:4px;overflow-wrap:anywhere;word-break:break-word;'>"
                          "<b>Filter configuration active.</b> " + _html.escape(_fn) + "</p>")
    html = f"""<!DOCTYPE html>
<html>
<head><meta charset='utf-8'><title>{title}</title>
<style>
  body{{font-family:sans-serif;max-width:800px;margin:40px auto;}}
  h1{{font-size:1.4em;}} h3{{font-size:1.05em;margin:18px 0 4px;color:#444;}}
  li{{margin:6px 0;}}
  a{{color:#1f77b4;text-decoration:none;}} a:hover{{text-decoration:underline;}}
  a.pdf{{color:#b02a37;font-weight:600;}}
  .brand{{margin:0 0 14px;padding-bottom:10px;border-bottom:3px solid #e8002d;}}
</style>
</head>
<body>
<div class="brand">{padb_brand.logo_img(30)}</div>
<h1>{title}</h1>
{"<p>"+desc+"</p>" if desc else ""}
{viewer_only_html}{lim_note_html}
{items_html}
{parquet_html}
</body></html>"""
    (output_dir / "index.html").write_text(html, encoding="utf-8")
    print(f"  Index: {output_dir / 'index.html'}", flush=True)


# ===========================================================================
# 7.  Publish
# ===========================================================================

def _publish(source_dir: Path, dest_dir: Path) -> None:
    """Copy all HTML files to publish destination."""
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        for f in source_dir.glob("*.html"):
            shutil.copy2(f, dest_dir / f.name)
            copied += 1
        # Also publish any comprehensive PDF report(s) so the index link works
        # on the share, not just locally.
        for f in source_dir.glob("*_report.pdf"):
            shutil.copy2(f, dest_dir / f.name)
            copied += 1
        # Publish parquet sidecar(s) (tiny -- a giant CSV crushes to ~1 MB) so the
        # large-dataset viewer works off the share, and the viewer exe if the user
        # placed one here. Without the parquet, the index's viewer link is dead on
        # the share even though the HTML views published fine.
        for pat in ("*.parquet", "PADB_Viewer.exe", "*.bat"):
            for f in source_dir.glob(pat):
                shutil.copy2(f, dest_dir / f.name)
                copied += 1
        # Test-point reduction report(s), if any (advisory .txt/.csv beside the
        # data) -- so the published index's reduction link resolves too.
        for f in source_dir.glob("*_testpoint_reduction.*"):
            shutil.copy2(f, dest_dir / f.name)
            copied += 1
        print(f"  Published {copied} file(s) -> {dest_dir}", flush=True)
    except Exception as exc:
        print(f"  [WARN] Publish failed: {exc}", flush=True)


# ===========================================================================
# 8.  PADB runner (optional — skip with --csv)
# ===========================================================================

def _resolve_csv_path(csv_path: Path) -> Path:
    """
    If the configured/predicted csv_path doesn't exist, look for the real
    CSV PADB actually wrote in the same directory, using the identical
    filename-normalization rules find_csvs() applies in padb_run.py (via padb_names) (PADB
    replaces spaces with underscores and can normalize hyphens/dots too).
    A predicted csv_path (e.g. from padb_make_v2_job.py) can drift from
    reality -- this gives it one more chance before failing outright.

    Real incident this stricter matching was added for (2026-08-26): the
    original fallback used a fixed 15-character prefix of the predicted
    stem to fuzzy-match, e.g. "EP6_Closed_Loop" for
    "EP6_Closed_Loop_Phase_Noise_DCFM_at_Defined_Offsets_AMC2" -- but every
    scatter analytic in a multi-analytic pod commonly shares that same short
    prefix. When PADB genuinely never wrote the predicted CSV at all (here:
    OutputConfig_OutputCSV was off for this one AMC2 analytic, confirmed by
    only .txt/.pdf siblings existing, no .csv), this silently substituted a
    completely different, unrelated analytic's CSV -- specifically the
    pod's full continuous-sweep "DCFM" trace (288MB, sorts alphabetically
    first) in place of the small "DCFM at Defined Offsets" one -- producing
    a 213MB HTML mislabeled with the wrong analytic's title, no warning
    beyond an easy-to-miss log line. Replaced the length-based slug with a
    token-based check: every "word" in the predicted stem (split on
    non-alphanumeric boundaries) must appear in the candidate's own stem, so
    a candidate missing "Defined"/"Offsets" (or carrying the wrong
    "EFC"/"DCFM") can never match. No safe candidate -> return csv_path
    unchanged, so the caller's own "CSV not found" error path fires instead
    of a silent wrong-data substitution.
    """
    if csv_path.exists():
        return csv_path
    parent = csv_path.parent
    if not parent.exists():
        return csv_path

    all_stems = {p.stem: p for p in parent.glob("*.csv")}
    for stem in filename_stem_variants(csv_path.stem):
        if stem in all_stems:
            found = all_stems[stem]
            print(f"  CSV  : predicted '{csv_path.name}' not found -- using "
                  f"'{found.name}' (matched via PADB filename normalization)")
            return found

    predicted_tokens = set(re.findall(r"[A-Za-z0-9]+", csv_path.stem.lower()))
    candidates = []
    for p in sorted(parent.glob("*.csv")):
        candidate_tokens = set(re.findall(r"[A-Za-z0-9]+", p.stem.lower()))
        if predicted_tokens <= candidate_tokens:
            candidates.append(p)
    if candidates:
        # Shortest stem among token-superset matches is the tightest fit
        # (closest to the predicted name, least extra content).
        best = min(candidates, key=lambda p: len(p.stem))
        print(f"  CSV  : predicted '{csv_path.name}' not found -- using "
              f"'{best.name}' (fuzzy token match)")
        return best

    return csv_path


def _site_has_swept_x(df, x_col=None) -> bool:
    """True only if a site's CSV has a *genuine* swept x-axis: an x-like column
    AND a separate numeric value column to plot against it.

    The x-like column is found by, in priority order:
      1. an explicitly configured ``x_col`` (job.json), when it names a real
         numeric column -- this is how a non-'Frequency'-named swept axis
         (e.g. 'Rate (kHz)' for AM flatness, 'Vgg (V)' for an IV sweep) is
         recognised. ``padb_make_v2_job.py`` already sets ``x_col`` from the
         pod's own ``Data_ScatterPlot_XData_Label`` for exactly these pods, and
         the scatter loader already honours it -- only this routing check was
         still name-only, so such a compare wrongly fell through to histogram.
      2. otherwise, a column whose name contains 'frequency' or 'x value'.

    A no-swept-x test (switching speed) whose only numeric column is the
    measurement itself -- even when that measurement is named e.g. 'Frequency
    Switching Speed (us)', which merely contains the word 'frequency' -- returns
    False, so a cross-site compare of it is correctly routed to the histogram
    view instead of a scatter. (The plain substring check this replaced was
    fooled by 'Frequency' appearing in the measurement name.)"""
    cols = [str(c).strip() for c in df.columns]
    lcs = [c.lower() for c in cols]
    x_idx = set()
    if x_col:
        xl = str(x_col).strip().lower()
        cand = {i for i, l in enumerate(lcs) if l == xl}
        # Only trust the configured x_col if it's actually a present, numeric
        # column; otherwise fall through to name-based detection (a predicted
        # x_col that doesn't exist in this site's CSV must not force True).
        if cand and any(pd.to_numeric(df[cols[i]], errors="coerce").notna().any() for i in cand):
            x_idx = cand
    if not x_idx:
        x_idx = {i for i, l in enumerate(lcs) if ("frequency" in l or "x value" in l)}
    if not x_idx:
        return False
    meta = {"analysis type", "model(s)", "algorithm -> result", "units",
            "group", "device family", "serial number", "station"}
    for i, c in enumerate(cols):
        if i in x_idx or "limit" in lcs[i] or lcs[i] in meta:
            continue
        # Any numeric value column (even sparse -- real measurements can have
        # many blanks) counts, matching the scatter loader's own "first numeric
        # column after the x-axis" selection. A no-swept-x test has no such
        # separate column (its only numeric col is the x-named measurement).
        if bool(pd.to_numeric(df[c], errors="coerce").notna().any()):
            return True
    return False


def _build_compare_csv(compare_csv: dict, job_dir: Path, output_dir: Path, x_col=None) -> tuple[Path, bool]:
    """
    Merge two or more sites' own scatter CSVs into one, tagging each row's
    Group text with "  Site: <name>" before any downstream Group parsing
    happens. Every filter/Group-by/spec-detection function in padb_plots.py
    already treats whatever's in the Group column as a condition dimension,
    so "Site" becomes a real, filterable dimension for free -- no changes
    needed anywhere downstream of this merge.

    Deliberately tolerant of "less than perfect" cross-site data: sites are
    allowed to have different columns (pd.concat unions them, missing ones
    become NaN), different Group dimensions (a site missing a key just gets
    no _grp_ value for it), and one site having no spec limits at all.

    Returns (merged_csv_path, no_swept_x). ``no_swept_x`` is True when *every*
    site's CSV lacks a Frequency/X-value column -- i.e. this is a no-swept-x
    value-distribution test (e.g. switching speed) that should render as a
    histogram, not a scatter. The caller uses it to auto-select the histogram
    view when the job didn't set one explicitly.
    """
    if not isinstance(compare_csv, dict) or len(compare_csv) < 2:
        sys.exit('"compare_csv" must be an object mapping 2+ site names to CSV paths')
    dfs = []
    # sites whose own CSV has no Frequency/X-value column -- (site, csv_name, cols)
    sites_without_freq: list[tuple[str, str, list]] = []
    for site_name, rel_path in compare_csv.items():
        p = Path(rel_path)
        if not p.is_absolute():
            p = (job_dir / rel_path).resolve()
        p = _resolve_csv_path(p)
        if not p.exists():
            sys.exit(f"compare_csv: site {site_name!r} CSV not found: {p}")
        df = _pp._read_table(p, dtype=str)
        df.columns = df.columns.str.strip()
        group_col = next((c for c in df.columns if c.strip().lower() == "group"), None)
        if group_col is None:
            df["Group"] = f"Site: {site_name}"
        else:
            df[group_col] = df[group_col].fillna("").astype(str).str.rstrip() + f"  Site: {site_name}"
        print(f"  compare_csv: site {site_name!r} -- {len(df):,} rows from {p.name}", flush=True)
        if not _site_has_swept_x(df, x_col):
            sites_without_freq.append((site_name, p.name, list(df.columns)))
        dfs.append(df)
    merged = pd.concat(dfs, ignore_index=True, sort=False)
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / "_compare_merged.csv"
    merged.to_csv(out_path, index=False)
    print(f"  compare_csv: merged {len(merged):,} total rows from {len(compare_csv)} site(s) -> {out_path.name}", flush=True)

    # A missing Frequency/X column means two very different things depending on
    # whether it's *every* site or just some:
    #   - EVERY site lacks it  -> a genuine no-swept-x value-distribution test
    #     (e.g. switching speed). The histogram view reads the measurement
    #     column, not Frequency, so the rows DO render -- warning about it here
    #     would be a false alarm. Signal the caller to auto-route to histogram.
    #   - SOME sites lack it   -> those are placeholder exports (no matching
    #     test data for this analytic at that site) while the others have real
    #     swept data; keep the per-site NOTE for the genuine gaps.
    no_swept_x = len(sites_without_freq) == len(compare_csv)
    if no_swept_x:
        _log_note(output_dir,
                  "compare_csv: no site has a swept x-axis (a numeric x column plus a separate "
                  "value column) -- this looks like a no-swept-x value-distribution test (e.g. "
                  "switching speed). It will render as an overlaid-by-site histogram, with "
                  "'Site' as a filterable condition dimension; every site's rows are included.")
    else:
        for site_name, csv_name, cols in sites_without_freq:
            _log_note(output_dir,
                      f"compare_csv: site {site_name!r} has no swept x-axis in "
                      f"{csv_name} -- a placeholder export (no matching test data for this "
                      f"analytic at this site) or a different test shape than the other site(s); "
                      f"its rows may not appear in a scatter/swept view. Columns: {cols}")
    return out_path, no_swept_x


# NOTE (v3.0 separation): padb_v2 is the ANALYSIS layer. It never runs PADB-R or any extraction -- the data
# arrives as a CSV / parquet (--csv, or csv_path / parquet_path in the job). Extraction and scheduling
# (padb_run, padb_batch, padb_scheduler, or padbloader) are separate tools that produce that file.


# ===========================================================================
# 9.  CLI entry point
# ===========================================================================

def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="PADB Analytics V2.1 — generate all views from one scatter CSV"
    )
    parser.add_argument("job", help="Path to V2 job JSON file")
    parser.add_argument(
        "--csv",
        metavar="PATH",
        help="Pre-generated scatter CSV (skips PADB run)",
    )
    parser.add_argument(
        "--out",
        metavar="DIR",
        help="Output directory (overrides job results_dir)",
    )
    parser.add_argument(
        "--no-publish",
        action="store_true",
        help="Build locally only; do not publish, regardless of the job's "
             "publish_to (leaves the job file itself untouched)",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Force publishing to the standard share location even when the "
             "job's publish_to is empty/absent (a real publish_to still "
             "wins). Publishes to COMPARE_PUBLISH_ROOT\\<dir> for compare "
             "jobs, DEFAULT_PUBLISH_ROOT\\<dir> otherwise. Leaves the job "
             "file itself untouched. --no-publish wins if both are given.",
    )
    parser.add_argument(
        "--auto-bands",
        action="store_true",
        help="Force auto-generation of an editable starter named-band file next to "
             "the results when none exists (drives the 'Segment by: Named bands' "
             "step). ON by default now; use --no-auto-bands to disable. Runtime "
             "override for the job's auto_bands key.",
    )
    parser.add_argument(
        "--no-auto-bands",
        action="store_true",
        help="Do NOT auto-generate a starter band file (an existing "
             "bands.json/padb_viewer_bands.json is still used). Overrides the job's "
             "auto_bands key. Wins over --auto-bands.",
    )
    parser.add_argument(
        "--pdf-report",
        action="store_true",
        help="Build a comprehensive multi-view PDF report (cover + every view "
             "with its stats table, headless-Chromium print) after the HTML "
             "views. Runtime override for the job's build_pdf_report key; leaves "
             "the job file untouched. Requires: py -m pip install playwright "
             "pypdf && py -m playwright install chromium.",
    )
    parser.add_argument(
        "--pdf-apply-filter",
        action="store_true",
        help="Build the PDF report filter-aware: run each engine view's "
             "auto-filter recommended workflow before printing, so the stats "
             "views show the cleaned population (raw scatter/distribution stay "
             "full). Implies --pdf-report.",
    )
    parser.add_argument(
        "--pdf-filter-site", choices=["primary", "onboarding", "both"], default=None,
        help="Compare only: which site the filter-aware PDF cleans "
             "(primary=reference/SR default, onboarding, both). Implies "
             "--pdf-apply-filter.",
    )
    parser.add_argument(
        "--worker-view", metavar="VIEW", default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    job_path = Path(args.job).resolve()
    if not job_path.exists():
        sys.exit(f"Job file not found: {job_path}")

    with job_path.open(encoding="utf-8") as f:
        cfg = json.load(f)
    try:
        import padb_jobschema
        padb_jobschema.report(cfg, job_path.name)
    except ImportError:
        pass

    # --no-publish / --publish are runtime overrides only -- they steer
    # _finish_report()'s publish decision without rewriting the job file on
    # disk. --no-publish forces the opt-out path; --publish forces the
    # default-share path when the job opted out ("") or never set a
    # destination, while leaving a real publish_to untouched (it wins). This
    # is what the webapp's "copy to share" checkbox uses so a local-only
    # compare job can reach PADB-Compare without hand-editing its JSON.
    if args.no_publish:
        cfg["publish_to"] = ""
    elif args.publish and not cfg.get("publish_to"):
        cfg.pop("publish_to", None)

    if args.worker_view:
        cfg["_worker_view"] = args.worker_view      # internal: parallel-view worker process
    if args.auto_bands:
        cfg["auto_bands"] = True
    if args.no_auto_bands:
        cfg["auto_bands"] = False
    if args.pdf_report:
        cfg["build_pdf_report"] = True
    if args.pdf_apply_filter:
        cfg["build_pdf_report"] = True
        cfg["pdf_report_apply_filter"] = True
    if args.pdf_filter_site:
        cfg["build_pdf_report"] = True
        cfg["pdf_report_apply_filter"] = True
        cfg["pdf_report_filter_site"] = args.pdf_filter_site

    job_dir = job_path.parent
    cfg.setdefault("_job_dir", str(job_dir))

    # Resolve output directory
    results_rel = cfg.get("results_dir", "v2_results")
    output_dir = Path(args.out).resolve() if args.out else (job_dir / results_rel).resolve()

    print()
    print("=" * 60)
    print("  PADB Analytics V2.1")
    print("=" * 60)
    print(f"  Job  : {job_path}")
    print(f"  Out  : {output_dir}")

    # Locate scatter CSV
    if args.csv:
        csv_path = Path(args.csv).resolve()
    elif cfg.get("compare_csv"):
        if not cfg.get("primary_site"):
            cfg["primary_site"] = next(iter(cfg["compare_csv"]))
        csv_path, no_swept_x = _build_compare_csv(cfg["compare_csv"], job_dir, output_dir, cfg.get("x_col"))
        # No-swept-x compare (every site lacks a numeric x-axis, e.g. switching
        # speed) -> auto-select the histogram view, unless the job set views
        # explicitly. Without this, auto view-selection would try scatter, which
        # this data has no x-axis for.
        if no_swept_x and "views" not in cfg:
            cfg["views"] = ["histogram"]
            print("  compare_csv: no numeric x-axis at any site -> auto-selecting histogram view", flush=True)
        print(f"  CSV  : {csv_path.name} (merged compare_csv, primary_site={cfg['primary_site']!r})")
    elif cfg.get("parquet_path") or cfg.get("csv_path"):
        # parquet_path: a .parquet with the same columns as the CSV (padb-tools' own
        # sidecar / padb_csv_to_parquet output) -- loaded directly, no CSV needed.
        csv_path = _resolve_csv_path(Path(cfg.get("parquet_path") or cfg["csv_path"]).resolve())
        print(f"  CSV  : {csv_path.name} (from job json)")
    else:
        # Check if a CSV already exists in the results dir
        analytic = cfg.get("analytic", "")
        candidate_name = re.sub(r"[^\w]+", "_", analytic) + ".csv" if analytic else ""
        candidate = output_dir / candidate_name if candidate_name else None
        if candidate and candidate.exists():
            csv_path = candidate
            print(f"  CSV  : {csv_path.name} (existing)")
        else:
            print("\n  [ERROR] No data source: give --csv, or csv_path / parquet_path in the job. "
                  "Extraction is a separate step (padb_run, padbloader) -- the analysis layer never runs it.")
            sys.exit(1)

    if not csv_path.exists():
        _log_build_failure(output_dir, cfg, csv_path,
                           "the extraction produced no CSV at this path -- the analytic wrote "
                           "no output at all (no matching test results in the database, or CSV "
                           "output is disabled for it in the pod)")
        sys.exit(f"Scatter CSV not found: {csv_path}")

    print(f"  CSV  : {csv_path}")
    print()

    try:
        generated = generate_report(csv_path, cfg, output_dir)
    except NoPlottableData as exc:
        _log_build_failure(output_dir, cfg, csv_path, str(exc))
        sys.exit(f"Build failed -- {exc}")

    print()
    print(f"Done. {len(generated)} plot(s) in {output_dir}")
    print()


if __name__ == "__main__":
    main()
